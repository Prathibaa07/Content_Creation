# Human in the loop

## The three checkpoints

| Checkpoint | Human options | What gets saved |
|---|---|---|
| 1. Concept selection | select (1-4), show details, change one concept, reject some/all with a reason, ask for 10 new with direction | `Decision` + `selected_concept_ids` / `rejected_concept_ids` / `rejection_notes` / `pending_concept_changes` |
| 2. Outline approval | approve; feedback; add/remove assets or channels; go back to concepts | `Decision` + outline status/version, `deliverables`, `pending_outline_feedback` |
| 3. Final review | approve one asset; reject one asset; feedback on specific assets (or let the agent route it); go back; **final approval** | `Decision`, `Feedback` (+ resulting versions), asset statuses, `final_approval` |

Each `Decision` records who (`actor_name`), when, the stage before and after,
and details. `python run.py history --campaign <id>` prints them.

## Why decisions are data, not prompts

A fake checkpoint is an `input()` whose answer is printed and forgotten. Here,
the answer becomes part of the campaign:

* the next task's message is built from saved state ("Concepts SELECTED BY
  THE HUMAN…", "REJECTED by the human…", "HUMAN FEEDBACK…");
* validators enforce it (an outline using an unselected concept is refused;
  a concept batch that repeats a rejected idea is refused);
* transitions require it (`transition()` raises without a matching recorded
  human decision).

## Why the model can't approve its own work

1. It has no tool that records decisions or changes stage — every tool is a read.
2. Human-gated transitions require a `Decision(actor="human")` that exists in
   state and matches the exact edge. A review that says "APPROVED" is just text
   (see `tests/test_approvals.py::test_model_cannot_approve_by_saying_so`).
3. Final approval also needs an approver name, `--confirm` on the command line
   (or typing your name interactively), and, if critical issues remain, an
   explicit acknowledgement.
4. Export refuses anything not approved, and verifies each approved file's
   SHA-256 against the hash recorded at approval.

An AI reviewer finding no issues means "no issues found", never "approved".

## Targeted revisions

Feedback is routed to specific assets (by the human, or by the model within
the list of real asset IDs). Only those assets get new versions and are
re-reviewed. Other assets — including ones you approved individually — keep
their versions and approvals. Revising an approved asset clears its approval
so the new version needs a new one.
