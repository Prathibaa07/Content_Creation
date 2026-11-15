# Campaign workflow (Skill version)

This mirrors the Python project's explicit stage machine, adapted to a
conversation.

```
RESEARCH → CONCEPTS ──► [CHECKPOINT 1: human selects / changes / rejects]
        → OUTLINE ────► [CHECKPOINT 2: human approves or requests changes]
        → DRAFTS → EDITORIAL REVIEW (one self-fix pass)
        → [CHECKPOINT 3: human feedback ⇄ targeted revision]
        → APPROVED (explicit human words only) → EXPORT (files/summary; never publish)
```

## Rules for moving between stages

| From | To | Allowed when |
|---|---|---|
| Concepts | Outline | The user named which concept(s) to develop. A rating, a "these look good", or your own preference is **not** a selection. |
| Outline | Drafts | The user explicitly approved the outline ("approve", "go ahead and draft"). |
| Review | Approved | The user explicitly approved the campaign. Ask to confirm if ambiguous. |
| Any checkpoint | Earlier stage | The user asks to go back. Keep history; don't delete earlier work. |

If the user asks you to "just write everything", explain briefly that the
checkpoints are the point of this workflow and offer to move quickly through
them (e.g. present concepts and a recommended outline in one message) — but
still wait for their selection before drafting.

## Campaign State block

Keep this updated in your replies after each checkpoint (collapse it when
long). It is also the file to save for resuming in a later session.

```markdown
## Campaign State — <campaign name>
- Stage: AWAITING_CONCEPT_SELECTION | AWAITING_OUTLINE_APPROVAL | AWAITING_FINAL_REVIEW | APPROVED
- Mode: A (Northstar sample) | B (user's business)
- Brief: <one line> · Products: <ids> · Personas: <ids> · Deliverables: <asset → channel>
- Concept batches: 1 (rejected: "too leak-focused"), 2 (active)
- Selected concepts: #3 Stop Ruining Your Work Bag; #5 A Day in the Life (selected by user, <date>)
- Rejected concepts: batch 1 all — reason: "…"
- Outline: v2 — APPROVED by user
- Assets:
  - blog-article — v1 — approved by user
  - social-instagram — v2 (v1: salesy → v2: educational, per feedback F1) — awaiting review
  - email-announcement — v1 — open item: [LAUNCH DATE]
- Feedback log: F1 "Instagram too salesy" → social-instagram v2
- Open items to verify: launch date (Operations); sign-up URL (Marketing)
- Final approval: not yet
```

## Version labels

Every revision gets a new label (v1, v2, …). Show the latest by default; keep
earlier versions available on request. When summarizing a revision, say what
changed and what stayed the same.

## Saving work (when tools allow)

- **File creation available** (e.g. code execution / file tools): save
  `campaign-state.md`, one Markdown file per asset version
  (`social-instagram-v2.md`), and after approval an `approved/` set with a
  `manifest.json`.
- **A connected document tool** (Google Docs, Drive, Notion…): offer to
  create private drafts there. Ask before writing anything; never share or
  publish.
- **Neither:** tell the user to copy the Campaign State block and drafts, and
  paste them back to resume.
