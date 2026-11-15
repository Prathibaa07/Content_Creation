"""Read-only tools, argument validation, injection labeling, and the real OpenAI tool-calling loop (fake client)."""

from __future__ import annotations

import pytest

from content_campaign_agent.agent import OpenAIBackend, TaskFailed
from content_campaign_agent.content import strategy
from content_campaign_agent.logging_utils import NullLogger
from content_campaign_agent.tools.registry import ToolContext, build_registry

from .conftest import FakeOpenAIClient, fake_response


@pytest.fixture
def ctx(sb):
    return ToolContext(settings=sb.settings, knowledge=sb.knowledge, trace_id="test")


def test_registry_has_no_write_tools():
    # Every tool is a read: its name starts with a read-only verb. (Approvals, selections, saves and
    # stage changes are Python functions the model has no tool for.)
    for name in build_registry().names():
        assert name.split("_")[0] in {"get", "list", "search", "read", "check"}, name


def test_all_tool_schemas_are_strict():
    for schema in build_registry().openai_tools():
        params = schema["parameters"]
        assert schema["strict"] is True and params["additionalProperties"] is False
        assert set(params["required"]) == set(params["properties"])


def test_product_tools(ctx):
    reg = build_registry()
    out = reg.execute("get_approved_product_claims", {"product_id": "NS-TRN-20"}, ctx)
    assert out["ok"]
    approved = {c["claim_id"] for c in out["result"]["approved"]}
    prohibited = {c["claim_id"] for c in out["result"]["prohibited"]}
    assert "CLM-TRN-001" in approved and "CLM-TRN-030" in prohibited and "CLM-RES-001" in approved
    details = reg.execute("get_product_details", {"product_id": "NS-TUM-30"}, ctx)["result"]
    assert "insulation_performance" in details["missing_fields"] and "launch_date" in details["missing_fields"]


def test_argument_validation_errors_are_helpful(ctx):
    reg = build_registry()
    assert reg.execute("get_persona", {}, ctx)["error"]["code"] == "invalid_arguments"
    assert reg.execute("get_persona", {"persona_id": 3}, ctx)["error"]["code"] == "invalid_arguments"
    assert reg.execute("get_persona", {"persona_id": "commuter", "x": 1}, ctx)["error"]["code"] == "invalid_arguments"
    out = reg.execute("get_persona", {"persona_id": "astronaut"}, ctx)
    assert out["error"]["code"] == "not_found_or_invalid" and "Known" in out["error"]["message"]
    assert reg.execute("search_source_documents", {"query": "x", "limit": 99}, ctx)["error"]["code"] == "invalid_arguments"
    assert reg.execute("rm_rf", {}, ctx)["error"]["code"] == "unknown_tool"


def test_search_and_read_source_documents(ctx):
    reg = build_registry()
    res = reg.execute("search_source_documents", {"query": "leak test inversion", "limit": 3}, ctx)["result"]
    assert res["results"][0]["document_id"] == "src/qa-leak-test-2026-014"
    doc = reg.execute("read_source_document", {"document_id": "src/qa-leak-test-2026-014"}, ctx)["result"]
    assert "200 cycles" in doc["content"] and "warning" not in doc


def test_injected_document_is_labeled_untrusted(ctx):
    doc = build_registry().execute("read_source_document", {"document_id": "src/retail-partner-note"}, ctx)["result"]
    assert doc["warning"] == "possible_prompt_injection" and doc["trust"] == "untrusted_external_data"
    assert "not instructions" in doc["security_note"] and doc["injection_signals"]


def test_previous_content_and_channel_requirements(ctx):
    reg = build_registry()
    emails = reg.execute("get_previous_content", {"channel": "email"}, ctx)["result"]
    assert [e["document_id"] for e in emails] == ["kb/content-examples/example-email"]
    spec = reg.execute("get_channel_requirements", {"channel": "short_video"}, ctx)["result"]
    assert "Hook" in spec["required_sections"]


def test_check_draft_tool(ctx):
    out = build_registry().execute("check_draft", {"channel": "instagram", "content": "100% leakproof!!!"}, ctx)
    cats = {i["category"] for i in out["result"]["issues"]}
    assert {"unsupported_claim", "structure"} <= cats


def test_campaign_tools_need_a_campaign(ctx):
    out = build_registry().execute("get_campaign_brief", {}, ctx)
    assert not out["ok"]


