"""
Mocked unit tests for backend.src.knowledge.storage_service.

All Supabase Storage interactions are mocked; no live Supabase connection,
bucket creation, SQL execution, or policy changes occur.
"""

from unittest.mock import MagicMock

import pytest

from backend.src.knowledge.document_processor import (
    DOCX_CONTENT_TYPE,
    PDF_CONTENT_TYPE,
)
from backend.src.knowledge.storage_service import (
    BUCKET_NAME,
    DocumentNotFoundError,
    DocumentVersionExistsError,
    KnowledgeStorageError,
    KnowledgeStorageService,
)


def make_mock_supabase():
    """Return a mocked Supabase client and its mocked bucket handle."""
    client = MagicMock()
    bucket = MagicMock()
    client.storage.from_.return_value = bucket
    return client, bucket


# ============================================================
# INITIALIZATION & BUCKET CONFIGURATION
# ============================================================


def test_init_requires_valid_supabase_client():
    with pytest.raises(ValueError, match="Supabase client"):
        KnowledgeStorageService(None)

    with pytest.raises(ValueError, match="Supabase client"):
        KnowledgeStorageService(object())


@pytest.mark.parametrize("bad_bucket", ["", "   ", "bad/bucket", "bad\\bucket", "bad\x00bucket", 123])
def test_init_rejects_invalid_bucket_name(bad_bucket):
    client, _ = make_mock_supabase()
    with pytest.raises(ValueError, match="bucket name"):
        KnowledgeStorageService(client, bucket_name=bad_bucket)


def test_defaults_to_private_company_knowledge_bucket_without_creating_it():
    client, _ = make_mock_supabase()
    service = KnowledgeStorageService(client)

    assert service.bucket_name == "company-knowledge"
    assert BUCKET_NAME == "company-knowledge"
    client.storage.create_bucket.assert_not_called()


# ============================================================
# ORGANIZATION-SCOPED PATH BUILDING & VALIDATION
# ============================================================


def test_build_storage_path_creates_organization_scoped_versioned_path():
    path = KnowledgeStorageService.build_storage_path(
        organization_id="org-trident",
        document_id="doc-001",
        version_id="v1",
        filename="company_profile.pdf",
    )

    assert path == "org-trident/doc-001/v1/company_profile.pdf"


@pytest.mark.parametrize(
    "bad_segment",
    [
        "",
        "   ",
        ".",
        "..",
        " .. ",
        " . ",
        "org/nested",
        "org\\nested",
        "org\x00id",
        "org\nid",
        "org\rid",
        None,
        42,
    ],
)
def test_build_storage_path_rejects_unsafe_segments(bad_segment):
    with pytest.raises(ValueError):
        KnowledgeStorageService.build_storage_path(
            organization_id=bad_segment,
            document_id="doc-1",
            version_id="v1",
            filename="file.pdf",
        )

    with pytest.raises(ValueError):
        KnowledgeStorageService.build_storage_path(
            organization_id="org-1",
            document_id="doc-1",
            version_id="v1",
            filename=bad_segment,
        )


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "   ",
        None,
        "/org-1/doc-1/v1/file.pdf",
        "org-1/doc-1/v1/file.pdf/",
        " org-1/doc-1/v1/file.pdf",
        "org-1/doc-1/v1/file.pdf ",
        "org-1/doc-1/file.pdf",
        "org-1/doc-1/v1/extra/file.pdf",
        "../org-2/doc-1/v1/file.pdf",
        "org-1/ .. /v1/file.pdf",
        "org-1\\doc-1\\v1\\file.pdf",
        "org-1/doc-1/v1/file\x00.pdf",
        "org-1/doc-1/v1/file\n.pdf",
    ],
)
def test_validate_storage_path_rejects_malformed_or_traversal_paths(bad_path):
    with pytest.raises(ValueError):
        KnowledgeStorageService.validate_storage_path(bad_path, organization_id="org-1")


def test_validate_storage_path_enforces_organization_scope_when_provided():
    path = "org-alpha/doc-1/v1/profile.pdf"

    assert (
        KnowledgeStorageService.validate_storage_path(path, organization_id="org-alpha")
        == path
    )

    with pytest.raises(ValueError, match="organization"):
        KnowledgeStorageService.validate_storage_path(path, organization_id="org-beta")


def test_validate_storage_path_requires_verified_organization():
    with pytest.raises(ValueError, match="Organization ID"):
        KnowledgeStorageService.validate_storage_path(
            "org-1/doc-1/v1/profile.pdf",
            organization_id=None,
        )


@pytest.mark.parametrize(
    "filename",
    ["profile.txt", "profile.exe", "../profile.pdf", "profile.pdf/extra", "profile pdf.pdf "],
)
def test_build_and_validate_storage_path_reject_malformed_filename(filename):
    with pytest.raises(ValueError):
        KnowledgeStorageService.build_storage_path(
            "org-1",
            "doc-1",
            "v1",
            filename,
        )


