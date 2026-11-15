"""Optional Google adapters, tested against mocked HTTP only (not verified against live accounts)."""

from __future__ import annotations

import json

import httpx
import pytest

from content_campaign_agent.integrations.google_docs import DocsError, GoogleDocsWriter, push_approved_assets
from content_campaign_agent.integrations.google_drive import DriveError, GoogleDriveReader
from content_campaign_agent.workflows import approvals

FOLDER = "folder123"


def drive_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_drive_search_is_scoped_to_one_folder():
    seen = {}

    def handler(request: httpx.Request):
        seen["q"] = request.url.params["q"]
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json={"files": [{"id": "abc", "name": "Brand notes", "mimeType":
                                                    "application/vnd.google-apps.document"}]})

    reader = GoogleDriveReader("tok", FOLDER, client=drive_client(handler))
    results = reader.search("brand's voice")
    assert results[0]["document_id"] == "gdrive/abc"
    assert f"'{FOLDER}' in parents" in seen["q"] and "brand\\'s voice" in seen["q"]
    assert seen["auth"] == "Bearer tok"


def test_drive_read_refuses_files_outside_folder():
    def handler(request):
        return httpx.Response(200, json={"id": "x", "name": "Payroll", "mimeType": "text/plain", "parents": ["other"]})

    with pytest.raises(DriveError, match="outside the configured folder"):
        GoogleDriveReader("tok", FOLDER, client=drive_client(handler)).read("x")


def test_drive_read_exports_google_doc_as_text():
    def handler(request):
        if request.url.path.endswith("/export"):
            return httpx.Response(200, text="Doc body")
        return httpx.Response(200, json={"id": "d", "name": "Brief", "mimeType": "application/vnd.google-apps.document",
                                         "parents": [FOLDER]})

    doc = GoogleDriveReader("tok", FOLDER, client=drive_client(handler)).read("gdrive/d")
    assert doc["content"] == "Doc body"


@pytest.mark.parametrize("status,hint", [(401, "expired"), (403, "drive.readonly"), (429, "Rate limited")])
def test_drive_errors_are_explained(status, hint):
    reader = GoogleDriveReader("tok", FOLDER, client=drive_client(lambda r: httpx.Response(status, text="no")))
    with pytest.raises(DriveError, match=hint):
        reader.search("x")


def test_drive_requires_config():
    with pytest.raises(DriveError):
        GoogleDriveReader("", FOLDER)
    with pytest.raises(DriveError):
        GoogleDriveReader("tok", "")


def test_docs_push_requires_confirmation_and_approval(sb):
    state = sb.to_final_review()
    writer = GoogleDocsWriter("tok", client=drive_client(lambda r: httpx.Response(500)))
    with pytest.raises(DocsError, match="confirmation"):
        push_approved_assets(sb.store, state, writer, confirm=False)
    with pytest.raises(DocsError, match="human-approved"):
        push_approved_assets(sb.store, state, writer, confirm=True)


def test_docs_push_creates_private_docs_for_approved_versions(sb):
    state = sb.to_final_review()
    approvals.approve_campaign(sb.store, state, actor_name="Alex")
    state = sb.reload(state)
    calls = []

    def handler(request: httpx.Request):
        body = json.loads(request.content or b"{}")
        calls.append((request.url.path, body))
        if request.url.path.endswith(":batchUpdate"):
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"documentId": f"doc{len(calls)}"})

    created = push_approved_assets(sb.store, state, GoogleDocsWriter("tok", client=drive_client(handler)), confirm=True)
    assert len(created) == 5 and all("NOT published" in c["title"] for c in created)
    assert not any("permissions" in path for path, _ in calls)  # never shares
