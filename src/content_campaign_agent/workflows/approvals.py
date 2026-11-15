"""Human decisions: the only code paths that record approvals, selections and feedback.

Every function here:

1. checks the campaign is at the right checkpoint,
2. records a `Decision(actor="human")` with who decided and what,
3. applies the decision to the state (selection, feedback, approval…),
4. performs the human-gated transition (see transitions.py),
5. saves the state atomically.

These functions are called by the CLI in response to something a person typed
or a flag they passed. They are **not** exposed to the model as tools. The
model can suggest; only these functions decide.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..logging_utils import utc_now
from ..models import (
    AssetState,
    CampaignState,
    ConceptChangeRequest,
    Decision,
    DecisionType,
    Deliverable,
    Feedback,
    PendingRevision,
    Stage,
)
from ..storage import CampaignStore
from .transitions import WorkflowError, transition

MAX_SELECTED_CONCEPTS = 4


class ApprovalBlocked(WorkflowError):
    """Final approval refused because unresolved critical issues need acknowledgement."""


def _require_stage(state: CampaignState, *stages: Stage) -> None:
    if state.stage not in stages:
        wanted = " or ".join(s.value for s in stages)
        raise WorkflowError(f"This action is only available at {wanted}; campaign {state.campaign_id} is at "
                            f"{state.stage.value}.")


def _record(state: CampaignState, decision_type: DecisionType, stage_after: Stage, actor_name: str,
            **details: object) -> Decision:
    decision = Decision(decision_id=f"D{len(state.decisions) + 1:03d}", created_at=utc_now(), actor="human",
                        actor_name=actor_name or "user", decision_type=decision_type, stage_before=state.stage,
                        stage_after=stage_after, details=dict(details))
    state.decisions.append(decision)
    return decision


def resolve_concepts(state: CampaignState, refs: Iterable[str | int]) -> list[str]:
    """Turn numbers ("3") or IDs ("B1-C03") into concept IDs from the active batch."""
    batch = state.active_batch
    if batch is None:
        raise WorkflowError("There is no active concept batch.")
    by_number = {c.number: c.concept_id for c in batch.concepts}
    by_id = {c.concept_id.lower(): c.concept_id for c in batch.concepts}
    resolved: list[str] = []
    for ref in refs:
        text = str(ref).strip().lstrip("#")
        if not text:
            continue
        if text.isdigit() and int(text) in by_number:
            cid = by_number[int(text)]
        elif text.lower() in by_id:
            cid = by_id[text.lower()]
        else:
            raise WorkflowError(f"Unknown concept {ref!r}. Choose numbers 1-{len(batch.concepts)}.")
        if cid not in resolved:
            resolved.append(cid)
    return resolved


def parse_numbers(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,;]+", text.strip()) if t]


# ------------------------------------------------- checkpoint 1: concepts
def select_concepts(store: CampaignStore, state: CampaignState, refs: Iterable[str | int], *,
                    actor_name: str, note: str = "") -> Decision:
    _require_stage(state, Stage.AWAITING_CONCEPT_SELECTION)
    ids = resolve_concepts(state, refs)
    if not ids:
        raise WorkflowError("Select at least one concept.")
    if len(ids) > MAX_SELECTED_CONCEPTS:
        raise WorkflowError(f"Select at most {MAX_SELECTED_CONCEPTS} compatible concepts so the campaign stays "
                            "coherent.")
    rejected = [cid for cid in ids if cid in state.rejected_concept_ids]
    if rejected:
        raise WorkflowError(f"These concepts were rejected earlier: {rejected}")
    titles = {cid: state.concept(cid).title for cid in ids}  # type: ignore[union-attr]
    decision = _record(state, "concepts_selected", Stage.CONCEPTS_SELECTED, actor_name,
                       concept_ids=ids, titles=titles, note=note)
    state.selected_concept_ids = ids
    transition(state, Stage.CONCEPTS_SELECTED, reason=f"human selected {', '.join(ids)}", decision=decision)
    store.save(state)
    return decision


def reject_concepts(store: CampaignStore, state: CampaignState, refs: Iterable[str | int] = (), *, reason: str,
                    actor_name: str, regenerate: bool = True, direction: str = "") -> Decision:
    """Reject specific concepts (or the whole set when `refs` is empty) and optionally ask for a new set."""
    _require_stage(state, Stage.AWAITING_CONCEPT_SELECTION)
    batch = state.active_batch
    assert batch is not None
    ids = resolve_concepts(state, refs) if refs else [c.concept_id for c in batch.concepts]
    if not reason.strip():
        raise WorkflowError("Give a short reason so the next set can avoid the same problems.")
    after = Stage.CONCEPT_GENERATION if regenerate else Stage.AWAITING_CONCEPT_SELECTION
    decision = _record(state, "concepts_rejected", after, actor_name, concept_ids=ids, reason=reason,
                       whole_set=not refs, regenerate=regenerate, direction=direction)
    for cid in ids:
        if cid not in state.rejected_concept_ids:
            state.rejected_concept_ids.append(cid)
    state.rejection_notes.append(reason)
    if regenerate:
        if not refs:
            batch.status = "rejected"
            batch.rejection_reason = reason
        state.pending_concept_direction = direction.strip()
        transition(state, Stage.CONCEPT_GENERATION, reason="human rejected concepts and asked for a new set",
                   decision=decision)
    store.save(state)
    return decision


def request_new_concepts(store: CampaignStore, state: CampaignState, *, direction: str, actor_name: str) -> Decision:
    """Ask for 10 fresh concepts (optionally with extra direction). The current set is kept in history."""
    _require_stage(state, Stage.AWAITING_CONCEPT_SELECTION)
    decision = _record(state, "concepts_regeneration_requested", Stage.CONCEPT_GENERATION, actor_name,
                       direction=direction)
    state.pending_concept_direction = direction.strip()
    transition(state, Stage.CONCEPT_GENERATION, reason="human asked for a new set of concepts", decision=decision)
    store.save(state)
    return decision


def request_concept_change(store: CampaignStore, state: CampaignState, ref: str | int, change: str, *,
                           actor_name: str) -> Decision:
    _require_stage(state, Stage.AWAITING_CONCEPT_SELECTION)
    (cid,) = resolve_concepts(state, [ref])
    if not change.strip():
        raise WorkflowError("Describe the change you want.")
    decision = _record(state, "concept_change_requested", Stage.CONCEPT_GENERATION, actor_name,
                       concept_id=cid, change=change)
    state.pending_concept_changes.append(ConceptChangeRequest(concept_id=cid, change=change.strip()))
    transition(state, Stage.CONCEPT_GENERATION, reason=f"human asked to modify {cid}", decision=decision)
    store.save(state)
    return decision


# -------------------------------------------------- checkpoint 2: outline
def approve_outline(store: CampaignStore, state: CampaignState, *, actor_name: str, note: str = "") -> Decision:
    _require_stage(state, Stage.AWAITING_OUTLINE_APPROVAL)
    outline = state.latest_outline
    if outline is None:
        raise WorkflowError("There is no outline to approve.")
    decision = _record(state, "outline_approved", Stage.DRAFT_GENERATION, actor_name,
                       outline_version=outline.version, assets=[a.asset_id for a in outline.assets], note=note)
    for older in state.outlines[:-1]:
        if older.status != "superseded":
            older.status = "superseded"
    outline.status = "approved"
    state.approved_outline_version = outline.version
    state.draft_round += 1
    planned = {a.asset_id: a for a in outline.assets}
    for asset_id, plan in planned.items():
        existing = state.assets.get(asset_id)
        if existing is None:
            state.assets[asset_id] = AssetState(asset_id=asset_id, channel=plan.channel)
        else:
            existing.channel = plan.channel
            existing.status = "pending"
            existing.approved_version = None
            existing.auto_revisions_this_round = 0
            existing.rejection_reason = ""
    for asset_id, asset in state.assets.items():
        if asset_id not in planned and asset.status != "rejected":
            asset.status = "rejected"
            asset.rejection_reason = f"Removed from outline v{outline.version}"
    state.pending_review_assets = []
    transition(state, Stage.DRAFT_GENERATION, reason=f"human approved outline v{outline.version}", decision=decision)
    store.save(state)
    return decision


def outline_feedback(store: CampaignStore, state: CampaignState, text: str, *, actor_name: str,
                     add: Iterable[Deliverable] = (), remove: Iterable[str] = (),
                     valid_channels: set[str] | None = None) -> Decision:
    """Request outline changes. `add`/`remove` change the planned deliverables deterministically."""
    _require_stage(state, Stage.AWAITING_OUTLINE_APPROVAL)
    add, remove = list(add), list(remove)
    if not text.strip() and not add and not remove:
        raise WorkflowError("Describe the outline changes you want.")
    existing = {d.asset_id for d in state.deliverables}
    for asset_id in remove:
        if asset_id not in existing:
            raise WorkflowError(f"Unknown asset {asset_id!r}. Planned assets: {sorted(existing)}")
    for item in add:
        if valid_channels is not None and item.channel not in valid_channels:
            raise WorkflowError(f"Unknown channel {item.channel!r}. Known: {sorted(valid_channels)}")
        if item.asset_id in existing and item.asset_id not in remove:
            raise WorkflowError(f"Asset {item.asset_id!r} already exists.")
    new_deliverables = [d for d in state.deliverables if d.asset_id not in remove] + add
    if not new_deliverables:
        raise WorkflowError("A campaign needs at least one deliverable.")
    decision = _record(state, "outline_feedback", Stage.OUTLINE_GENERATION, actor_name, feedback=text,
                       added=[d.model_dump() for d in add], removed=remove)
    state.deliverables = new_deliverables
    changes = []
    if add:
        changes.append("Add assets: " + ", ".join(f"{d.asset_id} ({d.channel})" for d in add))
    if remove:
        changes.append("Remove assets: " + ", ".join(remove))
    state.pending_outline_feedback = "\n".join([text.strip(), *changes]).strip()
    transition(state, Stage.OUTLINE_GENERATION, reason="human requested outline changes", decision=decision)
    store.save(state)
    return decision


def return_to_stage(store: CampaignStore, state: CampaignState, target: str, *, actor_name: str,
                    reason: str = "") -> Decision:
    """Go back to concept selection or outline approval. Nothing is deleted; history is kept."""
    _require_stage(state, Stage.AWAITING_OUTLINE_APPROVAL, Stage.AWAITING_FINAL_REVIEW)
    targets = {"concepts": Stage.AWAITING_CONCEPT_SELECTION, "outline": Stage.AWAITING_OUTLINE_APPROVAL}
    if target not in targets:
        raise WorkflowError("Target must be 'concepts' or 'outline'.")
    to_stage = targets[target]
    if to_stage == state.stage:
        raise WorkflowError(f"Already at {to_stage.value}.")
    decision = _record(state, "returned_to_stage", to_stage, actor_name, target=target, reason=reason,
                       previous_selection=list(state.selected_concept_ids))
    if state.approved_outline_version is not None:
        approved = state.approved_outline
        if approved is not None:
            approved.status = "proposed" if target == "outline" else "superseded"
        state.approved_outline_version = None
    if target == "concepts":
        state.selected_concept_ids = []
    transition(state, to_stage, reason=f"human returned to {target}", decision=decision)
    store.save(state)
    return decision


# --------------------------------------------- checkpoint 3: final review
def _check_assets(state: CampaignState, asset_ids: Iterable[str]) -> list[str]:
    ids = list(dict.fromkeys(asset_ids))
    unknown = [a for a in ids if a not in state.assets]
    if unknown:
        raise WorkflowError(f"Unknown assets {unknown}. Assets: {sorted(state.assets)}")
    return ids


def submit_feedback(store: CampaignStore, state: CampaignState, text: str, *, actor_name: str,
                    asset_ids: Iterable[str] = ()) -> Feedback:
    """Human feedback on drafts. With no asset IDs, the agent decides which assets it affects."""
    _require_stage(state, Stage.AWAITING_FINAL_REVIEW)
    if not text.strip():
        raise WorkflowError("Feedback text is empty.")
    ids = _check_assets(state, asset_ids)
    feedback = Feedback(feedback_id=f"F{len(state.feedback) + 1:03d}", created_at=utc_now(), stage=state.stage,
                        text=text.strip(), target_asset_ids=ids, routed_by="human" if ids else "agent")
    decision = _record(state, "asset_feedback", Stage.REVISION_REQUESTED, actor_name,
                       feedback_id=feedback.feedback_id, asset_ids=ids, text=text.strip())
    state.feedback.append(feedback)
    state.pending_revision = PendingRevision(feedback_id=feedback.feedback_id, asset_ids=ids)
    store.write_text(state.campaign_id, f"feedback/{feedback.feedback_id}.md",
                     f"# Feedback {feedback.feedback_id}\n\n- From: {actor_name}\n- At: {feedback.created_at}\n"
                     f"- Assets: {', '.join(ids) or '(agent will route)'}\n\n{feedback.text}\n", immutable=True)
    transition(state, Stage.REVISION_REQUESTED, reason=f"human feedback {feedback.feedback_id}", decision=decision)
    store.save(state)
    return feedback


def reject_asset(store: CampaignStore, state: CampaignState, asset_id: str, *, reason: str,
                 actor_name: str) -> Decision:
    _require_stage(state, Stage.AWAITING_FINAL_REVIEW)
    _check_assets(state, [asset_id])
    decision = _record(state, "asset_rejected", state.stage, actor_name, asset_id=asset_id, reason=reason)
    asset = state.assets[asset_id]
    asset.status = "rejected"
    asset.approved_version = None
    asset.rejection_reason = reason
    store.save(state)
    return decision


def approve_asset(store: CampaignStore, state: CampaignState, asset_id: str, *, actor_name: str) -> Decision:
    """Approve one asset at its current version. Later feedback on *other* assets won't touch it."""
    _require_stage(state, Stage.AWAITING_FINAL_REVIEW)
    _check_assets(state, [asset_id])
    asset = state.assets[asset_id]
    if asset.current_version is None:
        raise WorkflowError(f"{asset_id} has no draft to approve.")
    decision = _record(state, "asset_approved", state.stage, actor_name, asset_id=asset_id,
                       version=asset.current_version)
    asset.status = "approved"
    asset.approved_version = asset.current_version
    asset.rejection_reason = ""
    store.save(state)
    return decision


