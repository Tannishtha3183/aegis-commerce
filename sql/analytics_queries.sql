-- =============================================================================
-- Agentic Commerce Defense & Conversion Engine — Phase 1 Analytical SQL Suite
-- Engine: DuckDB (columnar vectorized execution)
-- Tables: web_traffic_logs (50,000 rows), product_catalog (500 rows)
-- =============================================================================


-- QUERY 1: Session Velocity & Inter-Request Burst Profiling
-- Uses ROW_NUMBER and LAG to verify inter-request gaps directly from timestamps
-- rather than trusting client/log-reported intervals, isolating scraper sessions.
WITH ordered_events AS (
    SELECT
        session_id,
        traffic_type,
        ip_hash,
        user_agent,
        endpoint,
        timestamp,
        payload_bytes,
        ROW_NUMBER() OVER (
            PARTITION BY session_id
            ORDER BY timestamp, event_id
        ) AS seq_num,
        LAG(timestamp) OVER (
            PARTITION BY session_id
            ORDER BY timestamp, event_id
        ) AS prev_timestamp
    FROM web_traffic_logs
),
event_gaps AS (
    SELECT
        session_id,
        traffic_type,
        ip_hash,
        user_agent,
        endpoint,
        seq_num,
        timestamp,
        payload_bytes,
        CASE
            WHEN prev_timestamp IS NULL THEN NULL
            ELSE DATE_DIFF('millisecond', prev_timestamp, timestamp)
        END AS computed_gap_ms
    FROM ordered_events
),
session_velocity AS (
    SELECT
        session_id,
        traffic_type,
        ip_hash,
        COUNT(*) AS event_count,
        MIN(timestamp) AS session_start,
        MAX(timestamp) AS session_end,
        DATE_DIFF('millisecond', MIN(timestamp), MAX(timestamp)) AS session_duration_ms,
        ROUND(AVG(computed_gap_ms), 2) AS avg_gap_ms,
        ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY computed_gap_ms), 2) AS median_gap_ms,
        ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY computed_gap_ms), 2) AS p95_gap_ms,
        ROUND(
            COUNT(*) * 1000.0 / GREATEST(DATE_DIFF('millisecond', MIN(timestamp), MAX(timestamp)), 1),
            2
        ) AS events_per_sec,
        ROUND(
            100.0 * SUM(CASE WHEN endpoint LIKE '/product/%' THEN 1 ELSE 0 END) / COUNT(*),
            2
        ) AS product_endpoint_pct,
        ROUND(SUM(payload_bytes) / 1048576.0, 3) AS session_mb,
        MAX(CASE WHEN user_agent LIKE '%Chrome/%' AND user_agent NOT LIKE '%HeadlessChrome%' THEN 1 ELSE 0 END) AS claims_browser_ua
    FROM event_gaps
    GROUP BY session_id, traffic_type, ip_hash
    HAVING COUNT(*) >= 2
)
SELECT
    session_id,
    traffic_type,
    ip_hash,
    event_count,
    session_duration_ms,
    avg_gap_ms,
    median_gap_ms,
    p95_gap_ms,
    events_per_sec,
    product_endpoint_pct,
    session_mb,
    claims_browser_ua,
    CASE
        WHEN avg_gap_ms < 150 AND event_count >= 10 AND product_endpoint_pct >= 80
            THEN 'BURST_SCRAPER'
        WHEN avg_gap_ms < 1500 AND product_endpoint_pct < 80
            THEN 'FAST_STRUCTURED_AGENT'
        ELSE 'ORGANIC_SESSION'
    END AS heuristic_classification,
    ROW_NUMBER() OVER (ORDER BY events_per_sec DESC, event_count DESC) AS velocity_rank
FROM session_velocity
QUALIFY velocity_rank <= 100
ORDER BY velocity_rank;


