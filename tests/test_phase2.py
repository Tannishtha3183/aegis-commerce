"""Phase 2 unit & integration tests for classifier, shelf auditor, and ROI simulator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

from config.settings import Settings, get_settings
from src import roi_simulator, shelf_auditor, traffic_classifier


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


def _sample_dirty_sku() -> Dict[str, Any]:
    return {
        "sku_id": "SKU-TEST-DIRTY",
        "title": "NOISE 65W GaN Fast Wall Ch",
        "brand": "Noise",
        "category": "Electronics",
        "price_inr": 1499.0,
        "mrp_inr": 2999.0,
        "description": "BEST PRICE!! limited stock call store <b>Sale</b>",
        "specs_json": '{"misc":"assorted"}',
        "has_json_ld": False,
        "stock_qty": 120,
    }


def _sample_clean_sku() -> Dict[str, Any]:
    return {
        "sku_id": "SKU-TEST-CLEAN",
        "title": "Prestige Stainless Steel Pressure Cooker 5L - Brushed Silver",
        "brand": "Prestige",
        "category": "Kitchen",
        "price_inr": 2499.0,
        "mrp_inr": 3499.0,
        "description": (
            "Prestige Stainless Steel Pressure Cooker 5L crafted from durable 304 "
            "Stainless Steel with 5 Litre capacity. Engineered for Indian cooking styles "
            "with easy-clean finish, sturdy grip, and 60-month manufacturer warranty."
        ),
        "specs_json": json.dumps(
            {
                "capacity": "5 Litre",
                "material": "304 Stainless Steel",
                "warranty_months": 60,
                "power_watts": "non-electric",
                "dishwasher_safe": True,
                "induction_compatible": True,
                "color": "Brushed Silver",
                "country_of_origin": "India",
            }
        ),
        "has_json_ld": True,
        "stock_qty": 85,
    }


def test_traffic_classifier_trains_under_2s_and_saves_artifact(
    settings: Settings,
    tmp_path: Path,
) -> None:
    model_path = tmp_path / "traffic_model.joblib"
    bundle = traffic_classifier.train_traffic_classifier(
        settings=settings,
        model_path=model_path,
    )
    assert model_path.exists()
    metrics = bundle["metrics"]
    assert metrics["train_seconds"] < 2.0, (
        f"LightGBM training exceeded 2s SLA: {metrics['train_seconds']:.3f}s"
    )
    assert metrics["macro_f1"] >= 0.98
    assert metrics["stealth_scraper_support"] > 0
    assert metrics["stealth_scraper_recall"] >= 0.90
    assert set(bundle["policy_map"].values()) == {
        "ALLOW_HUMAN",
        "TARPIT_OR_BLOCK_SCRAPER",
        "SERVE_FAST_LLM_JSON_FEED",
    }

    # Verify real workspace artifact exists after CLI run or load helper.
    prod_bundle = traffic_classifier.load_or_train_classifier(settings=settings)
    assert prod_bundle["feature_columns"] == list(traffic_classifier.FEATURE_COLUMNS)


def test_traffic_policy_recommendations_and_safeguard(settings: Settings) -> None:
    bundle = traffic_classifier.load_or_train_classifier(settings=settings)

    scraper_decision = traffic_classifier.predict_session_policy(
        {
            "requests_per_minute": 850.0,
            "endpoint_entropy": 5.3,
            "avg_request_interval_ms": 65.0,
            "p95_request_interval_ms": 130.0,
            "cart_progression_ratio": 0.0,
            "ua_signature_score": 0.0,  # Stealth spoofed browser UA!
            "event_count": 48.0,
            "avg_payload_bytes": 150000.0,
            "product_endpoint_ratio": 1.0,
            "structured_endpoint_ratio": 0.0,
        },
        bundle=bundle,
    )
    assert scraper_decision["predicted_class"] == "Hostile_Scraper"
    assert scraper_decision["recommended_action"] == "TARPIT_OR_BLOCK_SCRAPER"

    ai_decision = traffic_classifier.predict_session_policy(
        {
            "requests_per_minute": 60.0,
            "endpoint_entropy": 1.2,
            "avg_request_interval_ms": 950.0,
            "p95_request_interval_ms": 1500.0,
            "cart_progression_ratio": 0.5,
            "ua_signature_score": 1.0,
            "event_count": 5.0,
            "avg_payload_bytes": 5500.0,
            "product_endpoint_ratio": 0.2,
            "structured_endpoint_ratio": 0.6,
        },
        bundle=bundle,
    )
    assert ai_decision["predicted_class"] == "Friendly_AI_Agent"
    assert ai_decision["recommended_action"] == "SERVE_FAST_LLM_JSON_FEED"

    human_decision = traffic_classifier.predict_session_policy(
        {
            "requests_per_minute": 6.5,
            "endpoint_entropy": 2.4,
            "avg_request_interval_ms": 7800.0,
            "p95_request_interval_ms": 19000.0,
            "cart_progression_ratio": 0.5,
            "ua_signature_score": 0.0,
            "event_count": 7.0,
            "avg_payload_bytes": 125000.0,
            "product_endpoint_ratio": 0.4,
            "structured_endpoint_ratio": 0.0,
        },
        bundle=bundle,
    )
    assert human_decision["predicted_class"] == "Human_Shopper"
    assert human_decision["recommended_action"] == "ALLOW_HUMAN"

    # Fail-open safeguard: uncertain scraper prediction with real cart intent allows human.
    safe = traffic_classifier.recommend_edge_action(
        predicted_class="Hostile_Scraper",
        class_probabilities={
            "Hostile_Scraper": 0.48,
            "Human_Shopper": 0.42,
            "Friendly_AI_Agent": 0.10,
        },
        features={
            "requests_per_minute": 40.0,
            "avg_request_interval_ms": 900.0,
            "cart_progression_ratio": 0.5,
            "structured_endpoint_ratio": 0.0,
        },
    )
    assert safe["recommended_action"] == "ALLOW_HUMAN"
    assert safe["safeguard_triggered"] is True


def test_shelf_auditor_scoring_dimensions_and_bounds() -> None:
    clean_score = shelf_auditor.audit_sku(_sample_clean_sku())
    dirty_score = shelf_auditor.audit_sku(_sample_dirty_sku())

    assert len(clean_score.dimensions) == 5
    assert sum(d.max_score for d in clean_score.dimensions) == 100.0
    assert clean_score.total_score >= 80.0
    assert clean_score.is_ai_ready is True

    assert dirty_score.total_score < 50.0
    assert dirty_score.is_ai_ready is False
    assert len(dirty_score.gaps) >= 3

    # Misleading JSON-LD flag on empty specs should receive partial credit only (10/20).
    misleading = {**_sample_dirty_sku(), "has_json_ld": True}
    misleading_score = shelf_auditor.audit_sku(misleading)
    ld_dim = next(d for d in misleading_score.dimensions if "JSON-LD" in d.name)
    assert ld_dim.score == 10.0


def test_optimize_sku_fallback_json_ld_and_disk_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    cache_file = tmp_path / "llm_cache.json"
    sku = _sample_dirty_sku()

    first = shelf_auditor.optimize_sku_for_ai(sku, use_llm=True, cache_path=cache_file)
    assert first.source == "deterministic_fallback"
    assert first.cache_hit is False
    assert first.score_after.total_score > first.score_before.total_score
    assert first.score_delta >= 30.0
    assert first.score_after.is_ai_ready is True

    # Validate copy-pasteable schema.org/Product JSON-LD.
    ld = json.loads(first.schema_json_ld_str)
    assert ld["@context"] == "https://schema.org"
    assert ld["@type"] == "Product"
    assert ld["sku"] == sku["sku_id"]
    assert ld["brand"]["@type"] == "Brand"
    assert ld["offers"]["priceCurrency"] == "INR"
    assert ld["offers"]["price"] == 1499.0
    assert ld["offers"]["availability"] == "https://schema.org/InStock"
    assert len(ld["additionalProperty"]) >= 4

    # Repeat call must return instantly from cache.
    assert cache_file.exists()
    second = shelf_auditor.optimize_sku_for_ai(sku, use_llm=True, cache_path=cache_file)
    assert second.cache_hit is True
    assert second.latency_ms < 10.0
    assert second.score_after.total_score == first.score_after.total_score


def test_optimize_sku_gemini_live_path_and_error_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    cache_file = tmp_path / "gemini_cache.json"
    sku = _sample_dirty_sku()

    # 1. Simulate API failure -> seamless deterministic fallback, no crash.
    monkeypatch.setenv("GEMINI_API_KEY", "fake-test-key")

    def _boom(*_args, **_kwargs):
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    monkeypatch.setattr(shelf_auditor, "_call_gemini_optimizer", _boom)
    monkeypatch.setattr(shelf_auditor, "_GEMINI_COOLDOWN_UNTIL", 0.0)
    fb = shelf_auditor.optimize_sku_for_ai(sku, use_llm=True, cache_path=cache_file)
    assert fb.source == "deterministic_fallback"
    assert fb.score_after.total_score > fb.score_before.total_score
    assert shelf_auditor._GEMINI_COOLDOWN_UNTIL > 0.0

    # 2. Reset cooldown and simulate Gemini succeeding -> must NOT be poisoned by fallback cache entry!
    monkeypatch.setattr(shelf_auditor, "_GEMINI_COOLDOWN_UNTIL", 0.0)
    def _mock_gemini(*_args, **_kwargs):
        return {
            "agent_evaluation": {
                "agent_critique": "Clean mock critique.",
                "competitor_comparison_summary": "Now competitive in shortlist.",
                "recommendation_probability_before": 0.30,
                "recommendation_probability_after": None,
            },
            "optimized_title": "Noise 65W GaN Fast Wall Charger (Compact)",
            "optimized_description": (
                "Noise 65W GaN Fast Wall Charger built for everyday travel, commuting, "
                "and work-from-home charging across India. Priced at INR 1,499.00 vs MRP "
                "INR 2,999.00 (50.0% off). In stock with structured specifications."
            ),
            "bullet_specs": [
                "Brand: Noise | Category: Electronics",
                "Power Output: 65W GaN",
                "Pricing: INR 1,499.00 (MRP INR 2,999.00, 50.0% off)",
                "Availability: In Stock",
            ],
            "structured_specs": {
                "brand": "Noise",
                "category": "Electronics",
                "product_type": "GaN Fast Wall Charger",
                "power_watts": 65,
                "price_inr": 1499.0,
                "mrp_inr": 2999.0,
                "discount_pct": 50.0,
                "stock_status": "In Stock",
            },
        }

    monkeypatch.setattr(shelf_auditor, "_call_gemini_optimizer", _mock_gemini)
    live = shelf_auditor.optimize_sku_for_ai(sku, use_llm=True, cache_path=cache_file)
    assert live.source == "gemini-3.5-flash-lite"
    assert live.cache_hit is False
    assert live.score_after.is_ai_ready is True

    live_cached = shelf_auditor.optimize_sku_for_ai(sku, use_llm=True, cache_path=cache_file)
    assert live_cached.source == "gemini-3.5-flash-lite"
    assert live_cached.cache_hit is True


def test_roi_simulator_empirical_math_and_scenarios(settings: Settings) -> None:
    # Ensure LightGBM bundle exists so simulator consumes real holdout metrics.
    traffic_classifier.load_or_train_classifier(settings=settings)
    res = roi_simulator.simulate_roi(top_n_skus=50, settings=settings)

    assert res.assumptions["defense_rate_source"] == "lightgbm_holdout_metrics"
    assert res.empirical_baseline["empirical_ready_cvr"] > res.empirical_baseline["empirical_gap_cvr"]
    assert res.monthly_30d.bandwidth_gb_saved > 0
    assert res.monthly_30d.total_infra_savings_inr > 0
    assert res.monthly_30d.incremental_ai_gmv_inr > 0
    assert res.annual_365d.net_profit_impact_inr > res.monthly_30d.net_profit_impact_inr > res.observed_window.net_profit_impact_inr
    assert res.skus_selected_count == 50
    assert len(res.top_priority_skus) == 20

    grid = roi_simulator.run_scenario_comparison(settings=settings)
    assert list(grid["scenario"]) == ["Conservative", "Base", "Aggressive"]
    profits = grid["annual_net_profit_impact_inr"].tolist()
    assert profits[0] <= profits[1] <= profits[2]
