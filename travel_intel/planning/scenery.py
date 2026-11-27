"""
Phase 7 Scenic Taxonomy & Destination Candidate Scorer:
Ranks verified & hidden-gem destinations against desired scenery preferences
without hiding discovery/verification status.
"""

from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from travel_intel.db.models import (
    Country,
    Destination,
    DestinationCategory,
    District,
    Division,
    Upazila,
)

SCENERY_SYNONYMS: dict[str, set[str]] = {
    "waterfall": {"waterfall", "waterfalls", "falls", "cascade", "jhorna"},
    "hills": {"hill", "hills", "mountain", "mountains", "peak", "valley", "ridge", "clouds"},
    "beach": {"beach", "beaches", "sea", "coast", "island", "marine"},
    "wetland": {"haor", "wetland", "lake", "river", "swamp", "boat"},
    "forest": {"forest", "forests", "wildlife", "mangrove", "park", "swamp"},
    "tea": {"tea", "tea_garden", "tea garden", "estate"},
    "heritage": {"heritage", "archaeology", "archaeological", "historic", "mosque", "temple", "fort", "palace", "museum"},
}


def _expand_scenery_terms(desired: list[str]) -> set[str]:
    terms = set()
    for d in desired:
        dl = d.strip().lower()
        terms.add(dl)
        for group_vals in SCENERY_SYNONYMS.values():
            if dl in group_vals:
                terms.update(group_vals)
    return terms


def select_scenic_candidates(
    db: Session,
    target_name: str,
    *,
    desired_scenery: Optional[list[str]] = None,
    include_hidden_gems: bool = True,
    limit: int = 12,
) -> list[dict]:
    """Selects and scores attraction candidates in a district, division, or country."""
    pat = f"%{target_name.strip()}%"
    dist_ids = db.scalars(select(District.id).where(District.name_en.ilike(pat))).all()
    div_ids = db.scalars(select(Division.id).where(Division.name_en.ilike(pat))).all()
    country_ids = db.scalars(
        select(Country.id).where(Country.name_en.ilike(pat), Country.iso_code != "BGD")
    ).all()

    filters = [Destination.name_en.ilike(pat), Destination.summary_en.ilike(pat)]
    if dist_ids:
        filters.append(Destination.district_id.in_(dist_ids))
    if div_ids:
        filters.append(Destination.division_id.in_(div_ids))
    if country_ids:
        filters.append(Destination.country_id.in_(country_ids))

    stmt = select(Destination).where(or_(*filters))
    if not include_hidden_gems:
        stmt = stmt.where(Destination.is_hidden_gem.is_(False))

    rows = db.scalars(stmt.limit(40)).all()
    scenery_terms = _expand_scenery_terms(desired_scenery or [])

    scored: list[tuple[float, dict]] = []
    for d in rows:
        cat = db.scalar(select(DestinationCategory).where(DestinationCategory.id == d.category_id)) if d.category_id else None
        upa = db.scalar(select(Upazila).where(Upazila.id == d.upazila_id)) if d.upazila_id else None
        dist = db.scalar(select(District).where(District.id == d.district_id)) if d.district_id else None

        tags = [str(t).lower() for t in (d.scenic_features or [])]
        if cat:
            tags.append(cat.slug.lower())
        blob = f"{d.name_en} {d.summary_en or ''} {' '.join(tags)}".lower()

        scenery_hits = sum(1 for t in scenery_terms if t in blob) if scenery_terms else 0
        status_bonus = 0.25 if d.discovery_status == "verified" else (0.15 if d.discovery_status == "partially_verified" else 0.0)
        coord_bonus = 0.1 if (d.latitude is not None and d.longitude is not None) else 0.0
        score = float(d.confidence_score or 0.0) + (0.2 * scenery_hits) + status_bonus + coord_bonus

        scored.append((
            score,
            {
                "destination_id": d.id,
                "name_en": d.name_en,
                "name_bn": d.name_bn,
                "district": dist.name_en if dist else None,
                "upazila": upa.name_en if upa else None,
                "category": cat.slug if cat else "general",
                "scenic_features": list(d.scenic_features or []),
                "latitude": d.latitude,
                "longitude": d.longitude,
                "recommended_duration_hours": d.recommended_duration_hours or 2.5,
                "entrance_fee_bdt": d.entrance_fee_bdt,
                "entrance_fee_status": d.entrance_fee_status,
                "discovery_status": d.discovery_status,
                "is_hidden_gem": d.is_hidden_gem,
                "confidence": round(float(d.confidence_score), 3),
                "summary": d.summary_en or "",
                "scenic_match_score": round(score, 3),
            },
        ))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item for _, item in scored[:limit]]
