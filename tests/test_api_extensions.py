"""Verification tests for frontend-supporting FastAPI endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api import create_app


def test_catalog_sql_endpoints_and_readonly_guard() -> None:
    with TestClient(create_app()) as tc:
        # CORS explicitly allows http://localhost:3000
        opt = tc.options(
            "/catalog/skus",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert opt.status_code == 200
        assert opt.headers.get("access-control-allow-origin") == "http://localhost:3000"

        # /catalog/skus returns 500 audited SKUs + empirical ROI baseline
        cat = tc.get("/catalog/skus?limit=500")
        assert cat.status_code == 200
        c_data = cat.json()
        assert c_data["total"] == 500
        assert len(c_data["skus"]) == 500
        assert c_data["gap_count"] >= 200
        assert c_data["roi_baseline"]["empirical_ready_cvr"] > c_data["roi_baseline"]["empirical_gap_cvr"]

        # /sql/queries returns all 6 CTE/window queries + diagnostics
        qs = tc.get("/sql/queries")
        assert qs.status_code == 200
        q_data = qs.json()
        assert len(q_data["queries"]) == 6
        assert q_data["model_diagnostics"]["macro_f1"] >= 0.98

        # /sql/run executes preset Q2 safely and reports execution_ms
        r_q2 = tc.post("/sql/run", json={"query_id": "Q2", "limit": 20})
        assert r_q2.status_code == 200
        r2_data = r_q2.json()
        assert r2_data["query_id"] == "Q2"
        assert r2_data["execution_ms"] >= 0
        assert len(r2_data["rows"]) == 20

        # /sql/run executes custom read-only SELECT
        r_ok = tc.post(
            "/sql/run",
            json={"sql": "SELECT COUNT(*) AS n FROM product_catalog"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["rows"][0]["n"] == 500

        # /sql/run rejects mutating or multi-statement SQL
        for bad_sql in (
            "DROP TABLE web_traffic_logs",
            "DELETE FROM product_catalog",
            "SELECT 1; DROP TABLE product_catalog",
            "COPY product_catalog TO 'evil.csv'",
        ):
            r_bad = tc.post("/sql/run", json={"sql": bad_sql})
            assert r_bad.status_code == 400, f"Expected 400 for: {bad_sql}"
