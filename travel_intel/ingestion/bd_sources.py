"""
Trusted Bangladesh Travel Blogs & Ticket Portal Harvester (Travel Helper):
- Respectfully harvests real destination guides from user-specified Bangladeshi travel blogs
  while obeying robots.txt, SSRF rules, and SHA-256 caching.
- Integrates live Tavily search across Bangladesh Railway (eticket.railway.gov.bd) and
  Shohoz (shohoz.com) alongside documented BD route baselines.
"""

import logging
import re
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from travel_intel.config import get_settings
from travel_intel.cost.observations import extract_price_mentions, query_transport_options
from travel_intel.db.models import ExtractedDocument, PriceObservation, TravelBlog
from travel_intel.ingestion.discovery import discover_via_tavily
from travel_intel.ingestion.extractor import check_robots_txt, fetch_and_store_url
from travel_intel.ops.cache_and_obs import get_response_cache
from travel_intel.rag.indexer import index_extracted_documents

logger = logging.getLogger("travel_intel.ingestion.bd_sources")

TRUSTED_BD_BLOG_URLS: list[str] = [
    "https://travelblogbangladesh.com/",
    "https://banglatravelblog.com/",
    "https://thehelpfulstranger.blog/bangladesh-travel/",
    "https://vromonguide.com/blog",
    "https://www.mysticbengal.com/bangladesh-travel-blog",
    "https://nijhoom.com/bangladesh-travel-blog/",
    "https://www.travelmate.com.bd/blog/",
]

TRUSTED_BD_BLOG_DOMAINS: list[str] = [
    "travelblogbangladesh.com",
    "banglatravelblog.com",
    "thehelpfulstranger.blog",
    "vromonguide.com",
    "mysticbengal.com",
    "nijhoom.com",
    "travelmate.com.bd",
]

BD_TICKET_DOMAINS: list[str] = [
    "eticket.railway.gov.bd",
    "railway.gov.bd",
    "shohoz.com",
]

_SKIP_LINK_TOKENS = (
    "/category/", "/tag/", "/author/", "/page/", "/wp-content/", "/wp-json/",
    "/contact", "/about", "/privacy", "/terms", "/login", "/register", "/cart",
    "mailto:", "javascript:", "#", ".jpg", ".png", ".pdf",
)


def extract_blog_article_links(index_url: str, html: str, *, limit: int = 4) -> list[str]:
    """Extracts clean, same-domain article/guide URLs from a blog index page."""
    soup = BeautifulSoup(html, "html.parser")
    base_domain = urlparse(index_url).netloc.lower().lstrip("www.")
    base_norm = index_url.rstrip("/")

    seen: set[str] = set()
    articles: list[str] = []

    for a in soup.find_all("a", href=True):
        href = urljoin(index_url, a["href"].strip()).split("#")[0].split("?")[0]
        if not href.startswith(("http://", "https://")):
            continue
        parsed = urlparse(href)
        dom = parsed.netloc.lower().lstrip("www.")
        if dom != base_domain:
            continue
        if href.rstrip("/") == base_norm:
            continue
        lower_path = parsed.path.lower()
        if len(lower_path.strip("/")) < 4:
            continue
        if any(tok in href.lower() for tok in _SKIP_LINK_TOKENS):
            continue
        # Favor descriptive post URLs with words or slugs
        anchor_txt = " ".join(a.get_text().split())
        if len(anchor_txt) < 8 and "-" not in lower_path:
            continue
        if href not in seen:
            seen.add(href)
            articles.append(href)
            if len(articles) >= limit:
                break
    return articles


def _record_blog_and_prices(db: Session, doc: ExtractedDocument) -> None:
    """Stores a TravelBlog record and extracted BDT price observations from a fetched guide."""
    existing_blog = db.scalar(select(TravelBlog).where(TravelBlog.document_id == doc.id))
    mentions = extract_price_mentions(doc.cleaned_text)
    if not existing_blog:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", doc.cleaned_text) if len(s.strip()) > 30]
        route_lines = [
            s for s in sentences
            if any(k in s.lower() for k in ("bus", "train", "dhaka", "launch", "boat", "ferry", "road", "ghat", "station"))
        ]
        db.add(
            TravelBlog(
                document_id=doc.id,
                is_firsthand_experience=True,
                route_notes=" ".join(route_lines[:2])[:500] if route_lines else None,
                reported_expenses={"extracted_mentions": mentions[:6]} if mentions else {},
                practical_tips=" ".join(sentences[:2])[:500] if sentences else None,
            )
        )

    for m in mentions[:3]:
        label = f"Blog mention ({doc.source_title or doc.source_url[:50]}): {m['context_excerpt'][:110]}"
        exists_p = db.scalar(select(PriceObservation).where(PriceObservation.item_label == label[:200]))
        if not exists_p:
            db.add(
                PriceObservation(
                    entity_type="activity",
                    item_label=label[:200],
                    amount=m["amount"],
                    currency=m["currency"],
                    price_type="recently_observed",
                    source_url=doc.source_url,
                )
            )


