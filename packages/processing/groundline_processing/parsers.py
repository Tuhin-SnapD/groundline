"""Format-specific document parsers with security guards (`FR-01`, `FR-02`, `RAG-SEC-001` §4)."""

import io
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from markdown_it import MarkdownIt
from pypdf import PdfReader

from groundline_core import GroundlineError

_WHITESPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class PermanentParseError(GroundlineError):
    """Raised on corrupt, encrypted, empty, or zip-bomb documents (no retries)."""

    status_code = 422
    error_code = "PERMANENT_PARSE_ERROR"
    title = "Document Parse Error"


@dataclass(frozen=True, slots=True)
class ParsedSegment:
    """Normalized structural segment preserving page numbers and section headings."""

    text: str
    page_number: int | None = None
    section_path: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """Parsed and normalized document output with extracted metadata."""

    segments: list[ParsedSegment]
    extracted_metadata: dict[str, Any] = field(default_factory=dict)


def normalize_text(raw: str) -> str:
    """Apply Unicode NFC normalization and collapse noisy horizontal whitespace."""
    nfc = unicodedata.normalize("NFC", raw.replace("\r\n", "\n").replace("\r", "\n"))
    lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in nfc.split("\n")]
    joined = "\n".join(lines)
    return _MULTI_NEWLINE_RE.sub("\n\n", joined).strip()


class _SafeHTMLTextExtractor(HTMLParser):
    """Extracts headings and visible text while discarding script/style/svg subtrees."""

    _IGNORED_TAGS = frozenset({"script", "style", "noscript", "svg"})
    _HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignore_depth = 0
        self._in_title = False
        self._active_heading_level: int | None = None
        self._heading_buf: list[str] = []
        self._title_buf: list[str] = []
        self._heading_stack: list[tuple[int, str]] = []
        self._text_buf: list[str] = []
        self.segments: list[ParsedSegment] = []

    @property
    def title(self) -> str | None:
        cleaned = normalize_text("".join(self._title_buf))
        return cleaned or None

    def _flush_text(self) -> None:
        text = normalize_text("".join(self._text_buf))
        self._text_buf.clear()
        if text:
            path = tuple(title for _, title in self._heading_stack)
            self.segments.append(ParsedSegment(text=text, section_path=path))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        _ = attrs
        lower = tag.lower()
        if lower in self._IGNORED_TAGS:
            self._ignore_depth += 1
            return
        if self._ignore_depth > 0:
            return
        if lower == "title":
            self._in_title = True
        elif lower in self._HEADING_TAGS:
            self._flush_text()
            self._active_heading_level = int(lower[1:])
            self._heading_buf.clear()
        elif lower in {"p", "div", "li", "tr", "br", "section", "article"}:
            self._text_buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in self._IGNORED_TAGS:
            self._ignore_depth = max(0, self._ignore_depth - 1)
            return
        if self._ignore_depth > 0:
            return
        if lower == "title":
            self._in_title = False
        elif lower in self._HEADING_TAGS and self._active_heading_level is not None:
            heading_text = normalize_text("".join(self._heading_buf))
            level = self._active_heading_level
            self._active_heading_level = None
            self._heading_buf.clear()
            if heading_text:
                while self._heading_stack and self._heading_stack[-1][0] >= level:
                    self._heading_stack.pop()
                self._heading_stack.append((level, heading_text))
                self.segments.append(
                    ParsedSegment(
                        text=heading_text,
                        section_path=tuple(t for _, t in self._heading_stack),
                    )
                )

    def handle_data(self, data: str) -> None:
        if self._ignore_depth > 0:
            return
        if self._in_title:
            self._title_buf.append(data)
        elif self._active_heading_level is not None:
            self._heading_buf.append(data)
        else:
            self._text_buf.append(data)

    def close(self) -> None:
        super().close()
        self._flush_text()


