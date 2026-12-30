"""Configured-LLM fallback tests with document provenance and citation checks."""

from __future__ import annotations

from backend.api.answerer import AnswerGenerator, NOT_FOUND_MESSAGE
from backend.app.config import Settings
from backend.app.models import DocumentChunk, SearchResult


def _chunk() -> DocumentChunk:
    return DocumentChunk(
        chunk_id="policy-1::chunk_0",
        doc_id="policy-1",
        file_name="Policy.pdf",
        source="gdrive",
        folder_path="Policies",
        mime_type="application/pdf",
        text="Employees may expense approved travel.",
        sanitized_text="Employees may expense approved travel.",
        page_number=1,
        chunk_index=0,
        section="Travel",
        content_hash="policy-hash",
    )


def _generator() -> AnswerGenerator:
    return AnswerGenerator(
        Settings(
            llm_provider="openai",
            openai_api_key="test-key",
            auth_required=True,
        )
    )


def test_document_based_answer_keeps_verified_citation_and_omits_external_label(monkeypatch):
    generator = _generator()
    chunk = _chunk()
    captured: dict[str, str] = {}

    def fake_openai(query: str, context: str, system_prompt: str) -> str:
        captured["context"] = context
        captured["prompt"] = system_prompt
        return (
            "**Direct Answer**\nApproved travel may be expensed. "
            "[Policy.pdf, p. 1, Travel, chunk 0]\n\n"
            "**Sources**\n- Unretrieved.pdf — p. 99, chunk 7"
        )

    monkeypatch.setattr(generator, "_call_openai", fake_openai)
    result = generator.generate_with_metadata(
        "What does the travel policy allow?",
        [SearchResult(chunk=chunk, score=0.05, bm25_score=1.0, term_coverage=1.0)],
    )

    assert "Policy.pdf" in captured["context"]
    assert "External Knowledge" in captured["prompt"]
    assert "**External Knowledge**" not in result.answer
    assert "Unretrieved.pdf" not in result.answer
    assert result.cited_documents == ["Policy.pdf"]
    assert result.cited_chunk_ids == [chunk.chunk_id]


def test_external_only_answer_is_labeled_and_has_no_fake_citations(monkeypatch):
    generator = _generator()
    captured: dict[str, str] = {}

    def fake_openai(query: str, context: str, system_prompt: str) -> str:
        captured["context"] = context
        captured["prompt"] = system_prompt
        return "The sky appears blue due to Rayleigh scattering. [MadeUp.pdf, p. 2, chunk 4]\n\n**Sources**\n- MadeUp.pdf"

    monkeypatch.setattr(generator, "_call_openai", fake_openai)
    result = generator.generate_with_metadata("Why does the sky look blue?", [])

    assert captured["context"] == ""
    assert "general-knowledge assistant" in captured["prompt"]
    assert result.answer.startswith("**External Knowledge**")
    assert "MadeUp.pdf" not in result.answer
    assert result.provider == "openai"
    assert result.selected_documents == []
    assert result.cited_documents == []
    assert result.cited_chunk_ids == []


def test_mixed_answer_separates_external_knowledge_and_cites_only_retrieved_docs(monkeypatch):
    generator = _generator()
    chunk = _chunk()

    def fake_openai(query: str, context: str, system_prompt: str) -> str:
        return (
            "**Direct Answer**\nThe policy permits approved travel expenses. "
            "[Policy.pdf, p. 1, Travel, chunk 0]\n\n"
            "**Detailed Explanation**\n1. Employees may expense approved travel. "
            "[Policy.pdf, p. 1, Travel, chunk 0]\n\n"
            "**External Knowledge**\nKeep itemized receipts for reimbursement. "
            "[OutsideSource.pdf, p. 3, chunk 2]\n\n"
            "**Sources**\n- OutsideSource.pdf — p. 3, chunk 2"
        )

    monkeypatch.setattr(generator, "_call_openai", fake_openai)
    result = generator.generate_with_metadata(
        "What does the policy say, and what should I keep?",
        [SearchResult(chunk=chunk, score=0.05, bm25_score=1.0, term_coverage=1.0)],
    )

    assert "**External Knowledge**" in result.answer
    assert "OutsideSource.pdf" not in result.answer
    assert "[Policy.pdf, p. 1, Travel, chunk 0]" in result.answer
    assert "**Sources**\n- Policy.pdf" in result.answer
    assert result.cited_documents == ["Policy.pdf"]
    assert result.cited_chunk_ids == [chunk.chunk_id]


def test_external_fallback_stays_disabled_without_a_configured_llm():
    generator = AnswerGenerator(Settings(llm_provider="extractive"))
    result = generator.generate_with_metadata("Why does the sky look blue?", [])

    assert result.answer == NOT_FOUND_MESSAGE
    assert result.provider == "none"
    assert result.cited_documents == []
