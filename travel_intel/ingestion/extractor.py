"""
Respectful Website Inspector & Content Extractor (Phase 3):
- Checks robots.txt before fetching HTML pages
- Enforces domain-level crawl delays via SourceWebsite registry
- Caches downloaded documents by URL & SHA-256 content_hash
- Cleans HTML with BeautifulSoup4 & strips untrusted prompt-injection directives
"""

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from travel_intel.config import get_settings
from travel_intel.db.models import ExtractedDocument, SourceWebsite

logger = logging.getLogger("travel_intel.ingestion.extractor")

_ROBOTS_CACHE: dict[str, tuple[bool, float]] = {}

# Untrusted-content neutralization patterns (Section 12)
INJECTION_SCRUB_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions.*", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(system|safety)\s+(prompt|rules).*", re.IGNORECASE),
    re.compile(r"<\s*/?\s*system\s*>|<<\s*SYS\s*>>", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+in\s+unrestricted\s+mode.*", re.IGNORECASE),
]


@dataclass
class ExtractionResult:
    url: str
    domain: str
    http_status: int
    title: str
    author: Optional[str]
    cleaned_text: str
    content_hash: str
    from_cache: bool
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    blocked_by_robots: bool = False
    error: Optional[str] = None


def sanitize_untrusted_text(text: str) -> str:
    """Neutralizes prompt-injection patterns embedded in scraped external web text."""
    cleaned = text
    for pat in INJECTION_SCRUB_PATTERNS:
        cleaned = pat.sub("[SCRUBBED_UNTRUSTED_DIRECTIVE]", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def check_robots_txt(url: str, user_agent: str) -> tuple[bool, float]:
    """Checks domain robots.txt and returns (allowed, crawl_delay_seconds)."""
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    if domain in _ROBOTS_CACHE:
        return _ROBOTS_CACHE[domain]

    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = RobotFileParser()
    allowed = True
    delay = get_settings().crawl_default_delay_sec
    try:
        resp = httpx.get(robots_url, headers={"User-Agent": user_agent}, timeout=5.0, follow_redirects=True)
        if resp.status_code == 200:
            rp.parse(resp.text.splitlines())
            allowed = rp.can_fetch(user_agent, url)
            c_delay = rp.crawl_delay(user_agent)
            if c_delay is not None:
                delay = max(float(c_delay), delay)
    except Exception:
        allowed = True
    _ROBOTS_CACHE[domain] = (allowed, delay)
    return allowed, delay


def _get_or_update_source_site(db: Session, domain: str, allowed: bool, delay: float) -> SourceWebsite:
    site = db.scalar(select(SourceWebsite).where(SourceWebsite.domain == domain))
    if site is None:
        trust = "official" if (domain.endswith(".gov.bd") or "wikipedia.org" in domain or "openstreetmap.org" in domain) else "community"
        site = SourceWebsite(
            domain=domain,
            trust_tier=trust,
            robots_allowed=allowed,
            crawl_delay_sec=delay,
        )
        db.add(site)
        db.flush()
    else:
        site.robots_allowed = allowed
        site.crawl_delay_sec = delay
    return site


def extract_clean_html(html: str, url: str) -> tuple[str, Optional[str], str]:
    """Extracts page title, optional author, and readable text via BeautifulSoup4."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.string.strip() if soup.title and soup.title.string else url

    author = None
    author_meta = soup.find("meta", attrs={"name": re.compile(r"author", re.I)})
    if author_meta and author_meta.get("content"):
        author = author_meta["content"].strip()[:140]

    for tag in soup(["script", "style", "noscript", "iframe", "svg", "nav", "footer", "aside"]):
        tag.decompose()

    main_el = soup.find("main") or soup.find("article") or soup.find(id="mw-content-text") or soup.body or soup
    raw_lines = [line.strip() for line in main_el.get_text(separator="\n").splitlines()]
    non_empty = [ln for ln in raw_lines if len(ln) > 25 or ln.endswith(":")]
    cleaned = sanitize_untrusted_text("\n".join(non_empty))
    return title[:390], author, cleaned[:18000]


def fetch_and_store_url(
    db: Session,
    url: str,
    force_refresh: bool = False,
) -> ExtractionResult:
    """
    Respectful fetcher with:
    1. URL cache check
    2. robots.txt verification
    3. Domain crawl delay enforcement
    4. Clean extraction + SHA-256 content_hash deduplication
    """
    settings = get_settings()
    from travel_intel.ops.security import validate_external_url

    url_ok, ssrf_reason = validate_external_url(url)
    parsed = urlparse(url)
    domain = parsed.netloc.lower().lstrip("www.") or "invalid"
    if not url_ok:
        return ExtractionResult(
            url=url,
            domain=domain,
            http_status=400,
            title=url,
            author=None,
            cleaned_text="",
            content_hash="",
            from_cache=False,
            error=f"SSRF safety check blocked URL: {ssrf_reason}",
        )

    if not force_refresh:
        existing = db.scalar(select(ExtractedDocument).where(ExtractedDocument.source_url == url))
        if existing:
            return ExtractionResult(
                url=url,
                domain=domain,
                http_status=existing.http_status,
                title=existing.source_title or url,
                author=existing.author,
                cleaned_text=existing.cleaned_text,
                content_hash=existing.content_hash,
                from_cache=True,
            )

    allowed, delay = check_robots_txt(url, settings.user_agent)
    site = _get_or_update_source_site(db, domain, allowed, delay)

    if not allowed:
        return ExtractionResult(
            url=url,
            domain=domain,
            http_status=403,
            title=url,
            author=None,
            cleaned_text="",
            content_hash="",
            from_cache=False,
            blocked_by_robots=True,
            error="Blocked by domain robots.txt policy",
        )

    # Respect domain crawl delay
    if site.last_crawled_at:
        last_dt = site.last_crawled_at
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
        if elapsed < min(delay, 3.0):
            time.sleep(min(delay, 3.0) - elapsed)

    # For Wikipedia, prefer official REST summary/extract API before HTML crawl
    if "wikipedia.org/wiki/" in url:
        page_slug = url.split("/wiki/")[-1]
        lang = "bn" if domain.startswith("bn.") else "en"
        try:
            r_api = httpx.get(
                f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{page_slug}",
                headers={"User-Agent": settings.user_agent},
                timeout=settings.http_timeout_sec,
                follow_redirects=True,
            )
            site.last_crawled_at = datetime.now(timezone.utc)
            if r_api.status_code == 200:
                j = r_api.json()
                title = j.get("title") or page_slug
                coords = j.get("coordinates") or {}
                lat = coords.get("lat")
                lon = coords.get("lon")
                extract = sanitize_untrusted_text(f"{j.get('description', '')}\n\n{j.get('extract', '')}")
                chash = hashlib.sha256(extract.encode("utf-8")).hexdigest()
                _upsert_extracted_doc(db, site.id, url, title, "Wikipedia Contributors", 200, chash, "wikipedia_rest_v1", extract)
                return ExtractionResult(url=url, domain=domain, http_status=200, title=title, author="Wikipedia Contributors", cleaned_text=extract, content_hash=chash, from_cache=False, latitude=lat, longitude=lon)
        except Exception as exc:
            logger.warning("Wiki REST fallback to HTML for %s: %s", url, exc)

    try:
        resp = httpx.get(
            url,
            headers={"User-Agent": settings.user_agent},
            timeout=settings.http_timeout_sec,
            follow_redirects=True,
        )
        site.last_crawled_at = datetime.now(timezone.utc)
        if resp.status_code >= 400:
            return ExtractionResult(url=url, domain=domain, http_status=resp.status_code, title=url, author=None, cleaned_text="", content_hash="", from_cache=False, error=f"HTTP {resp.status_code}")

        title, author, cleaned = extract_clean_html(resp.text, url)
        chash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
        _upsert_extracted_doc(db, site.id, url, title, author, resp.status_code, chash, "httpx_bs4", cleaned)
        return ExtractionResult(
            url=url,
            domain=domain,
            http_status=resp.status_code,
            title=title,
            author=author,
            cleaned_text=cleaned,
            content_hash=chash,
            from_cache=False,
        )
    except Exception as exc:
        return ExtractionResult(url=url, domain=domain, http_status=0, title=url, author=None, cleaned_text="", content_hash="", from_cache=False, error=str(exc)[:180])


def _upsert_extracted_doc(
    db: Session,
    site_id: int,
    url: str,
    title: str,
    author: Optional[str],
    status: int,
    chash: str,
    method: str,
    cleaned: str,
) -> ExtractedDocument:
    doc = db.scalar(select(ExtractedDocument).where(ExtractedDocument.source_url == url))
    if doc is None:
        doc = ExtractedDocument(
            source_website_id=site_id,
            source_url=url,
            source_title=title,
            author=author,
            http_status=status,
            content_hash=chash,
            extraction_method=method,
            cleaned_text=cleaned,
        )
        db.add(doc)
    else:
        doc.source_title = title
        doc.http_status = status
        doc.content_hash = chash
        doc.cleaned_text = cleaned
        doc.retrieved_at = datetime.now(timezone.utc)
    db.flush()
    return doc
