"""Persistent campaign storage: one folder per campaign, plain JSON + Markdown.

    campaigns/<campaign-id>/
        brief.json        the original brief (written once, never changed)
        state.json        the full workflow state (atomic writes)
        research/         research brief (JSON + readable Markdown)
        concepts/         every concept batch, including rejected ones
        outlines/         every outline version
        drafts/           the *current* version of each asset (convenience copy)
        versions/         every version of every asset, immutable (v001.md, v002.md…)
        reviews/          every editorial review
        feedback/         every piece of human feedback
        approved/         export output (only after explicit human approval)

Design choices worth noticing:

* **Atomic writes.** `state.json` is written to a temp file, flushed, then
  `os.replace`d, so a crash mid-write leaves the previous good state.
* **Immutable versions.** Writing `versions/<asset>/v002.md` twice raises.
  Revisions always create a new file; approved content is never overwritten.
* **Path allow-list.** Callers can only write inside known sub-folders of a
  campaign. The LLM has no write tools at all; this guards the Python side.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .logging_utils import utc_now
from .models import CampaignBrief, CampaignState, Stage, StageEvent

CAMPAIGN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{4,80}$")
ALLOWED_SUBDIRS = {"research", "concepts", "outlines", "drafts", "versions", "reviews", "feedback", "approved"}


class StorageError(RuntimeError):
    pass


def slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug[:max_len].rstrip("-")) or "campaign"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class CampaignStore:
    def __init__(self, root: Path):
        self.root = root

    # ----------------------------------------------------------- paths
    def campaign_dir(self, campaign_id: str) -> Path:
        if not CAMPAIGN_ID_RE.match(campaign_id):
            raise StorageError(f"Invalid campaign id {campaign_id!r}")
        return self.root / campaign_id

    def _safe_path(self, campaign_id: str, rel_path: str) -> Path:
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.parts[0] not in ALLOWED_SUBDIRS:
            raise StorageError(f"Refusing to write outside the campaign's allowed folders: {rel_path!r}")
        return self.campaign_dir(campaign_id) / rel

    def exists(self, campaign_id: str) -> bool:
        try:
            return (self.campaign_dir(campaign_id) / "state.json").exists()
        except StorageError:
            return False

    # -------------------------------------------------------- lifecycle
    def create(self, brief: CampaignBrief, *, offline_replay: bool = False) -> CampaignState:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
        campaign_id = f"{slugify(brief.campaign_name)}-{stamp}-{uuid.uuid4().hex[:4]}"
        folder = self.campaign_dir(campaign_id)
        if folder.exists():  # pragma: no cover - astronomically unlikely
            raise StorageError(f"Campaign folder already exists: {folder}")
        now = utc_now()
        state = CampaignState(
            campaign_id=campaign_id, campaign_name=brief.campaign_name, created_at=now, updated_at=now,
            stage=Stage.CAMPAIGN_CREATED, brief=brief, offline_replay=offline_replay,
            deliverables=[d.model_copy() for d in brief.deliverables],
            history=[StageEvent(at=now, from_stage=None, to_stage=Stage.CAMPAIGN_CREATED, reason="campaign created")],
        )
        folder.mkdir(parents=True)
        atomic_write_text(folder / "brief.json", brief.model_dump_json(indent=2))
        self.save(state)
        return state

    def save(self, state: CampaignState) -> None:
        state.revision += 1
        state.updated_at = utc_now()
        atomic_write_text(self.campaign_dir(state.campaign_id) / "state.json", state.model_dump_json(indent=2))

    def load(self, campaign_id: str) -> CampaignState:
        path = self.campaign_dir(campaign_id) / "state.json"
        if not path.exists():
            known = ", ".join(s.campaign_id for s in self.list()[:5]) or "none yet"
            raise StorageError(f"No campaign named {campaign_id!r}. Known campaigns: {known}")
        try:
            return CampaignState.model_validate_json(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise StorageError(f"state.json for {campaign_id} is invalid: {exc}") from exc

    def list(self) -> list[CampaignState]:
        if not self.root.exists():
            return []
        states = []
        for folder in sorted(self.root.iterdir()):
            if (folder / "state.json").exists():
                try:
                    states.append(self.load(folder.name))
                except StorageError:
                    continue
        return sorted(states, key=lambda s: s.updated_at, reverse=True)

    # -------------------------------------------------------- artifacts
    def write_text(self, campaign_id: str, rel_path: str, text: str, *, immutable: bool = False) -> Path:
        path = self._safe_path(campaign_id, rel_path)
        if immutable and path.exists():
            raise StorageError(f"{rel_path} already exists and is immutable (versions are never overwritten)")
        atomic_write_text(path, text)
        return path

    def write_json(self, campaign_id: str, rel_path: str, data: Any, *, immutable: bool = False) -> Path:
        if hasattr(data, "model_dump_json"):
            text = data.model_dump_json(indent=2)
        else:
            text = json.dumps(data, indent=2, default=str)
        return self.write_text(campaign_id, rel_path, text, immutable=immutable)

    def read_text(self, campaign_id: str, rel_path: str) -> str:
        rel = Path(rel_path)
        if rel.is_absolute() or ".." in rel.parts:
            raise StorageError(f"Invalid path {rel_path!r}")
        path = self.campaign_dir(campaign_id) / rel
        if not path.exists():
            raise StorageError(f"Missing campaign file: {rel_path}")
        return path.read_text(encoding="utf-8")
