"""
Backend-only Supabase Storage wrapper for the ScrapeScout Company Knowledge Base.

Security and compliance design:
- Uses an injected Supabase client (never reads or exposes credentials).
- Targets the private `company-knowledge` bucket by default (never creates buckets
  or modifies Storage policies).
- Enforces organization-scoped 4-segment storage paths:
      <organization_id>/<document_id>/<version_id>/<filename>
- Prevents overwriting existing immutable document versions (`upsert: "false"`).
- Sanitizes all raised exceptions so raw SDK details or tokens are never leaked.
"""

from typing import Any


BUCKET_NAME = "company-knowledge"

_DUPLICATE_ERROR_MARKERS = (
    "already exists",
    "resource already exists",
    "duplicate",
    "409",
)

_NOT_FOUND_ERROR_MARKERS = (
    "not found",
    "no such key",
    "object not found",
    "404",
)


class KnowledgeStorageError(RuntimeError):
    """Raised when a Knowledge Base storage operation fails."""


class DocumentVersionExistsError(KnowledgeStorageError):
    """Raised when attempting to overwrite an existing document version."""


class DocumentNotFoundError(KnowledgeStorageError):
    """Raised when a requested document object cannot be found in Storage."""


def _has_control_chars(value: str) -> bool:
    """Return True if the string contains null bytes or ASCII control characters."""
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_path_part(value: str, field_name: str) -> str:
    """Validate one path segment to prevent traversal and unsafe characters."""
    if not isinstance(value, str) or _has_control_chars(value):
        raise ValueError(f"Invalid {field_name}.")

    cleaned = value.strip()

    if (
        not cleaned
        or cleaned != value
        or cleaned in {".", ".."}
        or "/" in cleaned
        or "\\" in cleaned
    ):
        raise ValueError(f"Invalid {field_name}.")

    if field_name == "filename":
        lowered = cleaned.casefold()
        if not (lowered.endswith(".pdf") or lowered.endswith(".docx")):
            raise ValueError("Invalid filename.")

    return cleaned


def _matches_error_markers(exc_or_text: Any, markers: tuple[str, ...]) -> bool:
    """Inspect an exception or error payload for known storage error conditions."""
    status_code = getattr(exc_or_text, "statusCode", None)
    if status_code is None:
        status_code = getattr(exc_or_text, "status_code", None)

    parts = [str(exc_or_text or "")]
    if status_code is not None:
        parts.append(str(status_code))

    if isinstance(exc_or_text, dict):
        parts.extend(str(v) for v in exc_or_text.values() if v is not None)

    combined = " ".join(parts).lower()
    return any(marker in combined for marker in markers)


