"""Tiny helpers for writing strict JSON schemas for the submit tools.

OpenAI strict mode requires every property to be listed in `required` and
`additionalProperties: false`. Optional values are expressed as nullable
types. Counts ("exactly 10 concepts") and cross-field rules are validated in
Python, where the error message can tell the model exactly what to fix.
"""

from __future__ import annotations

from typing import Any


def s(description: str = "") -> dict[str, Any]:
    return {"type": "string", "description": description} if description else {"type": "string"}


def ns(description: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"type": ["string", "null"]}
    if description:
        out["description"] = description
    return out


def i(description: str = "") -> dict[str, Any]:
    return {"type": "integer", "description": description} if description else {"type": "integer"}


def arr(items: dict[str, Any], description: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"type": "array", "items": items}
    if description:
        out["description"] = description
    return out


def obj(properties: dict[str, dict[str, Any]], description: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"type": "object", "properties": properties, "required": list(properties),
                           "additionalProperties": False}
    if description:
        out["description"] = description
    return out


def enum(values: list[str], description: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {"type": "string", "enum": values}
    if description:
        out["description"] = description
    return out


ISSUE = obj({
    "severity": enum(["critical", "major", "minor"],
                     "critical = unsupported/prohibited claim or factual error; major = off-brand, wrong channel "
                     "format, misses persona/concept; minor = polish"),
    "category": s("e.g. unsupported_claim, brand_voice, generic_language, persona_fit, channel_fit, consistency, "
                  "repetition, cta, structure"),
    "description": s(),
    "rule_or_evidence": s("The guideline, claim ID or document ID this issue is based on"),
    "proposed_fix": s(),
    "excerpt": s("Short quote of the problem text (may be empty)"),
})
