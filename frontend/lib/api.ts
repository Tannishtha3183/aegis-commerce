export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

export interface HealthData {
  status: string;
  service: string;
  timestamp_utc: string;
  duckdb: {
    connected: boolean;
    latency_ms?: number;
    cached?: boolean;
    web_traffic_logs_rows?: number;
    product_catalog_rows?: number;
  };
  model: {
    ready: boolean;
    macro_f1?: number;
    train_seconds?: number;
    feature_count?: number;
  };
  gemini_configured: boolean;
  llm_cache_exists: boolean;
  wire_ms?: number;
}

export interface FunnelRow {
  traffic_type: string;
  total_sessions: number;
  total_events: number;
  avg_events_per_session: number;
  product_view_sessions: number;
  cart_sessions: number;
  purchase_sessions: number;
  view_to_cart_pct: number | null;
  cart_to_purchase_pct: number | null;
  session_cvr_pct: number | null;
  total_revenue_inr: number;
  aov_inr: number | null;
  revenue_per_1k_req_inr: number | null;
  revenue_share_pct: number | null;
  request_share_pct: number | null;
  avg_payload_kb_per_req: number | null;
}

export interface BandwidthRoiRow {
  traffic_type: string;
  total_requests: number;
  egress_gb: number;
  egress_cost_inr: number;
  compute_cost_inr: number;
  total_serving_cost_inr: number;
  orders: number;
  gross_revenue_inr: number;
  net_contribution_inr: number;
  revenue_to_cost_roi_x: number | null;
  bandwidth_share_pct: number | null;
  infra_cost_share_pct: number | null;
  revenue_share_pct: number | null;
}

export interface TrafficMetrics {
  cache_hit: boolean;
  cached_at_utc: string;
  headline_kpis: {
    total_requests: number;
    total_revenue_inr: number;
    scraper_wasted_bandwidth_gb: number;
    scraper_wasted_cost_inr: number;
    scraper_bandwidth_share_pct: number;
    ai_agent_revenue_inr: number;
    ai_agent_cvr_pct: number;
    human_cvr_pct: number;
    catalog_total_skus: number;
    catalog_ready_skus: number;
    catalog_readiness_pct: number;
  };
  funnel: FunnelRow[];
  bandwidth_vs_ai_roi: BandwidthRoiRow[];
  catalog_readiness: Array<Record<string, number | string | null>>;
  daily_cohorts: Array<{
    cohort_date: string;
    traffic_type: string;
    cohort_sessions: number;
    cohort_events: number;
    cohort_orders: number;
    daily_revenue_inr: number;
    cumulative_revenue_inr: number;
  }>;
  top_burst_sessions: Array<Record<string, number | string | null>>;
  top_burst_ips: Array<Record<string, number | string | null>>;
}

export interface SessionTelemetryPayload {
  session_id?: string;
  requests_per_minute: number;
  endpoint_entropy: number;
  avg_request_interval_ms: number;
  p95_request_interval_ms?: number;
  cart_progression_ratio: number;
  ua_signature_score: number;
  event_count: number;
  avg_payload_bytes: number;
  product_endpoint_ratio: number;
  structured_endpoint_ratio: number;
}

export interface SessionPrediction {
  session_id: string | null;
  predicted_class: "Friendly_AI_Agent" | "Hostile_Scraper" | "Human_Shopper";
  confidence: number;
  recommended_action:
    | "SERVE_FAST_LLM_JSON_FEED"
    | "TARPIT_OR_BLOCK_SCRAPER"
    | "ALLOW_HUMAN";
  risk_tier: string;
  safeguard_triggered: boolean;
  probabilities: Record<string, number>;
  reason: string;
  inference_ms: number;
  wire_ms?: number;
}

export interface CatalogSku {
  sku_id: string;
  title: string;
  brand: string;
  category: string;
  price_inr: number;
  mrp_inr: number;
  stock_qty: number;
  has_json_ld: boolean;
  ai_score: number;
  grade: string;
  is_ai_ready: boolean;
  spec_score: number;
  price_score: number;
  intent_score: number;
  json_ld_score: number;
  comparison_score: number;
  gap_count: number;
  top_gap: string;
  description: string;
  specs_json: string;
  ai_hits_14d: number;
  scraper_hits_14d: number;
}

export interface RoiBaseline {
  window_days: number;
  scraper_requests: number;
  scraper_egress_gb: number;
  human_gmv_inr: number;
  ai_requests: number;
  ai_sessions: number;
  ai_gmv_inr: number;
  ai_ready_sessions: number;
  ai_gap_sessions: number;
  empirical_ready_cvr: number;
  empirical_gap_cvr: number;
  empirical_cvr_lift_x: number;
  ready_avg_payload_bytes: number;
  gap_avg_payload_bytes: number;
  ai_gap_requests: number;
  gap_skus_total: number;
  skus_total: number;
  assumptions: {
    human_false_positive_rate: number;
    scraper_block_rate: number;
    egress_cost_inr_per_gb: number;
    origin_compute_inr_per_1k_req: number;
  };
}

export interface CatalogResponse {
  total: number;
  filtered_count: number;
  ready_count: number;
  gap_count: number;
  mean_score: number;
  roi_baseline: RoiBaseline;
  skus: CatalogSku[];
}

export interface DimensionScore {
  name: string;
  score: number;
  max_score: number;
  detail: string;
}

export interface AuditScore {
  total_score: number;
  grade: string;
  is_ai_ready: boolean;
  dimensions: DimensionScore[];
  gaps: string[];
}

