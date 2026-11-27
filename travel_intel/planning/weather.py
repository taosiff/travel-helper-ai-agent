"""
Phase 7 Open-Meteo Weather Intelligence & WeatherObservation Persistence:
- Uses key-less Open-Meteo forecast API when allow_live_weather=True
- Decodes WMO weather codes into practical travel & trail safety advisories
- Never fabricates weather data when offline
"""

import logging
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from travel_intel.db.models import WeatherObservation

logger = logging.getLogger("travel_intel.planning.weather")

_WMO_LABELS = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Foggy / mist",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    80: "Rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
}


def _build_advisory(precip_prob: Optional[float], temp_max: Optional[float], wmo_code: Optional[int]) -> str:
    notes = []
    if precip_prob is not None and precip_prob >= 60:
        notes.append("High rain chance (>=60%): pack rain gear; hill/waterfall trails may be slippery.")
    elif precip_prob is not None and precip_prob >= 30:
        notes.append("Moderate rain chance: carry light rain protection.")
    if temp_max is not None and temp_max >= 34:
        notes.append("Hot daytime conditions (>=34C): carry electrolytes and start hikes early.")
    if wmo_code in (45, 48):
        notes.append("Morning fog possible: verify highway/ferry visibility.")
    if not notes:
        notes.append("Favorable outdoor conditions forecast; verify morning updates on departure day.")
    return " ".join(notes)


def fetch_destination_weather(
    db: Session,
    location_name: str,
    lat: Optional[float],
    lon: Optional[float],
    *,
    destination_id: Optional[int] = None,
    allow_live_weather: bool = True,
) -> dict:
    """Fetches Open-Meteo 5-day forecast or falls back to latest cached WeatherObservation."""
    if allow_live_weather and lat is not None and lon is not None:
        try:
            resp = httpx.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": round(lat, 4),
                    "longitude": round(lon, 4),
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weathercode",
                    "forecast_days": 5,
                    "timezone": "Asia/Dhaka",
                },
                timeout=6.0,
            )
            if resp.status_code == 200:
                daily = resp.json().get("daily") or {}
                dates = daily.get("time") or []
                tmax_l = daily.get("temperature_2m_max") or []
                tmin_l = daily.get("temperature_2m_min") or []
                precip_l = daily.get("precipitation_probability_max") or []
                code_l = daily.get("weathercode") or []

                forecast_days = []
                for idx, dt in enumerate(dates):
                    wcode = code_l[idx] if idx < len(code_l) else None
                    forecast_days.append({
                        "date": dt,
                        "temp_max_c": tmax_l[idx] if idx < len(tmax_l) else None,
                        "temp_min_c": tmin_l[idx] if idx < len(tmin_l) else None,
                        "precip_probability_pct": precip_l[idx] if idx < len(precip_l) else None,
                        "condition": _WMO_LABELS.get(wcode, f"WMO code {wcode}") if wcode is not None else "Unknown",
                    })

                d0_tmax = tmax_l[0] if tmax_l else None
                d0_precip = precip_l[0] if precip_l else None
                d0_code = code_l[0] if code_l else None
                cond_str = _WMO_LABELS.get(d0_code, "Mixed") if d0_code is not None else "Mixed"

                obs = WeatherObservation(
                    location_name=location_name,
                    destination_id=destination_id,
                    observation_type="forecast",
                    temperature_c=d0_tmax,
                    precip_probability_pct=d0_precip,
                    condition=cond_str,
                    raw_payload={"daily": forecast_days},
                )
                db.add(obs)
                db.commit()

                return {
                    "location": location_name,
                    "source": "live_api:open-meteo.com",
                    "condition_summary": cond_str,
                    "day1_temp_max_c": d0_tmax,
                    "day1_precip_probability_pct": d0_precip,
                    "advisory": _build_advisory(d0_precip, d0_tmax, d0_code),
                    "forecast_days": forecast_days,
                }
        except Exception as exc:
            logger.warning("Open-Meteo lookup failed cleanly: %s", exc)

    # Check latest cached WeatherObservation in DB before reporting unavailable
    cached = db.scalar(
        select(WeatherObservation)
        .where(WeatherObservation.location_name.ilike(f"%{location_name.strip()}%"))
        .order_by(WeatherObservation.observed_at.desc())
    )
    if cached:
        return {
            "location": cached.location_name,
            "source": "cached_db_observation",
            "condition_summary": cached.condition,
            "day1_temp_max_c": cached.temperature_c,
            "day1_precip_probability_pct": cached.precip_probability_pct,
            "advisory": _build_advisory(cached.precip_probability_pct, cached.temperature_c, None),
            "forecast_days": (cached.raw_payload or {}).get("daily", []),
        }

    return {
        "location": location_name,
        "source": "unavailable_offline",
        "condition_summary": "Live forecast not fetched",
        "day1_temp_max_c": None,
        "day1_precip_probability_pct": None,
        "advisory": "Check live weather forecast before finalizing outdoor hikes, hills, or boat trips.",
        "forecast_days": [],
    }
