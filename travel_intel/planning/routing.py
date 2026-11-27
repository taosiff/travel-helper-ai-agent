"""
Phase 7 Spatial Routing & Geographic Stop Clustering:
- Uses OSRM public driving API when allow_network=True
- Falls back cleanly to Haversine * Bangladesh terrain detour factor (1.38x)
- Orders attraction stops via nearest-neighbor spatial clustering to avoid zig-zagging
"""

import logging
import math
from typing import Optional

import httpx

from travel_intel.ops.cache_and_obs import get_response_cache

logger = logging.getLogger("travel_intel.planning.routing")
_OSRM_CIRCUIT_KEY = "osrm:circuit_open"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def compute_route_leg(
    lat1: float,
    lon1: float,
    lat2: float,
    lon2: float,
    *,
    allow_network: bool = False,
    from_label: Optional[str] = None,
    to_label: Optional[str] = None,
) -> dict:
    """Computes road distance & duration between two coordinates."""
    straight_km = round(_haversine_km(lat1, lon1, lat2, lon2), 2)

    if allow_network and straight_km > 0.2:
        cache = get_response_cache()
        leg_key = f"osrm:{lat1:.3f},{lon1:.3f}:{lat2:.3f},{lon2:.3f}"
        cached_leg = cache.get(leg_key)
        if cached_leg is not None:
            return {**cached_leg, "from": from_label, "to": to_label}

        if not cache.get(_OSRM_CIRCUIT_KEY):
            try:
                url = (
                    f"https://router.project-osrm.org/route/v1/driving/"
                    f"{lon1},{lat1};{lon2},{lat2}?overview=false"
                )
                resp = httpx.get(url, timeout=2.5)
                if resp.status_code == 200:
                    data = resp.json()
                    routes = data.get("routes") or []
                    if routes:
                        road_km = round(float(routes[0]["distance"]) / 1000.0, 2)
                        dur_min = max(5, round(float(routes[0]["duration"]) / 60.0))
                        out = {
                            "from": from_label,
                            "to": to_label,
                            "distance_km": road_km,
                            "duration_minutes": dur_min,
                            "routing_source": "osrm_driving",
                        }
                        cache.set(leg_key, out, ttl=3600.0)
                        return out
            except Exception as exc:
                logger.warning("OSRM fallback to terrain estimate (circuit open 120s): %s", exc)
                cache.set(_OSRM_CIRCUIT_KEY, True, ttl=120.0)

    # Terrain-adjusted fallback (explicitly tagged as estimate, never labeled OSRM)
    est_road_km = round(straight_km * 1.38, 2)
    avg_speed_kmh = 32.0  # realistic BD rural/hill road speed
    est_minutes = max(10, round((est_road_km / avg_speed_kmh) * 60.0)) if straight_km > 0.2 else 5

    return {
        "from": from_label,
        "to": to_label,
        "distance_km": est_road_km,
        "duration_minutes": est_minutes,
        "routing_source": "haversine_terrain_estimate",
    }


def cluster_and_order_stops(
    stops: list[dict],
    anchor_lat: Optional[float],
    anchor_lon: Optional[float],
) -> list[dict]:
    """
    Orders attraction dicts containing optional latitude/longitude using nearest-neighbor
    spatial traversal starting from the district/gateway anchor coordinates.
    Stops lacking coordinates are placed cleanly at the end without inventing locations.
    """
    with_coords = [s for s in stops if s.get("latitude") is not None and s.get("longitude") is not None]
    without_coords = [s for s in stops if s.get("latitude") is None or s.get("longitude") is None]

    if not with_coords:
        return list(stops)

    cur_lat = anchor_lat if anchor_lat is not None else with_coords[0]["latitude"]
    cur_lon = anchor_lon if anchor_lon is not None else with_coords[0]["longitude"]

    remaining = list(with_coords)
    ordered: list[dict] = []
    while remaining:
        nearest = min(
            remaining,
            key=lambda s: _haversine_km(cur_lat, cur_lon, s["latitude"], s["longitude"]),
        )
        ordered.append(nearest)
        cur_lat = nearest["latitude"]
        cur_lon = nearest["longitude"]
        remaining.remove(nearest)

    return ordered + without_coords