def test_operations_reject_missing_organization_context():
    client, bucket = make_mock_supabase()
    service = KnowledgeStorageService(client)

    with pytest.raises(ValueError, match="Organization ID"):
        service.upload_document(
            "org-1/doc-1/v1/profile.pdf",
            b"%PDF-1.4",
            PDF_CONTENT_TYPE,
            organization_id=None,
        )

    with pytest.raises(ValueError, match="Organization ID"):
        service.download_document(
            "org-1/doc-1/v1/profile.pdf",
            organization_id=None,
        )

    with pytest.raises(ValueError, match="Organization ID"):
        service.delete_document(
            "org-1/doc-1/v1/profile.pdf",
            organization_id=None,
        )

    bucket.upload.assert_not_called()
    bucket.download.assert_not_called()
    bucket.remove.assert_not_called()


# ============================================================
# UPLOAD & OVERWRITE PREVENTION
# ============================================================


def test_upload_document_uses_company_knowledge_bucket_and_disables_upsert():
    client, bucket = make_mock_supabase()
    bucket.upload.return_value = {"path": "org-1/doc-1/v1/profile.pdf"}
    service = KnowledgeStorageService(client)

    storage_path = service.build_storage_path("org-1", "doc-1", "v1", "profile.pdf")
    payload = b"%PDF-1.4 sample content"

    result = service.upload_document(
        storage_path=storage_path,
        file_bytes=payload,
        content_type=PDF_CONTENT_TYPE,
        organization_id="org-1",
    )

    assert result == {"path": "org-1/doc-1/v1/profile.pdf"}
    client.storage.from_.assert_called_once_with("company-knowledge")
    bucket.upload.assert_called_once_with(
        path="org-1/doc-1/v1/profile.pdf",
        file=payload,
        file_options={
            "content-type": PDF_CONTENT_TYPE,
            "upsert": "false",
        },
    )


def test_upload_new_version_uses_distinct_immutable_path():
    client, bucket = make_mock_supabase()
    bucket.upload.side_effect = [
        {"path": "org-1/doc-1/v1/deck.docx"},
        {"path": "org-1/doc-1/v2/deck.docx"},
    ]
    service = KnowledgeStorageService(client)

    path_v1 = service.build_storage_path("org-1", "doc-1", "v1", "deck.docx")
    path_v2 = service.build_storage_path("org-1", "doc-1", "v2", "deck.docx")

    assert path_v1 != path_v2

    service.upload_document(path_v1, b"PK\x03\x04v1", DOCX_CONTENT_TYPE, organization_id="org-1")
    service.upload_document(path_v2, b"PK\x03\x04v2", DOCX_CONTENT_TYPE, organization_id="org-1")

    assert bucket.upload.call_count == 2
    for call in bucket.upload.call_args_list:
        assert call.kwargs["file_options"]["upsert"] == "false"


def test_upload_raises_version_exists_error_on_duplicate_exception():
    client, bucket = make_mock_supabase()
    bucket.upload.side_effect = RuntimeError(
        "StorageApiError: The resource already exists (statusCode: 409)"
    )
    service = KnowledgeStorageService(client)
    storage_path = service.build_storage_path("org-1", "doc-1", "v1", "profile.pdf")

    with pytest.raises(DocumentVersionExistsError, match="already exists"):
        service.upload_document(storage_path, b"%PDF-1.4 data", PDF_CONTENT_TYPE, organization_id="org-1")


def test_upload_raises_version_exists_error_on_error_dict_response():
    client, bucket = make_mock_supabase()
    bucket.upload.return_value = {
        "statusCode": 409,
        "error": "Duplicate",
        "message": "The resource already exists",
    }
    service = KnowledgeStorageService(client)
    storage_path = service.build_storage_path("org-1", "doc-1", "v1", "profile.pdf")

    with pytest.raises(DocumentVersionExistsError):
        service.upload_document(storage_path, b"%PDF-1.4 data", PDF_CONTENT_TYPE, organization_id="org-1")


def test_upload_validates_inputs_before_calling_storage():
    client, bucket = make_mock_supabase()
    service = KnowledgeStorageService(client)
    valid_path = "org-1/doc-1/v1/profile.pdf"

    with pytest.raises(ValueError, match="empty"):
        service.upload_document(valid_path, b"", PDF_CONTENT_TYPE, organization_id="org-1")

    with pytest.raises(ValueError, match="empty"):
        service.upload_document(valid_path, "not-bytes", PDF_CONTENT_TYPE, organization_id="org-1")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="Content type"):
        service.upload_document(valid_path, b"%PDF-1.4", "   ", organization_id="org-1")

    with pytest.raises(ValueError, match="organization"):
        service.upload_document(
            valid_path,
            b"%PDF-1.4",
            PDF_CONTENT_TYPE,
            organization_id="org-other",
        )

    with pytest.raises(ValueError, match="Invalid organization ID"):
        service.upload_document("../escape/v1/file.pdf", b"%PDF-1.4", PDF_CONTENT_TYPE, organization_id="org-1")

    bucket.upload.assert_not_called()


