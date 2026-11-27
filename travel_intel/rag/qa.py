"""
Phase 4 Evidence-Cited RAG Question Answering with Strict Abstention:
- Retrieves via Hybrid Geo-RAG (pgvector + PostgreSQL tsvector BM25 + PostGIS spatial + RRF)
- Enforces strict abstention when verified evidence is absent or off-topic
- Synthesizes concise answers via Groq/Gemini (with deterministic extractive fallback)
- Always returns numbered provenance citations (title, URL, location, confidence, freshness)
"""

import logging
import re
from typing import Optional

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy.orm import Session

from travel_intel.config import get_settings
from travel_intel.rag.retriever import RetrievedChunk, hybrid_retrieve

logger = logging.getLogger("travel_intel.rag.qa")

_STOPWORDS = {
    "what", "where", "when", "which", "who", "whom", "whose", "why", "how",
    "the", "and", "for", "with", "from", "into", "onto", "upon", "about",
    "are", "was", "were", "been", "being", "have", "has", "had", "does", "did",
    "can", "could", "should", "would", "will", "shall", "may", "might",
    "there", "their", "they", "them", "this", "that", "these", "those",
    "tell", "show", "give", "find", "list", "know", "need", "want", "please",
    "some", "any", "all", "more", "most", "much", "many", "very",
}

_GENERIC_TRAVEL_TERMS = {
    "travel", "trip", "trips", "tour", "tourism", "tourist", "visit", "visiting",
    "place", "places", "attraction", "attractions", "destination", "destinations",
    "spot", "spots", "sight", "sights", "best", "top", "famous", "popular",
    "good", "nice", "guide", "info", "information", "details", "explore",
    "bangladesh", "division", "district", "upazila", "union", "area", "region",
}

# Common place names so geo-only queries (e.g., "places in Bandarban") are not treated as missing exotic topics
_KNOWN_GEO_WORDS = {
    "dhaka", "chattogram", "chittagong", "sylhet", "rajshahi", "khulna",
    "barishal", "barisal", "rangpur", "mymensingh", "bandarban", "rangamati",
    "khagrachhari", "coxs", "bazar", "sunamganj", "moulvibazar", "habiganj",
    "netrokona", "bogura", "comilla", "cumilla", "gazipur", "narayanganj",
}


def _tokenize_terms(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9\u0980-\u09ff]{3,}", text.lower())
    return [t for t in tokens if t not in _STOPWORDS]


def _chunk_searchable_text(chunk: RetrievedChunk) -> str:
    parts = [
        chunk.content or "",
        chunk.source_title or "",
        chunk.division or "",
        chunk.district or "",
        chunk.upazila or "",
        chunk.union_name or "",
        chunk.category or "",
    ]
    return " ".join(parts).lower()


def _evaluate_evidence_sufficiency(
    query: str,
    results: list[RetrievedChunk],
) -> tuple[bool, list[RetrievedChunk], str]:
    """
    Determines whether retrieved chunks provide sufficient, grounded evidence.
    Strict abstention rules:
    1. No chunks returned -> abstain.
    2. If query asks about specific subject words (non-generic, non-geo) and NONE of them
       appear in the retrieved evidence AND semantic similarity is low -> abstain.
    3. At least one chunk must have lexical/BM25 relevance or high vector similarity.
    """
    if not results:
        return False, [], "No indexed travel evidence matched the requested location or filters."

    meaningful_terms = _tokenize_terms(query)
    specific_terms = [
        t for t in meaningful_terms
        if t not in _GENERIC_TRAVEL_TERMS and t not in _KNOWN_GEO_WORDS
    ]

    supported: list[RetrievedChunk] = []
    matched_specific_terms: set[str] = set()

    for chunk in results:
        blob = _chunk_searchable_text(chunk)
        term_hits = [t for t in meaningful_terms if t in blob]
        spec_hits = [t for t in specific_terms if t in blob]
        matched_specific_terms.update(spec_hits)

        has_kw_or_lex = chunk.keyword_score > 0.0 or len(term_hits) > 0
        has_strong_vec = chunk.vector_score >= 0.72

        if has_kw_or_lex or has_strong_vec:
            supported.append(chunk)

    if not supported:
        return (
            False,
            [],
            "Retrieved records had insufficient lexical or semantic relevance to support a verified answer.",
        )

    top_vec = max(c.vector_score for c in results)
    top_kw = max(c.keyword_score for c in results)

    # Guard against queries asking about off-corpus subjects combined with a known district name
    # (e.g., "submarine ticket price in Antarctica" or "rocket launchpad in Sylhet").
    if specific_terms and not matched_specific_terms and top_vec < 0.75:
        return (
            False,
            [],
            f"No verified evidence found covering: {', '.join(specific_terms[:5])}.",
        )

    if top_kw == 0.0 and top_vec < 0.25 and not matched_specific_terms:
        return (
            False,
            [],
            "Evidence confidence fell below strict grounding threshold.",
        )

    return True, supported, "Grounded evidence verified."


def _format_citations(chunks: list[RetrievedChunk]) -> list[dict]:
    citations = []
    for idx, c in enumerate(chunks, start=1):
        snippet = (c.content or "").strip()
        if len(snippet) > 260:
            snippet = snippet[:257].rstrip() + "..."
        citations.append({
            "ref": idx,
            "chunk_id": c.chunk_id,
            "document_id": c.document_id,
            "source_title": c.source_title or c.source_domain,
            "source_url": c.source_url,
            "source_domain": c.source_domain,
            "country": c.country,
            "division": c.division,
            "district": c.district,
            "upazila": c.upazila,
            "union_name": c.union_name,
            "category": c.category,
            "confidence": round(float(c.confidence), 3),
            "freshness_status": c.freshness_status,
            "rrf_score": c.rrf_score,
            "snippet": snippet,
        })
    return citations


