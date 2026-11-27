"""
Time-Sensitive Visa & Entry Requirements Checker (Phase 8):
Always treats Bangladesh-origin visa rules as time-sensitive, checks staleness (>30 days),
and can run live authoritative checks (Tavily + Wikipedia) when permitted.
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from travel_intel.db.models import Country, VisaInformation
from travel_intel.ingestion.discovery import discover_via_tavily, discover_via_wikipedia_search


def check_bd_origin_visa(
    db: Session,
    country_query: str,
    *,
    allow_live_check: bool = False,
    stale_threshold_days: int = 30,
) -> dict:
    """
    Returns Bangladesh-origin visa requirements + staleness audit + live authoritative references.
    """
    pat = f"%{country_query.strip()}%"
    country = db.scalar(
        select(Country).where(
            Country.iso_code != "BGD",
            or_(Country.name_en.ilike(pat), Country.iso_code.ilike(country_query.strip()[:3])),
        )
    )

    visa = None
    if country:
        visa = db.scalar(
            select(VisaInformation).where(
                VisaInformation.origin_country_code == "BD",
                VisaInformation.destination_country_code == country.iso_code,
            )
        )

    age_days: Optional[int] = None
    is_stale = True
    if visa and visa.last_verified_at:
        lv = visa.last_verified_at
        if lv.tzinfo is None:
            lv = lv.replace(tzinfo=timezone.utc)
        age_days = max(0, (datetime.now(timezone.utc) - lv).days)
        is_stale = age_days > stale_threshold_days

    live_refs: list[dict] = []
    if allow_live_check:
        target_label = country.name_en if country else country_query.strip()
        cands = discover_via_tavily(
            f"Bangladesh passport visa requirements official embassy {target_label}",
            max_results=3,
        )
        cands.extend(discover_via_wikipedia_search(f"Visa requirements for Bangladeshi citizens {target_label}", limit=2))
        for c in cands:
            live_refs.append({
                "title": c.title,
                "url": c.url,
                "source": c.discovery_source,
                "snippet": c.snippet[:220],
            })

    if not country or not visa:
        return {
            "origin_country": "BD",
            "destination_query": country_query,
            "country_registered": bool(country),
            "visa_record_found": False,
            "visa_policy": "unknown",
            "time_sensitive": True,
            "requires_live_embassy_recheck": True,
            "staleness_days": None,
            "warning": (
                f"No stored BD-origin visa record for '{country_query}'. "
                "Verify directly with the destination embassy or VFS Global before booking."
            ),
            "live_reference_sources": live_refs,
        }

    return {
        "origin_country": "BD",
        "destination_country": country.name_en,
        "iso_code": country.iso_code,
        "currency_code": country.currency_code,
        "country_registered": True,
        "visa_record_found": True,
        "visa_policy": visa.visa_policy,
        "fee_usd": visa.fee_usd,
        "processing_days": visa.processing_days,
        "requirements_summary": visa.requirements_summary,
        "official_source_url": visa.official_source_url,
        "last_verified_at": visa.last_verified_at.isoformat() if visa.last_verified_at else None,
        "staleness_days": age_days,
        "is_stale": is_stale,
        "time_sensitive": True,
        "requires_live_embassy_recheck": True,
        "warning": (
            "Visa & entry rules are strictly time-sensitive; confirm current fees, e-Visa eligibility, "
            "and bank solvency requirements on the official embassy portal before travel."
        ),
        "live_reference_sources": live_refs,
    }
