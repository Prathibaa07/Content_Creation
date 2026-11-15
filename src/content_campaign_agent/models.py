"""Typed data models for campaigns, concepts, outlines, drafts, reviews and decisions.

Everything the workflow needs to resume lives in `CampaignState`, which is
saved as `campaigns/<campaign-id>/state.json`. Large text (drafts, reviews)
lives in readable Markdown files next to it; the state stores their paths,
hashes and metadata.

Pydantic validates every load, so a hand-edited or half-written state file
fails loudly instead of silently corrupting a campaign.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ASSET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")


class Stage(str, Enum):
    CAMPAIGN_CREATED = "CAMPAIGN_CREATED"
    CONTEXT_GATHERING = "CONTEXT_GATHERING"
    CONCEPT_GENERATION = "CONCEPT_GENERATION"
    AWAITING_CONCEPT_SELECTION = "AWAITING_CONCEPT_SELECTION"
    CONCEPTS_SELECTED = "CONCEPTS_SELECTED"
    OUTLINE_GENERATION = "OUTLINE_GENERATION"
    AWAITING_OUTLINE_APPROVAL = "AWAITING_OUTLINE_APPROVAL"
    DRAFT_GENERATION = "DRAFT_GENERATION"
    EDITORIAL_REVIEW = "EDITORIAL_REVIEW"
    AWAITING_FINAL_REVIEW = "AWAITING_FINAL_REVIEW"
    REVISION_REQUESTED = "REVISION_REQUESTED"
    APPROVED = "APPROVED"
    EXPORTED = "EXPORTED"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


# ---------------------------------------------------------------- brief
class Deliverable(_Model):
    asset_id: str
    channel: str
    notes: str = ""

    @field_validator("asset_id")
    @classmethod
    def _slug(cls, value: str) -> str:
        if not ASSET_ID_RE.match(value):
            raise ValueError(f"asset_id {value!r} must be lowercase letters, digits and hyphens (2-48 chars)")
        return value


class CampaignBrief(_Model):
    campaign_name: str = Field(min_length=3, max_length=120)
    request: str = Field(min_length=10)
    objective: str = Field(min_length=10)
    product_ids: list[str] = Field(min_length=1)
    persona_ids: list[str] = Field(min_length=1)
    deliverables: list[Deliverable] = Field(min_length=1)
    launch_date: str | None = None
    offer: str | None = None
    primary_cta: str = ""
    constraints: list[str] = Field(default_factory=list)
    additional_direction: str = ""

    @model_validator(mode="after")
    def _unique_assets(self) -> CampaignBrief:
        ids = [d.asset_id for d in self.deliverables]
        if len(ids) != len(set(ids)):
            raise ValueError("deliverables must have unique asset_id values")
        return self


# ------------------------------------------------------------- research
class EvidenceRef(_Model):
    statement: str
    claim_id: str | None = None
    source_id: str | None = None


class AudienceInsight(_Model):
    persona_id: str
    insight: str
    source_id: str | None = None


class ContentNote(_Model):
    source_id: str
    takeaway: str


class MissingInfo(_Model):
    item: str
    why_it_matters: str
    suggested_owner: str = ""
    detected_by: Literal["agent", "deterministic"] = "agent"


class ResearchBrief(_Model):
    trace_id: str = ""
    created_at: str = ""
    summary: str
    product_facts: list[EvidenceRef]
    audience_insights: list[AudienceInsight]
    approved_claim_ids: list[str]
    restricted_claim_ids: list[str] = Field(default_factory=list)
    existing_content: list[ContentNote] = Field(default_factory=list)
    sources_consulted: list[str]
    missing_information: list[MissingInfo] = Field(default_factory=list)
    opportunities: list[str] = Field(default_factory=list)
    security_notes: list[str] = Field(default_factory=list)


# -------------------------------------------------------------- concepts
class SupportingFact(_Model):
    fact: str
    claim_id: str


class ConceptRatings(_Model):
    audience_fit: int = Field(ge=1, le=5)
    originality: int = Field(ge=1, le=5)
    brand_alignment: int = Field(ge=1, le=5)
    evidence_strength: int = Field(ge=1, le=5)
    rationale: str = ""


class Concept(_Model):
    concept_id: str
    number: int = Field(ge=1, le=10)
    title: str
    hook: str
    target_persona: str
    core_insight: str
    main_message: str
    supporting_facts: list[SupportingFact]
    content_execution: str
    channels: list[str]
    brand_fit: str
    risks_to_verify: list[str] = Field(default_factory=list)
    ratings: ConceptRatings
    revision_of: str | None = None
    revision_note: str = ""


class ConceptBatch(_Model):
    batch_number: int
    created_at: str
    trace_id: str
    direction: str = ""
    concepts: list[Concept]
    superseded_concepts: list[Concept] = Field(default_factory=list)
    status: Literal["active", "rejected", "superseded"] = "active"
    rejection_reason: str = ""


class ConceptChangeRequest(_Model):
    concept_id: str
    change: str


# -------------------------------------------------------------- outlines
class AssetPlan(_Model):
    asset_id: str
    channel: str
    working_title: str
    purpose: str
    persona_id: str
    concept_ids: list[str]
    key_points: list[str]
    claim_ids: list[str]
    cta: str
    format_notes: str = ""


class Outline(_Model):
    version: int
    created_at: str
    trace_id: str
    based_on_concepts: list[str]
    feedback_addressed: str = ""
    objective: str
    creative_direction: str
    target_personas: list[str]
    core_message: str
    approved_facts: list[SupportingFact]
    assets: list[AssetPlan]
    channel_strategy: str
    calls_to_action: list[str]
    publishing_sequence: list[str]
    verification_needed: list[str]
    status: Literal["proposed", "approved", "superseded"] = "proposed"


# ---------------------------------------------------------------- drafts
class DraftVersion(_Model):
    asset_id: str
    version: int
    channel: str
    title: str
    file: str  # path relative to the campaign folder, e.g. versions/blog-article/v001.md
    sha256: str
    word_count: int
    created_at: str
    trace_id: str
    origin: Literal["draft", "auto_revision", "human_revision"]
    outline_version: int
    draft_round: int
    parent_version: int | None = None
    feedback_id: str | None = None
    change_summary: str = ""
    claim_ids: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


AssetStatus = Literal["pending", "drafted", "needs_attention", "ready_for_review", "approved", "rejected"]


class AssetState(_Model):
    asset_id: str
    channel: str
    status: AssetStatus = "pending"
    current_version: int | None = None
    approved_version: int | None = None
    versions: list[DraftVersion] = Field(default_factory=list)
    auto_revisions_this_round: int = 0
    rejection_reason: str = ""

    def version(self, number: int | None = None) -> DraftVersion | None:
        target = self.current_version if number is None else number
        return next((v for v in self.versions if v.version == target), None)


# --------------------------------------------------------------- reviews
Severity = Literal["critical", "major", "minor"]


class ReviewIssue(_Model):
    asset_id: str
    severity: Severity
    category: str
    description: str
    rule_or_evidence: str = ""
    proposed_fix: str = ""
    excerpt: str = ""
    source: Literal["deterministic", "llm"] = "deterministic"


class AssetReview(_Model):
    asset_id: str
    version: int
    deterministic_issues: list[ReviewIssue] = Field(default_factory=list)
    llm_issues: list[ReviewIssue] = Field(default_factory=list)
    overall_assessment: str = ""
    strengths: list[str] = Field(default_factory=list)
    requires_human_attention: bool = False
    auto_revisions_used: int = 0

    @property
    def issues(self) -> list[ReviewIssue]:
        return [*self.deterministic_issues, *self.llm_issues]


class EditorialReview(_Model):
    review_id: str
    round: int
    created_at: str
    trace_id: str
    asset_reviews: list[AssetReview]
    campaign_issues: list[ReviewIssue] = Field(default_factory=list)
    summary: str = ""
    file: str = ""


# -------------------------------------------------- human input & history
class Feedback(_Model):
    feedback_id: str
    created_at: str
    stage: Stage
    text: str
    target_asset_ids: list[str] = Field(default_factory=list)
    routed_by: Literal["human", "agent"] = "human"
    routing_rationale: str = ""
    resulting_versions: dict[str, int] = Field(default_factory=dict)
    status: Literal["pending", "applied", "failed"] = "pending"


DecisionType = Literal[
    "concepts_selected", "concepts_rejected", "concept_change_requested", "concepts_regeneration_requested",
    "outline_approved", "outline_feedback", "asset_feedback", "asset_rejected", "asset_approved",
    "campaign_approved", "returned_to_stage", "approval_reopened", "pending_work_cancelled",
]


class Decision(_Model):
    decision_id: str
    created_at: str
    actor: Literal["human"] = "human"
    actor_name: str = "user"
    decision_type: DecisionType
    stage_before: Stage
    stage_after: Stage
    details: dict[str, Any] = Field(default_factory=dict)


class StageEvent(_Model):
    at: str
    from_stage: Stage | None
    to_stage: Stage
    reason: str
    decision_id: str | None = None


class PendingRevision(_Model):
    feedback_id: str
    asset_ids: list[str] = Field(default_factory=list)  # empty -> let the agent route the feedback


class FinalApproval(_Model):
    approved: bool = False
    decision_id: str | None = None
    approved_at: str | None = None
    approver: str | None = None
    approved_versions: dict[str, int] = Field(default_factory=dict)
    excluded_assets: list[str] = Field(default_factory=list)
    acknowledged_issues: list[str] = Field(default_factory=list)


class ExportRecord(_Model):
    export_id: str
    created_at: str
    folder: str
    files: list[str]
    zip_path: str | None = None


class Usage(_Model):
    model_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


# ---------------------------------------------------------------- state
class CampaignState(_Model):
    schema_version: int = 1
    campaign_id: str
    campaign_name: str
    created_at: str
    updated_at: str
    stage: Stage = Stage.CAMPAIGN_CREATED
    offline_replay: bool = False
    brief: CampaignBrief  # the original request — never modified after creation
    deliverables: list[Deliverable] = Field(default_factory=list)  # current plan (humans can add/remove assets)

    research: ResearchBrief | None = None

    concept_batches: list[ConceptBatch] = Field(default_factory=list)
    selected_concept_ids: list[str] = Field(default_factory=list)
    rejected_concept_ids: list[str] = Field(default_factory=list)
    rejection_notes: list[str] = Field(default_factory=list)
    pending_concept_direction: str = ""
    pending_concept_changes: list[ConceptChangeRequest] = Field(default_factory=list)

    outlines: list[Outline] = Field(default_factory=list)
    approved_outline_version: int | None = None
    pending_outline_feedback: str = ""

    draft_round: int = 0
    assets: dict[str, AssetState] = Field(default_factory=dict)
    pending_review_assets: list[str] = Field(default_factory=list)
    pending_revision: PendingRevision | None = None

    reviews: list[EditorialReview] = Field(default_factory=list)
    feedback: list[Feedback] = Field(default_factory=list)
    decisions: list[Decision] = Field(default_factory=list)
    history: list[StageEvent] = Field(default_factory=list)
    final_approval: FinalApproval = Field(default_factory=FinalApproval)
    exports: list[ExportRecord] = Field(default_factory=list)
    usage: Usage = Field(default_factory=Usage)
    last_error: str | None = None
    revision: int = 0

    # ----------------------------------------------------------- helpers
    @property
    def active_batch(self) -> ConceptBatch | None:
        return next((b for b in reversed(self.concept_batches) if b.status == "active"), None)

    def all_concepts(self) -> list[Concept]:
        out: list[Concept] = []
        for batch in self.concept_batches:
            out.extend(batch.concepts)
            out.extend(batch.superseded_concepts)
        return out

    def concept(self, concept_id: str) -> Concept | None:
        return next((c for c in self.all_concepts() if c.concept_id == concept_id), None)

    @property
    def selected_concepts(self) -> list[Concept]:
        return [c for cid in self.selected_concept_ids if (c := self.concept(cid)) is not None]

    @property
    def latest_outline(self) -> Outline | None:
        return self.outlines[-1] if self.outlines else None

    @property
    def approved_outline(self) -> Outline | None:
        if self.approved_outline_version is None:
            return None
        return next((o for o in self.outlines if o.version == self.approved_outline_version), None)

    def decision(self, decision_id: str) -> Decision | None:
        return next((d for d in self.decisions if d.decision_id == decision_id), None)

    @property
    def latest_review(self) -> EditorialReview | None:
        return self.reviews[-1] if self.reviews else None

    def latest_asset_review(self, asset_id: str) -> AssetReview | None:
        for review in reversed(self.reviews):
            for ar in review.asset_reviews:
                if ar.asset_id == asset_id:
                    return ar
        return None

    def feedback_item(self, feedback_id: str) -> Feedback | None:
        return next((f for f in self.feedback if f.feedback_id == feedback_id), None)
