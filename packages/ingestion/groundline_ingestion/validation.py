"""File upload allowlist, magic-byte inspection, reserved metadata checks, and safe S3 keys."""

import io
import zipfile
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from groundline_core import PayloadTooLargeError, UnsupportedMediaTypeError, ValidationError

_EXT_TO_CANONICAL_MIME: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".html": "text/html",
    ".htm": "text/html",
}

_ALLOWED_MIMES: frozenset[str] = frozenset(_EXT_TO_CANONICAL_MIME.values())

RESERVED_METADATA_KEYS: frozenset[str] = frozenset(
    {
        "tenant_id",
        "collection_id",
        "document_id",
        "document_version_id",
        "index_config_id",
        "source_location",
        "status",
        "acl_principals",
        "acl_version",
        "visibility",
        "collection_visibility",
        "collection_acl_principals",
    }
)


def sanitize_filename(raw_filename: str | None) -> str:
    """Extract safe basename, preventing path traversal attacks."""
    candidate = PurePosixPath((raw_filename or "document.txt").replace("\\", "/")).name
    cleaned = candidate.strip()
    return cleaned or "document.txt"


def validate_upload_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Reject client metadata attempting to overwrite reserved security/system fields."""
    conflicts = sorted(set(metadata.keys()) & RESERVED_METADATA_KEYS)
    if conflicts:
        raise ValidationError(
            f"Upload metadata contains reserved system keys: {conflicts}.",
            error_code="VALIDATION_ERROR",
        )
    return dict(metadata)


def validate_upload_payload(
    *,
    filename: str | None,
    declared_content_type: str | None,
    data: bytes,
    max_upload_bytes: int,
) -> tuple[str, str]:
    """Validate extension, byte limit, MIME allowlist, and magic bytes; return `(name, mime)`."""
    safe_name = sanitize_filename(filename)
    suffix = PurePosixPath(safe_name).suffix.lower()
    if suffix not in _EXT_TO_CANONICAL_MIME:
        raise UnsupportedMediaTypeError(
            f"Unsupported file extension '{suffix or '<none>'}'. Allowed: PDF, DOCX, TXT, MD, HTML."
        )

    if len(data) == 0:
        raise ValidationError("Uploaded file is empty.", error_code="VALIDATION_ERROR")
    if len(data) > max_upload_bytes:
        raise PayloadTooLargeError(
            f"Uploaded file ({len(data)} bytes) exceeds max limit of {max_upload_bytes} bytes."
        )

    canonical_mime = _EXT_TO_CANONICAL_MIME[suffix]
    if declared_content_type:
        base_declared = declared_content_type.split(";", maxsplit=1)[0].strip().lower()
        if (
            base_declared != "application/octet-stream"
            and base_declared not in _ALLOWED_MIMES
            and not (canonical_mime == "text/markdown" and base_declared == "text/plain")
        ):
            raise UnsupportedMediaTypeError(
                f"Disallowed Content-Type '{base_declared}' for '{safe_name}'."
            )

    if canonical_mime == "application/pdf":
        if not data.lstrip().startswith(b"%PDF-"):
            raise UnsupportedMediaTypeError(
                "Magic bytes mismatch: expected '%PDF-' signature for PDF upload."
            )
    elif canonical_mime == _EXT_TO_CANONICAL_MIME[".docx"]:
        if not data.startswith(b"PK\x03\x04"):
            raise UnsupportedMediaTypeError(
                "Magic bytes mismatch: expected ZIP PK signature for DOCX upload."
            )
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                if "word/document.xml" not in zf.namelist():
                    raise UnsupportedMediaTypeError("Archive does not contain word/document.xml.")
        except zipfile.BadZipFile as exc:
            raise UnsupportedMediaTypeError("Corrupt DOCX ZIP container.") from exc
    else:
        # Check for binary executable / non-UTF8 spoofing on text-based formats
        if b"\x00" in data[:4096]:
            raise UnsupportedMediaTypeError(
                f"Binary NUL bytes detected in text upload '{safe_name}'."
            )
        try:
            data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UnsupportedMediaTypeError(
                f"Upload '{safe_name}' is not valid UTF-8 text."
            ) from exc

    return safe_name, canonical_mime


def build_object_storage_key(
    *,
    tenant_id: UUID,
    collection_id: UUID,
    document_id: UUID,
    version_id: UUID,
    sha256: str,
) -> str:
    """Generate deterministic non-user-controlled S3 object key (`RAG-SEC-001` §4)."""
    return (
        f"tenants/{tenant_id}/collections/{collection_id}/"
        f"documents/{document_id}/versions/{version_id}/source/{sha256}"
    )
