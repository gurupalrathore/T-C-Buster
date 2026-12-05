"""
File text extraction utilities for T&C Buster.

Supports `.txt`, `.md`, `.html`/`.htm`, `.docx`, and `.pdf` uploads without
requiring third-party binary dependencies (uses `pypdf` when installed and
falls back to a pure-Python PDF stream extractor otherwise).
"""

from __future__ import annotations

import html
import io
import re
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path
from typing import Final
import xml.etree.ElementTree as ET

SUPPORTED_EXTENSIONS: Final[tuple[str, ...]] = (".txt", ".md", ".html", ".htm", ".docx", ".pdf")
MAX_UPLOAD_BYTES: Final[int] = 5 * 1024 * 1024  # 5 MB


class FileExtractionError(ValueError):
    """Raised when an uploaded file cannot be parsed into readable policy text."""


class _VisibleTextHTMLParser(HTMLParser):
    """Extract readable body text from HTML while ignoring script/style blocks."""

    _SKIP_TAGS: Final[set[str]] = {"script", "style", "noscript", "svg"}
    _BLOCK_TAGS: Final[set[str]] = {
        "p", "div", "section", "article", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "br",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        if tag_l in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and tag_l in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and tag_l in self._BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        return _normalize_extracted_text(raw)


def _normalize_extracted_text(text: str) -> str:
    """Collapse noisy spacing while keeping paragraph breaks intact."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    collapsed = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", collapsed).strip()


def _extract_plain_text(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return _normalize_extracted_text(raw_bytes.decode(encoding))
        except UnicodeDecodeError:
            continue
    raise FileExtractionError("Unable to decode text file encoding.")


def _extract_html(raw_bytes: bytes) -> str:
    decoded = _extract_plain_text(raw_bytes)
    parser = _VisibleTextHTMLParser()
    parser.feed(decoded)
    parser.close()
    return html.unescape(parser.get_text())


def _extract_docx(raw_bytes: bytes) -> str:
    """Extract paragraphs from `word/document.xml` inside a `.docx` archive."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
            if "word/document.xml" not in archive.namelist():
                raise FileExtractionError("Invalid .docx file: missing word/document.xml.")
            xml_bytes = archive.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        raise FileExtractionError("Invalid .docx file: corrupted ZIP structure.") from exc

    root = ET.fromstring(xml_bytes)
    ns_w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs: list[str] = []
    for para in root.iter(f"{ns_w}p"):
        runs = [node.text for node in para.iter(f"{ns_w}t") if node.text]
        line = "".join(runs).strip()
        if line:
            paragraphs.append(line)

    if not paragraphs:
        raise FileExtractionError("No readable text found inside the uploaded .docx file.")
    return _normalize_extracted_text("\n\n".join(paragraphs))


def _decode_pdf_literal(token: bytes) -> str:
    """Decode a PDF literal string `(...)` handling escapes and UTF-16BE BOM."""
    out = bytearray()
    i = 0
    n = len(token)
    escapes = {
        ord("n"): 10,
        ord("r"): 13,
        ord("t"): 9,
        ord("b"): 8,
        ord("f"): 12,
        ord("("): ord("("),
        ord(")"): ord(")"),
        ord("\\"): ord("\\"),
    }
    while i < n:
        ch = token[i]
        if ch == 92 and i + 1 < n:  # backslash
            nxt = token[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
                continue
            if 48 <= nxt <= 55:  # octal \ddd
                oct_digits = bytes([nxt])
                j = i + 2
                while j < min(i + 4, n) and 48 <= token[j] <= 55:
                    oct_digits += bytes([token[j]])
                    j += 1
                out.append(int(oct_digits, 8) & 0xFF)
                i = j
                continue
            if nxt in (10, 13):  # line continuation
                i += 2
                if nxt == 13 and i < n and token[i] == 10:
                    i += 1
                continue
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1

    raw = bytes(out)
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="ignore")
    return raw.decode("latin-1", errors="ignore")


def _extract_pdf_text_from_stream(stream: bytes) -> list[str]:
    """Pull text chunks from PDF `BT ... ET` content stream operators."""
    chunks: list[str] = []
    # Match TJ arrays or Tj/'/" literal strings
    tj_array_re = re.compile(rb"\[(.*?)\]\s*TJ", re.DOTALL)
    literal_re = re.compile(rb"\((?:\\.|[^\\()])*\)")
    single_tj_re = re.compile(rb"(\((?:\\.|[^\\()])*\))\s*(?:Tj|'|\" )")

    for block in re.findall(rb"BT(.*?)ET", stream, flags=re.DOTALL):
        line_parts: list[str] = []
        pos = 0
        # Walk occurrences in order by scanning TJ arrays and single Tj calls
        combined = re.compile(
            rb"\[((?:[^\[\]]|\((?:\\.|[^\\()])*\))*?)\]\s*TJ|(\((?:\\.|[^\\()])*\))\s*(?:Tj|'|\" )",
            re.DOTALL,
        )
        for match in combined.finditer(block[pos:]):
            if match.group(1) is not None:
                inner = match.group(1)
                for lit in literal_re.findall(inner):
                    line_parts.append(_decode_pdf_literal(lit[1:-1]))
            elif match.group(2) is not None:
                lit = match.group(2)
                line_parts.append(_decode_pdf_literal(lit[1:-1]))
        if not line_parts:
            for arr in tj_array_re.findall(block):
                for lit in literal_re.findall(arr):
                    line_parts.append(_decode_pdf_literal(lit[1:-1]))
            for lit in single_tj_re.findall(block):
                line_parts.append(_decode_pdf_literal(lit[1:-1]))
        joined = "".join(line_parts).strip()
        if joined:
            chunks.append(joined)
    return chunks


def _extract_pdf(raw_bytes: bytes) -> tuple[str, str]:
    """Extract text from a PDF using `pypdf` if available, else pure-Python zlib parsing."""
    if not raw_bytes.lstrip().startswith(b"%PDF"):
        raise FileExtractionError("Invalid .pdf file: missing %PDF header.")

    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = _normalize_extracted_text("\n\n".join(pages))
        if text:
            return text, "pypdf"
    except ImportError:
        pass
    except Exception as exc:
        raise FileExtractionError(f"Failed to read PDF: {exc}") from exc

    collected: list[str] = []
    for stream_match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, flags=re.DOTALL):
        payload = stream_match.group(1)
        decompressed: bytes | None = None
        try:
            decompressed = zlib.decompress(payload)
        except zlib.error:
            # Uncompressed text stream
            if b"BT" in payload and (b"Tj" in payload or b"TJ" in payload):
                decompressed = payload
        if decompressed:
            collected.extend(_extract_pdf_text_from_stream(decompressed))

    text = _normalize_extracted_text("\n".join(collected))
    if not text:
        raise FileExtractionError(
            "No selectable text could be extracted from this PDF (it may be scanned or use custom font encoding). "
            "Please paste the text directly or convert it to .txt / .docx."
        )
    return text, "pure_python_pdf"


def extract_text_from_bytes(filename: str, raw_bytes: bytes) -> dict[str, str | int]:
    """
    Extract plain text from an uploaded policy file.

    Returns a dictionary containing `filename`, `extension`, `text`, `char_count`, and `extractor`.
    """
    if not filename:
        raise FileExtractionError("Filename is required.")
    if not raw_bytes:
        raise FileExtractionError("Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise FileExtractionError("File exceeds the 5 MB upload limit.")

    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(SUPPORTED_EXTENSIONS)
        raise FileExtractionError(f"Unsupported file type '{ext or 'unknown'}'. Supported types: {supported}.")

    if ext in (".txt", ".md"):
        text = _extract_plain_text(raw_bytes)
        extractor = "plain_text"
    elif ext in (".html", ".htm"):
        text = _extract_html(raw_bytes)
        extractor = "html_parser"
    elif ext == ".docx":
        text = _extract_docx(raw_bytes)
        extractor = "docx_xml"
    else:
        text, extractor = _extract_pdf(raw_bytes)

    if not text:
        raise FileExtractionError("No readable text was found in the uploaded file.")

    return {
        "filename": Path(filename).name,
        "extension": ext,
        "text": text,
        "char_count": len(text),
        "extractor": extractor,
    }