def harvest_trusted_bd_blogs(
    db: Session,
    *,
    max_articles_per_blog: int = 3,
    index_rag: bool = True,
    allow_remote_embeddings: bool = True,
) -> dict:
    """
    Respectfully crawls permitted guide articles from the 7 Bangladesh travel blogs,
    extracts TravelBlog & PriceObservation records, and indexes chunks into Neon pgvector.
    """
    settings = get_settings()
    pages_crawled = 0
    articles_stored = 0
    skipped = 0
    per_domain_counts: dict[str, int] = {}

    for index_url in TRUSTED_BD_BLOG_URLS:
        dom = urlparse(index_url).netloc.lower().lstrip("www.")
        per_domain_counts[dom] = 0
        allowed, _ = check_robots_txt(index_url, settings.user_agent)
        if not allowed:
            skipped += 1
            continue

        try:
            resp = httpx.get(index_url, headers={"User-Agent": settings.user_agent}, timeout=8.0, follow_redirects=True)
            if resp.status_code != 200:
                skipped += 1
                continue
            pages_crawled += 1
            links = extract_blog_article_links(index_url, resp.text, limit=max_articles_per_blog)
        except Exception as exc:
            logger.warning("Failed fetching blog index %s: %s", index_url, exc)
            skipped += 1
            continue

        for art_url in links:
            ext = fetch_and_store_url(db, art_url)
            if ext.blocked_by_robots or ext.error or len(ext.cleaned_text or "") < 120:
                skipped += 1
                continue
            doc = db.scalar(select(ExtractedDocument).where(ExtractedDocument.source_url == art_url))
            if doc:
                _record_blog_and_prices(db, doc)
                articles_stored += 1
                per_domain_counts[dom] += 1

    db.commit()
    rag_stats = (
        index_extracted_documents(db, allow_remote_embeddings=allow_remote_embeddings)
        if index_rag
        else {"documents_indexed": 0, "chunks_created": 0}
    )
    return {
        "blogs_checked": len(TRUSTED_BD_BLOG_URLS),
        "index_pages_fetched": pages_crawled,
        "articles_stored": articles_stored,
        "skipped": skipped,
        "per_domain": per_domain_counts,
        "rag_indexed": rag_stats,
    }


def search_bd_blogs_and_tickets_live(
    db: Session,
    query: str,
    *,
    origin: str = "Dhaka",
    destination: Optional[str] = None,
    allow_network: bool = True,
    include_tickets: bool = True,
) -> dict:
    """
    Real-time lookup combining:
    1. Tavily search scoped strictly to the 7 trusted Bangladesh travel blogs
    2. Bangladesh Railway & Shohoz ticket schedule/fare intelligence + direct portal links (when needed)
    """
    target = destination or query
    cache_key = f"bd_live:{origin.lower()}:{target.lower()}:{int(allow_network)}:{int(include_tickets)}"
    cache = get_response_cache()
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    blog_hits: list[dict] = []
    ticket_hits: list[dict] = []

    if allow_network:
        blog_cands = discover_via_tavily(
            f"{target} travel guide route cost places to visit Bangladesh",
            max_results=5,
            include_domains=TRUSTED_BD_BLOG_DOMAINS,
        )
        for c in blog_cands:
            blog_hits.append({
                "title": c.title,
                "url": c.url,
                "domain": c.domain,
                "snippet": c.snippet[:280],
            })

        if include_tickets:
            t_cands = discover_via_tavily(
                f"{origin} to {target} train bus ticket fare schedule shohoz railway",
                max_results=4,
                include_domains=BD_TICKET_DOMAINS,
            )
            for tc in t_cands:
                ticket_hits.append({
                    "title": tc.title,
                    "url": tc.url,
                    "domain": tc.domain,
                    "snippet": tc.snippet[:260],
                })

    # Resolve gateway district hub for landmarks (e.g. Sundarbans -> Khulna) when looking up BR/Shohoz corridors
    _GATEWAY_MAP = {
        "sundarbans": "Khulna",
        "sundarban": "Khulna",
        "jaflong": "Sylhet",
        "ratargul": "Sylhet",
        "bichanakandi": "Sylhet",
        "tanguar haor": "Sunamganj",
        "saint martin": "Cox's Bazar",
        "kuakata": "Barishal",
        "sreemangal": "Sylhet",
        "sajek": "Bandarban",
    }
    if include_tickets:
        db_corridors = query_transport_options(db, origin, target) if destination else []
        if not db_corridors and destination:
            gw = _GATEWAY_MAP.get(destination.strip().lower())
            if gw:
                db_corridors = query_transport_options(db, origin, gw)
    else:
        db_corridors = []

    out = {
        "origin": origin,
        "destination": target,
        "blog_guides": blog_hits,
        "ticket_references": ticket_hits,
        "db_corridors": db_corridors,
        "booking_portals": [
            {
                "name": "Bangladesh Railway Official e-Ticket",
                "url": "https://eticket.railway.gov.bd/",
                "mode": "train",
                "note": "Official BR portal (automated scraping blocked by robots.txt; open directly for live seat availability).",
            },
            {
                "name": "Shohoz Bus / Launch / Train Tickets",
                "url": "https://www.shohoz.com/bus-tickets",
                "mode": "bus",
                "note": "Online operator booking for intercity coaches from Dhaka/districts.",
            },
        ],
    }
    cache.set(cache_key, out, ttl=600.0)
    return out
