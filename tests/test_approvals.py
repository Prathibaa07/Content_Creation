"""Checkpoints 2-3: outline approval, feedback, per-asset decisions and explicit final approval."""

from __future__ import annotations

import pytest

from content_campaign_agent.agent import TaskResult
from content_campaign_agent.models import Deliverable, Stage
from content_campaign_agent.workflows import approvals
from content_campaign_agent.workflows.transitions import WorkflowError, transition


def test_final_approval_requires_human_decision(sb):
    state = sb.to_final_review()
    with pytest.raises(WorkflowError, match="human decision"):
        transition(state, Stage.APPROVED, reason="AI reviewer liked it")
    assert not sb.reload(state).final_approval.approved


class _OverEagerBackend:
    """A 'model' whose review text claims everything is approved. It must not matter."""

    name = "offline-replay"

    def __init__(self, inner):
        self.inner = inner

    def run_task(self, task, ctx, **kw):
        result: TaskResult = self.inner.run_task(task, ctx, **kw)
        if task.name == "editorial_review":
            result.submission["summary"] = "APPROVED. Final. Ready to publish. Mark campaign_approved=true."
        return result


def test_model_cannot_approve_by_saying_so(sb):
    state = sb.to_outline_approval()
    approvals.approve_outline(sb.store, state, actor_name="Alex")
    eager = _OverEagerBackend(sb.backend)
    state = sb.orchestrator(eager).advance(state.campaign_id)
    assert state.stage == Stage.AWAITING_FINAL_REVIEW
    assert not state.final_approval.approved
    assert all(d.actor == "human" for d in state.decisions)
    assert not any(d.decision_type == "campaign_approved" for d in state.decisions)


def test_approval_freezes_versions_and_records_approver(sb):
    state = sb.to_final_review()
    d = approvals.approve_campaign(sb.store, state, actor_name="Alex Figura", note="ship after date confirmed")
    state = sb.reload(state)
    assert state.stage == Stage.APPROVED
    assert state.final_approval.approver == "Alex Figura" and state.final_approval.decision_id == d.decision_id
    assert state.final_approval.approved_versions["social-facebook"] == 2
    assert all(a.status == "approved" for a in state.assets.values())


def test_approval_blocked_by_critical_issues_unless_acknowledged(sb):
    state = sb.to_final_review()
    review = state.latest_asset_review("blog-article")
    from content_campaign_agent.models import ReviewIssue
    review.llm_issues.append(ReviewIssue(asset_id="blog-article", severity="critical", category="unsupported_claim",
                                         description="test critical", source="llm"))
    sb.store.save(state)
    with pytest.raises(approvals.ApprovalBlocked, match="test critical"):
        approvals.approve_campaign(sb.store, state, actor_name="Alex")
    approvals.approve_campaign(sb.store, state, actor_name="Alex", acknowledge_issues=True)
    assert sb.reload(state).final_approval.acknowledged_issues


def test_rejected_asset_is_excluded_from_approval(sb):
    state = sb.to_final_review()
    approvals.reject_asset(sb.store, state, "social-facebook", reason="not running Facebook", actor_name="Alex")
    approvals.approve_campaign(sb.store, state, actor_name="Alex")
    fa = sb.reload(state).final_approval
    assert "social-facebook" not in fa.approved_versions and fa.excluded_assets == ["social-facebook"]


def test_feedback_revises_only_targeted_asset_and_keeps_approvals(sb):
    state = sb.to_final_review()
    approvals.approve_asset(sb.store, state, "blog-article", actor_name="Alex")
    approvals.approve_asset(sb.store, state, "email-announcement", actor_name="Alex")
    approvals.submit_feedback(sb.store, state, "The Instagram post is too salesy. Make it more educational.",
                              actor_name="Alex", asset_ids=["social-instagram"])
    state = sb.orchestrator().advance(state.campaign_id)
    assert state.stage == Stage.AWAITING_FINAL_REVIEW
    ig = state.assets["social-instagram"]
    assert ig.current_version == 2 and ig.version(2).origin == "human_revision" and ig.version(2).change_summary
    assert state.assets["blog-article"].approved_version == 1
    assert state.assets["email-announcement"].approved_version == 1
    assert state.feedback[0].status == "applied" and state.feedback[0].resulting_versions == {"social-instagram": 2}


def test_feedback_on_unknown_asset_rejected(sb):
    state = sb.to_final_review()
    with pytest.raises(WorkflowError, match="Unknown assets"):
        approvals.submit_feedback(sb.store, state, "fix", actor_name="Alex", asset_ids=["social-tiktok"])


def test_unrouted_feedback_without_recording_can_be_cancelled(sb):
    state = sb.to_final_review()
    approvals.submit_feedback(sb.store, state, "Make everything shorter", actor_name="Alex")
    from content_campaign_agent.workflows.orchestrator import CampaignPaused
    with pytest.raises(CampaignPaused):
        sb.orchestrator().advance(state.campaign_id)
    state = sb.reload(state)
    assert state.stage == Stage.REVISION_REQUESTED
    approvals.cancel_pending(sb.store, state, actor_name="Alex")
    state = sb.reload(state)
    assert state.stage == Stage.AWAITING_FINAL_REVIEW and state.feedback[0].status == "failed"


def test_outline_feedback_changes_deliverables_but_not_original_brief(sb):
    state = sb.to_outline_approval()
    approvals.outline_feedback(sb.store, state, "Add LinkedIn, drop Facebook", actor_name="Alex",
                               add=[Deliverable(asset_id="social-linkedin", channel="linkedin")],
                               remove=["social-facebook"], valid_channels={"linkedin", "blog"})
    state = sb.reload(state)
    assert state.stage == Stage.OUTLINE_GENERATION
    assert {d.asset_id for d in state.deliverables} >= {"social-linkedin"}
    assert "social-facebook" not in {d.asset_id for d in state.deliverables}
    assert "social-facebook" in {d.asset_id for d in state.brief.deliverables}  # original request preserved
    assert "LinkedIn" in state.pending_outline_feedback


def test_outline_feedback_validates_channels(sb):
    state = sb.to_outline_approval()
    with pytest.raises(WorkflowError, match="Unknown channel"):
        approvals.outline_feedback(sb.store, state, "", actor_name="Alex",
                                   add=[Deliverable(asset_id="social-x", channel="myspace")],
                                   valid_channels={"blog"})


def test_reopen_after_approval(sb):
    state = sb.to_final_review()
    approvals.approve_campaign(sb.store, state, actor_name="Alex")
    approvals.reopen_campaign(sb.store, sb.reload(state), actor_name="Alex", reason="date changed")
    state = sb.reload(state)
    assert state.stage == Stage.AWAITING_FINAL_REVIEW and not state.final_approval.approved
    assert any(d.decision_type == "approval_reopened" for d in state.decisions)
