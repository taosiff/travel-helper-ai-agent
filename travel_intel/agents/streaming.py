"""
Conversational Multi-Agent Streaming Pipeline (SSE):
Orchestrates Intent -> Research -> Logistics (Weather / Flights / Budget / Itinerary / Visa)
-> Verification -> Real Token-by-Token LLM Streaming + Organized Structured Cards.
"""

import json
import logging
import time
from typing import Iterator, Optional

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from travel_intel.agents.intent import understand_travel_intent
from travel_intel.agents.researchers import (
    run_bangladesh_research,
    run_deep_web_research,
    run_global_research,
    run_hidden_discovery,
    run_travel_blog_research,
)
from travel_intel.agents.schemas import BlogReport, ResearchFinding
from travel_intel.agents.verifier import run_verification_agent
from travel_intel.config import get_settings
from travel_intel.cost.calculator import BudgetRequest, calculate_trip_budget
from travel_intel.cost.flights import fetch_live_flights
from travel_intel.cost.hotels import search_booking_hotels_live
from travel_intel.db.models import Country, District, Division
from travel_intel.global_travel.visa import check_bd_origin_visa
from travel_intel.ingestion.bd_sources import search_bd_blogs_and_tickets_live
from travel_intel.ingestion.discovery import discover_via_tavily, discover_via_wikipedia_search
from travel_intel.planning.itinerary import ItineraryRequest, generate_itinerary
from travel_intel.planning.weather import fetch_destination_weather

logger = logging.getLogger("travel_intel.agents.streaming")


class ChatTurn(BaseModel):
    role: str
    content: str


class ChatStreamRequest(BaseModel):
    message: str = Field(min_length=1)
    origin: Optional[str] = None
    thread_id: Optional[str] = None
    history: list[ChatTurn] = Field(default_factory=list)
    allow_live_tools: bool = True
    use_llm: bool = True
    allow_remote_embeddings: bool = True


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _resolve_conversational_query(message: str, history: list[ChatTurn]) -> str:
    """Carries destination context forward cleanly for brief follow-up messages."""
    clean = message.strip()
    if not history or len(clean.split()) > 6:
        return clean
    last_user_msgs = [h.content for h in history if h.role == "user"]
    if not last_user_msgs:
        return clean
    # If follow-up lacks an explicit destination keyword, combine briefly with prior user turn
    return f"{last_user_msgs[-1]} | Follow-up: {clean}"


