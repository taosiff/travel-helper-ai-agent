"""
Phase 7 Route, Weather & Itinerary Planning API Endpoints:
- POST /api/v1/plan/itinerary -> Realistic day-by-day route + weather + budget itinerary
- POST /api/v1/plan/compare   -> Side-by-side destination comparison matrix
- GET  /api/v1/plan/weather   -> Open-Meteo 5-day forecast + cached DB observation
- GET  /api/v1/plan/route-leg -> OSRM driving / Haversine terrain leg distance & duration
"""

from typing import Callable, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from travel_intel.db.models import District
from travel_intel.planning.itinerary import (
    CompareRequest,
    ItineraryRequest,
    compare_destinations,
    generate_itinerary,
)
from travel_intel.planning.routing import compute_route_leg
from travel_intel.planning.weather import fetch_destination_weather


def create_planning_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/plan", tags=["Route & Itinerary Planning"])

    @router.post("/itinerary")
    async def build_itinerary(payload: ItineraryRequest, db: Session = Depends(get_db_dep)):
        return generate_itinerary(db, payload)

    @router.post("/compare")
    async def compare(payload: CompareRequest, db: Session = Depends(get_db_dep)):
        return compare_destinations(db, payload)

    @router.get("/weather")
    async def destination_weather(
        location: str = Query(..., min_length=2),
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        allow_live_weather: bool = True,
        db: Session = Depends(get_db_dep),
    ):
        if lat is None or lon is None:
            dist = db.scalar(select(District).where(func.lower(District.name_en) == location.strip().lower()))
            if dist:
                lat = dist.latitude
                lon = dist.longitude
        return fetch_destination_weather(db, location, lat, lon, allow_live_weather=allow_live_weather)

    @router.get("/route-leg")
    async def route_leg(
        lat1: float,
        lon1: float,
        lat2: float,
        lon2: float,
        allow_network: bool = True,
    ):
        return compute_route_leg(lat1, lon1, lat2, lon2, allow_network=allow_network)

    return router
