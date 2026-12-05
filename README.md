<div align="center">

<img src="https://raw.githubusercontent.com/taosiff/travel-helper-ai-agent/main/travel_intel/web/favicon.svg" width="72" alt="Travel Helper" />

# Travel Helper AI Agent

**Evidence-based travel intelligence for Bangladesh & beyond.**  
Real routes · Live train & bus fares · Booking.com hotels · Zero invented data.

[![Live Demo](https://img.shields.io/badge/Live%20Demo-Render-4ade80?style=flat-square&logo=render&logoColor=white)](https://travel-helper-ai-agent.onrender.com/)
[![Python](https://img.shields.io/badge/Python-3.11+-f5b040?style=flat-square&logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-58C4EF?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-4ade80?style=flat-square&logo=postgresql&logoColor=white)](https://neon.tech)
[![License](https://img.shields.io/badge/License-MIT-f5b040?style=flat-square)](LICENSE)

🌐 **[Try the Live App → travel-helper-ai-agent.onrender.com](https://travel-helper-ai-agent.onrender.com/)**

</div>

---

## 🖥️ UI Preview

<div align="center">

[![Travel Helper AI Agent UI](docs/ui-preview.png)](https://travel-helper-ai-agent.onrender.com/)

</div>

---

## ✨ What it does

Travel Helper is a **multi-agent AI concierge** that answers travel questions with grounded, cited data — never hallucinated fares or invented hotel names.

| Capability | Detail |
|---|---|
| 🗺️ **64-District Bangladesh coverage** | Every district, upazila, and union — full Geo-RAG |
| 🚂 **Bangladesh Railway fares** | Live Shohoz + BR corridor database |
| 🏨 **Hotel suggestions** | Booking.com search via Tavily, BDT prices |
| ✈️ **Live flight data** | Aviationstack departures from DAC |
| 🛂 **Visa policy** | Bangladeshi passport rules for 50+ countries |
| 🗓️ **Day-by-day trip plans** | Itemized budget, routing, weather |
| 💬 **Human-in-the-loop** | Asks your starting district only when needed |
| 🔁 **Cross-session history** | Chat threads stored in PostgreSQL — open from any browser |
| 🛡️ **Production hardening** | HMAC-SHA256 auth, SSRF & injection guardrails, rate limiting, `X-Request-ID` tracing, exponential-backoff retries |

---

## 📊 Agent Evaluation Results (64 Scenarios)

Measured offline via [`travel_intel/evals/run_eval.py`](travel_intel/evals/run_eval.py) across Intent, Bangladesh Research, Global Visa, Cost/Budget, Verifier, and Guardrail agents:

| Metric | Measured Result |
|---|---|
| **Task-Completion Rate** | **98.44%** (63 / 64 scenarios) |
| **Tool-Call Success Rate** | **100.0%** (64 / 64) |
| **Structured-Output Success** | **100.0%** (64 / 64) |
| **Hallucination Rate** | **0.0%** (0 / 64) |
| **Guardrail Blocking Rate** | **100.0%** (SSRF, prompt injection, rate limit, bad token, abstention) |
| **Response Latency** | **1.8 ms** avg · **0.72 ms** p50 · **4.37 ms** p95 |
| **Cost per Request** | **$0.0000** (deterministic offline eval mode) |

```bash
python -m travel_intel.evals.run_eval --ci
```

---

## 🏗️ Architecture

```
┌──────────────────────────────────────────────────────────────┐
│                    Travel Helper AI Agent                    │
│                                                              │
│  ┌─────────────┐    ┌──────────────┐    ┌────────────────┐  │
│  │  Intent     │───▶│ Orchestrator │───▶│   Streaming    │  │
│  │  Classifier │    │  (LangGraph) │    │   SSE API      │  │
│  └─────────────┘    └──────┬───────┘    └───────┬────────┘  │
│                            │                    │            │
│            ┌───────────────┼──────────┐         │            │
│            ▼               ▼          ▼         ▼            │
│    ┌──────────────┐ ┌──────────┐ ┌───────┐ ┌──────────┐    │
│    │  Geo-RAG     │ │ Cost &   │ │ Hotel │ │ Threads  │    │
│    │  (pgvector)  │ │ Tickets  │ │ Agent │ │   API    │    │
│    └──────┬───────┘ └────┬─────┘ └───┬───┘ └──────────┘    │
│           │              │            │                       │
│    ┌──────▼──────────────▼────────────▼──────────────────┐  │
│    │          Neon PostgreSQL  (pgvector · PostGIS)       │  │
│    └─────────────────────────────────────────────────────-┘  │
└──────────────────────────────────────────────────────────────┘
```

**Data sources:** Bangladesh Railway · Shohoz · Booking.com · Aviationstack · Open-Meteo · OSM Nominatim · 7 curated BD travel blogs

---

## 📁 Project Structure

```
travel_intel/
├── agents/          # Intent classifier, 3-stage Tavily+BS4+Groq researchers, verifier, SSE streaming
├── api/             # Async FastAPI routers (chat, geo, cost, threads, ops, planning…)
├── cost/            # Budget calculator, Booking.com hotel & Aviationstack flight fetchers
├── data/bd_geo/     # 64-district JSON seed data
├── db/              # SQLAlchemy models, migrations, session
├── evals/           # 64-scenario evaluation dataset, runner, and measured report.json
├── geo/             # Geographic queries and seeder
├── global_travel/   # Visa, registry, international ingestion
├── ingestion/       # Blog discovery, BeautifulSoup4 extraction, RAG pipeline
├── ops/             # Auth (HMAC-SHA256), resilience/retries, cache, security, benchmarks
├── planning/        # Itinerary, routing, weather, scenery
├── rag/             # Indexer, retriever, QA, evaluator
└── web/             # index.html · styles.css · app.js (SSE UI)
```

---

## ⚡ Quick Start

```bash
# 1. Clone
git clone https://github.com/taosiff/travel-helper-ai-agent.git
cd travel-helper-ai-agent

# 2. Create virtual environment
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# → edit .env with your API keys (see below)

# 5. Run locally
uvicorn travel_intel.main:app --host 127.0.0.1 --port 8000 --workers 2

# Or run with Docker Compose (App + pgvector PostgreSQL)
docker compose up --build
```

Open **http://127.0.0.1:8000** in your browser.

---

## 🔑 Environment Variables

```env
# Database (Neon PostgreSQL recommended — free tier works)
DATABASE_URL=postgresql+psycopg2://user:pass@host/db?sslmode=require

# LLM (pick one or both — Groq is fast & free tier)
GROQ_API_KEY=gsk_...
GEMINI_API_KEY=AIza...

# Search & enrichment
TAVILY_API_KEY=tvly-...           # web search + hotel discovery
AVIATIONSTACK_API_KEY=...         # live flight data

# Observability & Auth (optional)
LANGSMITH_API_KEY=lsv2_...
LANGSMITH_PROJECT=travel-helper-ai-agent
API_AUTH_KEY=                     # set to enforce Bearer / X-API-Key auth on ops endpoints
```

> **Minimum required:** `DATABASE_URL` + `GROQ_API_KEY` + `TAVILY_API_KEY`

---

## 🧪 Running Evaluations & Tests

```bash
# Run the 64-scenario evaluation suite (CI-gated)
python -m travel_intel.evals.run_eval --ci

# Local pytest suite
.venv\Scripts\python.exe -m pytest tests/ -v
```

> Private `tests/` are excluded from the repo (`.gitignore`) — GitHub Actions runs Python/JS syntax checks, the 64-scenario evaluation suite (`--ci`), and a Docker build check on every push to `main`.

---

## 🤝 Contributing

Pull requests are welcome. Please:

- Keep zero-hallucination guarantees intact (no invented fares/hotels)
- Add tests for any new agent behavior
- Follow the existing code style (ruff · black · isort)

---

<div align="center">
<sub>Built with ❤️ for Bangladesh travel · Warm Obsidian · Golden Amber · Hydrographic Blue</sub>
</div>
