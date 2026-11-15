"""Persona tools: audience personas (needs and situations, never sensitive attributes)."""

from __future__ import annotations

from typing import Any

from .registry import Tool, ToolContext, params


def list_personas(ctx: ToolContext, args: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"persona_id": pid, "title": doc.title} for pid, doc in ctx.knowledge.personas.items()]


def get_persona(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    doc = ctx.knowledge.persona(args["persona_id"])
    ctx.documents_read.append(doc.doc_id)
    return {"persona_id": doc.meta.get("persona_id"), "document_id": doc.doc_id, "title": doc.title,
            "content": doc.body}


TOOLS = [
    Tool("list_personas", "List available audience personas.", params(), list_personas),
    Tool("get_persona", "Full persona: problems, motivations, purchase considerations, objections, preferred content "
         "styles, effective angles, relevant approved claims and messaging to avoid.",
         params({"persona_id": {"type": "string", "description": "commuter, traveler or outdoor-enthusiast"}}),
         get_persona),
]