def unresolved_critical_issues(state: CampaignState) -> list[str]:
    problems = []
    for asset_id, asset in state.assets.items():
        if asset.status == "rejected" or asset.current_version is None:
            continue
        review = state.latest_asset_review(asset_id)
        if review is None or review.version != asset.current_version:
            problems.append(f"{asset_id} v{asset.current_version}: not reviewed yet")
            continue
        for issue in review.issues:
            if issue.severity == "critical":
                problems.append(f"{asset_id} v{asset.current_version}: {issue.category} — {issue.description}")
    return problems


def approve_campaign(store: CampaignStore, state: CampaignState, *, actor_name: str,
                     acknowledge_issues: bool = False, note: str = "") -> Decision:
    """Explicit final approval. Freezes the exact versions that may be exported."""
    _require_stage(state, Stage.AWAITING_FINAL_REVIEW)
    if not actor_name.strip():
        raise WorkflowError("Final approval needs the approver's name.")
    included = {aid: a for aid, a in state.assets.items() if a.status != "rejected"}
    if not included:
        raise WorkflowError("Every asset is rejected; nothing to approve.")
    missing = [aid for aid, a in included.items() if a.current_version is None]
    if missing:
        raise WorkflowError(f"These assets have no draft: {missing}")
    issues = unresolved_critical_issues(state)
    if issues and not acknowledge_issues:
        raise ApprovalBlocked("Unresolved critical issues:\n- " + "\n- ".join(issues) +
                              "\nRevise the assets, reject them, or approve with --acknowledge-issues after a "
                              "human has verified each claim.")
    versions = {aid: a.current_version for aid, a in included.items()}  # type: ignore[misc]
    excluded = sorted(aid for aid in state.assets if aid not in included)
    decision = _record(state, "campaign_approved", Stage.APPROVED, actor_name, approved_versions=versions,
                       excluded_assets=excluded, acknowledged_issues=issues, note=note)
    for asset in included.values():
        asset.status = "approved"
        asset.approved_version = asset.current_version
    fa = state.final_approval
    fa.approved = True
    fa.decision_id = decision.decision_id
    fa.approved_at = decision.created_at
    fa.approver = actor_name
    fa.approved_versions = versions  # type: ignore[assignment]
    fa.excluded_assets = excluded
    fa.acknowledged_issues = issues
    transition(state, Stage.APPROVED, reason=f"final approval by {actor_name}", decision=decision)
    store.save(state)
    return decision


