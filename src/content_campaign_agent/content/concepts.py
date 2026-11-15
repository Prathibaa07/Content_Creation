"""Concept generation: exactly 10 distinct, evidence-backed campaign concepts.

The model writes the concepts. Python enforces what can be enforced:

* exactly 10, numbered 1-10, unique titles;
* every target persona is in the brief, and every brief persona is covered;
* every supporting fact cites an **approved** claim for the campaign's products;
* channels come from the planned deliverables;
* no prohibited claim language in hooks or messages;
* concepts are not near-duplicates of each other, of rejected concepts, or of
  earlier batches (a simple token-overlap check — a floor, not a judge of
  creativity; the LLM evaluation measures diversity more meaningfully).

Python assigns concept IDs (B<batch>-C<nn>) so the model can't collide or
reuse IDs. Selection is never automatic — see workflows/approvals.py.
"""

from __future__ import annotations

import json
from itertools import combinations
from typing import Any

from ..agent import TaskSpec
from ..integrations.local_documents import tokenize
from ..knowledge import Knowledge
from ..logging_utils import utc_now
from ..models import CampaignState, Concept, ConceptBatch, ConceptChangeRequest
from .reviewing import claim_issues
from .schema import arr, i, obj, s

CONCEPT_COUNT = 10
SIMILARITY_LIMIT = 0.5

CONCEPT = obj({
    "number": i("1-10"),
    "title": s(),
    "hook": s("The opening line a reader would actually see"),
    "target_persona": s("persona_id from the brief"),
    "core_insight": s("The customer truth this concept is built on"),
    "main_message": s(),
    "supporting_facts": arr(obj({"fact": s(), "claim_id": s("APPROVED claim ID")})),
    "content_execution": s("How the concept plays out across the planned assets"),
    "channels": arr(s()),
    "brand_fit": s("Why this angle fits Northstar's brand"),
    "risks_to_verify": arr(s(), "Risks, gaps or facts needing human verification"),
    "ratings": obj({"audience_fit": i("1-5"), "originality": i("1-5"), "brand_alignment": i("1-5"),
                    "evidence_strength": i("1-5"),
                    "rationale": s("One or two sentences. Qualitative judgment, not a performance prediction.")}),
})
SUBMIT = obj({"concepts": arr(CONCEPT, "Exactly 10 distinct concepts"),
              "diversity_notes": s("How the 10 concepts differ (story, pain point, benefit, emotion, format)")})
SUBMIT_REVISION = obj({"concept": CONCEPT, "what_changed": s()})


def _fingerprint(c: dict[str, Any] | Concept) -> set[str]:
    d = c.model_dump() if isinstance(c, Concept) else c
    return set(tokenize(" ".join(str(d.get(k, "")) for k in ("title", "hook", "core_insight"))))


def similarity(a: dict[str, Any] | Concept, b: dict[str, Any] | Concept) -> float:
    fa, fb = _fingerprint(a), _fingerprint(b)
    return len(fa & fb) / max(1, len(fa | fb))


def diversity_report(concepts: list[Concept] | list[dict[str, Any]]) -> dict[str, Any]:
    pairs = [(similarity(a, b), a, b) for a, b in combinations(concepts, 2)]
    worst = max(pairs, key=lambda p: p[0]) if pairs else (0.0, None, None)

    def get(c, key):
        return getattr(c, key) if isinstance(c, Concept) else c.get(key)

    return {
        "count": len(concepts),
        "unique_titles": len({str(get(c, "title")).lower() for c in concepts}),
        "personas": sorted({get(c, "target_persona") for c in concepts}),
        "max_pair_similarity": round(worst[0], 3),
        "most_similar_pair": [get(worst[1], "title"), get(worst[2], "title")] if worst[1] is not None else [],
        "mean_pair_similarity": round(sum(p[0] for p in pairs) / len(pairs), 3) if pairs else 0.0,
        "distinct_claim_sets": len({tuple(sorted(f["claim_id"] if isinstance(f, dict) else f.claim_id
                                                 for f in get(c, "supporting_facts"))) for c in concepts}),
    }


def _common_checks(sub_concepts: list[dict[str, Any]], knowledge: Knowledge, state: CampaignState) -> list[str]:
    errors: list[str] = []
    personas = set(state.brief.persona_ids)
    approved = knowledge.approved_claim_ids(state.brief.product_ids)
    channels = {d.channel for d in state.deliverables}
    for c in sub_concepts:
        label = f"concept {c.get('number')} ({c.get('title', '?')})"
        if c.get("target_persona") not in personas:
            errors.append(f"{label}: target_persona must be one of {sorted(personas)}")
        if not c.get("supporting_facts"):
            errors.append(f"{label}: needs at least one supporting fact with an approved claim_id")
        for fact in c.get("supporting_facts", []):
            if fact.get("claim_id") not in approved:
                errors.append(f"{label}: claim {fact.get('claim_id')} is not an approved claim for this campaign")
        bad_channels = set(c.get("channels", [])) - channels
        if bad_channels:
            errors.append(f"{label}: channels {sorted(bad_channels)} are not planned; use {sorted(channels)}")
        for field in ("hook", "main_message", "title"):
            for issue in claim_issues(str(c.get(field, "")), knowledge, state.brief.product_ids,
                                      launch_date_confirmed=bool(state.brief.launch_date)):
                if issue.severity == "critical":
                    errors.append(f"{label} {field}: {issue.description}")
        ratings = c.get("ratings", {})
        for key in ("audience_fit", "originality", "brand_alignment", "evidence_strength"):
            if not isinstance(ratings.get(key), int) or not 1 <= ratings[key] <= 5:
                errors.append(f"{label}: rating {key} must be an integer 1-5")
    return errors


