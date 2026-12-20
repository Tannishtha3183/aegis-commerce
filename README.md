# Aegis — Agentic Commerce Defense & Conversion Engine

**Block hostile scrapers from burning origin bandwidth while routing AI shopping agents straight to structured, high-converting product feeds.**

**[Live App](https://aegis-commerce-web.onrender.com)** · **[API Docs](https://aegis-commerce-api.onrender.com/docs)** · **[Health Check](https://aegis-commerce-api.onrender.com/health)**

![Next.js](https://img.shields.io/badge/Next.js-14.2.35-273B33?style=flat-square&logo=next.js)
![FastAPI](https://img.shields.io/badge/FastAPI-0.141-477D69?style=flat-square&logo=fastapi)
![DuckDB](https://img.shields.io/badge/DuckDB-1.5.6-B7D8C8?style=flat-square&logo=duckdb&logoColor=273B33)
![LightGBM](https://img.shields.io/badge/LightGBM-4.7-477D69?style=flat-square)
![Gemini](https://img.shields.io/badge/Gemini-3.5%20Flash--Lite-6B61B8?style=flat-square)
![Tests](https://img.shields.io/badge/Pytest-19%20passing-477D69?style=flat-square)

---

## Overview

Modern e-commerce traffic splits into three distinct economic profiles. Across Aegis's 50,000-event retail clickstream (14-day window, 4,797 sessions, 500 Indian retail SKUs):

| Traffic Segment | Request Share | Bandwidth Share | Session CVR | Revenue Share | Avg Payload | Edge Policy |
|---|---:|---:|---:|---:|---:|---|
| **Friendly AI Agents** (`ChatGPT-User`, `PerplexityBot`, `OAI-SearchBot`, `AmazonRufus`) | `14.0%` | **`2.6%`** | **`18.00%`** (`3.6×` human) | **`57.03%`** | `22.8 KB` | `SERVE_FAST_LLM_JSON_FEED` |
| **Human Shoppers** | `48.0%` | `50.7%` | `5.04%` | `42.97%` | `129.7 KB` | `ALLOW_HUMAN` |
| **Hostile Scrapers** (incl. spoofed browser UAs) | `38.0%` | **`46.8%`** | **`0.00%`** | **`0.00%`** | `151.1 KB` | `TARPIT_OR_BLOCK_SCRAPER` |

AI shopping agents convert at **`21.64%`** on AI-ready SKUs (complete specs + valid `schema.org/Product` JSON-LD) versus **`6.54%`** on incomplete listings — a **`3.31×` conversion lift**.

---

## Architecture

```mermaid
flowchart LR
    subgraph Data["Data & Warehouse"]
        GEN["src/data_generator.py\n(NumPy → DuckDB)"] --> DB[("data/commerce.duckdb\n50k Events · 500 SKUs")]
        SQL["sql/analytics_queries.sql\n(6 CTE / Window Queries)"] --> DB
    end

    subgraph Intel["ML, AI & Economics"]
        DB --> CLF["src/traffic_classifier.py\n(LightGBM Multi-Class)"]
        CLF --> MOD[("data/traffic_model.joblib\nMacro F1: 1.0000")]
        DB --> AUD["src/shelf_auditor.py\n(5-Dim Scorer + Gemini)"]
        AUD --> CACHE[("data/llm_cache.json\nRAM + Disk Cache")]
        DB --> ROI["src/roi_simulator.py\n(Empirical Lift Engine)"]
        MOD --> ROI
    end

    subgraph Serve["API & UI"]
        DB --> API["src/api.py (FastAPI)\nSSRF & Read-Only SQL Guards"]
        MOD --> API
        AUD --> API
        ROI --> API
        API --> WEB["frontend/ (Next.js 14)\n4 Views + ⌘K Palette"]
        DB --> ST["app/dashboard.py\n(Streamlit UI)"]
    end

    USER["Edge Traffic"] --> API
    TEAM["Analysts / Teams"] --> WEB
```

---

## Application Views

1. **`01 Overview` — Edge Telemetry & Firewall**
   - Headline KPI ledger, dynamic **Bandwidth → Revenue SVG topology** built from DuckDB queries, simulated live request ticker, and a **14-day cohort chart** (`Request Volume` / `Daily Revenue`).
   - Interactive **Edge Firewall Playground** with presets (`Stealth Scraper`, `ChatGPT Shopping Agent`, `Organic Mobile Shopper`) calling live `POST /predict/session`.

2. **`02 Shelf Studio` — AI Discoverability Optimizer**
   - Split-pane catalog browser over all **500 SKUs** (search, category filters, gap toggle) plus an SSRF-safe **live URL auditor**.
   - Before vs. After radial score rings across 5 weighted dimensions (Spec Completeness `25`, Price & Discount Clarity `20`, Use-Case/Intent `20`, JSON-LD `20`, Comparison Readiness `15`).
   - Semantic copy/spec diff and copyable/downloadable **`schema.org/Product` JSON-LD**, backed by **`gemini-3.5-flash-lite`** with RAM + disk caching and a deterministic fallback.

3. **`03 ROI Simulator` — Financial Impact Model**
   - Interactive sliders (`Monthly Traffic`, `AOV`, `% Gap Catalog Optimized`, `Scraper Block Rate`, `Gross Margin`, `CDN Egress Rate`) anchored to empirical DuckDB conversion rates.
   - Waterfall value bridge (`₹ Cr`), 12-month cumulative GMV projection, and a top-10 priority SKU remediation table.

4. **`04 SQL Lab` — DuckDB Analytical Inspector**
   - Execute all 6 CTE / `WINDOW` (`LAG`, `ROW_NUMBER`, `SUM() OVER`, `RANGE BETWEEN INTERVAL 60 SECOND`) queries live with timing metrics, plus a validated **read-only custom SQL console** and holdout confusion matrix.

Includes global **`⌘K` quick search**. An alternate dark-mode Streamlit dashboard lives in [app/dashboard.py](app/dashboard.py).

---

## Benchmarks

| Component / Endpoint | Measured |
|---|---|
| `src/data_generator.py` (`50,000` logs + `500` SKUs) | **`0.750s`** (`2.26 MB` DuckDB) |
| `src/traffic_classifier.py` (LightGBM training) | **`0.144s`** (Macro F1 `1.0000`, stealth recall `100%`) |
| `GET /health` (live Render, cached) | **`1.0–1.3 ms`** server time |
| `GET /metrics/traffic` (live Render, pre-warmed) | **`1.3–1.8 ms`** server time |
| `GET /catalog/skus` & `GET /sql/queries` (live Render) | **`1.3–4.0 ms`** server time |
| `POST /predict/session` (local TCP / live LightGBM) | **`0.4–1.2 ms`** inference |
| `POST /audit/product` (`gemini-3.5-flash-lite`) | `~4.6–7.4s` cold / **`1.6–2.0 ms`** cache hit |
| `frontend/` static export (`next build`) | **`166 kB`** route / **`253 kB`** First Load JS |

> **Note:** `1.0000` macro F1 reflects clean separation in the synthetic clickstream; recalibrate thresholds on labeled production traffic before enabling automated blocking.

---

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Service metadata and endpoint index |
| `GET` | `/health` | DuckDB connectivity, row counts, LightGBM readiness, Gemini config flag |
| `GET` | `/metrics/traffic?refresh=false` | Pre-warmed DuckDB analytical summaries (1h TTL + `st_mtime` invalidation) |
| `POST` | `/predict/session` | LightGBM session classification and fail-open edge policy |
| `POST` | `/audit/product` | Direct JSON or SSRF-safe public URL (`4s` timeout) → score diff + JSON-LD |
| `GET` | `/catalog/skus` | Filterable 500-SKU audited catalog + ROI baseline anchors |
| `GET` | `/sql/queries` | Q1–Q6 SQL blocks + model feature importances and confusion matrix |
| `POST` | `/sql/run` | Read-only DuckDB runner (`query_id: Q1..Q6` or single `SELECT`/`WITH`) |

Every response includes `X-Process-Time-Ms` and structured JSON error payloads.

---

## Local Development

**Prerequisites:** Python `3.10+`, Node.js `18+`

```bash
# 1. Backend
pip install -r requirements.txt
cp .env.example .env            # Optional: add GEMINI_API_KEY (falls back cleanly if empty)
python src/data_generator.py
python src/traffic_classifier.py
uvicorn src.api:app --host 127.0.0.1 --port 8000

# 2. Frontend (separate terminal)
cd frontend
cp .env.example .env.local
npm install
npm run build
python -m http.server 3000 --directory out   # Or: npm run dev
```

Open `http://localhost:3000` (Swagger docs at `http://127.0.0.1:8000/docs`).

### Tests & Checks

```bash
python -m pytest tests/test_phase1.py tests/test_phase2.py tests/test_phase3.py tests/test_api_extensions.py -v
cd frontend && npx tsc --noEmit && npm run lint && npm run build
```

---

## Deployment

- **Render (`render.yaml`):** Blueprint deploys `aegis-commerce-api` ([Dockerfile](Dockerfile) + [requirements-api.txt](requirements-api.txt)) and `aegis-commerce-web` (static export from `frontend/out/`). Set `GEMINI_API_KEY` on the API and `NEXT_PUBLIC_API_URL` on the static site.
- **Docker Compose:** `docker compose up --build` starts FastAPI (`:8000`) and nginx (`:3000`).
- **Keep-Alive:** [.github/workflows/keep-alive.yml](.github/workflows/keep-alive.yml) pings `/health` and `/` every 10 minutes. For strict zero-sleep timing on Render's free tier, add an external 5-minute `GET` ping to `/health`.

---

## Security & Reliability

- **SSRF Protection:** `/audit/product` restricts schemes to `http`/`https`, checks every DNS resolution and redirect hop (`≤ 3`) against non-public IP ranges, enforces a `4s` timeout, and caps response reads at `2 MB`.
- **Read-Only SQL Guard:** `/sql/run` opens DuckDB with `read_only=True`, allows single `SELECT`/`WITH` statements only, and rejects mutating, extension, and file-read keywords.
- **Fail-Open ML Safeguard:** Low-confidence scraper predictions with positive cart progression fall back to `ALLOW_HUMAN`.
- **LLM & API Resilience:** `12s` Gemini timeout, 60-second circuit breaker, namespaced cache (`data/llm_cache.json`), startup cache pre-warming, and frontend `AbortController` timeouts with retry and automatic re-hydration.

---

## Project Structure

```text
├── .github/workflows/keep-alive.yml   # Scheduled warm-up ping
├── Dockerfile / docker-compose.yml    # Containerized API + nginx web stack
├── render.yaml                        # Render Blueprint (API + static site)
├── requirements.txt / requirements-api.txt
├── config/settings.py                 # Typed Pydantic config
├── data/                              # Generated DuckDB, model & LLM cache
├── sql/analytics_queries.sql          # 6 CTE / Window / Cohort queries
├── src/
│   ├── data_generator.py              # 50k clickstream + 500 SKU generator
│   ├── traffic_classifier.py          # LightGBM trainer + policy layer
│   ├── shelf_auditor.py               # 0–100 scorer, Gemini & fallback
│   ├── roi_simulator.py               # Financial impact model
│   └── api.py                         # FastAPI microservice
├── frontend/                          # Next.js 14 static-exported web app
├── app/dashboard.py                   # Alternate Streamlit dashboard
└── tests/                             # 19 unit & integration tests
```

---

## Troubleshooting

- **`API unreachable` banner:** Verify FastAPI is running and `NEXT_PUBLIC_API_URL` matches the backend origin (no trailing slash).
- **CORS errors:** Add the exact frontend origin to `CORS_ORIGINS` (comma-separated, no trailing slashes).
- **Using `deterministic_fallback`:** Confirm `GEMINI_API_KEY` is valid and `GEMINI_MODEL=gemini-3.5-flash-lite` is configured, then restart the API.
- **Rebuild data/model:** `python src/data_generator.py && python src/traffic_classifier.py`.
