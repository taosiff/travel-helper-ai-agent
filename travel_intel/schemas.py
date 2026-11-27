"""
Typed Pydantic v2 Schemas for TravelIntel APIs, Agents, and Data Contracts.
"""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class HealthStatus(BaseModel):
    status: Literal["healthy", "degraded"]
    app_name: str
    phase: str = "Phase 1 - Foundation"
    database_connected: bool
    database_dialect: str
    table_count: int
    extensions: list[str] = Field(default_factory=list)
    providers: dict[str, bool]
    checked_at: datetime


class CoverageSummary(BaseModel):
    """Measures genuine research completeness rather than bare administrative seed records."""
    total_countries: int = 0
    total_divisions: int = 0
    total_districts: int = 0
    researched_districts: int = 0
    total_upazilas: int = 0
    researched_upazilas: int = 0
    total_unions: int = 0
    researched_unions: int = 0
    total_destinations: int = 0
    verified_destinations: int = 0
    pending_verification: int = 0
    total_documents: int = 0
    total_chunks: int = 0
    district_coverage_pct: float = 0.0
    note: str = "Coverage measures researched administrative units, not bare seed rows."


class TravelIntentSchema(BaseModel):
    """Structured extraction output for the Intent Understanding Agent."""
    origin: Optional[str] = "Dhaka"
    destination: Optional[str] = None
    scope: Literal["bangladesh", "international", "mixed", "unknown"] = "unknown"
    travel_dates: Optional[str] = None
    duration_days: Optional[int] = Field(default=None, ge=1, le=90)
    travelers_count: Optional[int] = Field(default=1, ge=1, le=50)
    budget_amount: Optional[float] = Field(default=None, gt=0)
    budget_currency: str = "BDT"
    transport_preferences: list[str] = Field(default_factory=list)
    accommodation_preferences: Optional[str] = None
    interests: list[str] = Field(default_factory=list)
    desired_scenery: list[str] = Field(default_factory=list)
    accessibility_requirements: Optional[str] = None
    travel_style: Literal["budget", "standard", "comfortable", "premium"] = "standard"
    missing_critical_info: list[str] = Field(default_factory=list)


class PriceObservationSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    entity_type: Literal["transport", "hotel", "food", "ticket", "activity", "guide"]
    item_label: str
    amount: float = Field(gt=0)
    currency: str = "BDT"
    price_type: Literal["live_quoted", "recently_observed", "historical", "estimated"]
    source_url: Optional[str] = None
    observed_at: Optional[datetime] = None


class DestinationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name_en: str
    name_bn: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    discovery_status: str
    confidence_score: float
    is_hidden_gem: bool
