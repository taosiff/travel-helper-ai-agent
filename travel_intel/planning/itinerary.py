"""
Phase 7 Realistic Day-by-Day Itinerary Planner & Multi-Destination Comparator:
- Combines Scenic Matching + Spatial Clustering + Route Leg Timing + Open-Meteo Weather + Phase 6 Budget
- Never packs physically impossible schedules or invents missing attractions
"""

import uuid
from typing import Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from travel_intel.agents.llm_client import invoke_agent_llm
from travel_intel.cost.calculator import BudgetRequest, calculate_trip_budget
from travel_intel.cost.observations import query_transport_options
from travel_intel.db.models import Country, District, Division, TripExpense, TripPlan
from travel_intel.global_travel.visa import check_bd_origin_visa
from travel_intel.planning.routing import cluster_and_order_stops, compute_route_leg
from travel_intel.planning.scenery import select_scenic_candidates
from travel_intel.planning.weather import fetch_destination_weather


class ItineraryRequest(BaseModel):
    origin: str = "Dhaka"
    destination: str = Field(min_length=2)
    duration_days: int = Field(default=3, ge=1, le=14)
    travelers_count: int = Field(default=2, ge=1, le=50)
    travel_style: Literal["budget", "standard", "comfortable", "premium"] = "standard"
    desired_scenery: list[str] = Field(default_factory=list)
    pace: Literal["relaxed", "balanced", "packed"] = "balanced"
    currency: str = "BDT"
    include_hidden_gems: bool = True
    allow_network: bool = False
    use_llm: bool = True
    save_trip_plan: bool = False
    workspace_id: str = "default"
    thread_id: Optional[str] = None


class CompareRequest(BaseModel):
    origin: str = "Dhaka"
    destinations: list[str] = Field(min_length=2, max_length=5)
    duration_days: int = Field(default=3, ge=1, le=14)
    travelers_count: int = Field(default=2, ge=1, le=50)
    travel_style: Literal["budget", "standard", "comfortable", "premium"] = "standard"
    desired_scenery: list[str] = Field(default_factory=list)
    currency: str = "BDT"
    allow_network: bool = False


_PACE_MAX_STOPS = {"relaxed": 2, "balanced": 3, "packed": 4}
_PACE_MAX_HOURS = {"relaxed": 6.5, "balanced": 8.5, "packed": 10.5}


def _resolve_anchor(db: Session, name: str, stops: list[dict]) -> tuple[Optional[float], Optional[float]]:
    dist = db.scalar(select(District).where(func.lower(District.name_en) == name.strip().lower()))
    if dist and dist.latitude is not None and dist.longitude is not None:
        return dist.latitude, dist.longitude
    div = db.scalar(select(Division).where(func.lower(Division.name_en) == name.strip().lower()))
    if div and div.latitude is not None and div.longitude is not None:
        return div.latitude, div.longitude
    for s in stops:
        if s.get("latitude") is not None and s.get("longitude") is not None:
            return s["latitude"], s["longitude"]
    return None, None


