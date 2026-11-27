"""
Phase 3 Ingestion & Destination Verification API Endpoints:
- POST /api/v1/ingest/district/{district_name} -> Run discovery + extraction + verification
- POST /api/v1/ingest/url                      -> Inspect & extract a single permitted URL
- GET  /api/v1/ingest/jobs                     -> View ingestion job audit history
- GET  /api/v1/destinations                    -> List discovered/verified destinations with evidence count
"""

from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from travel_intel.db.models import Destination, District, EvidenceRecord, IngestionJob
from travel_intel.ingestion.bd_sources import harvest_trusted_bd_blogs
from travel_intel.ingestion.pipeline import ingest_bangladesh_district, ingest_single_url


class IngestUrlRequest(BaseModel):
    url: str = Field(min_length=8)
    district_name: Optional[str] = None


def create_ingestion_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["Ingestion & Destinations"])

    @router.post("/ingest/district/{district_name}")
    async def ingest_district(
        district_name: str,
        max_candidates: int = Query(default=10, ge=1, le=25),
        use_llm: bool = Query(default=True),
        db: Session = Depends(get_db_dep),
    ):
        try:
            return ingest_bangladesh_district(db, district_name=district_name, max_candidates=max_candidates, use_llm=use_llm)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @router.post("/ingest/url")
    async def ingest_url(payload: IngestUrlRequest, db: Session = Depends(get_db_dep)):
        return ingest_single_url(db, url=payload.url, district_name=payload.district_name)

    @router.post("/ingest/trusted-bd-sources")
    async def harvest_bd_sources(
        max_articles_per_blog: int = Query(default=3, ge=1, le=8),
        allow_remote_embeddings: bool = Query(default=True),
        db: Session = Depends(get_db_dep),
    ):
        return harvest_trusted_bd_blogs(
            db,
            max_articles_per_blog=max_articles_per_blog,
            index_rag=True,
            allow_remote_embeddings=allow_remote_embeddings,
        )

    @router.get("/ingest/jobs")
    async def list_jobs(limit: int = Query(default=20, ge=1, le=100), db: Session = Depends(get_db_dep)):
        jobs = db.scalars(select(IngestionJob).order_by(IngestionJob.id.desc()).limit(limit)).all()
        return {
            "jobs": [
                {
                    "id": j.id,
                    "job_type": j.job_type,
                    "target_scope": j.target_scope,
                    "status": j.status,
                    "records_processed": j.records_processed,
                    "error_message": j.error_message,
                    "completed_at": j.completed_at,
                }
                for j in jobs
            ]
        }

    @router.get("/destinations")
    async def list_destinations(
        district: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = Query(default=30, ge=1, le=100),
        db: Session = Depends(get_db_dep),
    ):
        stmt = select(Destination, District.name_en).outerjoin(District, Destination.district_id == District.id)
        if district:
            stmt = stmt.where(func.lower(District.name_en) == district.strip().lower())
        if status:
            stmt = stmt.where(Destination.discovery_status == status)
        stmt = stmt.order_by(Destination.confidence_score.desc(), Destination.id.desc()).limit(limit)

        rows = db.execute(stmt).all()
        items = []
        for d, dist_name in rows:
            ev_count = db.scalar(select(func.count(EvidenceRecord.id)).where(EvidenceRecord.destination_id == d.id)) or 0
            items.append({
                "id": d.id,
                "slug": d.slug,
                "name_en": d.name_en,
                "name_bn": d.name_bn,
                "district": dist_name,
                "latitude": d.latitude,
                "longitude": d.longitude,
                "discovery_status": d.discovery_status,
                "is_hidden_gem": d.is_hidden_gem,
                "confidence_score": d.confidence_score,
                "evidence_sources": ev_count,
                "summary_en": d.summary_en,
            })
        return {"count": len(items), "destinations": items}

    return router
