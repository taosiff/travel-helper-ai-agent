"""
Phase 4 Hybrid Geo-RAG API Endpoints:
- POST /api/v1/rag/index    -> Chunk & embed extracted documents into pgvector/FTS store
- POST /api/v1/rag/search   -> Hybrid Geo-RAG search (Vector + BM25 + Geo Filter + Spatial RRF)
- POST /api/v1/rag/ask      -> Evidence-cited travel QA with strict abstention guard
- POST /api/v1/rag/evaluate -> Benchmark Recall@K, Precision@K, MRR, NDCG@K & abstention accuracy
"""

from typing import Callable, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from travel_intel.rag.evaluator import evaluate_rag_suite
from travel_intel.rag.indexer import index_extracted_documents
from travel_intel.rag.qa import answer_travel_question
from travel_intel.rag.retriever import hybrid_retrieve


class RagIndexRequest(BaseModel):
    doc_ids: Optional[list[int]] = None
    reindex: bool = False
    allow_remote_embeddings: bool = True


class RagSearchRequest(BaseModel):
    query: str = Field(min_length=2)
    top_k: int = Field(default=6, ge=1, le=20)
    division: Optional[str] = None
    district: Optional[str] = None
    upazila: Optional[str] = None
    category: Optional[str] = None
    namespace: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    radius_km: float = Field(default=40.0, ge=1.0, le=300.0)
    allow_remote_embeddings: bool = True


class RagAskRequest(RagSearchRequest):
    use_llm: bool = True


class RagEvalCase(BaseModel):
    query: str = Field(min_length=2)
    expected_terms: list[str] = Field(default_factory=list)
    should_abstain: bool = False
    division: Optional[str] = None
    district: Optional[str] = None
    upazila: Optional[str] = None
    category: Optional[str] = None


class RagEvaluateRequest(BaseModel):
    cases: Optional[list[RagEvalCase]] = None
    k: int = Field(default=5, ge=1, le=20)
    allow_remote_embeddings: bool = False


def create_rag_router(get_db_dep: Callable) -> APIRouter:
    router = APIRouter(prefix="/api/v1/rag", tags=["Hybrid Geo-RAG"])

    @router.post("/index")
    async def rag_index(payload: RagIndexRequest, db: Session = Depends(get_db_dep)):
        return index_extracted_documents(
            db,
            doc_ids=payload.doc_ids,
            reindex=payload.reindex,
            allow_remote_embeddings=payload.allow_remote_embeddings,
        )

    @router.post("/search")
    async def rag_search(payload: RagSearchRequest, db: Session = Depends(get_db_dep)):
        res = hybrid_retrieve(
            db,
            query=payload.query,
            top_k=payload.top_k,
            division=payload.division,
            district=payload.district,
            upazila=payload.upazila,
            category=payload.category,
            namespace=payload.namespace,
            lat=payload.lat,
            lon=payload.lon,
            radius_km=payload.radius_km,
            allow_remote_embeddings=payload.allow_remote_embeddings,
        )
        return {
            "query": res.query,
            "expanded_queries": res.expanded_queries,
            "filters_applied": res.filters_applied,
            "latency_ms": res.latency_ms,
            "count": len(res.results),
            "results": [
                {
                    "chunk_id": r.chunk_id,
                    "document_id": r.document_id,
                    "source_title": r.source_title,
                    "source_url": r.source_url,
                    "source_domain": r.source_domain,
                    "division": r.division,
                    "district": r.district,
                    "upazila": r.upazila,
                    "category": r.category,
                    "confidence": r.confidence,
                    "freshness_status": r.freshness_status,
                    "vector_score": r.vector_score,
                    "keyword_score": r.keyword_score,
                    "spatial_bonus": r.spatial_bonus,
                    "rrf_score": r.rrf_score,
                    "content": r.content,
                }
                for r in res.results
            ],
        }

    @router.post("/ask")
    async def rag_ask(payload: RagAskRequest, db: Session = Depends(get_db_dep)):
        return answer_travel_question(
            db,
            query=payload.query,
            division=payload.division,
            district=payload.district,
            upazila=payload.upazila,
            category=payload.category,
            namespace=payload.namespace,
            lat=payload.lat,
            lon=payload.lon,
            radius_km=payload.radius_km,
            top_k=payload.top_k,
            use_llm=payload.use_llm,
            allow_remote_embeddings=payload.allow_remote_embeddings,
        )

    @router.post("/evaluate")
    async def rag_evaluate(payload: RagEvaluateRequest, db: Session = Depends(get_db_dep)):
        cases = [c.model_dump() for c in payload.cases] if payload.cases else None
        return evaluate_rag_suite(
            db,
            cases=cases,
            k=payload.k,
            allow_remote_embeddings=payload.allow_remote_embeddings,
        )

    return router
