"""
Intent Understanding Agent (Section 2.2):
Extracts structured TravelIntentSchema from incomplete or complete user queries,
classifies scope (bangladesh / international / mixed / unknown), and asks ONLY
for essential missing information to prevent wasted downstream calls.
"""

import re
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from travel_intel.agents.llm_client import invoke_agent_llm, parse_json_object
from travel_intel.db.models import Country, District, Division
from travel_intel.schemas import TravelIntentSchema

_BANGLISH_ALIASES: dict[str, str] = {
    "shundor bon": "Sundarbans",
    "shundorbon": "Sundarbans",
    "sundor bon": "Sundarbans",
    "sundorbon": "Sundarbans",
    "sundarban": "Sundarbans",
    "sundarbans": "Sundarbans",
    "bandorbon": "Bandarban",
    "bandorban": "Bandarban",
    "shrimongol": "Sreemangal",
    "srimongol": "Sreemangal",
    "sreemongol": "Sreemangal",
    "khagrachori": "Khagrachhari",
    "khagrachari": "Khagrachhari",
    "cox bazar": "Cox's Bazar",
    "coxs bazar": "Cox's Bazar",
    "coxsbazar": "Cox's Bazar",
    "saint martin": "Saint Martin",
    "st martin": "Saint Martin",
    "narikel jinjira": "Saint Martin",
    "tanguar": "Tanguar Haor",
    "tangur": "Tanguar Haor",
    "kuakata": "Kuakata",
    "ratargul": "Ratargul",
    "jaflong": "Jaflong",
    "sajek": "Sajek",
    "rangamati": "Rangamati",
    "birishiri": "Birishiri",
    "nikli": "Nikli",
    "sitakunda": "Sitakunda",
    "paharpur": "Paharpur",
    "mahasthangarh": "Mahasthangarh",
    "bichanakandi": "Bichanakandi",
}

_BD_LANDMARKS = {
    "cox's bazar", "coxs bazar", "sajek", "sylhet", "bandarban", "rangamati",
    "khagrachhari", "sundarbans", "sundarban", "jaflong", "ratargul", "tanguar haor",
    "kuakata", "saint martin", "st. martin", "st martin", "paharpur", "mahasthangarh",
    "bagerhat", "srimangal", "sreemangal", "kaptai", "keokradong", "jadipai",
    "nafakhum", "bichanakandi", "boga lake", "tanguar", "lawachara", "sitakunda",
    "sonargaon", "mainamati", "lalbagh", "nikli", "birishiri", "bangladesh", "dhaka",
}

# Phonetic / Banglish normalization -> canonical English place name
_BANGLISH_ALIASES: dict[str, str] = {
    "shundor bon": "Sundarbans",
    "shundorbon": "Sundarbans",
    "shundarbon": "Sundarbans",
    "sundorbon": "Sundarbans",
    "sundor bon": "Sundarbans",
    "sundarban": "Sundarbans",
    "bandorbon": "Bandarban",
    "bandorban": "Bandarban",
    "shrimongol": "Sreemangal",
    "srimongol": "Sreemangal",
    "srimangal": "Sreemangal",
    "khagrachori": "Khagrachhari",
    "khagrachari": "Khagrachhari",
    "cox bazar": "Cox's Bazar",
    "coxsbazar": "Cox's Bazar",
    "coxs bazar": "Cox's Bazar",
    "shilet": "Sylhet",
    "sylet": "Sylhet",
    "tangur": "Tanguar Haor",
    "narikel jinjira": "Saint Martin",
    "kuakata": "Kuakata",
    "rangamati": "Rangamati",
    "paharpur": "Paharpur",
    "shat gambuj": "Bagerhat",
    "sixty dome": "Bagerhat",
    "chittagong": "Chattogram",
    "chittagaon": "Chattogram",
    "chitagaon": "Chattogram",
    "chittagonj": "Chattogram",
    "chattogram": "Chattogram",
    "comilla": "Cumilla",
    "bogra": "Bogura",
    "barisal": "Barishal",
    "jessore": "Jashore",
}

_INTL_TARGETS = {
    "thailand", "bangkok", "phuket", "chiang mai", "malaysia", "kuala lumpur",
    "langkawi", "penang", "singapore", "japan", "tokyo", "kyoto", "osaka",
    "indonesia", "bali", "jakarta", "nepal", "kathmandu", "pokhara", "india",
    "kolkata", "darjeeling", "delhi", "sikkim", "europe", "paris", "london",
    "switzerland", "italy", "rome", "vietnam", "sri lanka", "maldives", "dubai",
}

_SCENERY_WORDS = {
    "waterfall", "waterfalls", "hills", "hill", "mountain", "mountains", "beach",
    "island", "haor", "wetland", "lake", "river", "forest", "swamp", "tea garden",
    "archaeological", "historical", "heritage", "cultural", "religious", "temple",
    "mosque", "resort", "cave", "valley",
}

