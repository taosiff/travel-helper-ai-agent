"""
Live Flight Schedule Intelligence via Aviationstack API (Phase 6 / Extension):
- Maps Bangladesh & international cities/countries cleanly to airport IATA codes
- Fetches live flight schedules & airline status from Aviationstack `/v1/flights`
- Caches responses in bounded TTLCache (600s) to conserve API quota
- Explicitly separates schedule availability from ticket pricing (never invents live airfares)
"""

import logging
from typing import Optional

import httpx

from travel_intel.config import get_settings
from travel_intel.ops.cache_and_obs import get_response_cache

logger = logging.getLogger("travel_intel.cost.flights")

CITY_OR_COUNTRY_TO_IATA: dict[str, str] = {
    # Bangladesh domestic airports
    "dhaka": "DAC",
    "bangladesh": "DAC",
    "dac": "DAC",
    "cox's bazar": "CXB",
    "coxs bazar": "CXB",
    "cxb": "CXB",
    "sylhet": "ZYL",
    "zyl": "ZYL",
    "chattogram": "CGP",
    "chittagong": "CGP",
    "cgp": "CGP",
    "barishal": "BZL",
    "barisal": "BZL",
    "bzl": "BZL",
    "jashore": "JSR",
    "jessore": "JSR",
    "jsr": "JSR",
    "rajshahi": "RJH",
    "rjh": "RJH",
    "saidpur": "SPD",
    "rangpur": "SPD",
    "spd": "SPD",
    # International BD-origin hubs
    "thailand": "BKK",
    "bangkok": "BKK",
    "bkk": "BKK",
    "phuket": "HKT",
    "chiang mai": "CNX",
    "malaysia": "KUL",
    "kuala lumpur": "KUL",
    "kul": "KUL",
    "langkawi": "LGK",
    "penang": "PEN",
    "singapore": "SIN",
    "singapore city": "SIN",
    "sin": "SIN",
    "japan": "NRT",
    "tokyo": "NRT",
    "osaka": "KIX",
    "kyoto": "KIX",
    "indonesia": "DPS",
    "bali": "DPS",
    "denpasar / ubud": "DPS",
    "jakarta": "CGK",
    "nepal": "KTM",
    "kathmandu": "KTM",
    "pokhara": "PKR",
    "india": "CCU",
    "kolkata": "CCU",
    "delhi": "DEL",
    "europe": "CDG",
    "europe (france / schengen)": "CDG",
    "france": "CDG",
    "paris": "CDG",
    "dubai": "DXB",
    "london": "LHR",
}


def resolve_iata(place: str) -> Optional[str]:
    if not place:
        return None
    key = place.strip().lower()
    if key in CITY_OR_COUNTRY_TO_IATA:
        return CITY_OR_COUNTRY_TO_IATA[key]
    for k, code in CITY_OR_COUNTRY_TO_IATA.items():
        if len(k) > 3 and k in key:
            return code
    if len(key) == 3 and key.isalpha():
        return key.upper()
    return None


def fetch_live_flights(
    origin: str,
    destination: str,
    *,
    limit: int = 8,
    allow_network: bool = True,
) -> dict:
    """Queries live Aviationstack flight schedules between resolved IATA airports."""
    dep_iata = resolve_iata(origin)
    arr_iata = resolve_iata(destination)
    if not dep_iata or not arr_iata:
        return {
            "origin": origin,
            "destination": destination,
            "dep_iata": dep_iata,
            "arr_iata": arr_iata,
            "source": "iata_unresolved",
            "flights": [],
            "note": f"Could not resolve airport IATA codes for '{origin}' -> '{destination}'.",
        }

    cache_key = f"avstack:{dep_iata}:{arr_iata}:{limit}"
    cache = get_response_cache()
    cached = cache.get(cache_key)
    if cached is not None:
        return {**cached, "from_cache": True}

    settings = get_settings()
    api_key = settings.effective_aviationstack_key
    if not allow_network or not api_key:
        return {
            "origin": origin,
            "destination": destination,
            "dep_iata": dep_iata,
            "arr_iata": arr_iata,
            "source": "unavailable_no_key_or_offline",
            "flights": [],
            "note": "AVIATIONSTACK_API_KEY missing or offline mode active; using seeded fare baselines instead.",
        }

    try:
        # Aviationstack free tier serves HTTP on api.aviationstack.com
        resp = httpx.get(
            "http://api.aviationstack.com/v1/flights",
            params={
                "access_key": api_key,
                "dep_iata": dep_iata,
                "arr_iata": arr_iata,
                "limit": min(max(limit, 1), 20),
            },
            timeout=settings.http_timeout_sec,
        )
        if resp.status_code != 200:
            return {
                "origin": origin,
                "destination": destination,
                "dep_iata": dep_iata,
                "arr_iata": arr_iata,
                "source": f"aviationstack_http_{resp.status_code}",
                "flights": [],
                "note": "Live Aviationstack endpoint returned non-200 status.",
            }

        payload = resp.json()
        if "error" in payload:
            err_msg = (payload["error"] or {}).get("message") or "Aviationstack API error"
            return {
                "origin": origin,
                "destination": destination,
                "dep_iata": dep_iata,
                "arr_iata": arr_iata,
                "source": "aviationstack_api_error",
                "flights": [],
                "note": str(err_msg)[:200],
            }

        flights = []
        for row in payload.get("data") or []:
            airline = (row.get("airline") or {}).get("name")
            flight_info = row.get("flight") or {}
            dep = row.get("departure") or {}
            arr = row.get("arrival") or {}
            flights.append({
                "airline": airline,
                "flight_iata": flight_info.get("iata") or flight_info.get("number"),
                "flight_status": row.get("flight_status"),
                "departure_airport": dep.get("airport"),
                "departure_iata": dep.get("iata"),
                "departure_scheduled": dep.get("scheduled"),
                "departure_terminal": dep.get("terminal"),
                "arrival_airport": arr.get("airport"),
                "arrival_iata": arr.get("iata"),
                "arrival_scheduled": arr.get("scheduled"),
                "arrival_terminal": arr.get("terminal"),
                "fare_note": "Schedule live from Aviationstack; ticket price not supplied by this API.",
            })

        result = {
            "origin": origin,
            "destination": destination,
            "dep_iata": dep_iata,
            "arr_iata": arr_iata,
            "source": "live_api:aviationstack",
            "from_cache": False,
            "count": len(flights),
            "flights": flights,
            "note": "Live schedule data via Aviationstack; verify live ticket pricing on airline booking portals.",
        }
        cache.set(cache_key, result, ttl=600.0)
        return result
    except Exception as exc:
        logger.warning("Aviationstack lookup failed cleanly: %s", exc)
        return {
            "origin": origin,
            "destination": destination,
            "dep_iata": dep_iata,
            "arr_iata": arr_iata,
            "source": "aviationstack_connection_error",
            "flights": [],
            "note": f"Connection error contacting Aviationstack: {type(exc).__name__}",
        }
