"""
Phase 10 Operations, Metrics, Security Audit & Benchmark API Endpoints:
- GET  /api/v1/ops/metrics
- GET  /api/v1/ops/security-audit
- POST /api/v1/ops/benchmark
"""

from typing import Callable

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from travel_intel.config import get_settings
from travel_intel.ops.benchmark import run_production_benchmark
from travel_intel.ops.cache_and_obs import get_metrics_collector, get_response_cache
from travel_intel.ops.security import run_security_audit


def create_ops_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/ops", tags=["Production Ops & Benchmarks"])

    @router.get("/metrics")
    async def get_metrics():
        settings = get_settings()
        return {
            "telemetry": get_metrics_collector().snapshot(),
            "cache": {"entries": get_response_cache().size(), "maxsize": get_response_cache().maxsize},
            "observability": {
                "langsmith_enabled": settings.has_langsmith,
                "langsmith_project": settings.langsmith_project,
            },
        }

    @router.get("/security-audit")
    async def security_audit(db: Session = Depends(get_db_dep)):
        return run_security_audit(db)

    @router.post("/benchmark")
    async def run_benchmark(
        allow_remote_embeddings: bool = Query(default=False),
        db: Session = Depends(get_db_dep),
    ):
        return run_production_benchmark(db, allow_remote_embeddings=allow_remote_embeddings)

    return router
