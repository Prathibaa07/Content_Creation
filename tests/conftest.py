"""Shared fixtures: every test gets a throwaway campaigns folder and the offline replay backend."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from content_campaign_agent.config import Settings
from content_campaign_agent.sandbox import Sandbox


@pytest.fixture(scope="session")
def base_settings() -> Settings:
    return Settings.from_env()


@pytest.fixture
def sb(tmp_path, base_settings) -> Sandbox:
    return Sandbox.create(base_settings, root=tmp_path / "campaigns")


@pytest.fixture
def replay(base_settings):
    def load(name: str) -> dict:
        data = json.loads((base_settings.replay_dir / f"{name}.json").read_text())
        data.pop("_comment", None)
        return data
    return load


class FakeCall(SimpleNamespace):
    def model_dump(self, exclude_none: bool = True) -> dict:
        return {"type": "function_call", "name": self.name, "arguments": self.arguments, "call_id": self.call_id}


def fake_response(*calls: tuple[str, dict]) -> SimpleNamespace:
    output = [FakeCall(type="function_call", name=name, arguments=json.dumps(args), call_id=f"call_{i}_{name}")
              for i, (name, args) in enumerate(calls)]
    return SimpleNamespace(output=output, usage=SimpleNamespace(input_tokens=100, output_tokens=50))


class FakeOpenAIClient:
    """Plays back a scripted sequence of Responses API turns and records every request."""

    def __init__(self, turns: list[SimpleNamespace]):
        self.turns = list(turns)
        self.requests: list[dict] = []
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        if not self.turns:
            raise AssertionError("FakeOpenAIClient ran out of scripted turns")
        return self.turns.pop(0)