_INTEREST_WORDS = {
    "hidden", "offbeat", "lesser-known", "trekking", "hiking", "boating",
    "photography", "blog", "blogs", "experience", "food", "family", "solo",
    "backpacking", "budget", "luxury", "visa", "transport", "route",
}


def _extract_deterministic_intent(
    query: str,
    db: Optional[Session],
    default_origin: Optional[str] = "Dhaka",
) -> TravelIntentSchema:
    q = query.strip()
    lower = q.lower()

    # 1. Match explicit origin ("from Dhaka", "Dhaka to Thailand", "Sylhet theke ...")
    origin: Optional[str] = default_origin
    origin_m = re.search(r"\bfrom\s+([a-zA-Z\s]{2,25}?)(?:\s+to\b|\s*,|$)", q, re.IGNORECASE)
    theke_m = re.search(r"\b([a-zA-Z]{3,22})\s+theke\b", q, re.IGNORECASE)
    to_m = re.search(r"^([a-zA-Z]{3,22})\s+to\b", q.strip(), re.IGNORECASE)
    if origin_m:
        origin = origin_m.group(1).strip().title()
    elif theke_m:
        origin = theke_m.group(1).strip().title()
    elif to_m and to_m.group(1).lower() not in {"plan", "how", "best", "trip", "go", "want"}:
        origin = to_m.group(1).strip().title()
    elif re.search(r"\bdhaka\s+to\b", lower):
        origin = "Dhaka"

    # 2. Match BD districts/divisions (strictly ISO=BGD) & international countries/cities
    bd_hits: list[str] = []
    intl_hits: list[str] = []

    def _is_pure_origin(place_name: str) -> bool:
        if not origin:
            return False
        p = re.escape(place_name.strip().lower())
        return place_name.strip().lower() == origin.lower() and bool(
            re.search(rf"\b(?:from\s+{p}|{p}\s+to|{p}\s+theke)\b", lower)
        )

    if db is not None:
        bd_dists = db.scalars(
            select(District)
            .join(Division, District.division_id == Division.id)
            .join(Country, Division.country_id == Country.id)
            .where(Country.iso_code == "BGD")
        ).all()
        for d in bd_dists:
            if not _is_pure_origin(d.name_en) and re.search(rf"\b{re.escape(d.name_en.lower())}\b", lower):
                bd_hits.append(d.name_en)
        if not bd_hits:
            bd_divs = db.scalars(
                select(Division)
                .join(Country, Division.country_id == Country.id)
                .where(Country.iso_code == "BGD")
            ).all()
            for dv in bd_divs:
                if not _is_pure_origin(dv.name_en) and re.search(rf"\b{re.escape(dv.name_en.lower())}\b", lower):
                    bd_hits.append(dv.name_en)

        intl_countries = db.scalars(select(Country).where(Country.iso_code != "BGD")).all()
        for c in intl_countries:
            cname = c.name_en.split("(")[0].strip()
            if cname and re.search(rf"\b{re.escape(cname.lower())}\b", lower):
                intl_hits.append(cname)

    for alias_k, canonical in _BANGLISH_ALIASES.items():
        if alias_k in lower and canonical.lower() not in [h.lower() for h in bd_hits]:
            bd_hits.append(canonical)

    for alias_pat, canonical in _BANGLISH_ALIASES.items():
        if re.search(rf"\b{re.escape(alias_pat)}\b", lower):
            if not _is_pure_origin(canonical) and canonical.lower() not in [h.lower() for h in bd_hits]:
                bd_hits.append(canonical)

    for lm in _BD_LANDMARKS:
        if lm in lower:
            if _is_pure_origin(lm):
                continue
            if lm not in [h.lower() for h in bd_hits]:
                bd_hits.append(lm.title())

    for t in _INTL_TARGETS:
        if re.search(rf"\b{re.escape(t)}\b", lower) and t.title() not in intl_hits:
            intl_hits.append(t.title())

    # Determine scope & destination
    if bd_hits and intl_hits:
        scope = "mixed"
        destination = f"{bd_hits[0]} / {intl_hits[0]}"
    elif intl_hits:
        scope = "international"
        destination = intl_hits[0]
    elif bd_hits:
        scope = "bangladesh"
        # Prefer specific attraction or district over country word "Bangladesh"
        non_country = [h for h in bd_hits if h.lower() not in {"bangladesh", "dhaka"}] or bd_hits
        destination = non_country[0]
    else:
        scope = "unknown"
        destination = None

    # 3. Extract duration, travelers, budget, currency
    duration_days = None
    dur_m = re.search(r"(\d{1,2})\s*(?:days?|nights?)", lower)
    if dur_m:
        val = int(dur_m.group(1))
        if 1 <= val <= 90:
            duration_days = val

    travelers_count = 1
    trav_m = re.search(r"(\d{1,2})\s*(?:people|persons|travelers|travellers|friends|adults)", lower)
    if trav_m:
        travelers_count = min(max(int(trav_m.group(1)), 1), 50)
    elif "couple" in lower:
        travelers_count = 2
    elif "family" in lower:
        travelers_count = 4

    budget_amount = None
    budget_currency = "BDT"
    usd_m = re.search(r"(?:\$|usd\s*)(\d[\d,]*)", lower)
    bdt_m = re.search(r"(?:bdt|tk|taka|৳)\s*(\d[\d,]*)|(\d[\d,]*)\s*(?:k\b|bdt|tk|taka)", lower)
    if usd_m:
        budget_amount = float(usd_m.group(1).replace(",", ""))
        budget_currency = "USD"
    elif bdt_m:
        num_str = bdt_m.group(1) or bdt_m.group(2)
        val = float(num_str.replace(",", ""))
        if re.search(rf"\b{re.escape(num_str)}\s*k\b", lower):
            val *= 1000.0
        if val > 0:
            budget_amount = val
            budget_currency = "BDT"

    # 4. Scenery, interests, transport, travel style
    desired_scenery = [w for w in sorted(_SCENERY_WORDS) if re.search(rf"\b{re.escape(w)}\b", lower)]
    interests = [w for w in sorted(_INTEREST_WORDS) if re.search(rf"\b{re.escape(w)}\b", lower)]

    transport_prefs = []
    for mode in ("train", "bus", "flight", "boat", "ferry", "car", "cng", "metro"):
        if re.search(rf"\b{mode}\b", lower):
            transport_prefs.append(mode)

    style = "standard"
    if any(w in lower for w in ("budget", "cheap", "backpack")):
        style = "budget"
    elif any(w in lower for w in ("luxury", "resort", "premium", "5 star", "5-star")):
        style = "premium"
    elif "comfortable" in lower or "family" in lower:
        style = "comfortable"

    missing: list[str] = []
    if destination is None and not desired_scenery and "hidden" not in interests:
        missing.append("destination_or_region")

    return TravelIntentSchema(
        origin=origin,
        destination=destination,
        scope=scope,
        duration_days=duration_days,
        travelers_count=travelers_count,
        budget_amount=budget_amount,
        budget_currency=budget_currency,
        transport_preferences=transport_prefs,
        interests=interests,
        desired_scenery=desired_scenery,
        travel_style=style,
        missing_critical_info=missing,
    )


