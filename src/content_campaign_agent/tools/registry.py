"""Tool registry: well-defined, validated, read-only tools the model can call.

Each tool declares a strict JSON schema (sent to the model) and a Python
handler. The registry:

* validates arguments before running anything (types, required fields, enums,
  string lengths) and returns a helpful error the model can act on;
* wraps every result as ``{"ok": true, "tool": ..., "result": ...}`` or
  ``{"ok": false, "error": {"code", "message"}}``;
* truncates very large outputs to protect the context window;
* never raises into the agent loop.

There are **no write tools**. The model cannot save files, change the workflow
stage, approve content or publish anything. It reads, reasons and submits a
structured result; Python decides what happens next.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..config import Settings
from ..knowledge import Knowledge, KnowledgeError
from ..models import CampaignState
from ..storage import CampaignStore, StorageError

MAX_TOOL_OUTPUT_CHARS = 14000


class ToolArgumentError(ValueError):
    pass


@dataclass
class ToolContext:
    settings: Settings
    knowledge: Knowledge
    trace_id: str
    state: CampaignState | None = None
    store: CampaignStore | None = None
    calls_made: int = 0
    documents_read: list[str] = field(default_factory=list)


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[ToolContext, dict[str, Any]], Any]

    def schema(self) -> dict[str, Any]:
        # Length/range limits are enforced locally (validate_arguments); they're stripped from what we send
        # so the schema stays within what strict mode accepts.
        return {"type": "function", "name": self.name, "description": self.description,
                "parameters": strip_local_only(self.parameters), "strict": True}


LOCAL_ONLY_KEYWORDS = {"maxLength", "minLength", "minimum", "maximum"}


def strip_local_only(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: strip_local_only(v) for k, v in schema.items() if k not in LOCAL_ONLY_KEYWORDS}
    if isinstance(schema, list):
        return [strip_local_only(v) for v in schema]
    return schema


def params(properties: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Strict-mode object schema: every property required, no extras."""
    properties = properties or {}
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _check_type(name: str, value: Any, spec: dict[str, Any]) -> None:
    expected = spec.get("type")
    types = expected if isinstance(expected, list) else [expected]
    py = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list,
          "object": dict, "null": type(None)}
    if expected and not any(isinstance(value, py[t]) and not (t == "integer" and isinstance(value, bool))
                            for t in types if t in py):
        raise ToolArgumentError(f"'{name}' must be of type {expected}, got {type(value).__name__}")
    if "enum" in spec and value not in spec["enum"]:
        raise ToolArgumentError(f"'{name}' must be one of {spec['enum']}, got {value!r}")
    if isinstance(value, str) and len(value) > spec.get("maxLength", 4000):
        raise ToolArgumentError(f"'{name}' is too long")
    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in spec and value < spec["minimum"]:
            raise ToolArgumentError(f"'{name}' must be >= {spec['minimum']}")
        if "maximum" in spec and value > spec["maximum"]:
            raise ToolArgumentError(f"'{name}' must be <= {spec['maximum']}")


def validate_arguments(tool: Tool, args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ToolArgumentError("Arguments must be a JSON object")
    props = tool.parameters.get("properties", {})
    unknown = set(args) - set(props)
    if unknown:
        raise ToolArgumentError(f"Unknown arguments: {sorted(unknown)}")
    for name in tool.parameters.get("required", []):
        if name not in args:
            raise ToolArgumentError(f"Missing required argument '{name}'")
    for name, value in args.items():
        _check_type(name, value, props[name])
    return args


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self.tools = {t.name: t for t in tools}

    def names(self) -> list[str]:
        return list(self.tools)

    def openai_tools(self, allowed: list[str] | None = None) -> list[dict[str, Any]]:
        return [t.schema() for name, t in self.tools.items() if allowed is None or name in allowed]

    def execute(self, name: str, raw_arguments: str | dict[str, Any], ctx: ToolContext,
                allowed: list[str] | None = None) -> dict[str, Any]:
        tool = self.tools.get(name)
        if tool is None or (allowed is not None and name not in allowed):
            return {"ok": False, "tool": name, "error": {"code": "unknown_tool",
                    "message": f"No tool named {name!r} is available for this task."}}
        try:
            args = json.loads(raw_arguments) if isinstance(raw_arguments, str) else dict(raw_arguments or {})
            args = validate_arguments(tool, args)
        except (json.JSONDecodeError, ToolArgumentError, TypeError) as exc:
            return {"ok": False, "tool": name, "error": {"code": "invalid_arguments", "message": str(exc)}}
        ctx.calls_made += 1
        try:
            result = tool.handler(ctx, args)
        except (KnowledgeError, StorageError, LookupError, ValueError) as exc:
            return {"ok": False, "tool": name, "error": {"code": "not_found_or_invalid", "message": str(exc)}}
        except Exception as exc:  # a tool bug must not crash the campaign
            return {"ok": False, "tool": name, "error": {"code": "tool_error", "message": f"{type(exc).__name__}: {exc}"}}
        output = {"ok": True, "tool": name, "result": result}
        text = json.dumps(output, default=str)
        if len(text) > MAX_TOOL_OUTPUT_CHARS:
            output = {"ok": True, "tool": name, "truncated": True,
                      "result_preview": text[:MAX_TOOL_OUTPUT_CHARS],
                      "note": "Output truncated. Ask for a narrower query or a specific document."}
        return output

    def timed_execute(self, name: str, raw_arguments: str | dict[str, Any], ctx: ToolContext,
                      allowed: list[str] | None = None) -> tuple[dict[str, Any], int]:
        start = time.perf_counter()
        out = self.execute(name, raw_arguments, ctx, allowed)
        return out, int((time.perf_counter() - start) * 1000)


def summarize_result(output: dict[str, Any]) -> str:
    if not output.get("ok"):
        return f"error: {output.get('error', {}).get('code')}"
    result = output.get("result")
    if isinstance(result, dict):
        keys = list(result)[:5]
        return "keys: " + ", ".join(keys)
    if isinstance(result, list):
        return f"{len(result)} items"
    return str(result)[:80]


def build_registry() -> ToolRegistry:
    from . import brand_tools, content_tools, persona_tools, product_tools, research_tools

    tools: list[Tool] = []
    for module in (brand_tools, product_tools, persona_tools, research_tools, content_tools):
        tools.extend(module.TOOLS)
    return ToolRegistry(tools)
