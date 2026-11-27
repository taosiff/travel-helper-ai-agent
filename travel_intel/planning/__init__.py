"""
Phase 7 Route, Weather, Scenic Matching & Itinerary Planning Package.
"""

from travel_intel.planning.itinerary import (
    CompareRequest,
    ItineraryRequest,
    compare_destinations,
    generate_itinerary,
)
from travel_intel.planning.routing import cluster_and_order_stops, compute_route_leg
from travel_intel.planning.weather import fetch_destination_weather

__all__ = [
    "CompareRequest",
    "ItineraryRequest",
    "cluster_and_order_stops",
    "compare_destinations",
    "compute_route_leg",
    "fetch_destination_weather",
    "generate_itinerary",
]
