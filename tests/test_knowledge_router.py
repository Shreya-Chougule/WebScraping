from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
import uuid

from docx import Document
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from backend.auth import CurrentUser, require_authenticated
from backend.src.knowledge.document_processor import validate_document
from backend.src.knowledge.models import (
    ApprovalStatus,
    DocumentStatus,
    KnowledgeDocument,
    KnowledgeDocumentVersion,
    KnowledgeReviewEvent,
    ProcessingStatus,
)
from backend.src.knowledge.repository import (
    KnowledgeConflictError,
    KnowledgeNotFoundError,
)
from backend.src.knowledge.router import (
    get_knowledge_service,
    router,
)
from backend.src.knowledge import router as knowledge_router_module


ORG_A = "10000000-0000-0000-0000-000000000001"
ORG_B = "20000000-0000-0000-0000-000000000002"
ACTOR_A = "30000000-0000-0000-0000-000000000003"
DOCUMENT_A = "40000000-0000-0000-0000-000000000004"
VERSION_A = "50000000-0000-0000-0000-000000000005"


def _docx_bytes() -> bytes:
    document = Document()
    document.add_paragraph("Approved company knowledge.")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _document(
    document_id: str = DOCUMENT_A,
    organization_id: str = ORG_A,
    status: DocumentStatus = DocumentStatus.ACTIVE,
) -> KnowledgeDocument:
    return KnowledgeDocument(
        id=document_id,
        organization_id=organization_id,
        title="Company guide",
        created_by=ACTOR_A,
        status=status,
        category="operations",
        created_at=datetime.now(timezone.utc),
    )


def _version(
    version_id: str = VERSION_A,
    document_id: str = DOCUMENT_A,
    organization_id: str = ORG_A,
    approval_status: ApprovalStatus = ApprovalStatus.PENDING,
) -> KnowledgeDocumentVersion:
    return KnowledgeDocumentVersion(
        id=version_id,
        document_id=document_id,
        organization_id=organization_id,
        version_number=1,
        storage_path=f"{organization_id}/{document_id}/{version_id}/guide.docx",
        original_filename="guide.docx",
        content_type=(
            "application/vnd.openxmlformats-officedocument."
            "wordprocessingml.document"
        ),
        file_size_bytes=100,
        sha256="a" * 64,
        uploaded_by=ACTOR_A,
        processing_status=ProcessingStatus.COMPLETED,
        approval_status=approval_status,
    )


