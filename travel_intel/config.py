"""
Typed Environment Configuration & Structured Logging for TravelIntel.
Never hardcodes secrets; gracefully handles missing optional external API keys.
"""

import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "TravelIntel BD — AI Travel Intelligence Platform"
    app_env: str = Field(default="development")
    log_level: str = Field(default="INFO")

    # Database (Neon PostgreSQL + PostGIS + pgvector)
    database_url: Optional[str] = Field(default=None)
    sqlite_fallback_path: Path = Field(default=BASE_DIR / "travel_intel_local.db")

    # LLM & Embedding Providers
    gemini_api_key: Optional[str] = Field(default=None)
    google_api_key: Optional[str] = Field(default=None)
    groq_api_key: Optional[str] = Field(default=None)
    default_llm_provider: str = Field(default="auto")
    embedding_model: str = Field(default="gemini-embedding-001")
    embedding_dim: int = Field(default=768)

    # Web Research & Travel APIs
    tavily_api_key: Optional[str] = Field(default=None)
    aviationstack_api_key: Optional[str] = Field(default=None)
    aviation_stack_api_key: Optional[str] = Field(default=None)
    openweather_api_key: Optional[str] = Field(default=None)
    amadeus_client_id: Optional[str] = Field(default=None)
    amadeus_client_secret: Optional[str] = Field(default=None)
    redis_url: Optional[str] = Field(default=None)

    # Observability & Security
    langsmith_api_key: Optional[str] = Field(default=None)
    langsmith_project: str = Field(default="travel-intel-bd")
    api_auth_key: Optional[str] = Field(default=None)

    # Crawling & Safety Controls
    crawl_default_delay_sec: float = Field(default=2.0)
    http_timeout_sec: float = Field(default=10.0)
    user_agent: str = Field(default="TravelIntelResearchBot/1.0 (+https://github.com)")

    @staticmethod
    def _is_real_key(val: Optional[str]) -> bool:
        if not val:
            return False
        s = val.strip()
        if not s:
            return False
        placeholders = ("your_", "tvly-dev-4HQ", "changeme", "example")
        return not any(p in s for p in placeholders)

    @property
    def effective_gemini_key(self) -> Optional[str]:
        if self._is_real_key(self.gemini_api_key):
            return self.gemini_api_key.strip()
        if self._is_real_key(self.google_api_key):
            return self.google_api_key.strip()
        return None

    @property
    def has_gemini(self) -> bool:
        return self.effective_gemini_key is not None

    @property
    def has_groq(self) -> bool:
        return self._is_real_key(self.groq_api_key)

    @property
    def has_tavily(self) -> bool:
        return self._is_real_key(self.tavily_api_key)

    @property
    def effective_aviationstack_key(self) -> Optional[str]:
        if self._is_real_key(self.aviationstack_api_key):
            return self.aviationstack_api_key.strip()
        if self._is_real_key(self.aviation_stack_api_key):
            return self.aviation_stack_api_key.strip()
        return None

    @property
    def has_aviationstack(self) -> bool:
        return self.effective_aviationstack_key is not None

    @property
    def has_langsmith(self) -> bool:
        return self._is_real_key(self.langsmith_api_key)

    @property
    def auth_enabled(self) -> bool:
        return self._is_real_key(self.api_auth_key)

    @property
    def normalized_sqlalchemy_url(self) -> str:
        """Returns a SQLAlchemy 2.x psycopg URL for Neon/PostgreSQL or local SQLite fallback."""
        raw = (self.database_url or "").strip()
        if raw and ("postgres" in raw or "postgresql" in raw):
            url = raw
            if url.startswith("postgres://"):
                url = "postgresql+psycopg://" + url[len("postgres://") :]
            elif url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://") :]
            if "sslmode=" not in url and "localhost" not in url and "127.0.0.1" not in url:
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}sslmode=require"
            return url
        return f"sqlite:///{self.sqlite_fallback_path}"

    @property
    def is_postgres(self) -> bool:
        return self.normalized_sqlalchemy_url.startswith("postgresql+psycopg://")


class JsonLogFormatter(logging.Formatter):
    """Structured JSON formatter for production observability on Render."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging(level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("travel_intel")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        logger.addHandler(handler)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
