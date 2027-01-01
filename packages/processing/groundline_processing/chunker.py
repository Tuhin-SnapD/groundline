"""Configurable chunking engine with deterministic IDs & metadata merging (`FR-02`)."""

import hashlib
import itertools
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from groundline_core import ConfigurationError
from groundline_processing.parsers import ParsedDocument, ParsedSegment

ChunkingStrategy = Literal["fixed", "recursive", "structure_aware", "semantic"]


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    """Versioned chunking parameters from `IndexConfiguration`."""

    strategy: ChunkingStrategy = "recursive"
    chunk_size: int = 800
    chunk_overlap: int = 120

    def validate(self) -> None:
        """Verify chunk bounds prevent degenerate zero-progress splitting."""
        if self.chunk_size < 50:
            raise ConfigurationError("chunk_size must be at least 50 characters.")
        if self.chunk_overlap < 0 or self.chunk_overlap >= self.chunk_size:
            raise ConfigurationError("chunk_overlap must be >= 0 and < chunk_size.")


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    """Materialized chunk ready for embedding and PostgreSQL/Qdrant persistence."""

    chunk_id: UUID
    chunk_index: int
    content: str
    content_hash: str
    token_count: int
    source_location: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)


def merge_chunk_metadata(
    *,
    extracted_metadata: dict[str, Any],
    upload_metadata: dict[str, Any],
    system_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge metadata following `RAG-ERD-001` §4.3 (`extracted < upload < system`)."""
    merged: dict[str, Any] = dict(extracted_metadata)
    merged.update(upload_metadata)
    if system_metadata:
        merged.update(system_metadata)
    return merged


def _split_recursive(text: str, *, chunk_size: int, chunk_overlap: int) -> list[str]:
    if len(text) <= chunk_size:
        return [text]

    separators = ("\n\n", "\n", ". ", " ", "")
    for sep in separators:
        if sep and sep not in text:
            continue
        if sep == "":
            break

        parts = text.split(sep)
        chunks: list[str] = []
        current = ""
        for part in parts:
            candidate = f"{current}{sep}{part}".strip() if current else part.strip()
            if len(candidate) <= chunk_size:
                current = candidate
                continue
            if current:
                chunks.append(current)
            if len(part) > chunk_size:
                chunks.extend(
                    _split_recursive(part, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
                )
                current = ""
            else:
                current = part.strip()
        if current:
            chunks.append(current)

        if chunk_overlap > 0 and len(chunks) > 1:
            overlapped: list[str] = [chunks[0]]
            for prev, cur in itertools.pairwise(chunks):
                tail = prev[-chunk_overlap:].lstrip()
                combined = f"{tail} {cur}".strip()
                overlapped.append(combined if len(combined) <= chunk_size + chunk_overlap else cur)
            return overlapped
        return chunks

    return _split_fixed(text, chunk_size=chunk_size, chunk_overlap=chunk_overlap)


def _split_fixed(text: str, *, chunk_size: int, chunk_overlap: int) -> list[str]:
    if len(text) <= chunk_size:
        return [text]
    step = chunk_size - chunk_overlap
    result: list[str] = []
    start = 0
    while start < len(text):
        piece = text[start : start + chunk_size].strip()
        if piece:
            result.append(piece)
        if start + chunk_size >= len(text):
            break
        start += step
    return result


class ChunkingEngine:
    """Produces deterministic chunks with source offsets and merged metadata."""

    def chunk(
        self,
        doc: ParsedDocument,
        config: ChunkingConfig,
        *,
        processing_run_id: UUID,
        upload_metadata: dict[str, Any] | None = None,
    ) -> list[ChunkDraft]:
        """Split parsed document segments into indexed `ChunkDraft` objects."""
        config.validate()
        merged_meta = merge_chunk_metadata(
            extracted_metadata=doc.extracted_metadata,
            upload_metadata=upload_metadata or {},
        )

        raw_entries: list[tuple[str, ParsedSegment, int, int]] = []
        cursor = 0

        if config.strategy == "fixed":
            joined = "\n\n".join(seg.text for seg in doc.segments)
            base_seg = doc.segments[0]
            for piece in _split_fixed(
                joined, chunk_size=config.chunk_size, chunk_overlap=config.chunk_overlap
            ):
                start = joined.find(piece, max(0, cursor - config.chunk_overlap))
                if start < 0:
                    start = cursor
                end = start + len(piece)
                cursor = end
                raw_entries.append((piece, base_seg, start, end))
        else:
            # Recursive & structure_aware preserve segment boundaries, page numbers, & headings
            grouped_buffers: list[tuple[list[str], ParsedSegment]] = []
            for seg in doc.segments:
                if (
                    grouped_buffers
                    and grouped_buffers[-1][1].section_path == seg.section_path
                    and grouped_buffers[-1][1].page_number == seg.page_number
                    and sum(len(s) for s in grouped_buffers[-1][0]) + len(seg.text) + 2
                    <= config.chunk_size
                ):
                    grouped_buffers[-1][0].append(seg.text)
                else:
                    grouped_buffers.append(([seg.text], seg))

            for parts, seg in grouped_buffers:
                block = "\n\n".join(parts)
                pieces = _split_recursive(
                    block, chunk_size=config.chunk_size, chunk_overlap=config.chunk_overlap
                )
                for piece in pieces:
                    start = cursor
                    end = start + len(piece)
                    cursor = end + 1
                    raw_entries.append((piece, seg, start, end))

        drafts: list[ChunkDraft] = []
        for idx, (content, seg, char_start, char_end) in enumerate(raw_entries):
            chunk_id = uuid5(NAMESPACE_URL, f"groundline:chunk:{processing_run_id}:{idx}")
            content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
            token_count = max(1, len(content.split()))
            source_location: dict[str, Any] = {
                "char_start": char_start,
                "char_end": char_end,
                "section_path": list(seg.section_path),
            }
            if seg.page_number is not None:
                source_location["page_start"] = seg.page_number
                source_location["page_end"] = seg.page_number

            drafts.append(
                ChunkDraft(
                    chunk_id=chunk_id,
                    chunk_index=idx,
                    content=content,
                    content_hash=content_hash,
                    token_count=token_count,
                    source_location=source_location,
                    metadata=dict(merged_meta),
                )
            )
        return drafts