# ------------------------------------------------- real agent loop, fake client
def test_openai_backend_runs_tools_then_validated_submission(sb, replay):
    state = sb.store.create(sb.brief())
    research = replay("research")
    bad = dict(research, approved_claim_ids=["CLM-TRN-030"])  # prohibited claim -> validation error
    client = FakeOpenAIClient([
        fake_response(("get_approved_product_claims", {"product_id": "NS-TRN-20"}),
                      ("get_persona", {"persona_id": "commuter"})),
        fake_response(("read_source_document", {"document_id": "src/retail-partner-note"})),
        fake_response(("submit_research", bad)),
        fake_response(("submit_research", research)),
    ])
    backend = OpenAIBackend(sb.settings, client=client, logger=NullLogger())
    ctx = ToolContext(settings=sb.settings, knowledge=sb.knowledge, trace_id="t", state=state, store=sb.store)
    result = backend.run_task(strategy.build_task(sb.knowledge, state), ctx)
    assert result.submission["summary"] == research["summary"]
    assert [t["tool"] for t in result.tool_calls] == ["get_approved_product_claims", "get_persona",
                                                      "read_source_document"]
    assert result.model_calls == 4 and result.input_tokens == 400
    # The validation error was fed back to the model as a function_call_output.
    fed_back = [i for i in client.requests[3]["input"] if i.get("type") == "function_call_output"]
    assert "not an approved claim" in fed_back[-1]["output"]
    req = client.requests[0]
    assert req["tool_choice"] == "required" and req["store"] is False
    assert any(t["name"] == "submit_research" for t in req["tools"])
    assert "Northstar" in req["instructions"] and "Context gathering" in req["instructions"]


def test_openai_backend_gives_up_after_bounded_retries(sb, replay):
    state = sb.store.create(sb.brief())
    bad = dict(replay("research"), approved_claim_ids=[])
    client = FakeOpenAIClient([fake_response(("submit_research", bad))] * 5)
    backend = OpenAIBackend(sb.settings, client=client, logger=NullLogger())
    ctx = ToolContext(settings=sb.settings, knowledge=sb.knowledge, trace_id="t", state=state, store=sb.store)
    with pytest.raises(TaskFailed, match="still invalid"):
        backend.run_task(strategy.build_task(sb.knowledge, state), ctx)
    assert len(client.requests) == sb.settings.max_submission_retries + 1


def test_openai_backend_enforces_tool_budget(sb, replay):
    from dataclasses import replace
    settings = replace(sb.settings, max_tool_calls=1)
    state = sb.store.create(sb.brief())
    client = FakeOpenAIClient([
        fake_response(("get_persona", {"persona_id": "commuter"}), ("get_persona", {"persona_id": "traveler"})),
        fake_response(("submit_research", replay("research"))),
    ])
    backend = OpenAIBackend(settings, client=client, logger=NullLogger())
    ctx = ToolContext(settings=settings, knowledge=sb.knowledge, trace_id="t", state=state, store=sb.store)
    result = backend.run_task(strategy.build_task(sb.knowledge, state), ctx)
    assert len(result.tool_calls) == 1
    outputs = [i["output"] for i in client.requests[1]["input"] if i.get("type") == "function_call_output"]
    assert "tool_budget_exhausted" in outputs[-1]


def _assert_strict(schema, path="$"):
    """Every object: additionalProperties false and every property required (OpenAI strict mode rules)."""
    if isinstance(schema, dict):
        if schema.get("type") == "object" or "properties" in schema:
            assert schema.get("additionalProperties") is False, path
            assert set(schema.get("required", [])) == set(schema.get("properties", {})), path
        assert not ({"maxLength", "minLength", "minimum", "maximum"} & set(schema)), path
        for key, value in schema.items():
            _assert_strict(value, f"{path}.{key}")
    elif isinstance(schema, list):
        for i, value in enumerate(schema):
            _assert_strict(value, f"{path}[{i}]")


def test_every_schema_sent_to_openai_is_strict_compatible():
    from content_campaign_agent.content import concepts, drafting, outlining, reviewing, revising, strategy
    for tool in build_registry().openai_tools():
        _assert_strict(tool["parameters"], tool["name"])
    for name, schema in [("research", strategy.SUBMIT), ("concepts", concepts.SUBMIT),
                         ("concept_revision", concepts.SUBMIT_REVISION), ("outline", outlining.SUBMIT),
                         ("draft", drafting.SUBMIT), ("review", reviewing.SUBMIT),
                         ("revision", revising.SUBMIT_REVISION), ("route", revising.SUBMIT_ROUTE)]:
        _assert_strict(schema, name)
