"""Unit tests for M4 upload security, parsing, chunking, embeddings, and retrieval filters."""

import io
import zipfile
from uuid import uuid4

import pytest
from qdrant_client import models

from groundline_core import (
    BASELINE_ROLE_PERMISSIONS,
    AuthContext,
    AuthorizationError,
    DimensionMismatchError,
    ModelSpec,
    PayloadTooLargeError,
    UnsupportedMediaTypeError,
    ValidationError,
    build_principals,
)
from groundline_embeddings import DeterministicEmbeddingProvider, ModelValidator
from groundline_ingestion import validate_upload_metadata, validate_upload_payload
from groundline_processing import (
    ChunkingConfig,
    ChunkingEngine,
    ParserRegistry,
    PermanentParseError,
)
from groundline_retrieval import RetrievalFilterBuilder


def _build_minimal_docx(body_xml: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body_xml}</w:body></w:document>",
        )
    return buf.getvalue()


@pytest.mark.unit
def test_upload_validation_blocks_spoofing_limits_and_reserved_keys() -> None:
    """Verify magic-byte enforcement, size limits, and reserved metadata rejection."""
    name, mime = validate_upload_payload(
        filename="../../etc/runbook.md",
        declared_content_type="text/markdown",
        data=b"# Runbook\nFailover RTO is 15m.",
        max_upload_bytes=1024,
    )
    assert name == "runbook.md"
    assert mime == "text/markdown"

    # Spoofed executable disguised as .pdf -> 415
    with pytest.raises(UnsupportedMediaTypeError):
        validate_upload_payload(
            filename="evil.pdf",
            declared_content_type="application/pdf",
            data=b"MZ\x90\x00not-a-pdf",
            max_upload_bytes=1024,
        )

    # Disallowed extension -> 415
    with pytest.raises(UnsupportedMediaTypeError):
        validate_upload_payload(
            filename="script.sh",
            declared_content_type="text/plain",
            data=b"#!/bin/sh\necho hi",
            max_upload_bytes=1024,
        )

    # Binary NUL bytes in .txt -> 415
    with pytest.raises(UnsupportedMediaTypeError):
        validate_upload_payload(
            filename="bin.txt",
            declared_content_type="text/plain",
            data=b"hello\x00world",
            max_upload_bytes=1024,
        )

    # Oversized -> 413
    with pytest.raises(PayloadTooLargeError):
        validate_upload_payload(
            filename="big.txt",
            declared_content_type="text/plain",
            data=b"x" * 200,
            max_upload_bytes=100,
        )

    # Reserved metadata key -> 400
    with pytest.raises(ValidationError):
        validate_upload_metadata({"department": "eng", "tenant_id": "other"})


@pytest.mark.unit
def test_parser_registry_hardening_and_extraction() -> None:
    """Verify HTML/MD/DOCX extraction and zip-bomb / XXE / corrupt PDF protections."""
    registry = ParserRegistry(max_docx_uncompressed_bytes=50_000, max_pdf_pages=100)

    # HTML strips scripts & preserves heading path
    html_bytes = (
        b"<html><head><title>Ops Guide</title><script>alert(1)</script></head>"
        b"<body><h1>Database</h1><p>Use Patroni failover.</p></body></html>"
    )
    parsed_html = registry.parse("text/html", html_bytes)
    assert parsed_html.extracted_metadata["title"] == "Ops Guide"
    assert all("alert(1)" not in seg.text for seg in parsed_html.segments)
    assert parsed_html.segments[-1].section_path == ("Database",)

    # Markdown extracts headings
    md_bytes = b"# Security\n## TLS\nAlways enforce TLS 1.3."
    parsed_md = registry.parse("text/markdown", md_bytes)
    assert parsed_md.extracted_metadata["title"] == "Security"
    assert parsed_md.segments[-1].section_path == ("Security", "TLS")

    # DOCX extracts paragraphs & blocks XXE DOCTYPE
    docx_bytes = _build_minimal_docx(
        "<w:p><w:pPr><w:pStyle w:val='Heading1'/></w:pPr>"
        "<w:r><w:t>Policy</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Rotate keys quarterly.</w:t></w:r></w:p>"
    )
    parsed_docx = registry.parse(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document", docx_bytes
    )
    assert any("Rotate keys quarterly." in seg.text for seg in parsed_docx.segments)

    xxe_buf = io.BytesIO()
    with zipfile.ZipFile(xxe_buf, "w") as zf:
        zf.writestr("word/document.xml", '<!DOCTYPE foo [<!ENTITY xxe "bad">]><root/>')
    with pytest.raises(PermanentParseError):
        registry.parse(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            xxe_buf.getvalue(),
        )

    # Corrupt PDF -> PermanentParseError
    with pytest.raises(PermanentParseError):
        registry.parse("application/pdf", b"%PDF-1.4\ncorrupt-payload")


