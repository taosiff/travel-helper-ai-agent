"""
Database Engine & Session Management.
Configured for Neon Serverless PostgreSQL (pool_pre_ping, recycle, SSL keepalives)
with seamless SQLite fallback for isolated local testing.
"""

from collections.abc import Generator
from typing import Optional

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from travel_intel.config import get_settings


class Base(DeclarativeBase):
    """Declarative base for all normalized TravelIntel ORM models."""
    pass


_engine_cache: dict[str, Engine] = {}
_session_cache: dict[str, sessionmaker[Session]] = {}


def get_engine(db_url: Optional[str] = None) -> Engine:
    url = db_url or get_settings().normalized_sqlalchemy_url
    if url in _engine_cache:
        return _engine_cache[url]

    if url.startswith("postgresql+psycopg://"):
        engine = create_engine(
            url,
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,
            pool_recycle=240,
            connect_args={
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            },
        )
    else:
        engine = create_engine(
            url,
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(engine, "connect")
        def _enable_sqlite_fks(dbapi_conn, _connection_record):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    _engine_cache[url] = engine
    return engine


def get_session_factory(db_url: Optional[str] = None) -> sessionmaker[Session]:
    url = db_url or get_settings().normalized_sqlalchemy_url
    if url not in _session_cache:
        engine = get_engine(url)
        _session_cache[url] = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return _session_cache[url]


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a transactional database session."""
    SessionLocal = get_session_factory()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