def _build_grounded_markdown(
    *,
    message: str,
    intent_dict: dict,
    findings: list[dict],
    hidden_gems: list[dict],
    blog_reports: Optional[list[dict]] = None,
    deep_articles: Optional[list[dict]] = None,
    itinerary: Optional[dict],
    budget: Optional[dict],
    weather: Optional[dict],
    flights: Optional[dict],
    tickets: Optional[dict],
    hotels: Optional[dict] = None,
    visa: Optional[dict],
    warnings: list[str],
    citations: list[dict],
) -> str:
    """Clean, well-organized Markdown fallback or prompt grounding base."""
    dest = intent_dict.get("destination") or "your destination"
    origin = intent_dict.get("origin") or "Dhaka"
    blog_reports = blog_reports or []
    deep_articles = deep_articles or []

    has_any_evidence = any([
        bool(findings),
        bool(hidden_gems),
        bool(blog_reports),
        bool(deep_articles),
        bool(itinerary and itinerary.get("daily_plan")),
        bool(budget and (budget.get("line_items") or budget.get("group_total"))),
        bool(flights and flights.get("flights")),
        bool(tickets and (tickets.get("db_corridors") or tickets.get("ticket_references"))),
        bool(hotels and (hotels.get("booking_hotels") or hotels.get("db_stays"))),
        bool(visa and visa.get("visa_record_found")),
    ])
    if not has_any_evidence:
        return (
            f"### Unverified Query: {dest}\n\n"
            f"I do not have verified database records, live ticket fares, or grounded travel sources for **{dest}** "
            "matching your request, so I cannot quote prices or schedules without guessing.\n\n"
            "Try asking about any of Bangladesh's 64 districts (for example Sundarbans, Bandarban, Sylhet, Sajek, Cox's Bazar, Sreemangal) "
            "or supported international hubs (Thailand, Nepal, India, Malaysia, Japan, Indonesia, France)."
        )

    lines: list[str] = [f"### Travel Helper Guide: {dest}\n"]

    if findings:
        lines.append("### Top Places & Highlights")
        for i, f in enumerate(findings[:5], start=1):
            loc = ", ".join(p for p in (f.get("upazila"), f.get("district"), f.get("country")) if p)
            status_lbl = f.get("discovery_status", "discovered").replace("_", " ").title()
            lines.append(
                f"{i}. **{f['name_en']}** ({loc}, *{status_lbl}*): {f['summary'][:170]}"
            )
        lines.append("")

    if hidden_gems:
        lines.append("### Offbeat & Hidden Candidates")
        for h in hidden_gems[:3]:
            st_lbl = h.get("discovery_status", "discovered").replace("_", " ").title()
            lines.append(f"- **{h['name_en']}** (*{st_lbl}*): {h['summary'][:140]}")
        lines.append("")

    if blog_reports:
        lines.append("### Practical Notes from Bangladesh Travel Blogs")
        for b in blog_reports[:4]:
            tip = (b.get("practical_tips") or "").strip()[:220]
            if tip:
                lines.append(f"- **{b['title']}**: {tip} ([read]({b['url']}))")
        lines.append("")

    if deep_articles:
        lines.append("### Deep Web Research & Extracted Sources (Tavily + BeautifulSoup4)")
        for idx, art in enumerate(deep_articles[:4], start=1):
            lines.append(f"#### [{idx}] [{art['title']}]({art['url']})")
            if art.get("snippet"):
                lines.append(f"- **Web Snippet:** {art['snippet'][:320]}")
            if art.get("extracted_text"):
                lines.append(f"- **Extracted Article Content:** {art['extracted_text'][:1400]}")
            lines.append("")

    if itinerary and itinerary.get("daily_plan"):
        lines.append(f"### {itinerary['duration_days']}-Day Suggested Plan ({itinerary['pace']} pace)")
        for d in itinerary["daily_plan"]:
            titles = ", ".join(a["title"] for a in d["activities"])
            lines.append(f"- **Day {d['day']}** (~{d['estimated_active_hours']}h): {titles}")
        lines.append("")

    if tickets and ((tickets.get("db_corridors") or []) or (tickets.get("ticket_references") or []) or (tickets.get("booking_portals") or [])):
        lines.append(f"### Trains & Bus Tickets ({origin} to {dest})")
        db_corrs = tickets.get("db_corridors") or []
        if db_corrs:
            lines.append("| Operator | Mode | Seat Class | Fare | Price Type |")
            lines.append("|---|---|---|---|---|")
            for c in db_corrs[:6]:
                amt_txt = f"{c['price_amount']} {c['currency']}" if c.get("price_amount") else "Fare varies"
                lines.append(
                    f"| {c.get('provider') or c['mode'].title()} | {c['mode'].title()} | {c['seat_class']} | {amt_txt} | {c['price_type'].replace('_', ' ')} |"
                )
        else:
            lines.append(
                f"- No pre-verified Bangladesh Railway or bus fare corridor is seeded yet for **{origin} to {dest}**; check official live portals below before booking."
            )
        for tr in (tickets.get("ticket_references") or [])[:3]:
            lines.append(f"- Live Reference: [{tr['title']}]({tr['url']})")
        for p in (tickets.get("booking_portals") or []):
            lines.append(f"- Official Portal: [{p['name']}]({p['url']}) ({p.get('note', '')})")
        lines.append("")

    if budget:
        pax_cnt = budget.get("travelers_count") or (itinerary or {}).get("travelers_count") or intent_dict.get("travelers_count") or 1
        lines.append(f"### Estimated Budget ({pax_cnt} traveler(s), {budget.get('duration_days', '?')} day(s))")
        if budget.get("line_items"):
            lines.append(f"| Category | Item | Amount ({budget['currency']}) | Provenance |")
            lines.append("|---|---|---|---|")
            for li in budget["line_items"]:
                lines.append(
                    f"| {li.get('category', '').title()} | {li.get('label', '')} | {li.get('total_requested', 0)} {budget['currency']} | {str(li.get('price_type', '')).replace('_', ' ')} |"
                )
        lines.append(
            f"\n- **Group Total ({pax_cnt} traveler(s)):** {budget['group_total']} {budget['currency']}\n"
            f"- **Per-Person Total:** {budget['per_person_total']} {budget['currency']} per person\n"
        )

    if weather and weather.get("day1_temp_max_c") is not None:
        lines.append(
            f"### Weather Advisory ({weather['location']})\n- {weather['condition_summary']}, high {weather['day1_temp_max_c']}°C. {weather['advisory']}\n"
        )

    if flights and flights.get("flights"):
        lines.append(f"### Live Flight Schedule ({flights['dep_iata']} to {flights['arr_iata']})")
        for fl in flights["flights"][:4]:
            dep_t = (fl.get("departure_scheduled") or "")[:16].replace("T", " ")
            arr_t = (fl.get("arrival_scheduled") or "")[:16].replace("T", " ")
            lines.append(
                f"- **{fl.get('airline')}** `{fl.get('flight_iata')}` ({fl.get('flight_status')}) · Departs `{dep_t}` -> Arrives `{arr_t}`"
            )
        lines.append(f"- Total matching scheduled flights fetched: {len(flights['flights'])}\n")

    if hotels and ((hotels.get("booking_hotels") or []) or (hotels.get("db_stays") or [])):
        lines.append(
            f"### Hotel Suggestions & Nightly Costs (Booking.com · {hotels.get('nights', 1)} night(s), {hotels.get('rooms_needed', 1)} room(s))"
        )
        b_hotels = hotels.get("booking_hotels") or []
        db_stays = hotels.get("db_stays") or []
        if b_hotels:
            lines.append("| Property (Booking.com) | Nightly Rate | Rating | Notes |")
            lines.append("|---|---|---|---|")
            for bh in b_hotels[:5]:
                if bh.get("observed_price") is not None:
                    rate_txt = f"{bh['observed_price']} {bh['currency']} (~{bh.get('price_bdt_approx')} BDT est.)"
                else:
                    rate_txt = "Check live Booking.com rate"
                rat_txt = f"{bh['rating']}/10" if bh.get("rating") else "Listed"
                lines.append(
                    f"| [{bh['name']}]({bh['url']}) | {rate_txt} | {rat_txt} | {bh.get('snippet', '')[:95]} |"
                )
        for st in db_stays[:3]:
            st_rate = f"{st['nightly_price']} {st['currency']}/night" if st.get("nightly_price") else "Rate varies"
            lines.append(f"- Local DB Reference: **{st['name']}** ({st['room_type']}, {st['budget_tier']}): {st_rate}")
        if hotels.get("booking_portal_url"):
            lines.append(f"- Live Hotel Search & Availability: [Search {dest} Hotels on Booking.com]({hotels['booking_portal_url']})\n")

    if visa and visa.get("visa_record_found"):
        pol = str(visa["visa_policy"]).replace("_", " ").upper()
        fee_txt = f" · Official fee reference: ${visa['fee_usd']}" if visa.get("fee_usd") is not None else ""
        lines.append(
            f"### BD Passport Visa Rule ({visa['destination_country']})\n"
            f"- **Official Policy:** `{visa['visa_policy']}` ({pol}){fee_txt}\n"
            f"- **Requirements:** {visa.get('requirements_summary') or visa['warning']}\n"
        )

    if warnings:
        lines.append("### Good to Know")
        for w in warnings[:3]:
            lines.append(f"- {w}")

    if citations:
        lines.append("\n**Sources:** " + " · ".join(f"[{i+1}] {c.get('source_title')}" for i, c in enumerate(citations[:5])))

    return "\n".join(lines).strip()


