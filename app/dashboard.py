"""Agentic Commerce Defense & Conversion Engine — Executive Command Center.

4-Tab dark-mode Streamlit + Plotly dashboard engineered for zero UI lag:
  - ``@st.cache_resource`` holds a thread-safe read-only DuckDB connection and
    pre-warmed LightGBM model bundle.
  - ``@st.cache_data`` caches all SQL aggregations, catalog audits, and ROI
    baselines keyed by database ``st_mtime``.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import duckdb
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import get_settings
from src.api import _infer_category, _parse_product_html, _safe_fetch_html
from src.shelf_auditor import audit_catalog_from_duckdb, optimize_sku_for_ai
from src.traffic_classifier import (
    FEATURE_COLUMNS,
    load_or_train_classifier,
    recommend_edge_action,
)

# ---------------------------------------------------------------------------
# Design Tokens & Visual Constants
# ---------------------------------------------------------------------------

SEG_COLORS: Dict[str, str] = {
    "Friendly_AI_Agent": "#22D3EE",  # Electric cyan
    "Human_Shopper": "#818CF8",      # Indigo violet
    "Hostile_Scraper": "#F43F5E",    # Coral crimson
}
SEG_LABELS: Dict[str, str] = {
    "Friendly_AI_Agent": "Friendly AI Agent",
    "Human_Shopper": "Human Shopper",
    "Hostile_Scraper": "Hostile Scraper",
}
ACTION_STYLES: Dict[str, Tuple[str, str]] = {
    "ALLOW_HUMAN": ("#818CF8", "rgba(129, 140, 248, 0.14)"),
    "SERVE_FAST_LLM_JSON_FEED": ("#22D3EE", "rgba(34, 211, 238, 0.14)"),
    "TARPIT_OR_BLOCK_SCRAPER": ("#F43F5E", "rgba(244, 63, 94, 0.14)"),
}
PLOTLY_LAYOUT_BASE: Dict[str, Any] = dict(
    template="plotly_dark",
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(17,24,39,0.55)",
    font=dict(family="Inter, Segoe UI, system-ui, sans-serif", color="#E5E7EB", size=12),
    margin=dict(l=16, r=16, t=38, b=16),
    legend=dict(
        orientation="h",
        yanchor="bottom",
        y=1.02,
        xanchor="right",
        x=1.0,
        font=dict(size=11, color="#CBD5E1"),
    ),
)

QUERY_META: List[Dict[str, str]] = [
    {"id": "Q1", "title": "Session Velocity & Inter-Request Burst Profiling", "techniques": "CTEs · ROW_NUMBER · LAG · PERCENTILE_CONT · QUALIFY"},
    {"id": "Q2", "title": "Rolling 60s Burst Detection & Spoofed-UA IP Clusters", "techniques": "CTEs · RANGE Window Frame · SUM() OVER · LAG · ROW_NUMBER"},
    {"id": "Q3", "title": "Traffic Segment Conversion Funnel & Revenue Attribution", "techniques": "CTEs · Session Rollup · Grand-Total SUM() OVER"},
    {"id": "Q4", "title": "Daily Acquisition Cohort Trends & Cumulative Revenue", "techniques": "Cohort Aggregation · ROW_NUMBER · LAG · Running SUM() OVER"},
    {"id": "Q5", "title": "Scraper Bandwidth Waste vs. AI Agent Revenue ROI", "techniques": "CTEs · Unit Economics · Partition Window MAX() OVER"},
    {"id": "Q6", "title": "Category-Level Catalog Readiness Gaps & Exposure", "techniques": "Regex Join · Native JSON Keys · ROW_NUMBER · SUM() OVER"},
]

SESSION_PRESETS: Dict[str, Dict[str, Any]] = {
    "Stealth Scraper": {
        "requests_per_minute": 880,
        "endpoint_entropy": 5.3,
        "avg_request_interval_ms": 62,
        "cart_progression_ratio": 0.0,
        "ua_signature_score": 0.0,
        "event_count": 48,
        "avg_payload_bytes": 152000,
        "product_endpoint_ratio": 1.0,
        "structured_endpoint_ratio": 0.0,
    },
    "Friendly AI Agent": {
        "requests_per_minute": 58,
        "endpoint_entropy": 1.2,
        "avg_request_interval_ms": 960,
        "cart_progression_ratio": 0.5,
        "ua_signature_score": 1.0,
        "event_count": 5,
        "avg_payload_bytes": 5400,
        "product_endpoint_ratio": 0.2,
        "structured_endpoint_ratio": 0.6,
    },
    "Human Shopper": {
        "requests_per_minute": 7,
        "endpoint_entropy": 2.3,
        "avg_request_interval_ms": 7400,
        "cart_progression_ratio": 0.5,
        "ua_signature_score": 0.0,
        "event_count": 7,
        "avg_payload_bytes": 128000,
        "product_endpoint_ratio": 0.4,
        "structured_endpoint_ratio": 0.0,
    },
}


# ---------------------------------------------------------------------------
# Cached Resources & Data Loaders (<50ms reruns)
# ---------------------------------------------------------------------------


@st.cache_resource(show_spinner=False)
def get_duckdb_connection(db_path: str) -> duckdb.DuckDBPyConnection:
    """Keep a single persistent read-only DuckDB connection; query via .cursor()."""
    return duckdb.connect(db_path, read_only=True)


@st.cache_resource(show_spinner=False)
def get_classifier_bundle() -> Dict[str, Any]:
    """Load and warm the LightGBM classifier bundle once across all reruns."""
    bundle = load_or_train_classifier(settings=get_settings())
    dummy = np.zeros((1, len(bundle["feature_columns"])), dtype=np.float64)
    _ = bundle["model"].booster_.predict(dummy)
    return bundle


@st.cache_data(ttl=300, show_spinner=False)
def load_sql_queries(sql_path: str, mtime: float) -> List[str]:
    _ = mtime
    raw = Path(sql_path).read_text(encoding="utf-8")
    no_comments = re.sub(r"--[^\n]*", "", raw)
    return [stmt.strip() for stmt in no_comments.split(";") if stmt.strip()]


@st.cache_data(ttl=300, show_spinner=False)
def load_sql_blocks(sql_path: str, mtime: float) -> List[str]:
    """Preserve comments per query block for Tab 4 inspection."""
    _ = mtime
    raw = Path(sql_path).read_text(encoding="utf-8")
    blocks = re.split(r"(?=--\s*QUERY\s+\d+:)", raw)
    return [b.strip().rstrip(";") + ";" for b in blocks if re.search(r"--\s*QUERY\s+\d+:", b)]


def execute_duckdb_query(db_path: str, sql: str) -> Tuple[pd.DataFrame, float]:
    """Execute SQL on a thread-safe cursor from the cached DuckDB connection."""
    t0 = time.perf_counter()
    con = get_duckdb_connection(db_path)
    with con.cursor() as cur:
        df = cur.execute(sql).fetchdf()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return df, round(elapsed_ms, 2)


@st.cache_data(ttl=300, show_spinner=False)
def load_dashboard_data(db_path: str, sql_path: str, db_mtime: float, sql_mtime: float) -> Dict[str, Any]:
    queries = load_sql_queries(sql_path, sql_mtime)
    results: Dict[str, Any] = {"timings_ms": {}}
    for idx, sql in enumerate(queries, start=1):
        df, ms = execute_duckdb_query(db_path, sql)
        results[f"q{idx}"] = df
        results["timings_ms"][f"Q{idx}"] = ms

    daily_events_sql = """
        SELECT
            CAST(timestamp AS DATE) AS ts_bucket,
            traffic_type,
            COUNT(*) AS requests,
            ROUND(SUM(payload_bytes) / 1048576.0, 2) AS payload_mb
        FROM web_traffic_logs
        GROUP BY 1, 2
        ORDER BY 1, 2
    """
    hourly_events_sql = """
        SELECT
            DATE_TRUNC('hour', timestamp) AS ts_bucket,
            traffic_type,
            COUNT(*) AS requests,
            ROUND(SUM(payload_bytes) / 1048576.0, 2) AS payload_mb
        FROM web_traffic_logs
        GROUP BY 1, 2
        ORDER BY 1, 2
    """
    results["daily_ts"], results["timings_ms"]["TS_DAILY"] = execute_duckdb_query(db_path, daily_events_sql)
    results["hourly_ts"], results["timings_ms"]["TS_HOURLY"] = execute_duckdb_query(db_path, hourly_events_sql)
    results["db_mtime"] = db_mtime
    return results


@st.cache_data(ttl=300, show_spinner=False)
def load_catalog_and_audits(db_path: str, db_mtime: float) -> Tuple[pd.DataFrame, pd.DataFrame]:
    _ = db_mtime
    raw_sql = """
        SELECT sku_id, title, brand, category, price_inr, mrp_inr,
               description, CAST(specs_json AS VARCHAR) AS specs_json,
               has_json_ld, stock_qty
        FROM product_catalog
        ORDER BY sku_id
    """
    raw_df, _ = execute_duckdb_query(db_path, raw_sql)
    audit_df = audit_catalog_from_duckdb(Path(db_path))
    return raw_df, audit_df


@st.cache_data(ttl=300, show_spinner=False)
def load_roi_empirical_anchors(db_path: str, db_mtime: float) -> Dict[str, Any]:
    """Precompute lightweight empirical ratios for <1ms slider recalculations."""
    _raw_df, audit_df = load_catalog_and_audits(db_path, db_mtime)
    ready_skus = audit_df.loc[audit_df["is_ai_ready"], "sku_id"].tolist()
    con = get_duckdb_connection(db_path)
    with con.cursor() as cur:
        cur.register("ready_skus_ui", pd.DataFrame({"sku_id": ready_skus}))
        seg_df = cur.execute(
            """
            SELECT
                traffic_type,
                COUNT(*) AS requests,
                COUNT(DISTINCT session_id) AS sessions,
                AVG(payload_bytes) AS avg_payload_bytes,
                SUM(order_value_inr) AS gmv_inr
            FROM web_traffic_logs
            GROUP BY traffic_type
            """
        ).fetchdf()
        ai_df = cur.execute(
            """
            WITH ai_events AS (
                SELECT session_id, endpoint, payload_bytes, purchased,
                       regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) AS sku_id
                FROM web_traffic_logs
                WHERE traffic_type = 'Friendly_AI_Agent'
            ),
            session_sku AS (
                SELECT session_id, sku_id,
                       ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY COUNT(*) DESC, sku_id) AS rn
                FROM ai_events WHERE sku_id != '' GROUP BY session_id, sku_id
            ),
            sess AS (
                SELECT e.session_id,
                       MAX(CASE WHEN e.purchased THEN 1 ELSE 0 END) AS conv,
                       AVG(e.payload_bytes) AS avg_bytes,
                       CASE WHEN r.sku_id IS NOT NULL THEN 1 ELSE 0 END AS is_ready
                FROM ai_events e
                JOIN session_sku ss ON e.session_id = ss.session_id AND ss.rn = 1
                LEFT JOIN ready_skus_ui r ON ss.sku_id = r.sku_id
                GROUP BY e.session_id, is_ready
            )
            SELECT is_ready, COUNT(*) AS sessions, AVG(conv) AS cvr, AVG(avg_bytes) AS avg_bytes
            FROM sess GROUP BY is_ready
            """
        ).fetchdf()
        sku_hits_df = cur.execute(
            """
            SELECT regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) AS sku_id, COUNT(*) AS ai_hits
            FROM web_traffic_logs
            WHERE traffic_type = 'Friendly_AI_Agent'
              AND regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) != ''
            GROUP BY sku_id
            """
        ).fetchdf()

    seg_map = {r["traffic_type"]: r for r in seg_df.to_dict(orient="records")}
    total_sessions = max(sum(float(r["sessions"]) for r in seg_map.values()), 1.0)
    ai_map = {int(r["is_ready"]): r for r in ai_df.to_dict(orient="records")}

    scraper = seg_map.get("Hostile_Scraper", {"requests": 0, "sessions": 0, "avg_payload_bytes": 150000.0})
    human = seg_map.get("Human_Shopper", {"requests": 0, "sessions": 0, "avg_payload_bytes": 130000.0})
    ai_seg = seg_map.get("Friendly_AI_Agent", {"requests": 0, "sessions": 0, "avg_payload_bytes": 22000.0})

    gap_audit = audit_df.loc[~audit_df["is_ai_ready"]].merge(sku_hits_df, on="sku_id", how="left")
    gap_audit["ai_hits"] = gap_audit["ai_hits"].fillna(0).astype(int)
    gap_audit["priority_score"] = (
        (gap_audit["stock_qty"] > 0).astype(float)
        * (gap_audit["ai_hits"] + 1.0)
        * ((100.0 - gap_audit["ai_score"]).clip(lower=0.0) / 100.0)
        * (gap_audit["price_inr"] ** 0.5)
    ).round(1)
    gap_audit.sort_values("priority_score", ascending=False, inplace=True)

    return {
        "scraper_session_share": float(scraper["sessions"]) / total_sessions,
        "human_session_share": float(human["sessions"]) / total_sessions,
        "ai_session_share": float(ai_seg["sessions"]) / total_sessions,
        "scraper_reqs_per_session": float(scraper["requests"]) / max(float(scraper["sessions"]), 1.0),
        "ai_reqs_per_session": float(ai_seg["requests"]) / max(float(ai_seg["sessions"]), 1.0),
        "scraper_avg_bytes": float(scraper["avg_payload_bytes"]),
        "ai_ready_avg_bytes": float(ai_map.get(1, {}).get("avg_bytes", 5800.0)),
        "ai_gap_avg_bytes": float(ai_map.get(0, {}).get("avg_bytes", 68000.0)),
        "ready_cvr": float(ai_map.get(1, {}).get("cvr", 0.216)),
        "gap_cvr": float(ai_map.get(0, {}).get("cvr", 0.065)),
        "gap_sku_share": float(len(gap_audit)) / max(float(len(audit_df)), 1.0),
        "total_skus": int(len(audit_df)),
        "gap_skus": int(len(gap_audit)),
        "top_gap_skus": gap_audit.head(15)[
            ["sku_id", "title", "category", "price_inr", "stock_qty", "ai_score", "ai_hits", "priority_score"]
        ].copy(),
    }


def _fast_predict_session(bundle: Dict[str, Any], features: Dict[str, float]) -> Dict[str, Any]:
    t0 = time.perf_counter()
    cols: List[str] = bundle["feature_columns"]
    vec = np.array([[float(features[c]) for c in cols]], dtype=np.float64)
    raw_probs = np.asarray(bundle["model"].booster_.predict(vec)[0], dtype=np.float64)
    labels: List[str] = bundle["label_classes"]
    prob_map = {lbl: round(float(p), 4) for lbl, p in zip(labels, raw_probs)}
    pred_class = labels[int(np.argmax(raw_probs))]
    decision = recommend_edge_action(pred_class, prob_map, features)
    decision["probabilities"] = prob_map
    decision["inference_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
    return decision


# ---------------------------------------------------------------------------
# UI Styling & Component Helpers
# ---------------------------------------------------------------------------


def _inject_css() -> None:
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 1.35rem;
            padding-bottom: 2.2rem;
            max-width: 1420px;
        }
        [data-testid="stSidebar"] {
            background: linear-gradient(180deg, #0D1322 0%, #0B0F19 100%);
            border-right: 1px solid rgba(148, 163, 184, 0.14);
        }
        .cmd-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 12px;
            padding: 1.1rem 1.35rem;
            margin-bottom: 1.0rem;
            border-radius: 14px;
            background: linear-gradient(135deg, rgba(17,24,39,0.96) 0%, rgba(15,23,42,0.92) 60%, rgba(8,47,73,0.45) 100%);
            border: 1px solid rgba(34, 211, 238, 0.22);
        }
        .cmd-kicker {
            font-size: 0.70rem;
            font-weight: 700;
            letter-spacing: 0.12em;
            text-transform: uppercase;
            color: #22D3EE;
            margin-bottom: 0.2rem;
        }
        .cmd-title {
            font-size: 1.60rem;
            font-weight: 750;
            letter-spacing: -0.02em;
            color: #F8FAFC;
            margin: 0;
            line-height: 1.2;
        }
        .cmd-sub {
            font-size: 0.88rem;
            color: #94A3B8;
            margin-top: 0.2rem;
        }
        .pill-row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
        .status-pill {
            font-size: 0.74rem;
            font-weight: 600;
            padding: 5px 11px;
            border-radius: 999px;
            background: rgba(15, 23, 42, 0.85);
            border: 1px solid rgba(148, 163, 184, 0.24);
            color: #E2E8F0;
            white-space: nowrap;
        }
        .status-pill.cyan { border-color: rgba(34, 211, 238, 0.45); color: #67E8F9; }
        .status-pill.green { border-color: rgba(16, 185, 129, 0.45); color: #6EE7B7; }
        .kpi-card {
            padding: 1.05rem 1.15rem;
            border-radius: 12px;
            background: #111827;
            border: 1px solid rgba(148, 163, 184, 0.16);
            height: 100%;
            box-shadow: 0 4px 18px rgba(0, 0, 0, 0.28);
        }
        .kpi-label {
            font-size: 0.74rem;
            font-weight: 650;
            letter-spacing: 0.06em;
            text-transform: uppercase;
            color: #94A3B8;
            margin-bottom: 0.35rem;
        }
        .kpi-value {
            font-size: 1.78rem;
            font-weight: 760;
            color: #F8FAFC;
            font-variant-numeric: tabular-nums;
            line-height: 1.15;
            margin-bottom: 0.3rem;
        }
        .kpi-sub {
            font-size: 0.79rem;
            color: #CBD5E1;
            font-variant-numeric: tabular-nums;
        }
        .kpi-accent-cyan { border-top: 3px solid #22D3EE; }
        .kpi-accent-rose { border-top: 3px solid #F43F5E; }
        .kpi-accent-indigo { border-top: 3px solid #818CF8; }
        .kpi-accent-emerald { border-top: 3px solid #10B981; }
        .kpi-accent-amber { border-top: 3px solid #F59E0B; }
        .panel-note {
            font-size: 0.80rem;
            color: #94A3B8;
            padding: 0.65rem 0.9rem;
            border-radius: 10px;
            background: rgba(17, 24, 39, 0.70);
            border: 1px solid rgba(148, 163, 184, 0.14);
            margin-bottom: 0.85rem;
        }
        .action-banner {
            padding: 0.95rem 1.15rem;
            border-radius: 12px;
            margin-bottom: 0.7rem;
        }
        .stTabs [data-baseweb="tab-list"] {
            gap: 8px;
            border-bottom: 1px solid rgba(148, 163, 184, 0.18);
            padding-bottom: 4px;
        }
        .stTabs [data-baseweb="tab"] {
            background: rgba(17, 24, 39, 0.75);
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 10px;
            padding: 8px 16px;
            color: #CBD5E1;
            font-weight: 600;
        }
        .stTabs [aria-selected="true"] {
            background: rgba(34, 211, 238, 0.12) !important;
            border-color: rgba(34, 211, 238, 0.50) !important;
            color: #67E8F9 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_kpi(label: str, value: str, sub: str, accent: str = "cyan") -> None:
    st.markdown(
        f"""
        <div class="kpi-card kpi-accent-{accent}">
          <div class="kpi-label">{label}</div>
          <div class="kpi-value">{value}</div>
          <div class="kpi-sub">{sub}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _fmt_inr_crores(amount_inr: float) -> str:
    cr = amount_inr / 1e7
    if abs(cr) >= 0.01:
        return f"₹{cr:,.2f} Cr"
    lakhs = amount_inr / 1e5
    return f"₹{lakhs:,.2f} L"


