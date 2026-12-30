"""Answer Quality & Citation Audit tests verifying grounding, dedup, section accuracy, and formatting."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import pytest

from backend.api.answerer import (
    AnswerGenerator,
    NOT_FOUND_MESSAGE,
    _is_section_relevant_to_text,
    _normalize_for_dedup,
)
from backend.app.cache import QueryCache
from backend.app.config import Settings
from backend.app.db import StateDB
from backend.app.pipeline import SyncPipeline, build_connector
from backend.embedding.embedder import build_embedder
from backend.search.hybrid import HybridRetriever
from backend.search.vector_store import FAISSStore

ROOT = Path(__file__).resolve().parent.parent
CITE_RE = re.compile(r"\[([^,\]]+),\s*p\.\s*(\d+)(?:,\s*[^,\]]+)?,\s*chunk\s*(\d+)\]")


@pytest.fixture()
def audit_pipeline(tmp_path: Path):
    drive = tmp_path / "drive"
    shutil.copytree(ROOT / "nimbus_sample_data" / "drive_upload", drive)
    d = tmp_path / "data"
    settings = Settings(
        drive_mode="local",
        local_drive_path=str(drive),
        embedding_provider=os.environ.get("TEST_EMBEDDING_PROVIDER", "hash_fallback"),
        llm_provider="extractive",
        data_dir=str(d),
        faiss_index_path=str(d / "faiss.index"),
        sqlite_db_path=str(d / "nimbus.db"),
        raw_files_dir=str(d / "raw"),
    )
    db = StateDB(settings.sqlite_db_path)
    emb = build_embedder(settings.embedding_provider, settings.embedding_model, dimension=settings.embedding_dimension)
    ret = HybridRetriever(emb, FAISSStore(settings.faiss_index_path, emb.dimension))
    pipe = SyncPipeline(settings, db, build_connector(settings), emb, ret, QueryCache(enabled=False))
    pipe.run_sync()
    ans = AnswerGenerator(settings)
    return db, ret, ans


def _ask(db, ret, ans, query: str) -> tuple[str, list]:
    res, _ = ret.search(query, top_k=5)
    dcm = {r.chunk.doc_id: db.get_chunks_for_doc(r.chunk.doc_id) for r in res}
    answer, _ = ans.generate(query, res, all_doc_chunks=dcm)
    return answer, res


def _assert_no_duplicate_factual_sentences(answer: str, per_doc_blocks: bool = False) -> None:
    seen: set[str] = set()
    for line in answer.splitlines():
        t = line.strip()
        if not t:
            continue
        if t.startswith("**"):
            if per_doc_blocks and "(" in t and "chunk" in t:
                seen = set()
            continue
        if t.startswith("- ") and "—" in t and "chunk" in t:
            continue
        if re.match(r"^(?:\d+\.|[-•])\s+", t):
            key = _normalize_for_dedup(t)
            if len(key) >= 15:
                assert key not in seen, f"Duplicate factual sentence found: {t!r}"
                seen.add(key)


def _assert_citations_match_chunks(db, answer: str) -> None:
    all_chunks = db.load_all_chunks()
    lookup = {(c.file_name, c.chunk_index): c for c in all_chunks}
    for fname, page_str, cidx_str in CITE_RE.findall(answer):
        fname = fname.strip()
        page_num = int(page_str)
        chunk_idx = int(cidx_str)
        assert (fname, chunk_idx) in lookup, f"Cited chunk not in DB: {(fname, chunk_idx)}"
        db_chunk = lookup[(fname, chunk_idx)]
        assert db_chunk.page_number == page_num, (
            f"Page mismatch for {(fname, chunk_idx)}: cited p.{page_num}, actual p.{db_chunk.page_number}"
        )


def test_section_relevance_filter():
    assert _is_section_relevant_to_text("Gifts", "Employees must declare any gift worth more than INR 2,000.") is True
    assert _is_section_relevant_to_text("Data retention", "Customer invoices are retained for 8 years.") is True
    assert _is_section_relevant_to_text("Reporting", "Report suspected violations to the Compliance Officer.") is True
    assert _is_section_relevant_to_text("Training", "All staff complete compliance training every year.") is True
    # Must reject misleading handbook heading!
    assert _is_section_relevant_to_text(
        "Section 31: Remote work",
        "The annual learning budget is INR 25,000 per employee, unused amounts lapse on 31 March.",
    ) is False


def test_learning_budget_carry_forward_format_and_no_duplicates(audit_pipeline):
    db, ret, ans = audit_pipeline
    answer, _ = _ask(db, ret, ans, "Can employees carry forward unused learning budget?")

    assert "**Direct Answer**" in answer
    assert "No." in answer
    assert "INR 25,000" in answer
    assert "31 March" in answer
    assert "carry-forward facility" in answer.lower()
    assert "**In Simple Words**" not in answer
    assert "**Sources**" in answer
    # Must NOT repeat sentences inside an unnecessary Important Dates / Conditions section
    assert "**Important Dates / Conditions**" not in answer
    # Must NOT contain misleading section label or irrelevant remote work filler
    assert "Remote work" not in answer
    assert "discuss questions with their manager" not in answer
    _assert_no_duplicate_factual_sentences(answer)
    _assert_citations_match_chunks(db, answer)
    assert "The annual learning budget is INR 25,000 per employee. [Employee_Handbook.pdf" in answer


def test_broad_refund_answer_leads_with_policy_rules(audit_pipeline):
    db, ret, ans = audit_pipeline
    answer, _ = _ask(db, ret, ans, "What is our refund policy?")
    direct = answer.split("**Detailed Explanation**", 1)[0]
    details = answer.split("**Detailed Explanation**", 1)[1]

    assert "14 days" in direct
    assert "unused" in direct.lower()
    assert "Policy code" not in direct
    assert "Refund_Policy.pdf" in direct
    assert "Policy code" in details
    assert "7 working days" in answer
    _assert_citations_match_chunks(db, answer)


def test_intern_leave_answer_prioritizes_requested_employment_type(audit_pipeline):
    db, ret, ans = audit_pipeline
    answer, _ = _ask(db, ret, ans, "How many earned leaves does an intern get?")
    direct = answer.split("**Detailed Explanation**", 1)[0].lower()

    assert "an intern gets 6 earned leaves" in direct
    assert "carry forward" not in direct
    assert "full time" not in direct
    assert "leave_policy.docx" in direct
    _assert_citations_match_chunks(db, answer)


def test_single_fact_answer_has_no_unnecessary_sections(audit_pipeline):
    db, ret, ans = audit_pipeline
    answer, _ = _ask(db, ret, ans, "What is the hotel limit for grade G7 in a Tier 2 city?")

    assert "6400" in answer
    assert "**Direct Answer**" in answer
    assert "**Sources**" in answer
    # Direct answer is followed by details and sources in the standard order.
    assert "**Detailed Explanation**" in answer
    assert answer.index("**Direct Answer**") < answer.index("**Detailed Explanation**")
    assert answer.index("**Detailed Explanation**") < answer.index("**Sources**")
    details = answer.split("**Detailed Explanation**", 1)[1].split("**Sources**", 1)[0]
    assert "6400" in details
    assert "Travel_Expense_Policy.pdf" in details
    assert "**Important Dates / Conditions**" not in answer
    _assert_citations_match_chunks(db, answer)


def test_multi_chunk_summary_and_comparison_citations(audit_pipeline):
    db, ret, ans = audit_pipeline

    summary, _ = _ask(db, ret, ans, "Summarize our compliance policy")
    assert "**Gifts**" in summary and "**Data retention**" in summary
    assert "**Reporting**" in summary and "**Training**" in summary
    assert "**Important Dates / Conditions**" not in summary
    _assert_no_duplicate_factual_sentences(summary)
    _assert_citations_match_chunks(db, summary)

    comp, _ = _ask(db, ret, ans, "Compare Refund_Policy.pdf and Refund_Policy_2024.pdf")
    assert "Refund_Policy.pdf" in comp
    assert "Refund_Policy_2024.pdf" in comp
    assert "14 days" in comp and "30 days" in comp
    assert "**Important Dates / Conditions**" not in comp
    _assert_no_duplicate_factual_sentences(comp, per_doc_blocks=True)
    _assert_citations_match_chunks(db, comp)


def test_unanswerable_returns_clean_not_found(audit_pipeline):
    db, ret, ans = audit_pipeline
    answer, res = _ask(db, ret, ans, "What is our stock option policy?")
    assert answer == NOT_FOUND_MESSAGE
    assert res == []
