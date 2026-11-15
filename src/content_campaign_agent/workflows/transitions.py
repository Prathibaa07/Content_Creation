"""The workflow state machine: which stage may follow which, and who may move it.

This file is the single place that changes `state.stage`. Two kinds of edges:

* **automatic** — the orchestrator moves forward after finishing work
  (e.g. CONTEXT_GATHERING -> CONCEPT_GENERATION).
* **human-gated** — the move is only legal when a recorded human `Decision`
  authorizes it (e.g. AWAITING_CONCEPT_SELECTION -> CONCEPTS_SELECTED).

Guards add preconditions on top (you can't approve an outline that doesn't
exist). The LLM never calls anything in this module: it has no tool that can
change stage, record a decision or approve content.
"""

from __future__ import annotations

from collections.abc import Callable

from ..logging_utils import utc_now
from ..models import CampaignState, Decision, Stage, StageEvent

S = Stage


class WorkflowError(RuntimeError):
    """An illegal transition or a missing human decision."""


# from-stage -> {to-stage: requires_human_decision}
TRANSITIONS: dict[Stage, dict[Stage, bool]] = {
    S.CAMPAIGN_CREATED: {S.CONTEXT_GATHERING: False},
    S.CONTEXT_GATHERING: {S.CONCEPT_GENERATION: False},
    S.CONCEPT_GENERATION: {S.AWAITING_CONCEPT_SELECTION: False},  # also used by cancel-pending
    S.AWAITING_CONCEPT_SELECTION: {
        S.CONCEPTS_SELECTED: True,       # human picked concepts
        S.CONCEPT_GENERATION: True,      # human rejected the set / asked for changes / new ideas
    },
    S.CONCEPTS_SELECTED: {S.OUTLINE_GENERATION: False},
    S.OUTLINE_GENERATION: {S.AWAITING_OUTLINE_APPROVAL: False},
    S.AWAITING_OUTLINE_APPROVAL: {
        S.DRAFT_GENERATION: True,        # human approved the outline
        S.OUTLINE_GENERATION: True,      # human asked for outline changes
        S.AWAITING_CONCEPT_SELECTION: True,  # human went back to concepts
    },
    S.DRAFT_GENERATION: {S.EDITORIAL_REVIEW: False},
    S.EDITORIAL_REVIEW: {S.AWAITING_FINAL_REVIEW: False},
    S.AWAITING_FINAL_REVIEW: {
        S.APPROVED: True,                # explicit final approval
        S.REVISION_REQUESTED: True,      # human feedback on one or more assets
        S.AWAITING_OUTLINE_APPROVAL: True,
        S.AWAITING_CONCEPT_SELECTION: True,
    },
    S.REVISION_REQUESTED: {S.EDITORIAL_REVIEW: False, S.AWAITING_FINAL_REVIEW: True},  # human may cancel
    S.APPROVED: {S.EXPORTED: False, S.AWAITING_FINAL_REVIEW: True},
    S.EXPORTED: {S.EXPORTED: False, S.AWAITING_FINAL_REVIEW: True},
}

HUMAN_CHECKPOINTS = {S.AWAITING_CONCEPT_SELECTION, S.AWAITING_OUTLINE_APPROVAL, S.AWAITING_FINAL_REVIEW}
WORKING_STAGES = {S.CAMPAIGN_CREATED, S.CONTEXT_GATHERING, S.CONCEPT_GENERATION, S.CONCEPTS_SELECTED,
                  S.OUTLINE_GENERATION, S.DRAFT_GENERATION, S.EDITORIAL_REVIEW, S.REVISION_REQUESTED}


# --------------------------------------------------------------- guards
def _guard_concepts_selected(state: CampaignState) -> str | None:
    batch = state.active_batch
    if not state.selected_concept_ids:
        return "No concepts selected."
    if batch is None:
        return "There is no active concept batch to select from."
    active_ids = {c.concept_id for c in batch.concepts}
    missing = [cid for cid in state.selected_concept_ids if cid not in active_ids]
    return f"Selected concepts are not in the active batch: {missing}" if missing else None


