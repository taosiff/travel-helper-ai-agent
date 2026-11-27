"""
Booking.com Live Hotel Suggestions & Cost Agent (Travel Helper):
- Queries local verified/observed accommodation tables + live Booking.com hotel listings
  via Tavily domain search (`booking.com`) and deep-linked Booking.com search URLs.
- Strictly separates observed Booking.com prices (`recently_observed`) from local baseline estimates
  and never fabricates live nightly quotes when a snippet omits a price.
"""

import logging
import math
import re
from typing import Optional
from urllib.parse import quote_plus

from sqlalchemy.orm import Session

from travel_intel.config import get_settings
from travel_intel.cost.currency import convert_currency
from travel_intel.cost.observations import extract_price_mentions, query_accommodation_options
from travel_intel.ingestion.discovery import discover_via_tavily
from travel_intel.ops.cache_and_obs import get_response_cache

logger = logging.getLogger("travel_intel.cost.hotels")

BOOKING_DOMAINS: list[str] = ["booking.com"]

_RATING_RE = re.compile(r"\b([6-9]\.\d|10(?:\.0)?)\s*(?:/\s*10|\b)", re.IGNORECASE)


def build_booking_search_url(
    destination: str,
    *,
    travelers_count: int = 2,
    rooms_needed: int = 1,
) -> str:
    """Returns an official Booking.com search URL pre-filled with destination, guests & rooms."""
    q = quote_plus(destination.strip())
    return (
        f"https://www.booking.com/searchresults.html"
        f"?ss={q}&group_adults={max(1, travelers_count)}&no_rooms={max(1, rooms_needed)}"
    )


def _clean_hotel_title(raw_title: str, destination: str) -> str:
    txt = (raw_title or "").strip()
    for sep in (" | ", " - Booking.com", ", ", " — "):
        if sep in txt:
            txt = txt.split(sep)[0].strip()
    txt = re.sub(r"\bBooking\.com\b", "", txt, flags=re.IGNORECASE).strip(" :-|")
    if len(txt) < 3:
        return f"{destination} Stay (Booking.com)"
    return txt[:85]


def _extract_booking_price(snippet: str) -> tuple[Optional[float], Optional[str], Optional[float]]:
    """Extracts an observed nightly rate from Booking.com text and returns (amount, currency, bdt_equiv)."""
    mentions = extract_price_mentions(snippet or "")
    if not mentions:
        return None, None, None
    # Prefer realistic hotel nightly rate (>= 500 BDT or >= $12)
    for m in mentions:
        amt = float(m["amount"])
        curr = m["currency"].upper()
        if curr == "BDT" and 500.0 <= amt <= 200000.0:
            return amt, "BDT", round(amt, 2)
        if curr == "USD" and 10.0 <= amt <= 3000.0:
            conv = convert_currency(amt, "USD", "BDT", allow_live_fx=False)["converted_amount"]
            return amt, "USD", round(conv, 2)
    return None, None, None


def search_booking_hotels_live(
    db: Session,
    destination: str,
    *,
    travelers_count: int = 2,
    duration_days: int = 3,
    travel_style: str = "standard",
    allow_network: bool = True,
) -> dict:
    """Fetches local stay baselines + live Booking.com hotel suggestions and observed prices."""
    dest_clean = destination.strip()
    nights = max(duration_days - 1, 1)
    rooms_needed = max(1, math.ceil(travelers_count / 2))
    portal_url = build_booking_search_url(
        dest_clean,
        travelers_count=travelers_count,
        rooms_needed=rooms_needed,
    )

    db_stays = query_accommodation_options(db, dest_clean, budget_tier=travel_style)
    if not db_stays:
        db_stays = query_accommodation_options(db, dest_clean, budget_tier=None)

    settings = get_settings()
    cache = get_response_cache()
    cache_key = f"booking_hotels:{dest_clean.lower()}:{travel_style.lower()}"
    booking_hotels: list[dict] = []

    cached = cache.get(cache_key)
    if cached is not None:
        booking_hotels = cached
    elif allow_network and settings.has_tavily:
        try:
            q = f"{dest_clean} hotels price per night reviews"
            res = discover_via_tavily(q, max_results=6, include_domains=BOOKING_DOMAINS)
            seen_urls: set[str] = set()
            for r in res:
                u = (r.get("url") if isinstance(r, dict) else getattr(r, "url", "") or "").strip()
                if not u or "booking.com" not in u.lower() or u in seen_urls:
                    continue
                seen_urls.add(u)
                raw_snippet = r.get("snippet") if isinstance(r, dict) else getattr(r, "snippet", "")
                raw_title = r.get("title") if isinstance(r, dict) else getattr(r, "title", "")
                snippet = " ".join((raw_snippet or "").split())
                title = _clean_hotel_title(raw_title or "", dest_clean)
                rating_m = _RATING_RE.search(snippet)
                amt, curr, bdt_amt = _extract_booking_price(snippet)
                booking_hotels.append({
                    "name": title,
                    "url": u,
                    "rating": rating_m.group(1) if rating_m else None,
                    "observed_price": amt,
                    "currency": curr,
                    "price_bdt_approx": bdt_amt,
                    "price_type": "recently_observed" if amt is not None else "check_live_portal",
                    "snippet": snippet[:190],
                })
            if booking_hotels:
                cache.set(cache_key, booking_hotels, ttl=1800)
        except Exception as exc:
            logger.warning("Booking.com live search skipped: %s", exc)

    return {
        "destination": dest_clean,
        "nights": nights,
        "rooms_needed": rooms_needed,
        "travel_style": travel_style,
        "booking_portal_url": portal_url,
        "db_stays": db_stays[:5],
        "booking_hotels": booking_hotels[:6],
    }