class ParserRegistry:
    """Dispatches supported document formats cleanly to hardened parsers."""

    def __init__(
        self,
        *,
        max_docx_uncompressed_bytes: int = 100 * 1024 * 1024,
        max_pdf_pages: int = 2000,
    ) -> None:
        self._max_docx_uncompressed_bytes = max_docx_uncompressed_bytes
        self._max_pdf_pages = max_pdf_pages
        self._md = MarkdownIt("commonmark")

    def parse(self, content_type: str, data: bytes) -> ParsedDocument:
        """Parse document bytes into normalized structural segments + extracted metadata."""
        mime = content_type.split(";", maxsplit=1)[0].strip().lower()
        if mime == "application/pdf":
            return self._parse_pdf(data)
        if mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            return self._parse_docx(data)
        if mime == "text/html":
            return self._parse_html(data)
        if mime in {"text/markdown", "text/x-markdown"}:
            return self._parse_markdown(data)
        if mime == "text/plain":
            return self._parse_txt(data)
        raise PermanentParseError(f"Unsupported MIME type for parser: {mime}")

    def _parse_pdf(self, data: bytes) -> ParsedDocument:
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise PermanentParseError("Encrypted PDFs cannot be ingested without decryption.")
            page_count = len(reader.pages)
            if page_count == 0 or page_count > self._max_pdf_pages:
                raise PermanentParseError(
                    f"PDF page count {page_count} outside allowed range (1..{self._max_pdf_pages})."
                )
            segments: list[ParsedSegment] = []
            for idx, page in enumerate(reader.pages, start=1):
                extracted = normalize_text(page.extract_text() or "")
                if extracted:
                    segments.append(ParsedSegment(text=extracted, page_number=idx))
            if not segments:
                raise PermanentParseError("PDF contains zero extractable text.")

            meta: dict[str, Any] = {"mime_type": "application/pdf", "page_count": page_count}
            if reader.metadata:
                if reader.metadata.title:
                    meta["title"] = str(reader.metadata.title).strip()
                if reader.metadata.author:
                    meta["author"] = str(reader.metadata.author).strip()
            return ParsedDocument(segments=segments, extracted_metadata=meta)
        except PermanentParseError:
            raise
        except Exception as exc:
            raise PermanentParseError(f"Failed to parse PDF: {type(exc).__name__}") from exc

    def _parse_docx(self, data: bytes) -> ParsedDocument:
        compressed_size = max(1, len(data))
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                total_uncompressed = sum(info.file_size for info in zf.infolist())
                if total_uncompressed > self._max_docx_uncompressed_bytes:
                    raise PermanentParseError("DOCX uncompressed payload exceeds safety limit.")
                if (
                    (total_uncompressed / compressed_size) > 100.0
                    and total_uncompressed > 1_048_576
                ):
                    raise PermanentParseError("DOCX archive expansion ratio exceeds safety limit.")
                if "word/document.xml" not in zf.namelist():
                    raise PermanentParseError("Missing word/document.xml in DOCX package.")
                xml_bytes = zf.read("word/document.xml")
        except PermanentParseError:
            raise
        except Exception as exc:
            raise PermanentParseError(f"Corrupt DOCX archive: {type(exc).__name__}") from exc

        upper_prefix = xml_bytes[:4096].upper()
        if b"<!DOCTYPE" in upper_prefix or b"<!ENTITY" in upper_prefix:
            raise PermanentParseError("DOCX XML contains disallowed DOCTYPE or ENTITY declaration.")

        try:
            root = ET.fromstring(xml_bytes)  # noqa: S314  # DOCTYPE/ENTITY explicitly rejected above
        except Exception as exc:
            raise PermanentParseError(f"Invalid DOCX XML content: {type(exc).__name__}") from exc

        segments: list[ParsedSegment] = []
        heading_stack: list[tuple[int, str]] = []

        for para in root.iter(f"{_WORD_NS}p"):
            style_el = para.find(f"{_WORD_NS}pPr/{_WORD_NS}pStyle")
            style_val = style_el.attrib.get(f"{_WORD_NS}val", "") if style_el is not None else ""
            texts = [t.text for t in para.iter(f"{_WORD_NS}t") if t.text]
            para_text = normalize_text("".join(texts))
            if not para_text:
                continue

            heading_match = re.match(r"Heading([1-6])$", style_val, re.IGNORECASE)
            if heading_match:
                level = int(heading_match.group(1))
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, para_text))

            segments.append(
                ParsedSegment(
                    text=para_text,
                    section_path=tuple(t for _, t in heading_stack),
                )
            )

        if not segments:
            raise PermanentParseError("DOCX document contains zero extractable text.")

        return ParsedDocument(
            segments=segments,
            extracted_metadata={
                "mime_type": (
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                )
            },
        )

    def _parse_html(self, data: bytes) -> ParsedDocument:
        try:
            raw_html = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PermanentParseError("HTML document is not valid UTF-8.") from exc

        extractor = _SafeHTMLTextExtractor()
        extractor.feed(raw_html)
        extractor.close()
        if not extractor.segments:
            raise PermanentParseError("HTML document contains zero visible text.")

        meta: dict[str, Any] = {"mime_type": "text/html"}
        if extractor.title:
            meta["title"] = extractor.title
        return ParsedDocument(segments=extractor.segments, extracted_metadata=meta)

    def _parse_markdown(self, data: bytes) -> ParsedDocument:
        try:
            raw_md = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PermanentParseError("Markdown document is not valid UTF-8.") from exc

        tokens = self._md.parse(raw_md)
        segments: list[ParsedSegment] = []
        heading_stack: list[tuple[int, str]] = []
        in_heading_level: int | None = None
        first_title: str | None = None

        for tok in tokens:
            if tok.type == "heading_open":
                in_heading_level = int(tok.tag[1:])
            elif tok.type == "heading_close":
                in_heading_level = None
            elif tok.type == "inline":
                cleaned = normalize_text(tok.content)
                if not cleaned:
                    continue
                if in_heading_level is not None:
                    while heading_stack and heading_stack[-1][0] >= in_heading_level:
                        heading_stack.pop()
                    heading_stack.append((in_heading_level, cleaned))
                    if first_title is None and in_heading_level == 1:
                        first_title = cleaned
                segments.append(
                    ParsedSegment(
                        text=cleaned,
                        section_path=tuple(t for _, t in heading_stack),
                    )
                )
            elif tok.type in {"fence", "code_block"}:
                cleaned = normalize_text(tok.content)
                if cleaned:
                    segments.append(
                        ParsedSegment(
                            text=cleaned,
                            section_path=tuple(t for _, t in heading_stack),
                        )
                    )

        if not segments:
            cleaned_all = normalize_text(raw_md)
            if not cleaned_all:
                raise PermanentParseError("Markdown document is empty.")
            segments.append(ParsedSegment(text=cleaned_all))

        meta: dict[str, Any] = {"mime_type": "text/markdown"}
        if first_title:
            meta["title"] = first_title
        return ParsedDocument(segments=segments, extracted_metadata=meta)

    def _parse_txt(self, data: bytes) -> ParsedDocument:
        try:
            raw_txt = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PermanentParseError("Text document is not valid UTF-8.") from exc

        cleaned = normalize_text(raw_txt)
        if not cleaned:
            raise PermanentParseError("Text document is empty.")
        paragraphs = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
        return ParsedDocument(
            segments=[ParsedSegment(text=p) for p in paragraphs],
            extracted_metadata={"mime_type": "text/plain"},
        )
