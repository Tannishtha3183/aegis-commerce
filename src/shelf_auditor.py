"""AI Digital Shelf Auditor, Discoverability Scorer (0-100), and Gemini Optimizer.

Evaluates any retail product (from DuckDB or live user input) across 5 weighted
dimensions totaling 100 points, integrates ``google-genai`` (``gemini-3.5-flash-lite``)
with RAM + persistent JSON disk caching (``data/llm_cache.json``) and optional
Streamlit ``@st.cache_data`` integration, and falls back seamlessly to a factual
deterministic optimizer whenever ``GEMINI_API_KEY`` is absent or unavailable.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import duckdb
import pandas as pd
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, get_settings

# Placeholder / low-signal values excluded when grading spec completeness.
JUNK_SPEC_KEYS = frozenset({"misc", "note", "info", "na", "n/a", "other", "tmp"})
JUNK_SPEC_VALUES = frozenset(
    {
        "",
        "na",
        "n/a",
        "none",
        "null",
        "tbd",
        "approx",
        "assorted",
        "mix",
        "see photo",
        "see image",
        "std pack",
        "pending",
        "unknown",
    }
)

SPAM_PATTERNS = (
    "call store",
    "check pic",
    "see image",
    "<b>",
    "</b>",
    "!!",
    "pending upload",
    "cheap rate",
    "buy now",
    "offer ends",
    "order fast",
    "packing may vary",
    "no returns after open",
)

INTENT_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "Electronics": (
        "everyday", "wireless", "portable", "travel", "work", "performance",
        "connectivity", "charging", "battery", "warranty", "safety", "bis",
        "lightweight", "compact", "durable", "compatible", "india",
    ),
    "Kitchen": (
        "cooking", "kitchen", "meal", "indian", "durable", "easy-clean",
        "grip", "induction", "capacity", "warranty", "dishwasher", "heat",
        "steel", "food-grade", "home", "daily",
    ),
    "Apparel": (
        "wear", "casual", "festive", "office", "wedding", "comfortable",
        "breathable", "weather", "wash", "care", "cotton", "linen", "fit",
        "styling", "everyday", "seasonal",
    ),
    "Groceries": (
        "pantry", "staple", "freshness", "nutrition", "aroma", "storage",
        "airtight", "cooking", "vegetarian", "vegan", "fssai", "shelf life",
        "family", "hygienically", "daily", "kitchen",
    ),
}

CATEGORY_USE_CASE_COPY: Dict[str, str] = {
    "Electronics": (
        "Designed for reliable everyday tech use, commuting, travel, and home-office "
        "productivity across Indian power and connectivity conditions."
    ),
    "Kitchen": (
        "Built for daily Indian home cooking, meal preparation, and easy-clean "
        "convenience in compact and family kitchens."
    ),
    "Apparel": (
        "Suitable for comfortable everyday, workwear, and seasonal wardrobe styling "
        "across humid and mild Indian weather."
    ),
    "Groceries": (
        "Everyday pantry staple suited for home cooking, balanced family meals, and "
        "convenient airtight kitchen storage."
    ),
}

UNIT_REGEX = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:kg|g|gm|grams|ml|l|litre|liters|cm|mm|m|w|watts|mah|hrs|hr|months|month|days|piece|pcs|cup|pack)\b",
    re.IGNORECASE,
)

# Thread-safe per-path cache backed by persistent JSON files (e.g. data/llm_cache.json).
_CACHE_LOCK = threading.Lock()
_MEMORY_CACHES: Dict[str, Dict[str, Dict[str, Any]]] = {}
_LOADED_CACHE_PATHS: Dict[str, float] = {}
# Short circuit-breaker cooldown so auth/quota failures never stall UI clicks.
_GEMINI_COOLDOWN_UNTIL: float = 0.0
_GEMINI_COOLDOWN_SECONDS: float = 60.0


class DimensionScore(BaseModel):
    """Score for a single AI discoverability rubric dimension."""

    name: str
    score: float
    max_score: float
    detail: str


class AuditScore(BaseModel):
    """Deterministic 0-100 AI discoverability audit result."""

    total_score: float = Field(ge=0.0, le=100.0)
    grade: str
    is_ai_ready: bool
    dimensions: List[DimensionScore]
    gaps: List[str]


class _SpecPair(BaseModel):
    """Key-value spec pair compatible with Gemini Developer API structured output."""

    key: str
    value: str


class _GeminiPayload(BaseModel):
    """Structured output contract enforced for Gemini responses."""

    agent_critique: str
    competitor_comparison_summary: str
    optimized_title: str
    optimized_description: str
    bullet_specs: List[str]
    additional_structured_specs: List[_SpecPair] = Field(default_factory=list)


class OptimizationResult(BaseModel):
    """Complete before/after optimization bundle returned by ``optimize_sku_for_ai``."""

    sku_id: str
    source: str
    cache_hit: bool
    latency_ms: float
    agent_evaluation: Dict[str, Any]
    optimized_title: str
    optimized_description: str
    bullet_specs: List[str]
    structured_specs: Dict[str, Any]
    schema_json_ld: Dict[str, Any]
    schema_json_ld_str: str
    score_before: AuditScore
    score_after: AuditScore
    score_delta: float


def _parse_specs(raw_specs: Any) -> Dict[str, Any]:
    """Safely parse specs_json from dict or JSON string."""
    if isinstance(raw_specs, dict):
        return dict(raw_specs)
    if isinstance(raw_specs, str) and raw_specs.strip():
        try:
            parsed = json.loads(raw_specs)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def _is_meaningful_spec(key: str, val: Any) -> bool:
    """Return True if a spec key/value pair carries genuine product information."""
    norm_key = str(key).strip().lower()
    if not norm_key or norm_key in JUNK_SPEC_KEYS:
        return False
    if val is None:
        return False
    if isinstance(val, bool):
        return True
    if isinstance(val, (int, float)):
        return True
    if isinstance(val, (list, tuple)):
        return len(val) > 0
    norm_val = str(val).strip().lower()
    return norm_val not in JUNK_SPEC_VALUES and len(norm_val) >= 1


def _parse_json_ld(raw_ld: Any) -> Optional[Dict[str, Any]]:
    """Safely parse an optional full JSON-LD payload."""
    if isinstance(raw_ld, dict):
        return raw_ld
    if isinstance(raw_ld, str) and raw_ld.strip():
        try:
            parsed = json.loads(raw_ld)
            return parsed if isinstance(parsed, dict) else None
        except (ValueError, TypeError):
            return None
    return None


def _grade_from_score(score: float) -> str:
    if score >= 90.0:
        return "A"
    if score >= 80.0:
        return "B"
    if score >= 65.0:
        return "C"
    if score >= 45.0:
        return "D"
    return "F"


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value) if value is not None else default
    except (ValueError, TypeError):
        return default


def _safe_int(value: Any, default: int = -1) -> int:
    try:
        return int(value) if value is not None else default
    except (ValueError, TypeError):
        return default


def _extract_product_type(title: str, brand: str) -> str:
    """Strip brand prefix, trailing color/noise, and whitespace from title."""
    cleaned = re.sub(r"\s+", " ", title or "").strip()
    if brand:
        pattern = re.compile(rf"^{re.escape(brand.strip())}\s*", re.IGNORECASE)
        cleaned = pattern.sub("", cleaned).strip()
    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", cleaned).strip()
    cleaned = re.sub(r"\s*-\s*[A-Za-z ]+$", "", cleaned).strip()
    return cleaned or "Retail Product"


def _clean_title(title: str, brand: str) -> str:
    """Normalize casing and whitespace without stuffing keywords."""
    raw = re.sub(r"\s+", " ", str(title or "")).strip()
    if not raw:
        return f"{brand} Product".strip()
    if brand and raw.upper().startswith(brand.upper()):
        rest = raw[len(brand) :].strip()
        if rest.isupper():
            rest = rest.title()
        return f"{brand} {rest}".strip()
    if raw.isupper():
        return raw.title()
    return raw


def audit_sku(product: Mapping[str, Any]) -> AuditScore:
    """Deterministically score a product's AI shopping agent discoverability (0-100)."""
    title = str(product.get("title") or "").strip()
    brand = str(product.get("brand") or "").strip()
    category = str(product.get("category") or "").strip()
    description = str(product.get("description") or "").strip()
    price_inr = _safe_float(product.get("price_inr"), 0.0)
    mrp_inr = _safe_float(product.get("mrp_inr"), 0.0)
    stock_qty = _safe_int(product.get("stock_qty"), -1)
    has_json_ld = bool(product.get("has_json_ld", False))
    json_ld_obj = _parse_json_ld(product.get("schema_json_ld") or product.get("json_ld"))
    specs = _parse_specs(product.get("specs_json"))

    gaps: List[str] = []

    # 1. Spec Completeness (25 pts)
    meaningful_specs = {k: v for k, v in specs.items() if _is_meaningful_spec(k, v)}
    n_valid = len(meaningful_specs)
    spec_score = min(25.0, round(n_valid * (25.0 / 6.0), 2))
    if n_valid < 4:
        gaps.append(
            f"Only {n_valid} structured spec attribute(s) found; target at least 6 factual keys."
        )
    spec_dim = DimensionScore(
        name="Spec Completeness",
        score=spec_score,
        max_score=25.0,
        detail=f"{n_valid} valid structured attributes parsed.",
    )

    # 2. Price & Discount Clarity (20 pts)
    price_pts = 0.0
    if price_inr > 0:
        price_pts += 7.0
    else:
        gaps.append("Missing valid positive selling price (INR).")
    if mrp_inr >= price_inr and price_inr > 0:
        price_pts += 5.0
    else:
        gaps.append("MRP missing or lower than selling price.")
    if mrp_inr > price_inr > 0:
        price_pts += 4.0
    elif mrp_inr == price_inr > 0:
        price_pts += 2.0  # Clear parity pricing, though no discount signal.
    if stock_qty >= 0:
        price_pts += 4.0
    else:
        gaps.append("Inventory stock quantity/availability missing.")
    price_dim = DimensionScore(
        name="Price & Discount Clarity",
        score=round(min(20.0, price_pts), 2),
        max_score=20.0,
        detail=(
            f"Price INR {price_inr:.2f}, MRP INR {mrp_inr:.2f}, stock={stock_qty}."
            if price_inr > 0
            else "Incomplete pricing metadata."
        ),
    )

    # 3. Use-Case / Intent Keywords (20 pts)
    desc_lower = description.lower()
    combined_lower = f"{title} {description}".lower()
    desc_len = len(description)
    if desc_len >= 140:
        len_pts = 8.0
    elif desc_len >= 80:
        len_pts = 5.5
    elif desc_len >= 40:
        len_pts = 2.5
    else:
        len_pts = 0.5
        gaps.append("Description is too short (<40 chars) for AI shopping evaluation.")

    kw_pool = INTENT_KEYWORDS.get(category, INTENT_KEYWORDS["Electronics"])
    matched_kws = [kw for kw in kw_pool if kw in combined_lower]
    kw_pts = min(8.0, len(matched_kws) * 2.0)
    if len(matched_kws) < 3:
        gaps.append(
            f"Weak use-case/intent coverage ({len(matched_kws)} domain signal(s))."
        )

    spam_hits = [pat for pat in SPAM_PATTERNS if pat in desc_lower]
    clean_pts = max(0.0, 4.0 - 2.0 * len(spam_hits))
    if spam_hits:
        gaps.append(f"Noisy/spammy copy detected: {', '.join(spam_hits[:3])}.")

    intent_dim = DimensionScore(
        name="Use-Case / Intent Keywords",
        score=round(min(20.0, len_pts + kw_pts + clean_pts), 2),
        max_score=20.0,
        detail=f"{desc_len} chars, {len(matched_kws)} intent tokens, {len(spam_hits)} noise flag(s).",
    )

    # 4. JSON-LD Schema Presence (20 pts)
    ld_pts = 0.0
    if json_ld_obj is not None:
        required_checks = [
            "schema.org" in str(json_ld_obj.get("@context", "")).lower(),
            json_ld_obj.get("@type") == "Product",
            bool(json_ld_obj.get("name")),
            bool(json_ld_obj.get("brand")),
            isinstance(json_ld_obj.get("offers"), dict)
            and bool(json_ld_obj["offers"].get("priceCurrency"))
            and json_ld_obj["offers"].get("price") is not None,
        ]
        ld_pts = round(20.0 * (sum(required_checks) / len(required_checks)), 2)
        if not all(required_checks):
            gaps.append("JSON-LD schema is missing required schema.org/Product fields.")
        ld_detail = f"Validated JSON-LD payload ({sum(required_checks)}/5 core checks)."
    elif has_json_ld:
        # Misleading JSON-LD flag on empty/sparse specs gets partial credit only.
        ld_pts = 20.0 if n_valid >= 4 else 10.0
        if n_valid < 4:
            gaps.append("JSON-LD flag set, but backing structured specs are sparse/empty.")
        ld_detail = (
            "JSON-LD present with structured backing specs."
            if n_valid >= 4
            else "JSON-LD flag present, sparse specs limit agent trust."
        )
    else:
        gaps.append("Missing schema.org/Product JSON-LD markup.")
        ld_detail = "No JSON-LD schema detected."
    ld_dim = DimensionScore(
        name="JSON-LD Schema Presence",
        score=ld_pts,
        max_score=20.0,
        detail=ld_detail,
    )

    # 5. Comparison Readiness (15 pts)
    comp_pts = 0.0
    if brand and len(brand) >= 2:
        comp_pts += 4.0
    else:
        gaps.append("Missing normalized brand attribute.")

    title_clean = 22 <= len(title) <= 120 and not title.isupper()
    if title_clean:
        comp_pts += 4.0
    elif len(title) < 22:
        gaps.append("Title is truncated or too brief for SKU disambiguation.")
    else:
        comp_pts += 2.0

    # Measure comparable units/attributes across title + valid specs.
    unit_hits = len(UNIT_REGEX.findall(f"{title} {json.dumps(meaningful_specs)}"))
    comparable_keys = {
        "color", "material", "fabric", "fit", "capacity", "weight", "net_weight",
        "warranty_months", "shelf_life_months", "power_watts", "battery_life_hrs",
        "model", "sizes_available", "dietary_type", "discount_pct", "mrp_inr",
        "country_of_origin", "brand", "product_type", "stock_status",
    }
    comp_key_hits = sum(1 for k in meaningful_specs if k.lower() in comparable_keys)
    attr_pts = min(7.0, round(min(unit_hits, 2) * 1.5 + min(comp_key_hits, 4) * 1.0, 2))
    if attr_pts < 4.0:
        gaps.append("Lacks standardized comparable attributes (size, material, warranty, or units).")
    comp_pts += attr_pts
    comp_dim = DimensionScore(
        name="Comparison Readiness",
        score=round(min(15.0, comp_pts), 2),
        max_score=15.0,
        detail=f"Unit signals={unit_hits}, comparable spec keys={comp_key_hits}.",
    )

    dimensions = [spec_dim, price_dim, intent_dim, ld_dim, comp_dim]
    total = round(min(100.0, sum(d.score for d in dimensions)), 1)
    return AuditScore(
        total_score=total,
        grade=_grade_from_score(total),
        is_ai_ready=total >= 80.0,
        dimensions=dimensions,
        gaps=gaps,
    )