-- QUERY 2: Rolling 60-Second Burst Detection & Spoofed-UA IP Clusters
-- Applies RANGE window frames to detect sustained request/bandwidth spikes per
-- hashed IP address, exposing distributed and UA-spoofing scraper sources.
WITH ip_rolling AS (
    SELECT
        ip_hash,
        traffic_type,
        CAST(timestamp AS DATE) AS event_date,
        timestamp,
        user_agent,
        endpoint,
        SUM(1) OVER (
            PARTITION BY ip_hash
            ORDER BY timestamp
            RANGE BETWEEN INTERVAL 60 SECOND PRECEDING AND CURRENT ROW
        ) AS req_per_60s,
        SUM(payload_bytes) OVER (
            PARTITION BY ip_hash
            ORDER BY timestamp
            RANGE BETWEEN INTERVAL 60 SECOND PRECEDING AND CURRENT ROW
        ) AS bytes_per_60s,
        LAG(timestamp) OVER (
            PARTITION BY ip_hash
            ORDER BY timestamp, event_id
        ) AS prev_ip_ts
    FROM web_traffic_logs
),
ip_gaps AS (
    SELECT
        ip_hash,
        traffic_type,
        event_date,
        req_per_60s,
        bytes_per_60s,
        user_agent,
        CASE
            WHEN prev_ip_ts IS NULL THEN NULL
            ELSE DATE_DIFF('millisecond', prev_ip_ts, timestamp)
        END AS ip_gap_ms
    FROM ip_rolling
),
ip_burst_summary AS (
    SELECT
        ip_hash,
        traffic_type,
        event_date,
        COUNT(*) AS total_requests,
        MAX(req_per_60s) AS peak_req_per_60s,
        ROUND(MAX(bytes_per_60s) / 1048576.0, 2) AS peak_mb_per_60s,
        ROUND(
            AVG(CASE WHEN ip_gap_ms <= 60000 THEN ip_gap_ms END),
            2
        ) AS avg_active_gap_ms,
        ROUND(
            PERCENTILE_CONT(0.50) WITHIN GROUP (
                ORDER BY CASE WHEN ip_gap_ms <= 60000 THEN ip_gap_ms END
            ),
            2
        ) AS median_burst_gap_ms,
        ROUND(
            100.0 * SUM(
                CASE
                    WHEN user_agent LIKE '%Chrome/%' AND user_agent NOT LIKE '%HeadlessChrome%'
                    THEN 1 ELSE 0
                END
            ) / COUNT(*),
            1
        ) AS browser_ua_share_pct,
        ROW_NUMBER() OVER (
            PARTITION BY event_date
            ORDER BY MAX(req_per_60s) DESC, COUNT(*) DESC
        ) AS daily_burst_rank
    FROM ip_gaps
    GROUP BY ip_hash, traffic_type, event_date
)
SELECT
    event_date,
    daily_burst_rank,
    ip_hash,
    traffic_type,
    total_requests,
    peak_req_per_60s,
    peak_mb_per_60s,
    avg_active_gap_ms,
    median_burst_gap_ms,
    browser_ua_share_pct,
    CASE
        WHEN peak_req_per_60s >= 40 AND browser_ua_share_pct >= 50 THEN 'STEALTH_UA_SPOOFER'
        WHEN peak_req_per_60s >= 40 THEN 'HIGH_VELOCITY_BURST'
        WHEN peak_req_per_60s >= 15 THEN 'MODERATE_BURST'
        ELSE 'NORMAL'
    END AS burst_severity
FROM ip_burst_summary
WHERE daily_burst_rank <= 5
ORDER BY event_date DESC, daily_burst_rank ASC;


