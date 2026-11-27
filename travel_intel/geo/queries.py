"""
Geographical Search, Spatial Radius Queries (PostGIS + Haversine fallback),
and Per-Division Research Coverage Tracking.
"""

import math
from typing import Optional

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from travel_intel.db.models import (
    Country,
    Destination,
    District,
    Division,
    Union,
    Upazila,
)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 2)


def search_geography(
    db: Session,
    query: str,
    level: Optional[str] = None,
    limit: int = 20,
) -> list[dict]:
    """
    Searches divisions, districts, upazilas, and unions by English or Bangla name.
    Returns parent administrative hierarchy for every match.
    """
    q = query.strip()
    if not q:
        return []
    pattern = f"%{q}%"
    results: list[dict] = []

    if level in (None, "division"):
        rows = db.scalars(
            select(Division)
            .where(or_(Division.name_en.ilike(pattern), Division.name_bn.ilike(pattern)))
            .limit(limit)
        ).all()
        for r in rows:
            results.append({
                "level": "division",
                "id": r.id,
                "name_en": r.name_en,
                "name_bn": r.name_bn,
                "parent": "Bangladesh",
                "latitude": r.latitude,
                "longitude": r.longitude,
                "research_status": r.research_status,
            })

    if level in (None, "district") and len(results) < limit:
        stmt = (
            select(District, Division.name_en)
            .join(Division, District.division_id == Division.id)
            .where(or_(District.name_en.ilike(pattern), District.name_bn.ilike(pattern)))
            .limit(limit - len(results))
        )
        for d, div_name in db.execute(stmt).all():
            results.append({
                "level": "district",
                "id": d.id,
                "name_en": d.name_en,
                "name_bn": d.name_bn,
                "parent": f"{div_name} Division",
                "latitude": d.latitude,
                "longitude": d.longitude,
                "research_status": d.research_status,
            })

    if level in (None, "upazila") and len(results) < limit:
        stmt = (
            select(Upazila, District.name_en, Division.name_en)
            .join(District, Upazila.district_id == District.id)
            .join(Division, District.division_id == Division.id)
            .where(or_(Upazila.name_en.ilike(pattern), Upazila.name_bn.ilike(pattern)))
            .limit(limit - len(results))
        )
        for u, dist_name, div_name in db.execute(stmt).all():
            results.append({
                "level": "upazila",
                "id": u.id,
                "name_en": u.name_en,
                "name_bn": u.name_bn,
                "parent": f"{dist_name}, {div_name}",
                "latitude": u.latitude,
                "longitude": u.longitude,
                "research_status": u.research_status,
            })

    if level in (None, "union") and len(results) < limit:
        stmt = (
            select(Union, Upazila.name_en, District.name_en)
            .join(Upazila, Union.upazila_id == Upazila.id)
            .join(District, Upazila.district_id == District.id)
            .where(or_(Union.name_en.ilike(pattern), Union.name_bn.ilike(pattern)))
            .limit(limit - len(results))
        )
        for un, upa_name, dist_name in db.execute(stmt).all():
            results.append({
                "level": "union",
                "id": un.id,
                "name_en": un.name_en,
                "name_bn": un.name_bn,
                "parent": f"{upa_name}, {dist_name}",
                "latitude": un.latitude,
                "longitude": un.longitude,
                "research_status": un.research_status,
            })

    return results


def get_coverage_by_division(db: Session) -> list[dict]:
    """
    Returns research coverage broken down by all 8 Bangladesh divisions.
    Separates administrative seed count from actual research completeness.
    """
    bd = db.scalar(select(Country).where(Country.iso_code == "BGD"))
    div_stmt = select(Division).order_by(Division.name_en)
    if bd:
        div_stmt = div_stmt.where(Division.country_id == bd.id)
    divisions = db.scalars(div_stmt).all()
    report = []

    for div in divisions:
        dist_total = db.scalar(select(func.count(District.id)).where(District.division_id == div.id)) or 0
        dist_res = db.scalar(
            select(func.count(District.id)).where(District.division_id == div.id, District.research_status == "researched")
        ) or 0
        upa_total = db.scalar(
            select(func.count(Upazila.id)).join(District).where(District.division_id == div.id)
        ) or 0
        upa_res = db.scalar(
            select(func.count(Upazila.id))
            .join(District)
            .where(District.division_id == div.id, Upazila.research_status == "researched")
        ) or 0
        uni_total = db.scalar(
            select(func.count(Union.id)).join(Upazila).join(District).where(District.division_id == div.id)
        ) or 0
        uni_res = db.scalar(
            select(func.count(Union.id))
            .join(Upazila)
            .join(District)
            .where(District.division_id == div.id, Union.research_status == "researched")
        ) or 0
        dest_total = db.scalar(select(func.count(Destination.id)).where(Destination.division_id == div.id)) or 0
        dest_verified = db.scalar(
            select(func.count(Destination.id)).where(Destination.division_id == div.id, Destination.discovery_status == "verified")
        ) or 0

        report.append({
            "division_id": div.id,
            "name_en": div.name_en,
            "name_bn": div.name_bn,
            "districts_total": dist_total,
            "districts_researched": dist_res,
            "upazilas_total": upa_total,
            "upazilas_researched": upa_res,
            "unions_total": uni_total,
            "unions_researched": uni_res,
            "destinations_discovered": dest_total,
            "destinations_verified": dest_verified,
            "coverage_pct": round((dist_res / dist_total) * 100.0, 2) if dist_total else 0.0,
        })
    return report


