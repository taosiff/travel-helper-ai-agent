"""
Phase 5 Specialized Research & Inspection Agents:
- Bangladesh Research Agent (Section 2.3)
- Global Research Agent (Section 2.4)
- Hidden Destination Discovery Agent (Section 2.5)
- Travel Blog Research Agent (Section 2.6)
- Website Inspection & Extraction Agent (Section 2.7)
"""

import difflib
import logging
from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from travel_intel.agents.schemas import (
    BlogReport,
    ResearchFinding,
    WebsiteInspectionReport,
)
from travel_intel.db.models import (
    Country,
    Destination,
    DestinationCategory,
    DestinationSeason,
    District,
    Division,
    EvidenceRecord,
    ExtractedDocument,
    TravelBlog,
    Union,
    Upazila,
    VisaInformation,
)
from travel_intel.ingestion.discovery import (
    discover_via_osm_overpass,
    discover_via_tavily,
    discover_via_wikipedia_search,
)
from travel_intel.ingestion.extractor import fetch_and_store_url
from travel_intel.ingestion.pipeline import ingest_bangladesh_district
from travel_intel.rag.indexer import index_extracted_documents
from travel_intel.rag.retriever import hybrid_retrieve
from travel_intel.schemas import TravelIntentSchema

logger = logging.getLogger("travel_intel.agents.researchers")

_MAINSTREAM_BD_SLUGS = {"coxs-bazar", "sajek-valley", "sajek", "sylhet-town", "bandarban-town"}


def _destination_to_finding(db: Session, dest: Destination) -> ResearchFinding:
    country = db.scalar(select(Country).where(Country.id == dest.country_id))
    div = db.scalar(select(Division).where(Division.id == dest.division_id)) if dest.division_id else None
    dist = db.scalar(select(District).where(District.id == dest.district_id)) if dest.district_id else None
    upa = db.scalar(select(Upazila).where(Upazila.id == dest.upazila_id)) if dest.upazila_id else None
    uni = db.scalar(select(Union).where(Union.id == dest.union_id)) if dest.union_id else None
    cat = db.scalar(select(DestinationCategory).where(DestinationCategory.id == dest.category_id)) if dest.category_id else None

    seasons = db.scalars(
        select(DestinationSeason).where(DestinationSeason.destination_id == dest.id)
    ).all()
    best_season = ", ".join(f"{s.season_name} ({s.months_range})" for s in seasons) if seasons else None

    ev_rows = db.scalars(
        select(EvidenceRecord).where(EvidenceRecord.destination_id == dest.id)
    ).all()
    ev_urls = list(dict.fromkeys(e.source_url for e in ev_rows if e.source_url))

    unknowns: list[str] = []
    if dest.entrance_fee_bdt is None and dest.entrance_fee_status == "unknown":
        unknowns.append("entrance_fee_bdt")
    if dest.recommended_duration_hours is None:
        unknowns.append("recommended_duration_hours")
    if dest.latitude is None or dest.longitude is None:
        unknowns.append("coordinates")
    if not best_season:
        unknowns.append("best_season")
    if not dest.safety_notes:
        unknowns.append("safety_notes")

    data_status = (
        "confirmed"
        if dest.discovery_status == "verified" and len(ev_urls) >= 2
        else ("estimated" if ev_urls else "unknown")
    )

    return ResearchFinding(
        destination_id=dest.id,
        name_en=dest.name_en,
        name_bn=dest.name_bn,
        country=country.name_en if country else "Bangladesh",
        division=div.name_en if div else None,
        district=dist.name_en if dist else None,
        upazila=upa.name_en if upa else None,
        union_name=uni.name_en if uni else None,
        latitude=dest.latitude,
        longitude=dest.longitude,
        category=cat.slug if cat else None,
        summary=dest.summary_en or f"Destination in {dist.name_en if dist else 'Bangladesh'}.",
        scenic_features=list(dest.scenic_features or []),
        best_season=best_season,
        recommended_duration_hours=dest.recommended_duration_hours,
        entrance_fee_bdt=dest.entrance_fee_bdt,
        entrance_fee_status=dest.entrance_fee_status,
        accessibility_notes=dest.accessibility_notes,
        safety_notes=dest.safety_notes,
        local_restrictions=dest.local_restrictions,
        is_hidden_gem=dest.is_hidden_gem,
        discovery_status=dest.discovery_status,
        confidence=round(float(dest.confidence_score), 3),
        evidence_urls=ev_urls,
        data_status=data_status,
        unknown_fields=unknowns,
    )