def _canonical_product_key(product: Mapping[str, Any]) -> str:
    """Create deterministic SHA-256 fingerprint of scoring-relevant product fields."""
    canonical = {
        "sku_id": str(product.get("sku_id", "")),
        "title": str(product.get("title", "")),
        "brand": str(product.get("brand", "")),
        "category": str(product.get("category", "")),
        "price_inr": round(_safe_float(product.get("price_inr"), 0.0), 2),
        "mrp_inr": round(_safe_float(product.get("mrp_inr"), 0.0), 2),
        "description": str(product.get("description", "")),
        "specs_json": _parse_specs(product.get("specs_json")),
        "has_json_ld": bool(product.get("has_json_ld", False)),
        "stock_qty": _safe_int(product.get("stock_qty"), -1),
    }
    blob = json.dumps(canonical, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def _load_disk_cache(cache_path: Path) -> Dict[str, Dict[str, Any]]:
    path_key = str(cache_path.resolve())
    bucket = _MEMORY_CACHES.setdefault(path_key, {})
    if not cache_path.exists():
        return bucket
    mtime = cache_path.stat().st_mtime
    if path_key in _LOADED_CACHE_PATHS and _LOADED_CACHE_PATHS[path_key] == mtime:
        return bucket
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            bucket.clear()
            bucket.update(data)
            _LOADED_CACHE_PATHS[path_key] = mtime
    except (OSError, ValueError):
        pass
    return bucket


def _save_disk_cache(cache_path: Path, cache: Dict[str, Dict[str, Any]]) -> None:
    path_key = str(cache_path.resolve())
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.with_name(f"{cache_path.name}.tmp")
    tmp_path.write_text(json.dumps(cache, indent=2, ensure_ascii=True), encoding="utf-8")
    tmp_path.replace(cache_path)
    _MEMORY_CACHES[path_key] = cache
    _LOADED_CACHE_PATHS[path_key] = cache_path.stat().st_mtime


def _build_schema_json_ld(
    product: Mapping[str, Any],
    optimized_title: str,
    optimized_description: str,
    structured_specs: Mapping[str, Any],
) -> Dict[str, Any]:
    """Build valid, copy-pasteable schema.org/Product JSON-LD markup."""
    sku_id = str(product.get("sku_id") or "CUSTOM-SKU")
    brand = str(product.get("brand") or "Unbranded")
    category = str(product.get("category") or "Retail")
    price_inr = round(_safe_float(product.get("price_inr"), 0.0), 2)
    stock_qty = _safe_int(product.get("stock_qty"), 0)
    availability = (
        "https://schema.org/InStock"
        if stock_qty > 0
        else "https://schema.org/OutOfStock"
    )
    additional_props = [
        {"@type": "PropertyValue", "name": str(k), "value": str(v)}
        for k, v in structured_specs.items()
        if _is_meaningful_spec(str(k), v)
    ]
    return {
        "@context": "https://schema.org",
        "@type": "Product",
        "sku": sku_id,
        "name": optimized_title,
        "description": optimized_description,
        "category": category,
        "brand": {"@type": "Brand", "name": brand},
        "offers": {
            "@type": "Offer",
            "priceCurrency": "INR",
            "price": price_inr,
            "availability": availability,
            "itemCondition": "https://schema.org/NewCondition",
        },
        "additionalProperty": additional_props,
    }


def _extract_factual_specs(product: Mapping[str, Any]) -> Dict[str, Any]:
    """Combine valid existing specs with strictly factual derived product metadata."""
    existing = {
        k: v
        for k, v in _parse_specs(product.get("specs_json")).items()
        if _is_meaningful_spec(k, v)
    }
    title = str(product.get("title") or "").strip()
    brand = str(product.get("brand") or "").strip()
    category = str(product.get("category") or "Retail").strip()
    sku_id = str(product.get("sku_id") or "CUSTOM-SKU").strip()
    price_inr = round(_safe_float(product.get("price_inr"), 0.0), 2)
    mrp_inr = round(_safe_float(product.get("mrp_inr"), 0.0), 2)
    stock_qty = _safe_int(product.get("stock_qty"), -1)

    factual: Dict[str, Any] = dict(existing)
    if brand and "brand" not in factual:
        factual["brand"] = brand
    factual.setdefault("product_type", _extract_product_type(title, brand))
    factual.setdefault("sku_id", sku_id)
    factual.setdefault("category", category)

    unit_match = UNIT_REGEX.search(title)
    if unit_match and not any(k in factual for k in ("net_weight", "capacity", "weight", "size_measure")):
        factual["size_measure"] = unit_match.group(0).strip()

    if price_inr > 0:
        factual["price_inr"] = price_inr
    if mrp_inr >= price_inr > 0:
        factual["mrp_inr"] = mrp_inr
        factual["discount_pct"] = round(((mrp_inr - price_inr) / mrp_inr) * 100.0, 1)
    if stock_qty >= 0:
        factual["stock_status"] = "In Stock" if stock_qty > 0 else "Out of Stock"
    return factual


def _deterministic_fallback_optimize(
    product: Mapping[str, Any],
    score_before: AuditScore,
) -> Dict[str, Any]:
    """Factual zero-API optimizer guaranteeing valid JSON-LD and measurable score lift."""
    brand = str(product.get("brand") or "Brand").strip()
    category = str(product.get("category") or "Electronics").strip()
    raw_title = str(product.get("title") or "").strip()
    price_inr = round(_safe_float(product.get("price_inr"), 0.0), 2)
    mrp_inr = round(_safe_float(product.get("mrp_inr"), 0.0), 2)
    stock_qty = _safe_int(product.get("stock_qty"), 0)

    structured_specs = _extract_factual_specs(product)
    product_type = str(structured_specs.get("product_type", "Product"))
    optimized_title = _clean_title(raw_title, brand)
    if len(optimized_title) < 25:
        optimized_title = f"{brand} {product_type} ({category})"

    discount_pct = (
        round(((mrp_inr - price_inr) / mrp_inr) * 100.0, 1)
        if mrp_inr > price_inr > 0
        else 0.0
    )
    savings_inr = round(mrp_inr - price_inr, 2) if mrp_inr > price_inr > 0 else 0.0
    stock_text = "In stock and ready to ship" if stock_qty > 0 else "Currently out of stock"
    use_case_line = CATEGORY_USE_CASE_COPY.get(category, CATEGORY_USE_CASE_COPY["Electronics"])

    measure = structured_specs.get("size_measure") or structured_specs.get("capacity") or structured_specs.get("net_weight")
    measure_clause = f" ({measure})" if measure else ""
    price_clause = (
        f"Priced at INR {price_inr:,.2f} (MRP INR {mrp_inr:,.2f}, {discount_pct:.1f}% off, save INR {savings_inr:,.2f})."
        if mrp_inr > price_inr > 0
        else (f"Priced at INR {price_inr:,.2f}." if price_inr > 0 else "")
    )
    optimized_description = (
        f"{optimized_title}{measure_clause} from {brand} in {category}. "
        f"{use_case_line} {price_clause} {stock_text}. "
        f"Listed with structured specifications and schema.org/Product markup for transparent price and feature comparison."
    ).strip()

    bullet_specs: List[str] = [
        f"Brand & Category: {brand} | {category} ({product_type})",
    ]
    if price_inr > 0:
        if mrp_inr > price_inr:
            bullet_specs.append(
                f"Pricing: INR {price_inr:,.2f} vs MRP INR {mrp_inr:,.2f} ({discount_pct:.1f}% off)"
            )
        else:
            bullet_specs.append(f"Pricing: INR {price_inr:,.2f} (MRP verified)")
    bullet_specs.append(f"Availability: {stock_text} (SKU {product.get('sku_id', 'CUSTOM-SKU')})")

    skip_keys = {"brand", "product_type", "sku_id", "category", "price_inr", "mrp_inr", "discount_pct", "stock_status"}
    for key, val in structured_specs.items():
        if key not in skip_keys:
            bullet_specs.append(f"{key.replace('_', ' ').title()}: {val}")
    if len(bullet_specs) < 5:
        bullet_specs.append(f"Use Case: {use_case_line}")

    rec_prob_before = round(min(0.95, max(0.05, score_before.total_score / 115.0)), 2)
    agent_evaluation = {
        "agent_critique": (
            f"Before optimization, this listing scored {score_before.total_score:.1f}/100 "
            f"(Grade {score_before.grade}). AI shopping agents struggled with: "
            + ("; ".join(score_before.gaps[:3]) if score_before.gaps else "minor markup gaps.")
        ),
        "competitor_comparison_summary": (
            f"Against well-structured {category} competitors carrying complete specs and "
            "schema.org/Product JSON-LD, missing metadata lowers shortlist ranking and forces "
            "costly HTML fallback parsing."
        ),
        "recommendation_probability_before": rec_prob_before,
        "recommendation_probability_after": None,  # Populated after re-scoring.
    }

    return {
        "agent_evaluation": agent_evaluation,
        "optimized_title": optimized_title,
        "optimized_description": optimized_description,
        "bullet_specs": bullet_specs,
        "structured_specs": structured_specs,
    }


def _call_gemini_optimizer(
    product: Mapping[str, Any],
    score_before: AuditScore,
    api_key: str,
    model_name: str,
) -> Dict[str, Any]:
    """Invoke google-genai (gemini-3.5-flash-lite) with strict JSON schema output."""
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=12_000),
    )
    prompt = (
        "You are an AI shopping-agent merchandising expert for an Indian e-commerce catalog.\n"
        "Strictly DO NOT invent specifications, warranties, certifications, or prices not present in the input.\n"
        "Return structured JSON optimizing this product so autonomous shopping agents (ChatGPT-User, "
        "PerplexityBot, OAI-SearchBot, AmazonRufus) can verify, compare, and recommend it accurately.\n\n"
        f"Product input:\n{json.dumps(dict(product), ensure_ascii=True)}\n\n"
        f"Current audit score: {score_before.total_score}/100 (Grade {score_before.grade})\n"
        f"Detected gaps: {json.dumps(score_before.gaps, ensure_ascii=True)}\n\n"
        "Requirements:\n"
        "- agent_critique: how an AI shopping agent evaluates this listing vs competitors.\n"
        "- competitor_comparison_summary: concise comparison advantage after enrichment.\n"
        "- optimized_title: clean, readable, non-stuffed title (25-95 chars).\n"
        "- optimized_description: factual 40-70 word prose with category use-case intent, price/MRP clarity, and zero fluff.\n"
        "- bullet_specs: 4-7 factual concise spec bullets derived only from known fields.\n"
        "- additional_structured_specs: list of {key, value} factual pairs extracted from title/description/specs."
    )

    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_GeminiPayload,
            temperature=0.2,
        ),
    )
    payload = _GeminiPayload.model_validate_json(response.text)
    merged_specs = _extract_factual_specs(product)
    for pair in payload.additional_structured_specs:
        if _is_meaningful_spec(pair.key, pair.value) and pair.key not in merged_specs:
            merged_specs[pair.key] = pair.value

    return {
        "agent_evaluation": {
            "agent_critique": payload.agent_critique,
            "competitor_comparison_summary": payload.competitor_comparison_summary,
            "recommendation_probability_before": round(
                min(0.95, max(0.05, score_before.total_score / 115.0)), 2
            ),
            "recommendation_probability_after": None,
        },
        "optimized_title": payload.optimized_title.strip(),
        "optimized_description": payload.optimized_description.strip(),
        "bullet_specs": [b.strip() for b in payload.bullet_specs if b.strip()],
        "structured_specs": merged_specs,
    }