export interface ProductAuditResponse {
  sku_id: string;
  source: string;
  cache_hit: boolean;
  scraped_from_url: boolean;
  scraped_url: string | null;
  extracted_product: Record<string, unknown>;
  agent_evaluation: {
    agent_critique: string;
    competitor_comparison_summary: string;
    recommendation_probability_before: number;
    recommendation_probability_after: number;
  };
  optimized_title: string;
  optimized_description: string;
  bullet_specs: string[];
  structured_specs: Record<string, unknown>;
  schema_json_ld: Record<string, unknown>;
  schema_json_ld_str: string;
  score_before: AuditScore;
  score_after: AuditScore;
  score_delta: number;
  optimization_latency_ms: number;
}

export interface SqlQueryMeta {
  id: string;
  title: string;
  techniques: string;
  description: string;
  sql: string;
}

export interface SqlQueriesResponse {
  queries: SqlQueryMeta[];
  model_diagnostics: {
    feature_importance: Record<string, number>;
    confusion_matrix: number[][];
    label_order: string[];
    macro_f1: number;
    stealth_scraper_recall: number;
    human_false_positive_rate: number;
    train_seconds: number;
  };
}

export interface SqlRunResponse {
  query_id: string;
  execution_ms: number;
  row_count: number;
  returned_rows: number;
  truncated: boolean;
  columns: string[];
  rows: Array<Record<string, string | number | boolean | null>>;
}

const RETRYABLE_STATUS = new Set([408, 429, 502, 503, 504]);

interface FetchOptions {
  timeoutMs?: number;
  retries?: number;
  retryDelayMs?: number;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchJson<T>(
  path: string,
  init?: RequestInit,
  opts: FetchOptions = {}
): Promise<{ data: T; wireMs: number }> {
  const timeoutMs = opts.timeoutMs ?? 20_000;
  const retries = opts.retries ?? 2;
  const retryDelayMs = opts.retryDelayMs ?? 900;

  let lastError: Error = new Error("Request failed");

  for (let attempt = 0; attempt <= retries; attempt++) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    const t0 = performance.now();

    try {
      const res = await fetch(`${API_BASE}${path}`, {
        ...init,
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          ...(init?.headers || {}),
        },
        cache: "no-store",
      });
      clearTimeout(timer);

      const hdr = res.headers.get("x-process-time-ms");
      const wireMs = hdr ? parseFloat(hdr) : Math.round((performance.now() - t0) * 100) / 100;

      if (!res.ok) {
        let msg = `HTTP ${res.status}`;
        try {
          const errBody = await res.json();
          msg = errBody?.error?.message || msg;
        } catch {
          /* ignore */
        }
        const err = new Error(msg);
        if (RETRYABLE_STATUS.has(res.status) && attempt < retries) {
          lastError = err;
          await sleep(retryDelayMs * Math.pow(2, attempt));
          continue;
        }
        throw err;
      }

      const data = (await res.json()) as T;
      return { data, wireMs };
    } catch (rawErr) {
      clearTimeout(timer);
      const isAbort = rawErr instanceof DOMException && rawErr.name === "AbortError";
      const isNetwork = rawErr instanceof TypeError;
      const err = isAbort
        ? new Error("Request timed out — the API server may be waking up.")
        : rawErr instanceof Error
          ? rawErr
          : new Error("Network error reaching API");
      lastError = err;

      if ((isAbort || isNetwork) && attempt < retries) {
        await sleep(retryDelayMs * Math.pow(2, attempt));
        continue;
      }
      throw err;
    }
  }

  throw lastError;
}

export async function getHealth(): Promise<HealthData> {
  const { data, wireMs } = await fetchJson<HealthData>("/health", undefined, {
    timeoutMs: 20_000,
    retries: 2,
    retryDelayMs: 1_000,
  });
  return { ...data, wire_ms: wireMs };
}

export async function getTrafficMetrics(refresh = false): Promise<{ data: TrafficMetrics; wireMs: number }> {
  return fetchJson<TrafficMetrics>(
    `/metrics/traffic${refresh ? "?refresh=true" : ""}`,
    undefined,
    { timeoutMs: 20_000, retries: 2, retryDelayMs: 1_000 }
  );
}

export async function predictSession(payload: SessionTelemetryPayload): Promise<SessionPrediction> {
  const { data, wireMs } = await fetchJson<SessionPrediction>(
    "/predict/session",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    { timeoutMs: 10_000, retries: 1, retryDelayMs: 500 }
  );
  return { ...data, wire_ms: wireMs };
}

export async function getCatalogSkus(): Promise<CatalogResponse> {
  const { data } = await fetchJson<CatalogResponse>("/catalog/skus?limit=500", undefined, {
    timeoutMs: 20_000,
    retries: 2,
    retryDelayMs: 1_000,
  });
  return data;
}

export async function auditProduct(payload: Record<string, unknown>): Promise<ProductAuditResponse> {
  const { data } = await fetchJson<ProductAuditResponse>(
    "/audit/product",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
    { timeoutMs: 25_000, retries: 0 }
  );
  return data;
}

export async function getSqlQueries(): Promise<SqlQueriesResponse> {
  const { data } = await fetchJson<SqlQueriesResponse>("/sql/queries", undefined, {
    timeoutMs: 20_000,
    retries: 2,
    retryDelayMs: 1_000,
  });
  return data;
}

export async function runSqlQuery(body: { query_id?: string; sql?: string; limit?: number }): Promise<SqlRunResponse> {
  const { data } = await fetchJson<SqlRunResponse>(
    "/sql/run",
    {
      method: "POST",
      body: JSON.stringify(body),
    },
    { timeoutMs: 15_000, retries: 1, retryDelayMs: 600 }
  );
  return data;
}
