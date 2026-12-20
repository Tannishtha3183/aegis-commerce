"""Phase 3 tests for the FastAPI microservice (src/api.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import httpx
import pytest
from fastapi.testclient import TestClient

from config.settings import Settings
from src import api as api_module


@pytest.fixture()
def client(tmp_path: Path):
    base = Settings()
    cfg = Settings(
        duckdb_path=base.duckdb_path,
        traffic_model_path=base.traffic_model_path,
        llm_cache_path=tmp_path / "api_llm_cache.json",
    )
    app = api_module.create_app(settings=cfg)
    with TestClient(app) as tc:
        yield tc


def test_health_endpoint_cors_and_timing_header(client: TestClient) -> None:
    resp = client.get("/health", headers={"Origin": "http://localhost:8501"})
    assert resp.status_code == 200
    assert "x-process-time-ms" in resp.headers
    assert float(resp.headers["x-process-time-ms"]) >= 0.0
    assert resp.headers.get("access-control-allow-origin") in ("*", "http://localhost:8501")

    data = resp.json()
    assert data["status"] == "healthy"
    assert data["duckdb"]["connected"] is True
    assert data["duckdb"]["web_traffic_logs_rows"] == 50_000
    assert data["duckdb"]["product_catalog_rows"] == 500
    assert data["model"]["ready"] is True
    assert data["model"]["macro_f1"] >= 0.98


def test_metrics_traffic_caching_and_json_safety(client: TestClient) -> None:
    first = client.get("/metrics/traffic?refresh=true")
    assert first.status_code == 200
    assert "x-process-time-ms" in first.headers
    p1 = first.json()
    assert p1["cache_hit"] is False
    assert p1["headline_kpis"]["total_requests"] == 50_000
    assert p1["headline_kpis"]["scraper_wasted_bandwidth_gb"] > 0
    assert p1["headline_kpis"]["ai_agent_revenue_inr"] > 0
    assert len(p1["funnel"]) == 3
    assert len(p1["bandwidth_vs_ai_roi"]) == 3
    assert len(p1["catalog_readiness"]) == 4
    assert len(p1["top_burst_sessions"]) == 10
    assert len(p1["top_burst_ips"]) == 10
    # Strict JSON compliance (no NaN/Inf).
    json.dumps(p1, allow_nan=False)

    second = client.get("/metrics/traffic")
    assert second.status_code == 200
    assert second.json()["cache_hit"] is True


def test_predict_session_under_20ms_all_classes(client: TestClient) -> None:
    cases = [
        (
            {
                "session_id": "LIVE-SCRAPER-01",
                "requests_per_minute": 880.0,
                "endpoint_entropy": 5.4,
                "avg_request_interval_ms": 62.0,
                "cart_progression_ratio": 0.0,
                "ua_signature_score": 0.0,  # Stealth spoofed Chrome UA
                "event_count": 46,
                "avg_payload_bytes": 152000.0,
                "product_endpoint_ratio": 1.0,
                "structured_endpoint_ratio": 0.0,
            },
            "Hostile_Scraper",
            "TARPIT_OR_BLOCK_SCRAPER",
        ),
        (
            {
                "session_id": "LIVE-AGENT-01",
                "requests_per_minute": 55.0,
                "endpoint_entropy": 1.2,
                "avg_request_interval_ms": 980.0,
                "cart_progression_ratio": 0.5,
                "ua_signature_score": 1.0,
                "event_count": 5,
                "avg_payload_bytes": 5200.0,
                "product_endpoint_ratio": 0.2,
                "structured_endpoint_ratio": 0.6,
            },
            "Friendly_AI_Agent",
            "SERVE_FAST_LLM_JSON_FEED",
        ),
        (
            {
                "session_id": "LIVE-HUMAN-01",
                "requests_per_minute": 7.0,
                "endpoint_entropy": 2.3,
                "avg_request_interval_ms": 7400.0,
                "cart_progression_ratio": 0.5,
                "ua_signature_score": 0.0,
                "event_count": 7,
                "avg_payload_bytes": 128000.0,
                "product_endpoint_ratio": 0.4,
                "structured_endpoint_ratio": 0.0,
            },
            "Human_Shopper",
            "ALLOW_HUMAN",
        ),
    ]

    for payload, exp_class, exp_action in cases:
        resp = client.post("/predict/session", json=payload)
        assert resp.status_code == 200
        proc_ms = float(resp.headers["x-process-time-ms"])
        data = resp.json()
        assert data["predicted_class"] == exp_class
        assert data["recommended_action"] == exp_action
        assert data["inference_ms"] < 20.0
        assert proc_ms < 20.0, f"Endpoint exceeded 20ms SLA: {proc_ms:.3f}ms"
        assert abs(sum(data["probabilities"].values()) - 1.0) < 0.01


def test_audit_product_direct_input_and_cache(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    payload: Dict[str, Any] = {
        "sku_id": "API-SKU-1",
        "title": "BOAT Airdopes 141",
        "brand": "boAt",
        "category": "Electronics",
        "price_inr": 1299.0,
        "mrp_inr": 4490.0,
        "description": "good item fast delivery check pic!!",
        "stock_qty": 75,
        "use_llm": True,
    }
    first = client.post("/audit/product", json=payload)
    assert first.status_code == 200
    assert "x-process-time-ms" in first.headers
    d1 = first.json()
    assert d1["scraped_from_url"] is False
    assert d1["score_after"]["total_score"] > d1["score_before"]["total_score"]
    assert d1["score_delta"] >= 30.0
    assert d1["schema_json_ld"]["@context"] == "https://schema.org"
    assert d1["schema_json_ld"]["@type"] == "Product"
    assert d1["schema_json_ld"]["offers"]["priceCurrency"] == "INR"
    assert d1["cache_hit"] is False

    second = client.post("/audit/product", json=payload)
    assert second.status_code == 200
    assert second.json()["cache_hit"] is True


def test_audit_product_url_scraping_and_ssrf_protection(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # SSRF targets must be rejected cleanly with HTTP 400 structured errors.
    blocked_urls = [
        "http://127.0.0.1:8000/health",
        "http://localhost:8501",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
        "http://10.0.0.5/internal",
    ]
    for bad_url in blocked_urls:
        resp = client.post("/audit/product", json={"product_url": bad_url})
        assert resp.status_code == 400, f"Expected 400 for {bad_url}, got {resp.status_code}"
        assert resp.json()["error"]["code"] == "HTTP_400"
        assert "x-process-time-ms" in resp.headers

    # Mock public HTML fetch to test real BeautifulSoup4 parsing + JSON-LD extraction.
    sample_html = """
    <html>
      <head>
        <title>Prestige Induction Cooktop 2000W</title>
        <meta property="og:title" content="Prestige Induction Cooktop 2000W - Black" />
        <meta property="og:description" content="Compact induction cooktop." />
        <meta property="product:price:amount" content="2199" />
      </head>
      <body>
        <h1>Prestige Induction Cooktop 2000W</h1>
        <table>
          <tr><th>Material</th><td>Ceramic Glass</td></tr>
          <tr><th>Power</th><td>2000W</td></tr>
        </table>
      </body>
    </html>
    """
    monkeypatch.setattr(
        api_module,
        "_safe_fetch_html",
        lambda url, timeout_s=4.0: (sample_html, url),
    )
    resp = client.post(
        "/audit/product",
        json={"product_url": "https://example.com/product/induction-2000w", "use_llm": False},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["scraped_from_url"] is True
    assert data["extracted_product"]["price_inr"] == 2199.0
    assert data["extracted_product"]["category"] == "Kitchen"
    assert data["extracted_product"]["specs_json"]["Power"] == "2000W"
    # Verify URL-derived SKU ID is deterministic SHA-256 based (no salted Python hash()).
    import hashlib
    expected_sku = "URL-" + hashlib.sha256(
        b"https://example.com/product/induction-2000w"
    ).hexdigest()[:6].upper()
    assert data["sku_id"] == expected_sku
    assert data["score_after"]["total_score"] > data["score_before"]["total_score"]

    # Simulate timeout -> HTTP 504 structured error.
    def _timeout(url: str, timeout_s: float = 4.0):
        raise httpx.ReadTimeout("timed out")

    # Test real _safe_fetch_html timeout mapping by patching httpx.Client.stream.
    class _TimeoutClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            raise httpx.ReadTimeout("timed out")

    monkeypatch.undo()
    monkeypatch.setattr(api_module, "_validate_public_http_url", lambda url: url)
    monkeypatch.setattr(api_module.httpx, "Client", _TimeoutClient)
    timeout_resp = client.post(
        "/audit/product",
        json={"product_url": "https://example.com/slow-product"},
    )
    assert timeout_resp.status_code == 504
    assert timeout_resp.json()["error"]["code"] == "HTTP_504"


def test_structured_validation_errors(client: TestClient) -> None:
    bad_session = client.post(
        "/predict/session",
        json={"requests_per_minute": -5, "endpoint_entropy": 2.0, "avg_request_interval_ms": 100},
    )
    assert bad_session.status_code == 422
    assert bad_session.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "x-process-time-ms" in bad_session.headers

    empty_audit = client.post("/audit/product", json={"description": "missing title and price"})
    assert empty_audit.status_code == 422
    assert empty_audit.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "x-process-time-ms" in empty_audit.headers
