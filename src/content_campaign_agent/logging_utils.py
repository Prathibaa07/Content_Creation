"""Structured JSONL logging with trace IDs.

Every model task (research, concepts, outline, each draft, each review) gets a
trace ID. Events go to ``logs/<date>.jsonl`` and the trace ID is stored next to
the artifact it produced, so you can answer "which tool calls produced this
draft?" after the fact.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_trace_id(prefix: str = "task") -> str:
    return f"{prefix}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"


def _default(obj: Any) -> Any:
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return str(obj)


class JsonlLogger:
    def __init__(self, log_dir: Path, echo: bool = False):
        self.log_dir = log_dir
        self.echo = echo

    @property
    def path(self) -> Path:
        return self.log_dir / f"{datetime.now(timezone.utc).strftime('%Y-%m-%d')}.jsonl"

    def log(self, trace_id: str, event: str, **fields: Any) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "trace_id": trace_id,
                  "event": event, **fields}
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, default=_default) + "\n")
        except OSError:  # logging must never break a campaign
            pass
        if self.echo:
            print(f"  · [{event}] " + json.dumps(fields, default=_default)[:200])


class NullLogger(JsonlLogger):
    def __init__(self) -> None:
        super().__init__(Path("."), echo=False)

    def log(self, trace_id: str, event: str, **fields: Any) -> None:
        return None