_LANDMARK_TO_DISTRICT: dict[str, str] = {
    "sundarbans": "Khulna",
    "sundarban": "Khulna",
    "sajek": "Rangamati",
    "sreemangal": "Moulvibazar",
    "srimangal": "Moulvibazar",
    "tanguar haor": "Sunamganj",
    "tanguar": "Sunamganj",
    "kuakata": "Patuakhali",
    "saint martin": "Cox's Bazar",
    "jaflong": "Sylhet",
    "ratargul": "Sylhet",
    "bichanakandi": "Sylhet",
    "birishiri": "Netrokona",
    "nikli": "Kishoreganj",
    "paharpur": "Naogaon",
    "mahasthangarh": "Bogura",
    "sonargaon": "Narayanganj",
    "sitakunda": "Chattogram",
    "patenga": "Chattogram",
    "foy's lake": "Chattogram",
    "foys lake": "Chattogram",
    # Common spelling variants & typos for Bangladesh districts
    "chittagong": "Chattogram",
    "chittagaon": "Chattogram",
    "chittagonj": "Chattogram",
    "ctg": "Chattogram",
    "comilla": "Cumilla",
    "bogra": "Bogura",
    "barisal": "Barishal",
    "jessore": "Jashore",
    "coxs bazar": "Cox's Bazar",
    "cox bazar": "Cox's Bazar",
}


def _resolve_target_district(db: Session, destination: Optional[str], query: str) -> Optional[District]:
    candidates = [destination, query] if destination else [query]
    all_bd_dists = db.scalars(select(District)).all()
    by_lower = {d.name_en.lower(): d for d in all_bd_dists}

    for cand in candidates:
        if not cand:
            continue
        cl = cand.strip().lower()
        if cl in by_lower:
            return by_lower[cl]
        if cl in _LANDMARK_TO_DISTRICT:
            mapped = _LANDMARK_TO_DISTRICT[cl].lower()
            if mapped in by_lower:
                return by_lower[mapped]

    q_lower = f"{destination or ''} {query}".lower()
    for lm, dname in _LANDMARK_TO_DISTRICT.items():
        if lm in q_lower and dname.lower() in by_lower:
            return by_lower[dname.lower()]
    for d in all_bd_dists:
        if d.name_en.lower() in q_lower:
            return d

    # Fuzzy match for minor typos (e.g., "chittagaon" -> "chittagong" -> "Chattogram")
    all_keys = list(by_lower.keys()) + list(_LANDMARK_TO_DISTRICT.keys())
    for word in (destination or "").lower().split() + query.lower().split():
        if len(word) < 4:
            continue
        matches = difflib.get_close_matches(word, all_keys, n=1, cutoff=0.78)
        if matches:
            m = matches[0]
            if m in by_lower:
                return by_lower[m]
            mapped = _LANDMARK_TO_DISTRICT.get(m, "").lower()
            if mapped in by_lower:
                return by_lower[mapped]
    return None