def _guard_drafting(state: CampaignState) -> str | None:
    latest = state.latest_outline
    if latest is None or state.approved_outline_version is None:
        return "No approved outline."
    if state.approved_outline_version != latest.version or latest.status != "approved":
        return "The latest outline has not been approved."
    return None


def _guard_approved(state: CampaignState) -> str | None:
    fa = state.final_approval
    if not fa.approved or not fa.decision_id or not fa.approved_versions:
        return "Final approval has not been recorded."
    return None


def _guard_exported(state: CampaignState) -> str | None:
    return _guard_approved(state)


def _guard_concept_selection(state: CampaignState) -> str | None:
    batch = state.active_batch
    return None if batch is not None and len(batch.concepts) == 10 else "There is no active batch of 10 concepts."


GUARDS: dict[Stage, Callable[[CampaignState], str | None]] = {
    S.AWAITING_CONCEPT_SELECTION: _guard_concept_selection,
    S.CONCEPTS_SELECTED: _guard_concepts_selected,
    S.DRAFT_GENERATION: _guard_drafting,
    S.APPROVED: _guard_approved,
    S.EXPORTED: _guard_exported,
}


def requires_human(from_stage: Stage, to_stage: Stage) -> bool:
    return TRANSITIONS.get(from_stage, {}).get(to_stage, False)


def can_transition(from_stage: Stage, to_stage: Stage) -> bool:
    return to_stage in TRANSITIONS.get(from_stage, {})


def transition(state: CampaignState, to_stage: Stage, *, reason: str, decision: Decision | None = None) -> None:
    """Move `state` to `to_stage` or raise WorkflowError. Records a history event."""
    from_stage = state.stage
    if not can_transition(from_stage, to_stage):
        allowed = ", ".join(s.value for s in TRANSITIONS.get(from_stage, {})) or "none"
        raise WorkflowError(f"Illegal transition {from_stage.value} -> {to_stage.value}. Allowed: {allowed}")
    if requires_human(from_stage, to_stage):
        if decision is None:
            raise WorkflowError(
                f"{from_stage.value} -> {to_stage.value} requires an explicit human decision; none was provided.")
        if decision.actor != "human" or state.decision(decision.decision_id) is None:
            raise WorkflowError("The decision authorizing this transition is not a recorded human decision.")
        if decision.stage_before != from_stage or decision.stage_after != to_stage:
            raise WorkflowError("The recorded decision does not authorize this specific transition.")
    guard = GUARDS.get(to_stage)
    if guard is not None:
        problem = guard(state)
        if problem:
            raise WorkflowError(f"Cannot enter {to_stage.value}: {problem}")
    state.stage = to_stage
    state.history.append(StageEvent(at=utc_now(), from_stage=from_stage, to_stage=to_stage, reason=reason,
                                    decision_id=decision.decision_id if decision else None))


def validate_configuration() -> list[str]:
    """Static sanity checks used by `doctor` and tests."""
    problems = []
    for stage in Stage:
        if stage not in TRANSITIONS:
            problems.append(f"{stage.value} has no outgoing transitions defined")
    reachable = {S.CAMPAIGN_CREATED}
    frontier = [S.CAMPAIGN_CREATED]
    while frontier:
        current = frontier.pop()
        for nxt in TRANSITIONS.get(current, {}):
            if nxt not in reachable:
                reachable.add(nxt)
                frontier.append(nxt)
    for stage in Stage:
        if stage not in reachable:
            problems.append(f"{stage.value} is unreachable from CAMPAIGN_CREATED")
    for checkpoint, target in [(S.AWAITING_CONCEPT_SELECTION, S.CONCEPTS_SELECTED),
                               (S.AWAITING_OUTLINE_APPROVAL, S.DRAFT_GENERATION),
                               (S.AWAITING_FINAL_REVIEW, S.APPROVED)]:
        if not requires_human(checkpoint, target):
            problems.append(f"{checkpoint.value} -> {target.value} must require a human decision")
    # Every path into APPROVED must be human-gated.
    for src, edges in TRANSITIONS.items():
        if S.APPROVED in edges and not edges[S.APPROVED]:
            problems.append(f"{src.value} -> APPROVED is not human-gated")
    return problems
