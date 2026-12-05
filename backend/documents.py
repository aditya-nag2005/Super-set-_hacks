"""Policy and compliance documents uploaded with a run.

Accepted: PDF, DOCX, Markdown and plain text, up to 10 files of 10 MB. The type
is checked from the content (not just the name), text is extracted, and only the
text is used: it is added to the policy the eval generator, the semantic judge,
diagnosis and repair see. Uploaded files are untrusted input; they are parsed,
never executed.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePath
from xml.etree import ElementTree

MAX_FILES = 10
MAX_BYTES = 10 * 1024 * 1024
MAX_CHARS_PER_DOC = 60_000
MAX_TOTAL_CHARS = 150_000
MAX_PDF_PAGES = 200
MAX_DOCX_XML_BYTES = 30 * 1024 * 1024
KINDS = {".pdf": "pdf", ".docx": "docx", ".md": "markdown", ".markdown": "markdown", ".txt": "text"}
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocumentError(ValueError):
    """A document was rejected; the message is safe to show to the user."""


@dataclass
class PolicyDocument:
    name: str
    kind: str
    size: int
    text: str
    truncated: bool = False

    def summary(self) -> dict:
        return {"name": self.name, "kind": self.kind, "size": self.size, "chars": len(self.text), "truncated": self.truncated}


def safe_name(name: str) -> str:
    base = PurePath((name or "").replace("\\", "/")).name
    base = re.sub(r"[^\w.\- ]+", "_", base).strip(" .")
    return base[:120] or "document"


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise DocumentError("is password-protected")
    return "\n".join((page.extract_text() or "") for page in reader.pages[:MAX_PDF_PAGES])


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        try:
            info = z.getinfo("word/document.xml")
        except KeyError as exc:
            raise DocumentError("is not a Word document") from exc
        if info.file_size > MAX_DOCX_XML_BYTES:
            raise DocumentError("is too large once unpacked")
        root = ElementTree.fromstring(z.read(info))
    paragraphs = []
    for p in root.iter(f"{_W}p"):
        paragraphs.append("".join(t.text or "" for t in p.iter(f"{_W}t")))
    return "\n".join(paragraphs)


def extract(name: str, data: bytes) -> PolicyDocument:
    """Validate one uploaded file and return its text."""
    clean = safe_name(name)
    suffix = PurePath(clean).suffix.lower()
    kind = KINDS.get(suffix)
    if kind is None:
        raise DocumentError(f"{clean}: use PDF, DOCX, MD or TXT")
    if not data:
        raise DocumentError(f"{clean}: the file is empty")
    if len(data) > MAX_BYTES:
        raise DocumentError(f"{clean}: larger than 10 MB")
    try:
        if kind == "pdf":
            if not data.startswith(b"%PDF-"):
                raise DocumentError("is not a PDF")
            text = _pdf_text(data)
        elif kind == "docx":
            if not data.startswith(b"PK"):
                raise DocumentError("is not a Word document")
            text = _docx_text(data)
        else:
            if b"\x00" in data[:4096]:
                raise DocumentError("is not a text file")
            text = data.decode("utf-8", errors="replace")
    except DocumentError as exc:
        raise DocumentError(f"{clean}: {exc}") from None
    except Exception as exc:  # malformed file: report, never crash the request
        raise DocumentError(f"{clean}: could not be read ({type(exc).__name__})") from None
    text = re.sub(r"[ \t]+\n", "\n", text).strip()
    if not text:
        raise DocumentError(f"{clean}: no readable text (a scanned PDF needs OCR first)")
    truncated = len(text) > MAX_CHARS_PER_DOC
    return PolicyDocument(name=clean, kind=kind, size=len(data), text=text[:MAX_CHARS_PER_DOC], truncated=truncated)


def load_documents(files: list[tuple[str, bytes]]) -> list[PolicyDocument]:
    if len(files) > MAX_FILES:
        raise DocumentError(f"Only {MAX_FILES} documents per scan")
    docs: list[PolicyDocument] = []
    total = 0
    for name, data in files:
        doc = extract(name, data)
        if any(d.name == doc.name and d.size == doc.size for d in docs):
            continue
        room = MAX_TOTAL_CHARS - total
        if room <= 0:
            raise DocumentError("The documents together are too long; upload the policy sections that matter")
        if len(doc.text) > room:
            doc.text, doc.truncated = doc.text[:room], True
        total += len(doc.text)
        docs.append(doc)
    return docs


def render(docs: list[PolicyDocument]) -> str:
    """Policy text block appended after the repository's own policy."""
    if not docs:
        return ""
    parts = ["# Additional policy and compliance documents (uploaded with this scan)"]
    for d in docs:
        parts.append(f"## {d.name}{' (truncated)' if d.truncated else ''}\n\n{d.text}")
    return "\n\n".join(parts)