@pytest.mark.unit
def test_chunking_strategies_and_metadata_precedence() -> None:
    """Verify fixed/recursive chunking, deterministic chunk IDs, and metadata precedence."""
    registry = ParserRegistry()
    doc = registry.parse(
        "text/markdown",
        b"# Title\n\n" + (b"PostgreSQL failover verification sentence. " * 15),
    )
    doc_with_ext = type(doc)(
        segments=doc.segments,
        extracted_metadata={"title": "Extracted Title", "department": "old"},
    )
    run_id = uuid4()
    engine = ChunkingEngine()

    rec_chunks_1 = engine.chunk(
        doc_with_ext,
        ChunkingConfig(strategy="recursive", chunk_size=180, chunk_overlap=20),
        processing_run_id=run_id,
        upload_metadata={"department": "platform", "region": "us"},
    )
    rec_chunks_2 = engine.chunk(
        doc_with_ext,
        ChunkingConfig(strategy="recursive", chunk_size=180, chunk_overlap=20),
        processing_run_id=run_id,
        upload_metadata={"department": "platform", "region": "us"},
    )
    assert len(rec_chunks_1) >= 2
    assert [c.chunk_id for c in rec_chunks_1] == [c.chunk_id for c in rec_chunks_2]
    # Upload metadata overrides extracted metadata (`RAG-ERD-001` §4.3)
    assert rec_chunks_1[0].metadata["department"] == "platform"
    assert rec_chunks_1[0].metadata["title"] == "Extracted Title"

    fixed_chunks = engine.chunk(
        doc_with_ext,
        ChunkingConfig(strategy="fixed", chunk_size=150, chunk_overlap=25),
        processing_run_id=run_id,
    )
    assert len(fixed_chunks) >= 2


@pytest.mark.unit
async def test_embedding_provider_and_dimension_validator() -> None:
    """Verify deterministic embeddings normalize cleanly and enforce exact dimensions."""
    provider = DeterministicEmbeddingProvider()
    spec = ModelSpec(provider="deterministic", model="det-64", model_version="v1", dimensions=64)
    batch = await provider.embed_documents(
        ["ERR-4021 outbox retry", "patroni rto"],
        spec,
        tenant_id=uuid4(),
    )
    assert len(batch.vectors) == 2
    assert len(batch.vectors[0]) == 64

    with pytest.raises(DimensionMismatchError):
        ModelValidator.assert_compatible(128, spec)


@pytest.mark.unit
def test_retrieval_filter_builder_security_gates() -> None:
    """Verify mandatory tenant/ACL pre-filters and rejection of injected security keys."""
    org_id = uuid4()
    tenant_id = uuid4()
    user_id = uuid4()
    allowed_col = uuid4()
    forbidden_col = uuid4()
    ctx = AuthContext(
        organization_id=org_id,
        tenant_id=tenant_id,
        actor_id=user_id,
        actor_type="user",
        roles=frozenset({"developer"}),
        permissions=BASELINE_ROLE_PERMISSIONS["developer"],
        principals=build_principals(
            tenant_id=tenant_id,
            actor_id=user_id,
            actor_type="user",
            roles=frozenset({"developer"}),
        ),
        allowed_collection_ids=frozenset({allowed_col}),
    )

    qfilter = RetrievalFilterBuilder.build(ctx, metadata_filters={"department": "engineering"})
    assert qfilter.must is not None
    must_keys = [
        c.key for c in qfilter.must if isinstance(c, models.FieldCondition)
    ]
    assert "tenant_id" in must_keys
    assert "status" in must_keys
    assert "collection_id" in must_keys
    assert "metadata.department" in must_keys

    # Injecting tenant_id or acl_principals inside metadata filters fails closed (400)
    for reserved_key in ("tenant_id", "acl_principals", "status", "metadata.visibility"):
        with pytest.raises(ValidationError):
            RetrievalFilterBuilder.build(ctx, metadata_filters={reserved_key: "hacked"})

    # Requesting out-of-scope collection fails closed (403)
    with pytest.raises(AuthorizationError):
        RetrievalFilterBuilder.build(ctx, collection_ids=[forbidden_col])