def run_bangladesh_research(
    db: Session,
    query: str,
    intent: TravelIntentSchema,
    *,
    auto_research: bool = False,
    allow_remote_embeddings: bool = True,
    limit: int = 6,
) -> tuple[list[ResearchFinding], list[dict]]:
    """
    Bangladesh Research Agent (Section 2.3):
    Combines structured DB hierarchy records + Hybrid Geo-RAG retrieval + optional
    self-healing Phase 3 district ingestion when coverage is missing.
    Returns (findings, raw_rag_citations).
    
    NEW BEHAVIOR: Automatically triggers online discovery and web scraping when no data exists.
    """
    target_dist = _resolve_target_district(db, intent.destination, query)
    dist_name = target_dist.name_en if target_dist else None

    # ENHANCED: Always trigger auto-research when target district is identified but has no data
    if target_dist is not None:
        existing_count = db.scalar(
            select(func.count(Destination.id)).where(Destination.district_id == target_dist.id)
        ) or 0
        # Trigger discovery if less than 3 destinations OR auto_research is explicitly enabled
        if existing_count < 3 or auto_research:
            try:
                logger.info("No sufficient data for %s (found %d destinations). Triggering online discovery...", 
                           target_dist.name_en, existing_count)
                ingest_bangladesh_district(db, district_name=target_dist.name_en, max_candidates=20, use_llm=True)  # Increased to 20
                index_extracted_documents(db, allow_remote_embeddings=allow_remote_embeddings)
                logger.info("Successfully ingested and indexed new data for %s", target_dist.name_en)
            except Exception as exc:
                logger.warning("Auto-research for %s skipped after error: %s", target_dist.name_en, exc)

    bd = db.scalar(select(Country).where(Country.iso_code == "BGD"))
    stmt = select(Destination)
    if bd:
        stmt = stmt.where(Destination.country_id == bd.id)
    if target_dist:
        stmt = stmt.where(Destination.district_id == target_dist.id)
    elif intent.destination:
        pat = f"%{intent.destination.strip()}%"
        stmt = stmt.where(or_(Destination.name_en.ilike(pat), Destination.summary_en.ilike(pat)))

    stmt = stmt.order_by(Destination.confidence_score.desc(), Destination.id.desc()).limit(limit)
    dest_rows = db.scalars(stmt).all()
    findings = [_destination_to_finding(db, d) for d in dest_rows]

    # Enrich & corroborate via Hybrid Geo-RAG (scoped strictly to target district when resolved)
    rag_res = hybrid_retrieve(
        db,
        query=query,
        district=dist_name,
        lat=target_dist.latitude if target_dist else None,
        lon=target_dist.longitude if target_dist else None,
        top_k=limit,
        allow_remote_embeddings=allow_remote_embeddings,
    )
    # Prevent returning unrelated district chunks when user asked for a specific unindexed place
    filtered_chunks = rag_res.results
    if intent.destination and not target_dist:
        dl = intent.destination.strip().lower()
        filtered_chunks = [
            r for r in rag_res.results
            if dl in (r.content or "").lower() or dl in (r.source_title or "").lower() or dl in (r.district or "").lower()
        ]

    citations = [
        {
            "source_title": r.source_title or r.source_domain,
            "source_url": r.source_url,
            "district": r.district,
            "division": r.division,
            "confidence": r.confidence,
            "freshness_status": r.freshness_status,
            "rrf_score": r.rrf_score,
            "snippet": r.content[:240],
        }
        for r in filtered_chunks
    ]

    # Ensure destinations surfaced primarily by RAG chunks are also included cleanly
    seen_dest_ids = {f.destination_id for f in findings if f.destination_id}
    for r in filtered_chunks:
        if r.destination_id and r.destination_id not in seen_dest_ids and len(findings) < limit:
            dest_obj = db.scalar(select(Destination).where(Destination.id == r.destination_id))
            if dest_obj:
                findings.append(_destination_to_finding(db, dest_obj))
                seen_dest_ids.add(dest_obj.id)

    # Fast Tavily + Wikipedia live fallback if specific BD place still has 0 findings when auto_research=True
    if auto_research and not findings and intent.destination:
        live_cands = discover_via_tavily(f"Best places to visit in {intent.destination} Bangladesh travel guide", max_results=3)
        live_cands.extend(discover_via_wikipedia_search(f"{intent.destination} Bangladesh tourist attractions", limit=3))
        for c in live_cands[:4]:
            citations.append({
                "source_title": c.title,
                "source_url": c.url,
                "district": dist_name,
                "confidence": 0.6 if "wikipedia.org" in c.domain else 0.45,
                "freshness_status": "fresh",
                "snippet": c.snippet[:240],
            })
            findings.append(
                ResearchFinding(
                    name_en=c.title[:150],
                    country="Bangladesh",
                    district=dist_name,
                    summary=c.snippet or f"Live travel guide reference for {intent.destination}.",
                    discovery_status="partially_verified" if "wikipedia.org" in c.domain else "awaiting_verification",
                    confidence=0.6 if "wikipedia.org" in c.domain else 0.45,
                    evidence_urls=[c.url],
                    data_status="estimated",
                    unknown_fields=["entrance_fee_bdt", "coordinates"],
                )
            )

    return findings, citations


