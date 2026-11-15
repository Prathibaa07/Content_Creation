"""Content tools: channel requirements, previous content, campaign context (read-only),
and the deterministic draft checker the model can use to self-check before submitting."""

from __future__ import annotations

from typing import Any

from .registry import Tool, ToolContext, params


def get_channel_requirements(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    spec = dict(ctx.knowledge.channel(args["channel"]))
    spec["channel"] = args["channel"]
    return spec


def get_previous_content(ctx: ToolContext, args: dict[str, Any]) -> list[dict[str, Any]]:
    channel = args["channel"]
    out = []
    for doc in ctx.knowledge.docs.list(doc_type="previous_content"):
        channels = doc.meta.get("channel", "")
        if channel == "any" or channel in channels:
            ctx.documents_read.append(doc.doc_id)
            out.append({**doc.summary(), "content": doc.body})
    return out


def _state(ctx: ToolContext):
    if ctx.state is None:
        raise LookupError("No campaign is loaded for this task.")
    return ctx.state


def get_campaign_brief(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    state = _state(ctx)
    return {"campaign_id": state.campaign_id, "original_brief": state.brief.model_dump(),
            "current_deliverables": [d.model_dump() for d in state.deliverables]}


def get_selected_concepts(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    state = _state(ctx)
    return {"selected_by_human": [c.model_dump() for c in state.selected_concepts],
            "rejected_concept_titles": [c.title for c in state.all_concepts()
                                        if c.concept_id in state.rejected_concept_ids]}


def get_approved_outline(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    state = _state(ctx)
    outline = state.approved_outline or state.latest_outline
    if outline is None:
        raise LookupError("No outline exists yet.")
    return {"approved": outline.status == "approved", "outline": outline.model_dump()}


def get_current_draft(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    state = _state(ctx)
    asset = state.assets.get(args["asset_id"])
    if asset is None or asset.current_version is None or ctx.store is None:
        raise LookupError(f"No draft for asset {args['asset_id']!r}. Assets: {sorted(state.assets)}")
    version = asset.version()
    assert version is not None
    return {"asset_id": asset.asset_id, "channel": asset.channel, "version": version.version,
            "status": asset.status, "content": ctx.store.read_text(state.campaign_id, version.file)}


def check_draft(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    from ..content.reviewing import deterministic_checks

    state = ctx.state
    product_ids = state.brief.product_ids if state else ["NS-TRN-20"]
    launch_confirmed = bool(state and state.brief.launch_date)
    issues = deterministic_checks(args["content"], args["channel"], ctx.knowledge, product_ids,
                                  asset_id="draft", launch_date_confirmed=launch_confirmed)
    return {"issue_count": len(issues), "issues": [i.model_dump(exclude={"asset_id", "source"}) for i in issues],
            "note": "Deterministic checks only (claims, numbers, structure, banned phrases). Tone still needs judgment."}


TOOLS = [
    Tool("get_channel_requirements", "Format, length, required sections and guidance for a channel.",
         params({"channel": {"type": "string", "description": "blog, instagram, facebook, short_video, linkedin, "
                                                             "email"}}), get_channel_requirements),
    Tool("get_previous_content", "Previously published Northstar content for a channel (or 'any'), with performance "
         "notes. Use for voice reference — don't copy it.", params({"channel": {"type": "string"}}),
         get_previous_content),
    Tool("get_campaign_brief", "The original campaign brief and the current deliverables list.", params(),
         get_campaign_brief),
    Tool("get_selected_concepts", "Concepts the human selected (and titles they rejected).", params(),
         get_selected_concepts),
    Tool("get_approved_outline", "The approved campaign outline (or latest proposed one).", params(),
         get_approved_outline),
    Tool("get_current_draft", "Read the current version of one campaign asset.",
         params({"asset_id": {"type": "string"}}), get_current_draft),
    Tool("check_draft", "Run the deterministic editorial checker on draft Markdown: unsupported numbers, prohibited "
         "or unverified claims, invented testimonials/dates/offers, required sections, length, banned phrases.",
         params({"channel": {"type": "string"}, "content": {"type": "string", "maxLength": 20000}}), check_draft),
]