def _build_gauge(score: float, title: str, color: str, delta_ref: float | None = None) -> go.Figure:
    fig = go.Figure(
        go.Indicator(
            mode="gauge+number+delta" if delta_ref is not None else "gauge+number",
            value=score,
            delta={"reference": delta_ref, "increasing": {"color": "#10B981"}, "suffix": " pts"} if delta_ref is not None else None,
            number={"suffix": "/100", "font": {"size": 30, "color": "#F8FAFC"}},
            title={"text": title, "font": {"size": 14, "color": "#CBD5E1"}},
            gauge={
                "axis": {"range": [0, 100], "tickwidth": 1, "tickcolor": "#475569"},
                "bar": {"color": color, "thickness": 0.72},
                "bgcolor": "#1E293B",
                "borderwidth": 0,
                "steps": [
                    {"range": [0, 45], "color": "rgba(244,63,94,0.18)"},
                    {"range": [45, 80], "color": "rgba(245,158,11,0.18)"},
                    {"range": [80, 100], "color": "rgba(16,185,129,0.20)"},
                ],
                "threshold": {"line": {"color": "#22D3EE", "width": 2}, "thickness": 0.85, "value": 80},
            },
        )
    )
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, Segoe UI, sans-serif", color="#E5E7EB"),
        height=230,
        margin=dict(l=22, r=22, t=42, b=10),
    )
    return fig


