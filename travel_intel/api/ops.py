"""
Phase 10 Operations, Auth, Metrics, Security Audit, Eval Report & Benchmark API Endpoints:
- GET  /api/v1/ops/metrics
- GET  /api/v1/ops/security-audit
- POST /api/v1/ops/benchmark
- GET  /api/v1/ops/eval-report
- GET  /api/v1/ops/auth/status
- POST /api/v1/ops/auth/token
"""

import json
import secrets
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy.orm import Session

from travel_intel.config import get_settings
from travel_intel.ops.auth import create_access_token, require_api_auth
from travel_intel.ops.benchmark import run_production_benchmark
from travel_intel.ops.cache_and_obs import get_metrics_collector, get_response_cache
from travel_intel.ops.security import run_security_audit


class TokenRequest(BaseModel):
    api_key: str
    subject: str = "api_client"


def create_ops_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/ops", tags=["Production Ops & Benchmarks"])

    @router.get("/auth/status")
    async def auth_status(auth_ctx: dict = Depends(require_api_auth)):
        settings = get_settings()
        return {
            "auth_enabled": settings.auth_enabled,
            "context": auth_ctx,
        }

    @router.post("/auth/token")
    async def issue_token(payload: TokenRequest, request: Request):
        settings = getattr(request.app.state, "settings", None) or get_settings()
        configured = (settings.api_auth_key or "").strip()
        if not configured:
            return {"access_token": create_access_token(payload.subject, settings=settings), "token_type": "bearer", "mode": "open_demo"}
        if not secrets.compare_digest(payload.api_key.strip(), configured):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")
        return {"access_token": create_access_token(payload.subject, settings=settings), "token_type": "bearer", "expires_in": 3600}

    @router.get("/metrics")
    async def get_metrics():
        settings = get_settings()
        return {
            "telemetry": get_metrics_collector().snapshot(),
            "cache": {"entries": get_response_cache().size(), "maxsize": get_response_cache().maxsize},
            "observability": {
                "langsmith_enabled": settings.has_langsmith,
                "langsmith_project": settings.langsmith_project,
                "auth_enabled": settings.auth_enabled,
            },
        }

    @router.get("/security-audit")
    async def security_audit(
        db: Session = Depends(get_db_dep),
        _auth: dict = Depends(require_api_auth),
    ):
        return await run_in_threadpool(run_security_audit, db)

    @router.post("/benchmark")
    async def run_benchmark(
        allow_remote_embeddings: bool = Query(default=False),
        db: Session = Depends(get_db_dep),
        _auth: dict = Depends(require_api_auth),
    ):
        return await run_in_threadpool(run_production_benchmark, db, allow_remote_embeddings=allow_remote_embeddings)

    @router.get("/eval-report")
    async def get_eval_report():
        report_path = Path(__file__).resolve().parent.parent / "evals" / "report.json"
        if not report_path.exists():
            return {"status": "not_run", "message": "Run `python -m travel_intel.evals.run_eval` to generate report."}
        return json.loads(report_path.read_text(encoding="utf-8"))

    return router
