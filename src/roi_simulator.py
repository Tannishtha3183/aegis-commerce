"""Financial ROI Simulator for Agentic Commerce Defense & Catalog Optimization.

Combines empirical baseline metrics from ``data/commerce.duckdb``, SKU audit scores
from ``src.shelf_auditor``, and (when available) holdout recall/FPR metrics from
``data/traffic_model.joblib`` to quantify:
  1. Bandwidth + origin-compute savings from blocking hostile scrapers.
  2. Lean JSON-LD/specs serving savings on optimized AI shopping agent requests.
  3. Honest false-positive human revenue-risk deduction.
  4. Incremental GMV and gross-profit lift from optimizing top priority gap SKUs.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import duckdb
import joblib
import pandas as pd
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, get_settings
from src.shelf_auditor import audit_catalog_from_duckdb


class PeriodProjection(BaseModel):
    """Financial impact metrics scaled to a specific time horizon."""

    days: int
    bandwidth_gb_saved: float
    egress_savings_inr: float
    compute_savings_inr: float
    ai_feed_bandwidth_savings_inr: float
    total_infra_savings_inr: float
    false_positive_revenue_risk_inr: float
    baseline_ai_gmv_inr: float
    incremental_ai_gmv_inr: float
    projected_total_ai_gmv_inr: float
    net_profit_impact_inr: float


class PrioritySKU(BaseModel):
    """Gap SKU ranked for highest agentic-commerce ROI."""

    sku_id: str
    title: str
    category: str
    price_inr: float
    stock_qty: int
    ai_score: float
    ai_hits_observed: int
    priority_score: float
    est_monthly_incremental_gmv_inr: float


class ROISimulationResult(BaseModel):
    """End-to-end ROI simulation payload for API, notebooks, and dashboards."""

    assumptions: Dict[str, Any]
    empirical_baseline: Dict[str, Any]
    observed_window: PeriodProjection
    monthly_30d: PeriodProjection
    annual_365d: PeriodProjection
    skus_total: int
    gap_skus_total: int
    skus_selected_count: int
    top_priority_skus: List[PrioritySKU]


def _load_classifier_rates(settings: Settings) -> tuple[float, float, str]:
    """Read holdout scraper recall and human FPR from saved model bundle if present."""
    model_path = settings.traffic_model_path
    if model_path.exists():
        try:
            bundle = joblib.load(model_path)
            metrics = bundle.get("metrics", {})
            scraper_recall = float(
                metrics.get("per_class", {})
                .get("Hostile_Scraper", {})
                .get("recall", 0.95)
            )
            human_fpr = float(metrics.get("human_false_positive_rate", 0.0))
            return scraper_recall, human_fpr, "lightgbm_holdout_metrics"
        except Exception:
            pass
    return 0.95, 0.0, "default_conservative_estimate"


def _load_empirical_baseline(duckdb_path: Path, audit_df: pd.DataFrame) -> Dict[str, Any]:
    """Compute observed traffic costs, conversion rates, and SKU-level AI demand."""
    ready_skus = audit_df.loc[audit_df["is_ai_ready"], "sku_id"].tolist()

    with duckdb.connect(str(duckdb_path), read_only=True) as con:
        con.register("ready_skus_df", pd.DataFrame({"sku_id": ready_skus}))

        window_days = con.execute(
            """
            SELECT GREATEST(
                DATE_DIFF('second', MIN(timestamp), MAX(timestamp)) / 86400.0,
                1.0
            )
            FROM web_traffic_logs
            """
        ).fetchone()[0]

        seg_rows = con.execute(
            """
            SELECT
                traffic_type,
                COUNT(*) AS requests,
                SUM(payload_bytes) / 1073741824.0 AS egress_gb,
                SUM(order_value_inr) AS gmv_inr,
                COUNT(DISTINCT session_id) AS sessions
            FROM web_traffic_logs
            GROUP BY traffic_type
            """
        ).fetchdf()

        # Session-level empirical AI CVR & payload comparing Ready vs. Gap target SKUs.
        ai_cohort_df = con.execute(
            """
            WITH ai_events AS (
                SELECT
                    session_id,
                    event_id,
                    timestamp,
                    endpoint,
                    payload_bytes,
                    purchased,
                    order_value_inr,
                    regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) AS sku_id
                FROM web_traffic_logs
                WHERE traffic_type = 'Friendly_AI_Agent'
            ),
            session_sku AS (
                SELECT
                    session_id,
                    sku_id,
                    COUNT(*) AS hits,
                    ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY COUNT(*) DESC, sku_id) AS rn
                FROM ai_events
                WHERE sku_id != ''
                GROUP BY session_id, sku_id
            ),
            session_stats AS (
                SELECT
                    e.session_id,
                    MAX(CASE WHEN e.purchased THEN 1 ELSE 0 END) AS converted,
                    SUM(e.order_value_inr) AS revenue_inr,
                    AVG(e.payload_bytes) AS avg_payload_bytes,
                    COUNT(*) AS req_count,
                    CASE WHEN r.sku_id IS NOT NULL THEN 1 ELSE 0 END AS is_ready_sku
                FROM ai_events e
                INNER JOIN session_sku ss ON e.session_id = ss.session_id AND ss.rn = 1
                LEFT JOIN ready_skus_df r ON ss.sku_id = r.sku_id
                GROUP BY e.session_id, is_ready_sku
            )
            SELECT
                is_ready_sku,
                COUNT(*) AS sessions,
                SUM(converted) AS orders,
                SUM(revenue_inr) AS gmv_inr,
                AVG(converted) AS cvr,
                AVG(revenue_inr) AS rev_per_session,
                AVG(avg_payload_bytes) AS avg_payload_bytes,
                SUM(req_count) AS requests
            FROM session_stats
            GROUP BY is_ready_sku
            """
        ).fetchdf()

        sku_hits_df = con.execute(
            """
            SELECT
                regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) AS sku_id,
                COUNT(*) AS ai_hits_observed
            FROM web_traffic_logs
            WHERE traffic_type = 'Friendly_AI_Agent'
              AND regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) != ''
            GROUP BY sku_id
            """
        ).fetchdf()

    seg_map = {row["traffic_type"]: row for row in seg_rows.to_dict(orient="records")}
    scraper = seg_map.get(
        "Hostile_Scraper", {"requests": 0, "egress_gb": 0.0, "gmv_inr": 0.0, "sessions": 0}
    )
    ai_seg = seg_map.get(
        "Friendly_AI_Agent", {"requests": 0, "egress_gb": 0.0, "gmv_inr": 0.0, "sessions": 0}
    )
    human = seg_map.get(
        "Human_Shopper", {"requests": 0, "egress_gb": 0.0, "gmv_inr": 0.0, "sessions": 0}
    )

    cohort_map = {int(r["is_ready_sku"]): r for r in ai_cohort_df.to_dict(orient="records")}
    ready_c = cohort_map.get(
        1, {"sessions": 0, "orders": 0, "gmv_inr": 0.0, "cvr": 0.18, "rev_per_session": 0.0, "avg_payload_bytes": 6000.0, "requests": 0}
    )
    gap_c = cohort_map.get(
        0, {"sessions": 0, "orders": 0, "gmv_inr": 0.0, "cvr": 0.02, "rev_per_session": 0.0, "avg_payload_bytes": 65000.0, "requests": 0}
    )

    ready_cvr = float(ready_c["cvr"])
    gap_cvr = float(gap_c["cvr"])
    ready_rps = float(ready_c["rev_per_session"])
    gap_rps = float(gap_c["rev_per_session"])

    # Fallback AOV-based lift estimate if gap bucket happens to have 0 observed orders.
    overall_ai_aov = (
        float(ai_seg["gmv_inr"]) / max(float(ready_c["orders"] + gap_c["orders"]), 1.0)
    )
    rps_delta = max(0.0, ready_rps - gap_rps)
    if rps_delta == 0.0 and ready_cvr > gap_cvr:
        rps_delta = (ready_cvr - gap_cvr) * overall_ai_aov

    return {
        "window_days": round(float(window_days), 2),
        "scraper_requests": int(scraper["requests"]),
        "scraper_egress_gb": float(scraper["egress_gb"]),
        "human_gmv_inr": float(human["gmv_inr"]),
        "ai_requests": int(ai_seg["requests"]),
        "ai_sessions": int(ai_seg["sessions"]),
        "ai_gmv_inr": float(ai_seg["gmv_inr"]),
        "ai_ready_sessions": int(ready_c["sessions"]),
        "ai_gap_sessions": int(gap_c["sessions"]),
        "empirical_ready_cvr": round(ready_cvr, 4),
        "empirical_gap_cvr": round(gap_cvr, 4),
        "empirical_cvr_lift_x": round(ready_cvr / max(gap_cvr, 1e-4), 2),
        "ready_rev_per_session_inr": round(ready_rps, 2),
        "gap_rev_per_session_inr": round(gap_rps, 2),
        "incremental_rps_delta_inr": round(rps_delta, 2),
        "ready_avg_payload_bytes": round(float(ready_c["avg_payload_bytes"]), 1),
        "gap_avg_payload_bytes": round(float(gap_c["avg_payload_bytes"]), 1),
        "ai_gap_requests": int(gap_c["requests"]),
        "sku_hits_df": sku_hits_df,
    }


def _scale_projection(
    days: int,
    scale: float,
    *,
    bandwidth_gb_saved: float,
    egress_savings: float,
    compute_savings: float,
    ai_feed_savings: float,
    fp_risk: float,
    baseline_ai_gmv: float,
    incremental_ai_gmv: float,
    gross_margin_pct: float,
) -> PeriodProjection:
    total_infra = (egress_savings + compute_savings + ai_feed_savings) * scale
    inc_gmv = incremental_ai_gmv * scale
    base_gmv = baseline_ai_gmv * scale
    risk = fp_risk * scale
    net_profit = total_infra + (inc_gmv * gross_margin_pct) - risk
    return PeriodProjection(
        days=days,
        bandwidth_gb_saved=round(bandwidth_gb_saved * scale, 2),
        egress_savings_inr=round(egress_savings * scale, 2),
        compute_savings_inr=round(compute_savings * scale, 2),
        ai_feed_bandwidth_savings_inr=round(ai_feed_savings * scale, 2),
        total_infra_savings_inr=round(total_infra, 2),
        false_positive_revenue_risk_inr=round(risk, 2),
        baseline_ai_gmv_inr=round(base_gmv, 2),
        incremental_ai_gmv_inr=round(inc_gmv, 2),
        projected_total_ai_gmv_inr=round(base_gmv + inc_gmv, 2),
        net_profit_impact_inr=round(net_profit, 2),
    )


def simulate_roi(
    *,
    top_n_skus: int = 50,
    scraper_block_rate: Optional[float] = None,
    human_fpr: Optional[float] = None,
    ai_traffic_growth_multiplier: float = 1.0,
    lift_capture_rate: float = 0.75,
    gross_margin_pct: float = 0.28,
    egress_cost_inr_per_gb: Optional[float] = None,
    origin_compute_inr_per_1k_req: Optional[float] = None,
    settings: Settings | None = None,
    audit_df: pd.DataFrame | None = None,
) -> ROISimulationResult:
    """Compute exact infra savings and incremental AI GMV lift from DuckDB data."""
    cfg = settings or get_settings()
    model_recall, model_fpr, rate_source = _load_classifier_rates(cfg)
    eff_block_rate = (
        max(0.0, min(1.0, scraper_block_rate))
        if scraper_block_rate is not None
        else model_recall
    )
    eff_human_fpr = (
        max(0.0, min(1.0, human_fpr)) if human_fpr is not None else model_fpr
    )
    egress_rate = (
        egress_cost_inr_per_gb
        if egress_cost_inr_per_gb is not None
        else cfg.egress_cost_inr_per_gb
    )
    compute_rate = (
        origin_compute_inr_per_1k_req
        if origin_compute_inr_per_1k_req is not None
        else cfg.origin_compute_inr_per_1k_req
    )

    scored = audit_df.copy() if audit_df is not None else audit_catalog_from_duckdb(cfg.duckdb_path)
    base = _load_empirical_baseline(cfg.duckdb_path, scored)
    sku_hits_df = base.pop("sku_hits_df")
    window_days = float(base["window_days"])

    merged = scored.merge(sku_hits_df, on="sku_id", how="left")
    merged["ai_hits_observed"] = merged["ai_hits_observed"].fillna(0).astype(int)
    gap_df = merged[~merged["is_ai_ready"]].copy()

    # Priority favors in-stock, high-price, heavily-crawled gap SKUs with worst audit gaps.
    in_stock_factor = (gap_df["stock_qty"] > 0).astype(float)
    gap_df["score_headroom"] = (100.0 - gap_df["ai_score"]).clip(lower=0.0)
    gap_df["priority_score"] = (
        in_stock_factor
        * (gap_df["ai_hits_observed"] + 1.0)
        * (gap_df["score_headroom"] / 100.0)
        * (gap_df["price_inr"] ** 0.5)
    ).round(2)
    gap_df.sort_values("priority_score", ascending=False, inplace=True)

    selected_count = max(0, min(int(top_n_skus), len(gap_df)))
    selected = gap_df.head(selected_count).copy()

    # Share of gap AI traffic addressed by optimizing the top-N selected SKUs.
    total_gap_hits = float(gap_df["ai_hits_observed"].sum())
    selected_hits = float(selected["ai_hits_observed"].sum())
    traffic_coverage = (
        selected_hits / total_gap_hits
        if total_gap_hits > 0
        else (selected_count / max(len(gap_df), 1))
    )

    # 1. Hostile scraper defense savings (observed window).
    scraper_bw_saved_gb = base["scraper_egress_gb"] * eff_block_rate
    egress_savings = scraper_bw_saved_gb * egress_rate
    compute_savings = ((base["scraper_requests"] * eff_block_rate) / 1000.0) * compute_rate

    # 2. AI JSON-LD feed payload reduction savings on optimized gap SKUs.
    bytes_delta_per_req = max(
        0.0, base["gap_avg_payload_bytes"] - base["ready_avg_payload_bytes"]
    )
    ai_feed_saved_gb = (
        base["ai_gap_requests"]
        * traffic_coverage
        * ai_traffic_growth_multiplier
        * bytes_delta_per_req
    ) / 1073741824.0
    ai_feed_savings = ai_feed_saved_gb * egress_rate

    # 3. False-positive friction deduction (revenue at risk from wrongly blocking humans).
    fp_risk = base["human_gmv_inr"] * eff_human_fpr

    # 4. Incremental AI GMV lift on selected top-N gap SKUs.
    baseline_ai_gmv = base["ai_gmv_inr"]
    addressed_gap_sessions = (
        base["ai_gap_sessions"] * traffic_coverage * ai_traffic_growth_multiplier
    )
    incremental_ai_gmv = (
        addressed_gap_sessions
        * base["incremental_rps_delta_inr"]
        * max(0.0, min(1.0, lift_capture_rate))
    )

    month_scale = 30.0 / window_days
    year_scale = 365.0 / window_days

    total_bw_saved = scraper_bw_saved_gb + ai_feed_saved_gb
    obs_proj = _scale_projection(
        days=int(round(window_days)),
        scale=1.0,
        bandwidth_gb_saved=total_bw_saved,
        egress_savings=egress_savings,
        compute_savings=compute_savings,
        ai_feed_savings=ai_feed_savings,
        fp_risk=fp_risk,
        baseline_ai_gmv=baseline_ai_gmv,
        incremental_ai_gmv=incremental_ai_gmv,
        gross_margin_pct=gross_margin_pct,
    )
    month_proj = _scale_projection(
        days=30,
        scale=month_scale,
        bandwidth_gb_saved=total_bw_saved,
        egress_savings=egress_savings,
        compute_savings=compute_savings,
        ai_feed_savings=ai_feed_savings,
        fp_risk=fp_risk,
        baseline_ai_gmv=baseline_ai_gmv,
        incremental_ai_gmv=incremental_ai_gmv,
        gross_margin_pct=gross_margin_pct,
    )
    year_proj = _scale_projection(
        days=365,
        scale=year_scale,
        bandwidth_gb_saved=total_bw_saved,
        egress_savings=egress_savings,
        compute_savings=compute_savings,
        ai_feed_savings=ai_feed_savings,
        fp_risk=fp_risk,
        baseline_ai_gmv=baseline_ai_gmv,
        incremental_ai_gmv=incremental_ai_gmv,
        gross_margin_pct=gross_margin_pct,
    )

    # Allocate estimated monthly incremental GMV across selected SKUs proportionally.
    sel_hit_denom = max(float(selected["ai_hits_observed"].sum()), 1.0)
    priority_list: List[PrioritySKU] = []
    for row in selected.head(20).to_dict(orient="records"):
        share = (
            float(row["ai_hits_observed"]) / sel_hit_denom
            if selected_hits > 0
            else 1.0 / max(selected_count, 1)
        )
        priority_list.append(
            PrioritySKU(
                sku_id=row["sku_id"],
                title=row["title"],
                category=row["category"],
                price_inr=round(float(row["price_inr"]), 2),
                stock_qty=int(row["stock_qty"]),
                ai_score=round(float(row["ai_score"]), 1),
                ai_hits_observed=int(row["ai_hits_observed"]),
                priority_score=float(row["priority_score"]),
                est_monthly_incremental_gmv_inr=round(
                    month_proj.incremental_ai_gmv_inr * share, 2
                ),
            )
        )

    return ROISimulationResult(
        assumptions={
            "top_n_skus": selected_count,
            "scraper_block_rate": round(eff_block_rate, 4),
            "human_false_positive_rate": round(eff_human_fpr, 6),
            "defense_rate_source": rate_source,
            "ai_traffic_growth_multiplier": round(ai_traffic_growth_multiplier, 2),
            "lift_capture_rate": round(lift_capture_rate, 2),
            "gross_margin_pct": round(gross_margin_pct, 2),
            "egress_cost_inr_per_gb": egress_rate,
            "origin_compute_inr_per_1k_req": compute_rate,
        },
        empirical_baseline=base,
        observed_window=obs_proj,
        monthly_30d=month_proj,
        annual_365d=year_proj,
        skus_total=int(len(scored)),
        gap_skus_total=int(len(gap_df)),
        skus_selected_count=selected_count,
        top_priority_skus=priority_list,
    )


def run_scenario_comparison(
    settings: Settings | None = None,
) -> pd.DataFrame:
    """Compare Conservative, Base, and Aggressive annual ROI scenarios."""
    cfg = settings or get_settings()
    audit_df = audit_catalog_from_duckdb(cfg.duckdb_path)
    scenarios = [
        ("Conservative", {"top_n_skus": 50, "ai_traffic_growth_multiplier": 1.0, "lift_capture_rate": 0.50}),
        ("Base", {"top_n_skus": 100, "ai_traffic_growth_multiplier": 1.5, "lift_capture_rate": 0.75}),
        ("Aggressive", {"top_n_skus": 211, "ai_traffic_growth_multiplier": 2.5, "lift_capture_rate": 0.90}),
    ]
    rows: List[Dict[str, Any]] = []
    for name, params in scenarios:
        res = simulate_roi(settings=cfg, audit_df=audit_df, **params)
        ann = res.annual_365d
        rows.append(
            {
                "scenario": name,
                "skus_optimized": res.skus_selected_count,
                "ai_growth_x": params["ai_traffic_growth_multiplier"],
                "annual_bw_saved_gb": ann.bandwidth_gb_saved,
                "annual_infra_savings_inr": ann.total_infra_savings_inr,
                "annual_incremental_gmv_inr": ann.incremental_ai_gmv_inr,
                "annual_net_profit_impact_inr": ann.net_profit_impact_inr,
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    res = simulate_roi(top_n_skus=50)
    print(f"Observed window: {res.empirical_baseline['window_days']} days")
    print(
        f"Empirical AI CVR -> Ready: {res.empirical_baseline['empirical_ready_cvr']:.2%} "
        f"vs Gap: {res.empirical_baseline['empirical_gap_cvr']:.2%} "
        f"({res.empirical_baseline['empirical_cvr_lift_x']}x)"
    )
    print(
        f"Monthly (30d) -> Infra saved: INR {res.monthly_30d.total_infra_savings_inr:,.2f} "
        f"({res.monthly_30d.bandwidth_gb_saved:.2f} GB) | "
        f"Incremental AI GMV: INR {res.monthly_30d.incremental_ai_gmv_inr:,.2f} | "
        f"Net Profit Impact: INR {res.monthly_30d.net_profit_impact_inr:,.2f}"
    )
    print(
        f"Annual (365d) -> Infra saved: INR {res.annual_365d.total_infra_savings_inr:,.2f} | "
        f"Incremental AI GMV: INR {res.annual_365d.incremental_ai_gmv_inr:,.2f} | "
        f"Net Profit Impact: INR {res.annual_365d.net_profit_impact_inr:,.2f}"
    )


if __name__ == "__main__":
    main()
