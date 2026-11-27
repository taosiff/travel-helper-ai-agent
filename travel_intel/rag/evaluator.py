"""
Phase 4 RAG Retrieval & Abstention Evaluator:
Computes standard Information Retrieval metrics across benchmark travel cases:
- Recall@K
- Precision@K
- MRR (Mean Reciprocal Rank)
- NDCG@K (Normalized Discounted Cumulative Gain)
- Abstention Accuracy (precision on out-of-corpus / unresearched queries)
- Average Retrieval Latency (ms)
"""

import math
from typing import Optional

from sqlalchemy.orm import Session

from travel_intel.rag.qa import answer_travel_question
from travel_intel.rag.retriever import RetrievedChunk, hybrid_retrieve

DEFAULT_BD_EVAL_CASES: list[dict] = [
    {
        "query": "Jaflong river stone hills in Sylhet",
        "district": "Sylhet",
        "expected_terms": ["jaflong"],
        "should_abstain": False,
    },
    {
        "query": "Ratargul swamp forest in Gowainghat",
        "district": "Sylhet",
        "expected_terms": ["ratargul"],
        "should_abstain": False,
    },
    {
        "query": "Jadipai Waterfall trek in Bandarban",
        "district": "Bandarban",
        "expected_terms": ["jadipai"],
        "should_abstain": False,
    },
    {
        "query": "Keokradong peak Bandarban",
        "district": "Bandarban",
        "expected_terms": ["keokradong"],
        "should_abstain": False,
    },
    {
        "query": "Undersea nuclear submarine timetable in Antarctica",
        "expected_terms": [],
        "should_abstain": True,
    },
]


def _is_chunk_relevant(chunk: RetrievedChunk, expected_terms: list[str]) -> bool:
    if not expected_terms:
        return False
    blob = " ".join([
        chunk.content or "",
        chunk.source_title or "",
        chunk.district or "",
        chunk.upazila or "",
    ]).lower()
    return any(term.lower() in blob for term in expected_terms)


def _dcg(relevances: list[int]) -> float:
    return sum(
        (2**rel - 1) / math.log2(idx + 2)
        for idx, rel in enumerate(relevances)
    )


def evaluate_rag_suite(
    db: Session,
    cases: Optional[list[dict]] = None,
    k: int = 5,
    allow_remote_embeddings: bool = False,
) -> dict:
    """
    Evaluates Hybrid Geo-RAG retrieval quality & strict abstention accuracy over a test suite.
    """
    eval_cases = cases if cases is not None else DEFAULT_BD_EVAL_CASES
    if not eval_cases:
        return {
            "total_cases": 0,
            "retrieval_cases": 0,
            "recall_at_k": 0.0,
            "precision_at_k": 0.0,
            "mrr": 0.0,
            "ndcg_at_k": 0.0,
            "abstention_accuracy": 0.0,
            "avg_latency_ms": 0.0,
            "per_case": [],
        }

    recalls: list[float] = []
    precisions: list[float] = []
    reciprocal_ranks: list[float] = []
    ndcgs: list[float] = []
    abstention_matches: list[bool] = []
    latencies: list[float] = []
    per_case: list[dict] = []

    for case in eval_cases:
        query = case["query"]
        expected_terms = case.get("expected_terms") or []
        should_abstain = bool(case.get("should_abstain", False))
        division = case.get("division")
        district = case.get("district")
        upazila = case.get("upazila")
        category = case.get("category")

        ret = hybrid_retrieve(
            db,
            query=query,
            top_k=k,
            division=division,
            district=district,
            upazila=upazila,
            category=category,
            allow_remote_embeddings=allow_remote_embeddings,
        )
        latencies.append(ret.latency_ms)

        qa_res = answer_travel_question(
            db,
            query=query,
            division=division,
            district=district,
            upazila=upazila,
            category=category,
            top_k=k,
            use_llm=False,
            allow_remote_embeddings=allow_remote_embeddings,
        )
        predicted_abstain = bool(qa_res["abstained"])
        abstention_ok = predicted_abstain == should_abstain
        abstention_matches.append(abstention_ok)

        case_report = {
            "query": query,
            "should_abstain": should_abstain,
            "predicted_abstained": predicted_abstain,
            "abstention_correct": abstention_ok,
            "retrieved_count": len(ret.results),
            "latency_ms": ret.latency_ms,
        }

        if not should_abstain and expected_terms:
            relevances = [1 if _is_chunk_relevant(c, expected_terms) else 0 for c in ret.results]
            rel_hits = sum(relevances)

            # Hit-based Recall@K (whether expected evidence appears in top-K)
            recall_k = 1.0 if rel_hits > 0 else 0.0
            precision_k = (rel_hits / len(ret.results)) if ret.results else 0.0

            first_rel_rank = next((idx + 1 for idx, r in enumerate(relevances) if r == 1), None)
            rr = (1.0 / first_rel_rank) if first_rel_rank is not None else 0.0

            ideal_rels = sorted(relevances, reverse=True)
            idcg = _dcg(ideal_rels)
            ndcg_k = (_dcg(relevances) / idcg) if idcg > 0 else 0.0

            recalls.append(recall_k)
            precisions.append(precision_k)
            reciprocal_ranks.append(rr)
            ndcgs.append(ndcg_k)

            case_report.update({
                "recall_at_k": round(recall_k, 4),
                "precision_at_k": round(precision_k, 4),
                "reciprocal_rank": round(rr, 4),
                "ndcg_at_k": round(ndcg_k, 4),
            })

        per_case.append(case_report)

    def _mean(vals: list[float]) -> float:
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    return {
        "k": k,
        "total_cases": len(eval_cases),
        "retrieval_cases": len(recalls),
        "recall_at_k": _mean(recalls),
        "precision_at_k": _mean(precisions),
        "mrr": _mean(reciprocal_ranks),
        "ndcg_at_k": _mean(ndcgs),
        "abstention_accuracy": round(sum(1 for x in abstention_matches if x) / len(abstention_matches), 4),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "per_case": per_case,
    }
