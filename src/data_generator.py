"""High-speed synthetic data generator for Agentic Commerce Defense & Conversion Engine.

Generates and persists two relational tables in local DuckDB (``data/commerce.duckdb``):
  - ``product_catalog`` (500 Indian retail SKUs; 40% deliberately incomplete/messy)
  - ``web_traffic_logs`` (50,000 realistic e-commerce clickstream rows across
    Human_Shopper, Hostile_Scraper, and Friendly_AI_Agent segments)

Architecture note (zero-lag SLA < 3s):
  NumPy generates purely numeric/boolean/timestamp columns for traffic logs, then
  DuckDB's vectorized C++ engine materializes formatted string identifiers,
  endpoints, user agents, and IP hashes during bulk load—avoiding Python object
  string scanning overhead completely.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

import duckdb
import numpy as np
import pandas as pd

# Allow running directly as `python src/data_generator.py` without package install.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, get_settings

# Fixed UTC anchor keeps generated cohorts deterministic and reproducible.
WINDOW_END_NS = np.datetime64("2026-12-20T00:00:00", "ns").astype(np.int64)
WINDOW_SECONDS = 14 * 24 * 3600
WINDOW_START_NS = WINDOW_END_NS - WINDOW_SECONDS * 1_000_000_000

# Segment codes shared between NumPy staging and DuckDB dimension lookup.
SEG_HUMAN = 0
SEG_SCRAPER = 1
SEG_AI = 2

# Endpoint template codes materialized inside DuckDB.
EP_HOME = 0
EP_PRODUCT = 1
EP_PRODUCT_REVIEWS = 2
EP_CATEGORY = 3
EP_SEARCH = 4
EP_CART_ADD = 5
EP_CHECKOUT = 6
EP_AI_SPECS = 7
EP_AI_JSONLD = 8

CATEGORY_SLUGS = ("electronics", "kitchen", "apparel", "groceries")

# Realistic Indian retail catalog definitions by category.
# Dirty-ratio weights yield exact 40.0% across 500 SKUs: (35+45+55+65)/500 = 0.40.
CATEGORY_SPECS: Dict[str, Dict[str, Any]] = {
    "Electronics": {
        "dirty_share_weight": 0.70,  # 28% messy at 40% overall
        "brands": [
            "boAt", "Noise", "OnePlus", "Samsung", "Realme",
            "Xiaomi", "Zebronics", "Portronics", "Fire-Boltt", "Sony",
            "JBL", "Philips", "Boult", "Anker", "Lenovo",
        ],
        "templates": [
            ("Airdopes True Wireless Earbuds", 999, 6999, "Bluetooth 5.3", "180g"),
            ("AMOLED Calling Smartwatch", 1499, 12999, "Bluetooth 5.3", "46g"),
            ("20000mAh PD Power Bank", 1199, 3499, "USB-C / USB-A", "410g"),
            ("Portable Bluetooth Speaker 16W", 899, 7999, "Bluetooth 5.3 / AUX", "540g"),
            ("65W GaN Fast Wall Charger", 999, 2999, "USB-C PD 3.0", "125g"),
            ("ANC Wireless Neckband", 799, 2499, "Bluetooth 5.2", "34g"),
            ("Surround Gaming Headset", 1499, 5999, "3.5mm / USB", "320g"),
            ("7-in-1 USB-C Multiport Hub", 999, 3999, "USB-C / HDMI 4K", "85g"),
            ("Compact Mechanical Keyboard", 2499, 6999, "USB-C / 2.4GHz", "780g"),
            ("Full HD Car Dash Camera", 2999, 8999, "Wi-Fi / microSD", "110g"),
        ],
        "colors": ["Obsidian Black", "Arctic Blue", "Champagne Gold", "Graphite Grey", "Crimson Red"],
        "origin": ["India", "China", "Vietnam"],
    },
    "Kitchen": {
        "dirty_share_weight": 0.90,  # 36% messy at 40% overall
        "brands": [
            "Prestige", "Hawkins", "Bajaj", "Butterfly", "Pigeon",
            "Milton", "Borosil", "Wonderchef", "Sujata", "Havells",
            "Cello", "Kent", "Agaro", "Glen", "Philips",
        ],
        "templates": [
            ("Stainless Steel Pressure Cooker 5L", 1499, 3999, "5 Litre", "304 Stainless Steel", 0),
            ("Heavy-Duty Mixer Grinder 750W", 2499, 6499, "3 Jars", "ABS Body / SS Blades", 750),
            ("Digital Induction Cooktop 2000W", 1599, 4499, "Single Zone", "Ceramic Crystal Glass", 2000),
            ("Non-Stick Kadhai with Glass Lid", 799, 2499, "3.2 Litre", "Hard Anodised Aluminium", 0),
            ("Thermosteel Insulated Flask 1L", 499, 1499, "1 Litre", "Double-Wall Steel", 0),
            ("Digital Air Fryer 4.5L", 3999, 9999, "4.5 Litre", "Stainless Steel / Non-Stick", 1500),
            ("Borosilicate Mixing Bowl Set", 599, 1799, "3-Piece Set", "Borosilicate Glass", 0),
            ("Cordless Electric Kettle 1.5L", 699, 1999, "1.5 Litre", "Stainless Steel", 1500),
            ("Tri-Ply Fry Pan 24cm", 1099, 2899, "24 cm", "Tri-Ply Stainless Steel", 0),
            ("Airtight Masala Dabba 7-Cup", 399, 1199, "7 Compartments", "Food-Grade Steel", 0),
        ],
        "colors": ["Brushed Silver", "Matte Black", "Copper Bronze", "Cherry Red", "Slate Grey"],
        "origin": ["India"],
    },
    "Apparel": {
        "dirty_share_weight": 1.10,  # 44% messy at 40% overall
        "brands": [
            "Fabindia", "Raymond", "Allen Solly", "Peter England", "Biba",
            "W for Woman", "Manyavar", "Libas", "U.S. Polo Assn.", "Van Heusen",
            "Jockey", "Aurelia", "Levis", "Woodland", "Roadster",
        ],
        "templates": [
            ("Straight Cotton Kurta Set", 1199, 3999, "100% Cambric Cotton", "Regular Fit", "Festive / Casual"),
            ("Slim Fit Oxford Shirt", 999, 2799, "100% Combed Cotton", "Slim Fit", "Smart Casual / Office"),
            ("Stretch Tapered Chino Trousers", 1199, 2999, "98% Cotton 2% Elastane", "Tapered Fit", "Office / Casual"),
            ("Block-Print Anarkali Dress", 1499, 4499, "Pure Cotton Mulmul", "Flared Fit", "Festive / Daytime"),
            ("Classic Pique Polo T-Shirt", 599, 1899, "100% Breathable Cotton", "Regular Fit", "Casual / Weekend"),
            ("Mid-Rise Stretch Denim Jeans", 1599, 4299, "Cotton Elastane Denim", "Slim Straight", "Everyday"),
            ("Handloom Linen Nehru Jacket", 2499, 6499, "Pure Handloom Linen", "Tailored Fit", "Wedding / Festive"),
            ("Crewneck Fleece Sweatshirt", 899, 2499, "Cotton Poly Fleece", "Relaxed Fit", "Winter Casual"),
            ("Combed Cotton Lounge Pants", 599, 1499, "100% Combed Cotton", "Relaxed Fit", "Athleisure / Home"),
            ("Chanderi Silk Blend Stole", 799, 2699, "Silk Cotton Blend", "Free Size", "Festive / Ethnic"),
        ],
        "colors": ["Indigo Navy", "Ivory White", "Sage Green", "Maroon Rust", "Mustard Ochre", "Charcoal"],
        "origin": ["India"],
    },
    "Groceries": {
        "dirty_share_weight": 1.30,  # 52% messy at 40% overall
        "brands": [
            "Tata Sampann", "Aashirvaad", "Fortune", "Amul", "Dabur",
            "MTR", "Haldiram's", "Saffola", "Patanjali", "Britannia",
            "Catch", "MDH", "Organic India", "Tata Tea", "Nestle",
        ],
        "templates": [
            ("Unpolished Toor Dal 1kg", 149, 249, "1 kg", 12, "Vegetarian"),
            ("Chakki Fresh MP Atta 5kg", 229, 349, "5 kg", 4, "Vegetarian"),
            ("Cold-Pressed Kachi Ghani Mustard Oil 1L", 169, 299, "1 L", 9, "Vegan"),
            ("A2 Pure Cow Ghee 500ml", 299, 499, "500 ml", 9, "Vegetarian"),
            ("Whole Garam Masala & Spice Combo", 199, 599, "400 g", 12, "Vegan"),
            ("Assam Gold Leaf Tea 500g", 249, 449, "500 g", 12, "Vegan"),
            ("Raw Multiflora Forest Honey 500g", 229, 429, "500 g", 18, "Vegetarian"),
            ("California Roasted Almonds 500g", 449, 749, "500 g", 9, "Vegan"),
            ("South Indian Filter Coffee 200g", 179, 349, "200 g", 12, "Vegan"),
            ("Wholegrain Rolled Oats 1kg", 169, 299, "1 kg", 12, "Vegan"),
        ],
        "colors": [],
        "origin": ["India"],
    },
}

MESSY_DESCRIPTIONS = [
    "good quality item. fast delivery. check pic.",
    "BEST PRICE!! limited stock call store",
    "pack of 1 - assorted color <b>Sale</b>",
    "original product, see image for full info",
    "Value combo   no returns after open",
    "new arrival daily use item india",
    "top seller!! buy now offer ends soon",
    "std size genuine brand packing may vary",
    "na - description pending upload",
    "best quality cheap rate order fast",
]

SPARSE_SPECS_SAMPLES = [
    "{}",
    "{}",
    "{}",
    "{}",
    '{"misc":"assorted"}',
    '{"wt":"approx"}',
    '{"note":"std pack"}',
    '{"info":"see photo"}',
    '{"color":"mix"}',
]

HUMAN_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15",
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.122 Mobile Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.2592.81",
]

SCRAPER_USER_AGENTS = [
    "python-requests/2.31.0",
    "Scrapy/2.11.2 (+https://scrapy.org)",
    "curl/8.5.0",
    "Go-http-client/2.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 HeadlessChrome/124.0.6367.91 Safari/537.36",
    "Wget/1.21.4 (linux-gnu)",
    # Stealth spoofed browser UAs (~25% of pool) defeat naive UA-only blocking.
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]

AI_AGENT_USER_AGENTS = [
    "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; ChatGPT-User/1.0; +https://openai.com/bot",
    "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; PerplexityBot/1.0; +https://perplexity.ai/perplexitybot",
    "Mozilla/5.0 (compatible; OAI-SearchBot/1.0; +https://openai.com/searchbot)",
    "AmazonRufus/1.0 (ShoppingAssistant; +https://amazon.com/rufus)",
]

ALL_USER_AGENTS = HUMAN_USER_AGENTS + SCRAPER_USER_AGENTS + AI_AGENT_USER_AGENTS
HUMAN_UA_RANGE = (0, len(HUMAN_USER_AGENTS))
SCRAPER_UA_RANGE = (len(HUMAN_USER_AGENTS), len(HUMAN_USER_AGENTS) + len(SCRAPER_USER_AGENTS))
AI_UA_RANGE = (
    len(HUMAN_USER_AGENTS) + len(SCRAPER_USER_AGENTS),
    len(ALL_USER_AGENTS),
)

HUMAN_HOUR_WEIGHTS = np.array(
    [
        0.010, 0.006, 0.005, 0.004, 0.005, 0.009,
        0.018, 0.028, 0.042, 0.056, 0.068, 0.072,
        0.066, 0.052, 0.045, 0.044, 0.048, 0.058,
        0.068, 0.078, 0.082, 0.068, 0.045, 0.023,
    ],
    dtype=np.float64,
)
HUMAN_HOUR_WEIGHTS /= HUMAN_HOUR_WEIGHTS.sum()

AI_HOUR_WEIGHTS = np.array(
    [
        0.032, 0.030, 0.028, 0.028, 0.030, 0.034,
        0.038, 0.042, 0.046, 0.049, 0.051, 0.052,
        0.050, 0.048, 0.047, 0.046, 0.045, 0.046,
        0.047, 0.048, 0.046, 0.042, 0.039, 0.036,
    ],
    dtype=np.float64,
)
AI_HOUR_WEIGHTS /= AI_HOUR_WEIGHTS.sum()


@dataclass(frozen=True)
class GenerationSummary:
    """Metadata summary returned after persisting DuckDB tables."""

    duckdb_path: Path
    product_rows: int
    dirty_sku_count: int
    traffic_rows: int
    elapsed_seconds: float
    segment_counts: Dict[str, int]


def _compute_dirty_counts(
    total_skus: int,
    categories: Tuple[str, ...],
    dirty_ratio: float,
) -> Dict[str, int]:
    """Allocate per-category dirty SKU counts summing exactly to target total."""
    base_per_cat, extra = divmod(total_skus, len(categories))
    caps = [base_per_cat + (1 if idx < extra else 0) for idx in range(len(categories))]
    target_dirty_total = int(round(total_skus * dirty_ratio))

    weights = np.array([CATEGORY_SPECS[c]["dirty_share_weight"] for c in categories])
    weights = weights / weights.sum()
    raw = weights * target_dirty_total
    counts = np.minimum(np.floor(raw).astype(int), caps)

    remainder = target_dirty_total - int(counts.sum())
    order = np.argsort(-(raw - np.floor(raw)))
    for idx in order:
        if remainder <= 0:
            break
        if counts[idx] < caps[idx]:
            counts[idx] += 1
            remainder -= 1
    if remainder > 0:
        for idx, cap in enumerate(caps):
            take = min(cap - int(counts[idx]), remainder)
            counts[idx] += take
            remainder -= take
            if remainder <= 0:
                break

    return {cat: int(cnt) for cat, cnt in zip(categories, counts)}


def generate_product_catalog(
    rng: np.random.Generator,
    total_skus: int,
    categories: Tuple[str, ...],
    dirty_ratio: float,
) -> Tuple[pd.DataFrame, np.ndarray, np.ndarray, int]:
    """Generate Indian retail catalog and return metadata arrays for traffic linkage."""
    base_per_cat, extra = divmod(total_skus, len(categories))
    dirty_targets = _compute_dirty_counts(total_skus, categories, dirty_ratio)

    rows: List[Dict[str, Any]] = []
    sku_is_ready = np.zeros(total_skus, dtype=bool)
    sku_cat_code = np.zeros(total_skus, dtype=np.int8)
    dirty_sku_count = 0
    sku_counter = 0

    for cat_idx, category in enumerate(categories):
        cat_count = base_per_cat + (1 if cat_idx < extra else 0)
        cfg = CATEGORY_SPECS[category]
        brands = cfg["brands"]
        templates = cfg["templates"]
        colors = cfg["colors"]
        origins = cfg["origin"]

        dirty_count = min(dirty_targets[category], cat_count)
        dirty_mask = np.zeros(cat_count, dtype=bool)
        if dirty_count > 0:
            dirty_mask[rng.choice(cat_count, size=dirty_count, replace=False)] = True

        for i in range(cat_count):
            sku_idx = sku_counter
            sku_counter += 1
            sku_id = f"SKU-{sku_counter:04d}"
            sku_cat_code[sku_idx] = cat_idx

            brand = brands[int(rng.integers(0, len(brands)))]
            tpl = templates[int(rng.integers(0, len(templates)))]
            is_dirty = bool(dirty_mask[i])

            base_name = tpl[0]
            min_price, max_price = tpl[1], tpl[2]
            mrp_inr = max(float(round(rng.uniform(min_price, max_price), -1) - 1.0), float(min_price))
            price_inr = float(max(49.0, round(mrp_inr * (1.0 - float(rng.uniform(0.05, 0.42))), 2)))
            price_inr = min(price_inr, mrp_inr)

            origin = origins[int(rng.integers(0, len(origins)))]
            color = colors[int(rng.integers(0, len(colors)))] if colors else None

            if category == "Electronics":
                connectivity, weight_str = tpl[3], tpl[4]
                model_code = f"{brand[:2].upper()}-{int(rng.integers(100, 999))}"
                warranty = int(rng.choice([6, 12, 18, 24]))
                battery_hrs = int(rng.choice([0, 12, 24, 36, 48, 60]))
                title = f"{brand} {base_name} ({color})"
                clean_desc = (
                    f"{brand} {base_name} ({model_code}) in {color} built for reliable everyday "
                    f"performance across India. Features {connectivity} connectivity, "
                    f"lightweight {weight_str} form factor, and {warranty}-month brand warranty "
                    f"with BIS safety certification."
                )
                clean_specs = {
                    "model": model_code,
                    "warranty_months": warranty,
                    "connectivity": connectivity,
                    "battery_life_hrs": battery_hrs if battery_hrs > 0 else "wired",
                    "weight": weight_str,
                    "color": color,
                    "country_of_origin": origin,
                    "bis_certified": True,
                }
            elif category == "Kitchen":
                capacity, material, wattage = tpl[3], tpl[4], tpl[5]
                warranty = int(rng.choice([12, 24, 36, 60]))
                title = f"{brand} {base_name} - {color}"
                clean_desc = (
                    f"{brand} {base_name} crafted from durable {material} with {capacity} capacity. "
                    f"Engineered for Indian cooking styles with easy-clean finish, sturdy grip, and "
                    f"{warranty}-month manufacturer warranty."
                )
                clean_specs = {
                    "capacity": capacity,
                    "material": material,
                    "warranty_months": warranty,
                    "power_watts": wattage if wattage > 0 else "non-electric",
                    "dishwasher_safe": bool(wattage == 0),
                    "induction_compatible": bool(
                        wattage == 0 and "Glass" not in material and "Flask" not in base_name
                    ),
                    "color": color,
                    "country_of_origin": origin,
                }
            elif category == "Apparel":
                fabric, fit, occasion = tpl[3], tpl[4], tpl[5]
                title = f"{brand} {base_name} - {color}"
                clean_desc = (
                    f"{brand} {base_name} tailored from {fabric} in a comfortable {fit}. "
                    f"Ideal for {occasion.lower()} wear in humid and mild Indian weather. "
                    f"Gentle machine wash cold; do not bleach."
                )
                clean_specs = {
                    "fabric": fabric,
                    "fit": fit,
                    "sizes_available": ["S", "M", "L", "XL", "XXL"],
                    "care_instructions": "Gentle machine wash cold",
                    "occasion": occasion,
                    "color": color,
                    "country_of_origin": origin,
                    "return_window_days": 14,
                }
            else:  # Groceries
                net_weight, shelf_life, dietary = tpl[3], tpl[4], tpl[5]
                title = f"{brand} {base_name}"
                clean_desc = (
                    f"{brand} {base_name} hygienically packed to lock in aroma, freshness, and "
                    f"natural nutrition. {dietary} certified pantry staple with {shelf_life}-month "
                    f"shelf life. Store in a cool, dry airtight container."
                )
                clean_specs = {
                    "net_weight": net_weight,
                    "shelf_life_months": shelf_life,
                    "dietary_type": dietary,
                    "fssai_license": f"100{int(rng.integers(10000000000, 99999999999))}",
                    "allergen_info": "May contain traces of nuts/gluten",
                    "storage_instructions": "Store in a cool, dry place",
                    "packaging_type": "Sealed Food-Grade Pouch",
                    "country_of_origin": origin,
                }

            if is_dirty:
                dirty_sku_count += 1
                if rng.random() < 0.30:
                    title = f"{brand.upper()} {base_name[:20].strip()}"
                description = MESSY_DESCRIPTIONS[int(rng.integers(0, len(MESSY_DESCRIPTIONS)))]
                specs_json = SPARSE_SPECS_SAMPLES[int(rng.integers(0, len(SPARSE_SPECS_SAMPLES)))]
                # ~8% carry misleading has_json_ld=True with empty/broken specs.
                has_json_ld = bool(rng.random() < 0.08)
                sku_is_ready[sku_idx] = False
            else:
                description = clean_desc
                specs_json = json.dumps(clean_specs, ensure_ascii=True, separators=(",", ":"))
                # ~96% ready; remaining ~4% only lack JSON-LD markup.
                has_json_ld = bool(rng.random() < 0.96)
                sku_is_ready[sku_idx] = has_json_ld

            stock_qty = 0 if rng.random() < 0.05 else int(rng.integers(5, 480))
            rows.append(
                {
                    "sku_id": sku_id,
                    "title": title,
                    "brand": brand,
                    "category": category,
                    "price_inr": price_inr,
                    "mrp_inr": mrp_inr,
                    "description": description,
                    "specs_json": specs_json,
                    "has_json_ld": has_json_ld,
                    "stock_qty": stock_qty,
                }
            )

    return pd.DataFrame(rows), sku_is_ready, sku_cat_code, dirty_sku_count


def _build_ip_hash_list(prefix: str, count: int, start_idx: int) -> List[Tuple[int, str]]:
    """Build deterministic (ip_idx, truncated_sha256) dimension entries."""
    return [
        (start_idx + i, hashlib.sha256(f"{prefix}-{i}".encode("ascii")).hexdigest()[:16])
        for i in range(count)
    ]


def _sample_session_lengths(
    rng: np.random.Generator,
    total_events: int,
    low: int,
    high: int,
) -> np.ndarray:
    """Partition ``total_events`` into realistic session lengths summing exactly."""
    if total_events <= 0:
        return np.empty(0, dtype=np.int64)
    avg_len = (low + high) / 2.0
    est_sessions = int(total_events / avg_len * 1.25) + 16
    lengths = rng.integers(low, high + 1, size=est_sessions)
    cumsum = np.cumsum(lengths)
    cutoff = int(np.searchsorted(cumsum, total_events, side="left"))

    while cutoff >= len(lengths):
        extra = rng.integers(low, high + 1, size=max(16, est_sessions // 4))
        lengths = np.concatenate([lengths, extra])
        cumsum = np.cumsum(lengths)
        cutoff = int(np.searchsorted(cumsum, total_events, side="left"))

    selected = lengths[: cutoff + 1].copy()
    prev_sum = int(selected[:-1].sum()) if len(selected) > 1 else 0
    selected[-1] = total_events - prev_sum
    # Prevent degenerate 1-event remainder sessions by rebalancing the final pair.
    if len(selected) >= 2 and selected[-1] < max(2, low):
        combined = int(selected[-2] + selected[-1])
        if combined >= 2 * low:
            half = combined // 2
            selected[-2] = half
            selected[-1] = combined - half
        else:
            selected = selected[:-1]
            selected[-1] = combined
    return selected


def _sample_session_start_ns(
    rng: np.random.Generator,
    n_sessions: int,
    hour_weights: np.ndarray | None,
) -> np.ndarray:
    """Generate session start timestamps (ns since epoch) within the 14-day window."""
    if n_sessions == 0:
        return np.empty(0, dtype=np.int64)
    if hour_weights is None:
        # Scrapers strike in sharp bursts across hotspot windows.
        n_bursts = max(8, min(28, n_sessions // 12))
        burst_centers = rng.integers(60, WINDOW_SECONDS - 600, size=n_bursts)
        assigned = rng.integers(0, n_bursts, size=n_sessions)
        offsets_sec = np.clip(
            burst_centers[assigned] + rng.integers(-180, 180, size=n_sessions),
            0,
            WINDOW_SECONDS - 60,
        )
    else:
        days = rng.integers(0, 14, size=n_sessions)
        hours = rng.choice(24, size=n_sessions, p=hour_weights)
        sub_sec = rng.integers(0, 3600, size=n_sessions)
        offsets_sec = days * 86400 + hours * 3600 + sub_sec
    return WINDOW_START_NS + offsets_sec.astype(np.int64) * 1_000_000_000


def _build_session_timestamps_and_gaps(
    session_lengths: np.ndarray,
    start_ts_ns: np.ndarray,
    intervals_ms: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute exact per-event timestamps, intra-session gaps, and event positions."""
    total_events = int(session_lengths.sum())
    session_starts = np.zeros(len(session_lengths), dtype=np.int64)
    session_starts[1:] = np.cumsum(session_lengths[:-1])

    # Event 0 of every session has gap 0 so stored gaps match LAG(timestamp) exactly.
    gaps_ms = intervals_ms.copy()
    gaps_ms[session_starts] = 0

    pos_in_session = np.arange(total_events, dtype=np.int64) - np.repeat(
        session_starts, session_lengths
    )
    cum_gaps = np.cumsum(gaps_ms, dtype=np.int64)
    prev_cum_at_start = np.where(session_starts > 0, cum_gaps[session_starts - 1], 0)
    elapsed_ms = cum_gaps - np.repeat(prev_cum_at_start, session_lengths)
    timestamps_ns = np.repeat(start_ts_ns, session_lengths) + elapsed_ms * 1_000_000
    return timestamps_ns, gaps_ms.astype(np.int32), pos_in_session


