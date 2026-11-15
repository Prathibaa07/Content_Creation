# Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Missing Python package: openai` | Virtual environment not active or dependencies not installed | Activate `.venv` and run `pip install -e ".[dev]"` |
| `OPENAI_API_KEY is not set` | No key in `.env` or environment | `cp .env.example .env`, add your key; or use `--offline-replay` |
| `Could not find the project root` | Running from another folder | `cd` into the repository, or set `CAMPAIGN_AGENT_PROJECT_ROOT` |
| `Invalid brief ...` | Brief JSON doesn't match the schema | Compare with `data/campaign-briefs/bottle-launch.json`; `asset_id` must be lowercase-hyphenated and unique |
| `Invalid campaign brief: Unknown product_id / persona_id / channel` | Brief references something not in the knowledge base | Check `knowledge-base/products/product-catalog.json`, `personas/`, `channels.json`; run `python run.py doctor` |
| `doctor` reports a claims mismatch | `product-claims.md` and `product-catalog.json` disagree | Make the register match the JSON (JSON wins) |
| `This action is only available at ...` | Command doesn't match the campaign's stage | `python run.py status --campaign <id>` shows the stage and next step |
| `⚠ The campaign paused: ...` | A model call, validation or budget failed; state is saved | Fix the cause, then `python run.py resume --campaign <id>` |
| Paused with `no valid submission` / `still invalid after N retries` | The model's structured output kept failing validation | Resume to retry; try a stronger model (`OPENAI_MODEL`) or higher `OPENAI_REASONING_EFFORT`; read the errors in `logs/<date>.jsonl` |
| `Offline replay has no recorded output for ...` | You took a path the replay doesn't cover | `python run.py cancel-pending --campaign <id>`, then follow the README walkthrough, or use a real API key |
| `Recorded output ... doesn't fit this campaign's choices` | In replay mode you selected concepts other than 3 and 5 | Start a new replay campaign and select 3,5 |
| `Campaign token budget ... used up` | `CAMPAIGN_TOKEN_BUDGET` reached | Raise it in `.env` and resume |
| API errors (401, 429, 5xx) | Invalid key, rate limits, outages | The SDK retries transient errors; check your key/quota, then resume |
| `Unresolved critical issues` on approve | The review found unsupported claims in current versions | Give feedback to fix them, reject the asset, or (after a human verified the claims) approve with `--acknowledge-issues` |
| `state.json for ... is invalid` | The file was hand-edited or corrupted | Restore from version control/backup; artifacts in the campaign folder are intact and readable |
| `changed on disk after approval (hash mismatch)` | An approved version file was edited | Revert the edit, or `reopen` and revise properly so a new version is recorded |
| Interactive prompts don't appear | Not a terminal (CI, pipes) | Use the non-interactive commands (`select`, `approve-outline`, …) or `--no-interactive` |
