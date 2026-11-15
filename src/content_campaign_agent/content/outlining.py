"""Campaign plan and outline, built from the concepts the human selected.

Python checks the outline covers exactly the planned deliverables, uses only
the selected concepts, targets brief personas and cites approved claims.
"""

from __future__ import annotations

import json
from typing import Any

from ..agent import TaskSpec
from ..knowledge import Knowledge
from ..logging_utils import utc_now
from ..models import CampaignState, Outline
from .concepts import _research_digest
from .reviewing import claim_issues
from .schema import arr, obj, s

ASSET_PLAN = obj({
    "asset_id": s(), "channel": s(), "working_title": s(), "purpose": s("What this asset does for the campaign"),
    "persona_id": s(), "concept_ids": arr(s(), "Selected concept IDs this asset expresses"),
    "key_points": arr(s()), "claim_ids": arr(s(), "Approved claim IDs this asset may use"),
    "cta": s(), "format_notes": s("Channel-specific format/length notes"),
})
SUBMIT = obj({
    "objective": s(), "creative_direction": s("How the selected concept(s) combine into one direction"),
    "target_personas": arr(s()), "core_message": s("One sentence"),
    "approved_facts": arr(obj({"fact": s(), "claim_id": s()})),
    "assets": arr(ASSET_PLAN), "channel_strategy": s(),
    "calls_to_action": arr(s()), "publishing_sequence": arr(s(), "Suggested order and timing (no specific dates "
                                                                 "unless confirmed)"),
    "verification_needed": arr(s(), "Facts/decisions a human must confirm before publishing"),
    "feedback_addressed": s("How you addressed the human's outline feedback (empty for the first outline)"),
})


def make_validator(knowledge: Knowledge, state: CampaignState):
    expected = {d.asset_id: d.channel for d in state.deliverables}
    selected = set(state.selected_concept_ids)
    personas = set(state.brief.persona_ids)
    approved = knowledge.approved_claim_ids(state.brief.product_ids)

    def validate(sub: dict[str, Any]) -> list[str]:
        errors = []
        got = {a.get("asset_id"): a.get("channel") for a in sub.get("assets", [])}
        if got != expected:
            errors.append(f"assets must be exactly {json.dumps(expected)} (asset_id -> channel); got {json.dumps(got)}")
        for a in sub.get("assets", []):
            if a.get("persona_id") not in personas:
                errors.append(f"{a.get('asset_id')}: persona_id must be one of {sorted(personas)}")
            bad = set(a.get("concept_ids", [])) - selected
            if bad or not a.get("concept_ids"):
                errors.append(f"{a.get('asset_id')}: concept_ids must be selected concepts {sorted(selected)}")
            for cid in a.get("claim_ids", []):
                if cid not in approved:
                    errors.append(f"{a.get('asset_id')}: {cid} is not an approved claim")
        for f in sub.get("approved_facts", []):
            if f.get("claim_id") not in approved:
                errors.append(f"approved_facts: {f.get('claim_id')} is not an approved claim")
        for p in sub.get("target_personas", []):
            if p not in personas:
                errors.append(f"target_personas: {p} is not in the brief")
        for field in ("core_message", "creative_direction"):
            for issue in claim_issues(str(sub.get(field, "")), knowledge, state.brief.product_ids,
                                      launch_date_confirmed=bool(state.brief.launch_date)):
                if issue.severity == "critical":
                    errors.append(f"{field}: {issue.description}")
        if state.pending_outline_feedback and not str(sub.get("feedback_addressed", "")).strip():
            errors.append("feedback_addressed: explain how you handled the human's feedback")
        return errors

    return validate


def build_task(knowledge: Knowledge, state: CampaignState) -> TaskSpec:
    version = len(state.outlines) + 1
    parts = [
        f"TASK: Build the campaign plan and outline (version {version}). Do NOT write full drafts yet.",
        f"Original brief:\n{state.brief.model_dump_json(indent=2)}",
        "Concepts SELECTED BY THE HUMAN (build only on these):\n" +
        json.dumps([c.model_dump() for c in state.selected_concepts], indent=2),
        f"Deliverables to plan (exactly these asset_id -> channel): "
        f"{json.dumps({d.asset_id: d.channel for d in state.deliverables})}",
        f"Research brief:\n{_research_digest(state)}",
    ]
    if state.latest_outline is not None and state.pending_outline_feedback:
        parts.append(f"Previous outline (v{state.latest_outline.version}):\n"
                     f"{state.latest_outline.model_dump_json(indent=2, exclude={'trace_id', 'created_at'})}")
        parts.append(f"HUMAN FEEDBACK ON THE OUTLINE (address all of it):\n{state.pending_outline_feedback}")
    parts.append("Use get_channel_requirements for each channel. Then call submit_outline.")
    return TaskSpec(name="outline_generation", workflows=["outlining.md"], message="\n\n".join(parts),
                    submit_name="submit_outline", submit_description="Submit the campaign plan and asset outline.",
                    submit_parameters=SUBMIT, replay_key=f"outline-v{version}", validate=make_validator(knowledge, state))


def make_outline(state: CampaignState, submission: dict[str, Any], trace_id: str) -> Outline:
    return Outline(version=len(state.outlines) + 1, created_at=utc_now(), trace_id=trace_id,
                   based_on_concepts=list(state.selected_concept_ids), status="proposed", **submission)


def render(outline: Outline, state: CampaignState) -> str:
    concepts = {c.concept_id: c.title for c in state.selected_concepts}
    lines = [f"# Campaign plan — outline v{outline.version} ({outline.status})", "",
             f"**Objective:** {outline.objective}", "",
             "**Selected concepts:** " + "; ".join(f"{cid} {concepts.get(cid, '')}" for cid in outline.based_on_concepts),
             "", f"**Creative direction:** {outline.creative_direction}", "",
             f"**Target personas:** {', '.join(outline.target_personas)}", "",
             f"**Core message:** {outline.core_message}", ""]
    if outline.feedback_addressed:
        lines += [f"**Feedback addressed:** {outline.feedback_addressed}", ""]
    lines += ["## Approved supporting facts", ""] + [f"- {f.fact} `[{f.claim_id}]`" for f in outline.approved_facts]
    lines += ["", "## Assets", ""]
    for a in outline.assets:
        lines += [f"### {a.asset_id} — {a.channel}: {a.working_title}", "",
                  f"- **Purpose:** {a.purpose}", f"- **Persona:** {a.persona_id} · **Concepts:** "
                  f"{', '.join(a.concept_ids)}", "- **Key points:**"]
        lines += [f"  - {p}" for p in a.key_points]
        lines += [f"- **Claims:** {', '.join(a.claim_ids)}", f"- **CTA:** {a.cta}", f"- **Format:** {a.format_notes}", ""]
    lines += ["## Channel strategy", "", outline.channel_strategy, "", "## Calls to action", ""]
    lines += [f"- {c}" for c in outline.calls_to_action]
    lines += ["", "## Suggested publishing sequence", ""] + [f"{n}. {p}" for n, p in
                                                             enumerate(outline.publishing_sequence, 1)]
    lines += ["", "## Information requiring verification", ""] + [f"- [ ] {v}" for v in outline.verification_needed]
    return "\n".join(lines) + "\n"