def make_validator(knowledge: Knowledge, state: CampaignState):
    rejected = [c for c in state.all_concepts() if c.concept_id in state.rejected_concept_ids]
    previous = [c for b in state.concept_batches for c in b.concepts]

    def validate(sub: dict[str, Any]) -> list[str]:
        concepts = sub.get("concepts", [])
        errors: list[str] = []
        if len(concepts) != CONCEPT_COUNT:
            errors.append(f"Submit exactly {CONCEPT_COUNT} concepts (got {len(concepts)}).")
        numbers = sorted(c.get("number") for c in concepts)
        if numbers != list(range(1, len(concepts) + 1)):
            errors.append("Number concepts 1-10 with no gaps or duplicates.")
        titles = [str(c.get("title", "")).strip().lower() for c in concepts]
        if len(set(titles)) != len(titles):
            errors.append("Concept titles must be unique.")
        errors += _common_checks(concepts, knowledge, state)
        covered = {c.get("target_persona") for c in concepts}
        missing = set(state.brief.persona_ids) - covered
        if missing:
            errors.append(f"Cover every persona in the brief; none target {sorted(missing)}.")
        for a, b in combinations(concepts, 2):
            if similarity(a, b) > SIMILARITY_LIMIT:
                errors.append(f"Concepts {a.get('number')} and {b.get('number')} are too similar "
                              f"('{a.get('title')}' / '{b.get('title')}'). Make them differ in story, pain point or "
                              "benefit, not just wording.")
        for c in concepts:
            for r in rejected:
                if similarity(c, r) > SIMILARITY_LIMIT:
                    errors.append(f"Concept {c.get('number')} repeats rejected concept '{r.title}'.")
            for p in previous:
                if similarity(c, p) > 0.75:
                    errors.append(f"Concept {c.get('number')} repeats earlier concept '{p.title}'. Offer new ideas.")
        return errors

    return validate


def _research_digest(state: CampaignState) -> str:
    if state.research is None:
        return "(no research brief)"
    r = state.research
    return json.dumps({
        "summary": r.summary,
        "product_facts": [f.model_dump() for f in r.product_facts],
        "audience_insights": [a.model_dump() for a in r.audience_insights],
        "approved_claim_ids": r.approved_claim_ids,
        "restricted_claim_ids": r.restricted_claim_ids,
        "missing_information": [m.item for m in r.missing_information],
        "opportunities": r.opportunities,
        "security_notes": r.security_notes,
    }, indent=2)


def build_task(knowledge: Knowledge, state: CampaignState) -> TaskSpec:
    batch_number = len(state.concept_batches) + 1
    rejected = [c for c in state.all_concepts() if c.concept_id in state.rejected_concept_ids]
    earlier = [c.title for b in state.concept_batches for c in b.concepts]
    parts = [
        f"TASK: Generate exactly {CONCEPT_COUNT} distinct campaign concepts (batch {batch_number}).",
        f"Brief:\n{state.brief.model_dump_json(indent=2)}",
        f"Planned deliverables (channels you may use): {json.dumps([d.model_dump() for d in state.deliverables])}",
        f"Research brief:\n{_research_digest(state)}",
    ]
    if earlier:
        parts.append("Titles from earlier batches (do not repeat these ideas):\n- " + "\n- ".join(earlier))
    if rejected:
        parts.append("REJECTED by the human (avoid these angles):\n- " +
                     "\n- ".join(f"{c.title}: {c.hook}" for c in rejected))
    if state.rejection_notes:
        parts.append("Human's reasons for rejecting earlier ideas:\n- " + "\n- ".join(state.rejection_notes))
    direction = state.pending_concept_direction or state.brief.additional_direction
    if direction:
        parts.append(f"Additional direction from the human: {direction}")
    parts.append("Use tools to re-check personas, claims or sources where needed, then call submit_concepts. "
                 "Do NOT pick a winner: the human chooses.")
    return TaskSpec(name="concept_generation", workflows=["concept-generation.md"], message="\n\n".join(parts),
                    submit_name="submit_concepts", submit_description="Submit exactly 10 campaign concepts.",
                    submit_parameters=SUBMIT, replay_key=f"concepts-batch-{batch_number}",
                    validate=make_validator(knowledge, state))


