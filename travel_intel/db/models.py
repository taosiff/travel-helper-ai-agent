"""
Normalized Relational Database Schema (Section 9) for TravelIntel Platform.
Supports:
- Complete Bangladesh hierarchical geography (Division -> District -> Upazila -> Union -> Locality)
- Global expansion (Countries -> States/Divisions -> Cities/Localities)
- Bilingual English + Bangla naming (name_en, name_bn)
- Travel cost & price observation provenance (live_quoted vs recently_observed vs historical vs estimated)
- Hybrid Geo-RAG (document_chunks with 768-dim pgvector embedding + search metadata)
- Evidence, verification, blog extraction, ingestion jobs, and trip planning
"""

from datetime import datetime, date
from typing import Optional

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from travel_intel.db.session import Base

JSON_VARIANT = JSON().with_variant(JSONB, "postgresql")
VEC_VARIANT = Vector(768).with_variant(JSON(), "sqlite")


# =====================================================================
# 1. Geographic Hierarchy
# =====================================================================

class Country(Base):
    __tablename__ = "countries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    iso_code: Mapped[str] = mapped_column(String(3), unique=True, nullable=False, index=True)
    name_en: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    name_bn: Mapped[Optional[str]] = mapped_column(String(120))
    currency_code: Mapped[str] = mapped_column(String(10), default="BDT")
    is_primary_focus: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    divisions: Mapped[list["Division"]] = relationship(back_populates="country", cascade="all, delete-orphan")


