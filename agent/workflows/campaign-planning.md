# Workflow: Campaign planning (the whole map)

A campaign moves through explicit stages. You only ever work on the current
one; the application moves between them.

```
CAMPAIGN_CREATED → CONTEXT_GATHERING → CONCEPT_GENERATION
  → AWAITING_CONCEPT_SELECTION   (HUMAN checkpoint 1: choose concepts)
  → CONCEPTS_SELECTED → OUTLINE_GENERATION
  → AWAITING_OUTLINE_APPROVAL    (HUMAN checkpoint 2: approve outline)
  → DRAFT_GENERATION → EDITORIAL_REVIEW (+ bounded auto-revision)
  → AWAITING_FINAL_REVIEW        (HUMAN checkpoint 3: feedback / approve)
  ↔ REVISION_REQUESTED → EDITORIAL_REVIEW → AWAITING_FINAL_REVIEW
  → APPROVED (human only) → EXPORTED
```

What carries between stages is saved state: the research brief, every concept
batch, the human's selections and rejections, every outline version, every
draft version, every review and every piece of feedback. Treat earlier human
decisions as fixed unless a task explicitly reopens them.

Good campaigns:

- start from a real customer moment (persona) and a verified product truth (claim);
- pick one or two messaging pillars, not all of them;
- adapt the message to each channel instead of copying it;
- are honest about what is unconfirmed (launch date, offers, untested claims).