-- QUERY 3: Traffic Segment Conversion Funnel & Revenue Attribution
-- Rolls events to session grain first to avoid double-counting multi-hit carts,
-- then computes funnel conversion rates and grand-total share via SUM() OVER.
WITH session_funnel AS (
    SELECT
        session_id,
        traffic_type,
        COUNT(*) AS session_events,
        SUM(payload_bytes) AS session_bytes,
        MAX(CASE WHEN endpoint LIKE '/product/%' OR endpoint LIKE '/api/v1/product/%' THEN 1 ELSE 0 END) AS viewed_product,
        MAX(CASE WHEN cart_added THEN 1 ELSE 0 END) AS added_to_cart,
        MAX(CASE WHEN purchased THEN 1 ELSE 0 END) AS completed_purchase,
        SUM(order_value_inr) AS session_revenue_inr
    FROM web_traffic_logs
    GROUP BY session_id, traffic_type
),
segment_rollup AS (
    SELECT
        traffic_type,
        COUNT(*) AS total_sessions,
        SUM(session_events) AS total_events,
        ROUND(AVG(session_events), 2) AS avg_events_per_session,
        SUM(viewed_product) AS product_view_sessions,
        SUM(added_to_cart) AS cart_sessions,
        SUM(completed_purchase) AS purchase_sessions,
        ROUND(SUM(session_revenue_inr), 2) AS total_revenue_inr,
        ROUND(SUM(session_bytes) / 1024.0 / SUM(session_events), 2) AS avg_payload_kb_per_req
    FROM session_funnel
    GROUP BY traffic_type
)
SELECT
    traffic_type,
    total_sessions,
    total_events,
    avg_events_per_session,
    product_view_sessions,
    cart_sessions,
    purchase_sessions,
    ROUND(100.0 * cart_sessions / NULLIF(product_view_sessions, 0), 2) AS view_to_cart_pct,
    ROUND(100.0 * purchase_sessions / NULLIF(cart_sessions, 0), 2) AS cart_to_purchase_pct,
    ROUND(100.0 * purchase_sessions / NULLIF(total_sessions, 0), 2) AS session_cvr_pct,
    total_revenue_inr,
    ROUND(total_revenue_inr / NULLIF(purchase_sessions, 0), 2) AS aov_inr,
    ROUND(total_revenue_inr * 1000.0 / NULLIF(total_events, 0), 2) AS revenue_per_1k_req_inr,
    ROUND(100.0 * total_revenue_inr / NULLIF(SUM(total_revenue_inr) OVER (), 0), 2) AS revenue_share_pct,
    ROUND(100.0 * total_events / NULLIF(SUM(total_events) OVER (), 0), 2) AS request_share_pct,
    avg_payload_kb_per_req
FROM segment_rollup
ORDER BY total_revenue_inr DESC, total_events DESC;


-- QUERY 4: Daily Acquisition Cohort Trends & Cumulative Revenue
-- Cohorts each session by its first-seen date (ROW_NUMBER) and tracks daily
-- conversions, day-over-day delta (LAG), and running cumulative revenue (SUM OVER).
WITH first_touch AS (
    SELECT
        session_id,
        traffic_type,
        CAST(timestamp AS DATE) AS cohort_date,
        ROW_NUMBER() OVER (
            PARTITION BY session_id
            ORDER BY timestamp, event_id
        ) AS rn
    FROM web_traffic_logs
),
session_cohorts AS (
    SELECT
        session_id,
        traffic_type,
        cohort_date
    FROM first_touch
    WHERE rn = 1
),
session_outcomes AS (
    SELECT
        session_id,
        COUNT(*) AS events,
        MAX(CASE WHEN purchased THEN 1 ELSE 0 END) AS converted,
        SUM(order_value_inr) AS revenue_inr
    FROM web_traffic_logs
    GROUP BY session_id
),
daily_cohort AS (
    SELECT
        c.cohort_date,
        c.traffic_type,
        COUNT(*) AS cohort_sessions,
        SUM(o.events) AS cohort_events,
        SUM(o.converted) AS cohort_orders,
        ROUND(SUM(o.revenue_inr), 2) AS daily_revenue_inr
    FROM session_cohorts c
    INNER JOIN session_outcomes o ON c.session_id = o.session_id
    GROUP BY c.cohort_date, c.traffic_type
)
SELECT
    cohort_date,
    traffic_type,
    cohort_sessions,
    cohort_events,
    cohort_orders,
    ROUND(100.0 * cohort_orders / NULLIF(cohort_sessions, 0), 2) AS cohort_cvr_pct,
    daily_revenue_inr,
    ROUND(
        daily_revenue_inr - LAG(daily_revenue_inr) OVER (
            PARTITION BY traffic_type
            ORDER BY cohort_date
        ),
        2
    ) AS dod_revenue_delta_inr,
    ROUND(
        SUM(daily_revenue_inr) OVER (
            PARTITION BY traffic_type
            ORDER BY cohort_date
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ),
        2
    ) AS cumulative_revenue_inr,
    ROUND(
        100.0 * daily_revenue_inr / NULLIF(SUM(daily_revenue_inr) OVER (PARTITION BY cohort_date), 0),
        2
    ) AS daily_revenue_share_pct
