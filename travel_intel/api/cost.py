"""
Phase 6 Travel Cost Intelligence API Endpoints:
- POST /api/v1/cost/seed          -> Seed idempotent transport & stay baseline corridors
- POST /api/v1/cost/observe       -> Record an auditable PriceObservation row
- GET  /api/v1/cost/transport     -> Query transport corridors & fares
- GET  /api/v1/cost/accommodation -> Query accommodation tiers & nightly pricing
- POST /api/v1/cost/budget        -> Calculate itemized group & per-person trip budget
- GET  /api/v1/cost/fx            -> Convert currencies using live FX API or baseline fallback
"""

from typing import Callable, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from travel_intel.cost.calculator import BudgetRequest, calculate_trip_budget
from travel_intel.cost.currency import convert_currency
from travel_intel.cost.flights import fetch_live_flights
from travel_intel.cost.observations import (
    query_accommodation_options,
    query_transport_options,
    record_price_observation,
)
from travel_intel.cost.seed_corridors import seed_cost_baselines
from travel_intel.schemas import PriceObservationSchema


def create_cost_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/cost", tags=["Travel Cost Intelligence"])

    @router.post("/seed")
    async def seed_baselines(db: Session = Depends(get_db_dep)):
        return seed_cost_baselines(db)

    @router.post("/observe")
    async def observe_price(payload: PriceObservationSchema, db: Session = Depends(get_db_dep)):
        obs = record_price_observation(
            db,
            entity_type=payload.entity_type,
            item_label=payload.item_label,
            amount=payload.amount,
            currency=payload.currency,
            price_type=payload.price_type,
            source_url=payload.source_url,
        )
        return {
            "id": obs.id,
            "entity_type": obs.entity_type,
            "item_label": obs.item_label,
            "amount": obs.amount,
            "currency": obs.currency,
            "price_type": obs.price_type,
            "source_url": obs.source_url,
        }

    @router.get("/transport")
    async def get_transport(
        origin: str = Query(default="Dhaka"),
        destination: str = Query(..., min_length=2),
        mode: Optional[str] = None,
        db: Session = Depends(get_db_dep),
    ):
        opts = query_transport_options(db, origin, destination, mode=mode)
        return {"origin": origin, "destination": destination, "count": len(opts), "options": opts}

    @router.get("/accommodation")
    async def get_accommodation(
        destination: str = Query(..., min_length=2),
        budget_tier: Optional[str] = None,
        db: Session = Depends(get_db_dep),
    ):
        opts = query_accommodation_options(db, destination, budget_tier=budget_tier)
        return {"destination": destination, "count": len(opts), "options": opts}

    @router.post("/budget")
    async def compute_budget(payload: BudgetRequest, db: Session = Depends(get_db_dep)):
        try:
            return calculate_trip_budget(db, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/fx")
    async def fx_convert(
        amount: float = Query(..., gt=0),
        from_currency: str = Query(default="BDT"),
        to_currency: str = Query(default="USD"),
        allow_live_fx: bool = Query(default=True),
    ):
        try:
            return convert_currency(amount, from_currency, to_currency, allow_live_fx=allow_live_fx)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/flights")
    async def live_flights(
        origin: str = Query(default="Dhaka"),
        destination: str = Query(..., min_length=2),
        limit: int = Query(default=6, ge=1, le=20),
        allow_network: bool = Query(default=True),
    ):
        return fetch_live_flights(origin, destination, limit=limit, allow_network=allow_network)

    return router