def _stream_llm_tokens(
    system_prompt: str,
    user_prompt: str,
    fallback_md: str,
    *,
    use_llm: bool = True,
) -> Iterator[tuple[str, str]]:
    """Yields (token_chunk, provider) using Groq/Gemini streaming or deterministic fallback."""
    settings = get_settings()

    if use_llm and user_prompt.strip() and settings.has_groq:
        try:
            from langchain_groq import ChatGroq

            llm = ChatGroq(
                model="openai/gpt-oss-120b",
                api_key=settings.groq_api_key,
                temperature=0.05,
                max_retries=0,
            )
            emitted = False
            for chunk in llm.stream([SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]):
                txt = str(chunk.content or "")
                if txt:
                    emitted = True
                    yield txt, "groq:openai/gpt-oss-120b"
            if emitted:
                return
        except Exception as exc:
            logger.warning("Groq streaming failed cleanly: %s", exc)

    if use_llm and user_prompt.strip() and settings.has_gemini:
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            llm = ChatGoogleGenerativeAI(
                model="gemini-3.5-flash-lite",
                google_api_key=settings.effective_gemini_key,
                temperature=0.15,
                max_retries=0,
            )
            emitted = False
            for chunk in llm.stream([SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]):
                c = chunk.content
                txt = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in c) if isinstance(c, list) else str(c or "")
                if txt:
                    emitted = True
                    yield txt, "gemini:gemini-3.5-flash-lite"
            if emitted:
                return
        except Exception as exc:
            logger.warning("Gemini streaming failed cleanly: %s", exc)

    # Smooth word-chunk streaming fallback so SSE never stalls offline
    words = fallback_md.split(" ")
    buf: list[str] = []
    for idx, w in enumerate(words):
        buf.append(w)
        if len(buf) >= 4 or idx == len(words) - 1:
            yield (" ".join(buf) + (" " if idx < len(words) - 1 else "")), "deterministic_stream"
            buf = []


