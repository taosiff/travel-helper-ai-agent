"""
Idempotent Baseline Transport, Stay & Price Observation Seeder (Phase 6):
Seeds representative Bangladesh domestic corridors & BD-origin international hubs with explicit
source attribution and transparent price_type ('recently_observed' or 'estimated', NEVER fake 'live_quoted').
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from travel_intel.db.models import (
    Accommodation,
    AccommodationPrice,
    Country,
    District,
    PriceObservation,
    TransportationPrice,
    TransportationProvider,
    TransportationRoute,
)

_PROVIDERS = [
    ("Bangladesh Railway", "train", "BGD", "https://eticket.railway.gov.bd/"),
    ("Hanif / Shyamoli Highway Coach", "bus", "BGD", "https://www.shohoz.com/bus-tickets"),
    ("Green Line Paribahan", "bus", "BGD", "https://greenlinebd.com/"),
    ("Biman Bangladesh Airlines", "flight", "BGD", "https://www.biman-airlines.com/"),
    ("US-Bangla Airlines", "flight", "BGD", "https://usbair.com/"),
    ("Sundarban / Suravi Launch", "launch", "BGD", "https://www.biwta.gov.bd/"),
    ("Local Chander Gari / 4WD Syndicate", "car", "BGD", None),
]

_ROUTES = [
    # (origin, dest, prov_name, mode, mins, km, transfer_notes, [(seat_class, amt, curr, unit, ptype, url)])
    (
        "Dhaka", "Sylhet", "Bangladesh Railway", "train", 400, 240.0,
        "Kamalapur/Airport Station -> Sylhet Railway Station (Parabat / Jayantika / Upaban Express).",
        [
            ("Shovon Chair", 375.0, "BDT", "per_person", "recently_observed", "https://eticket.railway.gov.bd/"),
            ("Snigdha AC Chair", 719.0, "BDT", "per_person", "recently_observed", "https://eticket.railway.gov.bd/"),
        ],
    ),
    (
        "Dhaka", "Sylhet", "Green Line Paribahan", "bus", 360, 245.0,
        "Fakirapool/Sayedabad -> Kadamtali Bus Terminal, Sylhet.",
        [
            ("Non-AC Standard", 700.0, "BDT", "per_person", "estimated", "https://www.shohoz.com/bus-tickets"),
            ("AC Business Coach", 1400.0, "BDT", "per_person", "recently_observed", "https://greenlinebd.com/"),
        ],
    ),
    (
        "Dhaka", "Bandarban", "Hanif / Shyamoli Highway Coach", "bus", 540, 315.0,
        "Overnight coach Dhaka -> Bandarban Sadar Bus Terminal.",
        [
            ("Non-AC Chair Coach", 900.0, "BDT", "per_person", "recently_observed", "https://www.shohoz.com/bus-tickets"),
            ("AC Sleeper / Business", 1800.0, "BDT", "per_person", "recently_observed", "https://www.shohoz.com/bus-tickets"),
        ],
    ),
    (
        "Bandarban", "Ruma / Thanchi", "Local Chander Gari / 4WD Syndicate", "car", 180, 75.0,
        "Local 4WD Chander Gari shared or reserved from Bandarban Sadar / Ruma Bazar.",
        [
            ("Reserved 4WD Chander Gari", 4500.0, "BDT", "per_vehicle", "estimated", None),
        ],
    ),
    (
        "Dhaka", "Rangamati", "Hanif / Shyamoli Highway Coach", "bus", 480, 280.0,
        "Overnight coach Dhaka (Sayedabad/Fakirapul) -> Rangamati Sadar Bus Terminal.",
        [
            ("Non-AC Chair Coach", 850.0, "BDT", "per_person", "recently_observed", "https://www.shohoz.com/bus-tickets"),
            ("AC Business Coach", 1600.0, "BDT", "per_person", "estimated", "https://www.shohoz.com/bus-tickets"),
        ],
    ),
    (
        "Rangamati", "Kaptai", "Local Bus / Reserve CNG", "bus", 45, 25.0,
        "Local bus or reserved CNG from Rangamati Sadar to Kaptai Lake area.",
        [
            ("Local Bus", 50.0, "BDT", "per_person", "estimated", None),
            ("Reserved CNG", 800.0, "BDT", "per_vehicle", "estimated", None),
        ],
    ),
    (
        "Dhaka", "Cox's Bazar", "Bangladesh Railway", "train", 510, 414.0,
        "Cox's Bazar Express / Parjatak Express direct from Kamalapur.",
        [
            ("Shovon Chair", 695.0, "BDT", "per_person", "recently_observed", "https://eticket.railway.gov.bd/"),
            ("Snigdha AC Chair", 1325.0, "BDT", "per_person", "recently_observed", "https://eticket.railway.gov.bd/"),
        ],
    ),
    (
        "Dhaka", "Cox's Bazar", "US-Bangla Airlines", "flight", 65, 395.0,
        "Hazrat Shahjalal (DAC) -> Cox's Bazar (CXB).",
        [
            ("Economy One-Way", 4800.0, "BDT", "per_person", "estimated", "https://usbair.com/"),
        ],
    ),
    (
        "Dhaka", "Sunamganj", "Hanif / Shyamoli Highway Coach", "bus", 420, 270.0,
        "Overnight Dhaka -> Sunamganj (gateway for Tanguar Haor via Tahirpur).",
        [
            ("Non-AC Coach", 850.0, "BDT", "per_person", "estimated", "https://www.shohoz.com/bus-tickets"),
        ],
    ),
    (
        "Dhaka", "Khulna", "Bangladesh Railway", "train", 460, 260.0,
        "Sundarban Express / Chitra Express (via Padma Bridge or Bangabandhu Bridge).",
        [
            ("Shovon Chair", 625.0, "BDT", "per_person", "recently_observed", "https://eticket.railway.gov.bd/"),
            ("Snigdha AC Chair", 1200.0, "BDT", "per_person", "recently_observed", "https://eticket.railway.gov.bd/"),
        ],
    ),
    (
        "Dhaka", "Barishal", "Sundarban / Suravi Launch", "launch", 480, 175.0,
        "Sadarghat River Terminal overnight launch -> Barishal Launch Ghat.",
        [
            ("Deck Class", 400.0, "BDT", "per_person", "estimated", "https://www.biwta.gov.bd/"),
            ("Single AC Cabin", 1400.0, "BDT", "per_person", "estimated", "https://www.biwta.gov.bd/"),
        ],
    ),
    (
        "Dhaka", "Rajshahi", "Bangladesh Railway", "train", 340, 256.0,
        "Silk City / Padma / Dhumketu Express from Dhaka Kamalapur.",
        [
            ("Shovon Chair", 450.0, "BDT", "per_person", "recently_observed", "https://eticket.railway.gov.bd/"),
            ("Snigdha AC Chair", 863.0, "BDT", "per_person", "recently_observed", "https://eticket.railway.gov.bd/"),
        ],
    ),
    # BD-Origin International Corridors
    (
        "Dhaka", "Thailand", "Biman Bangladesh Airlines", "flight", 155, 1550.0,
        "DAC -> BKK (Suvarnabhumi Airport, Bangkok).",
        [
            ("Economy One-Way Avg", 24000.0, "BDT", "per_person", "estimated", "https://www.biman-airlines.com/"),
        ],
    ),
    (
        "Dhaka", "Malaysia", "US-Bangla Airlines", "flight", 240, 2610.0,
        "DAC -> KUL (Kuala Lumpur International Airport).",
        [
            ("Economy One-Way Avg", 26500.0, "BDT", "per_person", "estimated", "https://usbair.com/"),
        ],
    ),
    (
        "Dhaka", "Nepal", "Biman Bangladesh Airlines", "flight", 95, 670.0,
        "DAC -> KTM (Tribhuvan International Airport, Kathmandu).",
        [
            ("Economy One-Way Avg", 19500.0, "BDT", "per_person", "estimated", "https://www.biman-airlines.com/"),
        ],
    ),
]

_ACCOMMODATIONS = [
    # (name, district_name, category, tier, room_type, nightly_price, curr, ptype)
    ("Bandarban Hillside Eco Cottage", "Bandarban", "cottage", "budget", "Shared Hill Cottage", 1500.0, "BDT", "estimated"),
    ("Bandarban Valley View Hotel", "Bandarban", "hotel", "standard", "Standard Twin/Double", 3200.0, "BDT", "estimated"),
    ("Sairu / Chimbuk Ridge Resort (Representative)", "Bandarban", "resort", "premium", "Deluxe Hill Suite", 9500.0, "BDT", "estimated"),
    ("Rangamati Lake View Budget Hotel", "Rangamati", "hotel", "budget", "Standard Non-AC Room", 1600.0, "BDT", "estimated"),
    ("Rangamati Peda Ting Ting Resort", "Rangamati", "resort", "standard", "AC Lake-View Double", 3500.0, "BDT", "estimated"),
    ("Rangamati Parjatan Motel", "Rangamati", "hotel", "standard", "AC Standard Room", 2800.0, "BDT", "estimated"),
    ("Sylhet Zindabazar Traveler Inn", "Sylhet", "hotel", "budget", "Standard Non-AC", 1400.0, "BDT", "estimated"),
    ("Sylhet Surma Heritage Stay", "Sylhet", "hotel", "standard", "AC Deluxe Double", 3400.0, "BDT", "estimated"),
    ("Sylhet Tea Estate Eco Resort", "Sylhet", "resort", "premium", "Garden Villa", 9800.0, "BDT", "estimated"),
    ("Cox's Bazar Marine Drive Budget Hotel", "Cox's Bazar", "hotel", "budget", "Economy Double", 1800.0, "BDT", "estimated"),
    ("Cox's Bazar Sea View Standard Hotel", "Cox's Bazar", "hotel", "standard", "AC Sea-Side Room", 4200.0, "BDT", "estimated"),
    ("Bangkok Sukhumvit Budget Guesthouse", "Thailand", "guesthouse", "budget", "Standard Fan/AC Room", 2800.0, "BDT", "estimated"),
    ("Bangkok Central 3-Star Hotel", "Thailand", "hotel", "standard", "Superior Double", 5800.0, "BDT", "estimated"),
]

_GENERAL_OBSERVATIONS = [
    ("food", "Bangladesh budget local meals (3 meals/day)", 550.0, "BDT", "estimated", None),
    ("food", "Bangladesh standard restaurant meals (3 meals/day)", 1100.0, "BDT", "estimated", None),
    ("food", "Bangladesh comfortable/resort dining (3 meals/day)", 2200.0, "BDT", "estimated", None),
    ("guide", "Bandarban registered hill trekking guide (per day per group)", 1200.0, "BDT", "estimated", None),
    ("activity", "Ratargul/Tanguar country boat hire (per boat)", 1500.0, "BDT", "estimated", None),
    ("food", "Southeast Asia standard street + cafe meals (3 meals/day)", 2400.0, "BDT", "estimated", None),
]


def seed_cost_baselines(db: Session) -> dict:
    """Idempotently seeds transport corridors, stay tiers, and price observations."""
    created_providers = 0
    created_routes = 0
    created_accom = 0
    created_obs = 0

    provider_map: dict[str, TransportationProvider] = {}
    for name, mode, iso, url in _PROVIDERS:
        existing = db.scalar(select(TransportationProvider).where(TransportationProvider.name == name))
        if existing:
            provider_map[name] = existing
            continue
        country = db.scalar(select(Country).where(Country.iso_code == iso))
        p = TransportationProvider(name=name, mode=mode, country_id=country.id if country else None, official_url=url)
        db.add(p)
        db.flush()
        provider_map[name] = p
        created_providers += 1

    for orig, dest, pname, mode, mins, km, notes, fares in _ROUTES:
        prov = provider_map.get(pname)
        route = db.scalar(
            select(TransportationRoute).where(
                TransportationRoute.origin_name == orig,
                TransportationRoute.destination_name == dest,
                TransportationRoute.mode == mode,
                TransportationRoute.provider_id == (prov.id if prov else None),
            )
        )
        if not route:
            route = TransportationRoute(
                origin_name=orig,
                destination_name=dest,
                provider_id=prov.id if prov else None,
                mode=mode,
                duration_minutes=mins,
                distance_km=km,
                transfer_notes=notes,
            )
            db.add(route)
            db.flush()
            created_routes += 1

        existing_prices = db.scalar(
            select(func.count(TransportationPrice.id)).where(TransportationPrice.route_id == route.id)
        ) or 0
        if existing_prices == 0:
            for seat, amt, curr, unit, ptype, url in fares:
                db.add(
                    TransportationPrice(
                        route_id=route.id,
                        seat_class=seat,
                        price_amount=amt,
                        currency=curr,
                        unit=unit,
                        price_type=ptype,
                        source_url=url,
                    )
                )

    for acc_name, dist_name, cat, tier, room, price, curr, ptype in _ACCOMMODATIONS:
        existing = db.scalar(select(Accommodation).where(Accommodation.name == acc_name))
        if existing:
            continue
        dist = db.scalar(select(District).where(func.lower(District.name_en) == dist_name.lower()))
        acc = Accommodation(
            name=acc_name,
            district_id=dist.id if dist else None,
            category=cat,
            budget_tier=tier,
            amenities=["Wi-Fi", "Attached Bath"] if tier != "budget" else ["Attached Bath"],
        )
        db.add(acc)
        db.flush()
        db.add(
            AccommodationPrice(
                accommodation_id=acc.id,
                room_type=room,
                nightly_price=price,
                currency=curr,
                price_type=ptype,
            )
        )
        created_accom += 1

    for etype, label, amt, curr, ptype, url in _GENERAL_OBSERVATIONS:
        exists = db.scalar(select(PriceObservation).where(PriceObservation.item_label == label))
        if exists:
            continue
        db.add(
            PriceObservation(
                entity_type=etype,
                item_label=label,
                amount=amt,
                currency=curr,
                price_type=ptype,
                source_url=url,
            )
        )
        created_obs += 1

    db.commit()
    return {
        "providers_created": created_providers,
        "routes_created": created_routes,
        "accommodations_created": created_accom,
        "observations_created": created_obs,
    }