FROM daily_cohort
ORDER BY cohort_date ASC, traffic_type ASC;


-- QUERY 5: Scraper Bandwidth Cost Waste vs. Friendly AI Agent Revenue ROI
-- Quantifies direct egress and origin-compute serving cost per segment (INR)
-- alongside gross revenue, net contribution, and scraper-to-AI cost contrast.
WITH cost_params AS (
    SELECT
        7.50 AS egress_cost_inr_per_gb,
        1.20 AS origin_compute_inr_per_1k_req
),
segment_usage AS (
    SELECT
        traffic_type,
        COUNT(*) AS total_requests,
        SUM(payload_bytes) / 1073741824.0 AS egress_gb,
        SUM(CASE WHEN purchased THEN 1 ELSE 0 END) AS orders,
        SUM(order_value_inr) AS gross_revenue_inr
    FROM web_traffic_logs
    GROUP BY traffic_type
),
unit_economics AS (
    SELECT
        u.traffic_type,
        u.total_requests,
        ROUND(u.egress_gb, 4) AS egress_gb,
        ROUND(u.egress_gb * p.egress_cost_inr_per_gb, 2) AS egress_cost_inr,
        ROUND((u.total_requests / 1000.0) * p.origin_compute_inr_per_1k_req, 2) AS compute_cost_inr,
        ROUND(
            u.egress_gb * p.egress_cost_inr_per_gb
            + (u.total_requests / 1000.0) * p.origin_compute_inr_per_1k_req,
            2
        ) AS total_serving_cost_inr,
        u.orders,
        ROUND(u.gross_revenue_inr, 2) AS gross_revenue_inr
    FROM segment_usage u
    CROSS JOIN cost_params p
),
comparative_metrics AS (
    SELECT
        *,
        ROUND(gross_revenue_inr - total_serving_cost_inr, 2) AS net_contribution_inr,
        ROUND(
            100.0 * egress_gb / NULLIF(SUM(egress_gb) OVER (), 0),
            2
        ) AS bandwidth_share_pct,
        ROUND(
            100.0 * total_serving_cost_inr / NULLIF(SUM(total_serving_cost_inr) OVER (), 0),
            2
        ) AS infra_cost_share_pct,
        ROUND(
            100.0 * gross_revenue_inr / NULLIF(SUM(gross_revenue_inr) OVER (), 0),
            2
        ) AS revenue_share_pct,
        MAX(CASE WHEN traffic_type = 'Hostile_Scraper' THEN total_serving_cost_inr ELSE 0 END) OVER () AS scraper_wasted_inr,
        MAX(CASE WHEN traffic_type = 'Friendly_AI_Agent' THEN gross_revenue_inr ELSE 0 END) OVER () AS ai_agent_revenue_inr
    FROM unit_economics
)
SELECT
    traffic_type,
    total_requests,
    egress_gb,
    egress_cost_inr,
    compute_cost_inr,
    total_serving_cost_inr,
    orders,
    gross_revenue_inr,
    net_contribution_inr,
    ROUND(gross_revenue_inr / NULLIF(total_serving_cost_inr, 0), 2) AS revenue_to_cost_roi_x,
    bandwidth_share_pct,
    infra_cost_share_pct,
    revenue_share_pct,
    scraper_wasted_inr,
    ai_agent_revenue_inr
FROM comparative_metrics
ORDER BY net_contribution_inr DESC;


