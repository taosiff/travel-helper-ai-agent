"""
Phase 4 Contextual Document Chunker & Neon pgvector Indexer:
- Builds contextualized chunks prepended with full geographic hierarchy & destination metadata
- Populates all Section 4.5 metadata fields on DocumentChunk
- Generates 768-dim Gemini embeddings (`gemini-embedding-001`) with resilient fallback
"""

import hashlib
import logging
import math
import os
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlparse

from langchain_text_splitters import RecursiveCharacterTextSplitter
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from travel_intel.config import get_settings
from travel_intel.db.models import (
    Country,
    Destination,
    DestinationCategory,
    District,
    Division,
    DocumentChunk,
    EvidenceRecord,
    ExtractedDocument,
    Union,
    Upazila,
)

logger = logging.getLogger("travel_intel.rag.indexer")


def deterministic_hash_embedding(text: str, dim: int = 768) -> list[float]:
    """Normalized trigram+token hash embedding fallback for offline tests/quota safety."""
    vec = [0.0] * dim
    tokens = text.lower().split()
    if not tokens:
        vec[0] = 1.0
        return vec
    for tok in tokens:
        h = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(h[:4], "big") % dim
        sign = 1.0 if (h[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def generate_embeddings(texts: list[str], allow_remote: bool = True) -> list[list[float]]:
    """Generates 768-dim embeddings using Google gemini-embedding-001 or deterministic fallback."""
    if not texts:
        return []
    settings = get_settings()
    if allow_remote and settings.has_gemini:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=settings.effective_gemini_key)
            all_vecs: list[list[float]] = []
            # Batch in groups of 20 for API limits
            for i in range(0, len(texts), 20):
                batch = texts[i : i + 20]
                res = client.models.embed_content(
                    model=settings.embedding_model,
                    contents=batch,
                    config=types.EmbedContentConfig(output_dimensionality=settings.embedding_dim),
                )
                all_vecs.extend(list(e.values) for e in res.embeddings)
            return all_vecs
        except Exception as exc:
            logger.warning("Gemini embedding fallback triggered: %s", exc)
    return [deterministic_hash_embedding(t, dim=settings.embedding_dim) for t in texts]


def _resolve_doc_geo_context(db: Session, doc: ExtractedDocument) -> dict:
    """Resolves linked Destination and its Country -> Division -> District -> Upazila -> Union names."""
    ev = db.scalar(select(EvidenceRecord).where(EvidenceRecord.document_id == doc.id))
    dest = db.scalar(select(Destination).where(Destination.id == ev.destination_id)) if ev and ev.destination_id else None

    ctx = {
        "destination_id": dest.id if dest else None,
        "destination_name": dest.name_en if dest else None,
        "country": "Bangladesh",
        "division": None,
        "district": None,
        "upazila": None,
        "union_name": None,
        "category": None,
        "confidence": dest.confidence_score if dest else 0.5,
        "last_verified_at": dest.last_verified_at if dest else None,
        "is_hidden_gem": dest.is_hidden_gem if dest else False,
    }
    if dest:
        c = db.scalar(select(Country).where(Country.id == dest.country_id))
        if c:
            ctx["country"] = c.name_en
        if dest.division_id:
            d = db.scalar(select(Division).where(Division.id == dest.division_id))
            ctx["division"] = d.name_en if d else None
        if dest.district_id:
            dt = db.scalar(select(District).where(District.id == dest.district_id))
            ctx["district"] = dt.name_en if dt else None
        if dest.upazila_id:
            u = db.scalar(select(Upazila).where(Upazila.id == dest.upazila_id))
            ctx["upazila"] = u.name_en if u else None
        if dest.union_id:
            un = db.scalar(select(Union).where(Union.id == dest.union_id))
            ctx["union_name"] = un.name_en if un else None
        if dest.category_id:
            cat = db.scalar(select(DestinationCategory).where(DestinationCategory.id == dest.category_id))
            ctx["category"] = cat.slug if cat else None
    return ctx


def index_extracted_documents(
    db: Session,
    doc_ids: Optional[list[int]] = None,
    reindex: bool = False,
    allow_remote_embeddings: bool = True,
) -> dict:
    """
    Chunks ExtractedDocument rows contextually and indexes them into document_chunks
    with Section 4.5 metadata and 768-dim pgvector embeddings.
    """
    stmt = select(ExtractedDocument)
    if doc_ids:
        stmt = stmt.where(ExtractedDocument.id.in_(doc_ids))
    docs = db.scalars(stmt.order_by(ExtractedDocument.id)).all()

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=650,
        chunk_overlap=100,
        separators=["\n\n", "\n", ". ", " ", ""],
    )

    docs_indexed = 0
    chunks_created = 0
    chunks_skipped = 0

    for doc in docs:
        existing_count = db.scalar(select(func.count(DocumentChunk.id)).where(DocumentChunk.document_id == doc.id)) or 0
        if existing_count > 0 and not reindex:
            chunks_skipped += existing_count
            continue

        if reindex and existing_count > 0:
            db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == doc.id))

        ctx = _resolve_doc_geo_context(db, doc)
        geo_parts = [p for p in [ctx["country"], ctx["division"], ctx["district"], ctx["upazila"], ctx["union_name"]] if p]
        geo_breadcrumb = " > ".join(geo_parts)
        header_prefix = f"[{geo_breadcrumb}"
        if ctx["destination_name"]:
            header_prefix += f" | Destination: {ctx['destination_name']}"
        if ctx["category"]:
            header_prefix += f" | Category: {ctx['category']}"
        header_prefix += "]"

        raw_chunks = [c.strip() for c in splitter.split_text(doc.cleaned_text) if len(c.strip()) > 30]
        if not raw_chunks:
            continue

        contextual_texts = [f"{header_prefix}\n{chunk}" for chunk in raw_chunks]
        embeddings = generate_embeddings(contextual_texts, allow_remote=allow_remote_embeddings)
        domain = urlparse(doc.source_url).netloc.lower().lstrip("www.") or "unknown"
        namespace = (
            "bangladesh_hidden_destinations"
            if ctx["is_hidden_gem"]
            else ("bangladesh_destinations" if ctx["country"] == "Bangladesh" else "international_destinations")
        )
        info_type = "official" if ("wikipedia.org" in domain or "openstreetmap.org" in domain or domain.endswith(".gov.bd")) else "guide"

        for i, (text_val, emb) in enumerate(zip(contextual_texts, embeddings)):
            chash = hashlib.sha256(text_val.encode("utf-8")).hexdigest()
            chunk_row = DocumentChunk(
                document_id=doc.id,
                chunk_index=i,
                namespace=namespace,
                content=text_val,
                embedding=emb,
                source_url=doc.source_url,
                source_domain=domain,
                source_title=doc.source_title,
                author=doc.author,
                publication_date=doc.publication_date,
                retrieved_at=doc.retrieved_at or datetime.now(timezone.utc),
                last_verified_at=ctx["last_verified_at"],
                country=ctx["country"],
                division=ctx["division"],
                district=ctx["district"],
                upazila=ctx["upazila"],
                union_name=ctx["union_name"],
                destination_id=ctx["destination_id"],
                category=ctx["category"],
                information_type=info_type,
                confidence=ctx["confidence"],
                language="en",
                extraction_method=doc.extraction_method,
                content_hash=chash,
                freshness_status="fresh",
            )
            db.add(chunk_row)
            chunks_created += 1

        docs_indexed += 1

    db.commit()
    total_chunks = db.scalar(select(func.count(DocumentChunk.id))) or 0
    return {
        "documents_indexed": docs_indexed,
        "chunks_created": chunks_created,
        "chunks_skipped_existing": chunks_skipped,
        "total_chunks_in_store": total_chunks,
    }
