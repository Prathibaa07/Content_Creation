"""Persistent state: restart/resume, atomic writes, immutable versions, path safety."""

from __future__ import annotations

import json

import pytest

from content_campaign_agent.models import Stage
from content_campaign_agent.sandbox import Sandbox
from content_campaign_agent.storage import CampaignStore, StorageError
from content_campaign_agent.workflows import approvals


def test_close_and_resume_preserves_decisions(sb, tmp_path):
    state = sb.start()
    approvals.select_concepts(sb.store, state, ["3", "5"], actor_name="Alex")
    # "Close the application": throw away every in-memory object, build new ones from disk.
    reopened = Sandbox.create(sb.settings, root=tmp_path / "campaigns")
    loaded = reopened.store.load(state.campaign_id)
    assert loaded.stage == Stage.CONCEPTS_SELECTED and loaded.selected_concept_ids == ["B1-C03", "B1-C05"]
    resumed = reopened.orchestrator().advance(state.campaign_id)
    assert resumed.stage == Stage.AWAITING_OUTLINE_APPROVAL
    assert len(resumed.concept_batches) == 1  # not regenerated


def test_state_contains_required_fields(sb):
    state = sb.to_final_review()
    data = json.loads((sb.store.campaign_dir(state.campaign_id) / "state.json").read_text())
    for key in ("campaign_id", "campaign_name", "brief", "stage", "research", "concept_batches",
                "selected_concept_ids", "outlines", "approved_outline_version", "assets", "reviews", "feedback",
                "decisions", "history", "final_approval", "created_at", "updated_at"):
        assert key in data
    assert data["brief"]["request"].startswith("We're launching")
    assert (sb.store.campaign_dir(state.campaign_id) / "brief.json").exists()


def test_campaign_folder_layout(sb):
    state = sb.to_final_review()
    folder = sb.store.campaign_dir(state.campaign_id)
    for sub in ("research", "concepts", "outlines", "drafts", "versions", "reviews"):
        assert (folder / sub).is_dir(), sub
    assert (folder / "versions" / "social-facebook" / "v002.md").exists()


def test_versions_are_immutable(sb):
    state = sb.to_final_review()
    with pytest.raises(StorageError, match="immutable"):
        sb.store.write_text(state.campaign_id, "versions/blog-article/v001.md", "x", immutable=True)


@pytest.mark.parametrize("bad", ["../escape.md", "/etc/passwd", "state.json", "secrets/x.md"])
def test_writes_outside_allowed_folders_are_refused(sb, bad):
    state = sb.start()
    with pytest.raises(StorageError):
        sb.store.write_text(state.campaign_id, bad, "x")


def test_invalid_campaign_id_rejected(tmp_path):
    with pytest.raises(StorageError):
        CampaignStore(tmp_path).load("../../etc")


def test_corrupt_state_reports_clearly(sb):
    state = sb.start()
    (sb.store.campaign_dir(state.campaign_id) / "state.json").write_text("{not json")
    with pytest.raises(StorageError, match="invalid"):
        sb.store.load(state.campaign_id)


def test_atomic_save_leaves_no_temp_files(sb):
    state = sb.start()
    for _ in range(3):
        sb.store.save(state)
    leftovers = [p.name for p in sb.store.campaign_dir(state.campaign_id).iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []
    assert sb.reload(state).revision >= 3


def test_list_campaigns(sb):
    a = sb.start()
    b = sb.store.create(sb.brief("outdoor-launch.json"))
    ids = [s.campaign_id for s in sb.store.list()]
    assert set(ids) == {a.campaign_id, b.campaign_id}
