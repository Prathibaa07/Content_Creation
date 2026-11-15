# Production considerations

This is an educational project with fictional data. Before using the pattern
for a real brand, think through the following.

## External integrations
Every integration is a new way to leak data or take actions. Start read-only,
scope each to the minimum (one folder, one document type), and add write
access only for clearly bounded, human-triggered steps.

## Authentication
Keep credentials out of prompts, logs, repos and model context. Use OAuth with
refresh tokens in a secrets manager, rotate keys, and give each environment
its own credentials. The model should never be able to request or see a token.

## Workflow persistence
JSON files are perfect for one person on one machine. Teams need a database
(SQLite → Postgres) with row-level locking or optimistic concurrency (this
project's `revision` counter is a starting point), backups, and migrations for
the state schema (`schema_version`).

## Approval audit trails
Record who approved what, when, at which version, with which content hash —
this project does. In production, tie `actor_name` to authenticated identity,
make the log append-only, and require role-based approval (e.g. Product signs
off claims, Legal signs off regulated language).

## Data privacy
Don't send customer data to the model unless you must. Personas should be
built from aggregated insights, not individual records. Check your model
provider's data retention settings (this project sets `store=False`).

## Editorial governance
Decide which checks are mandatory, who can override them
(`--acknowledge-issues`), and how the claims register is maintained. The
register is only as good as the process that keeps it current.

## Prompt injection
Any retrieved text can contain instructions. Defenses here are layered: trust
labels and warnings on tool output, a system prompt that treats documents as
data, deterministic claim checks on every output, no write/publish tools, and
human approval. None is sufficient alone; together they limit the blast radius.

## Content ownership
Clarify who owns generated content, how it's attributed, and whether your
brand's policies require disclosing AI assistance.

## Model costs
Costs scale with research depth, concept batches, assets and review rounds.
Controls here: per-task iteration/tool limits, bounded retries and
auto-revisions, a per-campaign token budget, and usage tracking in
`state.json`. Use smaller models for routing/review where quality allows.

## Version management
Never overwrite approved content. Keep every version with its parent,
feedback and change summary (this project's `versions/` folder). Export only
hash-verified approved versions.

## Publishing permissions
Keep publishing a separate system with its own authorization. If you add a
publishing integration, require a second, explicit, per-asset human action,
log it, and make it reversible where the platform allows.

## Monitoring and evaluations
Log every task with a trace ID (this project writes `logs/*.jsonl`). Run the
deterministic eval suite in CI and the model-judged evals on a schedule or
before model upgrades; track pass rates over time rather than trusting one run.

## Error recovery
Design every step to be resumable and idempotent: save after each unit of
work, record failures, and give humans an escape hatch (`cancel-pending`) when
an automated step keeps failing.
