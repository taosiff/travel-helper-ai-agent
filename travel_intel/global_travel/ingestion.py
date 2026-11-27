"""
Unified Global Research Ingestion Pipeline (Phase 8):
Expands any international country in the DB using Phase 3 discovery/extraction
+ Phase 4 Hybrid Geo-RAG indexing into `international_destinations` namespace.
"""

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from travel_intel.db.models import Country, DestinationCategory, District, Division, ExtractedDocument
from travel_intel.ingestion.discovery import discover_via_osm_overpass, discover_via_tavily, discover_via_wikipedia_search
from travel_intel.ingestion.extractor import fetch_and_store_url
from travel_intel.ingestion.pipeline import (
    _extract_with_llm,
    _looks_like_non_tourist,
    _store_osm_document,
    record_evidence_and_verify,
    resolve_or_create_destination,
)
from travel_intel.rag.indexer import index_extracted_documents


def ingest_international_country(
    db: Session,
    country_name: str,
    *,
    max_candidates: int = 8,
    use_llm: bool = True,
    allow_remote_embeddings: bool = True,
) -> dict:
    """Discovers, extracts, verifies, and indexes landmarks for a registered international country."""
    pat = f"%{country_name.strip()}%"
    country = db.scalar(
        select(Country).where(
            Country.iso_code != "BGD",
            or_(Country.name_en.ilike(pat), Country.iso_code.ilike(country_name.strip()[:3])),
        )
    )
    if not country:
        raise ValueError(f"Country '{country_name}' is not registered yet. Call POST /api/v1/global/countries first.")

    # Pick first seeded city/region centroid for OSM discovery if available
    first_div = db.scalar(select(Division).where(Division.country_id == country.id))
    first_city = db.scalar(
        select(District).where(District.division_id == first_div.id)
    ) if first_div else None

    cands = discover_via_wikipedia_search(f"{country.name_en} top tourist attractions landmarks", limit=6)
    cands.extend(discover_via_tavily(f"Top places to visit and travel guide {country.name_en}", max_results=4))
    if first_city and first_city.latitude and first_city.longitude:
        cands.extend(discover_via_osm_overpass(first_city.latitude, first_city.longitude, radius_m=15000, limit=8))

    seen = set()
    deduped = []
    for c in cands:
        u = c.url.rstrip("/")
        if u not in seen:
            seen.add(u)
            deduped.append(c)

    created = 0
    corroborated = 0
    skipped = 0
    items = []

    for cand in deduped[:max_candidates]:
        if cand.discovery_source == "osm_overpass":
            doc = _store_osm_document(db, cand)
            dest, is_new = resolve_or_create_destination(
                db,
                country_id=country.id,
                division_id=first_div.id if first_div else None,
                district_id=first_city.id if first_city else None,
                name_en=cand.title,
                name_bn=None,
                category_slug="heritage_archaeology",
                summary_en=f"Mapped attraction in {first_city.name_en if first_city else country.name_en}.",
                latitude=cand.latitude,
                longitude=cand.longitude,
                scenic_features=[cand.category_hint] if cand.category_hint else [],
                entrance_fee_bdt=None,
            )
            vrec = record_evidence_and_verify(db, dest, doc.id, cand.url, cand.snippet, is_authoritative=True)
            created += int(is_new)
            corroborated += int(not is_new)
            items.append({"name_en": dest.name_en, "status": vrec.status, "url": cand.url})
            continue

        ext = fetch_and_store_url(db, cand.url)
        if ext.blocked_by_robots or ext.error or len(ext.cleaned_text) < 80 or _looks_like_non_tourist(ext.title, ext.cleaned_text):
            skipped += 1
            continue

        doc = db.scalar(select(ExtractedDocument).where(ExtractedDocument.source_url == cand.url))
        parsed = _extract_with_llm(ext.title, country.name_en, ext.cleaned_text) if use_llm else None
        if parsed and not parsed.is_tourist_destination:
            skipped += 1
            continue

        name_en = parsed.name_en if parsed else ext.title.split(" - ")[0].strip()[:150]
        if name_en.lower() == country.name_en.lower():
            skipped += 1
            continue

        dest, is_new = resolve_or_create_destination(
            db,
            country_id=country.id,
            division_id=first_div.id if first_div else None,
            district_id=first_city.id if first_city else None,
            name_en=name_en,
            name_bn=None,
            category_slug=parsed.category_slug if parsed else "heritage_archaeology",
            summary_en=parsed.summary_en if parsed else ext.cleaned_text[:320],
            latitude=cand.latitude if cand.latitude is not None else ext.latitude,
            longitude=cand.longitude if cand.longitude is not None else ext.longitude,
            scenic_features=parsed.scenic_features if parsed else [],
            entrance_fee_bdt=None,
        )
        is_auth = "wikipedia.org" in cand.domain
        excerpt = (parsed.evidence_excerpt if parsed and parsed.evidence_excerpt else ext.cleaned_text[:260])
        vrec = record_evidence_and_verify(db, dest, doc.id if doc else None, cand.url, excerpt, is_authoritative=is_auth)
        created += int(is_new)
        corroborated += int(not is_new)
        items.append({"name_en": dest.name_en, "status": vrec.status, "url": cand.url})

    db.commit()
    rag_stats = index_extracted_documents(db, allow_remote_embeddings=allow_remote_embeddings)
    return {
        "country": country.name_en,
        "destinations_created": created,
        "destinations_corroborated": corroborated,
        "skipped": skipped,
        "rag_indexed": rag_stats,
        "items": items,
    }
