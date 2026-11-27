"""
Phase 8 International Travel Expansion API Endpoints:
- POST /api/v1/global/seed                  -> Seed 8 priority BD-origin international countries & visas
- POST /api/v1/global/countries             -> Dynamically register any new country/cities/visa without code changes
- GET  /api/v1/global/countries             -> List registered countries with destination & visa coverage
- GET  /api/v1/global/visa/{country_name}   -> Time-sensitive BD-origin visa & entry check
- POST /api/v1/global/ingest/{country_name} -> Live international discovery + verification + RAG indexing
"""

from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from travel_intel.db.models import Country, Destination, VisaInformation
from travel_intel.global_travel.ingestion import ingest_international_country
from travel_intel.global_travel.registry import (
    CountryRegistrationInput,
    register_international_country,
    seed_global_baselines,
)
from travel_intel.global_travel.visa import check_bd_origin_visa


def create_global_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/global", tags=["International Travel"])

    @router.post("/seed")
    async def seed_global(db: Session = Depends(get_db_dep)):
        return seed_global_baselines(db)

    @router.post("/countries")
    async def register_country(
        payload: CountryRegistrationInput,
        db: Session = Depends(get_db_dep),
    ):
        try:
            return register_international_country(db, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/countries")
    async def list_countries(db: Session = Depends(get_db_dep)):
        countries = db.scalars(select(Country).order_by(Country.is_primary_focus.desc(), Country.name_en.asc())).all()
        items = []
        for c in countries:
            dest_cnt = db.scalar(select(func.count(Destination.id)).where(Destination.country_id == c.id)) or 0
            visa = db.scalar(
                select(VisaInformation).where(
                    VisaInformation.origin_country_code == "BD",
                    VisaInformation.destination_country_code == c.iso_code,
                )
            )
            items.append({
                "iso_code": c.iso_code,
                "name_en": c.name_en,
                "currency_code": c.currency_code,
                "is_primary_focus": c.is_primary_focus,
                "indexed_destinations": dest_cnt,
                "bd_origin_visa_policy": visa.visa_policy if visa else ("domestic" if c.iso_code == "BGD" else "unknown"),
            })
        return {"count": len(items), "countries": items}

    @router.get("/visa/{country_name}")
    async def check_visa(
        country_name: str,
        allow_live_check: bool = Query(default=True),
        db: Session = Depends(get_db_dep),
    ):
        return check_bd_origin_visa(db, country_name, allow_live_check=allow_live_check)

    @router.post("/ingest/{country_name}")
    async def ingest_country(
        country_name: str,
        max_candidates: int = Query(default=8, ge=1, le=20),
        use_llm: bool = Query(default=True),
        allow_remote_embeddings: bool = Query(default=True),
        db: Session = Depends(get_db_dep),
    ):
        try:
            return ingest_international_country(
                db,
                country_name,
                max_candidates=max_candidates,
                use_llm=use_llm,
                allow_remote_embeddings=allow_remote_embeddings,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    return router
