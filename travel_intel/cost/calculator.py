"""
Transparent Trip Budget Calculator (Phase 6):
Computes itemized group & per-person trip budgets across:
- Intercity / International Transport (round-trip)
- Local Transfer / Boats / Guides (where applicable)
- Accommodation (room allocation ceil(travelers / 2) * nights)
- Food & Meals
- Verified Attraction Entrance Tickets (never invents unverified ticket prices)
- Emergency Contingency Reserve
Preserves complete provenance (price_type, source_url, exact formula) on every line item.
"""

import math
import uuid
from typing import Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from travel_intel.cost.currency import convert_currency
from travel_intel.cost.observations import (
    query_accommodation_options,
    query_food_and_activity_observations,
    query_transport_options,
)
from travel_intel.db.models import Destination, District, TripExpense, TripPlan


class BudgetRequest(BaseModel):
    origin: str = "Dhaka"
    destination: str = Field(min_length=2)
    duration_days: int = Field(default=3, ge=1, le=90)
    travelers_count: int = Field(default=2, ge=1, le=50)
    travel_style: Literal["budget", "standard", "comfortable", "premium"] = "standard"
    transport_mode: Optional[str] = None
    currency: str = "BDT"
    contingency_pct: float = Field(default=12.0, ge=0.0, le=35.0)
    include_local_guide_or_boat: bool = True
    allow_live_fx: bool = False
    save_trip_plan: bool = False
    workspace_id: str = "default"
    thread_id: Optional[str] = None


_STYLE_TO_TIER_FALLBACK_NIGHTLY_BDT = {
    "budget": 1500.0,
    "standard": 3200.0,
    "comfortable": 5200.0,
    "premium": 9500.0,
}

_STYLE_DAILY_FOOD_BDT = {
    "budget": 550.0,
    "standard": 1100.0,
    "comfortable": 1650.0,
    "premium": 2600.0,
}

_INTL_MARKERS = {"thailand", "bangkok", "malaysia", "kuala lumpur", "singapore", "japan", "indonesia", "bali", "nepal", "india", "europe"}


def _pick_transport_fare(options: list[dict], style: str) -> Optional[dict]:
    priced = [o for o in options if o.get("price_amount") is not None]
    if not priced:
        return None
    priced_sorted = sorted(priced, key=lambda x: float(x["price_amount"]))
    if style == "budget":
        return priced_sorted[0]
    if style == "premium":
        return priced_sorted[-1]
    mid = len(priced_sorted) // 2
    return priced_sorted[mid]


def _pick_stay(options: list[dict], style: str) -> Optional[dict]:
    priced = [o for o in options if o.get("nightly_price") is not None]
    if not priced:
        return None
    # Prefer exact budget_tier match first
    exact = [o for o in priced if (o.get("budget_tier") or "").lower() == style]
    pool = exact or priced
    pool.sort(key=lambda x: float(x["nightly_price"]))
    return pool[0]