def cancel_pending(store: CampaignStore, state: CampaignState, *, actor_name: str, reason: str = "") -> Decision:
    """Escape hatch when a working stage keeps failing (API outage, budget, missing replay recording).

    * CONCEPT_GENERATION with an existing batch -> back to concept selection, pending requests dropped.
    * REVISION_REQUESTED -> back to final review, the feedback marked as failed (kept in history).
    """
    if state.stage == Stage.CONCEPT_GENERATION and state.active_batch is not None:
        to_stage = Stage.AWAITING_CONCEPT_SELECTION
    elif state.stage == Stage.REVISION_REQUESTED:
        to_stage = Stage.AWAITING_FINAL_REVIEW
    else:
        raise WorkflowError(f"Nothing to cancel at {state.stage.value}.")
    decision = _record(state, "pending_work_cancelled", to_stage, actor_name, reason=reason,
                       pending_changes=[r.model_dump() for r in state.pending_concept_changes],
                       pending_revision=state.pending_revision.model_dump() if state.pending_revision else None)
    state.pending_concept_changes = []
    state.pending_concept_direction = ""
    if state.pending_revision is not None:
        fb = state.feedback_item(state.pending_revision.feedback_id)
        if fb is not None and fb.status == "pending":
            fb.status = "failed"
        state.pending_revision = None
    state.pending_review_assets = []
    transition(state, to_stage, reason="human cancelled pending work", decision=decision)
    store.save(state)
    return decision


def reopen_campaign(store: CampaignStore, state: CampaignState, *, actor_name: str, reason: str) -> Decision:
    """Undo final approval to make more changes. The previous approval stays in the decision log."""
    _require_stage(state, Stage.APPROVED, Stage.EXPORTED)
    decision = _record(state, "approval_reopened", Stage.AWAITING_FINAL_REVIEW, actor_name, reason=reason,
                       previous_approval=state.final_approval.model_dump())
    state.final_approval = type(state.final_approval)()
    for asset in state.assets.values():
        if asset.status == "approved":
            asset.status = "ready_for_review"
            asset.approved_version = None
    transition(state, Stage.AWAITING_FINAL_REVIEW, reason="human reopened the approved campaign", decision=decision)
    store.save(state)
    return decision