class Division(Base):
    """Bangladesh Divisions (8) or International States/Provinces."""
    __tablename__ = "divisions"
    __table_args__ = (UniqueConstraint("country_id", "name_en", name="uq_division_country_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    country_id: Mapped[int] = mapped_column(ForeignKey("countries.id", ondelete="CASCADE"), nullable=False, index=True)
    bbs_code: Mapped[Optional[str]] = mapped_column(String(16), index=True)
    name_en: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    name_bn: Mapped[Optional[str]] = mapped_column(String(120))
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    research_status: Mapped[str] = mapped_column(String(32), default="unresearched")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    country: Mapped["Country"] = relationship(back_populates="divisions")
    districts: Mapped[list["District"]] = relationship(back_populates="division", cascade="all, delete-orphan")


class District(Base):
    """Bangladesh Districts (64) or International Regions/Metros."""
    __tablename__ = "districts"
    __table_args__ = (UniqueConstraint("division_id", "name_en", name="uq_district_division_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    division_id: Mapped[int] = mapped_column(ForeignKey("divisions.id", ondelete="CASCADE"), nullable=False, index=True)
    bbs_code: Mapped[Optional[str]] = mapped_column(String(16), index=True)
    name_en: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    name_bn: Mapped[Optional[str]] = mapped_column(String(120))
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    research_status: Mapped[str] = mapped_column(String(32), default="unresearched")
    last_researched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    division: Mapped["Division"] = relationship(back_populates="districts")
    upazilas: Mapped[list["Upazila"]] = relationship(back_populates="district", cascade="all, delete-orphan")


class Upazila(Base):
    """Bangladesh Upazilas / Thanas (~495) or Cities/Municipalities."""
    __tablename__ = "upazilas"
    __table_args__ = (UniqueConstraint("district_id", "name_en", name="uq_upazila_district_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    district_id: Mapped[int] = mapped_column(ForeignKey("districts.id", ondelete="CASCADE"), nullable=False, index=True)
    bbs_code: Mapped[Optional[str]] = mapped_column(String(16), index=True)
    name_en: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    name_bn: Mapped[Optional[str]] = mapped_column(String(120))
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    research_status: Mapped[str] = mapped_column(String(32), default="unresearched")
    last_researched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    district: Mapped["District"] = relationship(back_populates="upazilas")
    unions: Mapped[list["Union"]] = relationship(back_populates="upazila", cascade="all, delete-orphan")


class Union(Base):
    """Bangladesh Unions / Wards (~4,578)."""
    __tablename__ = "unions"
    __table_args__ = (UniqueConstraint("upazila_id", "name_en", name="uq_union_upazila_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    upazila_id: Mapped[int] = mapped_column(ForeignKey("upazilas.id", ondelete="CASCADE"), nullable=False, index=True)
    bbs_code: Mapped[Optional[str]] = mapped_column(String(16), index=True)
    name_en: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    name_bn: Mapped[Optional[str]] = mapped_column(String(120))
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    research_status: Mapped[str] = mapped_column(String(32), default="unresearched")
    last_researched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    upazila: Mapped["Upazila"] = relationship(back_populates="unions")
    localities: Mapped[list["Locality"]] = relationship(back_populates="union", cascade="all, delete-orphan")


class Locality(Base):
    """Villages, Neighborhoods, Towns, and Localities."""
    __tablename__ = "localities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    union_id: Mapped[Optional[int]] = mapped_column(ForeignKey("unions.id", ondelete="SET NULL"), index=True)
    upazila_id: Mapped[Optional[int]] = mapped_column(ForeignKey("upazilas.id", ondelete="SET NULL"), index=True)
    name_en: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    name_bn: Mapped[Optional[str]] = mapped_column(String(150))
    locality_type: Mapped[str] = mapped_column(String(50), default="village")  # village, town, city, neighborhood
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    union: Mapped[Optional["Union"]] = relationship(back_populates="localities")


# =====================================================================
# 2. Destinations, Categories, Aliases, Seasons & Relationships
# =====================================================================

class DestinationCategory(Base):
    __tablename__ = "destination_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name_en: Mapped[str] = mapped_column(String(100), nullable=False)
    name_bn: Mapped[Optional[str]] = mapped_column(String(100))
    scenery_tags: Mapped[list] = mapped_column(JSON_VARIANT, default=list)


class Destination(Base):
    __tablename__ = "destinations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(180), unique=True, nullable=False, index=True)
    name_en: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    name_bn: Mapped[Optional[str]] = mapped_column(String(200))

    country_id: Mapped[int] = mapped_column(ForeignKey("countries.id", ondelete="RESTRICT"), nullable=False, index=True)
    division_id: Mapped[Optional[int]] = mapped_column(ForeignKey("divisions.id", ondelete="SET NULL"), index=True)
    district_id: Mapped[Optional[int]] = mapped_column(ForeignKey("districts.id", ondelete="SET NULL"), index=True)
    upazila_id: Mapped[Optional[int]] = mapped_column(ForeignKey("upazilas.id", ondelete="SET NULL"), index=True)
    union_id: Mapped[Optional[int]] = mapped_column(ForeignKey("unions.id", ondelete="SET NULL"), index=True)
    locality_id: Mapped[Optional[int]] = mapped_column(ForeignKey("localities.id", ondelete="SET NULL"), index=True)
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destination_categories.id", ondelete="SET NULL"), index=True)

    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    coordinates_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)

    summary_en: Mapped[Optional[str]] = mapped_column(Text)
    summary_bn: Mapped[Optional[str]] = mapped_column(Text)
    scenic_features: Mapped[list] = mapped_column(JSON_VARIANT, default=list)
    recommended_duration_hours: Mapped[Optional[float]] = mapped_column(Float)
    entrance_fee_bdt: Mapped[Optional[float]] = mapped_column(Float)
    entrance_fee_status: Mapped[str] = mapped_column(String(32), default="unknown")  # confirmed, estimated, free, unknown
    accessibility_notes: Mapped[Optional[str]] = mapped_column(Text)
    safety_notes: Mapped[Optional[str]] = mapped_column(Text)
    local_restrictions: Mapped[Optional[str]] = mapped_column(Text)

    is_hidden_gem: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    discovery_status: Mapped[str] = mapped_column(
        String(32), default="discovered", index=True
    )  # discovered, awaiting_verification, partially_verified, verified, outdated, rejected
    confidence_score: Mapped[float] = mapped_column(Float, default=0.0)
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    extra_attributes: Mapped[dict] = mapped_column(JSON_VARIANT, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class DestinationAlias(Base):
    __tablename__ = "destination_aliases"
    __table_args__ = (UniqueConstraint("destination_id", "alias_name", name="uq_dest_alias"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False, index=True)
    alias_name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    language: Mapped[str] = mapped_column(String(16), default="en")


class DestinationImage(Base):
    __tablename__ = "destination_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False, index=True)
    image_url: Mapped[str] = mapped_column(String(600), nullable=False)
    attribution: Mapped[Optional[str]] = mapped_column(String(255))
    license_info: Mapped[Optional[str]] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DestinationSeason(Base):
    __tablename__ = "destination_seasons"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False, index=True)
    season_name: Mapped[str] = mapped_column(String(50), nullable=False)  # winter, monsoon, summer, spring, autumn
    months_range: Mapped[str] = mapped_column(String(60), nullable=False)
    suitability: Mapped[str] = mapped_column(String(32), default="recommended")  # peak, recommended, caution, avoid
    notes: Mapped[Optional[str]] = mapped_column(Text)


class DestinationActivity(Base):
    __tablename__ = "destination_activities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False, index=True)
    activity_name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    estimated_cost_bdt: Mapped[Optional[float]] = mapped_column(Float)


class DestinationRelationship(Base):
    __tablename__ = "destination_relationships"
    __table_args__ = (UniqueConstraint("source_destination_id", "target_destination_id", "relation_type", name="uq_dest_rel"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False, index=True)
    target_destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False, index=True)
    relation_type: Mapped[str] = mapped_column(String(40), nullable=False)  # nearby, along_route, gateway_hub
    distance_km: Mapped[Optional[float]] = mapped_column(Float)
    travel_minutes: Mapped[Optional[int]] = mapped_column(Integer)


# =====================================================================
# 3. Transportation, Accommodation, Restaurants & Price Observations
# =====================================================================

class TransportationProvider(Base):
    __tablename__ = "transportation_providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    mode: Mapped[str] = mapped_column(String(40), nullable=False, index=True)  # bus, train, flight, launch, cng, car, ferry, metro
    country_id: Mapped[Optional[int]] = mapped_column(ForeignKey("countries.id", ondelete="SET NULL"))
    official_url: Mapped[Optional[str]] = mapped_column(String(500))


class TransportationRoute(Base):
    __tablename__ = "transportation_routes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    destination_name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    destination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destinations.id", ondelete="SET NULL"), index=True)
    provider_id: Mapped[Optional[int]] = mapped_column(ForeignKey("transportation_providers.id", ondelete="SET NULL"), index=True)
    mode: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    duration_minutes: Mapped[Optional[int]] = mapped_column(Integer)
    distance_km: Mapped[Optional[float]] = mapped_column(Float)
    transfer_notes: Mapped[Optional[str]] = mapped_column(Text)


class TransportationPrice(Base):
    __tablename__ = "transportation_prices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("transportation_routes.id", ondelete="CASCADE"), nullable=False, index=True)
    seat_class: Mapped[str] = mapped_column(String(64), default="standard")
    price_amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="BDT")
    unit: Mapped[str] = mapped_column(String(32), default="per_person")  # per_person, per_vehicle
    price_type: Mapped[str] = mapped_column(String(32), default="recently_observed")  # live_quoted, recently_observed, historical, estimated
    source_url: Mapped[Optional[str]] = mapped_column(String(600))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Accommodation(Base):
    __tablename__ = "accommodation"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    destination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destinations.id", ondelete="SET NULL"), index=True)
    district_id: Mapped[Optional[int]] = mapped_column(ForeignKey("districts.id", ondelete="SET NULL"), index=True)
    category: Mapped[str] = mapped_column(String(50), default="hotel")  # resort, hotel, cottage, guesthouse, hostel
    budget_tier: Mapped[str] = mapped_column(String(32), default="standard")  # budget, standard, comfortable, premium
    latitude: Mapped[Optional[float]] = mapped_column(Float)
    longitude: Mapped[Optional[float]] = mapped_column(Float)
    amenities: Mapped[list] = mapped_column(JSON_VARIANT, default=list)
    rating: Mapped[Optional[float]] = mapped_column(Float)
    review_count: Mapped[Optional[int]] = mapped_column(Integer)
    source_url: Mapped[Optional[str]] = mapped_column(String(600))
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class AccommodationPrice(Base):
    __tablename__ = "accommodation_prices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    accommodation_id: Mapped[int] = mapped_column(ForeignKey("accommodation.id", ondelete="CASCADE"), nullable=False, index=True)
    room_type: Mapped[str] = mapped_column(String(100), default="Standard Double")
    nightly_price: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="BDT")
    price_type: Mapped[str] = mapped_column(String(32), default="recently_observed")
    source_url: Mapped[Optional[str]] = mapped_column(String(600))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    destination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destinations.id", ondelete="SET NULL"), index=True)
    cuisine: Mapped[Optional[str]] = mapped_column(String(100))
    avg_meal_cost_bdt: Mapped[Optional[float]] = mapped_column(Float)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    source_url: Mapped[Optional[str]] = mapped_column(String(600))


class PriceObservation(Base):
    """Generic auditable price ledger across food, guides, activities, tickets, and transport."""
    __tablename__ = "price_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)  # transport, hotel, food, ticket, activity, guide
    entity_id: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    destination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destinations.id", ondelete="SET NULL"), index=True)
    item_label: Mapped[str] = mapped_column(String(200), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="BDT")
    price_type: Mapped[str] = mapped_column(String(32), default="estimated")  # live_quoted, recently_observed, historical, estimated
    source_url: Mapped[Optional[str]] = mapped_column(String(600))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# =====================================================================
# 4. Visa, Weather, Research Sources, RAG Chunks & Evidence
# =====================================================================

class VisaInformation(Base):
    __tablename__ = "visa_information"
    __table_args__ = (UniqueConstraint("origin_country_code", "destination_country_code", name="uq_visa_pair"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    origin_country_code: Mapped[str] = mapped_column(String(3), default="BD", nullable=False)
    destination_country_code: Mapped[str] = mapped_column(String(3), nullable=False, index=True)
    visa_policy: Mapped[str] = mapped_column(String(80), nullable=False)  # visa_required, e_visa, visa_on_arrival, visa_free
    fee_usd: Mapped[Optional[float]] = mapped_column(Float)
    processing_days: Mapped[Optional[str]] = mapped_column(String(60))
    requirements_summary: Mapped[Optional[str]] = mapped_column(Text)
    official_source_url: Mapped[Optional[str]] = mapped_column(String(600))
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class WeatherObservation(Base):
    __tablename__ = "weather_observations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    location_name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    destination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destinations.id", ondelete="SET NULL"), index=True)
    observation_type: Mapped[str] = mapped_column(String(32), default="forecast")  # forecast, climatology
    temperature_c: Mapped[Optional[float]] = mapped_column(Float)
    precip_probability_pct: Mapped[Optional[float]] = mapped_column(Float)
    condition: Mapped[Optional[str]] = mapped_column(String(120))
    raw_payload: Mapped[dict] = mapped_column(JSON_VARIANT, default=dict)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SourceWebsite(Base):
    __tablename__ = "source_websites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    domain: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    trust_tier: Mapped[str] = mapped_column(String(32), default="community")  # official, news, travel_portal, personal_blog, community
    robots_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    crawl_delay_sec: Mapped[float] = mapped_column(Float, default=2.0)
    last_crawled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ExtractedDocument(Base):
    __tablename__ = "extracted_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_website_id: Mapped[Optional[int]] = mapped_column(ForeignKey("source_websites.id", ondelete="SET NULL"), index=True)
    source_url: Mapped[str] = mapped_column(String(700), unique=True, nullable=False)
    source_title: Mapped[Optional[str]] = mapped_column(String(400))
    author: Mapped[Optional[str]] = mapped_column(String(150))
    publication_date: Mapped[Optional[date]] = mapped_column(Date)
    http_status: Mapped[int] = mapped_column(Integer, default=200)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    extraction_method: Mapped[str] = mapped_column(String(50), default="httpx_bs4")
    cleaned_text: Mapped[str] = mapped_column(Text, nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TravelBlog(Base):
    __tablename__ = "travel_blogs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("extracted_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    destination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destinations.id", ondelete="SET NULL"), index=True)
    is_firsthand_experience: Mapped[bool] = mapped_column(Boolean, default=True)
    route_notes: Mapped[Optional[str]] = mapped_column(Text)
    reported_expenses: Mapped[dict] = mapped_column(JSON_VARIANT, default=dict)
    practical_tips: Mapped[Optional[str]] = mapped_column(Text)
    problems_encountered: Mapped[Optional[str]] = mapped_column(Text)


class DocumentChunk(Base):
    """Metadata-rich, geographically aware RAG chunk store (Section 4.5)."""
    __tablename__ = "document_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("extracted_documents.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    namespace: Mapped[str] = mapped_column(String(64), nullable=False, index=True)  # e.g. bangladesh_destinations, travel_blogs
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[Optional[list[float]]] = mapped_column(VEC_VARIANT)

    # Full Section 4.5 Metadata
    source_url: Mapped[str] = mapped_column(String(700), nullable=False)
    source_domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source_title: Mapped[Optional[str]] = mapped_column(String(400))
    author: Mapped[Optional[str]] = mapped_column(String(150))
    publication_date: Mapped[Optional[date]] = mapped_column(Date)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    country: Mapped[str] = mapped_column(String(80), default="Bangladesh", index=True)
    division: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    district: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    upazila: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    union_name: Mapped[Optional[str]] = mapped_column(String(100), index=True)
    destination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destinations.id", ondelete="SET NULL"), index=True)

    category: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    information_type: Mapped[str] = mapped_column(String(40), default="guide")  # official, firsthand_blog, cost, route, regulation
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    language: Mapped[str] = mapped_column(String(16), default="en")
    extraction_method: Mapped[str] = mapped_column(String(50), default="httpx_bs4")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    freshness_status: Mapped[str] = mapped_column(String(32), default="fresh")  # fresh, stale, expired


class EvidenceRecord(Base):
    __tablename__ = "evidence_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    destination_id: Mapped[Optional[int]] = mapped_column(ForeignKey("destinations.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[Optional[int]] = mapped_column(ForeignKey("extracted_documents.id", ondelete="SET NULL"), index=True)
    claim_field: Mapped[str] = mapped_column(String(80), nullable=False)
    claim_value: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(String(700), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class VerificationRecord(Base):
    __tablename__ = "verification_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    destination_id: Mapped[int] = mapped_column(ForeignKey("destinations.id", ondelete="CASCADE"), nullable=False, index=True)
    verified_by: Mapped[str] = mapped_column(String(64), default="verification_agent")
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # verified, partially_verified, outdated, rejected
    checks_summary: Mapped[dict] = mapped_column(JSON_VARIANT, default=dict)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)  # seed_geo, district_discovery, refresh
    target_scope: Mapped[str] = mapped_column(String(150), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=3)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)  # pending, running, completed, failed
    records_processed: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# =====================================================================
# 5. User Preferences & Trip Planning
# =====================================================================

class UserPreference(Base):
    __tablename__ = "user_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    preferred_currency: Mapped[str] = mapped_column(String(10), default="BDT")
    travel_style: Mapped[str] = mapped_column(String(40), default="standard")
    interests: Mapped[list] = mapped_column(JSON_VARIANT, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TripPlan(Base):
    __tablename__ = "trip_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    thread_id: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    origin: Mapped[str] = mapped_column(String(120), default="Dhaka")
    destination_summary: Mapped[str] = mapped_column(String(255), nullable=False)
    duration_days: Mapped[int] = mapped_column(Integer, default=3)
    travelers_count: Mapped[int] = mapped_column(Integer, default=1)
    total_estimated_bdt: Mapped[Optional[float]] = mapped_column(Float)
    itinerary_payload: Mapped[dict] = mapped_column(JSON_VARIANT, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TripExpense(Base):
    __tablename__ = "trip_expenses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trip_plan_id: Mapped[int] = mapped_column(ForeignKey("trip_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(50), nullable=False)  # transport, accommodation, food, ticket, activity, contingency
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    amount_bdt: Mapped[float] = mapped_column(Float, nullable=False)
    price_type: Mapped[str] = mapped_column(String(32), default="estimated")
    source_url: Mapped[Optional[str]] = mapped_column(String(600))


# =====================================================================
# 6. Chat Thread Persistence (server-side history, cross-browser)
# =====================================================================

class ChatThread(Base):
    """Persists chat conversations so history is accessible from any browser/session."""
    __tablename__ = "chat_threads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    thread_id: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), default="New Travel Chat")
    messages_json: Mapped[str] = mapped_column(Text, default="[]")  # JSON array of {role, content, ...}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
