"""
Phase 4 Hybrid Geo-RAG Retriever:
Combines:
1. Dense Vector Search (pgvector cosine distance / HNSW)
2. Keyword BM25-style Search (PostgreSQL tsvector + ts_rank_cd / Python BM25 fallback)
3. Metadata & Geographical Hierarchy Filtering (division, district, upazila, category, namespace)
4. PostGIS Spatial Radius Filtering (ST_DWithin around lat/lon)
5. Reciprocal Rank Fusion (RRF) + Deduplication + Reranking
"""

import math
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from travel_intel.db.models import Destination, DocumentChunk
from travel_intel.rag.indexer import generate_embeddings

RRF_K = 60


@dataclass
class RetrievedChunk:
    chunk_id: int
    document_id: int
    content: str
    source_url: str
    source_title: Optional[str]
    source_domain: str
    country: str
    division: Optional[str]
    district: Optional[str]
    upazila: Optional[str]
    union_name: Optional[str]
    destination_id: Optional[int]
    category: Optional[str]
    confidence: float
    freshness_status: str
    content_hash: str
    vector_score: float = 0.0
    keyword_score: float = 0.0
    spatial_bonus: float = 0.0
    rrf_score: float = 0.0


@dataclass
class RetrievalResponse:
    query: str
    expanded_queries: list[str]
    filters_applied: dict
    results: list[RetrievedChunk]
    latency_ms: float


def expand_travel_query(query: str) -> list[str]:
    """Deterministic query expansion for Bangladesh travel terms (zero extra LLM cost)."""
    q = query.strip()
    variants = [q]
    synonyms = {
        "waterfall": "cascade falls jhorna",
        "waterfalls": "cascade falls jhorna",
        "hills": "valley mountain peak clouds",
        "beach": "sea shore island coast",
        "haor": "wetland lake boat monsoon",
        "jaflong": "gowainghat sylhet river stone",
        "bandarban": "keokradong jadipai shoilo propat",
    }
    lower = q.lower()
    extra = []
    for k, v in synonyms.items():
        if k in lower:
            extra.append(v)
    if extra:
        variants.append(f"{q} {' '.join(extra)}")
    return variants


def _cosine_sim(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def _bm25_lite_score(query_tokens: list[str], doc_text: str) -> float:
    """Lightweight BM25-style TF saturation score for SQLite fallback."""
    if not query_tokens:
        return 0.0
    doc_words = re.findall(r"[a-z0-9\u0980-\u09ff]+", doc_text.lower())
    if not doc_words:
        return 0.0
    dl = len(doc_words)
    avgdl = 110.0
    k1, b = 1.5, 0.75
    freq: dict[str, int] = {}
    for w in doc_words:
        freq[w] = freq.get(w, 0) + 1
    score = 0.0
    for qt in set(query_tokens):
        tf = freq.get(qt, 0)
        if tf > 0:
            score += (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * (dl / avgdl)))
    return score


def _apply_sql_filters(stmt, *, division: Optional[str], district: Optional[str], upazila: Optional[str], category: Optional[str], namespace: Optional[str]):
    if division:
        stmt = stmt.where(func.lower(DocumentChunk.division) == division.strip().lower())
    if district:
        stmt = stmt.where(func.lower(DocumentChunk.district) == district.strip().lower())
    if upazila:
        stmt = stmt.where(func.lower(DocumentChunk.upazila) == upazila.strip().lower())
    if category:
        stmt = stmt.where(func.lower(DocumentChunk.category) == category.strip().lower())
    if namespace:
        stmt = stmt.where(DocumentChunk.namespace == namespace)
    return stmt


def _to_retrieved(row: DocumentChunk) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=row.id,
        document_id=row.document_id,
        content=row.content,
        source_url=row.source_url,
        source_title=row.source_title,
        source_domain=row.source_domain,
        country=row.country,
        division=row.division,
        district=row.district,
        upazila=row.upazila,
        union_name=row.union_name,
        destination_id=row.destination_id,
        category=row.category,
        confidence=row.confidence,
        freshness_status=row.freshness_status,
        content_hash=row.content_hash,
    )


