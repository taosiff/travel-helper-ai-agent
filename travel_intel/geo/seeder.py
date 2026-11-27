"""
Authoritative Bangladesh Administrative Hierarchy Seeder.
Loads cached open-source geocode datasets (8 divisions, 64 districts, 495 upazilas,
4,536+ deduplicated unions) with English + Bangla names, BBS codes, and coordinates.
Never invents missing unions or parent relationships.
"""

import json
import logging
from pathlib import Path
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from travel_intel.db.models import (
    Country,
    DestinationCategory,
    District,
    Division,
    Union,
    Upazila,
)

logger = logging.getLogger("travel_intel.geo.seeder")
DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "bd_geo"

DEFAULT_CATEGORIES = [
    {"slug": "waterfall", "name_en": "Waterfalls & Cascades", "name_bn": "ঝর্ণা ও জলপ্রপাত", "scenery_tags": ["waterfalls", "hills", "trekking"]},
    {"slug": "hills_clouds", "name_en": "Hills, Valleys & Clouds", "name_bn": "পাহাড়, উপত্যকা ও মেঘ", "scenery_tags": ["mountains", "clouds", "green hills"]},
    {"slug": "beach_island", "name_en": "Beaches & Islands", "name_bn": "সমুদ্রসৈকত ও দ্বীপ", "scenery_tags": ["beaches", "islands", "sea"]},
    {"slug": "wetland_haor", "name_en": "Haors, Lakes & Rivers", "name_bn": "হাওর, হ্রদ ও নদী", "scenery_tags": ["lakes", "rivers", "wetlands", "boating"]},
    {"slug": "forest_wildlife", "name_en": "Forests & Mangroves", "name_bn": "বন ও ম্যানগ্রোভ", "scenery_tags": ["forests", "wildlife", "mangrove"]},
    {"slug": "tea_garden", "name_en": "Tea Gardens & Estates", "name_bn": "চা বাগান", "scenery_tags": ["tea gardens", "greenery"]},
    {"slug": "heritage_archaeology", "name_en": "Historical & Archaeological", "name_bn": "ঐতিহাসিক ও প্রত্নতাত্ত্বিক", "scenery_tags": ["historical architecture", "museums", "archaeology"]},
    {"slug": "cultural_religious", "name_en": "Cultural & Religious Sites", "name_bn": "সাংস্কৃতিক ও ধর্মীয় স্থান", "scenery_tags": ["cultural", "mosques", "temples"]},
]


def _to_float(val) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if -90.0 <= f <= 180.0 else None
    except (ValueError, TypeError):
        return None


