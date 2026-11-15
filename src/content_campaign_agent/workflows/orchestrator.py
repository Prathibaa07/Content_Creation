"""The deterministic orchestrator: runs automated stages, stops at human checkpoints.

    advance(campaign_id):
        load state from disk
        while stage is a WORKING stage:
            run that stage's handler (LLM task + validation + saving)
            save state
        stop at AWAITING_* (a human must decide), APPROVED or EXPORTED

Key properties:

* **Resumable.** Every handler reads what it needs from saved state and saves
  after each unit of work (each concept batch, each asset draft, each review).
  Kill the process at any point and `resume` continues from the saved stage.
* **Idempotent work units.** Drafting skips assets already drafted this
  round; review re-reviews the *current* versions of pending assets.
* **Human gates are not optional.** The orchestrator never calls the functions
  in approvals.py. Reaching a checkpoint means returning control to the human.
"""

from __future__ import annotations

from collections.abc import Callable

from ..agent import Backend, TaskFailed, TaskResult, TaskSpec, new_task_trace
from ..config import Settings
from ..content import concepts as concepts_mod
from ..content import drafting, outlining, reviewing, revising, strategy
from ..knowledge import Knowledge, KnowledgeError
from ..logging_utils import JsonlLogger, new_trace_id, utc_now
from ..models import AssetReview, CampaignState, EditorialReview, ReviewIssue, Stage
from ..storage import CampaignStore
from ..tools.registry import ToolContext
from .transitions import HUMAN_CHECKPOINTS, transition

S = Stage


class CampaignPaused(RuntimeError):
    """A stage failed; state is saved at the failing stage and can be resumed."""


def validate_brief(knowledge: Knowledge, state: CampaignState) -> list[str]:
    problems = []
    for pid in state.brief.product_ids:
        try:
            knowledge.product(pid)
        except KnowledgeError as exc:
            problems.append(str(exc))
    for pid in state.brief.persona_ids:
        try:
            knowledge.persona(pid)
        except KnowledgeError as exc:
            problems.append(str(exc))
    for d in state.deliverables:
        if d.channel not in knowledge.channels:
            problems.append(f"Deliverable {d.asset_id}: unknown channel {d.channel!r} (known: {sorted(knowledge.channels)})")
    return problems


