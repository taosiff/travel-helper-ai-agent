"""
Master Orchestrator Agent (Section 2.1) using LangGraph StateGraph:
Workflow:
  START
    -> classify_intent (Intent Understanding Agent)
    -> conditional routing:
         - if critical information is missing -> finalize_clarification -> END (avoids wasted LLM/API calls)
         - else -> dispatch_research (selective execution of BD/Global/Hidden/Blog/Web agents + RAG)
                -> verify_results (Verification Agent)
                -> consolidate_response (Evidence-cited synthesis) -> END
"""

import time
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from travel_intel.agents.intent import understand_travel_intent
from travel_intel.agents.llm_client import invoke_agent_llm
from travel_intel.agents.researchers import (
    run_bangladesh_research,
    run_global_research,
    run_hidden_discovery,
    run_travel_blog_research,
    run_website_inspection,
)
from travel_intel.agents.schemas import (
    AgentTraceEntry,
    BlogReport,
    OrchestratorRequest,
    OrchestratorResponse,
    ResearchFinding,
    VerificationReport,
    WebsiteInspectionReport,
)
from travel_intel.agents.verifier import run_verification_agent
from travel_intel.schemas import TravelIntentSchema


class _GraphState(TypedDict, total=False):
    request: OrchestratorRequest
    intent: TravelIntentSchema
    needs_clarification: bool
    clarification_questions: list[str]
    findings: list[ResearchFinding]
    hidden_gems: list[ResearchFinding]
    blog_reports: list[BlogReport]
    inspected_websites: list[WebsiteInspectionReport]
    citations: list[dict]
    verification_report: VerificationReport
    answer: str
    trace: list[AgentTraceEntry]


def _build_clarification_questions(intent: TravelIntentSchema) -> list[str]:
    questions = []
    if "destination_or_region" in intent.missing_critical_info:
        questions.append(
            "Which destination, district in Bangladesh, or country are you interested in visiting?"
        )
    if intent.duration_days is None and not intent.desired_scenery:
        questions.append(
            "How many days do you plan to travel, and what type of scenery (waterfalls, hills, beaches, heritage) do you prefer?"
        )
    return questions[:2]


def _deterministic_consolidated_answer(state: _GraphState) -> str:
    intent: TravelIntentSchema = state["intent"]
    findings: list[ResearchFinding] = state.get("findings") or []
    hidden: list[ResearchFinding] = state.get("hidden_gems") or []
    blogs: list[BlogReport] = state.get("blog_reports") or []
    vrep: VerificationReport = state.get("verification_report") or VerificationReport()

    if not findings and not hidden and not blogs:
        target = intent.destination or "your requested area"
        return (
            f"No verified records were found in the TravelIntel knowledge base for {target}. "
            "You can trigger live district research or enable `auto_research=True` / `allow_network=True` "
            "to discover and verify authoritative sources."
        )

    lines = [
        f"Travel Intelligence Summary (Scope: {intent.scope.title()}"
        + (f" | Destination: {intent.destination}" if intent.destination else "")
        + "):"
    ]
    if findings:
        lines.append("\nDestinations & Verified Facts:")
        for idx, f in enumerate(findings[:5], start=1):
            loc = ", ".join(p for p in (f.upazila, f.district, f.division, f.country) if p)
            ev_tag = f" [Sources: {', '.join(f.evidence_urls[:2])}]" if f.evidence_urls else " [No source URL recorded]"
            unk = f" (Unknown: {', '.join(f.unknown_fields)})" if f.unknown_fields else ""
            lines.append(
                f"{idx}. {f.name_en} ({loc}) — status={f.discovery_status}, confidence={f.confidence:.2f}: "
                f"{f.summary[:180]}{ev_tag}{unk}"
            )

    if hidden:
        lines.append("\nLesser-Known / Hidden Gem Candidates (discovery status preserved):")
        for h in hidden[:4]:
            lines.append(f"- {h.name_en} ({h.district or h.country}) [{h.discovery_status}]")

    if blogs:
        lines.append("\nTravel Blog Experiences (for practical context only):")
        for b in blogs[:3]:
            lines.append(f"- {b.title} ({b.url}) — {b.caveat}")

    if vrep.time_sensitive_warnings:
        lines.append("\nVerification & Time-Sensitive Notices:")
        for w in vrep.time_sensitive_warnings:
            lines.append(f"- {w}")

    return "\n".join(lines)


