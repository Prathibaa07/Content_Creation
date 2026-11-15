"""End-to-end workflow, transitions, checkpoints and crash recovery."""

from __future__ import annotations

import pytest

from content_campaign_agent.agent import ReplayBackend
from content_campaign_agent.export import export_campaign
from content_campaign_agent.logging_utils import NullLogger
from content_campaign_agent.models import Stage
from content_campaign_agent.sandbox import HARNESS
from content_campaign_agent.workflows import approvals
from content_campaign_agent.workflows.orchestrator import CampaignPaused
from content_campaign_agent.workflows.transitions import (
    HUMAN_CHECKPOINTS,
    WorkflowError,
    transition,
    validate_configuration,
)


def test_transition_table_is_valid():
    assert validate_configuration() == []


def test_full_replay_campaign_reaches_export(sb):
    state = sb.start()
    assert state.stage == Stage.AWAITING_CONCEPT_SELECTION
    approvals.select_concepts(sb.store, state, ["3", "5"], actor_name="Alex")
    state = sb.orchestrator().advance(state.campaign_id)
    assert state.stage == Stage.AWAITING_OUTLINE_APPROVAL
    approvals.approve_outline(sb.store, state, actor_name="Alex")
    state = sb.orchestrator().advance(state.campaign_id)
    assert state.stage == Stage.AWAITING_FINAL_REVIEW
    assert set(state.assets) == {"blog-article", "social-instagram", "social-facebook", "social-short-video",
                                 "email-announcement"}
    approvals.approve_campaign(sb.store, state, actor_name="Alex")
    record = export_campaign(sb.store, sb.reload(state))
    final = sb.reload(state)
    assert final.stage == Stage.EXPORTED
    folder = sb.store.campaign_dir(state.campaign_id) / "approved"
    for name in ("00-campaign-strategy.md", "manifest.json", "editorial-review-summary.md", "01-blog-article.md"):
        assert (folder / name).exists()
    assert record.zip_path and (sb.store.campaign_dir(state.campaign_id) / record.zip_path).exists()


def test_orchestrator_stops_at_every_checkpoint(sb):
    state = sb.start()
    for _ in range(3):  # calling advance repeatedly never moves past a human checkpoint
        state = sb.orchestrator().advance(state.campaign_id)
        assert state.stage in HUMAN_CHECKPOINTS


def test_illegal_transition_raises(sb):
    state = sb.start()
    with pytest.raises(WorkflowError):
        transition(state, Stage.EXPORTED, reason="skip everything")


def test_drafting_blocked_until_outline_approved(sb):
    state = sb.to_outline_approval()
    assert sb.orchestrator().advance(state.campaign_id).stage == Stage.AWAITING_OUTLINE_APPROVAL
    assert not sb.reload(state).assets
    with pytest.raises(WorkflowError, match="human decision"):
        transition(state, Stage.DRAFT_GENERATION, reason="model wants to draft")


def test_auto_revision_loop_is_bounded_and_fixes_unsupported_number(sb):
    state = sb.to_final_review()
    fb = state.assets["social-facebook"]
    assert [v.origin for v in fb.versions] == ["draft", "auto_revision"]
    assert "48 hours" in sb.store.read_text(state.campaign_id, fb.version(1).file)
    assert "up to 24 hours" in sb.store.read_text(state.campaign_id, fb.version(2).file)
    assert fb.auto_revisions_this_round == 1 <= sb.settings.max_auto_revisions
    others = [a for aid, a in state.assets.items() if aid != "social-facebook"]
    assert all(len(a.versions) == 1 for a in others)


def test_placeholder_flags_asset_for_human_attention(sb):
    state = sb.to_final_review()
    assert state.assets["email-announcement"].status == "needs_attention"
    review = state.latest_asset_review("email-announcement")
    assert any(i.category == "placeholder" for i in review.issues)


class _CrashOnce:
    name = "offline-replay"

    def __init__(self, inner, task_name, after=0):
        self.inner, self.task_name, self.after, self.seen = inner, task_name, after, 0

    def run_task(self, task, ctx, **kw):
        if task.name == self.task_name:
            self.seen += 1
            if self.seen > self.after:
                raise TimeoutError("simulated network failure")
        return self.inner.run_task(task, ctx, **kw)


def test_crash_mid_drafting_resumes_with_remaining_assets(sb):
    state = sb.to_outline_approval()
    approvals.approve_outline(sb.store, state, actor_name=HARNESS)
    crash = _CrashOnce(ReplayBackend(sb.settings, logger=NullLogger()), "draft", after=2)
    with pytest.raises(CampaignPaused):
        sb.orchestrator(crash).advance(state.campaign_id)
    saved = sb.reload(state)
    assert saved.stage == Stage.DRAFT_GENERATION
    drafted = [aid for aid, a in saved.assets.items() if a.versions]
    assert len(drafted) == 2  # two drafts were saved before the crash
    first_hashes = {aid: saved.assets[aid].versions[0].sha256 for aid in drafted}
    done = sb.orchestrator().advance(state.campaign_id)
    assert done.stage == Stage.AWAITING_FINAL_REVIEW
    for aid, h in first_hashes.items():
        assert done.assets[aid].versions[0].sha256 == h  # not re-drafted
        assert sum(1 for v in done.assets[aid].versions if v.origin == "draft") == 1


def test_crash_during_review_keeps_state_valid(sb):
    state = sb.to_outline_approval()
    approvals.approve_outline(sb.store, state, actor_name=HARNESS)
    crash = _CrashOnce(ReplayBackend(sb.settings, logger=NullLogger()), "editorial_review")
    with pytest.raises(CampaignPaused):
        sb.orchestrator(crash).advance(state.campaign_id)
    saved = sb.reload(state)  # loads and validates state.json
    assert saved.stage == Stage.EDITORIAL_REVIEW and "simulated" in saved.last_error
    assert sb.orchestrator().advance(state.campaign_id).stage == Stage.AWAITING_FINAL_REVIEW


def test_return_to_outline_then_redraft_creates_new_versions(sb):
    state = sb.to_final_review()
    approvals.return_to_stage(sb.store, state, "outline", actor_name=HARNESS)
    state = sb.reload(state)
    assert state.stage == Stage.AWAITING_OUTLINE_APPROVAL and state.approved_outline_version is None
    approvals.approve_outline(sb.store, state, actor_name=HARNESS)
    state = sb.orchestrator().advance(state.campaign_id)
    assert state.draft_round == 2
    blog = state.assets["blog-article"]
    assert [v.version for v in blog.versions] == [1, 2] and blog.versions[1].draft_round == 2