def _load_json(filename: str) -> list[dict]:
    path = DATA_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Missing authoritative geo dataset: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def seed_bangladesh_geography(db: Session, sync_postgis: bool = True) -> dict:
    """
    Idempotently seeds Country (Bangladesh), 8 Divisions, 64 Districts,
    495 Upazilas, deduplicated Unions, and destination categories.
    """
    # 1. Country
    bd = db.scalar(select(Country).where(Country.iso_code == "BGD"))
    if bd is None:
        bd = Country(
            iso_code="BGD",
            name_en="Bangladesh",
            name_bn="বাংলাদেশ",
            currency_code="BDT",
            is_primary_focus=True,
        )
        db.add(bd)
        db.flush()

    # 2. Destination Categories
    existing_cat_slugs = set(db.scalars(select(DestinationCategory.slug)).all())
    for cat in DEFAULT_CATEGORIES:
        if cat["slug"] not in existing_cat_slugs:
            db.add(DestinationCategory(**cat))
    db.flush()

    # Fast-exit check if already seeded
    existing_div_count = db.scalar(select(func.count(Division.id)).where(Division.country_id == bd.id)) or 0
    existing_dist_count = db.scalar(select(func.count(District.id))) or 0
    existing_upa_count = db.scalar(select(func.count(Upazila.id))) or 0
    existing_uni_count = db.scalar(select(func.count(Union.id))) or 0

    if existing_div_count == 8 and existing_dist_count == 64 and existing_upa_count >= 495 and existing_uni_count >= 4500:
        return {
            "already_seeded": True,
            "country": "Bangladesh",
            "divisions": existing_div_count,
            "districts": existing_dist_count,
            "upazilas": existing_upa_count,
            "unions": existing_uni_count,
        }

    # 3. Divisions (map source id -> DB Division id)
    div_rows = _load_json("divisions.json")
    existing_divs = {d.name_en: d for d in db.scalars(select(Division).where(Division.country_id == bd.id)).all()}
    src_div_to_db: dict[str, int] = {}

    for row in div_rows:
        name = row["name"].strip()
        obj = existing_divs.get(name)
        if obj is None:
            obj = Division(
                country_id=bd.id,
                bbs_code=row.get("bbs_code"),
                name_en=name,
                name_bn=row.get("bn_name"),
                latitude=_to_float(row.get("lat")),
                longitude=_to_float(row.get("lon")),
            )
            db.add(obj)
            db.flush()
            existing_divs[name] = obj
        src_div_to_db[str(row["id"])] = obj.id

    # 4. Districts (64)
    dist_rows = _load_json("districts.json")
    existing_dists = {
        (d.division_id, d.name_en): d for d in db.scalars(select(District)).all()
    }
    src_dist_to_db: dict[str, int] = {}

    for row in dist_rows:
        div_db_id = src_div_to_db[str(row["division_id"])]
        name = row["name"].strip()
        obj = existing_dists.get((div_db_id, name))
        if obj is None:
            obj = District(
                division_id=div_db_id,
                bbs_code=row.get("bbs_code"),
                name_en=name,
                name_bn=row.get("bn_name"),
                latitude=_to_float(row.get("lat")),
                longitude=_to_float(row.get("lon")),
            )
            db.add(obj)
            db.flush()
            existing_dists[(div_db_id, name)] = obj
        src_dist_to_db[str(row["id"])] = obj.id

    # 5. Upazilas (495)
    upa_rows = _load_json("upazilas.json")
    existing_upas = {
        (u.district_id, u.name_en): u for u in db.scalars(select(Upazila)).all()
    }
    src_upa_to_db: dict[str, int] = {}
    new_upas: list[tuple[str, Upazila]] = []

    for row in upa_rows:
        dist_db_id = src_dist_to_db[str(row["district_id"])]
        name = row["name"].strip()
        obj = existing_upas.get((dist_db_id, name))
        if obj is None:
            obj = Upazila(
                district_id=dist_db_id,
                bbs_code=row.get("bbs_code"),
                name_en=name,
                name_bn=row.get("bn_name"),
                latitude=_to_float(row.get("lat")),
                longitude=_to_float(row.get("lon")),
            )
            db.add(obj)
            existing_upas[(dist_db_id, name)] = obj
            new_upas.append((str(row["id"]), obj))
        else:
            src_upa_to_db[str(row["id"])] = obj.id

    db.flush()
    for src_id, obj in new_upas:
        src_upa_to_db[src_id] = obj.id

    # 6. Unions (~4,537 deduplicated)
    # Prefer rows with non-null bbs_code/coordinates; preserve distinct Bangla names (e.g. Natai North/South)
    uni_rows = _load_json("unions.json")
    best_by_key: dict[tuple[int, str], dict] = {}
    for row in uni_rows:
        upa_src_id = str(row["upazilla_id"])
        if upa_src_id not in src_upa_to_db:
            continue
        upa_db_id = src_upa_to_db[upa_src_id]
        name = row["name"].strip()
        bn_name = (row.get("bn_name") or "").strip()
        key = (upa_db_id, name)

        if key in best_by_key:
            prev = best_by_key[key]
            prev_bn = (prev.get("bn_name") or "").strip()
            # If genuine distinct union in same upazila (e.g. Natai North vs South), disambiguate cleanly
            if bn_name and prev_bn and bn_name != prev_bn:
                suffix = "North" if "উত্তর" in bn_name else ("South" if "দক্ষিন" in bn_name or "দক্ষিণ" in bn_name else str(row["id"]))
                key = (upa_db_id, f"{name} ({suffix})")
                best_by_key[key] = row
            elif row.get("bbs_code") and not prev.get("bbs_code"):
                best_by_key[key] = row
        else:
            best_by_key[key] = row

    existing_uni_keys = set(db.execute(select(Union.upazila_id, Union.name_en)).all())
    to_insert_unions = []
    for (upa_db_id, clean_name), row in best_by_key.items():
        if (upa_db_id, clean_name) not in existing_uni_keys:
            to_insert_unions.append(
                Union(
                    upazila_id=upa_db_id,
                    bbs_code=row.get("bbs_code"),
                    name_en=clean_name,
                    name_bn=row.get("bn_name"),
                    latitude=_to_float(row.get("lat")),
                    longitude=_to_float(row.get("lon")),
                )
            )
    if to_insert_unions:
        db.bulk_save_objects(to_insert_unions)

    db.commit()

    # 7. Populate PostGIS geography(Point, 4326) points when running on PostgreSQL
    if sync_postgis and db.get_bind().dialect.name == "postgresql":
        for tbl in ("divisions", "districts", "upazilas", "unions"):
            db.execute(
                text(
                    f"UPDATE {tbl} SET geom = ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography "
                    f"WHERE geom IS NULL AND latitude IS NOT NULL AND longitude IS NOT NULL;"
                )
            )
        db.commit()

    counts = {
        "already_seeded": False,
        "country": "Bangladesh",
        "divisions": db.scalar(select(func.count(Division.id)).where(Division.country_id == bd.id)) or 0,
        "districts": db.scalar(select(func.count(District.id))) or 0,
        "upazilas": db.scalar(select(func.count(Upazila.id))) or 0,
        "unions": db.scalar(select(func.count(Union.id))) or 0,
    }
    logger.info("Seeded Bangladesh geography: %s", counts)
    return counts