def understand_travel_intent(
    query: str,
    db: Optional[Session] = None,
    default_origin: Optional[str] = "Dhaka",
    use_llm: bool = True,
) -> TravelIntentSchema:
    """
    Combines deterministic geo-entity extraction (including Banglish phonetic aliases)
    with optional LLM refinement ONLY when deterministic scope/destination remain ambiguous.
    """
    base = _extract_deterministic_intent(query, db=db, default_origin=default_origin)
    # Fast-path: avoid redundant 5-9s LLM call when destination & scope are already resolved!
    if not use_llm or (base.scope != "unknown" and base.destination is not None):
        return base

    sys_prompt = (
        "You are an Intent Understanding Agent for a Bangladesh-first & global travel intelligence platform. "
        "Note: users may write Banglish (romanized Bengali), e.g., 'shundor bon' = Sundarbans, 'kothay ghurbo' = where to visit. "
        "Extract structured travel parameters strictly from the user query without inventing fields. "
        "Return JSON matching keys: origin, destination, scope (bangladesh|international|mixed|unknown), "
        "travel_dates, duration_days, travelers_count, budget_amount, budget_currency, "
        "transport_preferences, accommodation_preferences, interests, desired_scenery, "
        "accessibility_requirements, travel_style (budget|standard|comfortable|premium), "
        "missing_critical_info (list of essential gaps ONLY if request cannot be researched without them)."
    )
    raw, _ = invoke_agent_llm(sys_prompt, f"User query: {query}\nBaseline parse: {base.model_dump_json()}")
    parsed = parse_json_object(raw)
    if not parsed:
        return base

    # Safely merge LLM refinements while preserving deterministic Bangladesh geo detection
    merged = base.model_dump()
    for k, v in parsed.items():
        if k not in merged or v is None:
            continue
        if k == "scope" and base.scope != "unknown":
            continue
        if k == "destination" and base.destination is not None:
            continue
        merged[k] = v

    # Only treat fields as critical blockers when destination AND scenery are absent.
    if merged.get("destination") or merged.get("desired_scenery"):
        merged["missing_critical_info"] = []
    else:
        merged["missing_critical_info"] = list(
            dict.fromkeys(
                [m for m in (merged.get("missing_critical_info") or []) if m in ("destination_or_region", "origin", "scope")]
                or ["destination_or_region"]
            )
        )

    try:
        return TravelIntentSchema(**merged)
    except Exception:
        return base
