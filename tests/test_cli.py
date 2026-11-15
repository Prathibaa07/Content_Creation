"""CLI: non-interactive commands and the interactive concept checkpoint (scripted input)."""

from __future__ import annotations

import builtins
import io
import sys

import pytest

from content_campaign_agent import cli


@pytest.fixture
def run_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("CAMPAIGNS_DIR", str(tmp_path / "campaigns"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    def run(*argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        monkeypatch.setattr(sys, "stdout", buf)
        code = cli.main(list(argv))
        monkeypatch.setattr(sys, "stdout", sys.__stdout__)
        return code, buf.getvalue()
    return run


def _campaign_id(run_cli) -> str:
    return run_cli("list")[1].split()[0]


def test_doctor_passes_offline(run_cli):
    code, out = run_cli("doctor")
    assert code == 0, out
    assert "All checks passed" in out


def test_start_without_key_explains_options(run_cli):
    code, out = run_cli("start", "--brief", "data/campaign-briefs/bottle-launch.json", "--no-interactive")
    assert code == 2 and "--offline-replay" in out


def test_noninteractive_walkthrough(run_cli):
    code, out = run_cli("start", "--brief", "data/campaign-briefs/bottle-launch.json", "--offline-replay",
                        "--no-interactive")
    assert code == 0 and "AWAITING_CONCEPT_SELECTION" in out
    cid = _campaign_id(run_cli)
    assert "Stop Ruining Your Work Bag" in run_cli("concepts", "--campaign", cid, "--show", "3")[1]
    assert run_cli("approve-outline", "--campaign", cid)[0] == 2  # wrong stage
    assert "AWAITING_OUTLINE_APPROVAL" in run_cli("select", "--campaign", cid, "--concepts", "3,5")[1]
    assert "Campaign plan" in run_cli("outline", "--campaign", cid)[1]
    assert "AWAITING_FINAL_REVIEW" in run_cli("approve-outline", "--campaign", cid)[1]
    code, out = run_cli("feedback", "--campaign", cid, "--asset", "social-instagram", "--text", "Less salesy")
    assert code == 0 and "social-instagram v2" in out
    assert run_cli("approve", "--campaign", cid, "--approver", "Alex")[0] == 2  # missing --confirm
    assert run_cli("export", "--campaign", cid)[0] == 2  # not approved yet
    assert run_cli("approve", "--campaign", cid, "--approver", "Alex", "--confirm")[0] == 0
    code, out = run_cli("export", "--campaign", cid)
    assert code == 0 and "manifest.json" in out and "Nothing was published" in out
    assert "campaign_approved" in run_cli("history", "--campaign", cid)[1]
    assert "v2" in run_cli("drafts", "--campaign", cid, "--asset", "social-instagram", "--versions")[1]


def test_interactive_concept_checkpoint(run_cli, monkeypatch):
    run_cli("start", "--brief", "data/campaign-briefs/bottle-launch.json", "--offline-replay", "--no-interactive")
    cid = _campaign_id(run_cli)
    answers = iter(["show 3", "bogus", "3,5", "q"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    code, out = run_cli("resume", "--campaign", cid, "--by", "Alex")
    assert code == 0
    assert "Concept #3: Stop Ruining Your Work Bag" in out
    assert "Saved your selection" in out and "Checkpoint 2 of 3" in out
    assert "Resume any time" in out
    _, status = run_cli("status", "--campaign", cid)
    assert "AWAITING_OUTLINE_APPROVAL" in status


def test_unknown_campaign(run_cli):
    code, out = run_cli("status", "--campaign", "does-not-exist-123")
    assert code == 2 and "No campaign" in out
