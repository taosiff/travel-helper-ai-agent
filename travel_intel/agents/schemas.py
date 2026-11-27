"""
Typed Input/Output Schemas for Phase 5 Multi-Agent Orchestration.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field

from travel_intel.schemas import TravelIntentSchema


class OrchestratorRequest(BaseModel):
    query: str = Field(min_length=2)
    origin: str = "Dhaka"
    target_url: Optional[str] = None
    allow_network: bool = False
    auto_research: bool = False
    use_llm: bool = True
    allow_remote_embeddings: bool = True
    thread_id: Optional[str] = None


class ResearchFinding(BaseModel):
    destination_id: Optional[int] = None
    name_en: str
    name_bn: Optional[str] = None
    country: str = "Bangladesh"
    division: Optional[str] = None
    district: Optional[str] = None
    upazila: Optional[str] = None
    union_name: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    category: Optional[str] = None
    summary: str
    scenic_features: list[str] = Field(default_factory=list)
    best_season: Optional[str] = None
    recommended_duration_hours: Optional[float] = None
    entrance_fee_bdt: Optional[float] = None
    entrance_fee_status: Literal["confirmed", "estimated", "free", "unknown"] = "unknown"
    accessibility_notes: Optional[str] = None
    safety_notes: Optional[str] = None
    local_restrictions: Optional[str] = None
    is_hidden_gem: bool = False
    discovery_status: Literal[
        "discovered",
        "awaiting_verification",
        "partially_verified",
        "verified",
        "outdated",
        "rejected",
    ] = "discovered"
    confidence: float = 0.0
    evidence_urls: list[str] = Field(default_factory=list)
    data_status: Literal["confirmed", "estimated", "unknown"] = "estimated"
    unknown_fields: list[str] = Field(default_factory=list)
    global_meta: Optional[dict] = None


class BlogReport(BaseModel):
    title: str
    author: Optional[str] = None
    publication_date: Optional[str] = None
    url: str
    is_firsthand_experience: bool = True
    route_notes: Optional[str] = None
    reported_expenses: dict = Field(default_factory=dict)
    practical_tips: Optional[str] = None
    problems_encountered: Optional[str] = None
    caveat: str = (
        "Firsthand or community travel report; verify safety, fares, and official regulations independently."
    )


class WebsiteInspectionReport(BaseModel):
    url: str
    domain: str
    http_status: int
    from_cache: bool = False
    blocked_by_robots: bool = False
    title: Optional[str] = None
    author: Optional[str] = None
    text_length: int = 0
    content_hash: Optional[str] = None
    error: Optional[str] = None


class VerificationAuditItem(BaseModel):
    name_en: str
    original_status: str
    verified_status: str
    confidence: float
    checks_passed: list[str] = Field(default_factory=list)
    checks_failed: list[str] = Field(default_factory=list)
    evidence_count: int = 0
    evidence_urls: list[str] = Field(default_factory=list)
    geo_consistent: Optional[bool] = None
    is_fresh: bool = True
    notes: Optional[str] = None


class VerificationReport(BaseModel):
    total_audited: int = 0
    verified_count: int = 0
    partially_verified_count: int = 0
    unverified_or_rejected_count: int = 0
    time_sensitive_warnings: list[str] = Field(default_factory=list)
    items: list[VerificationAuditItem] = Field(default_factory=list)


class AgentTraceEntry(BaseModel):
    agent_name: str
    status: Literal["ok", "skipped", "error"]
    latency_ms: float = 0.0
    summary: str = ""
    error: Optional[str] = None


class OrchestratorResponse(BaseModel):
    query: str
    scope: Literal["bangladesh", "international", "mixed", "unknown"]
    intent: TravelIntentSchema
    needs_clarification: bool = False
    clarification_questions: list[str] = Field(default_factory=list)
    answer: str
    findings: list[ResearchFinding] = Field(default_factory=list)
    hidden_gems: list[ResearchFinding] = Field(default_factory=list)
    blog_reports: list[BlogReport] = Field(default_factory=list)
    inspected_websites: list[WebsiteInspectionReport] = Field(default_factory=list)
    verification_report: VerificationReport = Field(default_factory=VerificationReport)
    citations: list[dict] = Field(default_factory=list)
    execution_trace: list[AgentTraceEntry] = Field(default_factory=list)
    total_latency_ms: float = 0.0