class FakeKnowledgeService:
    def __init__(self):
        self.documents = {
            DOCUMENT_A: _document(),
            "60000000-0000-0000-0000-000000000006": _document(
                "60000000-0000-0000-0000-000000000006",
                ORG_B,
            ),
        }
        self.versions = {VERSION_A: _version()}
        self.events = [
            KnowledgeReviewEvent(
                id="70000000-0000-0000-0000-000000000007",
                document_id=DOCUMENT_A,
                version_id=VERSION_A,
                organization_id=ORG_A,
                actor_id=ACTOR_A,
                action="approved",
                created_at=datetime.now(timezone.utc),
                notes="Reviewed",
            )
        ]
        self.calls = []
        self.error = None

    def _raise_if_configured(self):
        if self.error is not None:
            raise self.error

    def list_documents(
        self,
        organization_id,
        *,
        status=None,
        category=None,
        include_retired=False,
        limit=None,
    ):
        self._raise_if_configured()
        self.calls.append(("list_documents", organization_id, limit))
        documents = [
            item
            for item in self.documents.values()
            if item.organization_id == organization_id
            and (include_retired or item.status == DocumentStatus.ACTIVE)
            and (status is None or item.status == status)
            and (category is None or item.category == category)
        ]
        return documents[:limit] if limit is not None else documents

    def get_document(self, organization_id, document_id):
        self._raise_if_configured()
        item = self.documents.get(document_id)
        return item if item and item.organization_id == organization_id else None

    def get_version_history(self, organization_id, document_id):
        self._raise_if_configured()
        document = self.get_document(organization_id, document_id)
        if document is None:
            raise KnowledgeNotFoundError("not found")
        return [
            version
            for version in self.versions.values()
            if version.document_id == document_id
            and version.organization_id == organization_id
        ]

    def list_review_events(self, organization_id, *, document_id=None, version_id=None):
        self._raise_if_configured()
        return [
            event
            for event in self.events
            if event.organization_id == organization_id
            and (document_id is None or event.document_id == document_id)
            and (version_id is None or event.version_id == version_id)
        ]

    def approve_version(self, **kwargs):
        self._raise_if_configured()
        self.calls.append(("approve_version", kwargs))
        version = self.versions[kwargs["version_id"]]
        approved = replace(version, approval_status=ApprovalStatus.APPROVED)
        self.versions[version.id] = approved
        event = replace(
            self.events[0],
            action="approved",
            actor_id=kwargs["actor_id"],
            notes=kwargs["notes"],
        )
        return approved, event

    def reject_version(self, **kwargs):
        self._raise_if_configured()
        self.calls.append(("reject_version", kwargs))
        version = self.versions[kwargs["version_id"]]
        rejected = replace(version, approval_status=ApprovalStatus.REJECTED)
        self.versions[version.id] = rejected
        event = replace(
            self.events[0],
            action="rejected",
            actor_id=kwargs["actor_id"],
            notes=kwargs["notes"],
        )
        return rejected, event

    def retire_document(self, organization_id, document_id, *, actor_role):
        self._raise_if_configured()
        document = self.documents.get(document_id)
        if document is None or document.organization_id != organization_id:
            raise KnowledgeNotFoundError("not found")
        retired = replace(document, status=DocumentStatus.RETIRED)
        self.documents[document_id] = retired
        return retired

    def download_version_file(self, organization_id, version_id):
        self._raise_if_configured()
        version = self.versions.get(version_id)
        if version is None or version.organization_id != organization_id:
            raise KnowledgeNotFoundError("not found")
        return version, b"private document bytes"

    def create_document_and_upload_version(self, **kwargs):
        self._raise_if_configured()
        self.calls.append(("upload", kwargs))
        content_type = validate_document(
            filename=kwargs["filename"],
            file_bytes=kwargs["file_bytes"],
            max_file_size=kwargs["max_file_size"],
        )
        document = _document(
            document_id=str(uuid.uuid4()),
            organization_id=kwargs["organization_id"],
        )
        document = replace(
            document,
            title=kwargs["title"],
            created_by=kwargs["actor_id"],
            description=kwargs["description"],
            category=kwargs["category"],
        )
        version_id = str(uuid.uuid4())
        version = replace(
            _version(
                version_id=version_id,
                document_id=document.id,
                organization_id=document.organization_id,
            ),
            content_type=content_type,
            file_size_bytes=len(kwargs["file_bytes"]),
            uploaded_by=kwargs["actor_id"],
        )
        self.documents[document.id] = document
        self.versions[version.id] = version
        return type("UploadResult", (), {"document": document, "version": version})()


def _current_user(role="employee", organization_id=ORG_A):
    return CurrentUser(
        id=ACTOR_A,
        email="member@example.test",
        role=role,
        organization_id=organization_id,
        membership_id="80000000-0000-0000-0000-000000000008",
    )


def _client(role="employee", organization_id=ORG_A):
    app = FastAPI()
    service = FakeKnowledgeService()
    user = {"value": _current_user(role, organization_id)}
    app.dependency_overrides[require_authenticated] = lambda: user["value"]
    app.dependency_overrides[get_knowledge_service] = lambda: service
    app.include_router(router)
    return TestClient(app), service, user


def test_knowledge_router_requires_authentication_and_scopes_document_reads():
    client, service, user = _client()
    response = client.get("/knowledge/documents")
    assert response.status_code == 200
    assert response.json()["documents"][0]["id"] == DOCUMENT_A
    assert "storage_path" not in response.text
    assert service.calls[-1] == ("list_documents", ORG_A, 50)

    user["value"] = _current_user("employee", ORG_B)
    cross_org = client.get(f"/knowledge/documents/{DOCUMENT_A}")
    assert cross_org.status_code == 404

    unauthenticated_app = FastAPI()
    unauthenticated_app.dependency_overrides[require_authenticated] = (
        lambda: (_ for _ in ()).throw(HTTPException(status_code=401))
    )
    unauthenticated_app.include_router(router)
    unauthenticated = TestClient(unauthenticated_app)
    assert unauthenticated.get("/knowledge/documents").status_code == 401


def test_knowledge_router_enforces_viewer_and_retired_document_restrictions():
    client, service, _ = _client(role="viewer")
    assert client.get("/knowledge/documents?include_retired=true").status_code == 403
    assert client.get("/knowledge/documents?status=retired").status_code == 403
    assert client.post(
        f"/knowledge/documents/{DOCUMENT_A}/versions/{VERSION_A}/approve",
        json={"notes": "review"},
    ).status_code == 403
    assert client.post(f"/knowledge/documents/{DOCUMENT_A}/retire").status_code == 403
    assert service.calls == []

    service.documents[DOCUMENT_A] = _document(status=DocumentStatus.RETIRED)
    assert client.get(f"/knowledge/documents/{DOCUMENT_A}").status_code == 404


