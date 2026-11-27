"""
Auditable Price Observations, Transport Route Queries, and Accommodation Stay Queries (Phase 6).
Strictly preserves price_type taxonomy:
  - live_quoted
  - recently_observed
  - historical
  - estimated
"""

import re
from typing import Literal, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from travel_intel.db.models import (
    Accommodation,
    AccommodationPrice,
    Destination,
    District,
    PriceObservation,
    Restaurant,
    TransportationPrice,
    TransportationProvider,
    TransportationRoute,
)

PriceType = Literal["live_quoted", "recently_observed", "historical", "estimated"]


def record_price_observation(
    db: Session,
    *,
    entity_type: str,
    item_label: str,
    amount: float,
    currency: str = "BDT",
    price_type: PriceType = "recently_observed",
    source_url: Optional[str] = None,
    destination_id: Optional[int] = None,
    entity_id: Optional[int] = None,
) -> PriceObservation:
    """Stores an auditable PriceObservation row with full provenance."""
    obs = PriceObservation(
        entity_type=entity_type.strip().lower(),
        entity_id=entity_id,
        destination_id=destination_id,
        item_label=item_label.strip()[:200],
        amount=round(float(amount), 2),
        currency=currency.strip().upper(),
        price_type=price_type,
        source_url=source_url,
    )
    db.add(obs)
    db.commit()
    db.refresh(obs)
    return obs


def extract_price_mentions(text: str) -> list[dict]:
    """
    Extracts structured BDT / USD price mentions from scraped guides or travel blogs.
    Always classifies unstructured scraped prices as 'recently_observed' or 'estimated' (never 'live_quoted').
    """
    mentions: list[dict] = []
    if not text:
        return mentions

    patterns = [
        (re.compile(r"(?:BDT|Tk\.?|Taka|৳)\s*(\d[\d,]{1,6})", re.IGNORECASE), "BDT"),
        (re.compile(r"(\d[\d,]{1,6})\s*(?:BDT|Tk\.?|Taka)", re.IGNORECASE), "BDT"),
        (re.compile(r"\$\s*(\d[\d,]{0,5}(?:\.\d{1,2})?)", re.IGNORECASE), "USD"),
    ]
    for pat, curr in patterns:
        for m in pat.finditer(text):
            raw_num = m.group(1).replace(",", "")
            try:
                val = float(raw_num)
            except ValueError:
                continue
            if val <= 0:
                continue
            start = max(0, m.start() - 45)
            end = min(len(text), m.end() + 45)
            ctx = " ".join(text[start:end].split())
            mentions.append({
                "amount": val,
                "currency": curr,
                "price_type": "recently_observed",
                "context_excerpt": ctx,
            })
            if len(mentions) >= 12:
                return mentions
    return mentions


def query_transport_options(
    db: Session,
    origin: str,
    destination: str,
    *,
    mode: Optional[str] = None,
) -> list[dict]:
    """Queries known transport routes and latest observed/estimated fares between origin and destination."""
    orig_pat = f"%{origin.strip()}%"
    dest_pat = f"%{destination.strip()}%"

    stmt = (
        select(TransportationRoute, TransportationProvider)
        .outerjoin(TransportationProvider, TransportationRoute.provider_id == TransportationProvider.id)
        .where(
            TransportationRoute.origin_name.ilike(orig_pat),
            TransportationRoute.destination_name.ilike(dest_pat),
        )
    )
    if mode:
        stmt = stmt.where(func.lower(TransportationRoute.mode) == mode.strip().lower())

    results: list[dict] = []
    for route, prov in db.execute(stmt).all():
        prices = db.scalars(
            select(TransportationPrice)
            .where(TransportationPrice.route_id == route.id)
            .order_by(TransportationPrice.observed_at.desc(), TransportationPrice.price_amount.asc())
        ).all()
        if not prices:
            results.append({
                "route_id": route.id,
                "origin": route.origin_name,
                "destination": route.destination_name,
                "provider": prov.name if prov else None,
                "mode": route.mode,
                "duration_minutes": route.duration_minutes,
                "distance_km": route.distance_km,
                "transfer_notes": route.transfer_notes,
                "seat_class": "unknown",
                "price_amount": None,
                "currency": "BDT",
                "unit": "per_person",
                "price_type": "unknown",
                "source_url": prov.official_url if prov else None,
            })
            continue

        for p in prices:
            results.append({
                "route_id": route.id,
                "origin": route.origin_name,
                "destination": route.destination_name,
                "provider": prov.name if prov else None,
                "mode": route.mode,
                "duration_minutes": route.duration_minutes,
                "distance_km": route.distance_km,
                "transfer_notes": route.transfer_notes,
                "seat_class": p.seat_class,
                "price_amount": p.price_amount,
                "currency": p.currency,
                "unit": p.unit,
                "price_type": p.price_type,
                "source_url": p.source_url or (prov.official_url if prov else None),
                "observed_at": p.observed_at.isoformat() if p.observed_at else None,
            })
    return results


