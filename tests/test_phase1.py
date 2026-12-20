"""Phase 1 verification suite for DuckDB schema, realism, SLA, and SQL analytics."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import List

import duckdb
import pytest

from config.settings import Settings, get_settings
from src.data_generator import build_database

REQUIRED_TRAFFIC_COLUMNS = {
    "event_id",
    "timestamp",
    "session_id",
    "ip_hash",
    "user_agent",
    "endpoint",
    "request_interval_ms",
    "payload_bytes",
    "cart_added",
    "purchased",
    "order_value_inr",
    "traffic_type",
}

REQUIRED_CATALOG_COLUMNS = {
    "sku_id",
    "title",
    "brand",
    "category",
    "price_inr",
    "mrp_inr",
    "description",
    "specs_json",
    "has_json_ld",
    "stock_qty",
}


def load_sql_queries(sql_path: Path) -> List[str]:
    """Split a multi-query SQL file into executable statements, stripping comments."""
    raw = sql_path.read_text(encoding="utf-8")
    no_line_comments = re.sub(r"--[^\n]*", "", raw)
    return [stmt.strip() for stmt in no_line_comments.split(";") if stmt.strip()]


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


@pytest.fixture(scope="session")
def db_con(settings: Settings):
    if not settings.duckdb_path.exists():
        pytest.fail(
            f"Expected DuckDB database at {settings.duckdb_path}. "
            "Run `python src/data_generator.py` first."
        )
    con = duckdb.connect(str(settings.duckdb_path), read_only=True)
    try:
        yield con
    finally:
        con.close()


def test_generator_runtime_under_3_seconds(tmp_path: Path) -> None:
    """Generator must build full 50k + 500 datasets in under 3.0 seconds."""
    cfg = Settings(duckdb_path=tmp_path / "bench.duckdb")
    summary = build_database(cfg)
    assert summary.elapsed_seconds < 3.0, (
        f"Data generation exceeded 3s SLA: {summary.elapsed_seconds:.3f}s"
    )
    assert summary.product_rows == 500
    assert summary.traffic_rows == 50_000


def test_tables_and_row_counts(db_con: duckdb.DuckDBPyConnection) -> None:
    tables = {
        row[0]
        for row in db_con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
        ).fetchall()
    }
    assert {"web_traffic_logs", "product_catalog"}.issubset(tables)

    traffic_count = db_con.execute("SELECT COUNT(*) FROM web_traffic_logs").fetchone()[0]
    unique_events = db_con.execute(
        "SELECT COUNT(DISTINCT event_id) FROM web_traffic_logs"
    ).fetchone()[0]
    catalog_count = db_con.execute("SELECT COUNT(*) FROM product_catalog").fetchone()[0]
    assert traffic_count == 50_000
    assert unique_events == 50_000
    assert catalog_count == 500


def test_schemas_and_no_nulls(db_con: duckdb.DuckDBPyConnection) -> None:
    traffic_cols = {
        row[0] for row in db_con.execute("DESCRIBE web_traffic_logs").fetchall()
    }
    catalog_cols = {
        row[0] for row in db_con.execute("DESCRIBE product_catalog").fetchall()
    }
    assert traffic_cols == REQUIRED_TRAFFIC_COLUMNS
    assert catalog_cols == REQUIRED_CATALOG_COLUMNS

    for col in REQUIRED_TRAFFIC_COLUMNS:
        nulls = db_con.execute(
            f"SELECT COUNT(*) FROM web_traffic_logs WHERE {col} IS NULL"
        ).fetchone()[0]
        assert nulls == 0, f"Unexpected NULLs in web_traffic_logs.{col}"

    for col in REQUIRED_CATALOG_COLUMNS:
        nulls = db_con.execute(
            f"SELECT COUNT(*) FROM product_catalog WHERE {col} IS NULL"
        ).fetchone()[0]
        assert nulls == 0, f"Unexpected NULLs in product_catalog.{col}"


def test_product_catalog_quality_and_40pct_messy(
    db_con: duckdb.DuckDBPyConnection,
) -> None:
    cat_counts = dict(
        db_con.execute(
            "SELECT category, COUNT(*) FROM product_catalog GROUP BY category"
        ).fetchall()
    )
    assert cat_counts == {
        "Electronics": 125,
        "Kitchen": 125,
        "Apparel": 125,
        "Groceries": 125,
    }

    bad_pricing = db_con.execute(
        "SELECT COUNT(*) FROM product_catalog WHERE price_inr <= 0 OR price_inr > mrp_inr OR stock_qty < 0"
    ).fetchone()[0]
    assert bad_pricing == 0

    rows = db_con.execute(
        "SELECT category, description, specs_json, has_json_ld FROM product_catalog"
    ).fetchall()
    dirty_by_cat = {}
    for category, desc, specs_raw, _has_ld in rows:
        parsed = json.loads(specs_raw)
        assert isinstance(parsed, dict)
        if len(parsed) <= 1:
            assert len(desc.strip()) < 80
            dirty_by_cat[category] = dirty_by_cat.get(category, 0) + 1

    total_dirty = sum(dirty_by_cat.values())
    assert total_dirty == 200, f"Expected 200 messy SKUs (40%), got {total_dirty}"
    assert len(set(dirty_by_cat.values())) > 1, (
        "Expected varied readiness gaps across categories"
    )


def test_web_traffic_behavioral_realism(db_con: duckdb.DuckDBPyConnection) -> None:
    # Verify all 3 traffic segments exist.
    segs = {
        row[0]
        for row in db_con.execute(
            "SELECT DISTINCT traffic_type FROM web_traffic_logs"
        ).fetchall()
    }
    assert segs == {"Human_Shopper", "Hostile_Scraper", "Friendly_AI_Agent"}

    # Verify all 4 required AI agent user agents appear.
    for bot_token in ("ChatGPT-User", "PerplexityBot", "OAI-SearchBot", "AmazonRufus"):
        cnt = db_con.execute(
            "SELECT COUNT(*) FROM web_traffic_logs "
            "WHERE traffic_type = 'Friendly_AI_Agent' AND user_agent LIKE ?",
            [f"%{bot_token}%"],
        ).fetchone()[0]
        assert cnt > 0, f"Missing AI agent user agent token: {bot_token}"

    # Hostile_Scraper invariants: /product/ endpoints, <150ms interval, 0% cart/purchase.
    scraper_stats = db_con.execute(
        """
        SELECT
            COUNT(*),
            SUM(CASE WHEN endpoint NOT LIKE '/product/%' THEN 1 ELSE 0 END),
            MAX(request_interval_ms),
            SUM(CASE WHEN cart_added THEN 1 ELSE 0 END),
            SUM(CASE WHEN purchased THEN 1 ELSE 0 END),
            SUM(order_value_inr)
        FROM web_traffic_logs
        WHERE traffic_type = 'Hostile_Scraper'
        """
    ).fetchone()
    total_s, non_prod, max_gap, carts, buys, rev = scraper_stats
    assert total_s > 0
    assert non_prod == 0
    assert max_gap < 150
    assert carts == 0
    assert buys == 0
    assert rev == 0.0

    # Timestamp delta consistency: stored request_interval_ms == LAG(timestamp) gap.
    mismatches = db_con.execute(
        """
        WITH checked AS (
            SELECT
                request_interval_ms,
                COALESCE(
                    DATE_DIFF(
                        'millisecond',
                        LAG(timestamp) OVER (PARTITION BY session_id ORDER BY timestamp, event_id),
                        timestamp
                    ),
                    0
                ) AS expected_ms
            FROM web_traffic_logs
        )
        SELECT COUNT(*) FROM checked WHERE request_interval_ms != expected_ms
        """
    ).fetchone()[0]
    assert mismatches == 0

    # Strict funnel integrity: every purchased session has a prior cart_added event.
    orphan_purchases = db_con.execute(
        """
        WITH sess AS (
            SELECT
                session_id,
                MAX(CASE WHEN cart_added THEN 1 ELSE 0 END) AS has_cart,
                MAX(CASE WHEN purchased THEN 1 ELSE 0 END) AS has_buy
            FROM web_traffic_logs
            GROUP BY session_id
        )
        SELECT COUNT(*) FROM sess WHERE has_buy = 1 AND has_cart = 0
        """
    ).fetchone()[0]
    assert orphan_purchases == 0

    # AI Agent conversion rate > Human Shopper conversion rate, leaner payload than Scraper.
    seg_metrics = {
        row[0]: (row[1], row[2])
        for row in db_con.execute(
            """
            WITH sess AS (
                SELECT
                    session_id,
                    traffic_type,
                    MAX(CASE WHEN purchased THEN 1 ELSE 0 END) AS conv,
                    AVG(payload_bytes) AS avg_bytes
                FROM web_traffic_logs
                GROUP BY session_id, traffic_type
            )
            SELECT traffic_type, AVG(conv), AVG(avg_bytes)
            FROM sess
            GROUP BY traffic_type
            """
        ).fetchall()
    }
    ai_cvr, ai_bytes = seg_metrics["Friendly_AI_Agent"]
    human_cvr, _human_bytes = seg_metrics["Human_Shopper"]
    _scraper_cvr, scraper_bytes = seg_metrics["Hostile_Scraper"]
    assert ai_cvr > human_cvr
    assert human_cvr > 0
    assert ai_bytes < scraper_bytes * 0.35

    # Referential check: every SKU referenced in endpoints exists in product_catalog.
    orphan_skus = db_con.execute(
        """
        WITH refs AS (
            SELECT DISTINCT regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) AS sku_id
            FROM web_traffic_logs
            WHERE regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) != ''
        )
        SELECT COUNT(*)
        FROM refs r
        LEFT JOIN product_catalog p ON r.sku_id = p.sku_id
        WHERE p.sku_id IS NULL
        """
    ).fetchone()[0]
    assert orphan_skus == 0


def test_analytics_sql_suite_executes_cleanly(
    db_con: duckdb.DuckDBPyConnection,
    settings: Settings,
) -> None:
    sql_text = settings.analytics_sql_path.read_text(encoding="utf-8")
    upper_sql = sql_text.upper()
    for keyword in ("WITH ", "LAG(", "ROW_NUMBER(", "SUM(", "OVER ("):
        assert keyword in upper_sql, f"Expected SQL keyword/pattern missing: {keyword}"

    queries = load_sql_queries(settings.analytics_sql_path)
    assert len(queries) == 6, f"Expected 6 SQL queries, found {len(queries)}"

    results = []
    for idx, query in enumerate(queries, start=1):
        df = db_con.execute(query).fetchdf()
        assert not df.empty, f"Query {idx} returned empty result set"
        results.append(df)

    # Ensure no degenerate single-event sessions exist.
    min_session_len = db_con.execute(
        "SELECT MIN(cnt) FROM (SELECT session_id, COUNT(*) AS cnt FROM web_traffic_logs GROUP BY session_id)"
    ).fetchone()[0]
    assert min_session_len >= 2

    # Sanity-check Query 1 (top velocity session must be a burst scraper, not 1-event noise).
    q1_top = results[0].iloc[0]
    assert q1_top["traffic_type"] == "Hostile_Scraper"
    assert q1_top["heuristic_classification"] == "BURST_SCRAPER"
    assert q1_top["event_count"] >= 2

    # Sanity-check Query 2 (intra-burst median gap excludes idle time across attacks).
    q2_scrapers = results[1][results[1]["traffic_type"] == "Hostile_Scraper"]
    assert not q2_scrapers.empty
    assert (q2_scrapers["median_burst_gap_ms"] < 200).all()

    # Sanity-check Query 3 (funnel), Query 5 (waste vs AI revenue), Query 6 (category gaps).
    q3_df = results[2]
    assert set(q3_df["traffic_type"]) == {
        "Human_Shopper",
        "Hostile_Scraper",
        "Friendly_AI_Agent",
    }
    assert q3_df["total_events"].sum() == 50_000

    q5_df = results[4]
    scraper_row = q5_df[q5_df["traffic_type"] == "Hostile_Scraper"].iloc[0]
    ai_row = q5_df[q5_df["traffic_type"] == "Friendly_AI_Agent"].iloc[0]
    assert scraper_row["total_serving_cost_inr"] > 0
    assert scraper_row["gross_revenue_inr"] == 0.0
    assert ai_row["gross_revenue_inr"] > 0

    q6_df = results[5]
    assert len(q6_df) == 4
    assert q6_df["total_skus"].sum() == 500
    assert q6_df["gap_skus"].sum() >= 200
