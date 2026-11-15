# Sample campaign

Two things live here.

## `example-campaign/` — a finished campaign you can read

A complete campaign folder produced by running the documented walkthrough with
`--offline-replay`: select concepts 3 and 5, approve the outline, approve the
blog, give feedback that the Instagram post is too salesy, approve, export.
Browse it to see what the agent saves at each stage without running anything:

| Path | What it shows |
|---|---|
| `brief.json` | The original request, never modified |
| `state.json` | The full workflow state: stage history, every human decision, asset versions, reviews, approval |
| `research/research-brief.md` | Evidence-linked research, missing information, the prompt-injection security note |
| `concepts/batch-01.md` | All 10 concepts with ratings and risks |
| `outlines/outline-v01.md` | The plan the human approved |
| `versions/social-facebook/` | v001 has an invented "48 hours"; the checker caught it and the bounded auto-revision produced v002 |
| `versions/social-instagram/` | v001 → v002 after human feedback; v001 is untouched |
| `reviews/` | Three reviews: the full first review, the Facebook re-review, the Instagram re-review |
| `approved/` | The export: strategy document, final assets, review summary, manifest with hashes |

## `replay/` — recorded outputs for `--offline-replay`

Hand-written sample outputs (not live model outputs) that stand in for the
model so you can walk through the workflow without an API key, and so the
tests are deterministic. Your decisions, the state machine, validation, the
deterministic checks, versioning and export all run for real; only the
"model's" text is pre-recorded.

The recordings cover the walkthrough path: concepts (batch 1, and batch 2 if
you reject all), the outline for concepts **3 and 5**, five drafts, reviews,
the Facebook auto-revision and an Instagram revision. Anything else (for
example changing a single concept, or feedback on the email) needs the real
agent; replay mode will pause with a clear message, and
`python run.py cancel-pending --campaign <id>` takes you back to the checkpoint.