class Orchestrator:
    def __init__(self, settings: Settings, store: CampaignStore, backend: Backend, *,
                 knowledge: Knowledge | None = None, logger: JsonlLogger | None = None,
                 echo: Callable[[str], None] | None = None):
        self.settings = settings
        self.store = store
        self.backend = backend
        self.knowledge = knowledge or Knowledge(settings)
        self.logger = logger or JsonlLogger(settings.logs_dir)
        self.echo = echo or (lambda _msg: None)
        self.handlers: dict[Stage, Callable[[CampaignState], None]] = {
            S.CAMPAIGN_CREATED: self._start,
            S.CONTEXT_GATHERING: self._research,
            S.CONCEPT_GENERATION: self._concepts,
            S.CONCEPTS_SELECTED: self._to_outline,
            S.OUTLINE_GENERATION: self._outline,
            S.DRAFT_GENERATION: self._draft,
            S.EDITORIAL_REVIEW: self._review,
            S.REVISION_REQUESTED: self._revise,
        }

    # ---------------------------------------------------------------- loop
    def advance(self, campaign_id: str) -> CampaignState:
        state = self.store.load(campaign_id)
        while state.stage in self.handlers:
            stage = state.stage
            try:
                self.handlers[stage](state)
                state.last_error = None
                self.store.save(state)
            except Exception as exc:
                # Reload the last saved state so a half-applied step never reaches disk.
                saved = self.store.load(campaign_id)
                saved.last_error = f"{stage.value}: {type(exc).__name__}: {exc}"
                self.store.save(saved)
                self.logger.log(campaign_id, "stage_failed", stage=stage.value, error=saved.last_error)
                raise CampaignPaused(saved.last_error) from exc
            state = self.store.load(campaign_id)
        if state.stage in HUMAN_CHECKPOINTS:
            self.logger.log(campaign_id, "awaiting_human", stage=state.stage.value)
        return state

    def _run(self, state: CampaignState, task: TaskSpec) -> TaskResult:
        budget = self.settings.campaign_token_budget
        remaining = budget - state.usage.total_tokens
        if remaining <= 0 and self.backend.name != "offline-replay":
            raise TaskFailed(f"Campaign token budget ({budget}) used up. Raise CAMPAIGN_TOKEN_BUDGET to continue.")
        trace_id = new_task_trace(task.name)
        ctx = ToolContext(settings=self.settings, knowledge=self.knowledge, trace_id=trace_id, state=state,
                          store=self.store)
        self.echo(f"  → {task.name} ({self.backend.name}) trace={trace_id}")
        result = self.backend.run_task(task, ctx, token_budget_remaining=remaining)
        state.usage.model_calls += result.model_calls
        state.usage.tool_calls += len(result.tool_calls)
        state.usage.input_tokens += result.input_tokens
        state.usage.output_tokens += result.output_tokens
        if result.tool_calls:
            self.echo(f"    tools used: {', '.join(dict.fromkeys(t['tool'] for t in result.tool_calls))}")
        return result

    # ------------------------------------------------------------ handlers
    def _start(self, state: CampaignState) -> None:
        problems = validate_brief(self.knowledge, state)
        if problems:
            raise ValueError("Invalid campaign brief:\n- " + "\n- ".join(problems))
        transition(state, S.CONTEXT_GATHERING, reason="brief validated")

    def _research(self, state: CampaignState) -> None:
        self.echo("Researching brand, products, personas and sources…")
        result = self._run(state, strategy.build_task(self.knowledge, state))
        research = strategy.finalize(self.knowledge, state, result.submission, result.trace_id)
        state.research = research
        self.store.write_json(state.campaign_id, "research/research-brief.json", research)
        self.store.write_text(state.campaign_id, "research/research-brief.md", strategy.render_markdown(research))
        transition(state, S.CONCEPT_GENERATION, reason="research complete")

    def _concepts(self, state: CampaignState) -> None:
        batch = state.active_batch
        if state.pending_concept_changes and batch is not None:
            for request in list(state.pending_concept_changes):
                self.echo(f"Revising concept {request.concept_id}…")
                result = self._run(state, concepts_mod.build_revision_task(self.knowledge, state, request))
                new = concepts_mod.apply_revision(state, request, result.submission)
                self.echo(f"  {request.concept_id} → {new.concept_id}: {new.title}")
                state.pending_concept_changes = [r for r in state.pending_concept_changes if r is not request]
                self.store.write_text(state.campaign_id, f"concepts/batch-{batch.batch_number:02d}.md",
                                      concepts_mod.render_markdown(batch))
                self.store.save(state)
        else:
            self.echo("Generating 10 campaign concepts…")
            result = self._run(state, concepts_mod.build_task(self.knowledge, state))
            for old in state.concept_batches:
                if old.status == "active":
                    old.status = "superseded"
            new_batch = concepts_mod.make_batch(state, result.submission, result.trace_id)
            state.concept_batches.append(new_batch)
            state.pending_concept_direction = ""
            self.store.write_json(state.campaign_id, f"concepts/batch-{new_batch.batch_number:02d}.json", new_batch)
            self.store.write_text(state.campaign_id, f"concepts/batch-{new_batch.batch_number:02d}.md",
                                  concepts_mod.render_markdown(new_batch))
        state.selected_concept_ids = []
        transition(state, S.AWAITING_CONCEPT_SELECTION, reason="concepts ready for human selection")

    def _to_outline(self, state: CampaignState) -> None:
        transition(state, S.OUTLINE_GENERATION, reason="building outline from selected concepts")

    def _outline(self, state: CampaignState) -> None:
        self.echo("Building the campaign plan and outline…")
        result = self._run(state, outlining.build_task(self.knowledge, state))
        for old in state.outlines:
            if old.status == "proposed":
                old.status = "superseded"
        outline = outlining.make_outline(state, result.submission, result.trace_id)
        state.outlines.append(outline)
        state.pending_outline_feedback = ""
        self.store.write_json(state.campaign_id, f"outlines/outline-v{outline.version:02d}.json", outline)
        self.store.write_text(state.campaign_id, f"outlines/outline-v{outline.version:02d}.md",
                              outlining.render(outline, state))
        transition(state, S.AWAITING_OUTLINE_APPROVAL, reason=f"outline v{outline.version} ready for approval")

    def _draft(self, state: CampaignState) -> None:
        outline = state.approved_outline
        assert outline is not None
        for plan in outline.assets:
            if drafting.drafted_this_round(state, plan.asset_id):
                continue  # already drafted (e.g. resuming after a crash)
            self.echo(f"Drafting {plan.asset_id} ({plan.channel})…")
            result = self._run(state, drafting.build_task(self.knowledge, state, self.store, plan.asset_id))
            sub = result.submission
            v = drafting.save_version(self.store, state, plan.asset_id, title=sub["title"],
                                      content=sub["content_markdown"], trace_id=result.trace_id, origin="draft",
                                      claim_ids=sub.get("claim_ids", []), open_questions=sub.get("open_questions", []))
            state.assets[plan.asset_id].auto_revisions_this_round = 0
            self.echo(f"  saved {v.file} ({v.word_count} words)")
            self.store.save(state)
        state.pending_review_assets = [a.asset_id for a in outline.assets]
        transition(state, S.EDITORIAL_REVIEW, reason="all assets drafted")

    def _review_once(self, state: CampaignState, asset_ids: list[str]) -> EditorialReview:
        texts = {aid: self.store.read_text(state.campaign_id, state.assets[aid].version().file)  # type: ignore[union-attr]
                 for aid in asset_ids}
        all_current = {aid: self.store.read_text(state.campaign_id, a.version().file)  # type: ignore[union-attr]
                       for aid, a in state.assets.items() if a.current_version and a.status != "rejected"}
        launch = bool(state.brief.launch_date)
        deterministic = {aid: reviewing.deterministic_checks(t, state.assets[aid].channel, self.knowledge,
                                                             state.brief.product_ids, asset_id=aid,
                                                             launch_date_confirmed=launch)
                         for aid, t in texts.items()}
        for issue in reviewing.consistency_issues(all_current):
            if issue.asset_id in deterministic:
                deterministic[issue.asset_id].append(issue)
        others = {aid: t for aid, t in all_current.items() if aid not in texts}
        result = self._run(state, reviewing.build_review_task(self.knowledge, state, texts, deterministic, others))
        per_asset, campaign_issues = reviewing.llm_issues_from(result.submission)
        reviews = []
        for aid in asset_ids:
            llm = per_asset.get(aid, {})
            det = deterministic[aid]
            llm_issues = llm.get("issues", [])
            serious = [i for i in [*det, *llm_issues] if i.severity in ("critical", "major")]
            reviews.append(AssetReview(
                asset_id=aid, version=state.assets[aid].current_version or 0, deterministic_issues=det,
                llm_issues=llm_issues, overall_assessment=llm.get("assessment", ""), strengths=llm.get("strengths", []),
                requires_human_attention=bool(serious) or any(i.category == "placeholder" for i in det),
                auto_revisions_used=state.assets[aid].auto_revisions_this_round))
        number = len(state.reviews) + 1
        review = EditorialReview(review_id=f"R{number:03d}", round=state.draft_round, created_at=utc_now(),
                                 trace_id=result.trace_id, asset_reviews=reviews, campaign_issues=campaign_issues,
                                 summary=result.submission.get("summary", ""), file=f"reviews/review-{number:03d}.md")
        state.reviews.append(review)
        self.store.write_json(state.campaign_id, f"reviews/review-{number:03d}.json", review, immutable=True)
        self.store.write_text(state.campaign_id, review.file, render_review(review), immutable=True)
        return review

    def _review(self, state: CampaignState) -> None:
        pending = [aid for aid in state.pending_review_assets if aid in state.assets]
        max_auto = self.settings.max_auto_revisions
        while pending:
            self.echo(f"Editorial review of: {', '.join(pending)}…")
            review = self._review_once(state, pending)
            self.store.save(state)
            to_fix: list[tuple[str, list[ReviewIssue]]] = []
            for ar in review.asset_reviews:
                serious = [i for i in ar.issues if i.severity in ("critical", "major")]
                if serious and state.assets[ar.asset_id].auto_revisions_this_round < max_auto:
                    to_fix.append((ar.asset_id, serious))
            if not to_fix:
                break
            revised: list[str] = []
            for aid, issues in to_fix:
                self.echo(f"Auto-revising {aid} ({len(issues)} serious issues; attempt "
                          f"{state.assets[aid].auto_revisions_this_round + 1}/{max_auto})…")
                task = revising.build_revision_task(self.knowledge, state, self.store, aid, issues=issues)
                try:
                    result = self._run(state, task)
                except TaskFailed as exc:
                    # Can't auto-fix (e.g. replay has no recording): leave it for the human, don't loop.
                    self.echo(f"  auto-revision unavailable for {aid}: {exc}")
                    state.assets[aid].auto_revisions_this_round = max_auto
                    continue
                sub = result.submission
                drafting.save_version(self.store, state, aid, title=state.assets[aid].version().title,  # type: ignore[union-attr]
                                      content=sub["content_markdown"], trace_id=result.trace_id,
                                      origin="auto_revision", claim_ids=sub.get("claim_ids", []),
                                      change_summary=sub.get("change_summary", ""))
                state.assets[aid].auto_revisions_this_round += 1
                revised.append(aid)
                state.pending_review_assets = [a for a in state.pending_review_assets if a != aid] + [aid]
                self.store.save(state)
            pending = revised  # only revised assets need another look
            state.pending_review_assets = pending
            self.store.save(state)
        # Final statuses for the human. Nothing is approved here.
        for aid, asset in state.assets.items():
            if asset.status in ("rejected", "approved") or asset.current_version is None:
                continue
            latest = state.latest_asset_review(aid)
            if latest is not None and latest.version == asset.current_version:
                asset.status = "needs_attention" if latest.requires_human_attention else "ready_for_review"
        state.pending_review_assets = []
        transition(state, S.AWAITING_FINAL_REVIEW, reason="review complete; waiting for human final review")

    def _revise(self, state: CampaignState) -> None:
        pending = state.pending_revision
        assert pending is not None
        feedback = state.feedback_item(pending.feedback_id)
        assert feedback is not None
        targets = list(pending.asset_ids)
        if not targets:
            self.echo("Working out which assets the feedback affects…")
            result = self._run(state, revising.build_route_task(state, feedback))
            targets = list(dict.fromkeys(result.submission["asset_ids"]))
            feedback.target_asset_ids = targets
            feedback.routing_rationale = result.submission.get("rationale", "")
            pending.asset_ids = targets
            self.echo(f"  feedback applies to: {', '.join(targets)} — {feedback.routing_rationale}")
            self.store.save(state)
        for aid in targets:
            if aid in feedback.resulting_versions:
                continue  # already revised (resuming)
            self.echo(f"Revising {aid} from feedback {feedback.feedback_id}…")
            task = revising.build_revision_task(self.knowledge, state, self.store, aid, feedback=feedback)
            result = self._run(state, task)
            sub = result.submission
            asset = state.assets[aid]
            v = drafting.save_version(self.store, state, aid, title=asset.version().title,  # type: ignore[union-attr]
                                      content=sub["content_markdown"], trace_id=result.trace_id,
                                      origin="human_revision", claim_ids=sub.get("claim_ids", []),
                                      change_summary=sub.get("change_summary", ""), feedback_id=feedback.feedback_id)
            asset.rejection_reason = ""
            asset.auto_revisions_this_round = 0
            feedback.resulting_versions[aid] = v.version
            self.echo(f"  {aid} v{v.version}: {v.change_summary}")
            self.store.save(state)
        feedback.status = "applied"
        state.pending_review_assets = targets
        state.pending_revision = None
        transition(state, S.EDITORIAL_REVIEW, reason=f"revisions for {feedback.feedback_id} ready for review")