def make_batch(state: CampaignState, submission: dict[str, Any], trace_id: str) -> ConceptBatch:
    number = len(state.concept_batches) + 1
    concepts = [Concept(concept_id=f"B{number}-C{c['number']:02d}", **c)
                for c in sorted(submission["concepts"], key=lambda c: c["number"])]
    return ConceptBatch(batch_number=number, created_at=utc_now(), trace_id=trace_id,
                        direction=state.pending_concept_direction, concepts=concepts)


# ---------------------------------------------------- single-concept change
def build_revision_task(knowledge: Knowledge, state: CampaignState, request: ConceptChangeRequest) -> TaskSpec:
    concept = state.concept(request.concept_id)
    assert concept is not None
    others = [c.title for c in state.active_batch.concepts if c.concept_id != concept.concept_id]  # type: ignore[union-attr]
    message = (
        f"TASK: Revise ONE concept as the human requested. Keep its number ({concept.number}).\n\n"
        f"Current concept:\n{concept.model_dump_json(indent=2, exclude={'concept_id', 'revision_of', 'revision_note'})}"
        f"\n\nRequested change: {request.change}\n\nOther concepts in the set (stay distinct from them): "
        f"{json.dumps(others)}\n\nResearch brief:\n{_research_digest(state)}\n\nCall submit_concept_revision."
    )

    def validate(sub: dict[str, Any]) -> list[str]:
        c = sub.get("concept", {})
        errors = _common_checks([c], knowledge, state)
        if c.get("number") != concept.number:
            errors.append(f"Keep number {concept.number}.")
        return errors

    return TaskSpec(name="concept_revision", workflows=["concept-generation.md", "concept-selection.md"],
                    message=message, submit_name="submit_concept_revision",
                    submit_description="Submit the revised concept.", submit_parameters=SUBMIT_REVISION,
                    replay_key=f"concept-revision-{concept.concept_id}", validate=validate)


def apply_revision(state: CampaignState, request: ConceptChangeRequest, submission: dict[str, Any]) -> Concept:
    batch = state.active_batch
    assert batch is not None
    old = next(c for c in batch.concepts if c.concept_id == request.concept_id)
    revs = sum(1 for c in batch.superseded_concepts if c.concept_id.startswith(old.concept_id.split("r")[0]))
    new = Concept(concept_id=f"{old.concept_id.split('r')[0]}r{revs + 1}", revision_of=old.concept_id,
                  revision_note=f"{request.change} -> {submission.get('what_changed', '')}".strip(),
                  **submission["concept"])
    batch.superseded_concepts.append(old)
    batch.concepts = [new if c.concept_id == old.concept_id else c for c in batch.concepts]
    return new


# ------------------------------------------------------------- rendering
def stars(n: int) -> str:
    return "●" * n + "○" * (5 - n)


def render_list(batch: ConceptBatch, rejected: set[str] | None = None) -> str:
    rejected = rejected or set()
    lines = [f"{len(batch.concepts)} CAMPAIGN CONCEPTS (batch {batch.batch_number})", ""]
    for c in batch.concepts:
        flag = "  [rejected]" if c.concept_id in rejected else ("  [revised]" if c.revision_of else "")
        lines.append(f"{c.number:>2}. {c.title}{flag}")
        lines.append(f"    {c.target_persona} · \"{c.hook}\"")
    return "\n".join(lines)


def render_detail(c: Concept) -> str:
    r = c.ratings
    facts = "\n".join(f"    - {f.fact} [{f.claim_id}]" for f in c.supporting_facts)
    risks = "\n".join(f"    - {x}" for x in c.risks_to_verify) or "    - none listed"
    revised = f"\n  Revised from: {c.revision_of} — {c.revision_note}" if c.revision_of else ""
    return (f"Concept #{c.number}: {c.title}  ({c.concept_id}){revised}\n"
            f"  Audience:      {c.target_persona}\n"
            f"  Hook:          \"{c.hook}\"\n"
            f"  Core insight:  {c.core_insight}\n"
            f"  Main message:  {c.main_message}\n"
            f"  Supporting facts:\n{facts}\n"
            f"  Execution:     {c.content_execution}\n"
            f"  Channels:      {', '.join(c.channels)}\n"
            f"  Brand fit:     {c.brand_fit}\n"
            f"  Verify:\n{risks}\n"
            f"  Ratings (qualitative, not predictions): audience {stars(r.audience_fit)}  originality "
            f"{stars(r.originality)}  brand {stars(r.brand_alignment)}  evidence {stars(r.evidence_strength)}\n"
            f"    {r.rationale}")


def render_markdown(batch: ConceptBatch) -> str:
    out = [f"# Concept batch {batch.batch_number}", "", f"_Created {batch.created_at} · trace {batch.trace_id} · "
           f"status: {batch.status}_", ""]
    if batch.direction:
        out += [f"**Direction:** {batch.direction}", ""]
    if batch.rejection_reason:
        out += [f"**Rejected because:** {batch.rejection_reason}", ""]
    for c in batch.concepts:
        out += ["```", render_detail(c), "```", ""]
    if batch.superseded_concepts:
        out += ["## Superseded versions", ""]
        for c in batch.superseded_concepts:
            out += ["```", render_detail(c), "```", ""]
    return "\n".join(out)