def stream_chat_events(db: Session, req: ChatStreamRequest) -> Iterator[str]:
    """
    Generator yielding SSE lines (`data: {...}\n\n`) for the conversational ChatGPT-style UI.
    """
    t_start = time.perf_counter()
    effective_query = _resolve_conversational_query(req.message, req.history)
    lower_q = effective_query.lower()

    # Step 1: Intent Understanding
    yield _sse({"type": "step", "id": "intent", "label": "Understanding travel intent & constraints…", "status": "running"})
    t0 = time.perf_counter()
    intent = understand_travel_intent(effective_query, db=db, default_origin=req.origin, use_llm=req.use_llm)
    intent_dict = intent.model_dump()
    yield _sse({
        "type": "step",
        "id": "intent",
        "label": "Intent parsed",
        "status": "done",
        "ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "meta": {
            "scope": intent.scope,
            "destination": intent.destination,
            "origin": intent.origin,
            "duration_days": intent.duration_days,
            "travelers": intent.travelers_count,
            "budget": f"{intent.budget_amount} {intent.budget_currency}" if intent.budget_amount else None,
        },
    })

    # Early friendly clarification if destination + scenery are completely absent
    if intent.missing_critical_info:
        clar_msg = (
            "I'd love to plan this properly without guessing! Could you share:\n\n"
            "1. **Where** in Bangladesh or internationally you'd like to visit (or the scenery you want, e.g. *waterfalls, hills, beaches, heritage*)?\n"
            "2. Roughly **how many days** and **how many travelers**?"
        )
        yield _sse({"type": "artifacts", "data": {"intent": intent_dict, "needs_clarification": True}})
        for i in range(0, len(clar_msg), 18):
            yield _sse({"type": "token", "text": clar_msg[i : i + 18]})
        yield _sse({"type": "done", "latency_ms": round((time.perf_counter() - t_start) * 1000.0, 1), "provider": "clarification_guard"})
        return

    # HITL Check: If planning a trip, calculating costs, or finding tickets without a known starting city, ask inline!
    wants_trip_or_cost = (
        any(
            w in lower_q
            for w in (
                "plan", "itinerary", "trip", "tour", "cost", "budget", "taka", "tk",
                "fare", "price", "koto", "khroch", "khoroch", "bus", "train", "ticket",
                "shohoz", "railway", "flight", "jabo", "jaoa",
            )
        )
        or intent.duration_days is not None
        or intent.budget_amount is not None
    )
    if wants_trip_or_cost and not intent.origin and intent.destination:
        bd = db.scalar(select(Country).where(Country.iso_code == "BGD"))
        all_dists = (
            db.scalars(
                select(District.name_en)
                .join(Division, District.division_id == Division.id)
                .where(Division.country_id == bd.id)
                .order_by(District.name_en.asc())
            ).all()
            if bd
            else []
        )
        quick_opts = ["Dhaka", "Chattogram", "Sylhet", "Rajshahi", "Khulna", "Cumilla", "Barishal", "Rangpur", "Mymensingh"]
        hitl_msg = f"To calculate accurate costs and pull live train/bus tickets to **{intent.destination}**, where will you be starting your trip from?"
        yield _sse({
            "type": "hitl",
            "field": "origin",
            "question": f"Where are you starting your trip to {intent.destination} from?",
            "original_message": req.message,
            "quick_options": quick_opts,
            "all_districts": list(all_dists) or quick_opts,
        })
        for i in range(0, len(hitl_msg), 18):
            yield _sse({"type": "token", "text": hitl_msg[i : i + 18]})
        yield _sse({"type": "done", "latency_ms": round((time.perf_counter() - t_start) * 1000.0, 1), "provider": "hitl_origin_prompt"})
        return

    # Step 2: Research & Hybrid Geo-RAG
    yield _sse({"type": "step", "id": "research", "label": "Searching verified destinations & Hybrid Geo-RAG…", "status": "running"})
    t0 = time.perf_counter()
    findings = []
    citations = []
    hidden_gems = []
    blog_reports = []

    if intent.scope in ("bangladesh", "mixed", "unknown"):
        bd_f, bd_c = run_bangladesh_research(
            db,
            effective_query,
            intent,
            auto_research=False,
            allow_remote_embeddings=req.allow_remote_embeddings,
        )
        findings.extend(bd_f)
        citations.extend(bd_c)

    if intent.scope in ("international", "mixed"):
        gl_f, gl_c = run_global_research(
            db, effective_query, intent, allow_network=req.allow_live_tools, allow_remote_embeddings=req.allow_remote_embeddings
        )
        findings.extend(gl_f)
        citations.extend(gl_c)

    if intent.scope != "international" and (
        any(w in lower_q for w in ("hidden", "offbeat", "lesser", "secret")) or len(findings) < 3
    ):
        hidden_gems = run_hidden_discovery(db, effective_query, intent, allow_network=False)

    if any(w in lower_q for w in ("blog", "experience", "route", "review", "how to go")):
        blog_reports = run_travel_blog_research(db, effective_query, intent, allow_remote_embeddings=req.allow_remote_embeddings)

    yield _sse({
        "type": "step",
        "id": "research",
        "label": f"Retrieved {len(findings)} spots & {len(citations)} citations",
        "status": "done",
        "ms": round((time.perf_counter() - t0) * 1000.0, 1),
    })

    # Stage 1 & Stage 2: Tavily Search + Deep Reader Agent (BeautifulSoup4) when DB lacks coverage
    deep_articles: list[dict] = []
    if req.allow_live_tools and len(findings) < 2:
        t_deep = time.perf_counter()
        yield _sse({
            "type": "step",
            "id": "deep_research",
            "label": f"Stage 1 & 2: Tavily search & Deep Reader extracting links for {intent.destination or 'query'}…",
            "status": "running",
        })
        try:
            deep_articles, deep_cites = run_deep_web_research(
                db,
                effective_query,
                destination=intent.destination,
                max_search_results=6,
                max_links_to_scrape=4,
            )
            citations.extend(deep_cites)
            for art in deep_articles:
                blog_reports.append(
                    BlogReport(
                        title=art["title"],
                        url=art["url"],
                        is_firsthand_experience=art.get("scraped_ok", False),
                        practical_tips=(art.get("extracted_text") or art.get("snippet") or "")[:300],
                    )
                )
            scraped_cnt = sum(1 for a in deep_articles if a.get("scraped_ok"))
            yield _sse({
                "type": "step",
                "id": "deep_research",
                "label": f"Deep Reader extracted {scraped_cnt}/{len(deep_articles)} pages via BeautifulSoup4",
                "status": "done",
                "ms": round((time.perf_counter() - t_deep) * 1000.0, 1),
            })
        except Exception as exc:
            logger.warning("Deep web research failed: %s", exc)
            yield _sse({
                "type": "step",
                "id": "deep_research",
                "label": "Deep web research skipped",
                "status": "done",
                "ms": round((time.perf_counter() - t_deep) * 1000.0, 1),
            })

    # Step 3: Verification Audit
    yield _sse({"type": "step", "id": "verify", "label": "Auditing evidence, coordinates & freshness…", "status": "running"})
    t0 = time.perf_counter()
    combined = list(findings) + list(hidden_gems)
    audited, vrep = run_verification_agent(db, combined, scope=intent.scope)
    n_main = len(findings)
    findings_out = [f.model_dump() for f in audited[:n_main]]
    hidden_out = [h.model_dump() for h in audited[n_main:]]
    yield _sse({
        "type": "step",
        "id": "verify",
        "label": f"Verified audit ({vrep.verified_count} verified, {vrep.partially_verified_count} partial)",
        "status": "done",
        "ms": round((time.perf_counter() - t0) * 1000.0, 1),
    })

    # Step 4: Live Logistics (Weather, Itinerary, Budget, Flights, Visa)
    yield _sse({"type": "step", "id": "logistics", "label": "Gathering live weather, routes, flights & budget…", "status": "running"})
    t0 = time.perf_counter()
    target_name = intent.destination or "Bangladesh"
    days = intent.duration_days or 3
    pax = intent.travelers_count or 2

    itinerary_out = None
    budget_out = None
    weather_out = None
    flights_out = None
    visa_out = None

    wants_plan = any(w in lower_q for w in ("day", "days", "itinerary", "plan", "trip", "tour", "visit", "guide"))
    if wants_plan and intent.destination:
        itinerary_out = generate_itinerary(
            db,
            ItineraryRequest(
                origin=intent.origin or "Dhaka",
                destination=target_name.split("/")[0].strip(),
                duration_days=min(max(days, 1), 14),
                travelers_count=pax,
                travel_style=intent.travel_style,
                desired_scenery=intent.desired_scenery,
                currency=intent.budget_currency or "BDT",
                allow_network=req.allow_live_tools,
                use_llm=False,
            ),
        )
        budget_out = itinerary_out.get("budget_summary")
        weather_out = itinerary_out.get("weather")
        visa_out = itinerary_out.get("visa_advisory")
    else:
        if findings_out and findings_out[0].get("latitude") is not None:
            weather_out = fetch_destination_weather(
                db,
                target_name,
                findings_out[0]["latitude"],
                findings_out[0]["longitude"],
                allow_live_weather=req.allow_live_tools,
            )
        if wants_trip_or_cost and intent.destination:
            budget_out = calculate_trip_budget(
                db,
                BudgetRequest(
                    origin=intent.origin or "Dhaka",
                    destination=target_name.split("/")[0].strip(),
                    duration_days=days,
                    travelers_count=pax,
                    travel_style=intent.travel_style,
                    currency=intent.budget_currency or "BDT",
                    allow_live_fx=req.allow_live_tools,
                ),
            )
        if intent.scope in ("international", "mixed") and intent.destination:
            visa_out = check_bd_origin_visa(db, target_name.split("/")[0].strip(), allow_live_check=req.allow_live_tools)

    tickets_out = None
    if intent.scope in ("bangladesh", "mixed", "unknown") and intent.destination:
        if wants_trip_or_cost:
            yield _sse({
                "type": "step",
                "id": "tickets",
                "label": f"Fetching live Bangladesh Railway & Shohoz tickets ({intent.origin or 'Dhaka'} -> {target_name})…",
                "status": "running",
            })
        tickets_out = search_bd_blogs_and_tickets_live(
            db,
            effective_query,
            origin=intent.origin or "Dhaka",
            destination=target_name.split("/")[0].strip(),
            allow_network=req.allow_live_tools,
            include_tickets=wants_trip_or_cost,
        )
        if wants_trip_or_cost:
            yield _sse({
                "type": "step",
                "id": "tickets",
                "label": f"Tickets & blog guides fetched ({len(tickets_out.get('db_corridors') or [])} corridors, {len(tickets_out.get('ticket_references') or [])} live refs)",
                "status": "done",
                "ms": round((time.perf_counter() - t0) * 1000.0, 1),
            })
        for bg in tickets_out.get("blog_guides") or []:
            blog_reports.append(
                BlogReport(
                    title=bg["title"],
                    url=bg["url"],
                    is_firsthand_experience=True,
                    practical_tips=bg.get("snippet"),
                )
            )
            citations.append({
                "source_title": bg["title"],
                "source_url": bg["url"],
                "district": intent.destination,
                "confidence": 0.65,
                "freshness_status": "fresh",
                "snippet": bg.get("snippet", ""),
            })
        for tr in tickets_out.get("ticket_references") or []:
            citations.append({
                "source_title": tr["title"],
                "source_url": tr["url"],
                "district": intent.destination,
                "confidence": 0.72,
                "freshness_status": "fresh",
                "snippet": tr.get("snippet", ""),
            })

    if intent.scope in ("international", "mixed") or "flight" in lower_q or "cox" in lower_q or "sylhet" in lower_q:
        if wants_trip_or_cost and intent.destination:
            flights_out = fetch_live_flights(
                intent.origin or "Dhaka",
                target_name.split("/")[0].strip(),
                limit=6,
                allow_network=req.allow_live_tools,
            )

    hotels_out = None
    wants_hotels = wants_trip_or_cost or any(
        w in lower_q for w in ("hotel", "resort", "stay", "booking", "room", "accommodation", "lodge", "cottage", "thakbo", "thakar")
    )
    if wants_hotels and intent.destination:
        yield _sse({
            "type": "step",
            "id": "hotels",
            "label": f"Fetching Booking.com hotels & nightly costs for {target_name}…",
            "status": "running",
        })
        hotels_out = search_booking_hotels_live(
            db,
            target_name.split("/")[0].strip(),
            travelers_count=pax,
            duration_days=days,
            travel_style=intent.travel_style,
            allow_network=req.allow_live_tools,
        )
        for bh in (hotels_out.get("booking_hotels") or [])[:4]:
            citations.append({
                "source_title": f"Booking.com: {bh['name']}",
                "source_url": bh["url"],
                "district": intent.destination,
                "confidence": 0.72,
                "freshness_status": "fresh",
                "snippet": bh.get("snippet", ""),
            })
        yield _sse({
            "type": "step",
            "id": "hotels",
            "label": f"Hotels ready ({len(hotels_out.get('booking_hotels') or [])} Booking.com, {len(hotels_out.get('db_stays') or [])} local)",
            "status": "done",
            "ms": round((time.perf_counter() - t0) * 1000.0, 1),
        })

    # Zero-evidence abstention guard: if no places, corridors, blogs, flights, or visa exist
    # for the queried destination, clear generic fallback budget/itinerary so we never leak invented figures.
    has_places = bool(findings_out or hidden_out)
    has_tickets = bool((tickets_out or {}).get("db_corridors"))
    has_flights_or_visa = bool((flights_out or {}).get("flights") or (visa_out and visa_out.get("visa_record_found")))
    has_hotels = bool((hotels_out or {}).get("booking_hotels") or (hotels_out or {}).get("db_stays"))
    has_blogs = bool(blog_reports or deep_articles)
    if not (has_places or has_tickets or has_flights_or_visa or has_hotels or has_blogs):
        budget_out = None
        itinerary_out = None
        hotels_out = None
        if tickets_out:
            tickets_out["ticket_references"] = []
            tickets_out["booking_portals"] = []

    # Deduplicate citations
    dedup_cites = []
    seen_u = set()
    for c in citations:
        u = c.get("source_url")
        if u and u not in seen_u:
            seen_u.add(u)
            dedup_cites.append(c)

    # Build map pins from findings + hidden gems
    map_pins = [
        {
            "name_en": f["name_en"],
            "name_bn": f.get("name_bn"),
            "district": f.get("district") or f.get("country"),
            "latitude": f["latitude"],
            "longitude": f["longitude"],
            "status": f["discovery_status"],
            "confidence": f["confidence"],
            "summary": f["summary"][:160],
        }
        for f in (findings_out + hidden_out)
        if f.get("latitude") is not None and f.get("longitude") is not None
    ]

    yield _sse({
        "type": "step",
        "id": "logistics",
        "label": "Logistics, budget & weather ready",
        "status": "done",
        "ms": round((time.perf_counter() - t0) * 1000.0, 1),
    })

    # Emit structured cards before prose tokens so UI drawers populate smoothly
    yield _sse({
        "type": "artifacts",
        "data": {
            "intent": intent_dict,
            "needs_clarification": False,
            "findings": findings_out,
            "hidden_gems": hidden_out,
            "blog_reports": [b.model_dump() for b in blog_reports],
            "itinerary": itinerary_out,
            "budget": budget_out,
            "weather": weather_out,
            "flights": flights_out,
            "tickets": tickets_out,
            "hotels": hotels_out,
            "visa": visa_out,
            "verification": vrep.model_dump(),
            "citations": dedup_cites,
            "map_pins": map_pins,
        },
    })

    # Step 5: Stage 3 Lead Author Agent (Groq Synthesis)
    yield _sse({"type": "step", "id": "compose", "label": "Stage 3: Lead Author Agent synthesizing executive briefing…", "status": "running"})
    fallback_md = _build_grounded_markdown(
        message=req.message,
        intent_dict=intent_dict,
        findings=findings_out,
        hidden_gems=hidden_out,
        blog_reports=[b.model_dump() for b in blog_reports],
        deep_articles=deep_articles,
        itinerary=itinerary_out,
        budget=budget_out,
        weather=weather_out,
        flights=flights_out,
        tickets=tickets_out,
        hotels=hotels_out,
        visa=visa_out,
        warnings=vrep.time_sensitive_warnings,
        citations=dedup_cites,
    )

    provider_used = "deterministic_stream"
    if req.use_llm:
        sys_p = (
            "You are Travel Helper (Lead Author Agent), an ultra-reliable travel concierge for Bangladesh (all 64 districts) "
            "and Bangladesh-origin international trips. Reply in clear English (or warm Banglish/English mix if asked in Banglish).\n"
            "STRICT GROUNDING RULES (ZERO HALLUCINATION):\n"
            "1. Use ONLY places, extracted web article facts, blog insights, Booking.com properties, corridors, flight codes/timestamps, visa policy, and budget numbers present in Verified Structured Briefing Data below.\n"
            "2. When 'Deep Web Research & Extracted Sources' is present, cross-reference the Tavily web snippets with the full BeautifulSoup4-extracted article content to synthesize an executive briefing (Top Places to Visit, Highlights, Practical Tips, and clickable Sources).\n"
            "3. NEVER invent train names, bus operators, ticket fares, entry fees, or IATA codes not explicitly stated in the Briefing Data.\n"
            "4. If Trains & Bus Tickets shows no pre-verified corridor for an origin outside Dhaka, explicitly state pre-verified fare rows are not yet seeded for that route and give the official portal links instead.\n"
            "5. For hotels, cite ONLY the Booking.com properties and observed nightly prices listed in Briefing Data (or say 'check live Booking.com rate' when unpriced); include the Booking.com search link.\n"
            "6. For budgets, copy the exact itemized amounts, Group Total, and Per-Person Total verbatim—never invent sub-item breakdowns or confuse group total with per-person total.\n"
            "7. For visas, obey the exact `Official Policy` field (never say visa-on-arrival if policy says `visa_required`).\n"
            "8. If Verified Structured Briefing Data starts with '### Unverified Query', concisely explain what cannot be answered without guessing and stop.\n"
            "FORMAT RULES: Never use '--' or '---' divider lines, avoid raw technical flags, organize with crisp '###' headings, clean bullet points or Markdown tables, clickable links, and inline [1], [2] source numbers."
        )
        user_p = f"User Question: {req.message}\n\nVerified Structured Briefing Data:\n{fallback_md}"
        for tok, prov in _stream_llm_tokens(sys_p, user_p, fallback_md):
            provider_used = prov
            yield _sse({"type": "token", "text": tok})
    else:
        for tok, prov in _stream_llm_tokens("", "", fallback_md, use_llm=False):
            provider_used = prov
            yield _sse({"type": "token", "text": tok})

    yield _sse({
        "type": "step",
        "id": "compose",
        "label": "Response complete",
        "status": "done",
        "ms": round((time.perf_counter() - t_start) * 1000.0, 1),
    })
    yield _sse({
        "type": "done",
        "provider": provider_used,
        "latency_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
    })


def run_chat_sync(db: Session, req: ChatStreamRequest) -> dict:
    """Non-streaming ChatGPT-style JSON wrapper around the same pipeline."""
    steps = []
    artifacts = {}
    tokens: list[str] = []
    done_meta = {}

    for line in stream_chat_events(db, req):
        if not line.startswith("data: "):
            continue
        ev = json.loads(line[6:].strip())
        if ev["type"] == "step" and ev["status"] == "done":
            steps.append(ev)
        elif ev["type"] == "artifacts":
            artifacts = ev["data"]
        elif ev["type"] == "token":
            tokens.append(ev["text"])
        elif ev["type"] == "done":
            done_meta = ev

    return {
        "reply": "".join(tokens),
        "steps": steps,
        "cards": artifacts,
        "provider": done_meta.get("provider"),
        "latency_ms": done_meta.get("latency_ms"),
    }
