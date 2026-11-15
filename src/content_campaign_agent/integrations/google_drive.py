"""Optional, read-only Google Drive adapter (Drive API v3 over HTTPS).

STATUS: implemented and unit-tested against mocked HTTP responses only.
It has NOT been verified against a live Google account in this repository.
See docs/integrating-google-workspace.md before using it.

Design:

* **Least privilege.** Needs an OAuth access token with the
  `https://www.googleapis.com/auth/drive.readonly` scope — read, never write.
* **One folder only.** Every query is restricted to GOOGLE_DRIVE_FOLDER_ID,
  and `read()` refuses files whose parent is not that folder, so the agent
  can't wander through unrelated documents.
* **Auth is separate from the agent.** The token comes from the environment;
  the model never sees it and has no tool to request one.
* **Errors are explicit** (401/403/404/429 mapped to actionable messages).
"""

from __future__ import annotations

from typing import Any

import httpx

DRIVE_API = "https://www.googleapis.com/drive/v3"
READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
TEXT_MIME_TYPES = {"text/plain", "text/markdown", "application/json"}
GOOGLE_DOC = "application/vnd.google-apps.document"


class DriveError(RuntimeError):
    pass


def _explain(response: httpx.Response) -> str:
    hints = {401: "Access token missing or expired — get a new token.",
             403: f"Permission denied — the token needs the {READ_SCOPE} scope and access to the folder.",
             404: "Not found — check the file/folder ID and that it is shared with this account.",
             429: "Rate limited — wait and retry."}
    return f"Google Drive API {response.status_code}: {hints.get(response.status_code, response.text[:200])}"


class GoogleDriveReader:
    def __init__(self, access_token: str, folder_id: str, *, client: httpx.Client | None = None):
        if not access_token:
            raise DriveError("GOOGLE_ACCESS_TOKEN is not set.")
        if not folder_id:
            raise DriveError("GOOGLE_DRIVE_FOLDER_ID is not set — the reader only works inside one folder.")
        self.folder_id = folder_id
        self.client = client or httpx.Client(timeout=30)
        self.headers = {"Authorization": f"Bearer {access_token}"}

    def _get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        try:
            response = self.client.get(url, params=params, headers=self.headers)
        except httpx.HTTPError as exc:
            raise DriveError(f"Network error talking to Google Drive: {exc}") from exc
        if response.status_code >= 400:
            raise DriveError(_explain(response))
        return response

    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        escaped = query.replace("\\", "\\\\").replace("'", "\\'")
        q = f"'{self.folder_id}' in parents and trashed = false"
        if query.strip():
            q += f" and fullText contains '{escaped}'"
        data = self._get(f"{DRIVE_API}/files", {"q": q, "pageSize": max(1, min(limit, 50)),
                                                "fields": "files(id,name,mimeType,modifiedTime)"}).json()
        return [{"document_id": f"gdrive/{f['id']}", "title": f["name"], "mime_type": f["mimeType"],
                 "modified": f.get("modifiedTime"), "trust": "internal_reference"} for f in data.get("files", [])]

    def read(self, file_id: str) -> dict[str, Any]:
        file_id = file_id.removeprefix("gdrive/")
        meta = self._get(f"{DRIVE_API}/files/{file_id}", {"fields": "id,name,mimeType,parents"}).json()
        if self.folder_id not in (meta.get("parents") or []):
            raise DriveError("Refusing to read a file outside the configured folder.")
        mime = meta.get("mimeType", "")
        if mime == GOOGLE_DOC:
            text = self._get(f"{DRIVE_API}/files/{file_id}/export", {"mimeType": "text/plain"}).text
        elif mime in TEXT_MIME_TYPES:
            text = self._get(f"{DRIVE_API}/files/{file_id}", {"alt": "media"}).text
        else:
            raise DriveError(f"Unsupported file type {mime!r}; export it as a Google Doc or text file.")
        return {"document_id": f"gdrive/{file_id}", "title": meta.get("name"), "content": text,
                "trust": "internal_reference"}
