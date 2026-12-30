"""Document parser supporting PDF (with table preservation & OCR fallback), DOCX, and TXT."""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from backend.app.models import ParsedDocument, ParsedPage
from backend.connectors.base import DOCX_MIME, PDF_MIME, TXT_MIME
from backend.processing.cleaner import normalize_text, strip_repeated_headers_footers

logger = logging.getLogger(__name__)


class DocumentParseError(Exception):
    """Base error for document parsing failures."""

    status_code: str = "error"


class EmptyDocumentError(DocumentParseError):
    status_code = "skipped_empty"


class EncryptedDocumentError(DocumentParseError):
    status_code = "skipped_encrypted"


class CorruptDocumentError(DocumentParseError):
    status_code = "error"


class UnsupportedDocumentError(DocumentParseError):
    status_code = "skipped_unsupported"


def parse_document(
    file_path: Path,
    mime_type: str,
    ocr_enabled: bool = True,
    ocr_dpi: int = 250,
) -> ParsedDocument:
    """Dispatch document parsing based on MIME type / file extension."""
    ext = file_path.suffix.lower()

    if file_path.stat().st_size == 0:
        raise EmptyDocumentError("File is empty (0 bytes).")

    if mime_type == PDF_MIME or ext == ".pdf":
        parsed = _parse_pdf(file_path, ocr_enabled=ocr_enabled, ocr_dpi=ocr_dpi)
    elif mime_type == DOCX_MIME or ext == ".docx":
        parsed = _parse_docx(file_path)
    elif mime_type == TXT_MIME or ext in {".txt", ".md"}:
        parsed = _parse_txt(file_path)
    else:
        raise UnsupportedDocumentError(f"Unsupported file type: {mime_type} ({ext})")

    if not parsed.full_text.strip():
        raise EmptyDocumentError("Document contains no extractable text.")

    return parsed


def _format_table_rows(
    rows: list[list[str | None]],
    last_header: list[str] | None = None,
) -> tuple[str, list[str] | None]:
    """Convert raw table rows into header-paired readable lines (ideal for RAG retrieval)."""
    cleaned_rows: list[list[str]] = []
    for row in rows:
        vals = [normalize_text(cell or "").replace("\n", " ") for cell in row]
        if any(vals):
            cleaned_rows.append(vals)

    if not cleaned_rows:
        return "", last_header

    first_row = cleaned_rows[0]
    # Detect whether the first row is a header row (mostly non-numeric text) or continuation
    is_header = True
    if last_header and len(first_row) == len(last_header):
        # If first row matches last header exactly, treat it as repeated header
        if [c.lower() for c in first_row] == [c.lower() for c in last_header]:
            header = last_header
            data_rows = cleaned_rows[1:]
            is_header = False
        else:
            numeric_like = sum(1 for c in first_row[1:] if c.replace(",", "").replace(".", "").isdigit())
            if numeric_like >= max(1, len(first_row) - 2):
                header = last_header
                data_rows = cleaned_rows
                is_header = False
            else:
                header = first_row
                data_rows = cleaned_rows[1:]
    else:
        header = first_row
        data_rows = cleaned_rows[1:]

    lines: list[str] = []
    lines.append("[TABLE] " + " | ".join(header))
    for r in data_rows:
        if len(r) == len(header):
            pairs = [f"{h}: {v}" for h, v in zip(header, r)]
            lines.append(" | ".join(pairs))
        else:
            lines.append(" | ".join(r))

    active_header = header if (is_header or last_header) else last_header
    return "\n".join(lines), active_header


def _rect_overlaps_any(bbox: tuple[float, float, float, float], table_bboxes: list[tuple[float, float, float, float]]) -> bool:
    x0, y0, x1, y1 = bbox
    cx = (x0 + x1) / 2.0
    cy = (y0 + y1) / 2.0
    for tx0, ty0, tx1, ty1 in table_bboxes:
        if (tx0 - 2) <= cx <= (tx1 + 2) and (ty0 - 2) <= cy <= (ty1 + 2):
            return True
    return False


