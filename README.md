# Aegis — Agentic Commerce Defense & Conversion Engine

I built **Aegis** to solve a growing e-commerce problem: hostile scrapers quietly eat up origin bandwidth and server cost without ever buying anything, while friendly AI shopping agents (like `ChatGPT-User`, `PerplexityBot`, `OAI-SearchBot`, and `AmazonRufus`) actually convert — as long as they can read clean, structured product data.

Aegis separates those traffic types in real time using LightGBM, measures the financial waste and upside in DuckDB, and rewrites messy product listings into AI-ready copy with valid `schema.org/Product` JSON-LD using Gemini.

**[Live App](https://aegis-commerce-web.onrender.com)** · **[API Docs](https://aegis-commerce-api.onrender.com/docs)** · **[Health Check](https://aegis-commerce-api.onrender.com/health)**

![Next.js](https://img.shields.io/badge/Next.js-14.2.35-273B33?style=flat-square&logo=next.js)
![FastAPI](https://img.shields.io/badge/FastAPI-0.141-477D69?style=flat-square&logo=fastapi)
![DuckDB](https://img.shields.io/badge/DuckDB-1.5.6-B7D8C8?style=flat-square&logo=duckdb&logoColor=273B33)
![LightGBM](https://img.shields.io/badge/LightGBM-4.7-477D69?style=flat-square)
![Gemini](https://img.shields.io/badge/Gemini-3.5%20Flash--Lite-6B61B8?style=flat-square)
![Tests](https://img.shields.io/badge/Pytest-19%20passing-477D69?style=flat-square)

---

## Why I Built It

Most bot-defense tools treat every automated request the same — block or challenge them all. That breaks down once AI assistants start shopping on behalf of users. If you block them, you lose high-intent revenue. If you serve them incomplete HTML listings with missing specs and no structured schema, they skip your product and recommend a competitor instead.

I wanted one lightweight system that answers three practical questions:
1. **Who is hitting the store right now** — a human, a stealth scraper, or a friendly AI shopping agent?
2. **Which products are losing AI-driven sales** because their specs or schema are messy?
3. **How much money does fixing both actually save and generate?**

---

## What the Data Shows

I generated a realistic 14-day retail clickstream of **50,000 events across 4,797 sessions** and a catalog of **500 Indian retail SKUs** (with 40% deliberately left messy and missing structured specs so the optimizer has real work to do).

Here is what came out of the DuckDB analytics layer:

| Traffic Type | Requests | Bandwidth Used | Conversion Rate | Revenue Share | Avg Payload | Edge Action |
|---|---:|---:|---:|---:|---:|---|
| **Friendly AI Agents** | `14.0%` | **`2.6%`** | **`18.00%`** (`3.6×` human) | **`57.03%`** | `22.8 KB` | Serve fast JSON feed |
| **Human Shoppers** | `48.0%` | `50.7%` | `5.04%` | `42.97%` | `129.7 KB` | Allow normally |
| **Hostile Scrapers** | `38.0%` | **`46.8%`** | **`0.00%`** | **`0.00%`** | `151.1 KB` | Tarpit or block |

Even more interesting: on AI-ready SKUs (complete specs + valid JSON-LD), AI shopping agents convert at **`21.64%`** compared to **`6.54%`** on incomplete listings — a **`3.31×` lift**.

---

## How It Works

```mermaid
flowchart LR
    GEN["data_generator.py\n(50k events + 500 SKUs)"] --> DB[("DuckDB\ncommerce.duckdb")]
    SQL["analytics_queries.sql\n(6 CTE / Window queries)"] --> DB
    DB --> CLF["traffic_classifier.py\n(LightGBM)"]
    CLF --> MOD[("traffic_model.joblib")]
    DB --> AUD["shelf_auditor.py\n(Scorer + Gemini)"]
    AUD --> CACHE[("llm_cache.json")]
    DB --> ROI["roi_simulator.py\n(Savings + GMV lift)"]
    MOD --> ROI
    DB --> API["src/api.py (FastAPI)"]
    MOD --> API
    AUD --> API
    ROI --> API
    API --> WEB["Next.js Web App\n(4 Views + ⌘K)"]
```

- **Data & SQL (`src/data_generator.py`, `sql/analytics_queries.sql`):** Builds the local DuckDB warehouse in under a second using NumPy + DuckDB C++ staging. Six analytical SQL queries (using CTEs, `LAG`, `ROW_NUMBER`, `SUM() OVER`, and 60-second `RANGE` window frames) power burst detection, funnels, cohorts, egress cost vs. revenue, and catalog gaps.
- **Traffic Classifier (`src/traffic_classifier.py`):** Extracts session-level features (request velocity, endpoint entropy, inter-request interval, cart progression, payload size, and user-agent score) and trains a lightweight LightGBM classifier that recommends `ALLOW_HUMAN`, `TARPIT_OR_BLOCK_SCRAPER`, or `SERVE_FAST_LLM_JSON_FEED`.
- **AI Shelf Auditor (`src/shelf_auditor.py`):** Scores any product from `0–100` across five weighted dimensions — Spec Completeness (`25`), Price & Discount Clarity (`20`), Use-Case/Intent Keywords (`20`), JSON-LD Schema (`20`), and Comparison Readiness (`15`). Then it calls **`gemini-3.5-flash-lite`** to critique the listing, rewrite the copy without inventing facts, generate copy-pasteable `schema.org/Product` JSON-LD, and re-score the result to show the exact jump.
- **ROI Simulator (`src/roi_simulator.py`):** Connects the classifier's holdout defense metrics and the empirical `3.31×` conversion lift to project bandwidth savings and incremental GMV.
- **Backend API (`src/api.py`):** Wraps everything in a FastAPI service deployed on Render via Docker (`render.yaml`). On startup, it pre-warms LightGBM, DuckDB health, traffic metrics, catalog SKUs, and SQL blocks so requests stay fast from the first hit.
- **Frontend (`frontend/`):** A static-exported Next.js 14 app hosted on Render's CDN (with an alternate Streamlit dashboard in `app/dashboard.py`).

---

## Walking Through the App

The web app has four views plus global **`⌘K` quick search**:

1. **Overview** — Shows the headline numbers, a dynamic SVG flow from bandwidth used to revenue generated, a simulated live request stream, a 14-day chart (`Request Volume` vs. `Daily Revenue`), and an interactive **Firewall Playground** where you can test presets like a stealth scraper or a ChatGPT shopping agent against the live LightGBM endpoint.
2. **Shelf Studio** — Lets you browse and filter all 500 SKUs (or paste a public product URL) to run a full before/after audit. You get animated score rings, a copy and spec diff, and one-click copy/download for the generated `JSON-LD` markup.
3. **ROI Simulator** — Lets you adjust traffic, average order value, % of gap SKUs optimized, scraper block rate, gross margin, and CDN egress cost. The waterfall bridge, 12-month GMV curve, and top-10 priority SKU list update immediately.
4. **SQL Lab** — Lets you inspect and run all six analytical DuckDB queries live with execution timing, try your own read-only `SELECT`/`WITH` queries, and check the model's holdout confusion matrix.

---

## Engineering Choices & Guardrails

A few decisions I made to keep this fast and reliable rather than just a fragile demo:

- **Pre-warmed in-memory caches:** All read endpoints are warmed during FastAPI startup and invalidated only when DuckDB's `st_mtime` changes (or on `?refresh=true`), keeping live read latency around **1–4 ms**.
- **Bounded Gemini calls with cache + fallback:** Live Gemini calls have a `12s` timeout, a 60-second circuit breaker if the API errors or hits quota, and a RAM + disk cache (`data/llm_cache.json`). Repeat audits come back in **~2 ms**, and if `GEMINI_API_KEY` isn't set, a deterministic fallback optimizer takes over so the app never crashes.
- **Fail-open ML policy:** If the classifier predicts scraper with low confidence on a session that shows real cart activity, it fails open to `ALLOW_HUMAN` so paying shoppers aren't blocked.
- **SSRF & SQL safety:** URL scraping in `/audit/product` only allows `http`/`https`, checks DNS and redirects (`≤ 3` hops) against private/internal IP ranges, times out at `4s`, and caps body size at `2 MB`. The `/sql/run` console opens DuckDB read-only and rejects multi-statements, mutations, and file-read functions.
- **Frontend recovery:** Every API call has an `AbortController` timeout and retry on transient errors. If the free-tier backend is waking from sleep, the UI displays a `Waking` state and automatically loads all data once it comes up.

---

## Measured Performance

| Part | Result |
|---|---|
| Data generation (`50,000` logs + `500` SKUs) | **`0.750s`** (`2.26 MB` DuckDB) |
| LightGBM training | **`0.144s`** (Macro F1 `1.0000`, stealth recall `100%`) |
| `GET /health` (live Render, cached) | **`1.0–1.3 ms`** server time |
| `GET /metrics/traffic` (live Render, pre-warmed) | **`1.3–1.8 ms`** server time |
| `GET /catalog/skus` & `GET /sql/queries` (live Render) | **`1.3–4.0 ms`** server time |
| `POST /predict/session` (LightGBM inference) | **`0.4–1.2 ms`** local |
| `POST /audit/product` (`gemini-3.5-flash-lite`) | `~4.6–7.4s` cold / **`1.6–2.0 ms`** cache hit |
| Next.js static build | **`166 kB`** route / **`253 kB`** First Load JS |

*Note: `1.0000` macro F1 comes from clean separation in the synthetic clickstream. On real production traffic, I'd recalibrate thresholds against labeled logs before turning on automated blocking.*

---

## API Endpoints

Every response includes an `X-Process-Time-Ms` header and structured JSON errors.

| Method | Endpoint | What it does |
|---|---|---|
| `GET` | `/` | Service info and endpoint list |
| `GET` | `/health` | DuckDB check, row counts, model status, Gemini config flag |
| `GET` | `/metrics/traffic` | Pre-warmed analytics summaries (pass `?refresh=true` to recompute) |
| `POST` | `/predict/session` | LightGBM classification + recommended edge action |
| `POST` | `/audit/product` | Product audit from JSON or a public URL → score jump + JSON-LD |
| `GET` | `/catalog/skus` | Filterable 500-SKU catalog + ROI baseline metrics |
| `GET` | `/sql/queries` | Q1–Q6 SQL queries + feature importances & confusion matrix |
| `POST` | `/sql/run` | Read-only runner for `Q1–Q6` or custom `SELECT`/`WITH` SQL |

---

## Running It Locally

You'll need **Python 3.10+** and **Node.js 18+**.

```bash
# Backend
pip install -r requirements.txt
cp .env.example .env            # Optional: add GEMINI_API_KEY (works without it too)
python src/data_generator.py
python src/traffic_classifier.py
uvicorn src.api:app --host 127.0.0.1 --port 8000

# Frontend (in a second terminal)
cd frontend
cp .env.example .env.local
npm install
npm run build
python -m http.server 3000 --directory out   # Or: npm run dev
```

Visit `http://localhost:3000` (API docs at `http://127.0.0.1:8000/docs`). You can also launch both with Docker using `docker compose up --build`.

To run the test suite and frontend checks:

```bash
python -m pytest tests/test_phase1.py tests/test_phase2.py tests/test_phase3.py tests/test_api_extensions.py -v
cd frontend && npx tsc --noEmit && npm run lint && npm run build
```

---

## Project Layout

```text
├── config/settings.py           # Typed settings & env loader
├── data/                        # Generated DuckDB, LightGBM model & LLM cache
├── sql/analytics_queries.sql    # 6 CTE / Window / Cohort SQL queries
├── src/
│   ├── data_generator.py        # Clickstream & SKU generator
│   ├── traffic_classifier.py    # LightGBM trainer + fail-open policy layer
│   ├── shelf_auditor.py         # 0–100 scorer, Gemini optimizer & fallback
│   ├── roi_simulator.py         # Bandwidth savings & GMV lift model
│   └── api.py                   # FastAPI microservice
├── frontend/                    # Next.js 14 static-exported web app
├── app/dashboard.py             # Alternate Streamlit dashboard
├── tests/                       # 19 unit & integration tests
├── Dockerfile / docker-compose.yml / render.yaml
└── .github/workflows/keep-alive.yml
```