def run_global_research(
    db: Session,
    query: str,
    intent: TravelIntentSchema,
    *,
    allow_network: bool = False,
    allow_remote_embeddings: bool = True,
    limit: int = 5,
) -> tuple[list[ResearchFinding], list[dict]]:
    """
    Global Research Agent (Section 2.4):
    Uses the same unified Destination/Country schema for BD-origin international travel,
    always flagging visa & entry policies as time-sensitive.
    """
    target = (intent.destination or "").split("/")[0].strip()
    findings: list[ResearchFinding] = []
    citations: list[dict] = []

    country = None
    if target:
        country = db.scalar(
            select(Country).where(
                Country.iso_code != "BGD",
                or_(Country.name_en.ilike(f"%{target}%"), Country.iso_code.ilike(target[:3])),
            )
        )

    visa_meta = None
    if country:
        visa = db.scalar(
            select(VisaInformation).where(
                VisaInformation.origin_country_code == "BD",
                VisaInformation.destination_country_code == country.iso_code,
            )
        )
        if visa:
            visa_meta = {
                "origin": "BD",
                "destination_country": country.name_en,
                "currency": country.currency_code,
                "visa_policy": visa.visa_policy,
                "fee_usd": visa.fee_usd,
                "processing_days": visa.processing_days,
                "requirements_summary": visa.requirements_summary,
                "official_source_url": visa.official_source_url,
                "visa_time_sensitive": True,
            }
        dests = db.scalars(
            select(Destination)
            .where(Destination.country_id == country.id)
            .order_by(Destination.confidence_score.desc())
            .limit(limit)
        ).all()
        for d in dests:
            f = _destination_to_finding(db, d)
            f.global_meta = visa_meta or {"currency": country.currency_code, "visa_time_sensitive": True}
            findings.append(f)

    rag_res = hybrid_retrieve(
        db,
        query=query,
        namespace="international_destinations",
        top_k=limit,
        allow_remote_embeddings=allow_remote_embeddings,
    )
    for r in rag_res.results:
        citations.append({
            "source_title": r.source_title or r.source_domain,
            "source_url": r.source_url,
            "country": r.country,
            "confidence": r.confidence,
            "freshness_status": r.freshness_status,
            "rrf_score": r.rrf_score,
            "snippet": r.content[:240],
        })

    if not findings and allow_network and target:
        cands = discover_via_tavily(f"Bangladesh passport visa requirements and travel guide {target}", max_results=3)
        cands.extend(discover_via_wikipedia_search(f"{target} tourism", limit=3))
        for c in cands[:limit]:
            citations.append({
                "source_title": c.title,
                "source_url": c.url,
                "country": target,
                "confidence": 0.6 if "wikipedia.org" in c.domain else 0.45,
                "freshness_status": "fresh",
                "snippet": c.snippet[:240],
            })
            findings.append(
                ResearchFinding(
                    name_en=c.title[:150],
                    country=country.name_en if country else target,
                    summary=c.snippet or f"International travel reference for {target}.",
                    discovery_status="partially_verified" if "wikipedia.org" in c.domain else "awaiting_verification",
                    confidence=0.6 if "wikipedia.org" in c.domain else 0.45,
                    evidence_urls=[c.url],
                    data_status="estimated",
                    unknown_fields=["exact_visa_fee", "current_flight_fare", "local_entry_updates"],
                    global_meta={
                        "visa_policy": "time_sensitive_verify_with_embassy",
                        "visa_time_sensitive": True,
                        "currency": country.currency_code if country else "unknown",
                    },
                )
            )

    return findings, citations


def run_hidden_discovery(
    db: Session,
    query: str,
    intent: TravelIntentSchema,
    *,
    allow_network: bool = False,
    limit: int = 6,
) -> list[ResearchFinding]:
    """
    Hidden Destination Discovery Agent (Section 2.5):
    Surfaces lesser-known BD spots outside top mainstream hubs and enforces strict
    discovery_status workflow (never auto-marks blog/OSM mentions as verified).
    """
    target_dist = _resolve_target_district(db, intent.destination, query)
    stmt = select(Destination).where(
        or_(
            Destination.is_hidden_gem.is_(True),
            Destination.discovery_status.in_(["discovered", "awaiting_verification", "partially_verified"]),
        )
    )
    if target_dist:
        stmt = stmt.where(Destination.district_id == target_dist.id)

    rows = db.scalars(stmt.order_by(Destination.confidence_score.desc(), Destination.id.desc()).limit(limit + 4)).all()
    hidden_findings: list[ResearchFinding] = []
    for d in rows:
        if any(m in d.slug for m in _MAINSTREAM_BD_SLUGS):
            continue
        hidden_findings.append(_destination_to_finding(db, d))
        if len(hidden_findings) >= limit:
            break

    if allow_network and target_dist and target_dist.latitude and target_dist.longitude and len(hidden_findings) < limit:
        live_cands = discover_via_osm_overpass(target_dist.latitude, target_dist.longitude, radius_m=28000, limit=8)
        live_cands.extend(discover_via_tavily(f"hidden offbeat waterfalls villages travel blog {target_dist.name_en} Bangladesh", max_results=3))
        seen_names = {f.name_en.lower() for f in hidden_findings}
        for c in live_cands:
            if c.title.lower() in seen_names:
                continue
            seen_names.add(c.title.lower())
            status = (
                "awaiting_verification"
                if c.discovery_source == "tavily"
                else "discovered"
            )
            hidden_findings.append(
                ResearchFinding(
                    name_en=c.title[:150],
                    name_bn=c.name_bn,
                    country="Bangladesh",
                    district=target_dist.name_en,
                    latitude=c.latitude,
                    longitude=c.longitude,
                    category=c.category_hint,
                    summary=c.snippet or f"Candidate hidden destination near {target_dist.name_en}.",
                    is_hidden_gem=True,
                    discovery_status=status,
                    confidence=0.45 if c.discovery_source == "osm_overpass" else 0.3,
                    evidence_urls=[c.url],
                    data_status="unknown",
                    unknown_fields=["entrance_fee_bdt", "safety_notes", "local_accessibility"],
                )
            )
            if len(hidden_findings) >= limit:
                break

    return hidden_findings


