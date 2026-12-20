# Aegis — Agentic Commerce Defense & Conversion Engine

**Stop stealth scrapers from burning origin bandwidth. Route autonomous AI shopping agents straight to high-converting, structured product feeds.**

**[Live Web App](https://aegis-commerce-web.onrender.com)** · **[FastAPI Swagger Docs](https://aegis-commerce-api.onrender.com/docs)** · **[Health Check](https://aegis-commerce-api.onrender.com/health)**

![Next.js](https://img.shields.io/badge/Next.js-14.2.35-273B33?style=flat-square&logo=next.js)
![FastAPI](https://img.shields.io/badge/FastAPI-0.141-477D69?style=flat-square&logo=fastapi)
![DuckDB](https://img.shields.io/badge/DuckDB-1.5.6-B7D8C8?style=flat-square&logo=duckdb&logoColor=273B33)
![LightGBM](https://img.shields.io/badge/LightGBM-4.7-477D69?style=flat-square)
![Gemini](https://img.shields.io/badge/Gemini-3.5%20Flash--Lite-6B61B8?style=flat-square)
![Tests](https://img.shields.io/badge/Pytest-19%20passing-477D69?style=flat-square)

---

## Executive Snapshot

Modern e-commerce traffic has split into three radically different economic profiles. On Aegis's 50,000-event retail clickstream (`14`-day window across `4,797` sessions and `500` Indian retail SKUs):

| Traffic Segment | Request Share | Bandwidth Share | Session CVR | Revenue Share | Avg Payload | Edge Policy |
|---|---:|---:|---:|---:|---:|---|
| **Friendly AI Agents** (`ChatGPT-User`, `PerplexityBot`, `OAI-SearchBot`, `AmazonRufus`) | `14.0%` | **`2.6%`** | **`18.00%`** (`3.6×` human) | **`57.03%`** | `22.8 KB` | `SERVE_FAST_LLM_JSON_FEED` |
| **Human Shoppers** | `48.0%` | `50.7%` | `5.04%` | `42.97%` | `129.7 KB` | `ALLOW_HUMAN` |
| **Hostile Scrapers** (incl. spoofed browser UAs) | `38.0%` | **`46.8%`** | **`0.00%`** | **`0.00%`** | `151.1 KB` | `TARPIT_OR_BLOCK_SCRAPER` |

Furthermore, AI shopping agents convert at **`21.64%`** on AI-ready SKUs (complete specs + valid `schema.org/Product` JSON-LD) versus **`6.54%`** on incomplete listings — a **`3.31×` conversion lift**.

---

## Architecture

```mermaid
flowchart LR
    subgraph Data["Data & Warehouse Layer"]
        GEN["src/data_generator.py\n(NumPy -> DuckDB C++)"] --> DB[("data/commerce.duckdb\n50k Events + 500 SKUs")]
        SQL["sql/analytics_queries.sql\n(6 CTE / Window Queries)"] --> DB
    end

    subgraph Intel["ML, LLM & Economics Layer"]
        DB --> CLF["src/traffic_classifier.py\n(LightGBM Multi-Class)"]
        CLF --> MOD[("data/traffic_model.joblib\nMacro F1: 1.0000")]
        DB --> AUD["src/shelf_auditor.py\n(5-Dim Scorer + Gemini)"]
        AUD --> CACHE[("data/llm_cache.json\nRAM + Disk Cache")]
        DB --> ROI["src/roi_simulator.py\n(Empirical Lift Engine)"]
        MOD --> ROI
    end

    subgraph Serve["API & Presentation Layer"]
        DB --> API["src/api.py (FastAPI)\nPure ASGI + SSRF & SQL Guards"]
        MOD --> API
        AUD --> API
        ROI --> API
        API --> WEB["frontend/ (Next.js 14)\nAegis Editorial UI + Cmd+K"]
        DB --> ST["app/dashboard.py\n(Alternate Streamlit UI)"]
    end

    USER["Edge Traffic / Clients"] --> API
    EXEC["Teams / Analysts"] --> WEB
```

---

## Inside the Product (4 Views + `⌘K` Command Palette)

The primary web application ([frontend/](frontend/)) features a light editorial design system (`#F8F8F4` alabaster, `#E8EFE9` botanical mist, `#477D69` sage, `#B7D8C8` celadon, `#DCD9F5` lavender for AI agents, `#F2E6D9` warm sand for scrapers) paired with `DM Sans`, `Manrope`, and `JetBrains Mono` (`tabular-nums`).

1. **`01 Overview` — Edge Telemetry & Firewall**
   - Asymmetric editorial hero with live metric ledger and animated scientific contours.
   - Dynamic **SVG Bandwidth → Revenue Flow Topology** computed directly from DuckDB queries.
   - **Simulated Live Edge Request Stream** (Pause/Resume, spoofed-UA tags, sub-ms latency badges).
   - **14-Day Cohort Rhythm Chart** toggling between `Request Volume` and `Daily Revenue (₹)`.
   - **Interactive Edge Firewall Playground:** Test `Stealth Scraper`, `ChatGPT Shopping Agent`, or `Organic Mobile Shopper` (or tune sliders) against live `POST /predict/session` with LightGBM gain weights and class probabilities.

2. **`02 Shelf Studio` — AI Discoverability Optimizer**
   - Split-pane workspace over all **500 catalog SKUs** (instant search, category pills, `Gaps only` toggle) plus an SSRF-safe **live public URL auditor** (`4s` timeout).
   - Animated **Before vs. After radial score rings** (0–100 across 5 weighted dimensions: Spec Completeness `25`, Price & Discount Clarity `20`, Use-Case/Intent `20`, JSON-LD Presence `20`, Comparison Readiness `15`).
   - **Semantic Copy & Spec Diff** showing removed noise vs. newly enriched factual attributes.
   - Syntax-highlighted **`schema.org/Product` JSON-LD** with one-click Copy (with clipboard fallback) and `.jsonld` download.
   - Powered by live **`gemini-3.5-flash-lite`** (`google-genai`) with namespaced RAM + disk caching (`~2 ms` repeat hits) and a factual deterministic fallback + 60-second circuit breaker.

3. **`03 ROI Simulator` — CFO Impact & Backtest Model**
   - Empirical DuckDB anchors (`21.64%` Ready CVR vs. `6.54%` Gap CVR) scaled dynamically to enterprise traffic.
   - 6 precision sliders (`Monthly Traffic`, `AOV`, `% Gap Catalog Optimized`, `Scraper Block Rate`, `Gross Margin`, `CDN Egress Rate`) updating all metrics at 60fps.
   - **Waterfall Financial Bridge** (`₹ Cr`), **12-Month Cumulative GMV Backtest Curve**, and a **Top 10 Priority Remediation SKUs** ledger.

4. **`04 SQL Lab` — DuckDB Analytical Inspector**
   - Browse and run all 6 production CTE, `WINDOW` (`LAG`, `ROW_NUMBER`, `SUM() OVER`, `RANGE BETWEEN INTERVAL 60 SECOND`), JSON-key, and cohort queries live against 50,000 events.
   - **Custom Read-Only SQL Console** (strictly allows single `SELECT`/`WITH` statements; blocks mutations, multi-statements, and file reads).
   - Sortable output data grid with live execution timing (`ms`) and holdout LightGBM **confusion matrix**.

*(An alternate dark-mode Streamlit + Plotly dashboard is also preserved in [app/dashboard.py](app/dashboard.py).)*

---

## Verified Benchmarks

Measured locally on Windows 10 (Python `3.10.11`, DuckDB `1.5.6`, LightGBM `4.7.0`, FastAPI `0.141.1`, Next.js `14.2.35`):

| Component / Endpoint | Target SLA | Measured Result |
|---|---|---|
| `src/data_generator.py` (`50,000` logs + `500` SKUs) | `< 3.0s` | **`0.750s`** (`2.26 MB` atomic DuckDB) |
| `src/traffic_classifier.py` (`3,597` train sessions) | `< 2.0s` | **`0.144s`** (Macro F1 `1.0000`, stealth recall `100%`) |
| `POST /predict/session` (live `uvicorn` TCP) | `< 20 ms` | **`0.57–1.18 ms`** inference / **`~2.5 ms`** wire |
| `GET /health` (warm, 5s TTL + `st_mtime` guard) | low-lag | **`2.98 ms`** (`114 ms` cold DuckDB probe) |
| `GET /metrics/traffic` (lifespan pre-warmed cache) | low-lag | **`6.05 ms`** (`cache_hit=True`) |
| `POST /audit/product` (`gemini-3.5-flash-lite`) | resilient | `~4.6s` cold / **`2.02 ms`** cache hit |
| `frontend/` production build (`next build`) | 0 errors | **`165 kB`** route / **`253 kB`** First Load JS |

> **Data caveat:** `1.0000` macro F1 reflects clean synthetic separation in the generated clickstream. Recalibrate thresholds on labeled production traffic before enabling automated blocking.

---

## API Reference (`src/api.py`)

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | DuckDB connectivity & row counts, LightGBM readiness, Gemini config flag |
| `GET` | `/metrics/traffic?refresh=false` | Pre-warmed DuckDB analytical SQL summaries (1h TTL + `st_mtime` invalidation) |
| `POST` | `/predict/session` | Sub-20ms LightGBM session classification + fail-open edge action |
| `POST` | `/audit/product` | Direct JSON or SSRF-safe public URL (`4s` timeout) → score diff + JSON-LD |
| `GET` | `/catalog/skus` | Filterable 500-SKU audited catalog + empirical ROI baseline anchors |
| `GET` | `/sql/queries` | Commented Q1–Q6 SQL blocks + LightGBM feature importances & confusion matrix |
| `POST` | `/sql/run` | Read-only DuckDB runner (`query_id: Q1..Q6` or validated `SELECT`/`WITH`) |

Every response includes an `X-Process-Time-Ms` header and structured JSON error bodies. Interactive Swagger docs are served at **`/docs`**.

---

## Local Quick Start

### Prerequisites
- Python `3.10+`
- Node.js `18+` (tested on `v22.20.0`)

### 1. Backend Setup
```bash
pip install -r requirements.txt

# Optional: configure live Gemini optimization (never commit .env!)
cp .env.example .env
# Set GEMINI_API_KEY=<your-key> and GEMINI_MODEL=gemini-3.5-flash-lite
# Leave GEMINI_API_KEY blank to run the instant deterministic fallback optimizer.

# Build DuckDB database (<1s) & train LightGBM classifier (<0.2s)
python src/data_generator.py
python src/traffic_classifier.py

# Run FastAPI server
uvicorn src.api:app --host 127.0.0.1 --port 8000
```

### 2. Frontend Setup (New Terminal)
```bash
cd frontend
cp .env.example .env.local
npm install
npm run build
# Static export is written to frontend/out/ (serve locally with Python or npx serve):
python -m http.server 3000 --directory out
# (Or run `npm run dev` for hot-reload development.)
```
Open **`http://localhost:3000`** (API docs at `http://127.0.0.1:8000/docs`).

*(Optional alternate Streamlit UI: `streamlit run app/dashboard.py` → `http://localhost:8501`.)*

### 3. Tests & Quality Checks
```bash
# Backend suite (Phases 1–3 + API extensions)
python -m pytest tests/test_phase1.py tests/test_phase2.py tests/test_phase3.py tests/test_api_extensions.py -v

# Frontend static checks
cd frontend && npx tsc --noEmit && npm run lint && npm run build
```

---

## Deployment Guide

### Important First Step: Initialize Git Inside This Folder
If this folder is not yet its own Git repository, initialize it directly inside `agentic-commerce-engine/` before pushing (`.gitignore` already excludes `.env`, `node_modules/`, `.next/`, and local DuckDB/cache files):
```bash
cd agentic-commerce-engine
git init -b main
git add .
git status   # Confirm .env is NOT staged!
git commit -m "Initial commit: Aegis Commerce"
git remote add origin https://github.com/<your-username>/<your-repo>.git
git push -u origin main
```

### Option A — One-Blueprint Free Cloud Stack: Render (API + Static CDN)

Deploys **both** the backend API and the pure static frontend from a single [render.yaml](render.yaml) — zero Vercel, zero Node runtime overhead, global CDN delivery:

1. In Render Dashboard → **New** → **Blueprint** → select your GitHub repo.
2. Render automatically provisions both services:
   - **`aegis-commerce-api`** ([Dockerfile](Dockerfile) + [requirements-api.txt](requirements-api.txt)): builds `data/commerce.duckdb` + `data/traffic_model.joblib` during build, exposes `/health`, stays comfortably inside 512 MB RAM.
   - **`aegis-commerce-web`** (`runtime: static`, `frontend/out/`): pure pre-rendered HTML/JS/CSS served straight from CDN edge nodes.
3. Fill in the prompted Render environment variables:
   - On `aegis-commerce-api`: set **`GEMINI_API_KEY`** *(never commit to Git)* and confirm **`GEMINI_MODEL=gemini-3.5-flash-lite`**.
   - On `aegis-commerce-web`: set **`NEXT_PUBLIC_API_URL`** to your `aegis-commerce-api` URL (e.g. `https://aegis-commerce-api.onrender.com`, no trailing slash).
4. Once both deploy, copy your `aegis-commerce-web` URL (`https://aegis-commerce-web.onrender.com`) into **`CORS_ORIGINS`** on `aegis-commerce-api`.

> **Always-On Free Tier (Zero Cold Starts):** Render's free web tier sleeps after ~15 minutes of inactivity. This repo ships [.github/workflows/keep-alive.yml](.github/workflows/keep-alive.yml) (pings `/health` and `/` every 10 minutes). Because GitHub Actions cron can occasionally jitter past 15 minutes during high load, pair it with a free 5-minute HTTP monitor on **cron-job.org** or **UptimeRobot** pointing at `https://aegis-commerce-api.onrender.com/health` (no credit card required) to guarantee instant warm responses 24/7.

### Option B — Ultra-Fast Edge CDN: Cloudflare Pages (Frontend) + Render (API)

Because `frontend/next.config.mjs` enables `output: "export"`, Cloudflare Pages serves the entire frontend from **300+ global edge PoPs** with zero cold starts:

1. Deploy `aegis-commerce-api` on Render (using `Dockerfile` + `requirements-api.txt`).
2. In Cloudflare Dashboard → **Workers & Pages** → **Create** → **Pages** → connect your GitHub repo:
   - **Root directory:** `frontend`
   - **Build command:** `npm ci && npm run build`
   - **Build output directory:** `out`
   - **Environment variable:** `NEXT_PUBLIC_API_URL` = `https://<your-render-api>.onrender.com`
3. Add your Cloudflare Pages URL (`https://<project>.pages.dev`) to `CORS_ORIGINS` on Render.

### Option C — One-Command Docker Compose (`nginx:1.27-alpine` + FastAPI)
```bash
docker compose up --build
```
Starts FastAPI on `http://localhost:8000` and an ultra-lean `nginx:1.27-alpine` static web container on `http://localhost:3000`.

---

## Security & Reliability Guardrails

- **Secrets Hygiene:** `.env` and `.env.*` are gitignored; API keys are never returned by `/health` or any endpoint.
- **SSRF Protection:** `/audit/product` URL scraping restricts schemes to `http`/`https`, validates every DNS resolution and redirect hop (`<= 3` hops) against private/loopback/link-local/reserved IP ranges, enforces a `4.0s` timeout, and caps body reads at `2 MB`.
- **Read-Only SQL Guard:** `/sql/run` opens DuckDB with `read_only=True`, enforces single `SELECT`/`WITH` statements, and blocks mutating, extension, and filesystem keywords.
- **ML Fail-Open Safeguard:** Low-confidence scraper predictions with positive cart progression fail open to `ALLOW_HUMAN` to protect paying shoppers.
- **LLM Resilience:** Namespaced disk caching (`data/llm_cache.json`) prevents fallback outputs from shadowing live Gemini responses, a `12s` HTTP request timeout bounds tail latency, and a 60-second circuit breaker keeps UI interactions instant during quota/auth outages.
- **Startup Pre-Warming & Frontend Recovery:** FastAPI `lifespan` pre-warms LightGBM, DuckDB health, traffic metrics, catalog SKUs, and SQL blocks before accepting traffic; the frontend adds per-request timeouts, exponential-backoff retries on transient errors, and automatic hydration once the API responds.

---

## 60-Second Demo Script

1. **`0:00–0:15` · Overview:** Walk through the **Bandwidth → Revenue Topology** (`46.8%` scraper egress waste for `₹0` vs. `57.0%` AI revenue from `2.6%` bandwidth). Toggle the **14-day chart** to `Daily Revenue (₹)`, then click **Stealth Scraper** and **ChatGPT Shopping Agent** in the **Firewall Lab** to show live `<2 ms` classification.
2. **`0:15–0:35` · Shelf Studio:** Click a low-scoring SKU (e.g., `SKU-0042` at `28.5/100`). Show the live **`gemini-3.5-flash-lite`** radial ring jump to **`91.0/100 (+62.5 pts)`**, green semantic diff, and one-click copy **`schema.org/Product` JSON-LD**. Re-click to prove the **`~2 ms` cache hit**.
3. **`0:35–0:50` · ROI Simulator:** Adjust **Monthly Traffic** and **% Gap Catalog Optimized** — watch the **Waterfall Value Bridge** and **12-month GMV curve** update instantly in **₹ Crores**.
4. **`0:50–1:00` · SQL Lab:** Click **Q2** (*Rolling 60s `RANGE` window*) → **Execute on DuckDB**, sort a column, then paste `DROP TABLE product_catalog` in **Custom SQL** to demonstrate the read-only guard rejecting mutations (`400`).

---

## Project Structure

```text
agentic-commerce-engine/
├── .dockerignore               # Lean Docker build context
├── .env.example                # Backend environment template
├── .gitignore                  # Protects .env, node_modules, .next, DB artifacts
├── Dockerfile                  # Self-contained FastAPI + DuckDB + LightGBM image
├── docker-compose.yml          # One-command full-stack container setup
├── render.yaml                 # Full-stack Render Blueprint (API + static CDN)
├── requirements.txt            # Full local dependencies (incl. Streamlit/Plotly)
├── requirements-api.txt        # Lean backend-only production dependencies
├── config/settings.py          # Typed Pydantic v2 config & env loader
├── data/                       # Generated DuckDB, joblib model & JSON cache
├── sql/analytics_queries.sql   # 6 CTE/Window/Cohort analytical DuckDB queries
├── src/
│   ├── data_generator.py       # Sub-second 50k clickstream + 500 SKU generator
│   ├── traffic_classifier.py   # LightGBM trainer + fail-open policy layer
│   ├── shelf_auditor.py        # 0-100 scorer, Gemini 3.5 Flash-Lite & fallback
│   ├── roi_simulator.py        # Empirical savings & incremental GMV simulator
│   └── api.py                  # FastAPI microservice (7 documented endpoints)
├── frontend/                   # Next.js 14.2.35 static-exported web app
│   ├── Dockerfile              # Multi-stage nginx:1.27-alpine static image
│   ├── .env.example            # NEXT_PUBLIC_API_URL template
│   ├── app/                    # App Router layout, global tokens, page shell
│   ├── components/             # Header, Cmd+K palette & 4 distinct views
│   └── lib/                    # Typed API client & formatting utilities
├── app/dashboard.py            # Alternate Streamlit + Plotly prototype
└── tests/                      # 19 automated unit & integration tests
```

---

## Troubleshooting

- **Frontend shows `Backend offline`:** Confirm FastAPI is running on `http://127.0.0.1:8000` (or that `NEXT_PUBLIC_API_URL` matches your deployed API URL with no trailing slash).
- **CORS error in browser console:** Add your exact frontend origin (e.g. `https://your-app.pages.dev` or `https://aegis-commerce-web.onrender.com`) to `CORS_ORIGINS` on the backend (comma-separated, no spaces or trailing slashes).
- **Gemini falls back to `deterministic_fallback`:** Check that `GEMINI_API_KEY` is valid and `GEMINI_MODEL=gemini-3.5-flash-lite` is set in `.env` (or Render dashboard); restart FastAPI after updating `.env`.
- **Re-seed database or model:** Run `python src/data_generator.py && python src/traffic_classifier.py`.

---

## License

Built for demonstration and portfolio evaluation. Adapt and extend freely under the MIT License (add a `LICENSE` file if distributing publicly).
