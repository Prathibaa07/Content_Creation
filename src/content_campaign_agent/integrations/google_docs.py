"""Optional Google Docs writer: copies APPROVED campaign assets into new private Google Docs.

STATUS: implemented and unit-tested against mocked HTTP responses only.
It has NOT been verified against a live Google account in this repository.

Guardrails:

* Only runs for campaigns at APPROVED or EXPORTED (explicit human approval).
* Requires an explicit `confirm=True` (the CLI's `--confirm` flag) every time.
* Creates **new private documents** in the token owner's Drive. It never
  shares them, never edits existing docs and never publishes anything.
* Least privilege: `https://www.googleapis.com/auth/drive.file` lets the app
  create files and access only the files it created.
* The model has no access to this module. It is a human-run export step.
"""

from __future__ import annotations

from typing import Any

import httpx

from ..models import CampaignState, Stage
from ..storage import CampaignStore

DOCS_API = "https://docs.googleapis.com/v1/documents"
WRITE_SCOPE = "https://www.googleapis.com/auth/drive.file"


class DocsError(RuntimeError):
    pass


class GoogleDocsWriter:
    def __init__(self, access_token: str, *, client: httpx.Client | None = None):
        if not access_token:
            raise DocsError("GOOGLE_ACCESS_TOKEN is not set.")
        self.client = client or httpx.Client(timeout=30)
        self.headers = {"Authorization": f"Bearer {access_token}"}

    def _post(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self.client.post(url, json=payload, headers=self.headers)
        except httpx.HTTPError as exc:
            raise DocsError(f"Network error talking to Google Docs: {exc}") from exc
        if response.status_code >= 400:
            hint = {401: "token expired", 403: f"token needs the {WRITE_SCOPE} scope", 429: "rate limited"}
            raise DocsError(f"Google Docs API {response.status_code}: "
                            f"{hint.get(response.status_code, response.text[:200])}")
        return response.json()

    def create_document(self, title: str, text: str) -> dict[str, str]:
        doc = self._post(DOCS_API, {"title": title})
        doc_id = doc["documentId"]
        self._post(f"{DOCS_API}/{doc_id}:batchUpdate",
                   {"requests": [{"insertText": {"location": {"index": 1}, "text": text}}]})
        return {"document_id": doc_id, "url": f"https://docs.google.com/document/d/{doc_id}/edit", "title": title}


def push_approved_assets(store: CampaignStore, state: CampaignState, writer: GoogleDocsWriter, *,
                         confirm: bool) -> list[dict[str, str]]:
    if not confirm:
        raise DocsError("Refusing to write to Google Docs without explicit confirmation (--confirm).")
    if state.stage not in (Stage.APPROVED, Stage.EXPORTED) or not state.final_approval.approved:
        raise DocsError("Only human-approved campaigns can be copied to Google Docs.")
    created = []
    for asset_id, version_no in sorted(state.final_approval.approved_versions.items()):
        version = state.assets[asset_id].version(version_no)
        assert version is not None
        text = store.read_text(state.campaign_id, version.file)
        title = f"[Approved draft — NOT published] {state.campaign_name} — {asset_id} v{version_no}"
        created.append({"asset_id": asset_id, **writer.create_document(title, text)})
    return created