def _generate_traffic_staged(
    rng: np.random.Generator,
    sku_prices: np.ndarray,
    sku_is_ready: np.ndarray,
    sku_cat_code: np.ndarray,
    total_rows: int,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, int]]:
    """Build numeric-only traffic staging frame and small IP hash dimension table."""
    n_skus = len(sku_prices)
    ready_indices = np.flatnonzero(sku_is_ready)
    unready_indices = np.flatnonzero(~sku_is_ready)

    scraper_rows = int(round(total_rows * 0.38))
    ai_rows = int(round(total_rows * 0.14))
    human_rows = total_rows - scraper_rows - ai_rows

    # Compact reusable IP pools (small botnet pool surfaces IP-cluster bursts).
    n_human_ips = max(600, human_rows // 7)
    n_scraper_ips = 42
    n_ai_ips = 28
    ip_rows = (
        _build_ip_hash_list("human-ip", n_human_ips, 0)
        + _build_ip_hash_list("botnet-ip", n_scraper_ips, n_human_ips)
        + _build_ip_hash_list("ai-agent-ip", n_ai_ips, n_human_ips + n_scraper_ips)
    )
    ip_dim_df = pd.DataFrame(ip_rows, columns=["ip_idx", "ip_hash"])

    parts: List[Dict[str, np.ndarray]] = []
    session_offset = 0

    # 1. Human_Shopper
    if human_rows > 0:
        lens = _sample_session_lengths(rng, human_rows, low=3, high=12)
        n_sess = len(lens)
        starts_ns = _sample_session_start_ns(rng, n_sess, HUMAN_HOUR_WEIGHTS)
        raw_gaps = np.clip(
            rng.lognormal(mean=8.85, sigma=0.72, size=human_rows).astype(np.int64),
            1200,
            45000,
        )
        ts_ns, gaps_ms, pos = _build_session_timestamps_and_gaps(lens, starts_ns, raw_gaps)

        sess_idx = np.repeat(np.arange(n_sess, dtype=np.int64), lens)
        sess_sku_idx = rng.integers(0, n_skus, size=n_sess)
        event_sku_idx = rng.integers(0, n_skus, size=human_rows)

        sess_cart = (rng.random(n_sess) < 0.145) & (lens >= 3)
        sess_buy = sess_cart & (rng.random(n_sess) < 0.36)
        cart_event_pos = np.where(sess_buy, lens - 2, lens - 1)
        buy_event_pos = lens - 1
        cart_added = np.repeat(sess_cart, lens) & (pos == np.repeat(cart_event_pos, lens))
        purchased = np.repeat(sess_buy, lens) & (pos == np.repeat(buy_event_pos, lens))

        target_sku_idx = np.where(
            cart_added | purchased | (pos == np.repeat(np.maximum(lens - 3, 0), lens)),
            sess_sku_idx[sess_idx],
            event_sku_idx,
        )
        roll = rng.random(human_rows)
        ep_code = np.where(
            purchased,
            EP_CHECKOUT,
            np.where(
                cart_added,
                EP_CART_ADD,
                np.where(
                    pos == 0,
                    EP_HOME,
                    np.where(
                        roll < 0.52,
                        EP_PRODUCT,
                        np.where(roll < 0.78, EP_CATEGORY, EP_SEARCH),
                    ),
                ),
            ),
        ).astype(np.int8)
        view_mask = (
            np.repeat(sess_cart, lens)
            & (pos == np.repeat(np.maximum(cart_event_pos - 1, 0), lens))
            & (~cart_added)
            & (~purchased)
        )
        ep_code = np.where(view_mask, EP_PRODUCT, ep_code).astype(np.int8)

        cat_code = np.where(
            ep_code == EP_CATEGORY,
            rng.integers(0, 4, size=human_rows),
            sku_cat_code[target_sku_idx],
        ).astype(np.int8)

        payload = np.where(
            purchased | cart_added,
            rng.integers(2500, 14500, size=human_rows),
            np.where(
                pos == 0,
                rng.integers(110000, 240000, size=human_rows),
                rng.integers(65000, 195000, size=human_rows),
            ),
        ).astype(np.int32)

        qty = np.where(
            sku_cat_code[target_sku_idx] == 3,
            rng.integers(1, 4, size=human_rows),
            rng.integers(1, 3, size=human_rows),
        )
        order_val = np.where(purchased, np.round(sku_prices[target_sku_idx] * qty, 2), 0.0)
        sess_ua = rng.integers(HUMAN_UA_RANGE[0], HUMAN_UA_RANGE[1], size=n_sess, dtype=np.int16)
        sess_ip = rng.integers(0, n_human_ips, size=n_sess, dtype=np.int32)

        parts.append(
            {
                "timestamp": ts_ns,
                "session_num": (session_offset + 1 + sess_idx).astype(np.int32),
                "ip_idx": sess_ip[sess_idx],
                "ua_idx": sess_ua[sess_idx],
                "ep_code": ep_code,
                "sku_num": (target_sku_idx + 1).astype(np.int16),
                "cat_code": cat_code,
                "request_interval_ms": gaps_ms,
                "payload_bytes": payload,
                "cart_added": cart_added,
                "purchased": purchased,
                "order_value_inr": order_val,
                "seg_code": np.full(human_rows, SEG_HUMAN, dtype=np.int8),
            }
        )
        session_offset += n_sess

    # 2. Hostile_Scraper
    if scraper_rows > 0:
        lens = _sample_session_lengths(rng, scraper_rows, low=25, high=95)
        n_sess = len(lens)
        starts_ns = _sample_session_start_ns(rng, n_sess, hour_weights=None)
        raw_gaps = rng.integers(15, 145, size=scraper_rows, dtype=np.int64)
        ts_ns, gaps_ms, pos = _build_session_timestamps_and_gaps(lens, starts_ns, raw_gaps)

        sess_idx = np.repeat(np.arange(n_sess, dtype=np.int64), lens)
        start_sku_offset = rng.integers(0, n_skus, size=n_sess)
        target_sku_idx = (start_sku_offset[sess_idx] + pos) % n_skus
        ep_code = np.where(
            rng.random(scraper_rows) < 0.92, EP_PRODUCT, EP_PRODUCT_REVIEWS
        ).astype(np.int8)
        payload = rng.integers(75000, 235000, size=scraper_rows, dtype=np.int32)
        sess_ua = rng.integers(SCRAPER_UA_RANGE[0], SCRAPER_UA_RANGE[1], size=n_sess, dtype=np.int16)
        sess_ip = rng.integers(
            n_human_ips, n_human_ips + n_scraper_ips, size=n_sess, dtype=np.int32
        )

        parts.append(
            {
                "timestamp": ts_ns,
                "session_num": (session_offset + 1 + sess_idx).astype(np.int32),
                "ip_idx": sess_ip[sess_idx],
                "ua_idx": sess_ua[sess_idx],
                "ep_code": ep_code,
                "sku_num": (target_sku_idx + 1).astype(np.int16),
                "cat_code": sku_cat_code[target_sku_idx],
                "request_interval_ms": gaps_ms,
                "payload_bytes": payload,
                "cart_added": np.zeros(scraper_rows, dtype=bool),
                "purchased": np.zeros(scraper_rows, dtype=bool),
                "order_value_inr": np.zeros(scraper_rows, dtype=np.float64),
                "seg_code": np.full(scraper_rows, SEG_SCRAPER, dtype=np.int8),
            }
        )
        session_offset += n_sess

    # 3. Friendly_AI_Agent
    if ai_rows > 0:
        lens = _sample_session_lengths(rng, ai_rows, low=3, high=8)
        n_sess = len(lens)
        starts_ns = _sample_session_start_ns(rng, n_sess, AI_HOUR_WEIGHTS)
        raw_gaps = rng.integers(260, 1750, size=ai_rows, dtype=np.int64)
        ts_ns, gaps_ms, pos = _build_session_timestamps_and_gaps(lens, starts_ns, raw_gaps)

        sess_idx = np.repeat(np.arange(n_sess, dtype=np.int64), lens)
        pick_ready = rng.random(n_sess) < 0.78
        if len(ready_indices) == 0:
            sess_sku_idx = rng.integers(0, n_skus, size=n_sess)
        elif len(unready_indices) == 0:
            sess_sku_idx = rng.choice(ready_indices, size=n_sess, replace=True)
        else:
            sess_sku_idx = np.where(
                pick_ready,
                rng.choice(ready_indices, size=n_sess, replace=True),
                rng.choice(unready_indices, size=n_sess, replace=True),
            )
        event_sku_idx = np.where(
            rng.random(ai_rows) < 0.65,
            sess_sku_idx[sess_idx],
            rng.integers(0, n_skus, size=ai_rows),
        )

        sess_is_ready = sku_is_ready[sess_sku_idx]
        sess_cart = (rng.random(n_sess) < np.where(sess_is_ready, 0.36, 0.08)) & (lens >= 3)
        sess_buy = sess_cart & (rng.random(n_sess) < np.where(sess_is_ready, 0.62, 0.22))
        cart_event_pos = np.where(sess_buy, lens - 2, lens - 1)
        buy_event_pos = lens - 1
        cart_added = np.repeat(sess_cart, lens) & (pos == np.repeat(cart_event_pos, lens))
        purchased = np.repeat(sess_buy, lens) & (pos == np.repeat(buy_event_pos, lens))

        final_sku_idx = np.where(cart_added | purchased, sess_sku_idx[sess_idx], event_sku_idx)
        final_is_ready = sku_is_ready[final_sku_idx]
        roll = rng.random(ai_rows)
        spec_ep = np.where(
            final_is_ready,
            np.where(roll < 0.62, EP_AI_SPECS, EP_AI_JSONLD),
            EP_PRODUCT,
        )
        ep_code = np.where(
            purchased,
            EP_CHECKOUT,
            np.where(cart_added, EP_CART_ADD, spec_ep),
        ).astype(np.int8)

        payload = np.where(
            purchased | cart_added,
            rng.integers(1400, 5200, size=ai_rows),
            np.where(
                final_is_ready,
                rng.integers(1800, 10800, size=ai_rows),
                rng.integers(42000, 92000, size=ai_rows),
            ),
        ).astype(np.int32)

        qty = rng.integers(1, 3, size=ai_rows)
        order_val = np.where(purchased, np.round(sku_prices[final_sku_idx] * qty, 2), 0.0)
        sess_ua = rng.integers(AI_UA_RANGE[0], AI_UA_RANGE[1], size=n_sess, dtype=np.int16)
        sess_ip = rng.integers(
            n_human_ips + n_scraper_ips,
            n_human_ips + n_scraper_ips + n_ai_ips,
            size=n_sess,
            dtype=np.int32,
        )

        parts.append(
            {
                "timestamp": ts_ns,
                "session_num": (session_offset + 1 + sess_idx).astype(np.int32),
                "ip_idx": sess_ip[sess_idx],
                "ua_idx": sess_ua[sess_idx],
                "ep_code": ep_code,
                "sku_num": (final_sku_idx + 1).astype(np.int16),
                "cat_code": sku_cat_code[final_sku_idx],
                "request_interval_ms": gaps_ms,
                "payload_bytes": payload,
                "cart_added": cart_added,
                "purchased": purchased,
                "order_value_inr": order_val,
                "seg_code": np.full(ai_rows, SEG_AI, dtype=np.int8),
            }
        )

    merged = {
        key: np.concatenate([chunk[key] for chunk in parts]) for key in parts[0]
    }
    # Pre-sort on raw int64 arrays for columnar zone-map locality and zero SQL sort cost.
    sort_order = np.lexsort((merged["session_num"], merged["timestamp"]))
    merged = {key: arr[sort_order] for key, arr in merged.items()}
    merged["event_num"] = np.arange(1, len(sort_order) + 1, dtype=np.int32)
    merged["timestamp"] = pd.to_datetime(merged["timestamp"], unit="ns")
    staged_df = pd.DataFrame(merged)
    seg_counts = {
        "Friendly_AI_Agent": ai_rows,
        "Hostile_Scraper": scraper_rows,
        "Human_Shopper": human_rows,
    }
    return staged_df, ip_dim_df, seg_counts


def persist_to_duckdb(
    duckdb_path: Path,
    catalog_df: pd.DataFrame,
    traffic_staged_df: pd.DataFrame,
    ip_dim_df: pd.DataFrame,
) -> None:
    """Bulk-materialize relational tables into DuckDB using vectorized SQL."""
    duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    # Build into a fresh staging file and atomically swap to prevent free-list bloat.
    tmp_path = duckdb_path.with_name(f"{duckdb_path.name}.tmp")
    tmp_path.unlink(missing_ok=True)

    ua_dim_df = pd.DataFrame(
        [(idx, ua) for idx, ua in enumerate(ALL_USER_AGENTS)],
        columns=["ua_idx", "user_agent"],
    )
    sku_dim_df = pd.DataFrame(
        [(idx + 1, f"SKU-{idx + 1:04d}") for idx in range(len(catalog_df))],
        columns=["sku_num", "sku_id"],
    )

    with duckdb.connect(str(tmp_path)) as con:
        con.register("catalog_stage", catalog_df)
        con.register("traffic_stage", traffic_staged_df)
        con.register("ip_dim", ip_dim_df)
        con.register("ua_dim", ua_dim_df)
        con.register("sku_dim", sku_dim_df)

        con.execute("DROP TABLE IF EXISTS web_traffic_logs")
        con.execute("DROP TABLE IF EXISTS product_catalog")

        con.execute(
            """
            CREATE TABLE product_catalog AS
            SELECT
                sku_id,
                title,
                brand,
                category,
                price_inr,
                mrp_inr,
                description,
                CAST(specs_json AS JSON) AS specs_json,
                has_json_ld,
                CAST(stock_qty AS INTEGER) AS stock_qty
            FROM catalog_stage
            """
        )

        # Materialize formatted strings inside DuckDB C++ engine (input pre-sorted).
        con.execute(
            """
            CREATE TABLE web_traffic_logs AS
            SELECT
                'EVT-' || lpad(CAST(s.event_num AS VARCHAR), 6, '0') AS event_id,
                s.timestamp,
                'SES-' || lpad(CAST(s.session_num AS VARCHAR), 6, '0') AS session_id,
                i.ip_hash,
                u.user_agent,
                CASE s.ep_code
                    WHEN 0 THEN '/'
                    WHEN 1 THEN '/product/' || k.sku_id
                    WHEN 2 THEN '/product/' || k.sku_id || '/reviews'
                    WHEN 3 THEN '/category/' || CASE s.cat_code
                        WHEN 0 THEN 'electronics'
                        WHEN 1 THEN 'kitchen'
                        WHEN 2 THEN 'apparel'
                        ELSE 'groceries'
                    END
                    WHEN 4 THEN '/search?q=' || CASE s.cat_code
                        WHEN 0 THEN 'electronics'
                        WHEN 1 THEN 'kitchen'
                        WHEN 2 THEN 'apparel'
                        ELSE 'groceries'
                    END
                    WHEN 5 THEN '/cart/add'
                    WHEN 6 THEN '/checkout'
                    WHEN 7 THEN '/api/v1/product/' || k.sku_id || '/specs'
                    ELSE '/product/' || k.sku_id || '/schema.jsonld'
                END AS endpoint,
                CAST(s.request_interval_ms AS INTEGER) AS request_interval_ms,
                CAST(s.payload_bytes AS INTEGER) AS payload_bytes,
                s.cart_added,
                s.purchased,
                s.order_value_inr,
                CASE s.seg_code
                    WHEN 0 THEN 'Human_Shopper'
                    WHEN 1 THEN 'Hostile_Scraper'
                    ELSE 'Friendly_AI_Agent'
                END AS traffic_type
            FROM traffic_stage s
            INNER JOIN ip_dim i ON s.ip_idx = i.ip_idx
            INNER JOIN ua_dim u ON s.ua_idx = u.ua_idx
            INNER JOIN sku_dim k ON s.sku_num = k.sku_num
            """
        )

        # Keep ART PK on dimension table only; append-only fact logs rely on sorted zone maps.
        con.execute("ALTER TABLE product_catalog ADD PRIMARY KEY (sku_id)")

    tmp_path.replace(duckdb_path)


def build_database(settings: Settings | None = None) -> GenerationSummary:
    """Generate both datasets and write them to DuckDB, returning execution metrics."""
    cfg = settings or get_settings()
    t0 = time.perf_counter()

    rng = np.random.default_rng(cfg.random_seed)
    catalog_df, sku_is_ready, sku_cat_code, dirty_sku_count = generate_product_catalog(
        rng=rng,
        total_skus=cfg.total_sku_rows,
        categories=cfg.categories,
        dirty_ratio=cfg.dirty_sku_ratio,
    )
    sku_prices = catalog_df["price_inr"].to_numpy(dtype=np.float64)
    traffic_staged_df, ip_dim_df, seg_counts = _generate_traffic_staged(
        rng=rng,
        sku_prices=sku_prices,
        sku_is_ready=sku_is_ready,
        sku_cat_code=sku_cat_code,
        total_rows=cfg.total_traffic_rows,
    )
    persist_to_duckdb(cfg.duckdb_path, catalog_df, traffic_staged_df, ip_dim_df)

    elapsed = time.perf_counter() - t0
    return GenerationSummary(
        duckdb_path=cfg.duckdb_path,
        product_rows=len(catalog_df),
        dirty_sku_count=dirty_sku_count,
        traffic_rows=len(traffic_staged_df),
        elapsed_seconds=elapsed,
        segment_counts=seg_counts,
    )


def main() -> None:
    summary = build_database()
    print(f"Database created: {summary.duckdb_path}")
    print(
        f"product_catalog: {summary.product_rows:,} rows "
        f"({summary.dirty_sku_count} incomplete/messy SKUs)"
    )
    print(f"web_traffic_logs: {summary.traffic_rows:,} rows -> {summary.segment_counts}")
    print(f"Completed in {summary.elapsed_seconds:.3f}s")


if __name__ == "__main__":
    main()