def optimize_sku_for_ai(
    product_dict: Mapping[str, Any],
    *,
    use_llm: bool = True,
    settings: Settings | None = None,
    cache_path: Path | None = None,
) -> OptimizationResult:
    """Audit, optimize, generate JSON-LD, and re-score any SKU with caching + fallback."""
    t0 = time.perf_counter()
    cfg = settings or get_settings()
    resolved_cache_path = cache_path or cfg.llm_cache_path
    global _GEMINI_COOLDOWN_UNTIL
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model_name = cfg.gemini_model

    prod_hash = _canonical_product_key(product_dict)
    in_cooldown = time.monotonic() < _GEMINI_COOLDOWN_UNTIL
    can_try_gemini = bool(use_llm and api_key and not in_cooldown)
    preferred_mode = model_name if can_try_gemini else "deterministic_fallback"
    preferred_key = f"{preferred_mode}:{prod_hash}"

    with _CACHE_LOCK:
        cache = _load_disk_cache(resolved_cache_path)
        cached = cache.get(preferred_key)

    if cached is not None:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return OptimizationResult(
            **{
                **cached,
                "cache_hit": True,
                "latency_ms": latency_ms,
            }
        )

    score_before = audit_sku(product_dict)

    source = "deterministic_fallback"
    draft: Optional[Dict[str, Any]] = None
    if can_try_gemini:
        try:
            draft = _call_gemini_optimizer(product_dict, score_before, api_key, model_name)
            source = model_name
        except Exception:
            # Open brief circuit breaker so repeated SKU clicks stay sub-millisecond.
            _GEMINI_COOLDOWN_UNTIL = time.monotonic() + _GEMINI_COOLDOWN_SECONDS
            draft = None
            source = "deterministic_fallback"

    if draft is None:
        fallback_key = f"deterministic_fallback:{prod_hash}"
        with _CACHE_LOCK:
            cache = _load_disk_cache(resolved_cache_path)
            cached_fb = cache.get(fallback_key)
        if cached_fb is not None:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            return OptimizationResult(
                **{
                    **cached_fb,
                    "cache_hit": True,
                    "latency_ms": latency_ms,
                }
            )
        draft = _deterministic_fallback_optimize(product_dict, score_before)

    schema_json_ld = _build_schema_json_ld(
        product=product_dict,
        optimized_title=draft["optimized_title"],
        optimized_description=draft["optimized_description"],
        structured_specs=draft["structured_specs"],
    )
    schema_json_ld_str = json.dumps(schema_json_ld, indent=2, ensure_ascii=True)

    optimized_product = {
        **dict(product_dict),
        "title": draft["optimized_title"],
        "description": draft["optimized_description"],
        "specs_json": json.dumps(draft["structured_specs"], ensure_ascii=True),
        "has_json_ld": True,
        "schema_json_ld": schema_json_ld,
    }
    score_after = audit_sku(optimized_product)
    score_delta = round(score_after.total_score - score_before.total_score, 1)

    agent_eval = dict(draft["agent_evaluation"])
    agent_eval["recommendation_probability_after"] = round(
        min(0.96, max(0.10, score_after.total_score / 102.0)), 2
    )

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    result = OptimizationResult(
        sku_id=str(product_dict.get("sku_id") or "CUSTOM-SKU"),
        source=source,
        cache_hit=False,
        latency_ms=latency_ms,
        agent_evaluation=agent_eval,
        optimized_title=draft["optimized_title"],
        optimized_description=draft["optimized_description"],
        bullet_specs=draft["bullet_specs"],
        structured_specs=draft["structured_specs"],
        schema_json_ld=schema_json_ld,
        schema_json_ld_str=schema_json_ld_str,
        score_before=score_before,
        score_after=score_after,
        score_delta=score_delta,
    )

    store_key = f"{source}:{prod_hash}"
    with _CACHE_LOCK:
        cache = _load_disk_cache(resolved_cache_path)
        cache[store_key] = result.model_dump(mode="json")
        _save_disk_cache(resolved_cache_path, cache)

    return result


