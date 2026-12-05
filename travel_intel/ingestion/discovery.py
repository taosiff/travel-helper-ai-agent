"""
Phase 3 Discovery Adapters:
1. Tavily Search API (when TAVILY_API_KEY is configured)
2. Wikipedia EN + BN GeoSearch & Search API (zero-key, authoritative)
3. OpenStreetMap Overpass Tourism/Natural/Historic POI API (zero-key, spatial)
Deduplicates candidate URLs and records discovery provenance.
"""

import logging
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse

import httpx

from travel_intel.config import get_settings
from travel_intel.ops.cache_and_obs import get_response_cache
from travel_intel.ops.resilience import retry_with_backoff

logger = logging.getLogger("travel_intel.ingestion.discovery")


@dataclass
class DiscoveryCandidate:
    title: str
    url: str
    domain: str
    discovery_source: str  # tavily, wikipedia_geo, wikipedia_search, osm_overpass
    snippet: str = ""
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    category_hint: Optional[str] = None
    name_bn: Optional[str] = None
    tags: dict = field(default_factory=dict)


def _domain_of(url: str) -> str:
    return urlparse(url).netloc.lower().lstrip("www.")


def discover_via_tavily(
    query: str,
    max_results: int = 5,
    *,
    include_domains: Optional[list[str]] = None,
) -> list[DiscoveryCandidate]:
    """Queries Tavily Search API (with bounded 10-min cache) when TAVILY_API_KEY is configured."""
    settings = get_settings()
    if not settings.has_tavily:
        return []

    dom_key = ",".join(sorted(include_domains)) if include_domains else "all"
    cache_key = f"tavily:{query.strip().lower()}:{max_results}:{dom_key}"
    cache = get_response_cache()
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    body: dict = {
        "api_key": settings.tavily_api_key,
        "query": query,
        "search_depth": "advanced",
        "max_results": max_results,
        "include_answer": False,
    }
    if include_domains:
        body["include_domains"] = include_domains

    try:
        def _call_tavily():
            r = httpx.post(
                "https://api.tavily.com/search",
                json=body,
                timeout=settings.http_timeout_sec,
            )
            if r.status_code in (429, 500, 502, 503, 504):
                raise httpx.HTTPStatusError(f"Tavily transient HTTP {r.status_code}", request=r.request, response=r)
            return r

        resp = retry_with_backoff(_call_tavily, retries=2, base_delay=0.35, op_name="tavily_search")
        if resp.status_code != 200:
            logger.warning("Tavily HTTP %s for query=%s", resp.status_code, query)
            return []
        items = []
        for r in resp.json().get("results", []):
            url = (r.get("url") or "").strip()
            if not url:
                continue
            items.append(
                DiscoveryCandidate(
                    title=r.get("title") or url,
                    url=url,
                    domain=_domain_of(url),
                    discovery_source="tavily",
                    snippet=r.get("content") or "",
                )
            )
        cache.set(cache_key, items, ttl=600.0)
        return items
    except Exception as exc:
        logger.warning("Tavily error: %s", exc)
        return []


def discover_via_wikipedia_geo(
    lat: float,
    lon: float,
    radius_m: int = 10000,
    limit: int = 12,
    lang: str = "en",
) -> list[DiscoveryCandidate]:
    """
    Uses Wikimedia MediaWiki GeoSearch API around (lat, lon) to discover real places/POIs.
    100% free, zero API key required.
    """
    settings = get_settings()
    api_url = f"https://{lang}.wikipedia.org/w/api.php"
    try:
        resp = httpx.get(
            api_url,
            params={
                "action": "query",
                "list": "geosearch",
                "gscoord": f"{lat}|{lon}",
                "gsradius": min(max(radius_m, 100), 10000),
                "gslimit": min(limit, 30),
                "format": "json",
            },
            headers={"User-Agent": settings.user_agent},
            timeout=settings.http_timeout_sec,
        )
        if resp.status_code != 200:
            return []
        pages = resp.json().get("query", {}).get("geosearch", [])
        results = []
        for p in pages:
            title = p.get("title", "").strip()
            if not title:
                continue
            slug = title.replace(" ", "_")
            url = f"https://{lang}.wikipedia.org/wiki/{slug}"
            results.append(
                DiscoveryCandidate(
                    title=title,
                    url=url,
                    domain=f"{lang}.wikipedia.org",
                    discovery_source=f"wikipedia_geo_{lang}",
                    latitude=p.get("lat"),
                    longitude=p.get("lon"),
                    snippet=f"Wikimedia GeoSearch match ({p.get('dist', '?')}m from center)",
                )
            )
        return results
    except Exception as exc:
        logger.warning("Wikipedia geosearch error: %s", exc)
        return []


