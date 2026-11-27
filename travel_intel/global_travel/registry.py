"""
Data-Driven Global Travel Registry & Seeder (Phase 8):
Supports adding any country, state/province, city, landmark, transport corridor,
accommodation tier, and BD-origin visa rule through the shared database schema
with zero country-specific code branches.
"""

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from travel_intel.db.models import (
    Accommodation,
    AccommodationPrice,
    Country,
    Destination,
    DestinationCategory,
    District,
    Division,
    EvidenceRecord,
    TransportationPrice,
    TransportationProvider,
    TransportationRoute,
    VisaInformation,
)


class CitySeedInput(BaseModel):
    name_en: str
    division_name: str = "Primary Region"
    latitude: Optional[float] = None
    longitude: Optional[float] = None


class CountryRegistrationInput(BaseModel):
    iso_code: str = Field(min_length=3, max_length=3)
    name_en: str = Field(min_length=2)
    currency_code: str = Field(min_length=3, max_length=10)
    visa_policy: str = "visa_required"
    fee_usd: Optional[float] = None
    processing_days: Optional[str] = None
    requirements_summary: Optional[str] = None
    official_source_url: Optional[str] = None
    cities: list[CitySeedInput] = Field(default_factory=list)


_PRIORITY_COUNTRIES = [
    {
        "iso_code": "THA",
        "name_en": "Thailand",
        "currency_code": "THB",
        "visa": ("visa_required", 40.0, "5-7 working days", "BD passport, bank statement & solvency, air ticket, hotel booking (sticker/e-visa via Thai Embassy Dhaka).", "https://dhaka.thaiembassy.org/"),
        "regions": [("Central Thailand", "Bangkok", 13.7563, 100.5018), ("Southern Thailand", "Phuket", 7.8804, 98.3923), ("Northern Thailand", "Chiang Mai", 18.7883, 98.9853)],
        "landmarks": [
            ("grand-palace-bangkok", "Grand Palace", "Bangkok", "heritage_archaeology", 13.7500, 100.4913, ["heritage", "temple", "architecture"], "Historic royal complex and Wat Phra Kaew in central Bangkok.", "https://en.wikipedia.org/wiki/Grand_Palace"),
            ("wat-arun-bangkok", "Wat Arun (Temple of Dawn)", "Bangkok", "cultural_religious", 13.7437, 100.4889, ["heritage", "river", "temple"], "Riverside Buddhist temple along the Chao Phraya River.", "https://en.wikipedia.org/wiki/Wat_Arun"),
            ("maya-bay-phuket", "Phi Phi & Maya Bay Excursion", "Phuket", "beach_island", 7.6781, 98.7658, ["beach", "island", "sea"], "Limestone cliff lagoon reachable by speedboat/ferry from Phuket or Krabi.", "https://en.wikipedia.org/wiki/Ko_Phi_Phi_Le"),
        ],
        "local_routes": [("Bangkok", "Phuket", "Thai Domestic Air", "flight", 85, 840.0, "DMK/BKK -> HKT domestic flight", 2800.0, "BDT")],
        "stays": [("Bangkok Central Metro Stay", "Bangkok", "hotel", "standard", "Superior Double", 5800.0, "BDT")],
    },
    {
        "iso_code": "MYS",
        "name_en": "Malaysia",
        "currency_code": "MYR",
        "visa": ("e_visa", 30.0, "3-5 working days", "Malaysia eVISA for Bangladeshi tourists with confirmed return ticket, hotel booking, and financial proof.", "https://malaysiavisa.imi.gov.my/"),
        "regions": [("Federal Territory", "Kuala Lumpur", 3.1390, 101.6869), ("Kedah", "Langkawi", 6.3500, 99.8000), ("Penang", "George Town", 5.4141, 100.3288)],
        "landmarks": [
            ("petronas-towers-kl", "Petronas Twin Towers & KLCC", "Kuala Lumpur", "cultural_religious", 3.1579, 101.7116, ["city", "skyline", "park"], "Iconic twin skyscrapers connected by the Skybridge in Kuala Lumpur.", "https://en.wikipedia.org/wiki/Petronas_Towers"),
            ("batu-caves-kl", "Batu Caves", "Kuala Lumpur", "heritage_archaeology", 3.2379, 101.6840, ["cave", "heritage", "temple"], "Limestone hill cave temple north of Kuala Lumpur accessible via KTM Komuter rail.", "https://en.wikipedia.org/wiki/Batu_Caves"),
            ("langkawi-sky-bridge", "Langkawi Sky Bridge", "Langkawi", "hills_clouds", 6.3863, 99.6626, ["hills", "island", "viewpoint"], "Curved pedestrian cable-stayed bridge above Gunung Mat Cincang.", "https://en.wikipedia.org/wiki/Langkawi_Sky_Bridge"),
        ],
        "local_routes": [("Kuala Lumpur", "Langkawi", "Malaysia Domestic Air", "flight", 65, 415.0, "KUL -> LGK domestic flight", 3200.0, "BDT")],
        "stays": [("Kuala Lumpur Bukit Bintang Stay", "Kuala Lumpur", "hotel", "standard", "Standard Queen", 5400.0, "BDT")],
    },
    {
        "iso_code": "SGP",
        "name_en": "Singapore",
        "currency_code": "SGD",
        "visa": ("visa_required", 30.0, "5-7 working days", "Entry visa required for BD passport via authorized visa agents with Letter of Introduction (LOI) or invitation.", "https://www.ica.gov.sg/"),
        "regions": [("Central Region", "Singapore City", 1.3521, 103.8198)],
        "landmarks": [
            ("gardens-by-the-bay-sg", "Gardens by the Bay", "Singapore City", "forest_wildlife", 1.2816, 103.8636, ["park", "river", "city"], "Waterfront nature park featuring Supertree Grove and cooled conservatories near MRT Bayfront.", "https://en.wikipedia.org/wiki/Gardens_by_the_Bay"),
            ("sentosa-island-sg", "Sentosa Island", "Singapore City", "beach_island", 1.2494, 103.8303, ["beach", "island"], "Resort island south of downtown linked by Sentosa Express monorail.", "https://en.wikipedia.org/wiki/Sentosa"),
        ],
        "local_routes": [("Dhaka", "Singapore", "Singapore Corridor Carrier", "flight", 255, 2900.0, "DAC -> SIN Changi International Airport", 33500.0, "BDT")],
        "stays": [("Singapore Little India / Bugis Budget Hotel", "Singapore City", "hotel", "budget", "Compact Queen", 11500.0, "BDT")],
    },
    {
        "iso_code": "JPN",
        "name_en": "Japan",
        "currency_code": "JPY",
        "visa": ("visa_required", 0.0, "5-7 working days", "Temporary Visitor Sticker Visa via Embassy of Japan in Dhaka (no embassy fee for Bangladeshi nationals per historical policy; verify current VFS rules).", "https://www.bd.emb-japan.go.jp/"),
        "regions": [("Kanto", "Tokyo", 35.6762, 139.6503), ("Kansai", "Kyoto", 35.0116, 135.7681)],
        "landmarks": [
            ("senso-ji-tokyo", "Senso-ji Temple Asakusa", "Tokyo", "cultural_religious", 35.7148, 139.7967, ["heritage", "temple", "culture"], "Tokyo's oldest Buddhist temple in Asakusa accessible by Tokyo Metro.", "https://en.wikipedia.org/wiki/Sens%C5%8D-ji"),
            ("fushimi-inari-kyoto", "Fushimi Inari-taisha", "Kyoto", "cultural_religious", 34.9671, 135.7727, ["hills", "heritage", "temple"], "Famous Shinto mountain shrine lined with thousands of vermilion torii gates.", "https://en.wikipedia.org/wiki/Fushimi_Inari-taisha"),
        ],
        "local_routes": [("Tokyo", "Kyoto", "JR Tokaido Shinkansen", "train", 135, 450.0, "Tokyo Station -> Kyoto Station bullet train", 11200.0, "BDT")],
        "stays": [("Tokyo Ueno / Asakusa Business Hotel", "Tokyo", "hotel", "standard", "Compact Double", 10500.0, "BDT")],
    },
    {
        "iso_code": "IDN",
        "name_en": "Indonesia",
        "currency_code": "IDR",
        "visa": ("visa_required", 50.0, "5-10 working days", "Ordinary tourist e-Visa / embassy visa required for Bangladeshi passport holders (not eligible for VoA; verify sponsor/bank rules).", "https://evisa.imigrasi.go.id/"),
        "regions": [("Bali Province", "Denpasar / Ubud", -8.5069, 115.2625)],
        "landmarks": [
            ("uluwatu-temple-bali", "Uluwatu Temple", "Denpasar / Ubud", "cultural_religious", -8.8291, 115.0849, ["sea", "cliff", "temple"], "Clifftop Hindu sea temple in southern Bali overlooking the Indian Ocean.", "https://en.wikipedia.org/wiki/Uluwatu_Temple"),
            ("tegallalang-ubud-bali", "Tegallalang Rice Terraces", "Denpasar / Ubud", "hills_clouds", -8.4312, 115.2793, ["hills", "valley", "nature"], "Iconic stepped subak rice paddies north of Ubud.", "https://en.wikipedia.org/wiki/Ubud"),
        ],
        "local_routes": [("Dhaka", "Indonesia", "Connecting International Carrier", "flight", 540, 4450.0, "DAC -> DPS (Ngurah Rai Bali) via KUL or SIN", 42000.0, "BDT")],
        "stays": [("Ubud Boutique Homestay", "Denpasar / Ubud", "guesthouse", "budget", "Garden Room", 3600.0, "BDT")],
    },
    {
        "iso_code": "NPL",
        "name_en": "Nepal",
        "currency_code": "NPR",
        "visa": ("visa_on_arrival", 30.0, "On arrival / online pre-form", "Bangladeshi citizens receive gratis/low-fee Tourist Visa on Arrival at Tribhuvan Airport (KTM) per SAARC quota rules once per calendar year; check passport validity >= 6 months.", "https://www.immigration.gov.np/"),
        "regions": [("Bagmati", "Kathmandu", 27.7172, 85.3240), ("Gandaki", "Pokhara", 28.2096, 83.9856)],
        "landmarks": [
            ("swayambhunath-kathmandu", "Swayambhunath Stupa", "Kathmandu", "cultural_religious", 27.7149, 85.2903, ["hills", "heritage", "temple"], "Hilltop Buddhist stupa complex overlooking the Kathmandu Valley.", "https://en.wikipedia.org/wiki/Swayambhunath"),
            ("phewa-lake-pokhara", "Phewa Lake & Lakeside", "Pokhara", "wetland_haor", 28.2095, 83.9556, ["lake", "hills", "boating"], "Freshwater lake reflecting the Annapurna range in Pokhara.", "https://en.wikipedia.org/wiki/Phewa_Lake"),
        ],
        "local_routes": [("Kathmandu", "Pokhara", "Nepal Tourist Coach / Domestic", "bus", 420, 205.0, "Kathmandu Tourist Bus Park -> Pokhara Lakeside", 1400.0, "BDT")],
        "stays": [("Pokhara Lakeside Standard Hotel", "Pokhara", "hotel", "standard", "Mountain View Double", 3800.0, "BDT")],
    },
    {
        "iso_code": "IND",
        "name_en": "India",
        "currency_code": "INR",
        "visa": ("visa_required", 15.0, "5-15 working days", "Indian Tourist Visa via IVAC Bangladesh with valid utility bill, bank statement, and slot appointment.", "https://www.ivacbd.com/"),
        "regions": [("West Bengal", "Kolkata", 22.5726, 88.3639), ("West Bengal Hills", "Darjeeling", 27.0410, 88.2663)],
        "landmarks": [
            ("victoria-memorial-kolkata", "Victoria Memorial", "Kolkata", "heritage_archaeology", 22.5448, 88.3426, ["heritage", "museum", "park"], "Marble museum and landscaped gardens in central Kolkata near Maidan Metro.", "https://en.wikipedia.org/wiki/Victoria_Memorial,_Kolkata"),
            ("tiger-hill-darjeeling", "Tiger Hill Sunrise Point", "Darjeeling", "hills_clouds", 26.9950, 88.2950, ["hills", "mountain", "viewpoint"], "Mountain viewpoint overlooking Kanchenjunga peaks above Darjeeling.", "https://en.wikipedia.org/wiki/Tiger_Hill,_Darjeeling"),
        ],
        "local_routes": [("Dhaka", "India", "Maitree Express / Air Corridor", "train", 540, 390.0, "Dhaka Cantonment -> Kolkata Chitpur or DAC -> CCU flight", 3200.0, "BDT")],
        "stays": [("Kolkata Park Street / New Market Hotel", "Kolkata", "hotel", "standard", "Standard AC Room", 3500.0, "BDT")],
    },
    {
        "iso_code": "FRA",
        "name_en": "Europe (France / Schengen)",
        "currency_code": "EUR",
        "visa": ("visa_required", 97.0, "15-45 calendar days", "Schengen Type-C Short-Stay Visa applied via VFS/Embassy in Dhaka; requires travel insurance (EUR 30,000), itinerary, solvency, and biometrics.", "https://france-visas.gouv.fr/"),
        "regions": [("Île-de-France", "Paris", 48.8566, 2.3522)],
        "landmarks": [
            ("eiffel-tower-paris", "Eiffel Tower & Champ de Mars", "Paris", "heritage_archaeology", 48.8584, 2.2945, ["heritage", "viewpoint", "city"], "Wrought-iron tower along the Seine accessible via Paris Metro RER C / Line 6.", "https://en.wikipedia.org/wiki/Eiffel_Tower"),
            ("louvre-museum-paris", "Louvre Museum", "Paris", "heritage_archaeology", 48.8606, 2.3376, ["heritage", "museum"], "World-renowned art museum housed in the historic Louvre Palace.", "https://en.wikipedia.org/wiki/Louvre"),
        ],
        "local_routes": [("Dhaka", "Europe", "International Schengen Hub", "flight", 720, 7900.0, "DAC -> CDG (Paris Charles de Gaulle) with 1 stop", 62000.0, "BDT")],
        "stays": [("Paris Central Budget 2-Star Stay", "Paris", "hotel", "budget", "Standard Room", 14500.0, "BDT")],
    },
]


