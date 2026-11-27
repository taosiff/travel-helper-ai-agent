"""
Phase 2 Geographical API Endpoints:
- POST /api/v1/geo/seed         -> Idempotently populate BD divisions/districts/upazilas/unions
- GET  /api/v1/geo/divisions    -> 8 divisions + per-division research coverage
- GET  /api/v1/geo/districts/{district_id} -> District -> upazilas -> union counts
- GET  /api/v1/geo/search       -> Search English/Bangla administrative units
- GET  /api/v1/geo/nearby       -> PostGIS ST_DWithin / Haversine radius search
"""

from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from travel_intel.db.models import Country, District, Division

from travel_intel.geo.queries import (
    find_nearby_upazilas,
    get_coverage_by_division,
    get_district_detail,
    search_geography,
)
from travel_intel.geo.seeder import seed_bangladesh_geography


def create_geo_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/geo", tags=["Bangladesh Geography"])

    @router.post("/seed")
    async def seed_geo(db: Session = Depends(get_db_dep)):
        return seed_bangladesh_geography(db)

    @router.get("/divisions")
    async def list_divisions(db: Session = Depends(get_db_dep)):
        return {"divisions": get_coverage_by_division(db)}

    @router.get("/districts")
    async def list_bd_districts(db: Session = Depends(get_db_dep)):
        bd = db.scalar(select(Country).where(Country.iso_code == "BGD"))
        stmt = select(District, Division.name_en).join(Division, District.division_id == Division.id)
        if bd:
            stmt = stmt.where(Division.country_id == bd.id)
        rows = db.execute(stmt.order_by(District.name_en.asc())).all()
        return {
            "count": len(rows),
            "districts": [
                {"id": d.id, "name_en": d.name_en, "name_bn": d.name_bn, "division": div_n}
                for d, div_n in rows
            ],
        }

    @router.get("/districts/{district_id}")
    async def district_detail(district_id: int, db: Session = Depends(get_db_dep)):
        detail = get_district_detail(db, district_id)
        if not detail:
            raise HTTPException(status_code=404, detail="District not found")
        return detail

    @router.get("/search")
    async def geo_search(
        q: str = Query(min_length=1, description="English or Bangla place name"),
        level: Optional[str] = Query(default=None, pattern="^(division|district|upazila|union)$"),
        limit: int = Query(default=20, ge=1, le=100),
        db: Session = Depends(get_db_dep),
    ):
        matches = search_geography(db, query=q, level=level, limit=limit)
        return {"query": q, "count": len(matches), "results": matches}

    @router.get("/nearby")
    async def geo_nearby(
        lat: float = Query(ge=-90.0, le=90.0),
        lon: float = Query(ge=-180.0, le=180.0),
        radius_km: float = Query(default=35.0, gt=0.0, le=300.0),
        limit: int = Query(default=15, ge=1, le=50),
        db: Session = Depends(get_db_dep),
    ):
        upazilas = find_nearby_upazilas(db, lat=lat, lon=lon, radius_km=radius_km, limit=limit)
        return {"lat": lat, "lon": lon, "radius_km": radius_km, "count": len(upazilas), "upazilas": upazilas}

    return router