_ST_CACHED_OPTIMIZER: Any = None


def _get_st_cached_optimizer() -> Any:
    """Lazily bind a single module-level @st.cache_data wrapper across reruns."""
    global _ST_CACHED_OPTIMIZER
    if _ST_CACHED_OPTIMIZER is None:
        import streamlit as st

        @st.cache_data(show_spinner=False)
        def _run(raw_json: str, allow_llm: bool, custom_cache: str | None) -> Dict[str, Any]:
            product = json.loads(raw_json)
            res = optimize_sku_for_ai(
                product,
                use_llm=allow_llm,
                cache_path=Path(custom_cache) if custom_cache else None,
            )
            return res.model_dump(mode="json")

        _ST_CACHED_OPTIMIZER = _run
    return _ST_CACHED_OPTIMIZER


def optimize_sku_st_cached(
    product_json: str,
    use_llm: bool = True,
    cache_path: str | None = None,
) -> Dict[str, Any]:
    """Streamlit ``@st.cache_data`` wrapper for zero-lag UI reruns."""
    return _get_st_cached_optimizer()(product_json, use_llm, cache_path)


def audit_catalog_from_duckdb(duckdb_path: Path | None = None) -> pd.DataFrame:
    """Audit all SKUs in ``product_catalog`` and return scored DataFrame."""
    db_path = duckdb_path or get_settings().duckdb_path
    with duckdb.connect(str(db_path), read_only=True) as con:
        catalog_df = con.execute(
            """
            SELECT sku_id, title, brand, category, price_inr, mrp_inr,
                   description, CAST(specs_json AS VARCHAR) AS specs_json,
                   has_json_ld, stock_qty
            FROM product_catalog
            ORDER BY sku_id
            """
        ).fetchdf()

    records: List[Dict[str, Any]] = []
    for row in catalog_df.to_dict(orient="records"):
        score = audit_sku(row)
        dim_map = {d.name: d.score for d in score.dimensions}
        records.append(
            {
                "sku_id": row["sku_id"],
                "title": row["title"],
                "brand": row["brand"],
                "category": row["category"],
                "price_inr": row["price_inr"],
                "mrp_inr": row["mrp_inr"],
                "stock_qty": row["stock_qty"],
                "has_json_ld": row["has_json_ld"],
                "ai_score": score.total_score,
                "grade": score.grade,
                "is_ai_ready": score.is_ai_ready,
                "spec_score": dim_map["Spec Completeness"],
                "price_score": dim_map["Price & Discount Clarity"],
                "intent_score": dim_map["Use-Case / Intent Keywords"],
                "json_ld_score": dim_map["JSON-LD Schema Presence"],
                "comparison_score": dim_map["Comparison Readiness"],
                "gap_count": len(score.gaps),
                "top_gap": score.gaps[0] if score.gaps else "None",
            }
        )
    return pd.DataFrame(records)


