"""The campaign agent: one LLM, many small tasks, real tool calling.

Each workflow stage asks the agent to do one *task* (research the campaign,
generate 10 concepts, draft the blog article, review the drafts…). A task is:

    instructions = system-prompt.md + scope.md + the stage's workflow file(s)
    message      = campaign context for this step
    tools        = read-only tools (brand, products, personas, sources, content)
    submit tool  = a strict JSON schema the model must call to finish

The loop:

    model ──► chooses tools ──► Python validates args, runs read-only tools ──┐
      ▲                                                                       │
      └──────────────────────── tool results (JSON) ◄─────────────────────────┘
    model ──► calls submit_<task> ──► Python validates the submission
              ├─ valid   -> TaskResult (the orchestrator decides what happens next)
              └─ invalid -> errors go back to the model (bounded retries)

The model decides *what to read and what to write*. It never decides *what
happens next* in the workflow — that is the orchestrator's job.

Two backends implement the same interface:

* `OpenAIBackend`  — the real agent (OpenAI Responses API + function calling).
* `ReplayBackend`  — returns pre-recorded outputs from `data/sample-campaign/replay/`
  so beginners (and tests) can walk the whole workflow offline. It is clearly
  labeled everywhere it is used and makes no model calls.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from .config import Settings
from .logging_utils import JsonlLogger, new_trace_id
from .tools.registry import ToolContext, ToolRegistry, build_registry, summarize_result


class TaskFailed(RuntimeError):
    """The agent could not produce a valid result for a task (after bounded retries)."""


class BudgetExceeded(TaskFailed):
    """The campaign's token budget would be exceeded."""


@dataclass
class TaskSpec:
    name: str
    workflows: list[str]
    message: str
    submit_name: str
    submit_description: str
    submit_parameters: dict[str, Any]
    replay_key: str
    validate: Callable[[dict[str, Any]], list[str]] | None = None
    allowed_tools: list[str] | None = None  # None = every read-only tool

    def submit_tool(self) -> dict[str, Any]:
        return {"type": "function", "name": self.submit_name, "description": self.submit_description,
                "parameters": self.submit_parameters, "strict": True}


@dataclass
class TaskResult:
    submission: dict[str, Any]
    trace_id: str
    model: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    documents_read: list[str] = field(default_factory=list)


class Backend(Protocol):
    name: str

    def run_task(self, task: TaskSpec, ctx: ToolContext, *, token_budget_remaining: int | None = None) -> TaskResult:
        ...


def load_instructions(settings: Settings, workflows: list[str]) -> str:
    parts = [(settings.agent_dir / "system-prompt.md").read_text(encoding="utf-8"),
             (settings.agent_dir / "scope.md").read_text(encoding="utf-8")]
    for name in workflows:
        parts.append((settings.workflows_dir / name).read_text(encoding="utf-8"))
    return "\n\n---\n\n".join(parts)


def _to_input_item(item: Any) -> dict[str, Any]:
    if hasattr(item, "model_dump"):
        return item.model_dump(exclude_none=True)
    if isinstance(item, dict):
        return dict(item)
    return dict(vars(item))