def run_travel_blog_research(
    db: Session,
    query: str,
    intent: TravelIntentSchema,
    *,
    allow_remote_embeddings: bool = True,
    limit: int = 5,
) -> list[BlogReport]:
    """
    Travel Blog Research Agent (Section 2.6):
    Retrieves firsthand route reports, expenses, and issues encountered, distinguishing
    personal travel experiences from official safety/fare authorities.
    """
    stmt = (
        select(TravelBlog, ExtractedDocument)
        .join(ExtractedDocument, TravelBlog.document_id == ExtractedDocument.id)
        .order_by(TravelBlog.id.desc())
        .limit(limit)
    )
    reports: list[BlogReport] = []
    seen_urls: set[str] = set()

    for blog, doc in db.execute(stmt).all():
        seen_urls.add(doc.source_url)
        reports.append(
            BlogReport(
                title=doc.source_title or doc.source_url,
                author=doc.author,
                publication_date=str(doc.publication_date) if doc.publication_date else None,
                url=doc.source_url,
                is_firsthand_experience=blog.is_firsthand_experience,
                route_notes=blog.route_notes,
                reported_expenses=dict(blog.reported_expenses or {}),
                practical_tips=blog.practical_tips,
                problems_encountered=blog.problems_encountered,
            )
        )

    if len(reports) < limit:
        rag_blogs = hybrid_retrieve(
            db,
            query=query,
            namespace="travel_blogs",
            top_k=limit - len(reports),
            allow_remote_embeddings=allow_remote_embeddings,
        )
        for chunk in rag_blogs.results:
            if chunk.source_url in seen_urls:
                continue
            seen_urls.add(chunk.source_url)
            reports.append(
                BlogReport(
                    title=chunk.source_title or chunk.source_domain,
                    url=chunk.source_url,
                    is_firsthand_experience=True,
                    practical_tips=chunk.content[:260],
                )
            )

    return reports


def run_website_inspection(
    db: Session,
    urls: list[str],
    *,
    allow_network: bool = True,
) -> list[WebsiteInspectionReport]:
    """
    Website Inspection & Extraction Agent (Section 2.7):
    Inspects explicit URLs while enforcing robots.txt, crawl delays, SHA-256 caching,
    and untrusted prompt-injection neutralization.
    """
    reports: list[WebsiteInspectionReport] = []
    for raw_url in urls[:4]:
        url = raw_url.strip()
        if not url.startswith(("http://", "https://")):
            continue
        if not allow_network:
            cached = db.scalar(select(ExtractedDocument).where(ExtractedDocument.source_url == url))
            if cached:
                reports.append(
                    WebsiteInspectionReport(
                        url=url,
                        domain=url.split("/")[2],
                        http_status=cached.http_status,
                        from_cache=True,
                        title=cached.source_title,
                        author=cached.author,
                        text_length=len(cached.cleaned_text),
                        content_hash=cached.content_hash,
                    )
                )
            else:
                reports.append(
                    WebsiteInspectionReport(
                        url=url,
                        domain=url.split("/")[2],
                        http_status=0,
                        error="Network fetching disabled (allow_network=False) and URL not in cache.",
                    )
                )
            continue

        ext = fetch_and_store_url(db, url)
        reports.append(
            WebsiteInspectionReport(
                url=ext.url,
                domain=ext.domain,
                http_status=ext.http_status,
                from_cache=ext.from_cache,
                blocked_by_robots=ext.blocked_by_robots,
                title=ext.title or None,
                author=ext.author,
                text_length=len(ext.cleaned_text or ""),
                content_hash=ext.content_hash or None,
                error=ext.error,
            )
        )
    return reports


