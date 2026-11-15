"""Checkpoint 1: concept generation, selection, rejection and the interactive command parser."""

from __future__ import annotations

import pytest

from content_campaign_agent.cli import parse_concept_command
from content_campaign_agent.content import concepts as concepts_mod
from content_campaign_agent.models import Stage
from content_campaign_agent.workflows import approvals
from content_campaign_agent.workflows.transitions import WorkflowError


def test_generates_exactly_ten_structured_concepts(sb):
    state = sb.start()
    batch = state.active_batch
    assert len(batch.concepts) == 10
    assert [c.concept_id for c in batch.concepts][:2] == ["B1-C01", "B1-C02"]
    for c in batch.concepts:
        assert c.title and c.hook and c.core_insight and c.main_message and c.supporting_facts
        assert c.target_persona in {"commuter", "traveler"}
        assert 1 <= c.ratings.audience_fit <= 5


def test_validator_rejects_wrong_count(sb, replay):
    state = sb.store.create(sb.brief())  # before any batch exists
    v = concepts_mod.make_validator(sb.knowledge, state)
    data = replay("concepts-batch-1")
    assert v(data) == []
    sb.store.save(state)
    after = sb.start()  # once a batch exists, resubmitting the same ideas is refused as repetition
    assert any("repeats earlier concept" in e for e in concepts_mod.make_validator(sb.knowledge, after)(data))
    assert any("exactly 10" in e for e in v({"concepts": data["concepts"][:7]}))


def test_validator_rejects_unapproved_claims_and_prohibited_hooks(sb, replay):
    state = sb.store.create(sb.brief())
    data = replay("concepts-batch-1")
    data["concepts"][0]["supporting_facts"] = [{"fact": "BPA-free", "claim_id": "CLM-TRN-020"}]
    data["concepts"][1]["hook"] = "The 100% leakproof bottle."
    errors = concepts_mod.make_validator(sb.knowledge, state)(data)
    assert any("CLM-TRN-020 is not an approved claim" in e for e in errors)
    assert any("hook" in e and "Leakproof" in e for e in errors)


def test_selection_is_required_and_persisted(sb):
    state = sb.start()
    assert not state.selected_concept_ids
    d = approvals.select_concepts(sb.store, state, ["3", "5"], actor_name="Alex", note="combine them")
    loaded = sb.reload(state)
    assert loaded.selected_concept_ids == ["B1-C03", "B1-C05"]
    assert loaded.decisions[-1].decision_id == d.decision_id and loaded.decisions[-1].actor == "human"
    assert loaded.decisions[-1].details["note"] == "combine them"


def test_select_by_id_and_limits(sb):
    state = sb.start()
    with pytest.raises(WorkflowError, match="Unknown concept"):
        approvals.select_concepts(sb.store, state, ["11"], actor_name="Alex")
    with pytest.raises(WorkflowError, match="at most"):
        approvals.select_concepts(sb.store, state, ["1", "2", "3", "4", "5"], actor_name="Alex")
    approvals.select_concepts(sb.store, state, ["b1-c07"], actor_name="Alex")
    assert sb.reload(state).selected_concept_ids == ["B1-C07"]


def test_reject_specific_concepts_without_regenerating(sb):
    state = sb.start()
    approvals.reject_concepts(sb.store, state, ["2", "7"], reason="not our tone", actor_name="Alex",
                              regenerate=False)
    state = sb.reload(state)
    assert state.stage == Stage.AWAITING_CONCEPT_SELECTION
    assert state.rejected_concept_ids == ["B1-C02", "B1-C07"]
    with pytest.raises(WorkflowError, match="rejected"):
        approvals.select_concepts(sb.store, state, ["2"], actor_name="Alex")


def test_reject_all_regenerates_and_keeps_history(sb):
    state = sb.start()
    approvals.reject_concepts(sb.store, state, reason="too leak-focused", actor_name="Alex")
    state = sb.orchestrator().advance(state.campaign_id)
    assert [b.status for b in state.concept_batches] == ["rejected", "active"]
    assert state.concept_batches[0].rejection_reason == "too leak-focused"
    assert state.active_batch.concepts[0].concept_id == "B2-C01"
    assert (sb.store.campaign_dir(state.campaign_id) / "concepts" / "batch-01.md").exists()


def test_reject_requires_reason(sb):
    state = sb.start()
    with pytest.raises(WorkflowError, match="reason"):
        approvals.reject_concepts(sb.store, state, reason=" ", actor_name="Alex")


def test_change_request_without_recording_pauses_and_can_be_cancelled(sb):
    state = sb.start()
    approvals.request_concept_change(sb.store, state, "3", "make it less fear-based", actor_name="Alex")
    from content_campaign_agent.workflows.orchestrator import CampaignPaused
    with pytest.raises(CampaignPaused, match="no recorded output"):
        sb.orchestrator().advance(state.campaign_id)
    state = sb.reload(state)
    assert state.stage == Stage.CONCEPT_GENERATION and state.pending_concept_changes
    approvals.cancel_pending(sb.store, state, actor_name="Alex", reason="replay has no recording")
    state = sb.reload(state)
    assert state.stage == Stage.AWAITING_CONCEPT_SELECTION and not state.pending_concept_changes


def test_apply_concept_revision_keeps_old_version(sb, replay):
    state = sb.start()
    from content_campaign_agent.models import ConceptChangeRequest
    req = ConceptChangeRequest(concept_id="B1-C03", change="softer hook")
    new_concept = dict(replay("concepts-batch-1")["concepts"][2], hook="Your work bag deserves a dry commute.")
    new = concepts_mod.apply_revision(state, req, {"concept": new_concept, "what_changed": "softer hook"})
    assert new.concept_id == "B1-C03r1" and new.revision_of == "B1-C03"
    assert state.active_batch.concepts[2].concept_id == "B1-C03r1"
    assert state.active_batch.superseded_concepts[0].concept_id == "B1-C03"


@pytest.mark.parametrize("text,action", [
    ("3,5", "select"), ("3 5", "select"), ("#4", "select"), ("show 3", "show"), ("all", "show_all"),
    ("change 3: make it about travelers", "change"), ("reject 2,7: too salesy", "reject"),
    ("reject all: not right", "reject_all"), ("new: more humor", "new"), ("new", "new"), ("q", "quit"),
    ("hello", "unknown"),
])
def test_parse_concept_command(text, action):
    assert parse_concept_command(text)[0] == action


def test_parse_concept_command_payloads():
    assert parse_concept_command("change 3: make it about travelers")[1] == {"number": "3",
                                                                             "change": "make it about travelers"}
    assert parse_concept_command("new: more humor")[1] == {"direction": "more humor"}