def _ocr_pdf_page(page, dpi: int = 250) -> str:
    """Run Tesseract OCR on a rendered PyMuPDF page."""
    tesseract_bin = shutil.which("tesseract")
    if not tesseract_bin:
        logger.warning("Tesseract binary not found on PATH; cannot OCR scanned PDF page.")
        return ""

    pix = page.get_pixmap(dpi=dpi)
    img_bytes = pix.tobytes("png")
    try:
        proc = subprocess.run(
            [tesseract_bin, "stdin", "stdout", "--psm", "6"],
            input=img_bytes,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            logger.warning("Tesseract exited %s: %s", proc.returncode, proc.stderr.decode("utf-8", "ignore"))
            return ""
        return proc.stdout.decode("utf-8", errors="replace")
    except Exception as exc:
        logger.warning("OCR failed on page: %s", exc)
        return ""


def _parse_pdf(file_path: Path, ocr_enabled: bool = True, ocr_dpi: int = 250) -> ParsedDocument:
    import pymupdf as fitz

    try:
        doc = fitz.open(str(file_path))
    except Exception as exc:
        raise CorruptDocumentError(f"Failed to open PDF: {exc}") from exc

    try:
        if doc.is_encrypted:
            # Try empty password in case only editing permissions are locked
            if not doc.authenticate(""):
                raise EncryptedDocumentError("PDF is password-protected / encrypted.")

        if doc.page_count == 0:
            raise EmptyDocumentError("PDF has 0 pages.")

        raw_pages: list[str] = []
        ocr_pages: list[bool] = []
        warnings: list[str] = []
        last_table_header: list[str] | None = None

        for page_idx in range(doc.page_count):
            page = doc.load_page(page_idx)
            page_used_ocr = False

            # Detect structured tables first so we preserve row-column relationships
            table_entries: list[tuple[float, str]] = []
            table_bboxes: list[tuple[float, float, float, float]] = []
            try:
                tables = page.find_tables()
                for tbl in getattr(tables, "tables", []):
                    bbox = tuple(tbl.bbox)
                    rows = tbl.extract()
                    if rows and len(rows) >= 2 and len(rows[0]) >= 2:
                        formatted, last_table_header = _format_table_rows(rows, last_header=last_table_header)
                        if formatted:
                            table_entries.append((bbox[1], formatted))
                            table_bboxes.append(bbox)
            except Exception as exc:
                logger.debug("Table extraction skipped on %s p.%d: %s", file_path.name, page_idx + 1, exc)

            # Extract non-table text blocks in reading order
            text_entries: list[tuple[float, str]] = []
            blocks = page.get_text("blocks") or []
            for blk in blocks:
                x0, y0, x1, y1, btxt, _bno, btype = blk
                if btype != 0:  # skip image blocks
                    continue
                if table_bboxes and _rect_overlaps_any((x0, y0, x1, y1), table_bboxes):
                    continue
                cleaned = normalize_text(btxt)
                if cleaned:
                    text_entries.append((y0, cleaned))

            combined = sorted(text_entries + table_entries, key=lambda item: item[0])
            page_text = "\n\n".join(text for _, text in combined).strip()

            # Fallback to OCR for scanned / image-only pages
            if len(page_text) < 30 and ocr_enabled:
                ocr_text = normalize_text(_ocr_pdf_page(page, dpi=ocr_dpi))
                if ocr_text:
                    page_text = ocr_text
                    page_used_ocr = True
                    warnings.append(f"OCR applied to page {page_idx + 1}.")

            raw_pages.append(page_text)
            ocr_pages.append(page_used_ocr)

        cleaned_pages = strip_repeated_headers_footers(raw_pages)
        pages = [
            ParsedPage(page_number=i + 1, text=normalize_text(txt), used_ocr=ocr_pages[i])
            for i, txt in enumerate(cleaned_pages)
            if normalize_text(txt)
        ]

        return ParsedDocument(
            pages=pages,
            encoding="utf-8",
            used_ocr=any(ocr_pages),
            warnings=warnings,
        )
    except (EncryptedDocumentError, EmptyDocumentError, CorruptDocumentError):
        raise
    except Exception as exc:
        raise CorruptDocumentError(f"Error parsing PDF content: {exc}") from exc
    finally:
        doc.close()


def _parse_docx(file_path: Path) -> ParsedDocument:
    """Parse DOCX preserving exact interleaved reading order of paragraphs and tables."""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        doc = Document(str(file_path))
    except Exception as exc:
        raise CorruptDocumentError(f"Failed to open DOCX: {exc}") from exc

    blocks: list[str] = []
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            para = Paragraph(child, doc)
            text = normalize_text(para.text)
            if text:
                blocks.append(text)
        elif child.tag == qn("w:tbl"):
            tbl = Table(child, doc)
            rows = [[cell.text for cell in row.cells] for row in tbl.rows]
            formatted, _ = _format_table_rows(rows)
            if formatted:
                blocks.append(formatted)

    full_text = normalize_text("\n\n".join(blocks))
    pages = [ParsedPage(page_number=1, text=full_text)] if full_text else []
    return ParsedDocument(pages=pages, encoding="utf-8")


def _parse_txt(file_path: Path) -> ParsedDocument:
    """Parse plain text with automatic encoding detection (handles UTF-8, Windows-1252, Latin-1)."""
    raw = file_path.read_bytes()
    if not raw.strip():
        raise EmptyDocumentError("Text file contains only whitespace.")

    encoding = "utf-8"
    text: str | None = None

    # 1. Try UTF-8 (with optional BOM) strictly first
    try:
        text = raw.decode("utf-8-sig")
        encoding = "utf-8"
    except UnicodeDecodeError:
        pass

    # 2. Try charset-normalizer restricted to common Western encodings first to avoid
    #    short-file misdetection (e.g., latin-1 "crème brûlée" misread as cp1250 "crčme").
    if text is None:
        try:
            from charset_normalizer import from_bytes

            matches = from_bytes(raw)
            best = matches.best()
            western = {"utf_8", "ascii", "cp1252", "latin_1", "iso8859_1", "iso8859_15"}
            if best is not None and (best.encoding or "").lower().replace("-", "_") in western:
                text = str(best)
                encoding = best.encoding or "latin-1"
            else:
                # Check if bytes contain classic Windows-1252 / Latin-1 currency & accent chars
                # and no C0 control characters; prefer cp1252 (superset of printable latin-1)
                candidate = raw.decode("cp1252")
                text = candidate
                encoding = "latin-1"
        except Exception:
            pass

    # 3. Deterministic fallback to latin-1 (never fails for single-byte encodings)
    if text is None:
        text = raw.decode("latin-1")
        encoding = "latin-1"

    cleaned = normalize_text(text)
    if not cleaned:
        raise EmptyDocumentError("Text file is empty after normalization.")

    return ParsedDocument(
        pages=[ParsedPage(page_number=1, text=cleaned)],
        encoding=encoding,
    )