def test_upload_sanitizes_unexpected_error_and_does_not_leak_credentials():
    client, bucket = make_mock_supabase()
    secret_token = "service-role-super-secret-jwt-token"
    bucket.upload.side_effect = RuntimeError(
        f"Connection failed with Authorization: Bearer {secret_token}"
    )
    service = KnowledgeStorageService(client)

    with pytest.raises(KnowledgeStorageError) as exc_info:
        service.upload_document(
            "org-1/doc-1/v1/profile.pdf",
            b"%PDF-1.4 data",
            PDF_CONTENT_TYPE,
            organization_id="org-1",
        )

    assert secret_token not in str(exc_info.value)
    assert "Could not upload the document." in str(exc_info.value)


# ============================================================
# DOWNLOAD & ERROR HANDLING
# ============================================================


def test_download_document_returns_bytes():
    client, bucket = make_mock_supabase()
    expected_bytes = b"%PDF-1.4 stored content"
    bucket.download.return_value = expected_bytes
    service = KnowledgeStorageService(client)

    result = service.download_document(
        "org-1/doc-1/v1/profile.pdf",
        organization_id="org-1",
    )

    assert result == expected_bytes
    client.storage.from_.assert_called_once_with("company-knowledge")
    bucket.download.assert_called_once_with("org-1/doc-1/v1/profile.pdf")


def test_download_rejects_invalid_or_cross_org_path():
    client, bucket = make_mock_supabase()
    service = KnowledgeStorageService(client)

    with pytest.raises(ValueError):
        service.download_document("org-1/doc-1/file.pdf", organization_id="org-1")

    with pytest.raises(ValueError, match="organization"):
        service.download_document(
            "org-1/doc-1/v1/profile.pdf",
            organization_id="org-2",
        )

    bucket.download.assert_not_called()


def test_download_raises_storage_error_for_non_bytes_response():
    client, bucket = make_mock_supabase()
    bucket.download.return_value = "unexpected-string"
    service = KnowledgeStorageService(client)

    with pytest.raises(KnowledgeStorageError, match="invalid document"):
        service.download_document("org-1/doc-1/v1/profile.pdf", organization_id="org-1")


def test_download_raises_not_found_error_on_404():
    client, bucket = make_mock_supabase()
    bucket.download.side_effect = RuntimeError("Object not found (404)")
    service = KnowledgeStorageService(client)

    with pytest.raises(DocumentNotFoundError, match="not found"):
        service.download_document("org-1/doc-1/v1/missing.pdf", organization_id="org-1")


def test_download_sanitizes_unexpected_errors():
    client, bucket = make_mock_supabase()
    secret_token = "sb-service-role-secret-key"
    bucket.download.side_effect = RuntimeError(f"500 error key={secret_token}")
    service = KnowledgeStorageService(client)

    with pytest.raises(KnowledgeStorageError) as exc_info:
        service.download_document("org-1/doc-1/v1/profile.pdf", organization_id="org-1")

    assert secret_token not in str(exc_info.value)
    assert "Could not download the document." in str(exc_info.value)


# ============================================================
# DELETE & ERROR HANDLING
# ============================================================


def test_delete_document_removes_object_from_private_bucket():
    client, bucket = make_mock_supabase()
    bucket.remove.return_value = [{"name": "org-1/doc-1/v1/profile.pdf"}]
    service = KnowledgeStorageService(client)

    result = service.delete_document(
        "org-1/doc-1/v1/profile.pdf",
        organization_id="org-1",
    )

    assert result == [{"name": "org-1/doc-1/v1/profile.pdf"}]
    client.storage.from_.assert_called_once_with("company-knowledge")
    bucket.remove.assert_called_once_with(["org-1/doc-1/v1/profile.pdf"])


def test_delete_rejects_invalid_or_cross_org_path():
    client, bucket = make_mock_supabase()
    service = KnowledgeStorageService(client)

    with pytest.raises(ValueError):
        service.delete_document("../other/doc/v1/profile.pdf", organization_id="org-1")

    with pytest.raises(ValueError, match="organization"):
        service.delete_document(
            "org-1/doc-1/v1/profile.pdf",
            organization_id="org-2",
        )

    bucket.remove.assert_not_called()


def test_delete_raises_sanitized_error_on_failure_or_error_dict():
    client, bucket = make_mock_supabase()
    secret_token = "service-role-delete-secret"
    bucket.remove.side_effect = RuntimeError(f"Remove failed token={secret_token}")
    service = KnowledgeStorageService(client)

    with pytest.raises(KnowledgeStorageError) as exc_info:
        service.delete_document("org-1/doc-1/v1/profile.pdf", organization_id="org-1")

    assert secret_token not in str(exc_info.value)
    assert "Could not delete the document." in str(exc_info.value)

    bucket.remove.side_effect = None
    bucket.remove.return_value = {"error": "Permission denied"}

    with pytest.raises(KnowledgeStorageError, match="Could not delete"):
        service.delete_document("org-1/doc-1/v1/profile.pdf", organization_id="org-1")
