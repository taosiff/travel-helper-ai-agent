"""
Idempotent Database Migration & Extension Bootstrapper.
Enables Neon PostgreSQL extensions (pgvector, postgis, pg_trgm),
creates all normalized ORM tables, and adds PostGIS spatial, HNSW vector,
GIN tsvector (BM25-style keyword), and GIN trigram indexes.
"""

import logging
from typing import Optional

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from travel_intel.db.models import Base
from travel_intel.db.session import get_engine

logger = logging.getLogger("travel_intel.migrations")

POSTGRES_EXTENSIONS = (
    "CREATE EXTENSION IF NOT EXISTS vector;",
    "CREATE EXTENSION IF NOT EXISTS postgis;",
    "CREATE EXTENSION IF NOT EXISTS pg_trgm;",
)

POSTGRES_SPATIAL_AND_RAG_DDL = (
    # PostGIS geography(Point, 4326) columns + GIST spatial indexes
    "ALTER TABLE divisions ADD COLUMN IF NOT EXISTS geom geography(Point, 4326);",
    "ALTER TABLE districts ADD COLUMN IF NOT EXISTS geom geography(Point, 4326);",
    "ALTER TABLE upazilas ADD COLUMN IF NOT EXISTS geom geography(Point, 4326);",
    "ALTER TABLE unions ADD COLUMN IF NOT EXISTS geom geography(Point, 4326);",
    "ALTER TABLE destinations ADD COLUMN IF NOT EXISTS geom geography(Point, 4326);",
    "ALTER TABLE accommodation ADD COLUMN IF NOT EXISTS geom geography(Point, 4326);",
    "CREATE INDEX IF NOT EXISTS idx_destinations_geom_gist ON destinations USING GIST (geom);",
    "CREATE INDEX IF NOT EXISTS idx_districts_geom_gist ON districts USING GIST (geom);",
    "CREATE INDEX IF NOT EXISTS idx_upazilas_geom_gist ON upazilas USING GIST (geom);",
    "CREATE INDEX IF NOT EXISTS idx_unions_geom_gist ON unions USING GIST (geom);",
    # Native PostgreSQL full-text search (BM25-style keyword retrieval) + GIN index
    """
    ALTER TABLE document_chunks
    ADD COLUMN IF NOT EXISTS search_tsv tsvector
    GENERATED ALWAYS AS (
        to_tsvector('english', coalesce(source_title, '') || ' ' || coalesce(division, '') || ' ' || coalesce(district, '') || ' ' || coalesce(upazila, '') || ' ' || content)
    ) STORED;
    """,
    "CREATE INDEX IF NOT EXISTS idx_doc_chunks_tsv_gin ON document_chunks USING GIN (search_tsv);",
    # pgvector HNSW cosine similarity index
    "CREATE INDEX IF NOT EXISTS idx_doc_chunks_vec_hnsw ON document_chunks USING hnsw (embedding vector_cosine_ops);",
    # pg_trgm fuzzy entity resolution indexes
    "CREATE INDEX IF NOT EXISTS idx_destinations_name_trgm ON destinations USING GIN (name_en gin_trgm_ops);",
    "CREATE INDEX IF NOT EXISTS idx_dest_aliases_trgm ON destination_aliases USING GIN (alias_name gin_trgm_ops);",
)


def init_database(engine: Optional[Engine] = None) -> dict:
    """
    Initializes extensions, creates all tables, and applies spatial/vector/FTS indexes.
    Safe to run repeatedly (idempotent).
    """
    eng = engine or get_engine()
    is_pg = eng.dialect.name == "postgresql"
    active_extensions: list[str] = []

    if is_pg:
        with eng.connect() as conn:
            conn = conn.execution_options(isolation_level="AUTOCOMMIT")
            for stmt in POSTGRES_EXTENSIONS:
                conn.execute(text(stmt))
            ext_rows = conn.execute(
                text("SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector', 'postgis', 'pg_trgm') ORDER BY extname;")
            ).fetchall()
            active_extensions = [f"{r[0]}:{r[1]}" for r in ext_rows]

    Base.metadata.create_all(bind=eng)

    if is_pg:
        with eng.connect() as conn:
            conn = conn.execution_options(isolation_level="AUTOCOMMIT")
            for ddl in POSTGRES_SPATIAL_AND_RAG_DDL:
                conn.execute(text(ddl))

    tables = sorted(inspect(eng).get_table_names())
    logger.info("Database initialized: dialect=%s tables=%d extensions=%s", eng.dialect.name, len(tables), active_extensions)
    return {
        "dialect": eng.dialect.name,
        "table_count": len(tables),
        "tables": tables,
        "extensions": active_extensions,
    }
