"""
Phase 10 Automated End-to-End Production Benchmark Suite:
Evaluates Intent Parsing, Verification Guard, Budget Invariants, Security Controls,
and RAG Retrieval + Abstention metrics in one auditable report.
"""

import time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from travel_intel.agents.intent import understand_travel_intent
from travel_intel.cost.calculator import BudgetRequest, calculate_trip_budget
from travel_intel.db.models import District, DocumentChunk
from travel_intel.ops.security import run_security_audit
from travel_intel.rag.evaluator import evaluate_rag_suite


def run_production_benchmark(db: Session, *, allow_remote_embeddings: bool = False) -> dict:
    """Runs multi-axis platform quality, grounding, cost, and security benchmarks."""
    t0 = time.perf_counter()

    # 1. Intent Benchmark (deterministic core)
    intent_cases = [
        ("3 days waterfall trip to Bandarban for 2 people under 12000 BDT", "bangladesh", "Bandarban", False),
        ("Dhaka to Japan 5 days with $1500 budget", "international", "Japan", False),
        ("Dhaka to Thailand 4 days and Sylhet 2 days", "mixed", None, False),
        ("Plan me a nice vacation", "unknown", None, True),
    ]
    intent_hits = 0
    for q, exp_scope, exp_dest, exp_missing in intent_cases:
        res = understand_travel_intent(q, db=db, use_llm=False)
        ok_scope = res.scope == exp_scope
        ok_dest = True if exp_dest is None else (res.destination or "").lower() == exp_dest.lower()
        ok_miss = bool(res.missing_critical_info) == exp_missing
        if ok_scope and ok_dest and ok_miss:
            intent_hits += 1
    intent_acc = round(intent_hits / len(intent_cases), 4)

    # 2. RAG Benchmark (when chunks exist in store)
    chunk_count = db.scalar(select(func.count(DocumentChunk.id))) or 0
    rag_report = (
        evaluate_rag_suite(db, k=5, allow_remote_embeddings=allow_remote_embeddings)
        if chunk_count > 0
        else {"skipped": True, "reason": "No DocumentChunk rows in current database."}
    )

    # 3. Budget Math & Provenance Invariant Benchmark
    dist_cnt = db.scalar(select(func.count(District.id))) or 0
    target = "Bandarban" if dist_cnt > 0 else "Thailand"
    budget_res = calculate_trip_budget(
        db,
        BudgetRequest(
            origin="Dhaka",
            destination=target,
            duration_days=3,
            travelers_count=2,
            travel_style="standard",
            allow_live_fx=False,
        ),
    )
    budget_ok = (
        abs(budget_res["per_person_bdt"] * 2 - budget_res["group_total_bdt"]) < 1.0
        and "live_quoted" not in budget_res["provenance_breakdown_bdt"]
    )

    # 4. Security Audit
    sec_report = run_security_audit(db)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "status": "passed" if (intent_acc >= 0.9 and budget_ok and sec_report["overall_passed"]) else "attention_needed",
        "elapsed_ms": elapsed_ms,
        "intent_benchmark": {
            "cases": len(intent_cases),
            "accuracy": intent_acc,
        },
        "rag_benchmark": rag_report,
        "budget_invariant_passed": budget_ok,
        "security_audit": sec_report,
    }


if __name__ == "__main__":
    import json
    from travel_intel.db.session import get_session_factory

    with get_session_factory()() as session:
        print(json.dumps(run_production_benchmark(session, allow_remote_embeddings=False), indent=2))