def _distribute_days(
    ordered_stops: list[dict],
    *,
    duration_days: int,
    pace: str,
    anchor_lat: Optional[float],
    anchor_lon: Optional[float],
    origin: str,
    destination: str,
    outbound_transit: Optional[dict],
    allow_network: bool,
) -> tuple[list[dict], list[dict]]:
    max_per_day = _PACE_MAX_STOPS[pace]
    max_hours = _PACE_MAX_HOURS[pace]

    daily_plan: list[dict] = []
    all_legs: list[dict] = []
    idx = 0

    for day_num in range(1, duration_days + 1):
        day_blocks: list[dict] = []
        hours_used = 0.0
        day_stops: list[dict] = []

        if day_num == 1:
            transit_txt = (
                f"{outbound_transit['mode'].title()} via {outbound_transit.get('provider') or 'intercity operator'} "
                f"(~{outbound_transit['duration_minutes']} min)"
                if outbound_transit and outbound_transit.get("duration_minutes")
                else f"Overnight or early morning transit from {origin} to {destination}"
            )
            day_blocks.append({
                "slot": "morning_arrival",
                "type": "transit",
                "title": f"Travel {origin} -> {destination}",
                "details": transit_txt,
                "estimated_hours": 3.0,
            })
            hours_used += 3.0

        day_cap = max(1, max_per_day - 1) if (day_num == 1 or day_num == duration_days) else max_per_day
        prev_lat, prev_lon = anchor_lat, anchor_lon
        prev_label = f"{destination} Gateway"

        while idx < len(ordered_stops) and len(day_stops) < day_cap:
            cand = ordered_stops[idx]
            dur_h = float(cand.get("recommended_duration_hours") or 2.5)
            leg = None
            leg_hours = 0.5
            if (
                prev_lat is not None
                and prev_lon is not None
                and cand.get("latitude") is not None
                and cand.get("longitude") is not None
            ):
                leg = compute_route_leg(
                    prev_lat,
                    prev_lon,
                    cand["latitude"],
                    cand["longitude"],
                    allow_network=allow_network,
                    from_label=prev_label,
                    to_label=cand["name_en"],
                )
                leg_hours = round(leg["duration_minutes"] / 60.0, 2)

            if day_stops and (hours_used + dur_h + leg_hours) > max_hours:
                break

            if leg:
                all_legs.append({**leg, "day": day_num})
                prev_lat, prev_lon = cand["latitude"], cand["longitude"]
                prev_label = cand["name_en"]

            hours_used += dur_h + leg_hours
            day_stops.append(cand)
            day_blocks.append({
                "slot": f"stop_{len(day_stops)}",
                "type": "attraction",
                "destination_id": cand["destination_id"],
                "title": cand["name_en"],
                "name_bn": cand.get("name_bn"),
                "category": cand.get("category"),
                "discovery_status": cand["discovery_status"],
                "is_hidden_gem": cand["is_hidden_gem"],
                "confidence": cand["confidence"],
                "travel_from_previous": leg,
                "estimated_hours": dur_h,
                "summary": cand["summary"],
            })
            idx += 1

        if day_num == duration_days:
            day_blocks.append({
                "slot": "afternoon_evening_return",
                "type": "transit",
                "title": f"Return {destination} -> {origin}",
                "details": f"Local checkout and return coach/train/flight toward {origin}.",
                "estimated_hours": 3.0,
            })
            hours_used += 3.0

        if not day_stops and not ordered_stops:
            day_blocks.append({
                "slot": "exploration_note",
                "type": "notice",
                "title": "No indexed verified attraction stops yet",
                "details": f"Run Phase 3/5 discovery on {destination} to populate grounded stops for Day {day_num}.",
            })

        daily_plan.append({
            "day": day_num,
            "stop_count": len(day_stops),
            "estimated_active_hours": round(hours_used, 2),
            "activities": day_blocks,
        })

    return daily_plan, all_legs


def generate_itinerary(db: Session, req: ItineraryRequest) -> dict:
    """Generates a realistic, spatially clustered, weather- & budget-aware itinerary."""
    candidates = select_scenic_candidates(
        db,
        req.destination,
        desired_scenery=req.desired_scenery,
        include_hidden_gems=req.include_hidden_gems,
        limit=max(req.duration_days * _PACE_MAX_STOPS[req.pace], 6),
    )
    anchor_lat, anchor_lon = _resolve_anchor(db, req.destination, candidates)
    ordered_stops = cluster_and_order_stops(candidates, anchor_lat, anchor_lon)

    t_opts = query_transport_options(db, req.origin, req.destination)
    outbound_transit = t_opts[0] if t_opts else None

    daily_plan, route_legs = _distribute_days(
        ordered_stops,
        duration_days=req.duration_days,
        pace=req.pace,
        anchor_lat=anchor_lat,
        anchor_lon=anchor_lon,
        origin=req.origin,
        destination=req.destination,
        outbound_transit=outbound_transit,
        allow_network=req.allow_network,
    )

    weather = fetch_destination_weather(
        db,
        req.destination,
        anchor_lat,
        anchor_lon,
        allow_live_weather=req.allow_network,
    )

    budget = calculate_trip_budget(
        db,
        BudgetRequest(
            origin=req.origin,
            destination=req.destination,
            duration_days=req.duration_days,
            travelers_count=req.travelers_count,
            travel_style=req.travel_style,
            currency=req.currency,
            allow_live_fx=req.allow_network,
            save_trip_plan=False,
        ),
    )

    caveats = list(budget["unverified_or_excluded_items"])
    if not ordered_stops:
        caveats.append(
            f"No indexed attractions found for '{req.destination}'. No fictional stops were generated."
        )
    unverified_stops = [s["name_en"] for s in ordered_stops if s["discovery_status"] in ("discovered", "awaiting_verification")]
    if unverified_stops:
        caveats.append(
            f"Includes unverified/hidden candidates requiring local confirmation: {', '.join(unverified_stops[:5])}."
        )

    day_summary_lines = [
        f"Day {d['day']} ({d['stop_count']} stops, ~{d['estimated_active_hours']}h): "
        + ", ".join(a["title"] for a in d["activities"])
        for d in daily_plan
    ]
    deterministic_narrative = (
        f"{req.duration_days}-Day {req.pace.title()} Itinerary: {req.origin} -> {req.destination} "
        f"({req.travelers_count} traveler(s), {req.travel_style} style)\n"
        + "\n".join(day_summary_lines)
        + f"\nEstimated Group Budget: {budget['group_total']} {budget['currency']} "
        f"({budget['per_person_total']} {budget['currency']}/person)."
        + f"\nWeather Note: {weather['advisory']}"
    )

    narrative = deterministic_narrative
    if req.use_llm and ordered_stops:
        sys_p = (
            "You are TravelIntel's Itinerary Briefing Writer. Summarize the structured itinerary cleanly "
            "using ONLY the stops, timings, weather advisory, and costs provided. Do not add unverified stops."
        )
        llm_txt, _ = invoke_agent_llm(sys_p, deterministic_narrative, temperature=0.15)
        if llm_txt:
            narrative = llm_txt

    saved_id = None
    if req.save_trip_plan:
        tid = req.thread_id or f"itin-{uuid.uuid4().hex[:10]}"
        plan = TripPlan(
            workspace_id=req.workspace_id,
            thread_id=tid,
            origin=req.origin,
            destination_summary=req.destination,
            duration_days=req.duration_days,
            travelers_count=req.travelers_count,
            total_estimated_bdt=budget["group_total_bdt"],
            itinerary_payload={
                "daily_plan": daily_plan,
                "route_legs": route_legs,
                "weather": weather,
                "budget_line_items": budget["line_items"],
            },
        )
        db.add(plan)
        db.flush()
        for li in budget["line_items"]:
            db.add(
                TripExpense(
                    trip_plan_id=plan.id,
                    category=li["category"],
                    label=li["label"][:200],
                    amount_bdt=li["total_bdt"],
                    price_type=li["price_type"],
                    source_url=li.get("source_url"),
                )
            )
        db.commit()
        saved_id = plan.id

    intl_country = db.scalar(
        select(Country).where(
            Country.iso_code != "BGD",
            Country.name_en.ilike(f"%{req.destination.strip()}%"),
        )
    )
    visa_advisory = (
        check_bd_origin_visa(db, intl_country.name_en, allow_live_check=req.allow_network)
        if intl_country
        else None
    )
    if visa_advisory:
        caveats.append(visa_advisory["warning"])

    return {
        "origin": req.origin,
        "destination": req.destination,
        "duration_days": req.duration_days,
        "travelers_count": req.travelers_count,
        "pace": req.pace,
        "travel_style": req.travel_style,
        "anchor_coordinates": {"latitude": anchor_lat, "longitude": anchor_lon},
        "total_stops_planned": sum(d["stop_count"] for d in daily_plan),
        "daily_plan": daily_plan,
        "route_legs": route_legs,
        "weather": weather,
        "visa_advisory": visa_advisory,
        "budget_summary": {
            "currency": budget["currency"],
            "group_total": budget["group_total"],
            "per_person_total": budget["per_person_total"],
            "group_total_bdt": budget["group_total_bdt"],
            "provenance_breakdown_bdt": budget["provenance_breakdown_bdt"],
            "line_items": budget["line_items"],
        },
        "caveats_and_unknowns": caveats,
        "narrative_summary": narrative,
        "saved_trip_plan_id": saved_id,
    }