def main() -> None:
    scored = audit_catalog_from_duckdb()
    print(f"Audited {len(scored)} SKUs | AI-ready (>=80): {int(scored['is_ai_ready'].sum())}")
    print(f"Mean score: {scored['ai_score'].mean():.1f}/100 | Median: {scored['ai_score'].median():.1f}/100")

    worst_sku_id = scored.sort_values("ai_score").iloc[0]["sku_id"]
    with duckdb.connect(str(get_settings().duckdb_path), read_only=True) as con:
        row = con.execute(
            "SELECT sku_id, title, brand, category, price_inr, mrp_inr, description, "
            "CAST(specs_json AS VARCHAR) AS specs_json, has_json_ld, stock_qty "
            "FROM product_catalog WHERE sku_id = ?",
            [worst_sku_id],
        ).fetchdf().iloc[0].to_dict()

    first = optimize_sku_for_ai(row)
    second = optimize_sku_for_ai(row)
    print(
        f"Optimized {first.sku_id} ({first.source}): "
        f"{first.score_before.total_score} -> {first.score_after.total_score} "
        f"(+{first.score_delta}) | cold={first.latency_ms:.2f}ms, cached={second.latency_ms:.3f}ms "
        f"(cache_hit={second.cache_hit})"
    )


if __name__ == "__main__":
    main()
