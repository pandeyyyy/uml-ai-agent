"""Turn an uploaded document into plain text. Files are processed in memory and never stored. No OCR."""
import io, os, re, zipfile
from fastapi import HTTPException

MAX_UPLOAD_BYTES = int(os.environ.get("MAX_UPLOAD_MB", "5")) * 1024 * 1024
MAX_TEXT_CHARS = 7000  # below the 8000 prompt limit in GenReq (main.py) so typed text still fits
MAX_PDF_PAGES = 30
ALLOWED = (".pdf", ".docx", ".txt", ".md")

def _pdf(data):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    if r.is_encrypted and not r.decrypt(""):
        raise HTTPException(400, "This PDF is password protected. Remove the password and try again.")
    pages = r.pages[:MAX_PDF_PAGES]
    return "\n".join((p.extract_text() or "") for p in pages)

def _docx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:  # basic zip-bomb guard
        if sum(i.file_size for i in z.infolist()) > 50 * 1024 * 1024:
            raise HTTPException(400, "The document is too large once unpacked.")
    from docx import Document
    d = Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)

def _plain(data):
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeError:
            continue
    return data.decode("utf-8", errors="replace")

def extract_text(filename: str, data: bytes) -> dict:
    ext = os.path.splitext(filename.lower())[1]
    if ext == ".doc":
        raise HTTPException(415, "Old .doc files are not supported. Save the file as .docx or PDF and upload again.")
    if ext not in ALLOWED:
        raise HTTPException(415, "Unsupported file type. Upload a PDF, DOCX, TXT or MD file.")
    if ext == ".pdf" and not data.startswith(b"%PDF-"):
        raise HTTPException(400, "This file is not a valid PDF.")
    if ext == ".docx" and not data.startswith(b"PK"):
        raise HTTPException(400, "This file is not a valid DOCX document.")
    try:
        raw = _pdf(data) if ext == ".pdf" else _docx(data) if ext == ".docx" else _plain(data)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "Could not read this file. It may be damaged.")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise HTTPException(422, "No readable text found. Scanned or image-only files are not supported (no OCR).")
    truncated = len(text) > MAX_TEXT_CHARS
    return {"text": text[:MAX_TEXT_CHARS], "chars": min(len(text), MAX_TEXT_CHARS), "truncated": truncated, "filename": filename}