_SKIP_DEEP_READ_DOMAINS = (
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "youtube.com",
    "youtu.be",
    "pinterest.com",
    "twitter.com",
    "x.com",
)


def _discover_via_ddg_html(query: str, max_results: int = 5) -> list:
    """Zero-key fallback web search via DuckDuckGo HTML parsed with BeautifulSoup4."""
    import httpx
    from bs4 import BeautifulSoup
    from urllib.parse import parse_qs, unquote, urlparse
    from travel_intel.ingestion.discovery import DiscoveryCandidate

    try:
        resp = httpx.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=10.0,
            follow_redirects=True,
        )
        if resp.status_code != 200:
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        out = []
        for res in soup.select(".result")[: max_results * 2]:
            a = res.select_one("a.result__a")
            if not a or not a.get("href"):
                continue
            href = a["href"]
            if "uddg=" in href:
                qs = parse_qs(urlparse(href).query)
                href = unquote(qs.get("uddg", [href])[0])
            if not href.startswith("http"):
                continue
            title = a.get_text(" ", strip=True) or href
            snip_el = res.select_one(".result__snippet")
            snippet = snip_el.get_text(" ", strip=True) if snip_el else ""
            dom = urlparse(href).netloc.lower().lstrip("www.")
            out.append(DiscoveryCandidate(title=title, url=href, domain=dom, discovery_source="duckduckgo", snippet=snippet))
            if len(out) >= max_results:
                break
        return out
    except Exception as exc:
        logger.warning("DDG HTML fallback search failed: %s", exc)
        return []


def run_deep_web_research(
    db: Session,
    query: str,
    destination: Optional[str] = None,
    *,
    max_search_results: int = 6,
    max_links_to_scrape: int = 4,
) -> tuple[list[dict], list[dict]]:
    """
    Stage 1 (Tavily Search, with DDG/Wikipedia fallback) + Stage 2 (Deep Reader Agent via BeautifulSoup4):
    1. Searches Tavily for the query/destination to discover high-signal URLs & snippets.
    2. Visits each selected URL via `fetch_and_store_url` (httpx + BeautifulSoup4 + robots.txt)
       to extract full structured article text.
    Returns (deep_articles, citations).
    """
    search_target = (destination or query).strip()
    search_query = f"{search_target} top places attractions travel guide"
    if any(w in query.lower() for w in ("hotel", "resort", "food", "restaurant", "bus", "train", "visa", "cost")):
        search_query = f"{search_target} {query}"

    candidates = discover_via_tavily(search_query, max_results=max_search_results)
    if not candidates:
        candidates = _discover_via_ddg_html(search_query, max_results=max_search_results)
    if not candidates:
        candidates = discover_via_wikipedia_search(f"{search_target} tourist attractions", limit=max_search_results)
    if not candidates:
        return [], []

    # Rank/filter high-signal URLs (skip social/login-walled domains)
    selected = []
    seen_urls: set[str] = set()
    for c in candidates:
        u = (c.url or "").strip()
        if not u or u in seen_urls:
            continue
        low_u = u.lower()
        if any(dom in low_u for dom in _SKIP_DEEP_READ_DOMAINS):
            continue
        seen_urls.add(u)
        selected.append(c)
        if len(selected) >= max_links_to_scrape:
            break

    deep_articles: list[dict] = []
    citations: list[dict] = []

    for c in selected:
        url = c.url
        snippet = (c.snippet or "").strip()
        extracted_text = ""
        page_title = c.title or url

        try:
            ext = fetch_and_store_url(db, url)
            if ext.cleaned_text and not ext.error and not ext.blocked_by_robots:
                extracted_text = ext.cleaned_text[:2800]
                if ext.title and ext.title != url:
                    page_title = ext.title
        except Exception as exc:
            logger.warning("Deep Reader failed for %s: %s", url, exc)

        # Keep article if we got full BeautifulSoup text OR a meaningful snippet
        if extracted_text or len(snippet) > 40:
            deep_articles.append({
                "title": page_title,
                "url": url,
                "snippet": snippet,
                "extracted_text": extracted_text,
                "scraped_ok": bool(extracted_text),
            })
            citations.append({
                "source_title": page_title,
                "source_url": url,
                "district": destination,
                "confidence": 0.78 if extracted_text else 0.65,
                "freshness_status": "fresh",
                "snippet": (extracted_text[:260] or snippet[:260]),
            })

    return deep_articles, citations
