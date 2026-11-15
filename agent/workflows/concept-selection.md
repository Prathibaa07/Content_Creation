# Workflow: Concept selection (human checkpoint 1)

This checkpoint belongs to the human. The application shows the 10 concepts
and waits. The human can:

- select one or more compatible concepts (up to four);
- ask for changes to a specific concept;
- reject specific concepts or the whole set (with a reason);
- ask for 10 new concepts, optionally with extra direction.

Every choice is saved as a human decision with a timestamp. Rejected
concepts are remembered and must not return in later batches.

## When you are asked to revise one concept

- Keep its number. Apply the requested change fully.
- Keep it distinct from the other nine.
- Keep supporting facts tied to approved claim IDs.
- Explain what changed in `what_changed`.

You never select concepts yourself and never treat a high rating as a
selection.
