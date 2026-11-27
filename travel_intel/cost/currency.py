"""
Currency Conversion Engine (Phase 6):
Supports BDT-centric domestic & international trip budgeting with live open FX API
lookup (when permitted) and transparent reference baseline fallback.
"""

import logging
import time
from datetime import datetime, timezone
from typing import Optional

import httpx

logger = logging.getLogger("travel_intel.cost.currency")

# Reference rates per 1 USD (used only as explicit offline fallback)
_REFERENCE_PER_USD: dict[str, float] = {
    "USD": 1.0,
    "BDT": 120.0,
    "THB": 34.5,
    "MYR": 4.45,
    "SGD": 1.34,
    "JPY": 152.0,
    "IDR": 15800.0,
    "NPR": 135.0,
    "INR": 84.5,
    "EUR": 0.92,
    "GBP": 0.79,
    "AED": 3.67,
}

_FX_CACHE: dict[str, tuple[float, dict[str, float], str]] = {}
_FX_TTL_SEC = 3600.0


def get_fx_table(*, allow_live_fx: bool = False) -> tuple[dict[str, float], str, str]:
    """
    Returns (rates_per_usd, rate_source, as_of_iso).
    Uses free key-less open.er-api.com when allow_live_fx=True; falls back cleanly.
    """
    now_ts = time.time()
    cached = _FX_CACHE.get("USD")
    if cached and (now_ts - cached[0]) < _FX_TTL_SEC and (allow_live_fx or cached[2] == "reference_baseline"):
        return cached[1], cached[2], datetime.fromtimestamp(cached[0], tz=timezone.utc).isoformat()

    if allow_live_fx:
        try:
            resp = httpx.get("https://open.er-api.com/v6/latest/USD", timeout=5.0)
            if resp.status_code == 200:
                data = resp.json()
                rates = data.get("rates")
                if isinstance(rates, dict) and "BDT" in rates:
                    clean = {k.upper(): float(v) for k, v in rates.items() if isinstance(v, (int, float)) and v > 0}
                    _FX_CACHE["USD"] = (now_ts, clean, "live_api:open.er-api.com")
                    return clean, "live_api:open.er-api.com", datetime.now(timezone.utc).isoformat()
        except Exception as exc:
            logger.warning("Live FX lookup fallback to reference rates: %s", exc)

    return dict(_REFERENCE_PER_USD), "reference_baseline", "static_reference"


def convert_currency(
    amount: float,
    from_currency: str,
    to_currency: str,
    *,
    allow_live_fx: bool = False,
) -> dict:
    """Converts amount across currencies and reports rate provenance."""
    fc = (from_currency or "BDT").strip().upper()
    tc = (to_currency or "BDT").strip().upper()
    if fc == tc:
        return {
            "original_amount": round(float(amount), 2),
            "from_currency": fc,
            "to_currency": tc,
            "converted_amount": round(float(amount), 2),
            "exchange_rate": 1.0,
            "rate_source": "identity",
            "as_of": datetime.now(timezone.utc).isoformat(),
        }

    rates, source, as_of = get_fx_table(allow_live_fx=allow_live_fx)
    if fc not in rates or tc not in rates:
        raise ValueError(f"Unsupported currency conversion pair: {fc} -> {tc}")

    usd_amt = float(amount) / rates[fc]
    converted = usd_amt * rates[tc]
    pair_rate = rates[tc] / rates[fc]

    return {
        "original_amount": round(float(amount), 2),
        "from_currency": fc,
        "to_currency": tc,
        "converted_amount": round(converted, 2),
        "exchange_rate": round(pair_rate, 6),
        "rate_source": source,
        "as_of": as_of,
    }
