"""FastAPI microservice exposing the Agentic Commerce Defense & Conversion Engine.

Endpoints:
  - ``GET  /health``          -> DuckDB connectivity, model readiness, and config status
  - ``GET  /metrics/traffic`` -> Cached DuckDB analytical SQL summaries (TTL + mtime key)
  - ``POST /predict/session`` -> Sub-20ms LightGBM session classification & edge policy
  - ``POST /audit/product``   -> Product AI Discoverability audit, rewrite, and JSON-LD
                                 (supports direct JSON or SSRF-safe public URL scraping)

Includes CORS middleware, structured JSON error responses, and ``X-Process-Time-Ms``
latency headers on every response.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import socket
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import duckdb
import httpx
import numpy as np
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, get_settings
from src.roi_simulator import simulate_roi
from src.shelf_auditor import AuditScore, audit_catalog_from_duckdb, optimize_sku_for_ai
from src.traffic_classifier import (
    FEATURE_COLUMNS,
    load_or_train_classifier,
    recommend_edge_action,
)

METRICS_CACHE_TTL_SECONDS = 3600.0
HEALTH_DB_CACHE_TTL_SECONDS = 5.0
SCRAPE_TIMEOUT_SECONDS = 4.0
SCRAPE_MAX_BYTES = 2_000_000
MAX_REDIRECTS = 3

PRICE_REGEX = re.compile(r"(?:₹|INR|Rs\.?)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", re.IGNORECASE)
BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost")
_METRICS_LOCK = threading.Lock()
_CATALOG_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Pydantic Request / Response Schemas
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    status: str
    service: str
    timestamp_utc: str
    duckdb: Dict[str, Any]
    model: Dict[str, Any]
    gemini_configured: bool
    llm_cache_exists: bool


class TrafficMetricsResponse(BaseModel):
    cache_hit: bool
    cached_at_utc: str
    ttl_seconds: float
    headline_kpis: Dict[str, Any]
    funnel: List[Dict[str, Any]]
    bandwidth_vs_ai_roi: List[Dict[str, Any]]
    catalog_readiness: List[Dict[str, Any]]
    daily_cohorts: List[Dict[str, Any]]
    top_burst_sessions: List[Dict[str, Any]]
    top_burst_ips: List[Dict[str, Any]]


class SessionTelemetryRequest(BaseModel):
    session_id: Optional[str] = Field(default=None, max_length=128)
    requests_per_minute: float = Field(..., ge=0.0, le=100_000.0)
    endpoint_entropy: float = Field(..., ge=0.0, le=20.0)
    avg_request_interval_ms: float = Field(..., ge=0.0, le=3_600_000.0)
    p95_request_interval_ms: Optional[float] = Field(default=None, ge=0.0, le=3_600_000.0)
    cart_progression_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    ua_signature_score: float = Field(default=0.0, ge=-1.0, le=1.0)
    event_count: int = Field(default=1, ge=1, le=100_000)
    avg_payload_bytes: float = Field(default=120_000.0, gt=0.0, le=50_000_000.0)
    product_endpoint_ratio: float = Field(default=0.5, ge=0.0, le=1.0)
    structured_endpoint_ratio: float = Field(default=0.0, ge=0.0, le=1.0)


class SessionPredictionResponse(BaseModel):
    session_id: Optional[str]
    predicted_class: str
    confidence: float
    recommended_action: str
    risk_tier: str
    safeguard_triggered: bool
    probabilities: Dict[str, float]
    reason: str
    inference_ms: float


class ProductAuditRequest(BaseModel):
    sku_id: Optional[str] = Field(default=None, max_length=64)
    title: Optional[str] = Field(default=None, max_length=300)
    brand: Optional[str] = Field(default=None, max_length=120)
    category: Optional[str] = Field(default=None, max_length=80)
    price_inr: Optional[float] = Field(default=None, gt=0.0, le=100_000_000.0)
    mrp_inr: Optional[float] = Field(default=None, gt=0.0, le=100_000_000.0)
    description: Optional[str] = Field(default=None, max_length=5_000)
    specs_json: Optional[Dict[str, Any] | str] = None
    has_json_ld: Optional[bool] = None
    stock_qty: Optional[int] = Field(default=None, ge=0, le=10_000_000)
    product_url: Optional[str] = Field(default=None, max_length=2_048)
    use_llm: bool = Field(default=True)

    @model_validator(mode="after")
    def _require_url_or_product_fields(self) -> "ProductAuditRequest":
        has_url = bool(self.product_url and self.product_url.strip())
        has_direct = bool(self.title and self.title.strip() and self.price_inr is not None)
        if not has_url and not has_direct:
            raise ValueError(
                "Provide either 'product_url' OR both 'title' and 'price_inr'."
            )
        return self


class ProductAuditResponse(BaseModel):
    sku_id: str
    source: str
    cache_hit: bool
    scraped_from_url: bool
    scraped_url: Optional[str]
    extracted_product: Dict[str, Any]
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
    optimization_latency_ms: float


# ---------------------------------------------------------------------------
# Helpers: JSON Sanitization, SQL Parsing, Cached Analytics
# ---------------------------------------------------------------------------


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _error_payload(code: str, message: str, request: Request, details: Any = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "error": {
            "code": code,
            "message": message,
            "path": request.url.path,
            "timestamp_utc": _utc_now_iso(),
        }
    }
    if details is not None:
        body["error"]["details"] = details
    return body


def _json_safe_records(df: Any) -> List[Dict[str, Any]]:
    """Convert a Pandas DataFrame into strictly JSON-compliant dicts (no NaN/Inf)."""
    records: List[Dict[str, Any]] = []
    for raw in df.to_dict(orient="records"):
        clean: Dict[str, Any] = {}
        for key, val in raw.items():
            if val is None:
                clean[key] = None
            elif hasattr(val, "isoformat"):
                clean[key] = val.isoformat()
            elif isinstance(val, (np.bool_, bool)):
                clean[key] = bool(val)
            elif isinstance(val, (np.integer, int)):
                clean[key] = int(val)
            elif isinstance(val, (np.floating, float)):
                fval = float(val)
                clean[key] = None if (math.isnan(fval) or math.isinf(fval)) else round(fval, 4)
            else:
                clean[key] = val
        records.append(clean)
    return records


def _load_sql_queries(sql_path: Path) -> List[str]:
    raw = sql_path.read_text(encoding="utf-8")
    no_comments = re.sub(r"--[^\n]*", "", raw)
    return [stmt.strip() for stmt in no_comments.split(";") if stmt.strip()]


def _compute_traffic_metrics(settings: Settings) -> Dict[str, Any]:
    queries = _load_sql_queries(settings.analytics_sql_path)
    if len(queries) < 6:
        raise RuntimeError(
            f"Expected 6 analytical queries in {settings.analytics_sql_path}, got {len(queries)}"
        )

    with duckdb.connect(str(settings.duckdb_path), read_only=True) as con:
        q1_df = con.execute(queries[0]).fetchdf().head(10)
        q2_df = con.execute(queries[1]).fetchdf().head(10)
        q3_df = con.execute(queries[2]).fetchdf()
        q4_df = con.execute(queries[3]).fetchdf()
        q5_df = con.execute(queries[4]).fetchdf()
        q6_df = con.execute(queries[5]).fetchdf()

    funnel = _json_safe_records(q3_df)
    bw_roi = _json_safe_records(q5_df)
    readiness = _json_safe_records(q6_df)

    scraper_row = next((r for r in bw_roi if r["traffic_type"] == "Hostile_Scraper"), {})
    ai_row = next((r for r in bw_roi if r["traffic_type"] == "Friendly_AI_Agent"), {})
    ai_funnel = next((r for r in funnel if r["traffic_type"] == "Friendly_AI_Agent"), {})
    human_funnel = next((r for r in funnel if r["traffic_type"] == "Human_Shopper"), {})

    total_skus = sum(int(r.get("total_skus") or 0) for r in readiness)
    ready_skus = sum(int(r.get("ready_skus") or 0) for r in readiness)
    headline_kpis = {
        "total_requests": int(sum(float(r.get("total_events") or 0) for r in funnel)),
        "total_revenue_inr": round(
            sum(float(r.get("total_revenue_inr") or 0) for r in funnel), 2
        ),
        "scraper_wasted_bandwidth_gb": scraper_row.get("egress_gb", 0.0),
        "scraper_wasted_cost_inr": scraper_row.get("total_serving_cost_inr", 0.0),
        "scraper_bandwidth_share_pct": scraper_row.get("bandwidth_share_pct", 0.0),
        "ai_agent_revenue_inr": ai_row.get("gross_revenue_inr", 0.0),
        "ai_agent_cvr_pct": ai_funnel.get("session_cvr_pct", 0.0),
        "human_cvr_pct": human_funnel.get("session_cvr_pct", 0.0),
        "catalog_total_skus": total_skus,
        "catalog_ready_skus": ready_skus,
        "catalog_readiness_pct": round(100.0 * ready_skus / max(total_skus, 1), 2),
    }

    return {
        "cached_at_utc": _utc_now_iso(),
        "headline_kpis": headline_kpis,
        "funnel": funnel,
        "bandwidth_vs_ai_roi": bw_roi,
        "catalog_readiness": readiness,
        "daily_cohorts": _json_safe_records(q4_df),
        "top_burst_sessions": _json_safe_records(q1_df),
        "top_burst_ips": _json_safe_records(q2_df),
    }


SQL_FORBIDDEN_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|"
    r"COPY|EXPORT|IMPORT|PRAGMA|INSTALL|LOAD|SET|CALL|READ_CSV|READ_PARQUET|READ_JSON|GLOB)\b",
    re.IGNORECASE,
)

SQL_QUERY_META: List[Dict[str, str]] = [
    {
        "id": "Q1",
        "title": "Session Velocity & Inter-Request Burst Profiling",
        "techniques": "CTEs · ROW_NUMBER · LAG · PERCENTILE_CONT · QUALIFY",
        "description": "Recomputes inter-request gaps directly from timestamps to expose sub-150ms scraping bursts and spoofed browser UAs.",
    },
    {
        "id": "Q2",
        "title": "Rolling 60s Burst Detection & Spoofed-UA IP Clusters",
        "techniques": "CTEs · RANGE Window Frame · SUM() OVER · LAG · ROW_NUMBER",
        "description": "Sliding 60-second RANGE frames isolate sustained request/egress spikes per hashed IP and intra-burst median latency.",
    },
    {
        "id": "Q3",
        "title": "Traffic Segment Conversion Funnel & Revenue Attribution",
        "techniques": "CTEs · Session Rollup · Grand-Total SUM() OVER",
        "description": "Rolls clickstream events to session grain for monotonic View → Cart → Purchase conversion funnels and revenue share.",
    },
    {
        "id": "Q4",
        "title": "Daily Acquisition Cohort Trends & Cumulative Revenue",
        "techniques": "Cohort Aggregation · ROW_NUMBER · LAG · Running SUM() OVER",
        "description": "Cohorts each session by first-seen date with day-over-day deltas and running cumulative revenue trajectories.",
    },
    {
        "id": "Q5",
        "title": "Scraper Bandwidth Waste vs. AI Agent Revenue ROI",
        "techniques": "CTEs · Unit Economics · Partition Window MAX() OVER",
        "description": "Contrasts egress and origin compute cost wasted on hostile scrapers against revenue generated by friendly AI agents.",
    },
    {
        "id": "Q6",
        "title": "Category-Level Catalog Readiness Gaps & Exposure",
        "techniques": "Regex Join · Native JSON Keys · ROW_NUMBER · SUM() OVER",
        "description": "Joins traffic logs to SKUs via regex extraction and inspects native JSON spec keys to prioritize remediation.",
    },
]


class SqlRunRequest(BaseModel):
    query_id: Optional[str] = Field(default=None, pattern=r"^Q[1-6]$")
    sql: Optional[str] = Field(default=None, max_length=12_000)
    limit: int = Field(default=200, ge=1, le=1000)

    @model_validator(mode="after")
    def _require_query(self) -> "SqlRunRequest":
        if not self.query_id and not (self.sql and self.sql.strip()):
            raise ValueError("Provide either 'query_id' (Q1-Q6) or a read-only 'sql' statement.")
        return self


def _load_sql_blocks(sql_path: Path) -> List[str]:
    raw = sql_path.read_text(encoding="utf-8")
    blocks = re.split(r"(?=--\s*QUERY\s+\d+:)", raw)
    return [b.strip().rstrip(";") + ";" for b in blocks if re.search(r"--\s*QUERY\s+\d+:", b)]


def _validate_readonly_sql(raw_sql: str) -> str:
    cleaned = re.sub(r"--[^\n]*", "", raw_sql)
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned, flags=re.DOTALL).strip()
    stripped = cleaned.rstrip(";").strip()
    if not stripped:
        raise HTTPException(status_code=400, detail="SQL statement is empty.")
    if ";" in stripped:
        raise HTTPException(status_code=400, detail="Only a single read-only SQL statement is permitted.")
    if not re.match(r"^(SELECT|WITH)\b", stripped, re.IGNORECASE):
        raise HTTPException(status_code=400, detail="Only SELECT / WITH read-only queries are permitted.")
    bad = SQL_FORBIDDEN_RE.search(stripped)
    if bad:
        raise HTTPException(status_code=400, detail=f"Forbidden SQL keyword detected: {bad.group(1).upper()}")
    return stripped


def _get_cached_catalog(app: FastAPI, settings: Settings) -> Dict[str, Any]:
    db_mtime = settings.duckdb_path.stat().st_mtime if settings.duckdb_path.exists() else 0.0
    with _CATALOG_LOCK:
        cached = getattr(app.state, "catalog_cache", None)
        if cached is not None and cached["db_mtime"] == db_mtime:
            return cached["payload"]

        audit_df = audit_catalog_from_duckdb(settings.duckdb_path)
        with duckdb.connect(str(settings.duckdb_path), read_only=True) as con:
            raw_df = con.execute(
                """
                SELECT sku_id, description, CAST(specs_json AS VARCHAR) AS specs_json
                FROM product_catalog
                """
            ).fetchdf()
            hits_df = con.execute(
                """
                SELECT regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) AS sku_id,
                       SUM(CASE WHEN traffic_type = 'Friendly_AI_Agent' THEN 1 ELSE 0 END) AS ai_hits_14d,
                       SUM(CASE WHEN traffic_type = 'Hostile_Scraper' THEN 1 ELSE 0 END) AS scraper_hits_14d
                FROM web_traffic_logs
                WHERE regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) != ''
                GROUP BY sku_id
                """
            ).fetchdf()

        merged = audit_df.merge(raw_df, on="sku_id", how="left").merge(hits_df, on="sku_id", how="left")
        merged["ai_hits_14d"] = merged["ai_hits_14d"].fillna(0).astype(int)
        merged["scraper_hits_14d"] = merged["scraper_hits_14d"].fillna(0).astype(int)
        merged.sort_values(["ai_score", "sku_id"], ascending=[True, True], inplace=True)

        # Also compute empirical ROI baseline anchors for View 03 CFO Simulator.
        roi_sample = simulate_roi(top_n_skus=50, settings=settings, audit_df=audit_df)
        records = _json_safe_records(merged)
        payload = {
            "total": len(records),
            "ready_count": int(audit_df["is_ai_ready"].sum()),
            "gap_count": int((~audit_df["is_ai_ready"]).sum()),
            "mean_score": round(float(audit_df["ai_score"].mean()), 1),
            "skus": records,
            "roi_baseline": {
                **roi_sample.empirical_baseline,
                "assumptions": roi_sample.assumptions,
                "gap_skus_total": roi_sample.gap_skus_total,
                "skus_total": roi_sample.skus_total,
            },
        }
        app.state.catalog_cache = {"db_mtime": db_mtime, "payload": payload}
        return payload


def _get_cached_traffic_metrics(
    app: FastAPI,
    settings: Settings,
    refresh: bool = False,
) -> Tuple[Dict[str, Any], bool]:
    """Return cached traffic analytics invalidated by TTL or DuckDB mtime change."""
    db_mtime = settings.duckdb_path.stat().st_mtime if settings.duckdb_path.exists() else 0.0
    now = time.monotonic()

    with _METRICS_LOCK:
        cache_entry = getattr(app.state, "metrics_cache", None)
        if (
            not refresh
            and cache_entry is not None
            and cache_entry["db_mtime"] == db_mtime
            and (now - cache_entry["loaded_at"]) < METRICS_CACHE_TTL_SECONDS
        ):
            return cache_entry["payload"], True

        payload = _compute_traffic_metrics(settings)
        app.state.metrics_cache = {
            "db_mtime": db_mtime,
            "loaded_at": now,
            "payload": payload,
        }
        return payload, False


# ---------------------------------------------------------------------------
# Helpers: SSRF-Safe Public Product URL Scraper (httpx + BeautifulSoup4)
# ---------------------------------------------------------------------------


def _is_disallowed_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _validate_public_http_url(url: str) -> str:
    """Validate URL scheme and ensure DNS resolves solely to public IP addresses."""
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        raise HTTPException(
            status_code=400,
            detail="Only public http:// and https:// product URLs are permitted.",
        )
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise HTTPException(status_code=400, detail="Product URL is missing a valid hostname.")
    if hostname == "localhost" or hostname.endswith(BLOCKED_HOST_SUFFIXES):
        raise HTTPException(status_code=400, detail="Private/local hostnames are blocked.")

    # Reject raw private IP literals before DNS lookup.
    try:
        if _is_disallowed_ip(hostname):
            raise HTTPException(status_code=400, detail="Private/internal IP addresses are blocked.")
    except ValueError:
        pass

    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HTTPException(status_code=400, detail=f"Could not resolve hostname: {hostname}") from exc

    if not addr_info:
        raise HTTPException(status_code=400, detail=f"No DNS records found for hostname: {hostname}")
    for entry in addr_info:
        resolved_ip = entry[4][0]
        if _is_disallowed_ip(resolved_ip):
            raise HTTPException(
                status_code=400,
                detail="Target URL resolves to a non-public IP address and is blocked.",
            )
    return url.strip()


def _safe_fetch_html(url: str, timeout_s: float = SCRAPE_TIMEOUT_SECONDS) -> Tuple[str, str]:
    """Fetch public HTML safely with SSRF-checked redirects, 4s timeout, and size cap."""
    current_url = _validate_public_http_url(url)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (compatible; AgenticCommerceAuditor/1.0; +https://example.com/auditor)"
        ),
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
    }

    try:
        with httpx.Client(
            timeout=httpx.Timeout(timeout_s),
            follow_redirects=False,
            headers=headers,
        ) as client:
            for _hop in range(MAX_REDIRECTS + 1):
                with client.stream("GET", current_url) as resp:
                    if resp.status_code in {301, 302, 303, 307, 308}:
                        location = resp.headers.get("location")
                        if not location:
                            raise HTTPException(
                                status_code=502,
                                detail="Upstream redirect missing Location header.",
                            )
                        current_url = _validate_public_http_url(urljoin(current_url, location))
                        continue

                    if resp.status_code >= 400:
                        raise HTTPException(
                            status_code=502,
                            detail=f"Target URL returned HTTP {resp.status_code}.",
                        )

                    content_type = resp.headers.get("content-type", "").lower()
                    if content_type and "html" not in content_type and "xml" not in content_type:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Unsupported content type for product audit: {content_type}",
                        )

                    chunks: List[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes():
                        total += len(chunk)
                        if total > SCRAPE_MAX_BYTES:
                            break
                        chunks.append(chunk)
                    encoding = resp.encoding or "utf-8"
                    return b"".join(chunks).decode(encoding, errors="replace"), str(resp.url)

            raise HTTPException(status_code=502, detail="Too many redirects while fetching URL.")
    except HTTPException:
        raise
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail=f"Timed out fetching product URL after {timeout_s:.1f}s.",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Failed to fetch product URL: {exc.__class__.__name__}",
        ) from exc


def _extract_product_json_ld(soup: BeautifulSoup) -> Optional[Dict[str, Any]]:
    """Return the first schema.org Product JSON-LD object found on the page."""
    for tag in soup.find_all("script", attrs={"type": re.compile("ld\\+json", re.IGNORECASE)}):
        text = tag.string or tag.get_text(strip=True)
        if not text:
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue

        candidates = data if isinstance(data, list) else [data]
        for item in list(candidates):
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                candidates.extend(item["@graph"])
        for item in candidates:
            if not isinstance(item, dict):
                continue
            item_type = item.get("@type", "")
            types = item_type if isinstance(item_type, list) else [item_type]
            if any(str(t).lower() == "product" for t in types):
                return item
    return None


def _infer_category(text: str) -> str:
    lower = text.lower()
    if any(k in lower for k in ("earbud", "charger", "watch", "speaker", "phone", "laptop", "keyboard", "usb", "bluetooth")):
        return "Electronics"
    if any(k in lower for k in ("cooker", "cooktop", "induction", "grinder", "mixer", "kadhai", "kettle", "flask", "fryer", "pan", "bowl", "kitchen", "prestige", "hawkins")):
        return "Kitchen"
    if any(k in lower for k in ("kurta", "shirt", "t-shirt", "polo", "jeans", "chino", "dress", "jacket", "cotton")):
        return "Apparel"
    if any(k in lower for k in ("dal", "atta", "oil", "ghee", "tea", "coffee", "honey", "oats", "masala", "almond")):
        return "Groceries"
    return "Electronics"


def _parse_float_safe(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    cleaned = str(raw).replace(",", "").strip()
    match = re.search(r"([0-9]+(?:\.[0-9]{1,2})?)", cleaned)
    if not match:
        return None
    val = float(match.group(1))
    return val if val > 0 else None


def _parse_product_html(html: str, final_url: str) -> Dict[str, Any]:
    """Extract normalized product fields from scraped HTML using BeautifulSoup4."""
    soup = BeautifulSoup(html, "html.parser")
    product_ld = _extract_product_json_ld(soup)

    def _meta(attr: str, value: str) -> Optional[str]:
        tag = soup.find("meta", attrs={attr: value})
        if tag and tag.get("content"):
            return str(tag["content"]).strip()
        return None

    title = (
        (product_ld.get("name") if product_ld else None)
        or _meta("property", "og:title")
        or (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else None)
        or (soup.title.get_text(" ", strip=True) if soup.title else None)
        or urlparse(final_url).path.strip("/")
        or "Scraped Product"
    )
    description = (
        (product_ld.get("description") if product_ld else None)
        or _meta("property", "og:description")
        or _meta("name", "description")
        or ""
    )

    brand: Optional[str] = None
    if product_ld and product_ld.get("brand"):
        raw_brand = product_ld["brand"]
        brand = raw_brand.get("name") if isinstance(raw_brand, dict) else str(raw_brand)
    brand = brand or _meta("property", "product:brand") or _meta("name", "brand") or "Unknown Brand"

    price_inr: Optional[float] = None
    stock_qty = 10
    if product_ld and isinstance(product_ld.get("offers"), dict):
        offers = product_ld["offers"]
        price_inr = _parse_float_safe(offers.get("price"))
        avail = str(offers.get("availability", "")).lower()
        if "outofstock" in avail:
            stock_qty = 0
    if price_inr is None:
        price_inr = _parse_float_safe(_meta("property", "product:price:amount"))
    if price_inr is None:
        page_text = soup.get_text(" ", strip=True)[:8000]
        match = PRICE_REGEX.search(page_text)
        if match:
            price_inr = _parse_float_safe(match.group(1))

    # Extract lightweight table/dl specifications when present.
    specs: Dict[str, Any] = {}
    if product_ld and isinstance(product_ld.get("additionalProperty"), list):
        for prop in product_ld["additionalProperty"]:
            if isinstance(prop, dict) and prop.get("name") and prop.get("value") is not None:
                specs[str(prop["name"]).strip()] = str(prop["value"]).strip()
    for tr in soup.find_all("tr")[:20]:
        cells = tr.find_all(["th", "td"])
        if len(cells) == 2 and len(specs) < 12:
            k = cells[0].get_text(" ", strip=True)
            v = cells[1].get_text(" ", strip=True)
            if 1 < len(k) <= 40 and 0 < len(v) <= 120:
                specs.setdefault(k, v)
    for dt in soup.find_all("dt")[:15]:
        dd = dt.find_next_sibling("dd")
        if dd and len(specs) < 12:
            k = dt.get_text(" ", strip=True)
            v = dd.get_text(" ", strip=True)
            if 1 < len(k) <= 40 and 0 < len(v) <= 120:
                specs.setdefault(k, v)

    url_digest = hashlib.sha256(final_url.encode("utf-8")).hexdigest()[:6].upper()
    sku_id = (
        str(product_ld.get("sku")) if product_ld and product_ld.get("sku") else None
    ) or f"URL-{url_digest}"

    return {
        "sku_id": sku_id,
        "title": str(title).strip(),
        "brand": str(brand).strip(),
        "category": (
            str(product_ld.get("category")).strip()
            if product_ld and product_ld.get("category")
            else _infer_category(f"{title} {description}")
        ),
        "price_inr": price_inr if price_inr is not None else 999.0,
        "mrp_inr": price_inr if price_inr is not None else 999.0,
        "description": str(description).strip(),
        "specs_json": specs,
        "has_json_ld": product_ld is not None,
        "schema_json_ld": product_ld,
        "stock_qty": stock_qty,
    }


# ---------------------------------------------------------------------------
# FastAPI App Factory & Lifespan Pre-Warming
# ---------------------------------------------------------------------------


def _warm_classifier(settings: Settings) -> Dict[str, Any]:
    bundle = load_or_train_classifier(settings=settings)
    # Warm LightGBM booster once so the very first HTTP prediction meets <20ms SLA.
    dummy = np.zeros((1, len(bundle["feature_columns"])), dtype=np.float64)
    _ = bundle["model"].booster_.predict(dummy)
    return bundle


def _probe_duckdb_health(app: FastAPI, app_cfg: Settings, force: bool = False) -> Dict[str, Any]:
    """Return cached DuckDB connectivity/row counts (invalidated by TTL or mtime)."""
    db_mtime = app_cfg.duckdb_path.stat().st_mtime if app_cfg.duckdb_path.exists() else 0.0
    now = time.monotonic()
    cached_db = getattr(app.state, "health_db_cache", None)
    if (
        not force
        and cached_db is not None
        and cached_db["db_mtime"] == db_mtime
        and (now - cached_db["checked_at"]) < HEALTH_DB_CACHE_TTL_SECONDS
    ):
        db_status = dict(cached_db["status"])
        db_status["cached"] = True
        return db_status

    db_status: Dict[str, Any] = {
        "connected": False,
        "path": str(app_cfg.duckdb_path),
        "cached": False,
    }
    t0 = time.perf_counter()
    try:
        with duckdb.connect(str(app_cfg.duckdb_path), read_only=True) as con:
            traffic_rows = int(
                con.execute("SELECT COUNT(*) FROM web_traffic_logs").fetchone()[0]
            )
            catalog_rows = int(
                con.execute("SELECT COUNT(*) FROM product_catalog").fetchone()[0]
            )
        db_status.update(
            {
                "connected": True,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "web_traffic_logs_rows": traffic_rows,
                "product_catalog_rows": catalog_rows,
            }
        )
    except Exception as exc:
        db_status["error"] = str(exc)
    app.state.health_db_cache = {
        "db_mtime": db_mtime,
        "checked_at": now,
        "status": db_status,
    }
    return db_status


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = cfg
        app.state.classifier_bundle = None
        app.state.metrics_cache = None
        app.state.health_db_cache = None
        app.state.catalog_cache = None
        app.state.sql_blocks_cache = None
        try:
            app.state.classifier_bundle = _warm_classifier(cfg)
        except Exception as exc:
            app.state.model_load_error = str(exc)
        else:
            app.state.model_load_error = None
        # Pre-warm every read endpoint so the very first user request hits RAM in <5ms.
        try:
            if cfg.analytics_sql_path.exists():
                app.state.sql_blocks_cache = _load_sql_blocks(cfg.analytics_sql_path)
        except Exception:
            pass
        try:
            if cfg.duckdb_path.exists():
                _probe_duckdb_health(app, cfg, force=True)
                _get_cached_traffic_metrics(app, cfg, refresh=True)
                _get_cached_catalog(app, cfg)
        except Exception:
            pass
        yield

    application = FastAPI(
        title="Agentic Commerce Defense & Conversion Engine API",
        version="1.0.0",
        description=(
            "Low-latency REST microservice for real-time bot/AI-agent routing, "
            "DuckDB traffic & revenue analytics, and AI digital shelf optimization."
        ),
        lifespan=lifespan,
    )

    cors_raw = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000,http://localhost:8501,http://127.0.0.1:8501",
    ).strip()
    cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()] or ["*"]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Process-Time-Ms"],
    )

    class _TimingASGIMiddleware:
        """Pure ASGI latency header middleware (avoids BaseHTTPMiddleware task overhead)."""

        def __init__(self, asgi_app: Any) -> None:
            self.asgi_app = asgi_app

        async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
            if scope["type"] != "http":
                await self.asgi_app(scope, receive, send)
                return
            start = time.perf_counter()

            async def _send_with_timing(message: Dict[str, Any]) -> None:
                if message["type"] == "http.response.start":
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
                    headers = list(message.get("headers", []))
                    headers.append((b"x-process-time-ms", f"{elapsed_ms:.3f}".encode("ascii")))
                    message = {**message, "headers": headers}
                await send(message)

            await self.asgi_app(scope, receive, _send_with_timing)

    application.add_middleware(_TimingASGIMiddleware)

    @application.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_payload(f"HTTP_{exc.status_code}", str(exc.detail), request),
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content=_error_payload(
                "VALIDATION_ERROR",
                "Request payload failed validation.",
                request,
                details=jsonable_encoder(exc.errors()),
            ),
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, _exc: Exception):
        return JSONResponse(
            status_code=500,
            content=_error_payload(
                "INTERNAL_SERVER_ERROR",
                "An unexpected internal error occurred.",
                request,
            ),
        )

    @application.get("/", tags=["System"])
    def root():
        return {
            "service": "agentic-commerce-engine",
            "status": "ok",
            "version": "1.0.0",
            "endpoints": {
                "health": "/health",
                "docs": "/docs",
                "metrics": "/metrics/traffic",
                "predict": "/predict/session",
                "audit": "/audit/product",
                "catalog": "/catalog/skus",
                "sql_queries": "/sql/queries",
                "sql_run": "/sql/run",
            },
        }

    @application.get("/health", response_model=HealthResponse, tags=["System"])
    def health(request: Request):
        app_cfg: Settings = request.app.state.settings
        db_status = _probe_duckdb_health(request.app, app_cfg)

        bundle = getattr(request.app.state, "classifier_bundle", None)
        model_status: Dict[str, Any] = {
            "ready": bundle is not None,
            "path": str(app_cfg.traffic_model_path),
        }
        if bundle is not None:
            metrics = bundle.get("metrics", {})
            model_status.update(
                {
                    "feature_count": len(bundle.get("feature_columns", [])),
                    "macro_f1": metrics.get("macro_f1"),
                    "train_seconds": metrics.get("train_seconds"),
                    "classes": bundle.get("label_classes", []),
                }
            )
        else:
            model_status["error"] = getattr(request.app.state, "model_load_error", "Model not loaded")

        healthy = bool(db_status["connected"] and model_status["ready"])
        payload = HealthResponse(
            status="healthy" if healthy else "degraded",
            service="agentic-commerce-engine",
            timestamp_utc=_utc_now_iso(),
            duckdb=db_status,
            model=model_status,
            gemini_configured=bool(os.getenv("GEMINI_API_KEY", "").strip()),
            llm_cache_exists=app_cfg.llm_cache_path.exists(),
        )
        if not healthy:
            return JSONResponse(status_code=503, content=payload.model_dump())
        return payload

    @application.get("/metrics/traffic", response_model=TrafficMetricsResponse, tags=["Analytics"])
    def metrics_traffic(
        request: Request,
        refresh: bool = Query(default=False, description="Bypass cache and re-run DuckDB SQL."),
    ):
        app_cfg: Settings = request.app.state.settings
        if not app_cfg.duckdb_path.exists():
            raise HTTPException(
                status_code=503,
                detail=f"DuckDB database not found at {app_cfg.duckdb_path}.",
            )
        payload, cache_hit = _get_cached_traffic_metrics(request.app, app_cfg, refresh=refresh)
        return TrafficMetricsResponse(
            cache_hit=cache_hit,
            ttl_seconds=METRICS_CACHE_TTL_SECONDS,
            **payload,
        )

    @application.post(
        "/predict/session",
        response_model=SessionPredictionResponse,
        tags=["Defense"],
    )
    async def predict_session(request: Request, body: SessionTelemetryRequest):
        bundle = getattr(request.app.state, "classifier_bundle", None)
        if bundle is None:
            app_cfg: Settings = request.app.state.settings
            bundle = _warm_classifier(app_cfg)
            request.app.state.classifier_bundle = bundle

        t0 = time.perf_counter()
        p95_val = (
            body.p95_request_interval_ms
            if body.p95_request_interval_ms is not None
            else body.avg_request_interval_ms * 1.5
        )
        features: Dict[str, float] = {
            "requests_per_minute": body.requests_per_minute,
            "endpoint_entropy": body.endpoint_entropy,
            "avg_request_interval_ms": body.avg_request_interval_ms,
            "p95_request_interval_ms": p95_val,
            "cart_progression_ratio": body.cart_progression_ratio,
            "ua_signature_score": body.ua_signature_score,
            "event_count": float(body.event_count),
            "avg_payload_bytes": body.avg_payload_bytes,
            "product_endpoint_ratio": body.product_endpoint_ratio,
            "structured_endpoint_ratio": body.structured_endpoint_ratio,
        }
        cols: List[str] = bundle.get("feature_columns", list(FEATURE_COLUMNS))
        vec = np.array([[features[c] for c in cols]], dtype=np.float64)
        # Call LightGBM C++ booster directly (no per-request DataFrame overhead).
        raw_probs = np.asarray(bundle["model"].booster_.predict(vec)[0], dtype=np.float64)
        label_classes: List[str] = bundle["label_classes"]
        prob_map = {lbl: round(float(p), 4) for lbl, p in zip(label_classes, raw_probs)}
        pred_class = label_classes[int(np.argmax(raw_probs))]

        decision = recommend_edge_action(pred_class, prob_map, features)
        inference_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        return SessionPredictionResponse(
            session_id=body.session_id,
            predicted_class=decision["predicted_class"],
            confidence=decision["confidence"],
            recommended_action=decision["recommended_action"],
            risk_tier=decision["risk_tier"],
            safeguard_triggered=decision["safeguard_triggered"],
            probabilities=prob_map,
            reason=decision["reason"],
            inference_ms=inference_ms,
        )

    @application.post(
        "/audit/product",
        response_model=ProductAuditResponse,
        tags=["Conversion"],
    )
    def audit_product(request: Request, body: ProductAuditRequest):
        app_cfg: Settings = request.app.state.settings
        scraped = False
        scraped_url: Optional[str] = None
        product: Dict[str, Any] = {}

        if body.product_url and body.product_url.strip():
            html, final_url = _safe_fetch_html(
                body.product_url.strip(), timeout_s=SCRAPE_TIMEOUT_SECONDS
            )
            product = _parse_product_html(html, final_url)
            scraped = True
            scraped_url = final_url

        # Explicit request fields override scraped values cleanly.
        overrides: Dict[str, Any] = {
            "sku_id": body.sku_id,
            "title": body.title,
            "brand": body.brand,
            "category": body.category,
            "price_inr": body.price_inr,
            "mrp_inr": body.mrp_inr,
            "description": body.description,
            "specs_json": body.specs_json,
            "has_json_ld": body.has_json_ld,
            "stock_qty": body.stock_qty,
        }
        for key, val in overrides.items():
            if val is not None:
                product[key] = val

        product.setdefault("sku_id", "LIVE-SKU-001")
        product.setdefault("brand", "Unknown Brand")
        product.setdefault("category", _infer_category(f"{product.get('title', '')} {product.get('description', '')}"))
        product.setdefault("mrp_inr", product.get("price_inr", 999.0))
        product.setdefault("description", "")
        product.setdefault("specs_json", {})
        product.setdefault("has_json_ld", False)
        product.setdefault("stock_qty", 10)

        res = optimize_sku_for_ai(
            product,
            use_llm=body.use_llm,
            settings=app_cfg,
        )

        # Avoid echoing raw nested JSON-LD dict twice inside extracted_product.
        safe_extracted = {k: v for k, v in product.items() if k != "schema_json_ld"}
        return ProductAuditResponse(
            sku_id=res.sku_id,
            source=res.source,
            cache_hit=res.cache_hit,
            scraped_from_url=scraped,
            scraped_url=scraped_url,
            extracted_product=safe_extracted,
            agent_evaluation=res.agent_evaluation,
            optimized_title=res.optimized_title,
            optimized_description=res.optimized_description,
            bullet_specs=res.bullet_specs,
            structured_specs=res.structured_specs,
            schema_json_ld=res.schema_json_ld,
            schema_json_ld_str=res.schema_json_ld_str,
            score_before=res.score_before,
            score_after=res.score_after,
            score_delta=res.score_delta,
            optimization_latency_ms=res.latency_ms,
        )

    @application.get("/catalog/skus", tags=["Conversion"])
    def catalog_skus(
        request: Request,
        category: Optional[str] = Query(default=None),
        search: Optional[str] = Query(default=None),
        only_gaps: bool = Query(default=False),
        limit: int = Query(default=500, ge=1, le=500),
    ):
        app_cfg: Settings = request.app.state.settings
        if not app_cfg.duckdb_path.exists():
            raise HTTPException(status_code=503, detail="DuckDB database not found.")
        payload = _get_cached_catalog(request.app, app_cfg)
        items = payload["skus"]
        if category and category.lower() != "all":
            items = [s for s in items if str(s.get("category", "")).lower() == category.lower()]
        if only_gaps:
            items = [s for s in items if not s.get("is_ai_ready")]
        if search and search.strip():
            needle = search.strip().lower()
            items = [
                s for s in items
                if needle in str(s.get("sku_id", "")).lower()
                or needle in str(s.get("title", "")).lower()
                or needle in str(s.get("brand", "")).lower()
            ]
        return {
            "total": payload["total"],
            "filtered_count": len(items),
            "ready_count": payload["ready_count"],
            "gap_count": payload["gap_count"],
            "mean_score": payload["mean_score"],
            "roi_baseline": payload["roi_baseline"],
            "skus": items[:limit],
        }

    @application.get("/sql/queries", tags=["Analytics"])
    def sql_queries(request: Request):
        app_cfg: Settings = request.app.state.settings
        blocks = getattr(request.app.state, "sql_blocks_cache", None)
        if blocks is None:
            blocks = _load_sql_blocks(app_cfg.analytics_sql_path)
            request.app.state.sql_blocks_cache = blocks
        items = []
        for idx, meta in enumerate(SQL_QUERY_META):
            items.append(
                {
                    **meta,
                    "sql": blocks[idx] if idx < len(blocks) else "",
                }
            )
        bundle = getattr(request.app.state, "classifier_bundle", None) or {}
        metrics = bundle.get("metrics", {})
        return {
            "queries": items,
            "model_diagnostics": {
                "feature_importance": bundle.get("feature_importance", {}),
                "confusion_matrix": metrics.get("confusion_matrix", []),
                "label_order": metrics.get("label_order", []),
                "macro_f1": metrics.get("macro_f1"),
                "stealth_scraper_recall": metrics.get("stealth_scraper_recall"),
                "human_false_positive_rate": metrics.get("human_false_positive_rate"),
                "train_seconds": metrics.get("train_seconds"),
            },
        }

    @application.post("/sql/run", tags=["Analytics"])
    def sql_run(request: Request, body: SqlRunRequest):
        app_cfg: Settings = request.app.state.settings
        if not app_cfg.duckdb_path.exists():
            raise HTTPException(status_code=503, detail="DuckDB database not found.")

        if body.query_id:
            idx = int(body.query_id[1:]) - 1
            queries = _load_sql_queries(app_cfg.analytics_sql_path)
            if idx < 0 or idx >= len(queries):
                raise HTTPException(status_code=404, detail=f"Unknown query_id: {body.query_id}")
            exec_sql = queries[idx]
            qid = body.query_id
        else:
            exec_sql = _validate_readonly_sql(body.sql or "")
            qid = "CUSTOM"

        t0 = time.perf_counter()
        try:
            with duckdb.connect(str(app_cfg.duckdb_path), read_only=True) as con:
                df = con.execute(exec_sql).fetchdf()
        except duckdb.Error as exc:
            raise HTTPException(status_code=400, detail=f"DuckDB query error: {exc}") from exc
        exec_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        truncated = len(df) > body.limit
        trimmed = df.head(body.limit)
        return {
            "query_id": qid,
            "execution_ms": exec_ms,
            "row_count": int(len(df)),
            "returned_rows": int(len(trimmed)),
            "truncated": truncated,
            "columns": list(trimmed.columns),
            "rows": _json_safe_records(trimmed),
        }

    return application


app = create_app()


def main() -> None:
    import uvicorn

    host = os.getenv("API_HOST", "127.0.0.1")
    port = int(os.getenv("API_PORT", "8000"))
    uvicorn.run("src.api:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
