"""The evaluation suite itself: all 17 cases are defined and the deterministic ones pass offline."""

from __future__ import annotations

import json

import pytest

from content_campaign_agent.evaluation import DETERMINISTIC, LLM, run_deterministic


def test_case_file_lists_all_17_cases(base_settings):
    cases = json.loads((base_settings.project_root / "evals" / "test-cases.json").read_text())["cases"]
    assert [c["id"] for c in cases] == [f"T{n:02d}" for n in range(1, 18)]
    for c in cases:
        assert c["id"] in DETERMINISTIC
        if c["method"] == "both":
            assert c["id"] in LLM


@pytest.mark.parametrize("case_id", sorted(DETERMINISTIC))
def test_deterministic_eval_passes(base_settings, case_id):
    (result,) = run_deterministic(base_settings, {case_id})
    assert result.passed, "\n".join(result.details)


def test_llm_evals_require_api_key(base_settings):
    from dataclasses import replace

    from content_campaign_agent.config import MissingCredentialsError
    from content_campaign_agent.evaluation import run_llm
    with pytest.raises(MissingCredentialsError):
        run_llm(replace(base_settings, openai_api_key=None))
