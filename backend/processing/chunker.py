"""Structure-aware chunker preserving headings, table headers, and sentence boundaries."""

from __future__ import annotations

import re

from backend.app.models import DocumentChunk, ParsedDocument, RemoteFile
from backend.processing.cleaner import compute_content_hash
from backend.processing.security import detect_and_sanitize_injection

_HEADING_RE = re.compile(
    r"^(?:"
    r"section\s+\d+\s*:.*|"
    r"#{1,4}\s+.*|"
    r"SOP-[A-Z0-9-]+:.*|"
    r"[A-Z][A-Za-z0-9 &/'()-]{2,50}$"
    r")",
    re.IGNORECASE,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _is_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 85:
        return False
    if stripped.startswith("[TABLE]"):
        return False
    if "|" in stripped:
        return False
    if stripped.endswith((".", ",", ";", ":")):
        return False
    if re.match(r"^(?:section\s+\d+\s*:|#{1,4}\s+|SOP-[A-Z0-9-]+:)", stripped, re.IGNORECASE):
        return True
    # Short title-cased lines without trailing period
    if len(stripped.split()) <= 6 and stripped[0].isupper() and not any(c.isdigit() for c in stripped):
        return True
    return False


def _split_long_text(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    if len(text) <= chunk_size:
        return [text]

    sentences = _SENTENCE_SPLIT_RE.split(text)
    chunks: list[str] = []
    current = ""

    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) > chunk_size:
            if current:
                chunks.append(current.strip())
                current = ""
            # Hard-split oversized single sentence with overlap
            step = max(1, chunk_size - chunk_overlap)
            for i in range(0, len(sent), step):
                part = sent[i : i + chunk_size].strip()
                if part:
                    chunks.append(part)
            continue

        candidate = f"{current} {sent}".strip() if current else sent
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            if current:
                chunks.append(current.strip())
            # Seed next chunk with trailing overlap words
            if chunk_overlap > 0 and current:
                tail = current[-chunk_overlap:]
                space_idx = tail.find(" ")
                if space_idx != -1:
                    tail = tail[space_idx + 1 :]
                current = f"{tail} {sent}".strip()
            else:
                current = sent

    if current:
        chunks.append(current.strip())
    return chunks


def _chunk_table_block(table_text: str, chunk_size: int) -> list[str]:
    """Split a large table into row-groups while repeating the header line on every chunk."""
    lines = [l.strip() for l in table_text.splitlines() if l.strip()]
    if not lines:
        return []
    header = lines[0]
    rows = lines[1:]
    if not rows:
        return [header]

    chunks: list[str] = []
    current_lines = [header]
    current_len = len(header)

    for row in rows:
        if current_len + len(row) + 1 > chunk_size and len(current_lines) > 1:
            chunks.append("\n".join(current_lines))
            current_lines = [header, row]
            current_len = len(header) + len(row) + 1
        else:
            current_lines.append(row)
            current_len += len(row) + 1

    if len(current_lines) > 1:
        chunks.append("\n".join(current_lines))
    return chunks


def chunk_document(
    remote_file: RemoteFile,
    parsed: ParsedDocument,
    access_level: str,
    is_archived: bool,
    chunk_size: int = 700,
    chunk_overlap: int = 120,
    owner_id: str = "default",
) -> tuple[list[DocumentChunk], str, bool]:
    """Chunk a ParsedDocument into metadata-rich DocumentChunks.

    Returns:
        (chunks, content_hash, any_injection_detected)
    """
    content_hash = compute_content_hash(parsed.full_text)
    chunks: list[DocumentChunk] = []
    current_section = "General"
    any_injection = False
    chunk_idx = 0

    for page in parsed.pages:
        paragraphs = [p.strip() for p in page.text.split("\n\n") if p.strip()]
        buffer: list[str] = []

        def flush_buffer() -> None:
            nonlocal chunk_idx, any_injection
            if not buffer:
                return
            combined = "\n\n".join(buffer).strip()
            buffer.clear()
            for piece in _split_long_text(combined, chunk_size, chunk_overlap):
                sanitized, has_inj, matches = detect_and_sanitize_injection(piece)
                if has_inj:
                    any_injection = True
                header = f"[Document: {remote_file.file_name} | Section: {current_section}]"
                full_piece = f"{header}\n{piece}"
                full_sanitized = f"{header}\n{sanitized}"
                chunks.append(
                    DocumentChunk(
                        chunk_id=f"{remote_file.doc_id}::chunk_{chunk_idx}",
                        doc_id=remote_file.doc_id,
                        file_name=remote_file.file_name,
                        source=remote_file.source,
                        folder_path=remote_file.folder_path,
                        mime_type=remote_file.mime_type,
                        text=full_piece,
                        sanitized_text=full_sanitized,
                        page_number=page.page_number,
                        chunk_index=chunk_idx,
                        section=current_section,
                        content_hash=content_hash,
                        access_level=access_level,
                        is_archived=is_archived,
                        is_table=False,
                        injection_detected=has_inj,
                        injection_matches=matches,
                        metadata={
                            "used_ocr": page.used_ocr,
                            "encoding": parsed.encoding,
                            "modified_time": remote_file.modified_time,
                        },
                        owner_id=owner_id,
                    )
                )
                chunk_idx += 1

        for para in paragraphs:
            if para.startswith("[TABLE]"):
                flush_buffer()
                for tbl_piece in _chunk_table_block(para, max(chunk_size, 900)):
                    sanitized, has_inj, matches = detect_and_sanitize_injection(tbl_piece)
                    if has_inj:
                        any_injection = True
                    header = f"[Document: {remote_file.file_name} | Section: {current_section}]"
                    chunks.append(
                        DocumentChunk(
                            chunk_id=f"{remote_file.doc_id}::chunk_{chunk_idx}",
                            doc_id=remote_file.doc_id,
                            file_name=remote_file.file_name,
                            source=remote_file.source,
                            folder_path=remote_file.folder_path,
                            mime_type=remote_file.mime_type,
                            text=f"{header}\n{tbl_piece}",
                            sanitized_text=f"{header}\n{sanitized}",
                            page_number=page.page_number,
                            chunk_index=chunk_idx,
                            section=current_section,
                            content_hash=content_hash,
                            access_level=access_level,
                            is_archived=is_archived,
                            is_table=True,
                            injection_detected=has_inj,
                            injection_matches=matches,
                            metadata={
                                "used_ocr": page.used_ocr,
                                "encoding": parsed.encoding,
                                "modified_time": remote_file.modified_time,
                            },
                            owner_id=owner_id,
                        )
                    )
                    chunk_idx += 1
                continue

            lines = [l.strip() for l in para.splitlines() if l.strip()]
            # Detect section headers embedded inside a page block (e.g., "Section 31: Remote work\n...")
            if len(lines) >= 1 and _is_heading(lines[0]):
                flush_buffer()
                current_section = lines[0].lstrip("#").strip()
                rest = "\n".join(lines[1:]).strip()
                if rest:
                    buffer.append(rest)
                continue

            # Split multi-line paragraphs containing inline "Section N:" headings
            sub_lines: list[str] = []
            for line in lines:
                if _is_heading(line) and re.match(r"^section\s+\d+\s*:", line, re.IGNORECASE):
                    if sub_lines:
                        buffer.append("\n".join(sub_lines))
                        sub_lines = []
                    flush_buffer()
                    current_section = line
                else:
                    sub_lines.append(line)
            if sub_lines:
                buffer.append("\n".join(sub_lines))

        flush_buffer()

    return chunks, content_hash, any_injection