def render_review(review: EditorialReview) -> str:
    lines = [f"# Editorial review {review.review_id}", "", f"_Round {review.round} · {review.created_at} · trace "
             f"{review.trace_id}_", "", review.summary, ""]
    for ar in review.asset_reviews:
        flag = "⚠ needs human attention" if ar.requires_human_attention else "no blocking issues"
        lines += [f"## {ar.asset_id} (v{ar.version}) — {flag}", "", ar.overall_assessment, ""]
        if ar.strengths:
            lines += ["**Strengths**", ""] + [f"- {x}" for x in ar.strengths] + [""]
        if ar.issues:
            lines += ["| Severity | Source | Category | Issue | Rule / evidence | Proposed fix |", "|---|---|---|---|---|---|"]
            for i in ar.issues:
                cells = [i.severity, i.source, i.category, i.description, i.rule_or_evidence, i.proposed_fix]
                lines.append("| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |")
            lines.append("")
        else:
            lines += ["No issues found.", ""]
    if review.campaign_issues:
        lines += ["## Campaign-level issues", ""] + [f"- **{i.severity}** {i.category}: {i.description}"
                                                     for i in review.campaign_issues]
    return "\n".join(lines) + "\n"


def trace(prefix: str) -> str:
    return new_trace_id(prefix)
