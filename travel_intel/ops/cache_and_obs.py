"""
Bounded In-Memory TTL Cache & Production Request Telemetry (Phase 10):
Designed for Render 512MB RAM footprint without heavy external dependencies.
"""

import os
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Optional

from travel_intel.config import Settings


class TTLCache:
    """Thread-safe bounded LRU+TTL cache to stay strictly inside 512MB RAM."""

    def __init__(self, maxsize: int = 256, default_ttl: float = 300.0):
        self.maxsize = max(1, maxsize)
        self.default_ttl = default_ttl
        self._lock = threading.Lock()
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Optional[Any]:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, val = entry
            if expires_at <= now:
                del self._store[key]
                return None
            self._store.move_to_end(key)
            return val

    def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        ttl_val = self.default_ttl if ttl is None else ttl
        expires_at = time.monotonic() + max(0.0, ttl_val)
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (expires_at, value)
            while len(self._store) > self.maxsize:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._store)


class MetricsCollector:
    """Thread-safe HTTP & RAG/Agent performance counter store."""

    def __init__(self):
        self._lock = threading.Lock()
        self.total_requests = 0
        self.total_errors = 0
        self.rate_limited_count = 0
        self.ssrf_blocked_count = 0
        self.latencies_ms: deque[float] = deque(maxlen=500)
        self.route_counts: dict[str, int] = {}

    def record_request(self, path: str, status_code: int, latency_ms: float) -> None:
        with self._lock:
            self.total_requests += 1
            if status_code >= 500:
                self.total_errors += 1
            elif status_code == 429:
                self.rate_limited_count += 1
            self.latencies_ms.append(round(latency_ms, 2))
            self.route_counts[path] = self.route_counts.get(path, 0) + 1

    def record_ssrf_block(self) -> None:
        with self._lock:
            self.ssrf_blocked_count += 1

    def snapshot(self) -> dict:
        with self._lock:
            lats = sorted(self.latencies_ms)
            n = len(lats)
            avg = round(sum(lats) / n, 2) if n else 0.0
            p50 = lats[int(0.50 * (n - 1))] if n else 0.0
            p95 = lats[int(0.95 * (n - 1))] if n else 0.0
            return {
                "total_requests": self.total_requests,
                "total_5xx_errors": self.total_errors,
                "rate_limited_requests": self.rate_limited_count,
                "ssrf_blocked_attempts": self.ssrf_blocked_count,
                "latency_sample_size": n,
                "avg_latency_ms": avg,
                "p50_latency_ms": p50,
                "p95_latency_ms": p95,
                "top_routes": dict(
                    sorted(self.route_counts.items(), key=lambda x: x[1], reverse=True)[:10]
                ),
            }


_RESPONSE_CACHE = TTLCache(maxsize=256, default_ttl=300.0)
_METRICS = MetricsCollector()


def get_response_cache() -> TTLCache:
    return _RESPONSE_CACHE


def get_metrics_collector() -> MetricsCollector:
    return _METRICS


def configure_langsmith_env(settings: Settings) -> bool:
    """Enables LangSmith tracing cleanly when LANGSMITH_API_KEY is present."""
    if not settings.has_langsmith:
        return False
    os.environ.setdefault("LANGCHAIN_TRACING_V2", "true")
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key.strip()
    os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    return True
