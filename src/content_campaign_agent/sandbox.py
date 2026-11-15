"""Throwaway campaign environments for evaluations and tests.

Creates campaigns in a temporary folder and drives them with the offline
replay backend (or any backend you pass), so workflow behavior can be checked
deterministically without an API key. Human decisions are still made through
`workflows.approvals` — the harness plays the human, explicitly.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

from .agent import Backend, ReplayBackend
from .config import Settings
from .knowledge import Knowledge
from .logging_utils import NullLogger
from .models import CampaignBrief, CampaignState, Stage
from .storage import CampaignStore
from .workflows import approvals
from .workflows.orchestrator import Orchestrator

HARNESS = "eval-harness (acting as the human)"


@dataclass
class Sandbox:
    settings: Settings
    store: CampaignStore
    knowledge: Knowledge
    backend: Backend
    _tmp: tempfile.TemporaryDirectory | None = field(default=None, repr=False)

    @classmethod
    def create(cls, settings: Settings | None = None, *, root: Path | None = None,
               backend: Backend | None = None) -> Sandbox:
        base = settings or Settings.from_env()
        tmp = None
        if root is None:
            tmp = tempfile.TemporaryDirectory(prefix="campaign-sandbox-")
            root = Path(tmp.name)
        s = replace(base, campaigns_dir_override=root)
        knowledge = Knowledge(s)
        return cls(settings=s, store=CampaignStore(root), knowledge=knowledge,
                   backend=backend or ReplayBackend(s, logger=NullLogger()), _tmp=tmp)

    def orchestrator(self, backend: Backend | None = None) -> Orchestrator:
        return Orchestrator(self.settings, self.store, backend or self.backend, knowledge=self.knowledge,
                            logger=NullLogger())

    def brief(self, name: str = "bottle-launch.json") -> CampaignBrief:
        return CampaignBrief.model_validate_json((self.settings.briefs_dir / name).read_text(encoding="utf-8"))

    def start(self, brief: str | CampaignBrief = "bottle-launch.json", *, replay: bool = True) -> CampaignState:
        b = self.brief(brief) if isinstance(brief, str) else brief
        state = self.store.create(b, offline_replay=replay)
        return self.orchestrator().advance(state.campaign_id)

    def reload(self, state: CampaignState) -> CampaignState:
        return self.store.load(state.campaign_id)

    # Drive the documented walkthrough to a given checkpoint.
    def to_outline_approval(self, concepts: tuple[str, ...] = ("3", "5")) -> CampaignState:
        state = self.start()
        approvals.select_concepts(self.store, state, list(concepts), actor_name=HARNESS)
        return self.orchestrator().advance(state.campaign_id)

    def to_final_review(self) -> CampaignState:
        state = self.to_outline_approval()
        approvals.approve_outline(self.store, state, actor_name=HARNESS)
        state = self.orchestrator().advance(state.campaign_id)
        assert state.stage == Stage.AWAITING_FINAL_REVIEW, state.stage
        return state

    def cleanup(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()
