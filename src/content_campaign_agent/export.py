"""Export approved content — only the exact versions a human approved.

Writes `campaigns/<id>/approved/`:

    00-campaign-strategy.md       objective, selected concepts, plan, verification checklist
    01-<asset-id>.md …            final asset files (the approved versions, byte for byte)
    editorial-review-summary.md   latest review per approved asset + acknowledged issues
    manifest.json                 metadata, versions, sha256 hashes, decision IDs
    <campaign-id>-approved.zip    optional bundle of the above

Export never publishes, posts, sends or schedules anything. Publishing is a
separate, manual step outside this project.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from .logging_utils import utc_now
from .models import CampaignState, ExportRecord, Stage
from .storage import CampaignStore, sha256_text
from .workflows.transitions import WorkflowError, transition

NOT_PUBLISHED = ("Exported for human use only. Nothing in this folder has been published, posted, sent or "
                 "scheduled by the agent.")


def export_campaign(store: CampaignStore, state: CampaignState, *, make_zip: bool = True) -> ExportRecord:
    if state.stage not in (Stage.APPROVED, Stage.EXPORTED) or not state.final_approval.approved:
        raise WorkflowError("Export requires explicit final approval (python run.py approve ...).")
    fa = state.final_approval
    folder = "approved"
    files: list[str] = []
    manifest_assets = []
    for n, (asset_id, version_no) in enumerate(sorted(fa.approved_versions.items()), start=1):
        asset = state.assets[asset_id]
        version = asset.version(version_no)
        if version is None:
            raise WorkflowError(f"Approved version v{version_no} of {asset_id} is missing from state.")
        content = store.read_text(state.campaign_id, version.file)
        if sha256_text(content) != version.sha256:
            raise WorkflowError(f"{version.file} changed on disk after approval (hash mismatch). Refusing to export.")
        name = f"{n:02d}-{asset_id}.md"
        store.write_text(state.campaign_id, f"{folder}/{name}", content)
        files.append(name)
        manifest_assets.append({"asset_id": asset_id, "channel": asset.channel, "title": version.title,
                                "approved_version": version_no, "file": name, "source_file": version.file,
                                "sha256": version.sha256, "word_count": version.word_count,
                                "claim_ids": version.claim_ids, "open_questions": version.open_questions,
                                "versions_created": len(asset.versions)})
    store.write_text(state.campaign_id, f"{folder}/00-campaign-strategy.md", strategy_document(state))
    files.insert(0, "00-campaign-strategy.md")
    store.write_text(state.campaign_id, f"{folder}/editorial-review-summary.md", review_summary(state))
    files.append("editorial-review-summary.md")
    decision = state.decision(fa.decision_id or "")
    manifest = {
        "campaign_id": state.campaign_id, "campaign_name": state.campaign_name, "exported_at": utc_now(),
        "notice": NOT_PUBLISHED, "fictional_data": True,
        "original_request": state.brief.request,
        "products": state.brief.product_ids, "personas": state.brief.persona_ids,
        "selected_concepts": [{"concept_id": c.concept_id, "title": c.title, "hook": c.hook,
                               "target_persona": c.target_persona} for c in state.selected_concepts],
        "approved_outline_version": state.approved_outline_version,
        "approval": {"approver": fa.approver, "approved_at": fa.approved_at, "decision_id": fa.decision_id,
                     "acknowledged_issues": fa.acknowledged_issues, "note": (decision.details.get("note") if decision
                                                                             else "")},
        "excluded_assets": fa.excluded_assets,
        "assets": manifest_assets,
        "generated_by": {"backend": "offline-replay" if state.offline_replay else "openai",
                         "model_calls": state.usage.model_calls, "input_tokens": state.usage.input_tokens,
                         "output_tokens": state.usage.output_tokens},
    }
    store.write_text(state.campaign_id, f"{folder}/manifest.json", json.dumps(manifest, indent=2))
    files.append("manifest.json")
    zip_rel = None
    if make_zip:
        out_dir = store.campaign_dir(state.campaign_id) / folder
        zip_path = out_dir / f"{state.campaign_id}-approved.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in files:
                zf.write(out_dir / name, arcname=f"{state.campaign_id}/{name}")
        zip_rel = str(Path(folder) / zip_path.name)
    record = ExportRecord(export_id=f"X{len(state.exports) + 1:03d}", created_at=utc_now(), folder=folder,
                          files=files, zip_path=zip_rel)
    state.exports.append(record)
    transition(state, Stage.EXPORTED, reason=f"exported approved content ({record.export_id})")
    store.save(state)
    return record


def strategy_document(state: CampaignState) -> str:
    outline = state.approved_outline
    lines = [f"# Campaign strategy — {state.campaign_name}", "", f"> {NOT_PUBLISHED}", "",
             "## Original request", "", state.brief.request, "", f"**Objective:** {state.brief.objective}", "",
             "## Selected creative direction (chosen by a human)", ""]
    for c in state.selected_concepts:
        lines += [f"### {c.concept_id}: {c.title}", "", f"- **Audience:** {c.target_persona}",
                  f"- **Hook:** \"{c.hook}\"", f"- **Insight:** {c.core_insight}", f"- **Message:** {c.main_message}", ""]
    if outline:
        lines += ["## Plan", "", f"**Core message:** {outline.core_message}", "", outline.creative_direction, "",
                  "**Channel strategy:** " + outline.channel_strategy, "", "**Publishing sequence (suggested):**", ""]
        lines += [f"{n}. {p}" for n, p in enumerate(outline.publishing_sequence, 1)]
        lines += ["", "## Verify before publishing", ""] + [f"- [ ] {v}" for v in outline.verification_needed]
    if state.research and state.research.missing_information:
        lines += ["", "## Known information gaps", ""] + [f"- {m.item} ({m.suggested_owner or 'owner?'})"
                                                          for m in state.research.missing_information]
    lines += ["", "## Decision log", ""] + [f"- {d.decision_id} {d.created_at} — {d.actor_name}: {d.decision_type}"
                                            for d in state.decisions]
    return "\n".join(lines) + "\n"


def review_summary(state: CampaignState) -> str:
    fa = state.final_approval
    lines = ["# Editorial review summary", "", f"Approved by **{fa.approver}** at {fa.approved_at} "
             f"(decision {fa.decision_id}).", ""]
    if fa.acknowledged_issues:
        lines += ["## Issues acknowledged by the approver", ""] + [f"- {i}" for i in fa.acknowledged_issues] + [""]
    for asset_id, version in sorted(fa.approved_versions.items()):
        review = None
        for r in reversed(state.reviews):
            review = next((ar for ar in r.asset_reviews if ar.asset_id == asset_id and ar.version == version), None)
            if review:
                break
        lines += [f"## {asset_id} (v{version})", ""]
        if review is None:
            lines += ["_Not reviewed at this version._", ""]
            continue
        lines += [review.overall_assessment or "_No assessment._", ""]
        open_issues = [i for i in review.issues if i.severity != "minor"]
        minor = [i for i in review.issues if i.severity == "minor"]
        lines += [f"- Blocking/major issues at approval: {len(open_issues)}; minor notes: {len(minor)}"]
        lines += [f"  - [{i.severity}] {i.description}" for i in [*open_issues, *minor]]
        lines.append("")
    return "\n".join(lines) + "\n"