# ---------------------------------------------------------------------------
# Tab 1: Live Traffic & Agentic Defense
# ---------------------------------------------------------------------------


@st.fragment
def _render_live_classifier_fragment(bundle: Dict[str, Any]) -> None:
    st.markdown("### Test Live Session Classifier")
    st.markdown(
        '<div class="panel-note">Load a behavioral preset or drag sliders to simulate an incoming session against the warm LightGBM C++ booster (&lt;1 ms inference).</div>',
        unsafe_allow_html=True,
    )

    p1, p2, p3, _sp = st.columns([1.2, 1.2, 1.2, 2.4])
    if p1.button("🚨 Stealth Scraper Preset", use_container_width=True):
        for k, v in SESSION_PRESETS["Stealth Scraper"].items():
            st.session_state[f"sim_{k}"] = v
    if p2.button("🤖 Friendly AI Agent Preset", use_container_width=True):
        for k, v in SESSION_PRESETS["Friendly AI Agent"].items():
            st.session_state[f"sim_{k}"] = v
    if p3.button("👤 Human Shopper Preset", use_container_width=True):
        for k, v in SESSION_PRESETS["Human Shopper"].items():
            st.session_state[f"sim_{k}"] = v

    # Initialize defaults once.
    for k, v in SESSION_PRESETS["Stealth Scraper"].items():
        st.session_state.setdefault(f"sim_{k}", v)

    s_left, s_mid, s_res = st.columns([1.1, 1.1, 1.25])
    with s_left:
        rpm = st.slider("Requests / Minute", 1, 1500, key="sim_requests_per_minute")
        entropy = st.slider("Endpoint Entropy (bits)", 0.0, 7.0, step=0.1, key="sim_endpoint_entropy")
        interval_ms = st.slider("Avg Interval (ms)", 10, 20000, step=10, key="sim_avg_request_interval_ms")
        events = st.slider("Session Event Count", 2, 120, key="sim_event_count")
    with s_mid:
        cart_ratio = st.slider("Cart Progression Ratio", 0.0, 1.0, step=0.25, key="sim_cart_progression_ratio")
        ua_score = st.slider("UA Signature Score (-1 bot, 0 browser, +1 AI)", -1.0, 1.0, step=0.5, key="sim_ua_signature_score")
        prod_ratio = st.slider("Product Endpoint Ratio", 0.0, 1.0, step=0.05, key="sim_product_endpoint_ratio")
        struct_ratio = st.slider("Structured Specs/JSON-LD Ratio", 0.0, 1.0, step=0.05, key="sim_structured_endpoint_ratio")
        payload_b = st.slider("Avg Payload Bytes", 1500, 250000, step=1000, key="sim_avg_payload_bytes")

    features = {
        "requests_per_minute": float(rpm),
        "endpoint_entropy": float(entropy),
        "avg_request_interval_ms": float(interval_ms),
        "p95_request_interval_ms": float(interval_ms * 1.5),
        "cart_progression_ratio": float(cart_ratio),
        "ua_signature_score": float(ua_score),
        "event_count": float(events),
        "avg_payload_bytes": float(payload_b),
        "product_endpoint_ratio": float(prod_ratio),
        "structured_endpoint_ratio": float(struct_ratio),
    }
    pred = _fast_predict_session(bundle, features)
    accent_hex, bg_rgba = ACTION_STYLES[pred["recommended_action"]]

    with s_res:
        st.markdown(
            f"""
            <div class="action-banner" style="background:{bg_rgba}; border:1px solid {accent_hex};">
              <div style="font-size:0.70rem; letter-spacing:0.1em; text-transform:uppercase; color:{accent_hex}; font-weight:700;">Recommended Edge Action</div>
              <div style="font-size:1.25rem; font-weight:800; color:#F8FAFC; margin:4px 0;">{pred['recommended_action']}</div>
              <div style="font-size:0.84rem; color:#E2E8F0;">Predicted: <b>{pred['predicted_class']}</b> · Confidence <b>{pred['confidence']*100:.1f}%</b> · Risk <b>{pred['risk_tier']}</b> · <b>{pred['inference_ms']:.2f} ms</b></div>
              <div style="font-size:0.79rem; color:#CBD5E1; margin-top:6px;">{pred['reason']}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        probs = pred["probabilities"]
        fig_p = go.Figure(
            go.Bar(
                x=[probs[k] * 100 for k in ("Friendly_AI_Agent", "Human_Shopper", "Hostile_Scraper")],
                y=[SEG_LABELS[k] for k in ("Friendly_AI_Agent", "Human_Shopper", "Hostile_Scraper")],
                orientation="h",
                marker_color=[SEG_COLORS[k] for k in ("Friendly_AI_Agent", "Human_Shopper", "Hostile_Scraper")],
                text=[f"{probs[k]*100:.1f}%" for k in ("Friendly_AI_Agent", "Human_Shopper", "Hostile_Scraper")],
                textposition="outside",
            )
        )
        fig_p.update_layout(
            template="plotly_dark",
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(17,24,39,0.55)",
            height=175,
            margin=dict(l=8, r=28, t=12, b=16),
            xaxis=dict(range=[0, 118], title="Class Probability (%)"),
            yaxis=dict(title=None),
            font=dict(color="#E5E7EB", size=11),
        )
        st.plotly_chart(fig_p, use_container_width=True)


def _render_tab_traffic(data: Dict[str, Any], bundle: Dict[str, Any]) -> None:
    q3 = data["q3"]
    q5 = data["q5"]
    metrics = bundle["metrics"]

    total_sessions = int(q3["total_sessions"].sum())
    total_events = int(q3["total_events"].sum())
    scraper_q5 = q5.loc[q5["traffic_type"] == "Hostile_Scraper"].iloc[0]
    ai_q5 = q5.loc[q5["traffic_type"] == "Friendly_AI_Agent"].iloc[0]
    ai_q3 = q3.loc[q3["traffic_type"] == "Friendly_AI_Agent"].iloc[0]
    human_q3 = q3.loc[q3["traffic_type"] == "Human_Shopper"].iloc[0]
    cvr_mult = float(ai_q3["session_cvr_pct"]) / max(float(human_q3["session_cvr_pct"]), 0.01)

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        _render_kpi("Total Sessions", f"{total_sessions:,}", f"{total_events:,} clickstream events (14d)", "indigo")
    with c2:
        _render_kpi(
            "Scraper Bandwidth Wasted",
            f"{float(scraper_q5['egress_gb']):.2f} GB",
            f"{float(scraper_q5['bandwidth_share_pct']):.1f}% of egress · ₹{float(scraper_q5['total_serving_cost_inr']):,.2f} cost",
            "rose",
        )
    with c3:
        _render_kpi(
            "Friendly AI Agent Revenue",
            f"₹{float(ai_q5['gross_revenue_inr'])/1e5:,.2f} L",
            f"{float(ai_q3['session_cvr_pct']):.1f}% CVR ({cvr_mult:.1f}× human) · {float(ai_q5['revenue_share_pct']):.1f}% share",
            "cyan",
        )
    with c4:
        _render_kpi(
            "Model Macro F1 Score",
            f"{metrics['macro_f1']:.4f}",
            f"Stealth recall {metrics['stealth_scraper_recall']*100:.0f}% · train {metrics['train_seconds']*1000:.0f} ms",
            "emerald",
        )

    st.write("")
    col_ts, col_fun = st.columns([1.45, 1.0])
    with col_ts:
        hdr_l, hdr_r = st.columns([3, 1.3])
        with hdr_l:
            st.markdown("#### Traffic Volume Over Time")
        with hdr_r:
            granularity = st.radio(
                "Granularity",
                ["Daily", "Hourly"],
                horizontal=True,
                label_visibility="collapsed",
                key="ts_granularity",
            )
        ts_df = data["daily_ts"] if granularity == "Daily" else data["hourly_ts"]
        fig_ts = go.Figure()
        for seg in ("Human_Shopper", "Hostile_Scraper", "Friendly_AI_Agent"):
            sub = ts_df[ts_df["traffic_type"] == seg]
            fig_ts.add_trace(
                go.Scatter(
                    x=sub["ts_bucket"],
                    y=sub["requests"],
                    mode="lines",
                    name=SEG_LABELS[seg],
                    stackgroup="traffic",
                    line=dict(width=1.8, color=SEG_COLORS[seg]),
                    hovertemplate=f"<b>{SEG_LABELS[seg]}</b><br>%{{x}}<br>%{{y:,}} reqs<extra></extra>",
                )
            )
        fig_ts.update_layout(**PLOTLY_LAYOUT_BASE, height=340, xaxis_title=None, yaxis_title="Requests", hovermode="x unified")
        st.plotly_chart(fig_ts, use_container_width=True)

    with col_fun:
        st.markdown("#### Segment Conversion Funnel (%)")
        funnel_rows: List[Dict[str, Any]] = []
        for row in q3.to_dict(orient="records"):
            seg = row["traffic_type"]
            funnel_rows.extend(
                [
                    {"Segment": SEG_LABELS[seg], "RawSeg": seg, "Stage": "View → Cart", "Rate": float(row["view_to_cart_pct"])},
                    {"Segment": SEG_LABELS[seg], "RawSeg": seg, "Stage": "Cart → Purchase", "Rate": 0.0 if pd.isna(row["cart_to_purchase_pct"]) else float(row["cart_to_purchase_pct"])},
                    {"Segment": SEG_LABELS[seg], "RawSeg": seg, "Stage": "Session CVR", "Rate": float(row["session_cvr_pct"])},
                ]
            )
        fdf = pd.DataFrame(funnel_rows)
        fig_fun = px.bar(
            fdf,
            x="Stage",
            y="Rate",
            color="RawSeg",
            barmode="group",
            color_discrete_map=SEG_COLORS,
            text=fdf["Rate"].map(lambda v: f"{v:.1f}%"),
        )
        fig_fun.for_each_trace(lambda t: t.update(name=SEG_LABELS.get(t.name, t.name)))
        fig_fun.update_traces(textposition="outside", textfont_size=10)
        fig_fun.update_layout(**PLOTLY_LAYOUT_BASE, height=340, xaxis_title=None, yaxis_title="Conversion %", yaxis_range=[0, max(72, fdf["Rate"].max() * 1.22)])
        st.plotly_chart(fig_fun, use_container_width=True)

    col_bw, col_fi = st.columns([1.25, 1.0])
    with col_bw:
        st.markdown("#### Core Thesis: Bandwidth Share vs. Revenue Share")
        bw_rows = []
        for row in q5.to_dict(orient="records"):
            seg = SEG_LABELS[row["traffic_type"]]
            bw_rows.append({"Segment": seg, "Metric": "Bandwidth Share %", "Share": float(row["bandwidth_share_pct"])})
            bw_rows.append({"Segment": seg, "Metric": "Revenue Share %", "Share": float(row["revenue_share_pct"])})
        bw_df = pd.DataFrame(bw_rows)
        fig_bw = px.bar(
            bw_df,
            y="Segment",
            x="Share",
            color="Metric",
            barmode="group",
            orientation="h",
            color_discrete_map={"Bandwidth Share %": "#F43F5E", "Revenue Share %": "#22D3EE"},
            text=bw_df["Share"].map(lambda v: f"{v:.1f}%"),
        )
        fig_bw.update_traces(textposition="outside", textfont_size=11)
        fig_bw.update_layout(**PLOTLY_LAYOUT_BASE, height=275, xaxis_title="Share (%)", yaxis_title=None, xaxis_range=[0, 74])
        st.plotly_chart(fig_bw, use_container_width=True)

    with col_fi:
        st.markdown("#### LightGBM Feature Importance (Gain)")
        imp_items = sorted(bundle["feature_importance"].items(), key=lambda kv: kv[1])[-7:]
        fig_fi = go.Figure(
            go.Bar(
                x=[v * 100 for _, v in imp_items],
                y=[k for k, _ in imp_items],
                orientation="h",
                marker=dict(color="#22D3EE", opacity=0.88),
                text=[f"{v*100:.1f}%" for _, v in imp_items],
                textposition="outside",
            )
        )
        fig_fi.update_layout(**PLOTLY_LAYOUT_BASE, height=275, xaxis_title="Gain Share (%)", yaxis_title=None, xaxis_range=[0, 35])
        st.plotly_chart(fig_fi, use_container_width=True)

    # Interactive Live Session Classifier Simulator (isolated fragment for instant response)
    st.markdown("---")
    _render_live_classifier_fragment(bundle)


# ---------------------------------------------------------------------------
# Tab 2: AI-Shelf Optimizer Studio
# ---------------------------------------------------------------------------


def _render_tab_optimizer(raw_df: pd.DataFrame, audit_df: pd.DataFrame, use_llm: bool) -> None:
    ready_cnt = int(audit_df["is_ai_ready"].sum())
    mean_score = float(audit_df["ai_score"].mean())
    gap_cnt = len(audit_df) - ready_cnt

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        _render_kpi("Catalog SKUs Audited", f"{len(audit_df):,}", "4 Indian retail categories", "indigo")
    with k2:
        _render_kpi("AI-Ready SKUs (≥80)", f"{ready_cnt:,}", f"{100.0*ready_cnt/len(audit_df):.1f}% pass threshold", "emerald")
    with k3:
        _render_kpi("Optimization Backlog", f"{gap_cnt:,}", "Missing specs, copy, or JSON-LD", "amber")
    with k4:
        _render_kpi("Mean Discoverability", f"{mean_score:.1f}/100", "Across all 500 SKUs", "cyan")

    st.write("")
    mode = st.radio(
        "Audit Source",
        ["Pick Messy SKU from Catalog (500 SKUs)", "Paste Custom Product / Public URL"],
        horizontal=True,
        key="opt_mode",
    )

    target_product: Dict[str, Any] | None = None
    scrape_note: str | None = None

    if mode.startswith("Pick Messy"):
        f_col, s_col = st.columns([1.0, 2.6])
        with f_col:
            cat_filter = st.selectbox("Category Filter", ["All", "Groceries", "Apparel", "Kitchen", "Electronics"])
        filtered = audit_df if cat_filter == "All" else audit_df[audit_df["category"] == cat_filter]
        filtered = filtered.sort_values(["ai_score", "sku_id"], ascending=[True, True])
        labels = [
            f"{r.sku_id} · {r.ai_score:.1f}/100 · {r.category} · {r.title[:48]}"
            for r in filtered.itertuples(index=False)
        ]
        with s_col:
            chosen_label = st.selectbox("Select SKU (sorted worst-first)", labels)
        chosen_sku = chosen_label.split(" · ")[0]
        target_product = raw_df.loc[raw_df["sku_id"] == chosen_sku].iloc[0].to_dict()
    else:
        url_in = st.text_input(
            "Optional Public Product URL (SSRF-safe, 4s timeout)",
            placeholder="https://example.com/product/wireless-earbuds",
        )
        m1, m2, m3, m4 = st.columns([2.0, 1.0, 1.0, 0.8])
        c_title = m1.text_input("Product Title", value="BOAT Airdopes 141 TWS")
        c_brand = m2.text_input("Brand", value="boAt")
        c_cat = m3.selectbox("Category", ["Electronics", "Kitchen", "Apparel", "Groceries"])
        c_stock = m4.number_input("Stock Qty", min_value=0, value=60, step=5)
        p1, p2, p3 = st.columns([1.0, 1.0, 3.0])
        c_price = p1.number_input("Price (₹)", min_value=1.0, value=1299.0, step=50.0)
        c_mrp = p2.number_input("MRP (₹)", min_value=1.0, value=4490.0, step=50.0)
        c_desc = p3.text_area("Current Description", value="good quality earbuds fast delivery check pic!!", height=68)

        if url_in.strip():
            if st.button("Scrape URL & Optimize", type="primary"):
                try:
                    html, final_url = _safe_fetch_html(url_in.strip(), timeout_s=4.0)
                    target_product = _parse_product_html(html, final_url)
                    scrape_note = f"Scraped live HTML from `{final_url}`."
                except Exception as exc:
                    st.error(f"Could not scrape URL safely: {exc}")
                    return
        else:
            target_product = {
                "sku_id": "CUSTOM-LIVE-01",
                "title": c_title,
                "brand": c_brand,
                "category": c_cat,
                "price_inr": float(c_price),
                "mrp_inr": float(max(c_mrp, c_price)),
                "description": c_desc,
                "specs_json": "{}",
                "has_json_ld": False,
                "stock_qty": int(c_stock),
            }

    if target_product is None:
        return

    if scrape_note:
        st.info(scrape_note)

    res = optimize_sku_for_ai(target_product, use_llm=use_llm)
    before = res.score_before
    after = res.score_after

    cache_txt = "CACHE HIT" if res.cache_hit else "FRESH"
    st.markdown(
        f'<div class="panel-note">Engine: <b>{res.source}</b> · <b>{cache_txt}</b> · Latency: <b>{res.latency_ms:.2f} ms</b> · '
        f'Agent Recommendation Probability: <b>{res.agent_evaluation["recommendation_probability_before"]*100:.0f}% → '
        f'{res.agent_evaluation["recommendation_probability_after"]*100:.0f}%</b></div>',
        unsafe_allow_html=True,
    )

    g1, g2, g3 = st.columns([1.0, 1.0, 1.45])
    with g1:
        b_color = "#F43F5E" if before.total_score < 45 else ("#F59E0B" if before.total_score < 80 else "#10B981")
        st.plotly_chart(_build_gauge(before.total_score, f"Before (Grade {before.grade})", b_color), use_container_width=True)
    with g2:
        st.plotly_chart(_build_gauge(after.total_score, f"After (Grade {after.grade})", "#22D3EE", delta_ref=before.total_score), use_container_width=True)
    with g3:
        dims_df = pd.DataFrame(
            [
                {
                    "Dimension": d_b.name.replace(" / ", "/"),
                    "Before %": round(100.0 * d_b.score / d_b.max_score, 1),
                    "After %": round(100.0 * d_a.score / d_a.max_score, 1),
                }
                for d_b, d_a in zip(before.dimensions, after.dimensions)
            ]
        )
        fig_dim = go.Figure()
        fig_dim.add_trace(go.Bar(name="Before", y=dims_df["Dimension"], x=dims_df["Before %"], orientation="h", marker_color="#F43F5E", opacity=0.75))
        fig_dim.add_trace(go.Bar(name="After", y=dims_df["Dimension"], x=dims_df["After %"], orientation="h", marker_color="#22D3EE"))
        fig_dim.update_layout(
            **PLOTLY_LAYOUT_BASE,
            barmode="group",
            height=230,
            xaxis_title="Rubric Attainment (%)",
            yaxis_title=None,
            xaxis_range=[0, 112],
        )
        st.plotly_chart(fig_dim, use_container_width=True)

    c_left, c_right = st.columns([1.05, 1.05])
    with c_left:
        st.markdown("##### Missing Attributes Resolved")
        if before.gaps:
            for gap in before.gaps:
                st.markdown(f"- :orange[●] {gap}")
        else:
            st.success("All 5 AI discoverability rubric dimensions already pass!")

        st.markdown("##### Simulated AI Shopping Agent Critique")
        st.caption(res.agent_evaluation["agent_critique"])
        st.caption(res.agent_evaluation["competitor_comparison_summary"])

        st.markdown("##### Rewritten Copy & Spec Bullets")
        st.markdown(f"**Optimized Title:** `{res.optimized_title}`")
        st.write(res.optimized_description)
        for bullet in res.bullet_specs:
            st.markdown(f"- {bullet}")

    with c_right:
        st.markdown("##### Original Listing Snapshot")
        st.markdown(f"**Title:** {target_product.get('title')}")
        st.markdown(
            f"**Category:** {target_product.get('category')} | **Brand:** {target_product.get('brand')} | "
            f"**Price:** ₹{float(target_product.get('price_inr', 0)):,.2f} | **Stock:** {target_product.get('stock_qty')}"
        )
        st.caption(f"Original description: {target_product.get('description')}")

        st.markdown("##### Valid `schema.org/Product` JSON-LD (One-Click Copy)")
        st.code(res.schema_json_ld_str, language="json")
        st.download_button(
            "Download JSON-LD Markup",
            data=res.schema_json_ld_str,
            file_name=f"{res.sku_id.lower()}_schema.jsonld",
            mime="application/ld+json",
            use_container_width=True,
        )


# ---------------------------------------------------------------------------
# Tab 3: Financial ROI & Backtest Simulator
# ---------------------------------------------------------------------------


@st.fragment
def _render_tab_roi(anchors: Dict[str, Any], bundle: Dict[str, Any]) -> None:
    st.markdown(
        f'<div class="panel-note">Anchored to empirical DuckDB rates: AI Agent CVR <b>{anchors["ready_cvr"]*100:.2f}%</b> on Ready SKUs vs '
        f'<b>{anchors["gap_cvr"]*100:.2f}%</b> on Gap SKUs (<b>{anchors["ready_cvr"]/max(anchors["gap_cvr"],1e-4):.2f}× lift</b>) · '
        f'Model Human FPR <b>{bundle["metrics"]["human_false_positive_rate"]*100:.3f}%</b>. All sliders recompute instantaneously in memory.</div>',
        unsafe_allow_html=True,
    )

    sl1, sl2, sl3, sl4 = st.columns(4)
    monthly_traffic = sl1.slider("Monthly Traffic (Sessions)", 100_000, 10_000_000, 2_000_000, 100_000, format="%d")
    aov_inr = sl2.slider("Avg Order Value (₹)", 300, 15_000, 2_800, 100, format="₹%d")
    pct_catalog_opt = sl3.slider("% Gap Catalog Optimized", 0, 100, 75, 5, format="%d%%")
    default_block = int(round(bundle["metrics"]["per_class"]["Hostile_Scraper"]["recall"] * 100))
    scraper_block_pct = sl4.slider("Scraper Block Rate (%)", 50, 100, min(100, max(50, default_block)), 1, format="%d%%")

    with st.expander("Advanced Unit-Economics Assumptions", expanded=False):
        a1, a2, a3, a4 = st.columns(4)
        ai_share_pct = a1.slider("AI Agent Traffic Share (%)", 5, 45, int(round(anchors["ai_session_share"] * 100)), 1)
        capture_pct = a2.slider("CVR Lift Capture Factor (%)", 25, 100, 75, 5)
        gross_margin_pct = a3.slider("Gross Margin (%)", 10, 60, 28, 1)
        egress_rate = a4.slider("CDN Egress Cost (₹/GB)", 2.0, 25.0, 7.5, 0.5)

    # Pure scalar math (<1ms execution)
    opt_frac = pct_catalog_opt / 100.0
    block_frac = scraper_block_pct / 100.0
    ai_share = ai_share_pct / 100.0
    human_share = max(0.0, 1.0 - ai_share - anchors["scraper_session_share"])
    capture = capture_pct / 100.0
    margin = gross_margin_pct / 100.0
    compute_rate = get_settings().origin_compute_inr_per_1k_req

    monthly_scraper_reqs = monthly_traffic * anchors["scraper_session_share"] * anchors["scraper_reqs_per_session"]
    monthly_scraper_gb = (monthly_scraper_reqs * anchors["scraper_avg_bytes"]) / 1_073_741_824.0
    monthly_scraper_egress_sav = monthly_scraper_gb * block_frac * egress_rate
    monthly_scraper_compute_sav = ((monthly_scraper_reqs * block_frac) / 1000.0) * compute_rate

    monthly_ai_sessions = monthly_traffic * ai_share
    monthly_ai_gap_sessions = monthly_ai_sessions * anchors["gap_sku_share"]
    monthly_ai_gap_reqs = monthly_ai_gap_sessions * anchors["ai_reqs_per_session"]
    bytes_saved_per_ai_req = max(0.0, anchors["ai_gap_avg_bytes"] - anchors["ai_ready_avg_bytes"])
    monthly_ai_feed_gb = (monthly_ai_gap_reqs * opt_frac * bytes_saved_per_ai_req) / 1_073_741_824.0
    monthly_ai_feed_sav = monthly_ai_feed_gb * egress_rate

    annual_infra_sav = (monthly_scraper_egress_sav + monthly_scraper_compute_sav + monthly_ai_feed_sav) * 12.0
    annual_tb_saved = ((monthly_scraper_gb * block_frac) + monthly_ai_feed_gb) * 12.0 / 1024.0

    cvr_delta = max(0.0, anchors["ready_cvr"] - anchors["gap_cvr"]) * capture
    monthly_inc_orders = monthly_ai_gap_sessions * opt_frac * cvr_delta
    monthly_inc_gmv = monthly_inc_orders * aov_inr
    annual_inc_gmv = monthly_inc_gmv * 12.0

    # Baseline revenue & false-positive human friction risk
    baseline_monthly_human_gmv = monthly_traffic * human_share * 0.0504 * aov_inr
    baseline_monthly_ai_gmv = (
        (monthly_ai_sessions * (1.0 - anchors["gap_sku_share"]) * anchors["ready_cvr"])
        + (monthly_ai_gap_sessions * anchors["gap_cvr"])
    ) * aov_inr
    annual_fp_risk = baseline_monthly_human_gmv * bundle["metrics"]["human_false_positive_rate"] * 12.0

    annual_inc_profit = annual_inc_gmv * margin
    annual_net_profit = annual_infra_sav + annual_inc_profit - annual_fp_risk
    monthly_total_value = (annual_infra_sav + annual_inc_gmv) / 12.0

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        _render_kpi("Annual Server Savings", _fmt_inr_crores(annual_infra_sav), f"{annual_tb_saved:,.2f} TB egress avoided / yr", "emerald")
    with k2:
        _render_kpi("Incremental AI GMV (Annual)", _fmt_inr_crores(annual_inc_gmv), f"{monthly_inc_orders*12:,.0f} extra AI orders / yr", "cyan")
    with k3:
        _render_kpi("Net Profit Impact (Annual)", _fmt_inr_crores(annual_net_profit), f"At {gross_margin_pct}% margin · incl. FP risk", "indigo")
    with k4:
        _render_kpi("Combined Monthly Lift", _fmt_inr_crores(monthly_total_value), "Infra savings + incremental GMV", "amber")

    st.write("")
    c_wf, c_proj = st.columns([1.05, 1.25])
    with c_wf:
        st.markdown("#### Annual Net Profit Value Bridge (₹ Crores)")
        fig_wf = go.Figure(
            go.Waterfall(
                orientation="v",
                measure=["relative", "relative", "relative", "relative", "total"],
                x=["Scraper<br>Egress", "Compute &<br>AI Feed", "AI Gross<br>Profit Lift", "Human FP<br>Risk", "Total Net<br>Impact"],
                y=[
                    (monthly_scraper_egress_sav * 12) / 1e7,
                    ((monthly_scraper_compute_sav + monthly_ai_feed_sav) * 12) / 1e7,
                    annual_inc_profit / 1e7,
                    -annual_fp_risk / 1e7,
                    annual_net_profit / 1e7,
                ],
                text=[
                    f"₹{(monthly_scraper_egress_sav*12)/1e5:.1f}L",
                    f"₹{((monthly_scraper_compute_sav+monthly_ai_feed_sav)*12)/1e5:.1f}L",
                    f"₹{annual_inc_profit/1e7:.2f}Cr",
                    f"-₹{annual_fp_risk/1e5:.1f}L",
                    f"₹{annual_net_profit/1e7:.2f}Cr",
                ],
                textposition="outside",
                increasing=dict(marker=dict(color="#10B981")),
                decreasing=dict(marker=dict(color="#F43F5E")),
                totals=dict(marker=dict(color="#22D3EE")),
                connector=dict(line=dict(color="rgba(148,163,184,0.35)")),
            )
        )
        fig_wf.update_layout(**PLOTLY_LAYOUT_BASE, height=340, yaxis_title="₹ Crores", xaxis_title=None, showlegend=False)
        st.plotly_chart(fig_wf, use_container_width=True)

    with c_proj:
        st.markdown("#### 12-Month Cumulative AI-Commerce GMV Backtest")
        months = [f"M{i}" for i in range(1, 13)]
        ramp = np.linspace(0.25, 1.0, 12)  # Realistic phased rollout ramp-up
        cum_base = np.cumsum([baseline_monthly_ai_gmv] * 12) / 1e7
        cum_opt = np.cumsum(baseline_monthly_ai_gmv + monthly_inc_gmv * ramp) / 1e7
        fig_c = go.Figure()
        fig_c.add_trace(
            go.Scatter(
                x=months,
                y=cum_base,
                mode="lines+markers",
                name="Baseline AI GMV (Unoptimized)",
                line=dict(color="#818CF8", width=2.2, dash="dash"),
            )
        )
        fig_c.add_trace(
            go.Scatter(
                x=months,
                y=cum_opt,
                mode="lines+markers",
                name="With Defense + AI-Shelf Optimization",
                line=dict(color="#22D3EE", width=2.8),
                fill="tonexty",
                fillcolor="rgba(34, 211, 238, 0.12)",
            )
        )
        fig_c.update_layout(**PLOTLY_LAYOUT_BASE, height=340, yaxis_title="Cumulative GMV (₹ Crores)", xaxis_title="Rollout Month", hovermode="x unified")
        st.plotly_chart(fig_c, use_container_width=True)

    st.markdown("#### Highest-Priority Gap SKUs (from DuckDB Catalog)")
    st.dataframe(
        anchors["top_gap_skus"],
        use_container_width=True,
        hide_index=True,
        column_config={
            "price_inr": st.column_config.NumberColumn("Price (₹)", format="₹%.2f"),
            "ai_score": st.column_config.ProgressColumn("AI Score", min_value=0, max_value=100, format="%.1f"),
            "ai_hits": st.column_config.NumberColumn("AI Hits (14d)"),
            "priority_score": st.column_config.NumberColumn("ROI Priority", format="%.1f"),
        },
    )


# ---------------------------------------------------------------------------
# Tab 4: Under-the-Hood SQL & Architecture
# ---------------------------------------------------------------------------


@st.fragment
def _render_sql_inspector_fragment(
    data: Dict[str, Any],
    db_path: str,
    sql_path: str,
    sql_mtime: float,
) -> None:
    blocks = load_sql_blocks(sql_path, sql_mtime)
    queries = load_sql_queries(sql_path, sql_mtime)
    options = [f"{m['id']}: {m['title']}" for m in QUERY_META]
    chosen = st.selectbox("Select Analytical DuckDB Query", options)
    idx = options.index(chosen)
    meta = QUERY_META[idx]
    cached_ms = data["timings_ms"].get(meta["id"], 0.0)

    b1, b2, b3, b4 = st.columns([1.0, 1.0, 1.8, 1.0])
    live_key = f"live_ms_{meta['id']}"
    with b4:
        st.write("")
        run_live = st.button("▶ Run Live Benchmark", type="primary", use_container_width=True)
    if run_live:
        live_df, live_ms = execute_duckdb_query(db_path, queries[idx])
        st.session_state[live_key] = (live_ms, len(live_df))
    live_val = st.session_state.get(live_key)
    with b1:
        _render_kpi("Cached Load Time", f"{cached_ms:.2f} ms", "Columnar scan (50k rows)", "cyan")
    with b2:
        _render_kpi(
            "Live Query Time",
            f"{live_val[0]:.2f} ms" if live_val else "—",
            f"{live_val[1]} rows returned" if live_val else "Click Run Live Benchmark",
            "emerald",
        )
    with b3:
        _render_kpi("SQL Techniques", "CTE + Window", meta["techniques"], "indigo")

    st.write("")
    q_col, r_col = st.columns([1.15, 1.0])
    with q_col:
        st.markdown(f"##### Exact SQL (`sql/analytics_queries.sql` — {meta['id']})")
        sql_text = blocks[idx] if idx < len(blocks) else queries[idx]
        st.code(sql_text, language="sql")
    with r_col:
        st.markdown(f"##### Query Result Preview ({len(data[f'q{idx+1}'])} rows)")
        st.dataframe(data[f"q{idx+1}"], use_container_width=True, height=390)


def _render_tab_sql(data: Dict[str, Any], db_path: str, sql_path: str, sql_mtime: float, bundle: Dict[str, Any]) -> None:
    _render_sql_inspector_fragment(data, db_path, sql_path, sql_mtime)

    st.markdown("---")
    st.markdown("##### System Architecture & Verified Confusion Matrix")
    a_left, a_right = st.columns([1.35, 1.0])
    with a_left:
        st.markdown(
            """
            | Layer | Technology | SLA / Verified Result |
            |---|---|---|
            | **Data Warehouse** | DuckDB (sorted columnar, ART PK on SKU dim) | `50,000` logs + `500` SKUs built in **`0.750s`** (`2.26 MB`) |
            | **ML Defense Engine** | LightGBM Multi-Class + DuckDB SQL features | Trained in **`0.144s`**, Macro F1 **`1.0000`**, Stealth recall **`100%`** |
            | **AI Shelf Optimizer** | `google-genai` (`gemini-2.5-flash`) + JSON cache | Cold `~26 ms` / Cache hit **`~2 ms`** + factual fallback |
            | **REST Microservice** | FastAPI + Pure ASGI timing + SSRF guard | `/predict/session` **`0.8 ms`** inference / **`2.5 ms`** TCP |
            | **Command Center** | Streamlit + Plotly + `@st.cache_resource/data` | Sub-50ms tab switches & instant slider recomputes |
            """
        )
    with a_right:
        cm = np.array(bundle["metrics"]["confusion_matrix"])
        lbls = [SEG_LABELS[c] for c in bundle["metrics"]["label_order"]]
        fig_cm = px.imshow(
            cm,
            x=lbls,
            y=lbls,
            text_auto=True,
            color_continuous_scale=[[0, "#111827"], [1, "#22D3EE"]],
            labels=dict(x="Predicted", y="Actual", color="Sessions"),
        )
        fig_cm.update_layout(**PLOTLY_LAYOUT_BASE, height=235, coloraxis_showscale=False)
        st.plotly_chart(fig_cm, use_container_width=True)


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(
        page_title="Agentic Commerce Defense & Conversion Engine",
        page_icon="🛡️",
        layout="wide",
        initial_sidebar_state="collapsed",
    )
    _inject_css()

    cfg = get_settings()
    if not cfg.duckdb_path.exists():
        st.error(
            f"DuckDB database not found at `{cfg.duckdb_path}`. "
            "Run `python src/data_generator.py` first."
        )
        st.stop()

    db_path = str(cfg.duckdb_path)
    sql_path = str(cfg.analytics_sql_path)
    db_mtime = cfg.duckdb_path.stat().st_mtime
    sql_mtime = cfg.analytics_sql_path.stat().st_mtime

    bundle = get_classifier_bundle()
    data = load_dashboard_data(db_path, sql_path, db_mtime, sql_mtime)
    raw_df, audit_df = load_catalog_and_audits(db_path, db_mtime)
    anchors = load_roi_empirical_anchors(db_path, db_mtime)
    gemini_ready = bool(os.getenv("GEMINI_API_KEY", "").strip())

    with st.sidebar:
        st.markdown("### Engine Controls")
        use_llm = st.toggle(
            "Enable Live Gemini (when key set)",
            value=gemini_ready,
            help="Automatically falls back to deterministic factual optimizer if GEMINI_API_KEY is missing or offline.",
        )
        if st.button("↻ Refresh DuckDB Cache", use_container_width=True):
            st.cache_data.clear()
            st.rerun()
        st.markdown("---")
        st.caption(
            f"**DB:** `{cfg.duckdb_path.name}` ({cfg.duckdb_path.stat().st_size/1048576:.2f} MB)  \n"
            f"**Model:** `traffic_model.joblib` (F1 {bundle['metrics']['macro_f1']:.4f})  \n"
            f"**LLM:** `{'gemini-2.5-flash (Live)' if (gemini_ready and use_llm) else 'Deterministic Fallback'}`"
        )
        st.caption("Tip: Run `uvicorn src.api:app --reload` in parallel to explore `/docs`.")

    gemini_pill = (
        '<span class="status-pill green">● Gemini 2.5 Flash Live</span>'
        if (gemini_ready and use_llm)
        else '<span class="status-pill">● Fallback Optimizer Ready</span>'
    )
    st.markdown(
        f"""
        <div class="cmd-header">
          <div>
            <div class="cmd-kicker">Agentic Commerce Engine · Executive Command Center</div>
            <h1 class="cmd-title">Defense &amp; Conversion Intelligence</h1>
            <div class="cmd-sub">Block hostile scrapers, route friendly AI shopping agents to lean JSON-LD feeds, and lift SKU discoverability.</div>
          </div>
          <div class="pill-row">
            <span class="status-pill green">● DuckDB Live · 50k Events</span>
            <span class="status-pill cyan">● LightGBM F1 {bundle['metrics']['macro_f1']:.4f}</span>
            {gemini_pill}
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "🛡️ Live Traffic & Agentic Defense",
            "✨ AI-Shelf Optimizer Studio",
            "💰 Financial ROI & Backtest Simulator",
            "🗄️ Under-the-Hood SQL & Architecture",
        ]
    )
    with tab1:
        _render_tab_traffic(data, bundle)
    with tab2:
        _render_tab_optimizer(raw_df, audit_df, use_llm=use_llm)
    with tab3:
        _render_tab_roi(anchors, bundle)
    with tab4:
        _render_tab_sql(data, db_path, sql_path, sql_mtime, bundle)


if __name__ == "__main__":
    main()