-- QUERY 6: Category-Level Catalog Readiness Gaps & Revenue Exposure
-- Joins product_catalog with SKU-level web_traffic_logs extracted via regex,
-- inspecting native JSON spec keys and JSON-LD markup to prioritize optimization.
WITH sku_traffic AS (
    SELECT
        regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) AS sku_id,
        SUM(CASE WHEN traffic_type = 'Friendly_AI_Agent' THEN 1 ELSE 0 END) AS ai_agent_hits,
        SUM(CASE WHEN traffic_type = 'Hostile_Scraper' THEN 1 ELSE 0 END) AS scraper_hits,
        SUM(CASE WHEN traffic_type = 'Human_Shopper' THEN 1 ELSE 0 END) AS human_hits
    FROM web_traffic_logs
    WHERE regexp_extract(endpoint, '(SKU-[0-9]{4})', 1) != ''
    GROUP BY sku_id
),
sku_audit AS (
    SELECT
        p.sku_id,
        p.category,
        p.price_inr,
        p.stock_qty,
        p.has_json_ld,
        COALESCE(json_array_length(json_keys(p.specs_json)), 0) AS spec_key_count,
        LENGTH(TRIM(p.description)) AS desc_length,
        COALESCE(t.ai_agent_hits, 0) AS ai_agent_hits,
        COALESCE(t.scraper_hits, 0) AS scraper_hits,
        COALESCE(t.human_hits, 0) AS human_hits,
        CASE
            WHEN p.has_json_ld
                 AND COALESCE(json_array_length(json_keys(p.specs_json)), 0) >= 4
                 AND LENGTH(TRIM(p.description)) >= 80
                THEN 'READY'
            WHEN NOT p.has_json_ld
                 AND COALESCE(json_array_length(json_keys(p.specs_json)), 0) >= 4
                THEN 'MISSING_JSON_LD_ONLY'
            WHEN p.has_json_ld
                 AND COALESCE(json_array_length(json_keys(p.specs_json)), 0) < 4
                THEN 'INCOMPLETE_SPECS_ONLY'
            ELSE 'CRITICAL_GAP'
        END AS readiness_tier
    FROM product_catalog p
    LEFT JOIN sku_traffic t ON p.sku_id = t.sku_id
),
category_gaps AS (
    SELECT
        category,
        COUNT(*) AS total_skus,
        SUM(CASE WHEN readiness_tier = 'READY' THEN 1 ELSE 0 END) AS ready_skus,
        SUM(CASE WHEN readiness_tier != 'READY' THEN 1 ELSE 0 END) AS gap_skus,
        SUM(CASE WHEN readiness_tier = 'CRITICAL_GAP' THEN 1 ELSE 0 END) AS critical_gap_skus,
        SUM(CASE WHEN NOT has_json_ld THEN 1 ELSE 0 END) AS missing_json_ld_skus,
        SUM(CASE WHEN spec_key_count < 4 THEN 1 ELSE 0 END) AS incomplete_spec_skus,
        SUM(CASE WHEN desc_length < 80 THEN 1 ELSE 0 END) AS weak_desc_skus,
        SUM(CASE WHEN stock_qty = 0 THEN 1 ELSE 0 END) AS out_of_stock_skus,
        ROUND(AVG(spec_key_count), 2) AS avg_spec_keys,
        ROUND(AVG(desc_length), 1) AS avg_desc_chars,
        SUM(ai_agent_hits) AS ai_agent_hits,
        SUM(scraper_hits) AS scraper_hits,
        ROUND(
            SUM(CASE WHEN readiness_tier != 'READY' THEN price_inr * LEAST(GREATEST(stock_qty, 1), 10) ELSE 0 END),
            2
        ) AS inventory_value_exposed_inr
    FROM sku_audit
    GROUP BY category
)
SELECT
    ROW_NUMBER() OVER (
        ORDER BY gap_skus DESC, inventory_value_exposed_inr DESC
    ) AS remediation_priority,
    category,
    total_skus,
    ready_skus,
    gap_skus,
    critical_gap_skus,
    ROUND(100.0 * ready_skus / NULLIF(total_skus, 0), 2) AS readiness_rate_pct,
    ROUND(100.0 * gap_skus / NULLIF(SUM(gap_skus) OVER (), 0), 2) AS share_of_total_gaps_pct,
    missing_json_ld_skus,
    incomplete_spec_skus,
    weak_desc_skus,
    out_of_stock_skus,
    avg_spec_keys,
    avg_desc_chars,
    ai_agent_hits,
    scraper_hits,
    inventory_value_exposed_inr
FROM category_gaps
ORDER BY remediation_priority ASC;
