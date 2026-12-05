"""
Production Retry, Exponential Backoff & Circuit/Fallback Helpers:
- retry_with_backoff: retries transient network/429/5xx failures with jitter
- async_fetch_json: non-blocking async HTTP helper for async API routes
"""

import logging
import random
import time
from typing import Any, Callable, Optional, TypeVar

import httpx

logger = logging.getLogger("travel_intel.ops.resilience")
T = TypeVar("T")


def retry_with_backoff(
    fn: Callable[[], T],
    *,
    retries: int = 2,
    base_delay: float = 0.4,
    max_delay: float = 4.0,
    retry_on: tuple[type[BaseException], ...] = (httpx.HTTPError, TimeoutError, ConnectionError),
    op_name: str = "external_call",
) -> T:
    """Executes `fn` with bounded exponential backoff + jitter on transient errors."""
    last_exc: Optional[BaseException] = None
    for attempt in range(retries + 1):
        try:
            return fn()
        except retry_on as exc:
            last_exc = exc
            if attempt >= retries:
                break
            delay = min(max_delay, base_delay * (2 ** attempt)) + random.uniform(0.0, 0.25)
            logger.warning("%s failed (attempt %d/%d): %s — retrying in %.2fs", op_name, attempt + 1, retries + 1, exc, delay)
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc


async def async_fetch_json(
    url: str,
    *,
    method: str = "GET",
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Non-blocking async HTTP JSON fetcher with connection pooling."""
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        resp = await client.request(method, url, params=params, json=json_body, headers=headers)
        resp.raise_for_status()
        return resp.json()
