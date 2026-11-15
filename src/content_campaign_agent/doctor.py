"""`python run.py doctor` — offline diagnostics. Needs no API key and makes no network calls."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from .config import Settings
from .knowledge import Knowledge
from .models import CampaignBrief
from .storage import CampaignStore
from .tools.registry import ToolContext, build_registry
from .workflows.transitions import validate_configuration

REQUIRED_AGENT_FILES = ["system-prompt.md", "scope.md"] + [f"workflows/{n}.md" for n in (
    "campaign-planning", "context-gathering", "concept-generation", "concept-selection", "outlining",
    "content-drafting", "editorial-review", "revision", "final-approval")]


def run_doctor(settings: Settings) -> int:
    failures = 0

    def check(label: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        failures += 0 if ok else 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))

    print("Northstar content campaign agent — doctor\n")
    print("Files")
    for rel in REQUIRED_AGENT_FILES:
        check(f"agent/{rel}", (settings.agent_dir / rel).exists())
    for path in (settings.catalog_path, settings.style_rules_path, settings.channels_path):
        try:
            json.loads(path.read_text(encoding="utf-8"))
            check(str(path.relative_to(settings.project_root)), True)
        except (OSError, ValueError) as exc:
            check(str(path.relative_to(settings.project_root)), False, str(exc))

    print("\nKnowledge base")
    knowledge = Knowledge(settings)
    problems = knowledge.validate()
    check("product catalog, claims register, personas, brand docs, channels are consistent", not problems,
          "; ".join(problems[:5]))
    check(f"brand documents load ({len(knowledge.docs.list(doc_type='brand'))})",
          len(knowledge.docs.list(doc_type="brand")) >= 4)
    check(f"personas load ({', '.join(knowledge.personas)})", len(knowledge.personas) >= 3)
    check(f"products load ({len(knowledge.products)}), claims ({len(knowledge.claims)})", len(knowledge.claims) > 10)
    check(f"source documents indexed ({len(knowledge.docs.list(prefix='src/'))})",
          len(knowledge.docs.list(prefix="src/")) >= 1)
    flagged = [d.doc_id for d in knowledge.docs.list() if d.injection_signals]
    print(f"  [INFO] documents flagged for instruction-like text: {', '.join(flagged) or 'none'}")

    print("\nCampaign briefs")
    for path in sorted(settings.briefs_dir.glob("*.json")):
        try:
            brief = CampaignBrief.model_validate_json(path.read_text(encoding="utf-8"))
            bad = [p for p in brief.product_ids if p not in knowledge.products]
            bad += [p for p in brief.persona_ids if p not in knowledge.personas]
            bad += [d.channel for d in brief.deliverables if d.channel not in knowledge.channels]
            check(path.name, not bad, f"unknown: {bad}" if bad else "")
        except ValueError as exc:
            check(path.name, False, str(exc).splitlines()[0])

    print("\nTools (read-only)")
    registry = build_registry()
    ctx = ToolContext(settings=settings, knowledge=knowledge, trace_id="doctor")
    for name, args in [("get_brand_guidelines", {}), ("get_persona", {"persona_id": "commuter"}),
                       ("get_product_details", {"product_id": "NS-TRN-20"}),
                       ("get_approved_product_claims", {"product_id": "NS-TRN-20"}),
                       ("search_source_documents", {"query": "leak test", "limit": 3}),
                       ("get_previous_content", {"channel": "email"})]:
        out = registry.execute(name, args, ctx)
        check(f"{name}", bool(out.get("ok")), "" if out.get("ok") else str(out.get("error")))

    print("\nWorkflow & storage")
    problems = validate_configuration()
    check("state transitions configured (human gates on all three checkpoints)", not problems, "; ".join(problems))
    with tempfile.TemporaryDirectory() as tmp:
        store = CampaignStore(Path(tmp))
        brief = CampaignBrief.model_validate_json((settings.briefs_dir / "bottle-launch.json").read_text())
        state = store.create(brief)
        reloaded = store.load(state.campaign_id)
        check("campaign storage: create → save → reload", reloaded.campaign_id == state.campaign_id)
    replay = sorted(p.name for p in settings.replay_dir.glob("*.json")) if settings.replay_dir.exists() else []
    check(f"offline replay recordings present ({len(replay)})", len(replay) >= 8)

    print("\nModel access")
    if settings.openai_api_key:
        print(f"  [INFO] OPENAI_API_KEY is set; model = {settings.openai_model} (not called by doctor)")
    else:
        print("  [INFO] OPENAI_API_KEY not set — the real agent needs it. Offline: start --offline-replay")
    print(f"\n{'All checks passed.' if failures == 0 else f'{failures} check(s) failed.'}")
    return 0 if failures == 0 else 1