def _get_or_create_division_city(
    db: Session,
    country_id: int,
    div_name: str,
    city_name: str,
    lat: Optional[float] = None,
    lon: Optional[float] = None,
) -> tuple[Division, District, bool]:
    """Unicode-safe case-insensitive division & city resolver for both PostgreSQL and SQLite."""
    clean_div = div_name.strip()
    clean_city = city_name.strip()

    div = next(
        (d for d in db.scalars(select(Division).where(Division.country_id == country_id)).all() if d.name_en.lower() == clean_div.lower()),
        None,
    )
    if not div:
        div = Division(country_id=country_id, name_en=clean_div, latitude=lat, longitude=lon, research_status="researched")
        db.add(div)
        db.flush()

    dist = next(
        (d for d in db.scalars(select(District).where(District.division_id == div.id)).all() if d.name_en.lower() == clean_city.lower()),
        None,
    )
    created_city = False
    if not dist:
        dist = District(
            division_id=div.id,
            name_en=clean_city,
            latitude=lat,
            longitude=lon,
            research_status="researched",
        )
        db.add(dist)
        db.flush()
        created_city = True
    return div, dist, created_city


def register_international_country(db: Session, payload: CountryRegistrationInput) -> dict:
    """
    Dynamically registers or updates any international country, regions/cities,
    and BD-origin visa rule without changing codebase logic.
    """
    iso = payload.iso_code.strip().upper()
    if iso == "BGD":
        raise ValueError("Bangladesh is seeded via the authoritative BD geographical module.")

    country = db.scalar(select(Country).where(Country.iso_code == iso))
    created = False
    if not country:
        country = Country(
            iso_code=iso,
            name_en=payload.name_en.strip(),
            currency_code=payload.currency_code.strip().upper(),
            is_primary_focus=False,
        )
        db.add(country)
        db.flush()
        created = True

    cities_created = 0
    for c in payload.cities:
        _, _, is_new_city = _get_or_create_division_city(
            db, country.id, c.division_name, c.name_en, c.latitude, c.longitude
        )
        if is_new_city:
            cities_created += 1

    visa = db.scalar(
        select(VisaInformation).where(
            VisaInformation.origin_country_code == "BD",
            VisaInformation.destination_country_code == iso,
        )
    )
    if not visa:
        visa = VisaInformation(
            origin_country_code="BD",
            destination_country_code=iso,
            visa_policy=payload.visa_policy,
            fee_usd=payload.fee_usd,
            processing_days=payload.processing_days,
            requirements_summary=payload.requirements_summary,
            official_source_url=payload.official_source_url,
            last_verified_at=datetime.now(timezone.utc),
        )
        db.add(visa)
    db.commit()

    return {
        "country_id": country.id,
        "iso_code": country.iso_code,
        "name_en": country.name_en,
        "created": created,
        "cities_created": cities_created,
    }