def _build_extractive_answer(query: str, chunks: list[RetrievedChunk]) -> str:
    """Deterministic grounded answer using retrieved snippets and numbered [n] citations."""
    lines = ["Based on verified records in the TravelIntel knowledge base:"]
    for idx, c in enumerate(chunks[:3], start=1):
        # Strip leading contextual bracket header for cleaner reading if present
        body = re.sub(r"^\[[^\]]+\]\s*", "", (c.content or "").strip())
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]
        excerpt = " ".join(sentences[:2]) if sentences else body[:240]
        if len(excerpt) > 280:
            excerpt = excerpt[:277].rstrip() + "..."
        loc_parts = [p for p in (c.upazila, c.district, c.division) if p]
        loc_str = f" ({', '.join(loc_parts)})" if loc_parts else ""
        lines.append(f"- {excerpt}{loc_str} [{idx}]")
    lines.append(
        "Note: Only facts present in cited sources above are reported; unverified pricing or schedules are omitted."
    )
    return "\n".join(lines)


def _synthesize_with_llm(query: str, chunks: list[RetrievedChunk]) -> tuple[Optional[str], str]:
    """Synthesizes an evidence-cited answer using Groq primary or Gemini fallback."""
    settings = get_settings()
    if not settings.has_groq and not settings.has_gemini:
        return None, "extractive_fallback"

    context_blocks = []
    for idx, c in enumerate(chunks[:5], start=1):
        loc = ", ".join([p for p in (c.upazila, c.district, c.division, c.country) if p])
        context_blocks.append(
            f"[{idx}] Title: {c.source_title or c.source_domain} | Location: {loc} | "
            f"Confidence: {c.confidence:.2f} | URL: {c.source_url}\n{c.content}"
        )

    system_prompt = (
        "You are TravelIntel BD's factual RAG responder. Answer the user's travel question "
        "STRICTLY using only the numbered evidence snippets below. "
        "Cite sources inline as [1], [2], etc. "
        "If exact fees, timings, or routes are missing from the snippets, explicitly state that "
        "those details are unverified/unknown rather than guessing."
    )
    user_prompt = (
        f"Question: {query}\n\nVerified Evidence:\n" + "\n\n".join(context_blocks)
    )

    if settings.has_groq:
        try:
            from langchain_groq import ChatGroq

            llm = ChatGroq(
                model="openai/gpt-oss-20b",
                api_key=settings.groq_api_key,
                temperature=0.1,
                max_retries=0,
            )
            res = llm.invoke([SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)])
            text = str(res.content).strip()
            if text:
                return text, "groq:openai/gpt-oss-20b"
        except Exception as exc:
            logger.warning("Groq synthesis failed cleanly: %s", exc)

    if settings.has_gemini:
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            llm = ChatGoogleGenerativeAI(
                model="gemini-3.5-flash-lite",
                google_api_key=settings.effective_gemini_key,
                temperature=0.1,
                max_retries=0,
            )
            res = llm.invoke([SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]).content
            text = (
                "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in res).strip()
                if isinstance(res, list)
                else str(res).strip()
            )
            if text:
                return text, "gemini:gemini-3.5-flash-lite"
        except Exception as exc:
            logger.warning("Gemini synthesis failed cleanly: %s", exc)

    return None, "extractive_fallback"


def answer_travel_question(
    db: Session,
    query: str,
    *,
    division: Optional[str] = None,
    district: Optional[str] = None,
    upazila: Optional[str] = None,
    category: Optional[str] = None,
    namespace: Optional[str] = None,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
    radius_km: float = 40.0,
    top_k: int = 5,
    use_llm: bool = True,
    allow_remote_embeddings: bool = True,
) -> dict:
    """
    Executes Hybrid Geo-RAG retrieval + strict abstention guard + evidence-cited response.
    """
    retrieval = hybrid_retrieve(
        db,
        query=query,
        top_k=top_k,
        division=division,
        district=district,
        upazila=upazila,
        category=category,
        namespace=namespace,
        lat=lat,
        lon=lon,
        radius_km=radius_km,
        allow_remote_embeddings=allow_remote_embeddings,
    )

    is_sufficient, grounded_chunks, reason = _evaluate_evidence_sufficiency(
        query, retrieval.results
    )
    if not is_sufficient:
        return {
            "query": query,
            "abstained": True,
            "abstention_reason": reason,
            "answer": (
                "Insufficient verified information in the TravelIntel knowledge base to answer "
                f"this query reliably. ({reason})"
            ),
            "citations": [],
            "evidence_count": 0,
            "filters_applied": retrieval.filters_applied,
            "expanded_queries": retrieval.expanded_queries,
            "retrieval_latency_ms": retrieval.latency_ms,
            "provider": "abstention_guard",
        }

    citations = _format_citations(grounded_chunks)
    answer_text: Optional[str] = None
    provider = "extractive_fallback"

    if use_llm:
        answer_text, provider = _synthesize_with_llm(query, grounded_chunks)

    if not answer_text:
        answer_text = _build_extractive_answer(query, grounded_chunks)
        provider = "extractive_fallback"

    return {
        "query": query,
        "abstained": False,
        "abstention_reason": None,
        "answer": answer_text,
        "citations": citations,
        "evidence_count": len(citations),
        "filters_applied": retrieval.filters_applied,
        "expanded_queries": retrieval.expanded_queries,
        "retrieval_latency_ms": retrieval.latency_ms,
        "provider": provider,
    }
