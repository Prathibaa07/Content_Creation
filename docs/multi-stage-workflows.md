# Multi-stage workflows

## The stages

```mermaid
stateDiagram-v2
    [*] --> CAMPAIGN_CREATED
    CAMPAIGN_CREATED --> CONTEXT_GATHERING
    CONTEXT_GATHERING --> CONCEPT_GENERATION
    CONCEPT_GENERATION --> AWAITING_CONCEPT_SELECTION
    AWAITING_CONCEPT_SELECTION --> CONCEPTS_SELECTED: human selects
    AWAITING_CONCEPT_SELECTION --> CONCEPT_GENERATION: human rejects / asks for changes / new set
    CONCEPTS_SELECTED --> OUTLINE_GENERATION
    OUTLINE_GENERATION --> AWAITING_OUTLINE_APPROVAL
    AWAITING_OUTLINE_APPROVAL --> DRAFT_GENERATION: human approves
    AWAITING_OUTLINE_APPROVAL --> OUTLINE_GENERATION: human feedback
    AWAITING_OUTLINE_APPROVAL --> AWAITING_CONCEPT_SELECTION: human goes back
    DRAFT_GENERATION --> EDITORIAL_REVIEW
    EDITORIAL_REVIEW --> AWAITING_FINAL_REVIEW
    AWAITING_FINAL_REVIEW --> REVISION_REQUESTED: human feedback
    REVISION_REQUESTED --> EDITORIAL_REVIEW
    REVISION_REQUESTED --> AWAITING_FINAL_REVIEW: human cancels
    AWAITING_FINAL_REVIEW --> AWAITING_OUTLINE_APPROVAL: human goes back
    AWAITING_FINAL_REVIEW --> AWAITING_CONCEPT_SELECTION: human goes back
    AWAITING_FINAL_REVIEW --> APPROVED: explicit human approval
    APPROVED --> EXPORTED
    APPROVED --> AWAITING_FINAL_REVIEW: human reopens
    EXPORTED --> AWAITING_FINAL_REVIEW: human reopens
```

The table lives in `src/content_campaign_agent/workflows/transitions.py`
(`TRANSITIONS`). Each edge is marked automatic or human-gated. `doctor` and
the tests verify that all three checkpoints — and every edge into
`APPROVED` — are human-gated.

## Working stages vs. checkpoints

* **Working stages** (`CONTEXT_GATHERING`, `CONCEPT_GENERATION`,
  `OUTLINE_GENERATION`, `DRAFT_GENERATION`, `EDITORIAL_REVIEW`,
  `REVISION_REQUESTED`, …) have a handler in the orchestrator. `advance()`
  runs handlers in a loop.
* **Checkpoints** (`AWAITING_*`) have no handler. `advance()` returns and the
  CLI asks the human. Calling `advance()` again changes nothing.

## Guards

Transitions also check preconditions: you can't enter `CONCEPTS_SELECTED`
with concepts that aren't in the active batch, `DRAFT_GENERATION` without an
approved latest outline, or `APPROVED`/`EXPORTED` without a recorded final
approval with frozen versions.

## Saving and resuming

* `storage.py` writes `state.json` atomically (temp file → fsync →
  `os.replace`). A crash mid-write leaves the previous version.
* Handlers save after each unit of work: each draft, each review, each
  revision. Units are idempotent: drafting skips assets already drafted this
  round; revision skips assets already revised for that feedback; review
  re-reviews the current versions of `pending_review_assets`.
* If a handler raises (API error, budget, validation), the orchestrator
  reloads the last saved state, records `last_error`, saves, and raises
  `CampaignPaused`. Nothing half-done reaches disk.
* `python run.py resume --campaign <id>` loads `state.json` and continues
  from `stage`. Selections, feedback and approved work are read from state,
  so they're used by the next step without being re-asked.

## Bounded loops

* Model turns per task: `AGENT_MAX_ITERATIONS`.
* Tool executions per task: `AGENT_MAX_TOOL_CALLS`.
* Invalid submissions: `AGENT_MAX_SUBMISSION_RETRIES`.
* Writer ↔ reviewer: `MAX_AUTO_REVISIONS` per asset per review cycle. After
  that, remaining issues are flagged for the human (`needs_attention`).
* Total campaign tokens: `CAMPAIGN_TOKEN_BUDGET`.

## Escape hatch

If a working stage keeps failing (e.g. an outage, or a replay path with no
recording), `python run.py cancel-pending --campaign <id>` records a human
decision and returns to the previous checkpoint (concept selection or final
review), keeping history.
