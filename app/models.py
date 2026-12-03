"""Pydantic v2 domain models for the Gemini Enterprise Case Intelligence & Precedent Finder."""

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


SourceType = Literal["past_case", "active_case", "bug", "playbook"]
VersionStatus = Literal[
    "exact_match",
    "compatible",
    "verify_version",
    "minor_drift",
    "version_mismatch",
]
ResolutionQuality = Literal[
    "official_playbook",
    "confirmed_fix",
    "active_peer",
    "known_bug",
    "unverified_workaround",
    "no_response_dead_end",
]

CaseCategory = Literal[
    "errors",
    "feature_requests",
    "billing_queries",
    "model_armor",
    "mcp_connectors",
    "skills",
    "agent_creation",
    "notebook_lm",
    "general",
]


class CustomerCaseCreate(BaseModel):
    """Customer-facing case submission payload (no internal triage analysis returned)."""

    customer_name: str = Field(..., min_length=2, description="Customer or organization contact name")
    customer_email: str = Field(..., min_length=3, description="Customer workspace email")
    category: CaseCategory = Field(..., description="Selected issue category")
    subject: str = Field(..., min_length=3, description="Case subject / preset selection")
    description: str = Field(..., min_length=5, description="Detailed customer problem description")
    severity: Literal["Sev 1", "Sev 2", "Sev 3", "Sev 4"] = "Sev 2"
    product_version: Optional[str] = Field(default="2.5", description="Gemini Enterprise edition version")


class TicketInput(BaseModel):
    """Internal ticket payload used by the triage analysis engine."""

    ticket_id: str = Field(default="CASE-GE-NEW", description="Support ticket identifier")
    title: str = Field(default="", description="Short ticket subject")
    description: str = Field(..., min_length=5, description="Unstructured customer problem statement")
    severity: Literal["Sev 1", "Sev 2", "Sev 3", "Sev 4"] = "Sev 2"
    reported_version: Optional[str] = Field(default=None, description="Product version if provided")
    reported_component: Optional[str] = Field(default=None, description="Normalized category/component")
    environment_notes: Optional[str] = Field(default=None, description="Deployment or workspace notes")


class DiagnosticSignals(BaseModel):
    """Stage 1 structured diagnostic attributes extracted from unstructured ticket text."""

    component: str = Field(default="general", description="Normalized Gemini Enterprise component/category")
    product_version: Optional[str] = Field(default=None, description="Parsed product version, e.g. 2.5")
    symptoms: list[str] = Field(default_factory=list, description="Customer-reported symptoms")
    error_signatures: list[str] = Field(default_factory=list, description="Exact HTTP/error codes or policy triggers")
    environment: list[str] = Field(default_factory=list, description="Workspace, connector, or billing context")
    resource_state: Optional[str] = Field(default=None, description="Observed state or 24h policy eligibility")
    recent_changes: list[str] = Field(default_factory=list, description="Upgrades, seat changes, or config edits")
    technical_hypotheses: list[str] = Field(
        default_factory=list,
        description="Inferred internal technical mechanisms bridging symptom-to-root-cause vocabulary",
    )
    noise_filtered_summary: str = Field(
        default="",
        description="Concise technical problem summary stripped of conversational noise",
    )


class ReTriageRequest(BaseModel):
    """Request allowing a TSR/Team Lead to refine extracted signals and re-run analysis."""

    ticket: TicketInput
    signals: DiagnosticSignals


class ScoreBreakdown(BaseModel):
    """Transparent component breakdown of the composite precedent score."""

    semantic_score: float
    lexical_score: float
    component_score: float
    version_multiplier: float
    quality_multiplier: float
    recency_multiplier: float
    feedback_boost: float
    final_score: float


class Citation(BaseModel):
    """Grounded source citation pointing to an exact record section and snippet."""

    source_id: str
    section: str
    snippet: str


class PrecedentCard(BaseModel):
    """Explainable match card surfaced to the TSR or Team Lead."""

    id: str
    source_type: SourceType
    title: str
    status: str
    component: str
    version_info: str
    version_status: VersionStatus
    version_note: str
    resolution_quality: ResolutionQuality
    confidence_label: Literal["High", "Medium", "Low"]
    score_breakdown: ScoreBreakdown
    why_matched: str
    key_differences: list[str] = Field(default_factory=list)
    action_steps: list[str] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    raw_record: dict[str, Any] = Field(default_factory=dict)


class EmergingIncidentAlert(BaseModel):
    """Alert raised when one or more concurrent open cases match the incoming ticket."""

    title: str
    summary: str
    active_case_ids: list[str]
    investigating_tsrs: list[str]
    linked_bug_ids: list[str] = Field(default_factory=list)


class NovelIssueAlert(BaseModel):
    """Guardrail notice raised when no verified precedent meets the confidence threshold."""

    title: str
    reason: str
    recommended_action: str
    highest_verified_score: float


class SimilarCounts(BaseModel):
    """Total counts of similar matches across the four repositories."""

    resolved_cases: int
    playbooks: int
    bugs: int
    open_cases: int
    total: int


class TriageResponse(BaseModel):
    """Complete Stage 1-3 triage payload returned to TSR/Team Lead consoles."""

    ticket: TicketInput
    signals: DiagnosticSignals
    mode: Literal["standard", "emerging_incident", "novel_issue_fallback"]
    provider_used: str
    emerging_incident_alert: Optional[EmergingIncidentAlert] = None
    novel_issue_alert: Optional[NovelIssueAlert] = None
    similar_counts: SimilarCounts
    results_by_source: dict[str, list[PrecedentCard]]
    top_overall: list[PrecedentCard]
    draft_internal_note: str
    triage_latency_ms: int


class FeedbackRequest(BaseModel):
    """TSR/Lead usefulness or resolution verification feedback on a surfaced precedent."""

    ticket_id: str
    precedent_id: str
    source_type: SourceType
    verdict: Literal["helpful_confirmed", "not_relevant", "outdated_version"]
    component: Optional[str] = None
    notes: str = ""


class DuplicateLinkRequest(BaseModel):
    """Link a case to a concurrent active peer case."""

    ticket_id: str
    active_case_id: str
    notes: str = ""


class KnowledgeGapRequest(BaseModel):
    """Flag a missing bug or playbook for Support Ops / Engineering review."""

    ticket_id: str
    component: str
    product_version: Optional[str] = None
    symptom_summary: str


class EscalateRequest(BaseModel):
    """TSR escalates a case to Team Lead review."""

    reason: str = Field(..., min_length=3)


class StatusUpdateRequest(BaseModel):
    """Update a case status (open, investigating, resolved)."""

    status: Literal["open", "investigating", "escalated", "resolved"]
    resolution_summary: str = ""


class ReassignRequest(BaseModel):
    """Team Lead reassigns case owner."""

    new_owner: str = Field(..., min_length=2)
    notes: str = ""
