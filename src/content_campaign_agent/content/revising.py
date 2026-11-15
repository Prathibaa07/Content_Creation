"""Targeted revision: route feedback to the affected assets, revise only those.

Two sources of revision requests:

* **automatic** — the editorial review found critical/major issues. Bounded by
  MAX_AUTO_REVISIONS per asset per review cycle, so the writer and reviewer
  can't loop forever.
* **human** — feedback at the final-review checkpoint. If the human named the
  assets, Python uses that list. If not, the model proposes which assets the
  feedback affects (validated against real asset IDs).

Every revision is a new immutable version with a change summary. Assets the
feedback doesn't touch are not re-drafted, re-reviewed or re-approved.
"""

from __future__ import annotations

import json
from typing import Any

from ..agent import TaskSpec
from ..knowledge import Knowledge
from ..models import CampaignState, Feedback, ReviewIssue
from ..storage import CampaignStore
from .drafting import asset_plan, content_validator
from .schema import arr, obj, s

SUBMIT_REVISION = obj({
    "content_markdown": s("The COMPLETE revised asset (not a diff)"),
    "change_summary": s("1-3 sentences: what changed and why"),
    "sections_changed": arr(s(), "Which sections you changed"),
    "claim_ids": arr(s()),
})
SUBMIT_ROUTE = obj({"asset_ids": arr(s()), "rationale": s()})


def build_route_task(state: CampaignState, feedback: Feedback) -> TaskSpec:
    assets = {aid: {"channel": a.channel, "status": a.status, "title": (a.version().title if a.version() else "")}
              for aid, a in state.assets.items()}
    message = (f"TASK: Decide which campaign assets this human feedback applies to. Choose the smallest set that "
               f"fully addresses it — do not include assets the feedback doesn't mention or clearly imply.\n\n"
               f"Feedback: \"{feedback.text}\"\n\nAssets: {json.dumps(assets, indent=2)}\n\nCall submit_routing.")
    valid = set(state.assets)

    def validate(sub: dict[str, Any]) -> list[str]:
        ids = sub.get("asset_ids", [])
        if not ids:
            return ["Choose at least one asset."]
        bad = [a for a in ids if a not in valid]
        return [f"Unknown assets {bad}; choose from {sorted(valid)}"] if bad else []

    return TaskSpec(name="feedback_routing", workflows=["revision.md"], message=message, submit_name="submit_routing",
                    submit_description="Submit the asset IDs the feedback affects.", submit_parameters=SUBMIT_ROUTE,
                    replay_key=f"route-{feedback.feedback_id}", validate=validate, allowed_tools=["get_current_draft"])


def build_revision_task(knowledge: Knowledge, state: CampaignState, store: CampaignStore, asset_id: str, *,
                        feedback: Feedback | None = None, issues: list[ReviewIssue] | None = None) -> TaskSpec:
    asset = state.assets[asset_id]
    version = asset.version()
    assert version is not None
    current = store.read_text(state.campaign_id, version.file)
    plan = asset_plan(state, asset_id) if state.approved_outline else None
    if feedback is not None:
        request = f"HUMAN FEEDBACK (the priority):\n\"{feedback.text}\""
        kind = "human"
    else:
        listed = "\n".join(f"- [{i.severity}] {i.category}: {i.description} | fix: {i.proposed_fix} | excerpt: "
                           f"\"{i.excerpt}\"" for i in issues or [])
        request = f"EDITORIAL REVIEW ISSUES to fix (critical and major first):\n{listed}"
        kind = "auto"
    message = (
        f"TASK: Revise asset {asset_id} (channel '{asset.channel}', current version v{version.version}).\n\n"
        f"{request}\n\n"
        "Change only what the request requires. Keep everything else — structure, approved facts, CTA, voice — "
        "unless the request says otherwise. Keep every product statement within approved claims.\n\n"
        f"Asset plan: {plan.model_dump_json() if plan else '{}'}\n\n--- CURRENT VERSION ---\n{current}\n--- END ---\n\n"
        "Call submit_revision with the complete revised asset."
    )
    key = f"revision-{asset_id}" if feedback else f"autorevision-{asset_id}-v{version.version}"
    return TaskSpec(name=f"{kind}_revision", workflows=["revision.md", "content-drafting.md"], message=message,
                    submit_name="submit_revision", submit_description="Submit the complete revised asset.",
                    submit_parameters=SUBMIT_REVISION, replay_key=key,
                    validate=content_validator(knowledge, state, asset.channel, previous=current))