def query_accommodation_options(
    db: Session,
    destination: str,
    *,
    budget_tier: Optional[str] = None,
) -> list[dict]:
    """Queries accommodation records and nightly pricing near a destination or district."""
    pat = f"%{destination.strip()}%"
    dist_ids = db.scalars(select(District.id).where(District.name_en.ilike(pat))).all()
    dest_ids = db.scalars(select(Destination.id).where(Destination.name_en.ilike(pat))).all()

    filters = [Accommodation.name.ilike(pat)]
    if dist_ids:
        filters.append(Accommodation.district_id.in_(dist_ids))
    if dest_ids:
        filters.append(Accommodation.destination_id.in_(dest_ids))

    stmt = select(Accommodation).where(or_(*filters))
    if budget_tier:
        stmt = stmt.where(func.lower(Accommodation.budget_tier) == budget_tier.strip().lower())

    accoms = db.scalars(stmt.order_by(Accommodation.id.asc())).all()
    items: list[dict] = []
    for acc in accoms:
        prices = db.scalars(
            select(AccommodationPrice)
            .where(AccommodationPrice.accommodation_id == acc.id)
            .order_by(AccommodationPrice.nightly_price.asc())
        ).all()
        if not prices:
            items.append({
                "accommodation_id": acc.id,
                "name": acc.name,
                "category": acc.category,
                "budget_tier": acc.budget_tier,
                "amenities": acc.amenities or [],
                "room_type": "Standard",
                "nightly_price": None,
                "currency": "BDT",
                "price_type": "unknown",
                "source_url": acc.source_url,
            })
            continue

        for pr in prices:
            items.append({
                "accommodation_id": acc.id,
                "name": acc.name,
                "category": acc.category,
                "budget_tier": acc.budget_tier,
                "amenities": acc.amenities or [],
                "room_type": pr.room_type,
                "nightly_price": pr.nightly_price,
                "currency": pr.currency,
                "price_type": pr.price_type,
                "source_url": pr.source_url or acc.source_url,
                "observed_at": pr.observed_at.isoformat() if pr.observed_at else None,
            })
    return items


def query_food_and_activity_observations(
    db: Session,
    destination: str,
) -> dict:
    """Queries Restaurant rows and generic PriceObservation items (food, guide, ticket, activity)."""
    pat = f"%{destination.strip()}%"
    dest_ids = db.scalars(
        select(Destination.id).where(
            or_(Destination.name_en.ilike(pat), Destination.summary_en.ilike(pat))
        )
    ).all()

    rest_stmt = select(Restaurant)
    if dest_ids:
        rest_stmt = rest_stmt.where(or_(Restaurant.destination_id.in_(dest_ids), Restaurant.name.ilike(pat)))
    else:
        rest_stmt = rest_stmt.where(Restaurant.name.ilike(pat))
    restaurants = db.scalars(rest_stmt.limit(10)).all()

    obs_stmt = select(PriceObservation)
    if dest_ids:
        obs_stmt = obs_stmt.where(
            or_(
                PriceObservation.destination_id.in_(dest_ids),
                PriceObservation.item_label.ilike(pat),
                PriceObservation.destination_id.is_(None),
            )
        )
    else:
        obs_stmt = obs_stmt.where(
            or_(PriceObservation.item_label.ilike(pat), PriceObservation.destination_id.is_(None))
        )
    observations = db.scalars(obs_stmt.order_by(PriceObservation.observed_at.desc()).limit(25)).all()

    return {
        "restaurants": [
            {
                "name": r.name,
                "cuisine": r.cuisine,
                "avg_meal_cost_bdt": r.avg_meal_cost_bdt,
                "source_url": r.source_url,
            }
            for r in restaurants
        ],
        "observations": [
            {
                "id": o.id,
                "entity_type": o.entity_type,
                "item_label": o.item_label,
                "amount": o.amount,
                "currency": o.currency,
                "price_type": o.price_type,
                "source_url": o.source_url,
                "destination_id": o.destination_id,
            }
            for o in observations
        ],
    }