def seed_global_baselines(db: Session) -> dict:
    """Idempotently seeds the 8 prioritized BD-origin international destinations."""
    countries_created = 0
    cities_created = 0
    landmarks_created = 0
    routes_created = 0
    stays_created = 0

    cat_cache = {c.slug: c.id for c in db.scalars(select(DestinationCategory)).all()}

    def _get_cat_id(slug: str) -> Optional[int]:
        if slug in cat_cache:
            return cat_cache[slug]
        cat = DestinationCategory(slug=slug, name_en=slug.replace("_", " ").title())
        db.add(cat)
        db.flush()
        cat_cache[slug] = cat.id
        return cat.id

    for item in _PRIORITY_COUNTRIES:
        iso = item["iso_code"]
        country = db.scalar(select(Country).where(Country.iso_code == iso))
        if not country:
            country = Country(
                iso_code=iso,
                name_en=item["name_en"],
                currency_code=item["currency_code"],
                is_primary_focus=False,
            )
            db.add(country)
            db.flush()
            countries_created += 1

        # Visa record
        v_pol, v_fee, v_days, v_sum, v_url = item["visa"]
        visa = db.scalar(
            select(VisaInformation).where(
                VisaInformation.origin_country_code == "BD",
                VisaInformation.destination_country_code == iso,
            )
        )
        if not visa:
            db.add(
                VisaInformation(
                    origin_country_code="BD",
                    destination_country_code=iso,
                    visa_policy=v_pol,
                    fee_usd=v_fee,
                    processing_days=v_days,
                    requirements_summary=v_sum,
                    official_source_url=v_url,
                    last_verified_at=datetime.now(timezone.utc),
                )
            )

        city_map: dict[str, tuple[Division, District]] = {}
        for div_name, city_name, lat, lon in item["regions"]:
            div, dist, is_new_city = _get_or_create_division_city(
                db, country.id, div_name, city_name, lat, lon
            )
            if is_new_city:
                cities_created += 1
            city_map[city_name] = (div, dist)

        for slug, name_en, city_name, cat_slug, lat, lon, feats, summary, src_url in item["landmarks"]:
            if db.scalar(select(Destination).where(Destination.slug == slug)):
                continue
            div_dist = city_map.get(city_name)
            dest = Destination(
                country_id=country.id,
                division_id=div_dist[0].id if div_dist else None,
                district_id=div_dist[1].id if div_dist else None,
                category_id=_get_cat_id(cat_slug),
                slug=slug,
                name_en=name_en,
                latitude=lat,
                longitude=lon,
                coordinates_confirmed=True,
                summary_en=summary,
                scenic_features=feats,
                recommended_duration_hours=2.5,
                discovery_status="partially_verified",
                confidence_score=0.82,
                last_verified_at=datetime.now(timezone.utc),
            )
            db.add(dest)
            db.flush()
            db.add(
                EvidenceRecord(
                    destination_id=dest.id,
                    claim_field="landmark_reference",
                    claim_value=name_en,
                    evidence_excerpt=summary,
                    source_url=src_url,
                    confidence=0.82,
                )
            )
            landmarks_created += 1

        for orig, dest_n, prov_n, mode, mins, km, notes, amt, curr in item["local_routes"]:
            prov = db.scalar(select(TransportationProvider).where(TransportationProvider.name == prov_n))
            if not prov:
                prov = TransportationProvider(name=prov_n, mode=mode, country_id=country.id)
                db.add(prov)
                db.flush()
            existing_r = db.scalar(
                select(TransportationRoute).where(
                    TransportationRoute.origin_name == orig,
                    TransportationRoute.destination_name == dest_n,
                    TransportationRoute.mode == mode,
                )
            )
            if not existing_r:
                r = TransportationRoute(
                    origin_name=orig,
                    destination_name=dest_n,
                    provider_id=prov.id,
                    mode=mode,
                    duration_minutes=mins,
                    distance_km=km,
                    transfer_notes=notes,
                )
                db.add(r)
                db.flush()
                db.add(
                    TransportationPrice(
                        route_id=r.id,
                        seat_class="Standard",
                        price_amount=amt,
                        currency=curr,
                        unit="per_person",
                        price_type="estimated",
                    )
                )
                routes_created += 1

        for acc_n, city_n, cat, tier, room, price, curr in item["stays"]:
            if db.scalar(select(Accommodation).where(Accommodation.name == acc_n)):
                continue
            div_dist = city_map.get(city_n)
            acc = Accommodation(
                name=acc_n,
                district_id=div_dist[1].id if div_dist else None,
                category=cat,
                budget_tier=tier,
                amenities=["Wi-Fi", "AC"],
            )
            db.add(acc)
            db.flush()
            db.add(
                AccommodationPrice(
                    accommodation_id=acc.id,
                    room_type=room,
                    nightly_price=price,
                    currency=curr,
                    price_type="estimated",
                )
            )
            stays_created += 1

    db.commit()
    return {
        "countries_created": countries_created,
        "cities_created": cities_created,
        "landmarks_created": landmarks_created,
        "routes_created": routes_created,
        "stays_created": stays_created,
    }
