# Travel Helper AI Agent (`travel-helper-ai-agent`)

An evidence-grounded multi-agent travel concierge built with **FastAPI**, **PostgreSQL + PostGIS + pgvector**, **Groq (`openai/gpt-oss-120b`)**, **Tavily**, **Aviationstack**, and **Open-Meteo**—tailored for **all 64 districts of Bangladesh** and **Bangladesh-origin international travel**.

---

## Key Capabilities

- **Streaming Multi-Agent Concierge (`/api/v1/chat/stream`):** Live Server-Sent Events (`step` → `artifacts` → `token` → `done`) with a warm obsidian dark UI, collapsible process timeline, Markdown tables, citation badges, and interactive **Bangladesh Field Map** reticles.
- **Human-in-the-Loop (HITL) Origin Prompt:** Automatically asks the traveler's starting district (`Dhaka`, `Chattogram`, `Sylhet`, `Rajshahi`, `Khulna`, or all 64 districts) only when planning routes, intercity tickets, or total trip budgets.
- **Booking.com Hotel Suggestions & Nightly Cost Agent:** Searches real properties, ratings, and observed nightly rates on Booking.com alongside local database stay baselines and pre-filled Booking.com availability links.
- **Real Bangladesh Rail, Bus & Blog Grounding:** Integrates curated guides from 7 Bangladesh travel blogs alongside official **Bangladesh Railway (`eticket.railway.gov.bd`)** and **Shohoz (`shohoz.com`)** fare baselines and live ticket references.
- **Live International Flights & BD Passport Visa Advisory:** Queries **Aviationstack** flight schedules (`DAC` origin), open-market FX rates, weather forecasts via **Open-Meteo**, and Bangladeshi passport visa rules (`visa_required`, `visa_on_arrival`, fees).
- **Spatial Planning & Interactive Maps:** 64-district hierarchical database (`8` divisions, `64` districts, `495` upazilas, `4,537` unions), OSRM terrain-aware routing, destination comparison drawer, and Leaflet pin map.

---

## Project Architecture

```text
travel-helper-ai-agent/
├── travel_intel/
│   ├── main.py                 # FastAPI entrypoint, security middleware & /health
│   ├── config.py               # Typed Pydantic Settings & environment validation
│   ├── agents/                 # Intent parser, Geo-RAG researchers, Verifier & SSE streaming
│   ├── cost/                   # Budget calculator, currency FX, Aviationstack flights & Booking.com hotels
│   ├── db/                     # SQLAlchemy 2.0 models, PostGIS/pgvector migrations & session factory
│   ├── global_travel/          # Country registry & Bangladeshi-passport visa rules
│   ├── ingestion/              # Safe HTML/blog harvesters (robots.txt + SSRF guard) & discovery
│   ├── ops/                    # Rate limiting, TTL response cache & audit logging
│   ├── planning/               # Spatial clustering, OSRM routing, Open-Meteo weather & itineraries
│   ├── rag/                    # pgvector + keyword hybrid retriever & abstention checks
│   └── web/                    # Single-page UI (index.html, styles.css, app.js)
├── .env.example                # Environment variable template
├── Dockerfile                  # Production container image
├── render.yaml                 # Render Web Service blueprint
├── Procfile                    # Process definition (uvicorn)
└── requirements.txt            # Python dependencies
```

---

## Quick Start (Local Development)

1. **Clone & enter the repository:**
   ```bash
   git clone https://github.com/taosiff/travel-helper-ai-agent.git
   cd travel-helper-ai-agent
   ```

2. **Create a Python 3.12+ virtual environment & install dependencies:**
   ```bash
   python -m venv .venv
   # Windows (PowerShell):
   .venv\Scripts\Activate.ps1
   # macOS/Linux:
   # source .venv/bin/activate

   pip install -r requirements.txt
   ```

3. **Configure environment variables:**
   Copy `.env.example` to `.env` and set your keys:
   - `DATABASE_URL` *(Neon PostgreSQL with `postgis` & `vector` recommended; omits cleanly to local SQLite fallback)*
   - `GROQ_API_KEY` *(fast streaming composition)*
   - `TAVILY_API_KEY` *(live Booking.com hotels, Bangladesh blogs & Shohoz/Railway links)*
   - `AVIATIONSTACK_API_KEY` *(live flight schedules)*
   - `GEMINI_API_KEY` *(embeddings & fallback inference)*

4. **Run the server:**
   ```bash
   uvicorn travel_intel.main:app --host 127.0.0.1 --port 8000 --reload
   ```
   Open **`http://127.0.0.1:8000`** in your browser.

---

## Deployment Guide

### Option 1: Render (Fastest One-Click Blueprint)
1. Push this repository to GitHub.
2. In **[Render](https://render.com/)**, create a **New Web Service** (or **Blueprint**) from `taosiff/travel-helper-ai-agent`.
3. `render.yaml` automatically configures Python `3.12.7`, `pip install -r requirements.txt`, `uvicorn travel_intel.main:app --host 0.0.0.0 --port $PORT`, and `/health`.
4. Add your secrets in Render's **Environment** tab: `DATABASE_URL`, `GROQ_API_KEY`, `TAVILY_API_KEY`, `AVIATIONSTACK_API_KEY`, `GEMINI_API_KEY`.

### Option 2: Docker (Any Cloud VM / Railway / Fly.io)
```bash
docker build -t travel-helper-ai-agent .
docker run -d -p 8000:8000 --env-file .env --name travel-helper travel-helper-ai-agent
```
Check readiness via `GET /health` and `GET /api/v1/coverage`.

---

## License

MIT License — see [LICENSE](LICENSE).
