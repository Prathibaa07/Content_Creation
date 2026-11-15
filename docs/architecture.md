# Architecture

The agent combines **LLM reasoning** with **deterministic orchestration**. The
split is the main design decision, so it's worth stating plainly:

| The LLM decides | Python decides |
|---|---|
| Which documents are relevant and what to read | Which stage the campaign is in and what may happen next |
| What information is missing | Whether a human decision exists that authorizes a transition |
| Which 10 concepts to propose | Whether a submission is valid (10 concepts, approved claim IDs, exact deliverables…) |
| How to adapt each asset to its channel | Where files are written; that versions are never overwritten |
| What a review should flag, how to revise | How many tool calls, retries, auto-revisions and tokens are allowed |
| Which assets a piece of feedback affects (if the human didn't say) | Whether content can be approved or exported |

## Components

```
run.py → cli.py ─────────────── human input (interactive prompts or one command per decision)
           │
           ├── workflows/approvals.py   records human Decisions (the only code that does)
           ├── workflows/transitions.py the stage graph + guards (the only code that changes stage)
           └── workflows/orchestrator.py runs automated stages until a human checkpoint
                    │
                    ├── content/strategy.py   research task + deterministic gap detection
                    ├── content/concepts.py   10-concept task, validation, diversity floor
                    ├── content/outlining.py  outline task + validation
                    ├── content/drafting.py   one task per asset + immutable version saving
                    ├── content/reviewing.py  deterministic checks + LLM review task
                    └── content/revising.py   feedback routing + targeted revision tasks
                    │
                    └── agent.py  ── OpenAIBackend: Responses API + function calling loop
                                 └─ ReplayBackend: recorded outputs (offline walkthrough, tests)
                                        │
                                        └── tools/registry.py → brand / product / persona /
                                            research / content tools (read-only)
                                                 └── knowledge.py + integrations/local_documents.py
storage.py — campaigns/<id>/ (state.json + Markdown/JSON artifacts, atomic writes)
export.py  — approved/ folder + ZIP (only after approval; never publishes)
```

## One task, end to end

Every LLM step is a `TaskSpec`: instructions (system prompt + scope + the
stage's workflow file), a message with the campaign context, the read-only
tools, and a strict `submit_*` schema. The loop in `agent.py`:

1. Call the Responses API with `tool_choice="required"`.
2. Execute the tool calls the model chose (validated arguments, structured
   results, truncated if huge, logged with a trace ID).
3. When the model calls `submit_*`, run the task's Python validator. Errors
   go back to the model as the function result; it gets
   `AGENT_MAX_SUBMISSION_RETRIES` chances to fix them.
4. Return the submission. The orchestrator — not the model — decides what to
   do with it (save a concept batch, a draft version, a review…).

The model never sees the state machine and has no tool that writes, approves
or publishes anything.

## Why one agent, not many

Research, planning, drafting and reviewing are different *tasks*, not
different *agents*. A single model with task-specific instructions and the
same tool set is simpler to reason about, cheaper and easier to test. The
"reviewer" is the same model in a different role, backed by deterministic
checks that don't depend on any model's opinion.

## Why the replay backend exists

The real agent needs an API key and costs tokens. The replay backend returns
recorded outputs through the same interface, so beginners can walk the whole
workflow offline and the tests can exercise every stage deterministically.
It is labeled as replay in every status line, manifest and log.