def run_travel_orchestrator(db: Session, request: OrchestratorRequest) -> OrchestratorResponse:
    """
    Executes the hierarchical LangGraph multi-agent pipeline for a travel query.
    """
    t_total = time.perf_counter()

    def node_classify_intent(state: _GraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        req = state["request"]
        intent = understand_travel_intent(
            req.query,
            db=db,
            default_origin=req.origin,
            use_llm=req.use_llm,
        )
        # Do not short-circuit if the user supplied an explicit URL to inspect
        needs_clar = bool(intent.missing_critical_info) and not bool(req.target_url)
        questions = _build_clarification_questions(intent) if needs_clar else []
        entry = AgentTraceEntry(
            agent_name="intent_understanding_agent",
            status="ok",
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            summary=f"scope={intent.scope}, destination={intent.destination}, missing={intent.missing_critical_info}",
        )
        return {
            "intent": intent,
            "needs_clarification": needs_clar,
            "clarification_questions": questions,
            "trace": [*(state.get("trace") or []), entry],
        }

    def route_after_intent(state: _GraphState) -> Literal["clarify", "research"]:
        return "clarify" if state.get("needs_clarification") else "research"

    def node_finalize_clarification(state: _GraphState) -> dict[str, Any]:
        qs = state.get("clarification_questions") or []
        msg = "To provide accurate, verified travel intelligence without guessing, please clarify:\n" + "\n".join(
            f"- {q}" for q in qs
        )
        entry = AgentTraceEntry(
            agent_name="master_orchestrator",
            status="ok",
            latency_ms=0.0,
            summary="Stopped early for essential user clarification (saved downstream agent/LLM calls).",
        )
        return {
            "answer": msg,
            "findings": [],
            "hidden_gems": [],
            "blog_reports": [],
            "inspected_websites": [],
            "citations": [],
            "verification_report": VerificationReport(),
            "trace": [*(state.get("trace") or []), entry],
        }

    def node_dispatch_research(state: _GraphState) -> dict[str, Any]:
        req = state["request"]
        intent = state["intent"]
        trace = list(state.get("trace") or [])
        lower_q = req.query.lower()

        findings: list[ResearchFinding] = []
        hidden_gems: list[ResearchFinding] = []
        blog_reports: list[BlogReport] = []
        inspected_sites: list[WebsiteInspectionReport] = []
        citations: list[dict] = []

        # 1. Website Inspection Agent (if explicit URL provided)
        if req.target_url:
            t0 = time.perf_counter()
            try:
                inspected_sites = run_website_inspection(db, [req.target_url], allow_network=req.allow_network)
                trace.append(AgentTraceEntry(
                    agent_name="website_inspection_agent",
                    status="ok",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    summary=f"Inspected {len(inspected_sites)} URL(s).",
                ))
            except Exception as exc:
                trace.append(AgentTraceEntry(
                    agent_name="website_inspection_agent",
                    status="error",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    error=str(exc),
                ))

        # 2. Bangladesh Research Agent
        if intent.scope in ("bangladesh", "mixed", "unknown"):
            t0 = time.perf_counter()
            try:
                bd_findings, bd_cites = run_bangladesh_research(
                    db,
                    req.query,
                    intent,
                    auto_research=True,  # ALWAYS enable auto-research for missing data
                    allow_remote_embeddings=req.allow_remote_embeddings,
                )
                findings.extend(bd_findings)
                citations.extend(bd_cites)
                trace.append(AgentTraceEntry(
                    agent_name="bangladesh_research_agent",
                    status="ok",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    summary=f"Returned {len(bd_findings)} BD finding(s) and {len(bd_cites)} citation(s).",
                ))
            except Exception as exc:
                trace.append(AgentTraceEntry(
                    agent_name="bangladesh_research_agent",
                    status="error",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    error=str(exc),
                ))

        # 3. Global Research Agent
        if intent.scope in ("international", "mixed"):
            t0 = time.perf_counter()
            try:
                gl_findings, gl_cites = run_global_research(
                    db,
                    req.query,
                    intent,
                    allow_network=req.allow_network,
                    allow_remote_embeddings=req.allow_remote_embeddings,
                )
                findings.extend(gl_findings)
                citations.extend(gl_cites)
                trace.append(AgentTraceEntry(
                    agent_name="global_research_agent",
                    status="ok",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    summary=f"Returned {len(gl_findings)} global finding(s).",
                ))
            except Exception as exc:
                trace.append(AgentTraceEntry(
                    agent_name="global_research_agent",
                    status="error",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    error=str(exc),
                ))

        # 4. Hidden Destination Discovery Agent (when requested or few findings exist for BD)
        want_hidden = any(k in lower_q for k in ("hidden", "offbeat", "lesser", "secret", "unexplored")) or (
            intent.scope == "bangladesh" and len(findings) < 3
        )
        if want_hidden and intent.scope != "international":
            t0 = time.perf_counter()
            try:
                hidden_gems = run_hidden_discovery(
                    db, req.query, intent, allow_network=req.allow_network
                )
                trace.append(AgentTraceEntry(
                    agent_name="hidden_discovery_agent",
                    status="ok",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    summary=f"Discovered {len(hidden_gems)} hidden gem candidate(s).",
                ))
            except Exception as exc:
                trace.append(AgentTraceEntry(
                    agent_name="hidden_discovery_agent",
                    status="error",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    error=str(exc),
                ))

        # 5. Travel Blog Research Agent
        want_blogs = any(k in lower_q for k in ("blog", "experience", "review", "route", "how to go", "cost", "expense"))
        if want_blogs:
            t0 = time.perf_counter()
            try:
                blog_reports = run_travel_blog_research(
                    db, req.query, intent, allow_remote_embeddings=req.allow_remote_embeddings
                )
                trace.append(AgentTraceEntry(
                    agent_name="travel_blog_research_agent",
                    status="ok",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    summary=f"Collected {len(blog_reports)} blog report(s).",
                ))
            except Exception as exc:
                trace.append(AgentTraceEntry(
                    agent_name="travel_blog_research_agent",
                    status="error",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    error=str(exc),
                ))

        # Deduplicate citations by source_url
        dedup_cites = []
        seen_urls = set()
        for c in citations:
            u = c.get("source_url")
            if u and u not in seen_urls:
                seen_urls.add(u)
                dedup_cites.append(c)

        return {
            "findings": findings,
            "hidden_gems": hidden_gems,
            "blog_reports": blog_reports,
            "inspected_websites": inspected_sites,
            "citations": dedup_cites,
            "trace": trace,
        }

    def node_verify_results(state: _GraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        combined = list(state.get("findings") or []) + list(state.get("hidden_gems") or [])
        audited, vrep = run_verification_agent(db, combined, scope=state["intent"].scope)
        n_main = len(state.get("findings") or [])
        entry = AgentTraceEntry(
            agent_name="verification_agent",
            status="ok",
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            summary=(
                f"audited={vrep.total_audited}, verified={vrep.verified_count}, "
                f"partial={vrep.partially_verified_count}, unverified={vrep.unverified_or_rejected_count}"
            ),
        )
        return {
            "findings": audited[:n_main],
            "hidden_gems": audited[n_main:],
            "verification_report": vrep,
            "trace": [*(state.get("trace") or []), entry],
        }

    def node_consolidate(state: _GraphState) -> dict[str, Any]:
        t0 = time.perf_counter()
        req = state["request"]
        fallback = _deterministic_consolidated_answer(state)
        final_text = fallback
        provider = "deterministic_consolidation"

        if req.use_llm and (state.get("findings") or state.get("hidden_gems") or state.get("blog_reports")):
            sys_prompt = (
                "You are the Master Orchestrator of TravelIntel BD. Synthesize a clear, practical, "
                "honest travel intelligence response strictly grounded in the audited agent outputs below. "
                "Preserve discovery statuses (verified vs partially_verified vs discovered), clearly state "
                "any unknown fields (do NOT invent fees, schedules, or coordinates), and preserve "
                "time-sensitive warnings (visa policies, fares)."
            )
            user_prompt = f"User Request: {req.query}\n\nAudited Ground Truth Summary:\n{fallback}"
            llm_text, prov = invoke_agent_llm(sys_prompt, user_prompt, temperature=0.1)
            if llm_text:
                final_text = llm_text
                provider = prov

        entry = AgentTraceEntry(
            agent_name="master_orchestrator",
            status="ok",
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            summary=f"Consolidated response via {provider}.",
        )
        return {
            "answer": final_text,
            "trace": [*(state.get("trace") or []), entry],
        }

    builder = StateGraph(_GraphState)
    builder.add_node("classify_intent", node_classify_intent)
    builder.add_node("finalize_clarification", node_finalize_clarification)
    builder.add_node("dispatch_research", node_dispatch_research)
    builder.add_node("verify_results", node_verify_results)
    builder.add_node("consolidate_response", node_consolidate)

    builder.add_edge(START, "classify_intent")
    builder.add_conditional_edges(
        "classify_intent",
        route_after_intent,
        {"clarify": "finalize_clarification", "research": "dispatch_research"},
    )
    builder.add_edge("finalize_clarification", END)
    builder.add_edge("dispatch_research", "verify_results")
    builder.add_edge("verify_results", "consolidate_response")
    builder.add_edge("consolidate_response", END)

    graph = builder.compile()
    final_state = graph.invoke({"request": request, "trace": []})

    total_ms = round((time.perf_counter() - t_total) * 1000.0, 2)
    intent_obj = final_state["intent"]
    return OrchestratorResponse(
        query=request.query,
        scope=intent_obj.scope,
        intent=intent_obj,
        needs_clarification=bool(final_state.get("needs_clarification", False)),
        clarification_questions=final_state.get("clarification_questions") or [],
        answer=final_state.get("answer") or "",
        findings=final_state.get("findings") or [],
        hidden_gems=final_state.get("hidden_gems") or [],
        blog_reports=final_state.get("blog_reports") or [],
        inspected_websites=final_state.get("inspected_websites") or [],
        verification_report=final_state.get("verification_report") or VerificationReport(),
        citations=final_state.get("citations") or [],
        execution_trace=final_state.get("trace") or [],
        total_latency_ms=total_ms,
    )