def discover_via_wikipedia_search(query: str, limit: int = 8, lang: str = "en") -> list[DiscoveryCandidate]:
    """Uses MediaWiki full-text search for tourist attractions in a district/upazila."""
    settings = get_settings()
    api_url = f"https://{lang}.wikipedia.org/w/api.php"
    try:
        resp = httpx.get(
            api_url,
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": min(limit, 20),
                "format": "json",
            },
            headers={"User-Agent": settings.user_agent},
            timeout=settings.http_timeout_sec,
        )
        if resp.status_code != 200:
            return []
        hits = resp.json().get("query", {}).get("search", [])
        results = []
        for h in hits:
            title = h.get("title", "").strip()
            if not title:
                continue
            url = f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}"
            results.append(
                DiscoveryCandidate(
                    title=title,
                    url=url,
                    domain=f"{lang}.wikipedia.org",
                    discovery_source=f"wikipedia_search_{lang}",
                    snippet=(h.get("snippet") or "").replace('<span class="searchmatch">', "").replace("</span>", ""),
                )
            )
        return results
    except Exception as exc:
        logger.warning("Wikipedia search error: %s", exc)
        return []


def discover_via_osm_overpass(
    lat: float,
    lon: float,
    radius_m: int = 20000,
    limit: int = 15,
) -> list[DiscoveryCandidate]:
    """
    Queries OpenStreetMap Overpass API for tourism attractions, waterfalls, peaks,
    beaches, viewpoints, and historic monuments around (lat, lon).
    """
    settings = get_settings()
    ql = f"""
    [out:json][timeout:12];
    (
      node["tourism"~"attraction|viewpoint|museum|resort"](around:{radius_m},{lat},{lon});
      node["natural"~"waterfall|peak|beach"](around:{radius_m},{lat},{lon});
      node["historic"~"monument|archaeological_site|fort|ruins"](around:{radius_m},{lat},{lon});
      way["tourism"~"attraction|viewpoint"](around:{radius_m},{lat},{lon});
    );
    out center {limit};
    """
    try:
        resp = httpx.post(
            "https://overpass-api.de/api/interpreter",
            data={"data": ql},
            headers={"User-Agent": settings.user_agent},
            timeout=12.0,
        )
        if resp.status_code != 200:
            return []
        elements = resp.json().get("elements", [])
        results = []
        for el in elements:
            tags = el.get("tags", {})
            name_en = (tags.get("name:en") or tags.get("name") or "").strip()
            if not name_en:
                continue
            name_bn = (tags.get("name:bn") or "").strip() or None
            el_lat = el.get("lat") or (el.get("center") or {}).get("lat")
            el_lon = el.get("lon") or (el.get("center") or {}).get("lon")
            osm_type = el.get("type", "node")
            osm_id = el.get("id")
            url = f"https://www.openstreetmap.org/{osm_type}/{osm_id}"
            cat_hint = tags.get("natural") or tags.get("tourism") or tags.get("historic")
            results.append(
                DiscoveryCandidate(
                    title=name_en,
                    name_bn=name_bn,
                    url=url,
                    domain="openstreetmap.org",
                    discovery_source="osm_overpass",
                    latitude=el_lat,
                    longitude=el_lon,
                    category_hint=cat_hint,
                    snippet=f"OSM {cat_hint}: {name_en}" + (f" ({name_bn})" if name_bn else ""),
                    tags=tags,
                )
            )
        return results
    except Exception as exc:
        logger.warning("OSM Overpass error: %s", exc)
        return []


def run_multi_source_discovery(
    area_name: str,
    lat: Optional[float],
    lon: Optional[float],
    custom_queries: Optional[list[str]] = None,
) -> list[DiscoveryCandidate]:
    """
    Combines Tavily (if key configured) + Wikipedia Search (EN) + Wikipedia Geo + OSM Overpass,
    then deduplicates by canonical URL.
    
    ENHANCED: More comprehensive queries and increased limits for better coverage.
    """
    queries = custom_queries or [
        f"Tourist attractions places to visit in {area_name} Bangladesh",
        f"Waterfalls scenic natural places in {area_name} Bangladesh",
        f"Best destinations and tourist spots in {area_name}",
        f"{area_name} Bangladesh travel guide attractions",
        f"Things to do in {area_name} Bangladesh tourism",
    ]
    raw: list[DiscoveryCandidate] = []

    # Fetch more results from each source
    for q in queries:
        raw.extend(discover_via_tavily(q, max_results=8))  # Increased from 5 to 8
        raw.extend(discover_via_wikipedia_search(f"{area_name} Bangladesh tourist", limit=8, lang="en"))  # Increased from 5 to 8

    if lat is not None and lon is not None:
        raw.extend(discover_via_wikipedia_geo(lat, lon, radius_m=15000, limit=15, lang="en"))  # Increased radius and limit
        raw.extend(discover_via_osm_overpass(lat, lon, radius_m=30000, limit=20))  # Increased radius and limit

    # Deduplicate by URL
    seen_urls: set[str] = set()
    deduped: list[DiscoveryCandidate] = []
    for item in raw:
        norm_url = item.url.rstrip("/")
        if norm_url not in seen_urls:
            seen_urls.add(norm_url)
            deduped.append(item)
    return deduped
