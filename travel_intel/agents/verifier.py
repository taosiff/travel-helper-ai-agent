"""
Verification Agent (Section 2.8):
Audits findings before consolidation so uncertain claims are NEVER promoted to verified facts.
Checks:
- Evidence record existence & multi-source corroboration
- Geographic district coordinate plausibility (Haversine distance vs district centroid)
- Freshness of verification timestamp (180-day threshold)
- Time-sensitive warnings for entrance fees, fares, and international visas
"""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from travel_intel.agents.schemas import (
    ResearchFinding,
    VerificationAuditItem,
    VerificationReport,
)
from travel_intel.db.models import Destination, District, EvidenceRecord
from travel_intel.geo.queries import _haversine_km


def run_verification_agent(
    db: Session,
    findings: list[ResearchFinding],
    *,
    scope: str = "bangladesh",
) -> tuple[list[ResearchFinding], VerificationReport]:
    """
    Audits and calibrates status/confidence on every finding.
    Never upgrades an evidence-less claim to 'verified'.
    """
    audited_items: list[VerificationAuditItem] = []
    verified_cnt = 0
    partial_cnt = 0
    unverified_cnt = 0
    warnings: set[str] = set()

    if scope in ("international", "mixed"):
        warnings.add(
            "Visa & entry regulations are strictly time-sensitive; verify on official embassy or government portals before travel."
        )

    now = datetime.now(timezone.utc)

    # Batch-load DB EvidenceRecord, Destination, and District rows (avoids 3*N remote round-trips)
    dest_ids = [f.destination_id for f in findings if f.destination_id is not None]
    ev_by_dest: dict[int, list[EvidenceRecord]] = {}
    dest_by_id: dict[int, Destination] = {}
    if dest_ids:
        for e in db.scalars(select(EvidenceRecord).where(EvidenceRecord.destination_id.in_(dest_ids))).all():
            ev_by_dest.setdefault(e.destination_id, []).append(e)
        for d in db.scalars(select(Destination).where(Destination.id.in_(dest_ids))).all():
            dest_by_id[d.id] = d

    dist_names_lower = {f.district.strip().lower() for f in findings if f.district}
    dist_by_lower: dict[str, District] = {}
    if dist_names_lower:
        for dr in db.scalars(select(District)).all():
            if dr.name_en.lower() in dist_names_lower:
                dist_by_lower[dr.name_en.lower()] = dr

    for f in findings:
        passed: list[str] = []
        failed: list[str] = []
        geo_ok = None
        is_fresh = True
        ev_urls = list(f.evidence_urls)

        # 1. Cross-check database EvidenceRecord rows if destination_id exists
        if f.destination_id is not None:
            for e in ev_by_dest.get(f.destination_id, []):
                if e.source_url and e.source_url not in ev_urls:
                    ev_urls.append(e.source_url)
            dest = dest_by_id.get(f.destination_id)
            if dest and dest.last_verified_at:
                last_v = dest.last_verified_at
                if last_v.tzinfo is None:
                    last_v = last_v.replace(tzinfo=timezone.utc)
                age_days = (now - last_v).days
                if age_days > 180:
                    is_fresh = False
                    failed.append(f"stale_verification_{age_days}d")
                else:
                    passed.append("recent_verification")

        # 2. Evidence existence & corroboration check
        if len(ev_urls) >= 2:
            passed.append("multi_source_corroboration")
        elif len(ev_urls) == 1:
            passed.append("single_source_evidence")
        else:
            failed.append("no_source_evidence")

        # 3. Coordinate plausibility vs claimed district centroid
        if f.district and f.latitude is not None and f.longitude is not None:
            dist_row = dist_by_lower.get(f.district.strip().lower())
            if dist_row and dist_row.latitude is not None and dist_row.longitude is not None:
                km = _haversine_km(f.latitude, f.longitude, dist_row.latitude, dist_row.longitude)
                if km <= 95.0:
                    geo_ok = True
                    passed.append("district_coordinate_plausible")
                else:
                    geo_ok = False
                    failed.append(f"coordinate_outlier_{km}km")

        # 4. Calibrate final status — NEVER invent a verified status
        orig_status = f.discovery_status
        has_auth = any(
            ("wikipedia.org" in u or "openstreetmap.org" in u or ".gov.bd" in u) for u in ev_urls
        )

        if len(ev_urls) == 0 or (geo_ok is False):
            calibrated = "awaiting_verification" if orig_status == "verified" else orig_status
            f.confidence = min(f.confidence, 0.35)
            f.data_status = "unknown"
        elif len(ev_urls) >= 2 or (has_auth and geo_ok is not False and is_fresh):
            calibrated = "verified" if len(ev_urls) >= 2 else "partially_verified"
            if calibrated == "verified":
                f.data_status = "confirmed"
        else:
            calibrated = "partially_verified" if len(ev_urls) >= 1 else "discovered"

        if not is_fresh and calibrated == "verified":
            calibrated = "outdated"
            warnings.add(f"Verification record for '{f.name_en}' is older than 180 days.")

        f.discovery_status = calibrated  # type: ignore[assignment]
        f.evidence_urls = ev_urls

        if calibrated == "verified":
            verified_cnt += 1
        elif calibrated == "partially_verified":
            partial_cnt += 1
        else:
            unverified_cnt += 1

        if f.entrance_fee_status in ("estimated", "unknown"):
            warnings.add("Local entrance fees or boat/guide fares may vary seasonally; confirm on-site.")

        audited_items.append(
            VerificationAuditItem(
                name_en=f.name_en,
                original_status=orig_status,
                verified_status=calibrated,
                confidence=round(float(f.confidence), 3),
                checks_passed=passed,
                checks_failed=failed,
                evidence_count=len(ev_urls),
                evidence_urls=ev_urls,
                geo_consistent=geo_ok,
                is_fresh=is_fresh,
                notes="Promoted only with source evidence." if not failed else f"Flags: {', '.join(failed)}",
            )
        )

    report = VerificationReport(
        total_audited=len(findings),
        verified_count=verified_cnt,
        partially_verified_count=partial_cnt,
        unverified_or_rejected_count=unverified_cnt,
        time_sensitive_warnings=sorted(warnings),
        items=audited_items,
    )
    return findings, report
