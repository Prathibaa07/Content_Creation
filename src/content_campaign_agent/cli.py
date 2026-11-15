"""Command-line interface.

Interactive (the main experience):

    python run.py start  --brief data/campaign-briefs/bottle-launch.json
    python run.py resume --campaign <campaign-id>

Non-interactive (scripts, tests, or when you prefer one command per decision):

    python run.py select --campaign <id> --concepts 3,5
    python run.py approve-outline --campaign <id>
    python run.py feedback --campaign <id> --asset social-instagram --text "Less salesy"
    python run.py approve --campaign <id> --approver "Alex" --confirm
    python run.py export --campaign <id>

Every decision command records a human decision in state.json and then (unless
--no-advance) runs the automated stages up to the next human checkpoint.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
from pathlib import Path

from .agent import make_backend
from .config import MissingCredentialsError, Settings
from .content import concepts as concepts_mod
from .content import outlining
from .export import export_campaign
from .knowledge import Knowledge
from .logging_utils import JsonlLogger
from .models import CampaignBrief, CampaignState, Deliverable, Stage
from .storage import CampaignStore, StorageError
from .workflows import approvals
from .workflows.orchestrator import CampaignPaused, Orchestrator
from .workflows.transitions import HUMAN_CHECKPOINTS, WorkflowError

NEXT_STEPS = {
    Stage.AWAITING_CONCEPT_SELECTION: "Choose concepts:  python run.py select --campaign {id} --concepts 3,5\n"
                                      "  (or: concepts --show N · change-concept · reject-concepts · new-concepts)",
    Stage.AWAITING_OUTLINE_APPROVAL: "Review the outline:  python run.py outline --campaign {id}\n"
                                     "  then: approve-outline  or  outline-feedback --feedback \"...\"",
    Stage.AWAITING_FINAL_REVIEW: "Review drafts:  python run.py drafts --campaign {id}  ·  review --campaign {id}\n"
                                 "  then: feedback · approve-asset · reject-asset · approve --approver NAME --confirm",
    Stage.APPROVED: "Export:  python run.py export --campaign {id}",
    Stage.EXPORTED: "Done. Files are in campaigns/{id}/approved/",
}


# ------------------------------------------------------------------ helpers
class Ctx:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.settings = Settings.from_env()
        self.store = CampaignStore(self.settings.campaigns_dir)
        self.knowledge = Knowledge(self.settings)
        self.logger = JsonlLogger(self.settings.logs_dir)

    def orchestrator(self, state: CampaignState) -> Orchestrator:
        backend = make_backend(self.settings, offline_replay=state.offline_replay, logger=self.logger)
        return Orchestrator(self.settings, self.store, backend, knowledge=self.knowledge, logger=self.logger,
                            echo=print)

    def load(self) -> CampaignState:
        return self.store.load(self.args.campaign)

    @property
    def actor(self) -> str:
        return (getattr(self.args, "by", None) or os.environ.get("CAMPAIGN_REVIEWER") or getpass.getuser()
                or "user")


def hr(title: str = "") -> None:
    print("\n" + ("─" * 4 + f" {title} " if title else "") + "─" * max(4, 72 - len(title) - 6))


def print_status(state: CampaignState) -> None:
    hr(f"Campaign {state.campaign_id}")
    mode = "OFFLINE REPLAY (recorded sample outputs, no model calls)" if state.offline_replay else "OpenAI agent"
    print(f"Name:   {state.campaign_name}\nStage:  {state.stage.value}\nMode:   {mode}")
    if state.selected_concept_ids:
        print("Selected concepts: " + "; ".join(f"{c.concept_id} {c.title}" for c in state.selected_concepts))
    if state.approved_outline_version:
        print(f"Approved outline: v{state.approved_outline_version}")
    if state.assets:
        print("Assets:")
        for aid, a in state.assets.items():
            review = state.latest_asset_review(aid)
            counts = ""
            if review and review.version == a.current_version:
                sev = [i.severity for i in review.issues]
                counts = f"  issues: {sev.count('critical')} critical, {sev.count('major')} major, {sev.count('minor')} minor"
            approved = f" (approved v{a.approved_version})" if a.approved_version else ""
            print(f"  - {aid:<22} {a.channel:<12} v{a.current_version or '-'}  {a.status}{approved}{counts}")
    u = state.usage
    print(f"Usage:  {u.model_calls} model calls, {u.tool_calls} tool calls, {u.input_tokens:,} in / "
          f"{u.output_tokens:,} out tokens")
    if state.last_error:
        print(f"\n⚠ Last error: {state.last_error}\n  Fix the cause, then: python run.py resume --campaign "
              f"{state.campaign_id}")
    nxt = NEXT_STEPS.get(state.stage)
    if nxt:
        print("\nNext: " + nxt.format(id=state.campaign_id))


def advance(ctx: Ctx, state: CampaignState) -> CampaignState | None:
    try:
        return ctx.orchestrator(state).advance(state.campaign_id)
    except MissingCredentialsError as exc:
        print(f"\n{exc}")
    except CampaignPaused as exc:
        print(f"\n⚠ The campaign paused: {exc}\nState is saved. Fix the cause and run: python run.py resume "
              f"--campaign {state.campaign_id}")
    return None


def show_asset(ctx: Ctx, state: CampaignState, asset_id: str) -> None:
    asset = state.assets.get(asset_id)
    if asset is None or asset.current_version is None:
        print(f"No draft for {asset_id!r}. Assets: {', '.join(state.assets)}")
        return
    v = asset.version()
    assert v is not None
    hr(f"{asset_id} v{v.version} ({asset.channel}) — {asset.status}")
    print(ctx.store.read_text(state.campaign_id, v.file))
    review = state.latest_asset_review(asset_id)
    if review and review.version == v.version:
        hr("editorial review")
        print(review.overall_assessment or "(no assessment)")
        for i in review.issues:
            print(f"  [{i.severity}/{i.source}] {i.category}: {i.description}"
                  + (f"\n      fix: {i.proposed_fix}" if i.proposed_fix else ""))
    if v.change_summary:
        print(f"\nChange summary (v{v.parent_version} → v{v.version}): {v.change_summary}")


def show_versions(state: CampaignState, asset_id: str) -> None:
    asset = state.assets.get(asset_id)
    if asset is None:
        print(f"Unknown asset {asset_id}")
        return
    for v in asset.versions:
        mark = " ← current" if v.version == asset.current_version else ""
        mark += " ✓ approved" if v.version == asset.approved_version else ""
        print(f"  v{v.version:<3} {v.origin:<15} {v.created_at}  {v.word_count:>4} words  {v.file}{mark}")
        if v.change_summary:
            print(f"        {v.change_summary}")


# ------------------------------------------------------ interactive checkpoints
def parse_concept_command(text: str) -> tuple[str, dict[str, str]]:
    """Parse what the user typed at the concept checkpoint. Pure function (tested)."""
    t = text.strip()
    low = t.lower()
    if low in {"q", "quit", "exit", "save"}:
        return "quit", {}
    if low in {"list", "l", ""}:
        return "list", {}
    if low in {"all", "show all"}:
        return "show_all", {}
    if m := re.match(r"^(?:show|s|view)\s+#?(\d+)$", low):
        return "show", {"number": m.group(1)}
    if m := re.match(r"^(?:change|modify|edit)\s+#?(\d+)\s*[:\-]\s*(.+)$", t, re.I | re.S):
        return "change", {"number": m.group(1), "change": m.group(2).strip()}
    if m := re.match(r"^reject\s+all\s*[:\-]?\s*(.*)$", t, re.I | re.S):
        return "reject_all", {"reason": m.group(1).strip()}
    if m := re.match(r"^reject\s+([\d,\s#]+?)\s*[:\-]\s*(.+)$", t, re.I | re.S):
        return "reject", {"numbers": m.group(1), "reason": m.group(2).strip()}
    if m := re.match(r"^(?:new|regenerate|more)(?:\s*[:\-]\s*(.*))?$", t, re.I | re.S):
        return "new", {"direction": (m.group(1) or "").strip()}
    if re.fullmatch(r"[#\d,\s]+", t):
        return "select", {"numbers": t}
    return "unknown", {}


CONCEPT_HELP = """Which concepts would you like to develop?
  3,5                 select one or more concepts (up to 4 compatible ones)
  show 3 | all        see full details
  change 3: <text>    ask for changes to one concept
  reject 2,7: <why>   reject specific concepts (they won't come back)
  reject all: <why>   reject this set and get 10 new concepts
  new: <direction>    get 10 new concepts with extra direction
  q                   save and quit (resume later)"""


def concept_checkpoint(ctx: Ctx, state: CampaignState) -> str:
    batch = state.active_batch
    assert batch is not None
    hr("Checkpoint 1 of 3: choose a creative direction")
    print(concepts_mod.render_list(batch, set(state.rejected_concept_ids)))
    print("\n" + CONCEPT_HELP)
    while True:
        action, data = parse_concept_command(input("\n> "))
        try:
            if action == "quit":
                return "quit"
            if action == "list":
                print(concepts_mod.render_list(batch, set(state.rejected_concept_ids)))
            elif action == "show_all":
                for c in batch.concepts:
                    print("\n" + concepts_mod.render_detail(c))
            elif action == "show":
                (cid,) = approvals.resolve_concepts(state, [data["number"]])
                print("\n" + concepts_mod.render_detail(state.concept(cid)))  # type: ignore[arg-type]
            elif action == "select":
                d = approvals.select_concepts(ctx.store, state, approvals.parse_numbers(data["numbers"]),
                                              actor_name=ctx.actor)
                print(f"Saved your selection ({d.decision_id}): {', '.join(d.details['concept_ids'])}")
                return "continue"
            elif action == "change":
                approvals.request_concept_change(ctx.store, state, data["number"], data["change"],
                                                 actor_name=ctx.actor)
                return "continue"
            elif action == "reject":
                approvals.reject_concepts(ctx.store, state, approvals.parse_numbers(data["numbers"]),
                                          reason=data["reason"], actor_name=ctx.actor, regenerate=False)
                print("Rejected. Pick from the remaining concepts, or type 'new' for a fresh set.")
                print(concepts_mod.render_list(batch, set(state.rejected_concept_ids)))
            elif action == "reject_all":
                reason = data["reason"] or input("Why? (helps the next set) > ")
                approvals.reject_concepts(ctx.store, state, reason=reason, actor_name=ctx.actor, regenerate=True)
                return "continue"
            elif action == "new":
                approvals.request_new_concepts(ctx.store, state, direction=data["direction"], actor_name=ctx.actor)
                return "continue"
            else:
                print(CONCEPT_HELP)
        except WorkflowError as exc:
            print(f"✗ {exc}")


OUTLINE_HELP = """Outline options:
  approve                          approve and start drafting
  feedback: <text>                 request changes to the outline
  add <asset-id> <channel>[: why]  add an asset (channels: {channels})
  remove <asset-id>[: why]         remove an asset
  concepts                         go back to concept selection
  q                                save and quit"""


def outline_checkpoint(ctx: Ctx, state: CampaignState) -> str:
    outline = state.latest_outline
    assert outline is not None
    hr("Checkpoint 2 of 3: approve the campaign outline")
    print(outlining.render(outline, state))
    channels = ", ".join(ctx.knowledge.channels)
    print(OUTLINE_HELP.format(channels=channels))
    while True:
        t = input("\n> ").strip()
        low = t.lower()
        try:
            if low in {"q", "quit"}:
                return "quit"
            if low in {"approve", "a", "yes"}:
                approvals.approve_outline(ctx.store, state, actor_name=ctx.actor)
                print("Outline approved. Drafting…")
                return "continue"
            if m := re.match(r"^feedback\s*[:\-]\s*(.+)$", t, re.I | re.S):
                approvals.outline_feedback(ctx.store, state, m.group(1), actor_name=ctx.actor)
                return "continue"
            if m := re.match(r"^add\s+([a-z0-9-]+)\s+([a-z_]+)\s*(?::\s*(.*))?$", t, re.I | re.S):
                approvals.outline_feedback(ctx.store, state, m.group(3) or "", actor_name=ctx.actor,
                                           add=[Deliverable(asset_id=m.group(1), channel=m.group(2))],
                                           valid_channels=set(ctx.knowledge.channels))
                return "continue"
            if m := re.match(r"^remove\s+([a-z0-9-]+)\s*(?::\s*(.*))?$", t, re.I | re.S):
                approvals.outline_feedback(ctx.store, state, m.group(2) or "", actor_name=ctx.actor,
                                           remove=[m.group(1)])
                return "continue"
            if low == "concepts":
                approvals.return_to_stage(ctx.store, state, "concepts", actor_name=ctx.actor)
                return "continue"
            print(OUTLINE_HELP.format(channels=channels))
        except (WorkflowError, ValueError) as exc:
            print(f"✗ {exc}")


FINAL_HELP = """Final review options:
  show <asset>                       read an asset and its review
  versions <asset>                   version history for an asset
  review                             full editorial review
  feedback <asset>[,<asset>]: <text> revise specific assets
  feedback: <text>                   let the agent decide which assets the feedback affects
  approve <asset>                    approve one asset (later feedback on others won't touch it)
  reject <asset>: <why>              exclude an asset from the campaign
  approve all                        FINAL approval of the whole campaign
  outline | concepts                 go back to an earlier stage
  q                                  save and quit"""


def final_checkpoint(ctx: Ctx, state: CampaignState) -> str:
    hr("Checkpoint 3 of 3: final editorial review")
    print_status(state)
    review = state.latest_review
    if review and review.summary:
        print(f"\nReviewer summary: {review.summary}")
    print("\n" + FINAL_HELP)
    while True:
        t = input("\n> ").strip()
        low = t.lower()
        try:
            if low in {"q", "quit"}:
                return "quit"
            if m := re.match(r"^show\s+(\S+)$", low):
                show_asset(ctx, state, m.group(1))
            elif m := re.match(r"^versions\s+(\S+)$", low):
                show_versions(state, m.group(1))
            elif low == "review":
                if review:
                    print(ctx.store.read_text(state.campaign_id, review.file))
            elif m := re.match(r"^feedback\s*([a-z0-9,\s-]*?)\s*:\s*(.+)$", t, re.I | re.S):
                ids = [a for a in re.split(r"[,\s]+", m.group(1).strip()) if a]
                fb = approvals.submit_feedback(ctx.store, state, m.group(2), actor_name=ctx.actor, asset_ids=ids)
                print(f"Saved feedback {fb.feedback_id}.")
                return "continue"
            elif low == "approve all":
                return final_approval_prompt(ctx, state)
            elif m := re.match(r"^approve\s+(\S+)$", low):
                approvals.approve_asset(ctx.store, state, m.group(1), actor_name=ctx.actor)
                print(f"Approved {m.group(1)} at v{state.assets[m.group(1)].approved_version}.")
            elif m := re.match(r"^reject\s+(\S+?)\s*:\s*(.+)$", t, re.I | re.S):
                approvals.reject_asset(ctx.store, state, m.group(1), reason=m.group(2), actor_name=ctx.actor)
                print(f"Rejected {m.group(1)} (excluded from export; give feedback on it to redraft).")
            elif low in {"outline", "concepts"}:
                approvals.return_to_stage(ctx.store, state, low, actor_name=ctx.actor)
                return "continue"
            else:
                print(FINAL_HELP)
        except WorkflowError as exc:
            print(f"✗ {exc}")


def final_approval_prompt(ctx: Ctx, state: CampaignState) -> str:
    print("\nFinal approval marks these exact versions as approved for export. It does NOT publish anything.")
    for aid, a in state.assets.items():
        print(f"  {aid:<22} {'EXCLUDED (rejected)' if a.status == 'rejected' else f'v{a.current_version}'}")
    name = input("Type your name to approve (blank to cancel) > ").strip()
    if not name:
        print("Cancelled.")
        return "stay"
    try:
        approvals.approve_campaign(ctx.store, state, actor_name=name)
    except approvals.ApprovalBlocked as exc:
        print(f"\n{exc}")
        if input("Type ACKNOWLEDGE if a human has verified these items and you still approve > ").strip() != "ACKNOWLEDGE":
            print("Not approved.")
            return "stay"
        approvals.approve_campaign(ctx.store, state, actor_name=name, acknowledge_issues=True)
    print(f"✓ Campaign approved by {name}.")
    return "continue"


def interactive_loop(ctx: Ctx, campaign_id: str) -> int:
    while True:
        state = ctx.store.load(campaign_id)
        if state.stage not in HUMAN_CHECKPOINTS and state.stage not in (Stage.APPROVED, Stage.EXPORTED):
            result = advance(ctx, state)
            if result is None:
                return 1
            state = result
        if state.stage == Stage.AWAITING_CONCEPT_SELECTION:
            outcome = concept_checkpoint(ctx, state)
        elif state.stage == Stage.AWAITING_OUTLINE_APPROVAL:
            outcome = outline_checkpoint(ctx, state)
        elif state.stage == Stage.AWAITING_FINAL_REVIEW:
            outcome = final_checkpoint(ctx, state)
            if outcome == "stay":
                continue
        elif state.stage == Stage.APPROVED:
            if input("\nExport the approved assets now? [Y/n] > ").strip().lower() in {"", "y", "yes"}:
                record = export_campaign(ctx.store, state)
                print(f"Exported {len(record.files)} files to campaigns/{campaign_id}/approved/"
                      + (f" and {record.zip_path}" if record.zip_path else ""))
            print_status(ctx.store.load(campaign_id))
            return 0
        else:
            print_status(state)
            return 0
        if outcome == "quit":
            print(f"\nSaved. Resume any time with:  python run.py resume --campaign {campaign_id}")
            return 0


def interactive_allowed(args: argparse.Namespace) -> bool:
    return not getattr(args, "no_interactive", False) and sys.stdin.isatty()


# ------------------------------------------------------------------ commands
def cmd_start(ctx: Ctx) -> int:
    path = Path(ctx.args.brief)
    if not path.is_absolute():
        path = (Path.cwd() / path) if (Path.cwd() / path).exists() else ctx.settings.project_root / path
    try:
        brief = CampaignBrief.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"Brief not found: {ctx.args.brief}")
        return 2
    except ValueError as exc:
        print(f"Invalid brief {path.name}:\n{exc}")
        return 2
    if ctx.args.name:
        brief.campaign_name = ctx.args.name
    if not ctx.args.offline_replay and not ctx.settings.openai_api_key:
        print("OPENAI_API_KEY is not set. Add it to .env, or try the workflow offline with --offline-replay.")
        return 2
    state = ctx.store.create(brief, offline_replay=ctx.args.offline_replay)
    print(f"Created campaign {state.campaign_id}\n  folder: {ctx.store.campaign_dir(state.campaign_id)}")
    if state.offline_replay:
        print("  mode:   OFFLINE REPLAY — recorded sample outputs, no model calls. Your decisions are real and saved.")
    if interactive_allowed(ctx.args):
        return interactive_loop(ctx, state.campaign_id)
    result = advance(ctx, state)
    print_status(result or ctx.store.load(state.campaign_id))
    return 0 if result else 1


def cmd_resume(ctx: Ctx) -> int:
    state = ctx.load()
    print(f"Resuming {state.campaign_id} at {state.stage.value}")
    if interactive_allowed(ctx.args):
        return interactive_loop(ctx, state.campaign_id)
    result = advance(ctx, state)
    print_status(result or ctx.load())
    return 0 if result else 1


def cmd_list(ctx: Ctx) -> int:
    states = ctx.store.list()
    if not states:
        print("No campaigns yet. Start one: python run.py start --brief data/campaign-briefs/bottle-launch.json")
        return 0
    for s in states:
        print(f"{s.campaign_id:<48} {s.stage.value:<28} {s.updated_at}  {'(replay)' if s.offline_replay else ''}")
    return 0


def cmd_status(ctx: Ctx) -> int:
    print_status(ctx.load())
    return 0


def cmd_concepts(ctx: Ctx) -> int:
    state = ctx.load()
    batches = state.concept_batches
    if not batches:
        print("No concepts yet.")
        return 1
    batch = next((b for b in batches if b.batch_number == ctx.args.batch), None) if ctx.args.batch else (
        state.active_batch or batches[-1])
    if batch is None:
        print(f"No batch {ctx.args.batch}.")
        return 1
    if ctx.args.show:
        concept = next((c for c in batch.concepts if c.number == ctx.args.show), None)
        print(concepts_mod.render_detail(concept) if concept else f"No concept #{ctx.args.show}")
    elif ctx.args.full:
        for c in batch.concepts:
            print(concepts_mod.render_detail(c) + "\n")
    else:
        print(concepts_mod.render_list(batch, set(state.rejected_concept_ids)))
        print(f"\nBatch status: {batch.status}. Other batches: "
              f"{', '.join(f'{b.batch_number} ({b.status})' for b in batches if b is not batch) or 'none'}")
    return 0


def _decide_then_advance(ctx: Ctx, fn) -> int:
    state = ctx.load()
    try:
        out = fn(state)
    except approvals.ApprovalBlocked as exc:
        print(f"✗ {exc}")
        return 3
    except (WorkflowError, ValueError) as exc:
        print(f"✗ {exc}")
        return 2
    if out:
        print(out)
    if getattr(ctx.args, "no_advance", False):
        print_status(ctx.load())
        return 0
    result = advance(ctx, ctx.load())
    print_status(result or ctx.load())
    return 0 if result else 1


def cmd_select(ctx: Ctx) -> int:
    def fn(state):
        d = approvals.select_concepts(ctx.store, state, approvals.parse_numbers(ctx.args.concepts),
                                      actor_name=ctx.actor, note=ctx.args.note or "")
        return f"Selected {', '.join(d.details['concept_ids'])} (decision {d.decision_id})"
    return _decide_then_advance(ctx, fn)


def cmd_reject_concepts(ctx: Ctx) -> int:
    def fn(state):
        refs = approvals.parse_numbers(ctx.args.concepts) if ctx.args.concepts else []
        d = approvals.reject_concepts(ctx.store, state, refs, reason=ctx.args.reason, actor_name=ctx.actor,
                                      regenerate=not ctx.args.no_regenerate, direction=ctx.args.direction or "")
        return f"Rejected {', '.join(d.details['concept_ids'])} (decision {d.decision_id})"
    return _decide_then_advance(ctx, fn)


def cmd_new_concepts(ctx: Ctx) -> int:
    return _decide_then_advance(ctx, lambda s: approvals.request_new_concepts(
        ctx.store, s, direction=ctx.args.direction or "", actor_name=ctx.actor) and "Requested 10 new concepts.")


def cmd_change_concept(ctx: Ctx) -> int:
    return _decide_then_advance(ctx, lambda s: approvals.request_concept_change(
        ctx.store, s, ctx.args.concept, ctx.args.change, actor_name=ctx.actor) and "Change requested.")


def cmd_outline(ctx: Ctx) -> int:
    state = ctx.load()
    outline = state.latest_outline
    if outline is None:
        print("No outline yet.")
        return 1
    if ctx.args.version:
        outline = next((o for o in state.outlines if o.version == ctx.args.version), None)
        if outline is None:
            print("No such outline version.")
            return 1
    print(outlining.render(outline, state))
    return 0


def cmd_approve_outline(ctx: Ctx) -> int:
    return _decide_then_advance(ctx, lambda s: approvals.approve_outline(
        ctx.store, s, actor_name=ctx.actor, note=ctx.args.note or "") and "Outline approved.")


def cmd_outline_feedback(ctx: Ctx) -> int:
    def fn(state):
        add = []
        for spec in ctx.args.add or []:
            asset_id, _, channel = spec.partition(":")
            add.append(Deliverable(asset_id=asset_id, channel=channel))
        approvals.outline_feedback(ctx.store, state, ctx.args.feedback or "", actor_name=ctx.actor, add=add,
                                   remove=ctx.args.remove or [], valid_channels=set(ctx.knowledge.channels))
        return "Outline feedback saved."
    return _decide_then_advance(ctx, fn)


def cmd_drafts(ctx: Ctx) -> int:
    state = ctx.load()
    if ctx.args.asset:
        if ctx.args.versions:
            show_versions(state, ctx.args.asset)
        else:
            show_asset(ctx, state, ctx.args.asset)
        return 0
    if not state.assets:
        print("No drafts yet.")
        return 1
    for aid in state.assets:
        show_asset(ctx, state, aid)
    return 0


def cmd_review(ctx: Ctx) -> int:
    state = ctx.load()
    if not state.reviews:
        print("No editorial reviews yet.")
        return 1
    print(ctx.store.read_text(state.campaign_id, state.reviews[-1].file))
    return 0


def cmd_feedback(ctx: Ctx) -> int:
    def fn(state):
        fb = approvals.submit_feedback(ctx.store, state, ctx.args.text, actor_name=ctx.actor,
                                       asset_ids=ctx.args.asset or [])
        return f"Saved feedback {fb.feedback_id} for {', '.join(fb.target_asset_ids) or '(agent will route)'}"
    return _decide_then_advance(ctx, fn)


def cmd_approve_asset(ctx: Ctx) -> int:
    ctx.args.no_advance = True
    return _decide_then_advance(ctx, lambda s: approvals.approve_asset(
        ctx.store, s, ctx.args.asset, actor_name=ctx.actor) and f"Approved {ctx.args.asset}.")


def cmd_reject_asset(ctx: Ctx) -> int:
    ctx.args.no_advance = True
    return _decide_then_advance(ctx, lambda s: approvals.reject_asset(
        ctx.store, s, ctx.args.asset, reason=ctx.args.reason, actor_name=ctx.actor) and f"Rejected {ctx.args.asset}.")


def cmd_approve(ctx: Ctx) -> int:
    if not ctx.args.confirm:
        print("Final approval is an explicit human action. Re-run with --confirm (and --approver \"Your Name\").")
        return 2
    ctx.args.no_advance = True
    return _decide_then_advance(ctx, lambda s: approvals.approve_campaign(
        ctx.store, s, actor_name=ctx.args.approver, acknowledge_issues=ctx.args.acknowledge_issues,
        note=ctx.args.note or "") and f"✓ Campaign approved by {ctx.args.approver}.")


def cmd_return_to(ctx: Ctx) -> int:
    ctx.args.no_advance = True
    return _decide_then_advance(ctx, lambda s: approvals.return_to_stage(
        ctx.store, s, ctx.args.stage, actor_name=ctx.actor, reason=ctx.args.reason or "") and "Returned.")


def cmd_reopen(ctx: Ctx) -> int:
    ctx.args.no_advance = True
    return _decide_then_advance(ctx, lambda s: approvals.reopen_campaign(
        ctx.store, s, actor_name=ctx.actor, reason=ctx.args.reason) and "Reopened for changes.")


def cmd_cancel_pending(ctx: Ctx) -> int:
    ctx.args.no_advance = True
    return _decide_then_advance(ctx, lambda s: approvals.cancel_pending(
        ctx.store, s, actor_name=ctx.actor, reason=ctx.args.reason or "") and "Pending work cancelled.")


def cmd_export(ctx: Ctx) -> int:
    state = ctx.load()
    try:
        record = export_campaign(ctx.store, state, make_zip=not ctx.args.no_zip)
    except WorkflowError as exc:
        print(f"✗ {exc}")
        return 2
    folder = ctx.store.campaign_dir(state.campaign_id) / record.folder
    print(f"Exported to {folder}:")
    for name in record.files:
        print(f"  - {name}")
    if record.zip_path:
        print(f"  - {Path(record.zip_path).name}")
    print("Nothing was published, posted, sent or scheduled.")
    return 0


def cmd_history(ctx: Ctx) -> int:
    state = ctx.load()
    hr("Original request")
    print(state.brief.request)
    hr("Stage history")
    for e in state.history:
        print(f"  {e.at}  {(e.from_stage.value if e.from_stage else '-'):<28} → {e.to_stage.value:<28} {e.reason}")
    hr("Human decisions")
    for d in state.decisions:
        details = json.dumps({k: v for k, v in d.details.items() if v not in ("", [], None)})[:160]
        print(f"  {d.decision_id} {d.created_at} {d.actor_name}: {d.decision_type}  {details}")
    if state.feedback:
        hr("Feedback")
        for f in state.feedback:
            print(f"  {f.feedback_id} [{f.status}] → {f.target_asset_ids} ({f.routed_by}): {f.text}")
            for aid, v in f.resulting_versions.items():
                print(f"      produced {aid} v{v}")
    if state.final_approval.approved:
        hr("Final approval")
        print(f"  {state.final_approval.approver} at {state.final_approval.approved_at}: "
              f"{state.final_approval.approved_versions}")
    for e in state.exports:
        print(f"  export {e.export_id} at {e.created_at}: {len(e.files)} files")
    return 0


def cmd_doctor(ctx: Ctx) -> int:
    from .doctor import run_doctor

    return run_doctor(ctx.settings)


def cmd_eval(ctx: Ctx) -> int:
    from .evaluation import main as eval_main

    return eval_main(llm=ctx.args.llm, only=ctx.args.only)


def cmd_build_skill(ctx: Ctx) -> int:
    from .skill_builder import build_skill

    path = build_skill(ctx.settings)
    print(f"Built {path}")
    return 0


def cmd_drive_search(ctx: Ctx) -> int:
    from .integrations.google_drive import DriveError, GoogleDriveReader

    try:
        reader = GoogleDriveReader(ctx.settings.google_access_token or "", ctx.settings.google_drive_folder_id or "")
        for r in reader.search(ctx.args.query, ctx.args.limit):
            print(f"{r['document_id']:<40} {r['title']}  ({r['mime_type']})")
    except DriveError as exc:
        print(f"✗ {exc}")
        return 2
    return 0


def cmd_push_to_docs(ctx: Ctx) -> int:
    from .integrations.google_docs import DocsError, GoogleDocsWriter, push_approved_assets

    state = ctx.load()
    try:
        writer = GoogleDocsWriter(ctx.settings.google_access_token or "")
        for doc in push_approved_assets(ctx.store, state, writer, confirm=ctx.args.confirm):
            print(f"{doc['asset_id']}: {doc['url']} (private; not shared, not published)")
    except DocsError as exc:
        print(f"✗ {exc}")
        return 2
    return 0


# ------------------------------------------------------------------ parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="run.py", description="AI Content Campaign Agent (Northstar Supply, fictional)")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, func, help_text: str, campaign: bool = True) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_text, description=help_text)
        sp.set_defaults(func=func)
        if campaign:
            sp.add_argument("--campaign", required=True, help="campaign ID (see: python run.py list)")
        return sp

    sp = add("start", cmd_start, "Start a campaign from a brief and run to the first human checkpoint.", campaign=False)
    sp.add_argument("--brief", required=True)
    sp.add_argument("--name", help="override the campaign name")
    sp.add_argument("--offline-replay", action="store_true",
                    help="use recorded sample outputs instead of the OpenAI API (no key needed)")
    sp.add_argument("--no-interactive", action="store_true", help="run to the next checkpoint and exit")
    sp.add_argument("--by", help="your name for the decision log")
    sp = add("resume", cmd_resume, "Load a saved campaign and continue from its current stage.")
    sp.add_argument("--no-interactive", action="store_true")
    sp.add_argument("--by")
    add("list", cmd_list, "List campaigns.", campaign=False)
    add("status", cmd_status, "Show a campaign's stage, assets, issues and next step.")
    sp = add("concepts", cmd_concepts, "View concepts (list, one in full, or all in full).")
    sp.add_argument("--show", type=int, metavar="N")
    sp.add_argument("--full", action="store_true")
    sp.add_argument("--batch", type=int)

    def decision(name, func, help_text):
        sp = add(name, func, help_text)
        sp.add_argument("--by", help="your name for the decision log")
        sp.add_argument("--no-advance", action="store_true", help="record the decision only; don't run the agent")
        return sp

    sp = decision("select", cmd_select, "Checkpoint 1: select concepts by number, e.g. --concepts 3,5")
    sp.add_argument("--concepts", required=True)
    sp.add_argument("--note")
    sp = decision("reject-concepts", cmd_reject_concepts, "Reject specific concepts (or the whole set) and regenerate.")
    sp.add_argument("--concepts", help="numbers to reject; omit to reject the whole set")
    sp.add_argument("--reason", required=True)
    sp.add_argument("--direction", help="extra direction for the next set")
    sp.add_argument("--no-regenerate", action="store_true", help="just reject; stay at selection")
    sp = decision("new-concepts", cmd_new_concepts, "Ask for 10 new concepts (current set kept in history).")
    sp.add_argument("--direction")
    sp = decision("change-concept", cmd_change_concept, "Ask the agent to modify one concept.")
    sp.add_argument("--concept", required=True)
    sp.add_argument("--change", required=True)
    sp = add("outline", cmd_outline, "Show the latest (or a specific) outline.")
    sp.add_argument("--version", type=int)
    sp = decision("approve-outline", cmd_approve_outline, "Checkpoint 2: approve the outline and start drafting.")
    sp.add_argument("--note")
    sp = decision("outline-feedback", cmd_outline_feedback, "Checkpoint 2: request outline changes.")
    sp.add_argument("--feedback")
    sp.add_argument("--add", action="append", metavar="ASSET_ID:CHANNEL")
    sp.add_argument("--remove", action="append", metavar="ASSET_ID")
    sp = add("drafts", cmd_drafts, "Show drafts (all, one asset, or one asset's version history).")
    sp.add_argument("--asset")
    sp.add_argument("--versions", action="store_true")
    add("review", cmd_review, "Show the latest editorial review.")
    sp = decision("feedback", cmd_feedback, "Checkpoint 3: feedback on drafts; revises only the affected assets.")
    sp.add_argument("--text", required=True)
    sp.add_argument("--asset", action="append", help="asset ID (repeatable); omit to let the agent route it")
    sp = decision("approve-asset", cmd_approve_asset, "Checkpoint 3: approve one asset at its current version.")
    sp.add_argument("--asset", required=True)
    sp = decision("reject-asset", cmd_reject_asset, "Checkpoint 3: reject one asset (excluded from export).")
    sp.add_argument("--asset", required=True)
    sp.add_argument("--reason", required=True)
    sp = decision("approve", cmd_approve, "Checkpoint 3: FINAL approval (explicit; requires --confirm).")
    sp.add_argument("--approver", required=True)
    sp.add_argument("--confirm", action="store_true")
    sp.add_argument("--acknowledge-issues", action="store_true",
                    help="approve despite unresolved critical issues a human has verified")
    sp.add_argument("--note")
    sp = decision("return-to", cmd_return_to, "Go back to concept selection or outline approval.")
    sp.add_argument("--stage", required=True, choices=["concepts", "outline"])
    sp.add_argument("--reason")
    sp = decision("reopen", cmd_reopen, "Undo final approval to make more changes.")
    sp.add_argument("--reason", required=True)
    sp = decision("cancel-pending", cmd_cancel_pending,
                  "Escape hatch: cancel a concept change/regeneration or a revision that keeps failing.")
    sp.add_argument("--reason")
    sp = add("export", cmd_export, "Export approved assets to campaigns/<id>/approved/ (+ ZIP). Never publishes.")
    sp.add_argument("--no-zip", action="store_true")
    add("history", cmd_history, "Original request, stage history, decisions, feedback and versions.")
    add("doctor", cmd_doctor, "Offline diagnostics (no API key needed).", campaign=False)
    sp = add("eval", cmd_eval, "Run evaluations (deterministic by default; --llm for model-based).", campaign=False)
    sp.add_argument("--llm", action="store_true", help="also run model-based evaluations (needs OPENAI_API_KEY)")
    sp.add_argument("--only", help="comma-separated test-case IDs")
    add("build-skill", cmd_build_skill, "Build claude-skill/content-campaign-skill.zip.", campaign=False)
    sp = add("drive-search", cmd_drive_search, "Optional: search the configured Google Drive folder (read-only).",
             campaign=False)
    sp.add_argument("--query", required=True)
    sp.add_argument("--limit", type=int, default=10)
    sp = add("push-to-docs", cmd_push_to_docs, "Optional: copy APPROVED assets into new private Google Docs.")
    sp.add_argument("--confirm", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        ctx = Ctx(args)
        return args.func(ctx)
    except StorageError as exc:
        print(f"✗ {exc}")
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted. Campaign state is saved; resume with: python run.py resume --campaign <id>")
        return 130
    except EOFError:
        print("\nInput closed. Campaign state is saved.")
        return 0
