"""
TravelIntel Platform — FastAPI Application Entrypoint (Phase 1 Foundation).
Run with: uvicorn travel_intel.main:app --host 127.0.0.1 --port 8000
"""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Optional
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from travel_intel.api.agents import create_agents_router
from travel_intel.api.chat import create_chat_router
from travel_intel.api.cost import create_cost_router
from travel_intel.api.geo import create_geo_router
from travel_intel.api.global_travel import create_global_router
from travel_intel.api.ingestion import create_ingestion_router
from travel_intel.api.ops import create_ops_router
from travel_intel.api.planning import create_planning_router
from travel_intel.api.rag import create_rag_router
from travel_intel.api.threads import create_threads_router
from travel_intel.config import Settings, configure_logging, get_settings
from travel_intel.db.migrations import init_database
from travel_intel.db.models import (
    Country,
    Destination,
    District,
    Division,
    DocumentChunk,
    ExtractedDocument,
    Union,
    Upazila,
)
from travel_intel.db.session import get_engine, get_session_factory
from travel_intel.ops.cache_and_obs import configure_langsmith_env, get_metrics_collector
from travel_intel.ops.security import SlidingWindowRateLimiter
from travel_intel.schemas import CoverageSummary, HealthStatus


def create_app(
    custom_settings: Optional[Settings] = None,
    rate_limit_per_min: int = 40,
) -> FastAPI:
    settings = custom_settings or get_settings()
    logger = configure_logging(settings.log_level)
    configure_langsmith_env(settings)
    rate_limiter = SlidingWindowRateLimiter(max_requests=rate_limit_per_min, window_seconds=60.0)
    metrics = get_metrics_collector()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            init_database(get_engine(settings.normalized_sqlalchemy_url))
        except Exception as exc:
            logger.error("Database initialization failed during startup: %s", exc)
        yield

    app = FastAPI(
        title=settings.app_name,
        description="Evidence-Based Multi-Agent AI Travel Intelligence Platform (Bangladesh -> Global)",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.settings = settings

    _RATE_LIMITED_PREFIXES = (
        "/api/v1/agents/orchestrate",
        "/api/v1/chat",
        "/api/v1/ingest/",
        "/api/v1/global/ingest/",
    )

    @app.middleware("http")
    async def security_and_telemetry_middleware(request: Request, call_next):
        t0 = time.perf_counter()
        path = request.url.path
        client_ip = request.client.host if request.client else "unknown"
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request.state.request_id = request_id

        rl_remaining: Optional[int] = None
        if any(path.startswith(p) for p in _RATE_LIMITED_PREFIXES):
            allowed, remaining, retry_after = rate_limiter.check(f"{client_ip}:{path}")
            rl_remaining = remaining
            if not allowed:
                metrics.record_request(path, 429, (time.perf_counter() - t0) * 1000.0)
                return JSONResponse(
                    status_code=429,
                    content={"error": "rate_limit_exceeded", "detail": "Rate limit exceeded. Retry later.", "request_id": request_id},
                    headers={
                        "Retry-After": str(retry_after),
                        "X-RateLimit-Limit": str(rate_limit_per_min),
                        "X-RateLimit-Remaining": "0",
                        "X-Request-ID": request_id,
                    },
                )

        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        metrics.record_request(path, response.status_code, elapsed_ms)

        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if rl_remaining is not None:
            response.headers["X-RateLimit-Limit"] = str(rate_limit_per_min)
            response.headers["X-RateLimit-Remaining"] = str(rl_remaining)
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        req_id = getattr(request.state, "request_id", uuid.uuid4().hex[:12])
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": "http_error", "detail": exc.detail, "request_id": req_id},
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        req_id = getattr(request.state, "request_id", uuid.uuid4().hex[:12])
        return JSONResponse(
            status_code=422,
            content={"error": "validation_error", "detail": exc.errors(), "request_id": req_id},
            headers={"X-Request-ID": req_id},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        req_id = getattr(request.state, "request_id", uuid.uuid4().hex[:12])
        logger.exception("Unhandled error [%s] on %s: %s", req_id, request.url.path, exc)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_server_error", "detail": "An unexpected internal error occurred.", "request_id": req_id},
            headers={"X-Request-ID": req_id},
        )

    SessionLocal = get_session_factory(settings.normalized_sqlalchemy_url)

    def get_scoped_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.include_router(create_geo_router(get_scoped_db))
    app.include_router(create_ingestion_router(get_scoped_db))
    app.include_router(create_rag_router(get_scoped_db))
    app.include_router(create_agents_router(get_scoped_db))
    app.include_router(create_chat_router(get_scoped_db))
    app.include_router(create_cost_router(get_scoped_db))
    app.include_router(create_planning_router(get_scoped_db))
    app.include_router(create_global_router(get_scoped_db))
    app.include_router(create_ops_router(get_scoped_db))
    app.include_router(create_threads_router(get_scoped_db))

    web_dir = Path(__file__).resolve().parent / "web"
    if web_dir.exists():
        app.mount("/web", StaticFiles(directory=str(web_dir)), name="web")

    @app.get("/", response_class=HTMLResponse)
    async def root_dashboard(db: Session = Depends(get_scoped_db)):
        index_file = web_dir / "index.html"
        if index_file.exists():
            return FileResponse(index_file, media_type="text/html")
        cov = _compute_coverage(db)
        return f"<html><title>{settings.app_name}</title><body><h1>TravelIntel</h1><p>Divisions: {cov.total_divisions}</p></body></html>"

    @app.get("/health", response_model=HealthStatus)
    @app.get("/api/v1/health", response_model=HealthStatus)
    async def health(db: Session = Depends(get_scoped_db)):
        eng = db.get_bind()
        connected = False
        extensions: list[str] = []
        table_count = 0
        try:
            db.execute(text("SELECT 1"))
            connected = True
            table_count = len(inspect(eng).get_table_names())
            if eng.dialect.name == "postgresql":
                rows = db.execute(
                    text("SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'postgis', 'pg_trgm') ORDER BY extname")
                ).fetchall()
                extensions = [f"{r[0]}:{r[1]}" for r in rows]
        except Exception as exc:
            logger.error("Health check DB error: %s", exc)

        return HealthStatus(
            status="healthy" if connected else "degraded",
            app_name=settings.app_name,
            database_connected=connected,
            database_dialect=eng.dialect.name,
            table_count=table_count,
            extensions=extensions,
            providers={
                "gemini": settings.has_gemini,
                "groq": settings.has_groq,
                "tavily": settings.has_tavily,
                "aviationstack": settings.has_aviationstack,
                "langsmith": settings.has_langsmith,
                "open_meteo": True,
                "osm_nominatim_overpass": True,
            },
            checked_at=datetime.now(timezone.utc),
        )

    @app.get("/api/v1/coverage", response_model=CoverageSummary)
    async def coverage(db: Session = Depends(get_scoped_db)):
        return _compute_coverage(db)

    return app


def _compute_coverage(db: Session) -> CoverageSummary:
    total_countries = db.scalar(select(func.count(Country.id))) or 0
    bd = db.scalar(select(Country).where(Country.iso_code == "BGD"))
    if bd:
        total_divisions = db.scalar(select(func.count(Division.id)).where(Division.country_id == bd.id)) or 0
        total_districts = db.scalar(
            select(func.count(District.id)).join(Division).where(Division.country_id == bd.id)
        ) or 0
        researched_districts = db.scalar(
            select(func.count(District.id))
            .join(Division)
            .where(Division.country_id == bd.id, District.research_status == "researched")
        ) or 0
    else:
        total_divisions = db.scalar(select(func.count(Division.id))) or 0
        total_districts = db.scalar(select(func.count(District.id))) or 0
        researched_districts = db.scalar(select(func.count(District.id)).where(District.research_status == "researched")) or 0
    total_upazilas = db.scalar(select(func.count(Upazila.id))) or 0
    researched_upazilas = db.scalar(select(func.count(Upazila.id)).where(Upazila.research_status == "researched")) or 0
    total_unions = db.scalar(select(func.count(Union.id))) or 0
    researched_unions = db.scalar(select(func.count(Union.id)).where(Union.research_status == "researched")) or 0
    total_destinations = db.scalar(select(func.count(Destination.id))) or 0
    verified_destinations = db.scalar(select(func.count(Destination.id)).where(Destination.discovery_status == "verified")) or 0
    pending_verification = db.scalar(
        select(func.count(Destination.id)).where(Destination.discovery_status.in_(["discovered", "awaiting_verification", "partially_verified"]))
    ) or 0
    total_documents = db.scalar(select(func.count(ExtractedDocument.id))) or 0
    total_chunks = db.scalar(select(func.count(DocumentChunk.id))) or 0

    pct = round((researched_districts / total_districts) * 100.0, 2) if total_districts else 0.0
    return CoverageSummary(
        total_countries=total_countries,
        total_divisions=total_divisions,
        total_districts=total_districts,
        researched_districts=researched_districts,
        total_upazilas=total_upazilas,
        researched_upazilas=researched_upazilas,
        total_unions=total_unions,
        researched_unions=researched_unions,
        total_destinations=total_destinations,
        verified_destinations=verified_destinations,
        pending_verification=pending_verification,
        total_documents=total_documents,
        total_chunks=total_chunks,
        district_coverage_pct=pct,
    )


app = create_app()