def calculate_trip_budget(db: Session, req: BudgetRequest) -> dict:
    """Calculates a transparent, auditable trip budget with per-line provenance."""
    target_curr = req.currency.strip().upper()
    nights = max(req.duration_days - 1, 1)
    rooms_needed = max(1, math.ceil(req.travelers_count / 2))
    is_intl = any(m in req.destination.lower() for m in _INTL_MARKERS)

    line_items: list[dict] = []
    unverified_exclusions: list[str] = []

    def _to_bdt(amount: float, from_curr: str) -> float:
        if from_curr.upper() == "BDT":
            return round(amount, 2)
        return convert_currency(amount, from_curr, "BDT", allow_live_fx=req.allow_live_fx)["converted_amount"]

    def _from_bdt(amount_bdt: float) -> float:
        if target_curr == "BDT":
            return round(amount_bdt, 2)
        return convert_currency(amount_bdt, "BDT", target_curr, allow_live_fx=req.allow_live_fx)["converted_amount"]

    # 1. Intercity / International Transport (round-trip)
    t_opts = query_transport_options(db, req.origin, req.destination, mode=req.transport_mode)
    chosen_t = _pick_transport_fare(t_opts, req.travel_style)
    if chosen_t:
        unit_amt_bdt = _to_bdt(float(chosen_t["price_amount"]), chosen_t["currency"])
        if chosen_t.get("unit") == "per_vehicle":
            t_total_bdt = round(unit_amt_bdt * 2, 2)
            formula = f"{unit_amt_bdt:,.0f} BDT/vehicle * 2 ways"
        else:
            t_total_bdt = round(unit_amt_bdt * req.travelers_count * 2, 2)
            formula = f"{unit_amt_bdt:,.0f} BDT/person * {req.travelers_count} pax * 2 ways"
        line_items.append({
            "category": "transport",
            "label": f"{chosen_t.get('provider') or chosen_t['mode'].title()} ({chosen_t['seat_class']}) {req.origin} <-> {req.destination}",
            "formula": formula,
            "total_bdt": t_total_bdt,
            "total_requested": _from_bdt(t_total_bdt),
            "price_type": chosen_t["price_type"],
            "source_url": chosen_t.get("source_url"),
        })
    else:
        est_one_way = 22000.0 if is_intl else 900.0
        t_total_bdt = round(est_one_way * req.travelers_count * 2, 2)
        line_items.append({
            "category": "transport",
            "label": f"Estimated intercity/air transport ({req.origin} <-> {req.destination})",
            "formula": f"{est_one_way:,.0f} BDT est. one-way * {req.travelers_count} pax * 2 ways",
            "total_bdt": t_total_bdt,
            "total_requested": _from_bdt(t_total_bdt),
            "price_type": "estimated",
            "source_url": None,
        })
        unverified_exclusions.append(
            f"No recorded DB corridor price found for {req.origin} -> {req.destination}; baseline transport estimate used."
        )

    # 2. Accommodation
    stay_opts = query_accommodation_options(db, req.destination, budget_tier=req.travel_style)
    if not stay_opts:
        stay_opts = query_accommodation_options(db, req.destination, budget_tier=None)
    chosen_stay = _pick_stay(stay_opts, req.travel_style)
    if chosen_stay:
        nightly_bdt = _to_bdt(float(chosen_stay["nightly_price"]), chosen_stay["currency"])
        stay_total_bdt = round(nightly_bdt * nights * rooms_needed, 2)
        line_items.append({
            "category": "accommodation",
            "label": f"{chosen_stay['name']} ({chosen_stay['room_type']})",
            "formula": f"{nightly_bdt:,.0f} BDT/night * {nights} night(s) * {rooms_needed} room(s)",
            "total_bdt": stay_total_bdt,
            "total_requested": _from_bdt(stay_total_bdt),
            "price_type": chosen_stay["price_type"],
            "source_url": chosen_stay.get("source_url"),
        })
    else:
        nightly_bdt = _STYLE_TO_TIER_FALLBACK_NIGHTLY_BDT[req.travel_style] * (1.8 if is_intl else 1.0)
        stay_total_bdt = round(nightly_bdt * nights * rooms_needed, 2)
        line_items.append({
            "category": "accommodation",
            "label": f"Estimated {req.travel_style} accommodation in {req.destination}",
            "formula": f"{nightly_bdt:,.0f} BDT/night est. * {nights} night(s) * {rooms_needed} room(s)",
            "total_bdt": stay_total_bdt,
            "total_requested": _from_bdt(stay_total_bdt),
            "price_type": "estimated",
            "source_url": None,
        })

    # 3. Food & Meals
    food_obs = query_food_and_activity_observations(db, req.destination)
    daily_meal_bdt = _STYLE_DAILY_FOOD_BDT[req.travel_style] * (2.1 if is_intl else 1.0)
    food_ptype = "estimated"
    food_src = None

    if food_obs["restaurants"]:
        avg_meals = [r["avg_meal_cost_bdt"] for r in food_obs["restaurants"] if r["avg_meal_cost_bdt"]]
        if avg_meals:
            daily_meal_bdt = round((sum(avg_meals) / len(avg_meals)) * 3.0, 2)
            food_ptype = "recently_observed"
            food_src = food_obs["restaurants"][0].get("source_url")
    else:
        # Match style-aware general observation if available
        style_food = [
            o for o in food_obs["observations"]
            if o["entity_type"] == "food" and req.travel_style in o["item_label"].lower()
            and ("southeast asia" in o["item_label"].lower()) == is_intl
        ]
        if style_food:
            daily_meal_bdt = _to_bdt(float(style_food[0]["amount"]), style_food[0]["currency"])
            food_ptype = style_food[0]["price_type"]
            food_src = style_food[0].get("source_url")

    food_total_bdt = round(daily_meal_bdt * req.duration_days * req.travelers_count, 2)
    line_items.append({
        "category": "food",
        "label": f"Daily meals ({req.travel_style} tier)",
        "formula": f"{daily_meal_bdt:,.0f} BDT/person/day * {req.duration_days} days * {req.travelers_count} pax",
        "total_bdt": food_total_bdt,
        "total_requested": _from_bdt(food_total_bdt),
        "price_type": food_ptype,
        "source_url": food_src,
    })

    # 4. Local Transport / Guide / Boat & Entrance Fees
    if req.include_local_guide_or_boat:
        local_obs = [
            o for o in food_obs["observations"]
            if o["entity_type"] in ("guide", "activity")
            and any(w in o["item_label"].lower() for w in req.destination.lower().split())
        ]
        if local_obs:
            obs_item = local_obs[0]
            obs_bdt = _to_bdt(float(obs_item["amount"]), obs_item["currency"])
            line_items.append({
                "category": "activity",
                "label": obs_item["item_label"],
                "formula": f"{obs_bdt:,.0f} BDT * 1 group unit",
                "total_bdt": obs_bdt,
                "total_requested": _from_bdt(obs_bdt),
                "price_type": obs_item["price_type"],
                "source_url": obs_item.get("source_url"),
            })
        else:
            local_est_bdt = round((1200.0 if is_intl else 500.0) * req.duration_days * req.travelers_count, 2)
            line_items.append({
                "category": "transport",
                "label": f"Local transit (CNG / metro / boat / internal shuttle) in {req.destination}",
                "formula": f"{(1200 if is_intl else 500)} BDT/person/day * {req.duration_days} days * {req.travelers_count} pax",
                "total_bdt": local_est_bdt,
                "total_requested": _from_bdt(local_est_bdt),
                "price_type": "estimated",
                "source_url": None,
            })

    # Include known Destination entrance fees if verified/present; flag unknowns honestly
    pat = f"%{req.destination.strip()}%"
    dist_ids = db.scalars(select(District.id).where(District.name_en.ilike(pat))).all()
    dest_filters = [Destination.name_en.ilike(pat)]
    if dist_ids:
        dest_filters.append(Destination.district_id.in_(dist_ids))
    dest_matches = db.scalars(select(Destination).where(or_(*dest_filters)).limit(5)).all()

    known_fees = [d for d in dest_matches if d.entrance_fee_bdt is not None and d.entrance_fee_bdt > 0]
    for dm in known_fees[:3]:
        fee_total_bdt = round(float(dm.entrance_fee_bdt) * req.travelers_count, 2)
        line_items.append({
            "category": "ticket",
            "label": f"Entrance ticket: {dm.name_en}",
            "formula": f"{dm.entrance_fee_bdt:,.0f} BDT/person * {req.travelers_count} pax",
            "total_bdt": fee_total_bdt,
            "total_requested": _from_bdt(fee_total_bdt),
            "price_type": "confirmed" if dm.entrance_fee_status == "confirmed" else "estimated",
            "source_url": None,
        })
    unknown_fee_dests = [d.name_en for d in dest_matches if d.entrance_fee_bdt is None]
    if unknown_fee_dests:
        unverified_exclusions.append(
            f"Entrance/permit fees unverified (omitted rather than guessed) for: {', '.join(unknown_fee_dests[:4])}."
        )

    # 5. Contingency Reserve
    subtotal_bdt = round(sum(item["total_bdt"] for item in line_items), 2)
    contingency_bdt = round(subtotal_bdt * (req.contingency_pct / 100.0), 2)
    if contingency_bdt > 0:
        line_items.append({
            "category": "contingency",
            "label": f"Emergency & price-variance contingency ({req.contingency_pct:.0f}%)",
            "formula": f"{subtotal_bdt:,.0f} BDT * {req.contingency_pct:.1f}%",
            "total_bdt": contingency_bdt,
            "total_requested": _from_bdt(contingency_bdt),
            "price_type": "estimated",
            "source_url": None,
        })

    grand_total_bdt = round(subtotal_bdt + contingency_bdt, 2)
    grand_total_req = _from_bdt(grand_total_bdt)
    per_person_bdt = round(grand_total_bdt / req.travelers_count, 2)
    per_person_req = round(grand_total_req / req.travelers_count, 2)

    # Price provenance aggregation
    provenance_totals_bdt: dict[str, float] = {}
    for li in line_items:
        pt = li["price_type"]
        provenance_totals_bdt[pt] = round(provenance_totals_bdt.get(pt, 0.0) + li["total_bdt"], 2)

    alt_curr = "USD" if target_curr == "BDT" else "BDT"
    alt_conv = convert_currency(grand_total_req, target_curr, alt_curr, allow_live_fx=req.allow_live_fx)

    saved_trip_id = None
    if req.save_trip_plan:
        tid = req.thread_id or f"trip-{uuid.uuid4().hex[:10]}"
        plan = TripPlan(
            workspace_id=req.workspace_id,
            thread_id=tid,
            origin=req.origin,
            destination_summary=req.destination,
            duration_days=req.duration_days,
            travelers_count=req.travelers_count,
            total_estimated_bdt=grand_total_bdt,
            itinerary_payload={"budget_line_items": line_items, "travel_style": req.travel_style},
        )
        db.add(plan)
        db.flush()
        for li in line_items:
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
        saved_trip_id = plan.id

    return {
        "origin": req.origin,
        "destination": req.destination,
        "duration_days": req.duration_days,
        "nights": nights,
        "travelers_count": req.travelers_count,
        "rooms_allocated": rooms_needed,
        "travel_style": req.travel_style,
        "currency": target_curr,
        "group_total": grand_total_req,
        "per_person_total": per_person_req,
        "group_total_bdt": grand_total_bdt,
        "per_person_bdt": per_person_bdt,
        "secondary_currency_equivalent": alt_conv,
        "line_items": line_items,
        "provenance_breakdown_bdt": provenance_totals_bdt,
        "unverified_or_excluded_items": unverified_exclusions,
        "saved_trip_plan_id": saved_trip_id,
    }