class KnowledgeStorageService:
    """Backend-only wrapper around an injected Supabase Storage client."""

    def __init__(
        self,
        supabase_client: Any,
        bucket_name: str = BUCKET_NAME,
    ):
        if supabase_client is None or not hasattr(supabase_client, "storage"):
            raise ValueError("A valid Supabase client with storage support is required.")

        if (
            not isinstance(bucket_name, str)
            or not bucket_name.strip()
            or _has_control_chars(bucket_name)
            or "/" in bucket_name
            or "\\" in bucket_name
        ):
            raise ValueError("A valid bucket name is required.")

        self._client = supabase_client
        self._bucket_name = bucket_name.strip()

    @property
    def bucket_name(self) -> str:
        """Return the configured private storage bucket name."""
        return self._bucket_name

    @staticmethod
    def build_storage_path(
        organization_id: str,
        document_id: str,
        version_id: str,
        filename: str,
    ) -> str:
        """Build a safe, organization-scoped immutable object path."""
        organization_id = _validate_path_part(
            organization_id, "organization ID"
        )
        document_id = _validate_path_part(
            document_id, "document ID"
        )
        version_id = _validate_path_part(
            version_id, "version ID"
        )
        filename = _validate_path_part(filename, "filename")

        return (
            f"{organization_id}/{document_id}/"
            f"{version_id}/{filename}"
        )

    @classmethod
    def validate_storage_path(
        cls,
        storage_path: str,
        organization_id: str,
    ) -> str:
        """
        Validate that a storage path is strictly organization-scoped with
        the 4-segment layout `<organization_id>/<document_id>/<version_id>/<filename>`.
        """
        if (
            not isinstance(storage_path, str)
            or not storage_path.strip()
            or _has_control_chars(storage_path)
            or "\\" in storage_path
            or storage_path.startswith("/")
            or storage_path.endswith("/")
        ):
            raise ValueError("Invalid storage path.")

        if storage_path != storage_path.strip():
            raise ValueError("Invalid storage path.")

        segments = storage_path.split("/")
        if len(segments) != 4:
            raise ValueError(
                "Storage path must follow "
                "'<organization_id>/<document_id>/<version_id>/<filename>'."
            )

        org_part = _validate_path_part(segments[0], "organization ID")
        doc_part = _validate_path_part(segments[1], "document ID")
        ver_part = _validate_path_part(segments[2], "version ID")
        file_part = _validate_path_part(segments[3], "filename")

        if not isinstance(organization_id, str):
            raise ValueError("Organization ID is required.")
        expected_org = _validate_path_part(organization_id, "organization ID")
        if org_part != expected_org:
            raise ValueError(
                "Storage path does not belong to the specified organization."
            )

        return f"{org_part}/{doc_part}/{ver_part}/{file_part}"

    def _bucket(self) -> Any:
        return self._client.storage.from_(self._bucket_name)

    def upload_document(
        self,
        storage_path: str,
        file_bytes: bytes,
        content_type: str,
        organization_id: str,
    ) -> Any:
        """
        Upload a new immutable document version.

        Always passes `upsert="false"` so existing document versions cannot
        be overwritten. Raises DocumentVersionExistsError on version conflict.
        """
        validated_path = self.validate_storage_path(
            storage_path,
            organization_id=organization_id,
        )

        if not isinstance(file_bytes, bytes) or not file_bytes:
            raise ValueError("Document content must not be empty.")

        if (
            not isinstance(content_type, str)
            or not content_type.strip()
            or _has_control_chars(content_type)
        ):
            raise ValueError("Content type is required.")

        cleaned_content_type = content_type.strip()

        try:
            result = self._bucket().upload(
                path=validated_path,
                file=file_bytes,
                file_options={
                    "content-type": cleaned_content_type,
                    "upsert": "false",
                },
            )
        except DocumentVersionExistsError:
            raise
        except Exception as exc:
            if _matches_error_markers(exc, _DUPLICATE_ERROR_MARKERS):
                raise DocumentVersionExistsError(
                    "Document version already exists and cannot be overwritten."
                ) from exc
            raise KnowledgeStorageError(
                "Could not upload the document."
            ) from exc

        if isinstance(result, dict) and result.get("error"):
            if _matches_error_markers(result, _DUPLICATE_ERROR_MARKERS):
                raise DocumentVersionExistsError(
                    "Document version already exists and cannot be overwritten."
                )
            raise KnowledgeStorageError("Could not upload the document.")

        return result

    def download_document(
        self,
        storage_path: str,
        organization_id: str,
    ) -> bytes:
        """Download a document version through the backend."""
        validated_path = self.validate_storage_path(
            storage_path,
            organization_id=organization_id,
        )

        try:
            result = self._bucket().download(validated_path)

            if not isinstance(result, bytes):
                raise KnowledgeStorageError(
                    "Storage returned an invalid document."
                )

            return result

        except KnowledgeStorageError:
            raise
        except Exception as exc:
            if _matches_error_markers(exc, _NOT_FOUND_ERROR_MARKERS):
                raise DocumentNotFoundError(
                    "Requested document was not found in storage."
                ) from exc
            raise KnowledgeStorageError(
                "Could not download the document."
            ) from exc

    def delete_document(
        self,
        storage_path: str,
        organization_id: str,
    ) -> Any:
        """Delete one document version object after backend authorization."""
        validated_path = self.validate_storage_path(
            storage_path,
            organization_id=organization_id,
        )

        try:
            result = self._bucket().remove([validated_path])
        except Exception as exc:
            raise KnowledgeStorageError(
                "Could not delete the document."
            ) from exc

        if isinstance(result, dict) and result.get("error"):
            raise KnowledgeStorageError("Could not delete the document.")

        return result
