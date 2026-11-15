# Integrating Google Drive and Google Docs

## Status — read this first

| Adapter | File | Implemented | Tested | Verified against a live Google account |
|---|---|---|---|---|
| Drive search/read (read-only, one folder) | `integrations/google_drive.py` | Yes | Unit tests with mocked HTTP | **No** |
| Docs export of approved assets (new private docs) | `integrations/google_docs.py` | Yes | Unit tests with mocked HTTP | **No** |
| Drive as a research source inside the agent's tools | — | **Not implemented** (exercise) | — | — |

The default project needs no Google account. Treat the adapters as reference
implementations to test with your own account before relying on them.

## Architecture

```
            (human runs a command)                    (agent never touches these)
drive-search ──► GoogleDriveReader ──► Drive API v3  (scope: drive.readonly, one folder)
push-to-docs ──► GoogleDocsWriter  ──► Docs API v1   (scope: drive.file, new private docs only)
                       ▲
             GOOGLE_ACCESS_TOKEN from .env (auth is outside the agent)
```

Design choices:

* **Least privilege.** Reading uses `https://www.googleapis.com/auth/drive.readonly`
  and is restricted to `GOOGLE_DRIVE_FOLDER_ID`; files whose parent isn't that
  folder are refused. Writing uses `https://www.googleapis.com/auth/drive.file`,
  which only allows access to files the app creates.
* **Auth separate from the agent.** The token is read from the environment by
  Python. The model never sees it and has no Google tools.
* **Explicit authorization for writes.** `push-to-docs` only runs for
  campaigns at `APPROVED`/`EXPORTED` and only with `--confirm`. It creates new
  documents titled `[Approved draft — NOT published] …`, never shares them and
  never edits existing documents.
* **Errors are explained.** 401 (expired token), 403 (missing scope/access),
  404 and 429 (rate limit) are mapped to actionable messages.

## Trying it

1. Create a Google Cloud project, enable the Drive and Docs APIs, and create an
   OAuth client (Desktop app). Add yourself as a test user.
2. Get a short-lived access token with only the scopes you need. One option for
   experimenting is the [OAuth 2.0 Playground](https://developers.google.com/oauthplayground)
   with your own client ID; another is `gcloud auth application-default login
   --scopes=...` followed by `gcloud auth application-default print-access-token`.
3. Put it in `.env`:
   ```
   GOOGLE_ACCESS_TOKEN=ya29....
   GOOGLE_DRIVE_FOLDER_ID=<the folder ID from its URL>
   ```
4. `python run.py drive-search --query "brand guidelines"`
5. After approving a campaign: `python run.py push-to-docs --campaign <id> --confirm`

Access tokens expire after about an hour. A production integration would use
a proper OAuth flow with refresh tokens stored in a secrets manager.

## Exercise: Drive as a research source

Add a `search_drive_documents` / `read_drive_document` tool pair in
`tools/research_tools.py` that wraps `GoogleDriveReader`, label results
`trust: internal_reference`, run the same injection detection as local
documents, and add them only when `GOOGLE_DRIVE_FOLDER_ID` is configured.

## Using the Claude Skill with Google connectors

Claude's own Google Drive/Docs connectors (if enabled in your Claude account)
are separate from this code. The Skill's `references/tool-configuration.md`
explains how it uses them — read only what you point it at, ask before
creating documents, never share or publish.