# ------------------------------------------------------------------ OpenAI
class OpenAIBackend:
    name = "openai"

    def __init__(self, settings: Settings, *, client: Any | None = None, registry: ToolRegistry | None = None,
                 logger: JsonlLogger | None = None):
        self.settings = settings
        self.registry = registry or build_registry()
        self.logger = logger or JsonlLogger(settings.logs_dir)
        self._client = client

    @property
    def client(self) -> Any:
        if self._client is None:
            from openai import OpenAI  # lazy import: offline commands never need it

            # max_retries: the SDK retries 429/5xx/connection errors with backoff.
            self._client = OpenAI(api_key=self.settings.require_openai_key(), max_retries=3, timeout=180)
        return self._client

    def _create(self, instructions: str, items: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Any:
        kwargs: dict[str, Any] = {
            "model": self.settings.openai_model,
            "instructions": instructions,
            "input": items,
            "tools": tools,
            "tool_choice": "required",  # every turn is a tool call; the last one is the submit tool
            "parallel_tool_calls": True,
            "max_output_tokens": self.settings.max_output_tokens,
            "store": False,
        }
        if self.settings.openai_reasoning_effort:
            kwargs["reasoning"] = {"effort": self.settings.openai_reasoning_effort}
            kwargs["include"] = ["reasoning.encrypted_content"]  # needed to pass reasoning back with store=False
        return self.client.responses.create(**kwargs)

    def run_task(self, task: TaskSpec, ctx: ToolContext, *, token_budget_remaining: int | None = None) -> TaskResult:
        s = self.settings
        log = self.logger.log
        trace_id = ctx.trace_id
        result = TaskResult(submission={}, trace_id=trace_id, model=s.openai_model)
        instructions = load_instructions(s, task.workflows)
        tools = [*self.registry.openai_tools(task.allowed_tools), task.submit_tool()]
        items: list[dict[str, Any]] = [{"role": "user", "content": task.message}]
        tool_budget = s.max_tool_calls
        retries = 0
        log(trace_id, "task_started", task=task.name, model=s.openai_model, backend=self.name)

        for iteration in range(1, s.max_iterations + 1):
            used = result.input_tokens + result.output_tokens
            if token_budget_remaining is not None and used >= token_budget_remaining:
                raise BudgetExceeded(f"Campaign token budget reached during {task.name}. Raise CAMPAIGN_TOKEN_BUDGET "
                                     "to continue.")
            response = self._create(instructions, items, tools)
            result.model_calls += 1
            usage = getattr(response, "usage", None)
            if usage is not None:
                result.input_tokens += getattr(usage, "input_tokens", 0) or 0
                result.output_tokens += getattr(usage, "output_tokens", 0) or 0
            log(trace_id, "model_response", task=task.name, iteration=iteration,
                input_tokens=result.input_tokens, output_tokens=result.output_tokens)
            calls = [o for o in response.output if getattr(o, "type", None) == "function_call"]
            items.extend(_to_input_item(o) for o in response.output)
            if not calls:
                items.append({"role": "user", "content": f"Call {task.submit_name} to finish this task."})
                continue
            for call in calls:
                if call.name == task.submit_name:
                    output, accepted = self._check_submission(task, call.arguments)
                    log(trace_id, "submission", task=task.name, accepted=accepted is not None,
                        errors=output.get("errors"))
                    if accepted is not None:
                        result.submission = accepted
                        result.documents_read = list(dict.fromkeys(ctx.documents_read))
                        log(trace_id, "task_finished", task=task.name, model_calls=result.model_calls,
                            tool_calls=len(result.tool_calls))
                        return result
                    retries += 1
                    if retries > s.max_submission_retries:
                        raise TaskFailed(f"{task.name}: submission still invalid after {s.max_submission_retries} "
                                         f"retries: {output.get('errors')}")
                elif tool_budget <= 0:
                    output = {"ok": False, "error": {"code": "tool_budget_exhausted",
                                                     "message": f"Tool budget reached. Call {task.submit_name} now."}}
                else:
                    tool_budget -= 1
                    output, duration = self.registry.timed_execute(call.name, call.arguments, ctx, task.allowed_tools)
                    record = {"tool": call.name, "arguments": call.arguments, "ok": bool(output.get("ok")),
                              "duration_ms": duration, "summary": summarize_result(output)}
                    result.tool_calls.append(record)
                    log(trace_id, "tool_call", task=task.name, **record)
                items.append({"type": "function_call_output", "call_id": call.call_id,
                              "output": json.dumps(output, default=str)})
        raise TaskFailed(f"{task.name}: no valid submission within {s.max_iterations} model turns")

    @staticmethod
    def _check_submission(task: TaskSpec, arguments: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        try:
            submission = json.loads(arguments)
        except json.JSONDecodeError as exc:
            return {"ok": False, "errors": [f"invalid JSON: {exc}"]}, None
        errors = task.validate(submission) if task.validate else []
        if errors:
            return {"ok": False, "errors": errors,
                    "message": f"Fix these problems and call {task.submit_name} again."}, None
        return {"ok": True, "message": "Received."}, submission


# ------------------------------------------------------------------ Replay
class ReplayBackend:
    """Offline walkthrough: returns recorded outputs. Makes no model calls and no decisions of its own."""

    name = "offline-replay"

    def __init__(self, settings: Settings, *, replay_dir: Path | None = None, logger: JsonlLogger | None = None):
        self.settings = settings
        self.replay_dir = replay_dir or settings.replay_dir
        self.logger = logger or JsonlLogger(settings.logs_dir)

    def run_task(self, task: TaskSpec, ctx: ToolContext, *, token_budget_remaining: int | None = None) -> TaskResult:
        path = self.replay_dir / f"{task.replay_key}.json"
        if not path.exists():
            raise TaskFailed(f"Offline replay has no recorded output for '{task.replay_key}'. The replay only covers "
                             "the documented walkthrough (see README). Set OPENAI_API_KEY to run the real agent.")
        submission = json.loads(path.read_text(encoding="utf-8"))
        submission.pop("_comment", None)
        errors = task.validate(submission) if task.validate else []
        if errors:
            raise TaskFailed(f"Recorded output {path.name} doesn't fit this campaign's choices: {errors[:3]}. The offline "
                             "replay was recorded for the README walkthrough (select concepts 3 and 5). Use those "
                             "choices, or set OPENAI_API_KEY to run the real agent.")
        self.logger.log(ctx.trace_id, "replay_task", task=task.name, fixture=path.name)
        return TaskResult(submission=submission, trace_id=ctx.trace_id, model="offline-replay")


def make_backend(settings: Settings, *, offline_replay: bool, logger: JsonlLogger | None = None) -> Backend:
    if offline_replay:
        return ReplayBackend(settings, logger=logger)
    settings.require_openai_key()
    return OpenAIBackend(settings, logger=logger)


def new_task_trace(task_name: str) -> str:
    return new_trace_id(task_name.replace("_", "-"))