def get_district_detail(db: Session, district_id: int) -> Optional[dict]:
    """Returns full administrative breakdown of a district -> upazilas -> union counts."""
    row = db.execute(
        select(District, Division.name_en)
        .join(Division, District.division_id == Division.id)
        .where(District.id == district_id)
    ).first()
    if not row:
        return None
    dist, div_name = row

    upas = db.scalars(select(Upazila).where(Upazila.district_id == dist.id).order_by(Upazila.name_en)).all()
    upa_items = []
    for u in upas:
        u_count = db.scalar(select(func.count(Union.id)).where(Union.upazila_id == u.id)) or 0
        upa_items.append({
            "id": u.id,
            "name_en": u.name_en,
            "name_bn": u.name_bn,
            "bbs_code": u.bbs_code,
            "latitude": u.latitude,
            "longitude": u.longitude,
            "unions_count": u_count,
            "research_status": u.research_status,
        })

    return {
        "id": dist.id,
        "name_en": dist.name_en,
        "name_bn": dist.name_bn,
        "division": div_name,
        "bbs_code": dist.bbs_code,
        "latitude": dist.latitude,
        "longitude": dist.longitude,
        "research_status": dist.research_status,
        "upazilas": upa_items,
    }


def find_nearby_upazilas(
    db: Session,
    lat: float,
    lon: float,
    radius_km: float = 35.0,
    limit: int = 15,
) -> list[dict]:
    """
    Finds upazilas within radius_km of (lat, lon).
    Uses native PostGIS ST_DWithin / ST_Distance on PostgreSQL, or Haversine on SQLite.
    """
    radius_m = radius_km * 1000.0
    if db.get_bind().dialect.name == "postgresql":
        sql = text("""
            SELECT u.id, u.name_en, u.name_bn, d.name_en AS district_name,
                   u.latitude, u.longitude,
                   ROUND((ST_Distance(u.geom, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography) / 1000.0)::numeric, 2) AS dist_km
            FROM upazilas u
            JOIN districts d ON u.district_id = d.id
            WHERE u.geom IS NOT NULL
              AND ST_DWithin(u.geom, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :radius_m)
            ORDER BY dist_km ASC
            LIMIT :limit;
        """)
        rows = db.execute(sql, {"lat": lat, "lon": lon, "radius_m": radius_m, "limit": limit}).fetchall()
        return [
            {
                "upazila_id": r[0],
                "name_en": r[1],
                "name_bn": r[2],
                "district": r[3],
                "latitude": r[4],
                "longitude": r[5],
                "distance_km": float(r[6]),
            }
            for r in rows
        ]

    # SQLite fallback using Haversine
    rows = db.execute(
        select(Upazila, District.name_en)
        .join(District, Upazila.district_id == District.id)
        .where(Upazila.latitude.is_not(None), Upazila.longitude.is_not(None))
    ).all()
    matches = []
    for u, dist_name in rows:
        dkm = _haversine_km(lat, lon, u.latitude, u.longitude)
        if dkm <= radius_km:
            matches.append({
                "upazila_id": u.id,
                "name_en": u.name_en,
                "name_bn": u.name_bn,
                "district": dist_name,
                "latitude": u.latitude,
                "longitude": u.longitude,
                "distance_km": dkm,
            })
    matches.sort(key=lambda x: x["distance_km"])
    return matches[:limit]
