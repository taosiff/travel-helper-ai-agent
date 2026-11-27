"""
Phase 5 Multi-Agent Orchestration API Endpoints:
- POST /api/v1/agents/orchestrate -> Master Orchestrator hierarchical workflow
- POST /api/v1/agents/intent      -> Standalone Intent Understanding Agent
- POST /api/v1/agents/inspect-url -> Respectful Website Inspection Agent
"""

from typing import Callable, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from travel_intel.agents.intent import understand_travel_intent
from travel_intel.agents.orchestrator import run_travel_orchestrator
from travel_intel.agents.researchers import run_website_inspection
from travel_intel.agents.schemas import OrchestratorRequest


class IntentRequest(BaseModel):
    query: str = Field(min_length=2)
    origin: str = "Dhaka"
    use_llm: bool = True


class InspectUrlsRequest(BaseModel):
    urls: list[str] = Field(min_length=1)
    allow_network: bool = True


def create_agents_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/agents", tags=["Multi-Agent Orchestration"])

    @router.post("/orchestrate")
    async def orchestrate(payload: OrchestratorRequest, db: Session = Depends(get_db_dep)):
        return run_travel_orchestrator(db, payload)

    @router.post("/intent")
    async def parse_intent(payload: IntentRequest, db: Session = Depends(get_db_dep)):
        return understand_travel_intent(
            payload.query, db=db, default_origin=payload.origin, use_llm=payload.use_llm
        )

    @router.post("/inspect-url")
    async def inspect_urls(payload: InspectUrlsRequest, db: Session = Depends(get_db_dep)):
        return {
            "reports": [
                r.model_dump()
                for r in run_website_inspection(db, payload.urls, allow_network=payload.allow_network)
            ]
        }

    return router