def test_knowledge_router_approval_uses_verified_actor_and_rejection_requires_notes():
    client, service, user = _client(role="admin")
    approved = client.post(
        f"/knowledge/documents/{DOCUMENT_A}/versions/{VERSION_A}/approve",
        json={"notes": "approved after review"},
    )
    assert approved.status_code == 200
    call = service.calls[-1][1]
    assert call["organization_id"] == ORG_A
    assert call["actor_id"] == ACTOR_A
    assert call["actor_role"] == "admin"

    missing_notes = client.post(
        f"/knowledge/documents/{DOCUMENT_A}/versions/{VERSION_A}/reject",
        json={},
    )
    assert missing_notes.status_code == 422

    user["value"] = _current_user("viewer")
    assert client.get(
        f"/knowledge/documents/{DOCUMENT_A}/review-events"
    ).status_code == 403


def test_knowledge_router_hides_unapproved_downloads_and_never_returns_storage_path():
    client, service, _ = _client(role="employee")
    pending = client.get(f"/knowledge/versions/{VERSION_A}/download")
    assert pending.status_code == 404

    service.versions[VERSION_A] = replace(
        service.versions[VERSION_A],
        approval_status=ApprovalStatus.APPROVED,
    )
    approved = client.get(f"/knowledge/versions/{VERSION_A}/download")
    assert approved.status_code == 200
    assert approved.content == b"private document bytes"
    assert service.versions[VERSION_A].storage_path not in approved.text


def test_knowledge_router_upload_stream_is_bounded_and_uses_current_user_scope(monkeypatch):
    content = _docx_bytes()
    monkeypatch.setenv("KNOWLEDGE_MAX_FILE_SIZE_BYTES", str(len(content)))
    client, service, _ = _client(role="employee")
    response = client.post(
        "/knowledge/documents",
        data={
            "title": "New guide",
            "organization_id": ORG_B,
            "actor_id": ORG_B,
        },
        files={
            "file": (
                "guide.docx",
                content,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert response.status_code == 201
    upload_call = service.calls[-1][1]
    assert upload_call["organization_id"] == ORG_A
    assert upload_call["actor_id"] == ACTOR_A
    assert (
        response.json()["version"]["document_id"]
        == response.json()["document"]["id"]
    )
    assert response.json()["document"]["title"] == "New guide"
    assert "storage_path" not in response.text

    monkeypatch.setenv("KNOWLEDGE_MAX_FILE_SIZE_BYTES", str(len(content) - 1))
    oversized = client.post(
        "/knowledge/documents",
        data={"title": "Too large"},
        files={"file": ("guide.docx", content, "application/octet-stream")},
    )
    assert oversized.status_code == 413
    assert len([call for call in service.calls if call[0] == "upload"]) == 1


def test_knowledge_router_maps_malformed_upload_and_database_errors_to_safe_responses():
    client, service, _ = _client(role="admin")
    malformed = client.post(
        "/knowledge/documents",
        data={"title": "Broken"},
        files={"file": ("broken.pdf", b"not a PDF", "application/pdf")},
    )
    assert malformed.status_code == 422
    assert "storage_path" not in malformed.text

    service.error = KnowledgeConflictError("raw database details")
    conflict = client.post(
        f"/knowledge/documents/{DOCUMENT_A}/versions/{VERSION_A}/approve",
        json={},
    )
    assert conflict.status_code == 409
    assert "raw database details" not in conflict.text

    service.error = RuntimeError("unhandled failure")
    # Unexpected programming errors are not disguised as successful responses.
    try:
        client.get("/knowledge/documents")
    except RuntimeError as exc:
        assert str(exc) == "unhandled failure"
    else:
        raise AssertionError("Unexpected errors must propagate.")


def test_knowledge_router_limits_document_listing_and_admin_review_history():
    client, service, _ = _client(role="admin")
    assert client.get("/knowledge/documents?limit=101").status_code == 422

    review_events = client.get(
        f"/knowledge/documents/{DOCUMENT_A}/review-events"
    )
    assert review_events.status_code == 200
    assert review_events.json()["review_events"][0]["action"] == "approved"
    assert "actor_id" not in review_events.text
    assert "storage_path" not in review_events.text


def test_knowledge_service_provider_fails_closed_without_storage_database_client(monkeypatch):
    monkeypatch.setattr(knowledge_router_module, "_knowledge_client", None)
    with pytest.raises(HTTPException) as missing_client:
        get_knowledge_service()
    assert missing_client.value.status_code == 503

    monkeypatch.setattr(
        knowledge_router_module,
        "_knowledge_client",
        type("TableOnlyClient", (), {"table": lambda *_args: None})(),
    )
    with pytest.raises(HTTPException) as storage_unavailable:
        get_knowledge_service()
    assert storage_unavailable.value.status_code == 503