def hybrid_retrieve(
    db: Session,
    query: str,
    *,
    top_k: int = 6,
    division: Optional[str] = None,
    district: Optional[str] = None,
    upazila: Optional[str] = None,
    category: Optional[str] = None,
    namespace: Optional[str] = None,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    radius_km: float = 40.0,
    allow_remote_embeddings: bool = True,
) -> RetrievalResponse:
    """
    Executes Hybrid Geo-RAG with RRF fusion (Vector + BM25/tsvector + Spatial boost),
    deduplication by content_hash, and confidence/freshness reranking.
    """
    t0 = time.perf_counter()
    expanded = expand_travel_query(query)
    q_vec = generate_embeddings([expanded[-1]], allow_remote=allow_remote_embeddings)[0]
    query_tokens = [w for w in re.findall(r"[a-z0-9\u0980-\u09ff]+", expanded[-1].lower()) if len(w) > 1]

    is_pg = db.get_bind().dialect.name == "postgresql"
    pool_map: dict[int, RetrievedChunk] = {}
    vec_ranks: dict[int, int] = {}
    kw_ranks: dict[int, int] = {}
    spatial_ids: set[int] = set()

    if is_pg:
        vec_lit = "[" + ",".join(f"{x:.6f}" for x in q_vec) + "]"
        # Optional spatial destination prefilter via PostGIS
        if lat is not None and lon is not None:
            sp_rows = db.execute(
                text(
                    "SELECT id FROM destinations WHERE geom IS NOT NULL "
                    "AND ST_DWithin(geom, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :rm);"
                ),
                {"lat": lat, "lon": lon, "rm": radius_km * 1000.0},
            ).fetchall()
            spatial_ids = {r[0] for r in sp_rows}

        # 1. Dense Vector Search (pgvector HNSW)
        where_clauses = ["embedding IS NOT NULL"]
        params: dict = {"vec": vec_lit, "lim": max(top_k * 3, 15)}
        if division:
            where_clauses.append("LOWER(division) = LOWER(:division)")
            params["division"] = division.strip()
        if district:
            where_clauses.append("LOWER(district) = LOWER(:district)")
            params["district"] = district.strip()
        if upazila:
            where_clauses.append("LOWER(upazila) = LOWER(:upazila)")
            params["upazila"] = upazila.strip()
        if category:
            where_clauses.append("LOWER(category) = LOWER(:category)")
            params["category"] = category.strip()
        if namespace:
            where_clauses.append("namespace = :namespace")
            params["namespace"] = namespace

        where_sql = " AND ".join(where_clauses)
        vec_sql = text(
            f"SELECT id, 1 - (embedding <=> CAST(:vec AS vector)) AS sim "
            f"FROM document_chunks WHERE {where_sql} "
            f"ORDER BY embedding <=> CAST(:vec AS vector) LIMIT :lim;"
        )
        v_rows = db.execute(vec_sql, params).fetchall()
        chunk_ids = [r[0] for r in v_rows]

        # 2. Native PostgreSQL Full-Text Search (tsvector + ts_rank_cd)
        kw_params = {**params, "qtxt": " OR ".join(query_tokens[:10]) if query_tokens else query}
        kw_sql = text(
            f"SELECT id, ts_rank_cd(search_tsv, websearch_to_tsquery('english', :qtxt)) AS kw_score "
            f"FROM document_chunks WHERE {where_sql} AND search_tsv @@ websearch_to_tsquery('english', :qtxt) "
            f"ORDER BY kw_score DESC LIMIT :lim;"
        )
        k_rows = db.execute(kw_sql, kw_params).fetchall()
        chunk_ids.extend(r[0] for r in k_rows)

        if chunk_ids:
            orm_rows = db.scalars(select(DocumentChunk).where(DocumentChunk.id.in_(set(chunk_ids)))).all()
            for r in orm_rows:
                pool_map[r.id] = _to_retrieved(r)

            for rank_idx, (cid, sim) in enumerate(v_rows, start=1):
                if cid in pool_map:
                    pool_map[cid].vector_score = round(float(sim or 0.0), 4)
                    vec_ranks[cid] = rank_idx

            for rank_idx, (cid, kscore) in enumerate(k_rows, start=1):
                if cid in pool_map:
                    pool_map[cid].keyword_score = round(float(kscore or 0.0), 4)
                    kw_ranks[cid] = rank_idx
    else:
        # SQLite fallback: Haversine spatial boost + filtered scan + Python cosine + BM25-lite
        if lat is not None and lon is not None:
            dests = db.scalars(
                select(Destination).where(Destination.latitude.is_not(None), Destination.longitude.is_not(None))
            ).all()
            for d in dests:
                d_lat = math.radians(d.latitude - lat)
                d_lon = math.radians(d.longitude - lon)
                a = (
                    math.sin(d_lat / 2) ** 2
                    + math.cos(math.radians(lat)) * math.cos(math.radians(d.latitude)) * math.sin(d_lon / 2) ** 2
                )
                dist_km = 6371.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
                if dist_km <= radius_km:
                    spatial_ids.add(d.id)

        stmt = _apply_sql_filters(
            select(DocumentChunk),
            division=division,
            district=district,
            upazila=upazila,
            category=category,
            namespace=namespace,
        )
        rows = db.scalars(stmt).all()
        scored_vec = []
        scored_kw = []
        for r in rows:
            item = _to_retrieved(r)
            pool_map[r.id] = item
            emb = r.embedding if isinstance(r.embedding, list) else []
            vsim = _cosine_sim(q_vec, emb) if emb else 0.0
            kscore = _bm25_lite_score(query_tokens, r.content)
            item.vector_score = round(vsim, 4)
            item.keyword_score = round(kscore, 4)
            scored_vec.append((r.id, vsim))
            scored_kw.append((r.id, kscore))

        scored_vec.sort(key=lambda x: x[1], reverse=True)
        scored_kw.sort(key=lambda x: x[1], reverse=True)
        for idx, (cid, _) in enumerate(scored_vec[: max(top_k * 3, 15)], start=1):
            vec_ranks[cid] = idx
        for idx, (cid, ks) in enumerate(scored_kw[: max(top_k * 3, 15)], start=1):
            if ks > 0:
                kw_ranks[cid] = idx

    # 3. Reciprocal Rank Fusion (RRF) + Spatial Boost + Confidence/Freshness Reranking
    fresh_mult = {"fresh": 1.0, "stale": 0.85, "expired": 0.65}
    for cid, item in pool_map.items():
        rrf = 0.0
        if cid in vec_ranks:
            rrf += 1.0 / (RRF_K + vec_ranks[cid])
        if cid in kw_ranks:
            rrf += 1.0 / (RRF_K + kw_ranks[cid])
        if item.destination_id and item.destination_id in spatial_ids:
            item.spatial_bonus = 0.008
            rrf += item.spatial_bonus

        # Rerank blend: RRF * freshness + modest confidence/keyword tie-breaker
        mult = fresh_mult.get(item.freshness_status, 0.9)
        exact_kw_bonus = 0.004 if item.keyword_score > 0 else 0.0
        item.rrf_score = round((rrf * mult) + (item.confidence * 0.005) + exact_kw_bonus, 6)

    # 4. Deduplicate by content_hash and sort descending
    ranked = sorted(pool_map.values(), key=lambda x: x.rrf_score, reverse=True)
    seen_hashes: set[str] = set()
    final_results: list[RetrievedChunk] = []
    for item in ranked:
        if item.content_hash in seen_hashes:
            continue
        seen_hashes.add(item.content_hash)
        final_results.append(item)
        if len(final_results) >= top_k:
            break

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return RetrievalResponse(
        query=query,
        expanded_queries=expanded,
        filters_applied={
            "division": division,
            "district": district,
            "upazila": upazila,
            "category": category,
            "namespace": namespace,
            "spatial_radius_km": radius_km if (lat is not None and lon is not None) else None,
        },
        results=final_results,
        latency_ms=elapsed_ms,
    )
