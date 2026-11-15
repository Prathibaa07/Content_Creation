"""Brand tools: guidelines, voice, writing style, messaging rules."""

from __future__ import annotations

from typing import Any

from .registry import Tool, ToolContext, params


def _doc(ctx: ToolContext, doc_id: str) -> dict[str, Any]:
    doc = ctx.knowledge.docs.get(doc_id)
    if doc is None:
        raise LookupError(f"Missing brand document {doc_id}")
    ctx.documents_read.append(doc_id)
    return {"document_id": doc.doc_id, "title": doc.title, "trust": doc.trust, "content": doc.body}


def get_brand_guidelines(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    out = _doc(ctx, "kb/brand/brand-guidelines")
    out["messaging_guidelines"] = _doc(ctx, "kb/brand/messaging-guidelines")["content"]
    return out


def get_brand_voice(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    out = _doc(ctx, "kb/brand/tone-of-voice")
    return out


def get_writing_style(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    out = _doc(ctx, "kb/brand/writing-style")
    rules = ctx.knowledge.style_rules
    out["banned_phrases"] = [b["phrase"] for b in rules.get("banned_phrases", [])]
    return out


def get_company_context(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    return _doc(ctx, "kb/company-context")


TOOLS = [
    Tool("get_brand_guidelines",
         "Northstar brand guidelines and messaging rules: mission, positioning, personality, approved terminology, "
         "messaging pillars, good/bad copy, CTA and offer rules.", params(), get_brand_guidelines),
    Tool("get_brand_voice", "Tone of voice by channel (blog, Instagram, Facebook, video, LinkedIn, email) and dial "
         "settings for enthusiasm, humor and formality.", params(), get_brand_voice),
    Tool("get_writing_style", "Writing-style guide for natural, specific, non-generic copy, plus the list of banned "
         "phrases the editorial checker enforces.", params(), get_writing_style),
    Tool("get_company_context", "Company background: products, channels, content approval process, priorities.",
         params(), get_company_context),
]
