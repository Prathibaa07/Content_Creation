"""Channel-specific drafting, one asset at a time, plus immutable version saving.

Drafting one asset per task means:

* each channel gets its own focused instructions and examples;
* a crash after drafting 3 of 5 assets resumes with asset 4, not from scratch;
* later, feedback on one asset re-runs one task, not the whole campaign.
"""

from __future__ import annotations

import json
from typing import Any

from ..agent import TaskSpec
from ..knowledge import Knowledge
from ..logging_utils import utc_now
from ..models import CampaignState, DraftVersion
from ..storage import CampaignStore, sha256_text
from .reviewing import first_sentence, sections, word_count
from .schema import arr, obj, s

SUBMIT = obj({
    "title": s("Working title of this asset"),
    "content_markdown": s("The complete asset in Markdown, using the channel's required '## ' sections"),
    "claim_ids": arr(s(), "Approved claim IDs used in the content"),
    "open_questions": arr(s(), "Anything a human must confirm (e.g. launch date placeholder)"),
})


def asset_plan(state: CampaignState, asset_id: str):
    outline = state.approved_outline
    if outline is None:
        raise RuntimeError("No approved outline")
    return next(a for a in outline.assets if a.asset_id == asset_id)


def content_validator(knowledge: Knowledge, state: CampaignState, channel: str, *, field: str = "content_markdown",
                      previous: str | None = None):
    approved = knowledge.approved_claim_ids(state.brief.product_ids)
    spec = knowledge.channel(channel)

    def validate(sub: dict[str, Any]) -> list[str]:
        errors = []
        text = str(sub.get(field, ""))
        if word_count(text) < 20:
            errors.append(f"{field} is empty or far too short.")
        secs = sections(text)
        for required in spec.get("required_sections", []):
            if not any(k.startswith(required.lower()) for k in secs):
                errors.append(f"Missing required section '## {required}'.")
        for cid in sub.get("claim_ids", []):
            if cid not in approved:
                errors.append(f"claim_ids: {cid} is not an approved claim.")
        if previous is not None and text.strip() == previous.strip():
            errors.append("The revised content is identical to the current version; make the requested change.")
        return errors

    return validate


def build_task(knowledge: Knowledge, state: CampaignState, store: CampaignStore, asset_id: str) -> TaskSpec:
    plan = asset_plan(state, asset_id)
    outline = state.approved_outline
    assert outline is not None
    others = []
    for other_id, other in state.assets.items():
        v = other.version()
        if other_id != asset_id and v is not None and v.draft_round == state.draft_round:
            others.append(f"- {other_id} ({other.channel}) opens with: "
                          f"\"{first_sentence(store.read_text(state.campaign_id, v.file))[:160]}\"")
    parts = [
        f"TASK: Draft ONE asset: {asset_id} for channel '{plan.channel}'.",
        f"Asset plan (approved by the human):\n{plan.model_dump_json(indent=2)}",
        f"Campaign core message: {outline.core_message}\nCreative direction: {outline.creative_direction}",
        "Selected concepts:\n" + json.dumps([c.model_dump() for c in state.selected_concepts
                                             if c.concept_id in plan.concept_ids], indent=2),
        f"Launch date confirmed: {bool(state.brief.launch_date)} · Approved offer: {state.brief.offer or 'none'} · "
        f"Primary CTA: {state.brief.primary_cta}",
    ]
    if others:
        parts.append("Other assets already drafted (do NOT reuse their openings or examples):\n" + "\n".join(others))
    parts.append("Read the channel requirements, persona, brand voice and writing style with tools. Optionally run "
                 "check_draft on your draft before submitting. Then call submit_draft.")
    return TaskSpec(name="draft", workflows=["content-drafting.md"], message="\n\n".join(parts),
                    submit_name="submit_draft", submit_description="Submit the complete asset draft.",
                    submit_parameters=SUBMIT, replay_key=f"draft-{asset_id}",
                    validate=content_validator(knowledge, state, plan.channel))


def save_version(store: CampaignStore, state: CampaignState, asset_id: str, *, title: str, content: str,
                 trace_id: str, origin: str, claim_ids: list[str], open_questions: list[str] | None = None,
                 change_summary: str = "", feedback_id: str | None = None) -> DraftVersion:
    """Write a new immutable version and point the asset at it. Never overwrites an existing version."""
    asset = state.assets[asset_id]
    number = max((v.version for v in asset.versions), default=0) + 1
    rel = f"versions/{asset_id}/v{number:03d}.md"
    store.write_text(state.campaign_id, rel, content, immutable=True)
    store.write_text(state.campaign_id, f"drafts/{asset_id}.md", content)  # convenience copy of the current version
    version = DraftVersion(
        asset_id=asset_id, version=number, channel=asset.channel, title=title, file=rel, sha256=sha256_text(content),
        word_count=word_count(content), created_at=utc_now(), trace_id=trace_id, origin=origin,  # type: ignore[arg-type]
        outline_version=state.approved_outline_version or 0, draft_round=state.draft_round,
        parent_version=asset.current_version, feedback_id=feedback_id, change_summary=change_summary,
        claim_ids=claim_ids, open_questions=open_questions or [])
    asset.versions.append(version)
    asset.current_version = number
    if asset.status in ("pending", "rejected", "approved", "ready_for_review", "needs_attention"):
        asset.status = "drafted"
    if asset.approved_version is not None:
        asset.approved_version = None  # a new version needs a new approval
    return version


def drafted_this_round(state: CampaignState, asset_id: str) -> bool:
    asset = state.assets.get(asset_id)
    return bool(asset and any(v.draft_round == state.draft_round for v in asset.versions))