def compare_destinations(db: Session, req: CompareRequest) -> dict:
    """Builds a side-by-side decision matrix across 2-5 candidate destinations."""
    comparisons: list[dict] = []
    for dest_name in req.destinations:
        cands = select_scenic_candidates(
            db, dest_name, desired_scenery=req.desired_scenery, include_hidden_gems=True, limit=15
        )
        verified_or_partial = sum(
            1 for c in cands if c["discovery_status"] in ("verified", "partially_verified")
        )
        avg_conf = round(sum(c["confidence"] for c in cands) / len(cands), 3) if cands else 0.0
        scenery_tags = list(
            dict.fromkeys(c["category"] for c in cands if c.get("category"))
        )[:5]

        t_opts = query_transport_options(db, req.origin, dest_name)
        durations = [t["duration_minutes"] for t in t_opts if t.get("duration_minutes")]
        fastest_min = min(durations) if durations else None

        lat, lon = _resolve_anchor(db, dest_name, cands)
        weather = fetch_destination_weather(db, dest_name, lat, lon, allow_live_weather=req.allow_network)

        budget = calculate_trip_budget(
            db,
            BudgetRequest(
                origin=req.origin,
                destination=dest_name,
                duration_days=req.duration_days,
                travelers_count=req.travelers_count,
                travel_style=req.travel_style,
                currency=req.currency,
                allow_live_fx=req.allow_network,
            ),
        )

        comparisons.append({
            "destination": dest_name,
            "indexed_attractions": len(cands),
            "verified_or_partially_verified": verified_or_partial,
            "avg_confidence": avg_conf,
            "top_categories": scenery_tags,
            "transport_options_found": len(t_opts),
            "fastest_transit_minutes": fastest_min,
            "currency": budget["currency"],
            "estimated_group_budget": budget["group_total"],
            "estimated_per_person": budget["per_person_total"],
            "weather_condition": weather["condition_summary"],
            "weather_source": weather["source"],
        })

    return {
        "origin": req.origin,
        "duration_days": req.duration_days,
        "travelers_count": req.travelers_count,
        "travel_style": req.travel_style,
        "comparisons": comparisons,
    }
