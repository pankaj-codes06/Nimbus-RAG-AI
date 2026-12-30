"""Hybrid retriever combining FAISS dense search + BM25 via RRF with RBAC & metadata filtering."""

from __future__ import annotations

import threading
from typing import Any

import numpy as np

from backend.app.models import DocumentChunk, SearchResult
from backend.embedding.embedder import BaseEmbedder
from backend.processing.security import role_can_access_restricted
from backend.search.bm25 import BM25Index, compute_term_coverage, content_terms
from backend.search.query_intent import (
    INTENT_FILLER_WORDS,
    QueryIntent,
    detect_query_intent,
    is_meta_or_example_chunk,
    is_security_document,
    security_event_terms,
)
from backend.search.vector_store import FAISSStore


def _domain_query_for_coverage(query: str) -> str:
    """Strip meta-instruction verbs (compare, summarize, etc.) before measuring term coverage."""
    kept = [t for t in content_terms(query) if t not in INTENT_FILLER_WORDS]
    return " ".join(kept) if kept else query


def _diversify_results(
    scored: list[SearchResult],
    top_k: int,
    explicit_files: list[str] | None = None,
) -> list[SearchResult]:
    """Ensure multi-document representation via round-robin selection per doc_id."""
    if not scored:
        return []

    by_doc: dict[str, list[SearchResult]] = {}
    doc_order: list[str] = []
    for res in scored:
        did = res.chunk.doc_id
        if did not in by_doc:
            by_doc[did] = []
            doc_order.append(did)
        by_doc[did].append(res)

    # Prioritize documents explicitly named in the user's query
    if explicit_files:
        wanted = {f.lower() for f in explicit_files}
        explicit_order = [
            did for did in doc_order if by_doc[did][0].chunk.file_name.lower() in wanted
        ]
        remaining_order = [did for did in doc_order if did not in explicit_order]
        doc_order = explicit_order + remaining_order

    selected: list[SearchResult] = []
    depth = 0
    while len(selected) < top_k:
        added_this_round = False
        for did in doc_order:
            bucket = by_doc[did]
            if depth < len(bucket):
                selected.append(bucket[depth])
                added_this_round = True
                if len(selected) >= top_k:
                    break
        if not added_this_round:
            break
        depth += 1

    return selected


def _matches_filters(
    chunk: DocumentChunk,
    filters: dict[str, Any] | None,
    can_access_restricted: bool,
    include_archived: bool,
    owner_id: str | None = None,
) -> bool:
    # Enforce tenant/user ownership isolation FIRST (cannot be bypassed by filters!)
    if owner_id is not None and (chunk.owner_id or "default") != owner_id:
        return False

    # Enforce access control regardless of user-supplied filter values
    if chunk.access_level == "restricted" and not can_access_restricted:
        return False

    explicit_archive_filter = filters and "is_archived" in filters
    if chunk.is_archived and not include_archived and not explicit_archive_filter:
        return False

    if not filters:
        return True

    for key, val in filters.items():
        if val is None:
            continue
        if key == "doc_id" and chunk.doc_id != str(val):
            return False
        elif key == "file_name" and str(val).lower() not in chunk.file_name.lower():
            return False
        elif key == "folder_path":
            want = str(val).strip("/").lower()
            have = chunk.folder_path.strip("/").lower()
            if want and not (have == want or have.startswith(f"{want}/")):
                return False
        elif key == "source" and chunk.source.lower() != str(val).lower():
            return False
        elif key == "mime_type" and chunk.mime_type.lower() != str(val).lower():
            return False
        elif key == "access_level" and chunk.access_level.lower() != str(val).lower():
            return False
        elif key == "is_archived" and chunk.is_archived != bool(val):
            return False
        elif key == "is_table" and chunk.is_table != bool(val):
            return False
    return True


class HybridRetriever:
    """Thread-safe hybrid search combining dense FAISS vectors and sparse BM25 scores."""

    def __init__(
        self,
        embedder: BaseEmbedder,
        vector_store: FAISSStore,
        rrf_k: int = 60,
        min_cosine_score: float = 0.25,
        min_term_coverage: float = 0.34,
        privileged_roles: set[str] | None = None,
    ) -> None:
        self.embedder = embedder
        self.vector_store = vector_store
        self.rrf_k = rrf_k
        self.min_cosine_score = min_cosine_score
        self.min_term_coverage = min_term_coverage
        self.privileged_roles = privileged_roles or {"hr_leadership", "admin"}

        self._lock = threading.RLock()
        self.chunks: list[DocumentChunk] = []
        self._chunk_id_to_idx: dict[str, int] = {}
        self.bm25 = BM25Index()

    def set_chunks(self, chunks: list[DocumentChunk]) -> None:
        with self._lock:
            self.chunks = list(chunks)
            self._chunk_id_to_idx = {c.chunk_id: i for i, c in enumerate(self.chunks)}
            self.bm25.build(self.chunks)

    def rebuild_index(
        self,
        chunks: list[DocumentChunk],
        batch_size: int = 32,
    ) -> None:
        """Recompute embeddings in batches and rebuild both FAISS and BM25 indexes."""
        if chunks:
            texts = [f"{c.file_name} {c.section} {c.sanitized_text}" for c in chunks]
            embeddings = self.embedder.embed_documents(texts, batch_size=batch_size)
            chunk_ids = [c.chunk_id for c in chunks]
        else:
            embeddings = np.zeros((0, self.embedder.dimension), dtype=np.float32)
            chunk_ids = []

        with self._lock:
            self.vector_store.rebuild(chunk_ids, embeddings)
            self.set_chunks(chunks)

    def search(
        self,
        query: str,
        top_k: int = 5,
        filters: dict[str, Any] | None = None,
        user_role: str | None = None,
        include_archived: bool = False,
        apply_relevance_gate: bool = True,
        owner_id: str | None = None,
    ) -> tuple[list[SearchResult], list[str]]:
        """Retrieve ranked, filtered, and relevance-gated chunks (preserving FAISS + BM25 + RRF).

        Automatically handles:
        - Historical/comparison queries referencing archived versions (unless explicitly filtered out).
        - Document diversity for comparison and cross-document queries.
        - Multi-chunk evidence gathering for summarization queries.
        """
        notes: list[str] = []
        can_restricted = role_can_access_restricted(user_role, self.privileged_roles)
        intent: QueryIntent = detect_query_intent(query)

        explicit_archive_filter = bool(filters and "is_archived" in filters)
        effective_include_archived = include_archived or (
            intent.include_archived and not explicit_archive_filter
        )

        coverage_query = _domain_query_for_coverage(query)

        with self._lock:
            if not self.chunks:
                return [], notes

            explicit_file_set = {f.lower() for f in intent.explicit_files}
            sec_events = security_event_terms(query) if intent.topic == "security" else []

            allowed_indices = {
                i
                for i, c in enumerate(self.chunks)
                if _matches_filters(
                    c, filters, can_restricted, effective_include_archived, owner_id=owner_id
                )
                and (
                    intent.wants_meta
                    or c.file_name.lower() in explicit_file_set
                    or not is_meta_or_example_chunk(c)
                )
            }
            if not allowed_indices:
                return [], notes

            # 1. Dense semantic search via FAISS.
            # When owner-scoped, scan full index (up to 50k) so another user's docs
            # can NEVER starve this user's vectors out of the dense candidate pool.
            q_vec = self.embedder.embed_query(query)
            if owner_id is not None and len(allowed_indices) < len(self.chunks):
                dense_pool = min(len(self.chunks), 50000)
            else:
                dense_pool = min(max(top_k * 12, 60), len(self.chunks))
            dense_hits = self.vector_store.search(q_vec, top_k=dense_pool)

            dense_scores: dict[int, float] = {}
            dense_ranks: dict[int, int] = {}
            rank_counter = 1
            for chunk_id, score in dense_hits:
                idx = self._chunk_id_to_idx.get(chunk_id)
                if idx is None or idx not in allowed_indices:
                    continue
                dense_scores[idx] = score
                dense_ranks[idx] = rank_counter
                rank_counter += 1

            # 2. Sparse lexical search via BM25 over allowed indices
            bm25_hits = self.bm25.score_indices(coverage_query, allowed_indices=allowed_indices)
            bm25_scores: dict[int, float] = {}
            bm25_ranks: dict[int, int] = {}
            for r, (idx, score) in enumerate(bm25_hits[:dense_pool], start=1):
                bm25_scores[idx] = score
                bm25_ranks[idx] = r

            # 3. Combine with Reciprocal Rank Fusion (RRF) + exact term-coverage boost
            all_candidates = set(dense_ranks.keys()) | set(bm25_ranks.keys())
            scored: list[SearchResult] = []
            for idx in all_candidates:
                chunk = self.chunks[idx]
                rrf = 0.0
                if idx in dense_ranks:
                    rrf += 1.0 / (self.rrf_k + dense_ranks[idx])
                if idx in bm25_ranks:
                    rrf += 1.25 / (self.rrf_k + bm25_ranks[idx])

                cos = dense_scores.get(idx, 0.0)
                bm25_s = bm25_scores.get(idx, 0.0)
                # Compute coverage against filename + section + sanitized text using domain terms
                cov_text = f"{chunk.file_name} {chunk.section} {chunk.sanitized_text}"
                coverage = compute_term_coverage(coverage_query, cov_text)

                # Small bonus for high distinctive term coverage (helps needle-in-haystack & tables)
                rrf += 0.008 * coverage
                if cos >= 0.45:
                    rrf += 0.005 * cos
                # Prioritize IT/security documents when query is security-related and chunk matches
                if (
                    intent.topic == "security"
                    and is_security_document(chunk)
                    and (cos >= self.min_cosine_score or bm25_s > 0.0)
                ):
                    rrf += 0.012
                if explicit_file_set and chunk.file_name.lower() in explicit_file_set:
                    rrf += 0.05

                scored.append(
                    SearchResult(
                        chunk=chunk,
                        score=rrf,
                        cosine_score=cos,
                        bm25_score=bm25_s,
                        term_coverage=coverage,
                    )
                )

            scored.sort(key=lambda r: r.score, reverse=True)

            # 4. Calibrated relevance gating to prevent hallucinations on unanswerable queries
            if apply_relevance_gate and scored:
                gated: list[SearchResult] = []
                for res in scored:
                    explicit_match = (
                        bool(explicit_file_set)
                        and res.chunk.file_name.lower() in explicit_file_set
                    )
                    strong_semantic = res.cosine_score >= 0.50
                    solid_hybrid = (
                        res.term_coverage >= self.min_term_coverage
                        and (res.cosine_score >= self.min_cosine_score or res.bm25_score > 0.0)
                    )
                    # For high-specificity security events (e.g. "data breach", "phishing"),
                    # prevent unrelated policies from passing solely on generic words like "data".
                    if sec_events and not explicit_match:
                        cov_text_low = (
                            f"{res.chunk.file_name} {res.chunk.section} {res.chunk.sanitized_text}"
                        ).lower()
                        has_event_term = any(
                            ev[:5] in cov_text_low for ev in sec_events if len(ev) >= 5
                        )
                        is_sec_doc = is_security_document(res.chunk)
                        has_related_security_terms = (
                            is_sec_doc
                            and res.bm25_score > 0.0
                            and res.term_coverage >= self.min_term_coverage
                        )
                        if not has_event_term and not (
                            is_sec_doc and res.cosine_score >= 0.30
                        ) and not has_related_security_terms:
                            if res.cosine_score < 0.45:
                                continue

                    # For multi-topic cross-document questions, allow chunks strongly matching
                    # any distinctive sub-query clause (still gated by semantic or BM25 score).
                    sub_match = False
                    if intent.needs_diversity and intent.sub_queries and (
                        res.cosine_score >= self.min_cosine_score or res.bm25_score > 0.0
                    ):
                        cov_text = f"{res.chunk.file_name} {res.chunk.section} {res.chunk.sanitized_text}"
                        for sq in intent.sub_queries:
                            sq_dom = _domain_query_for_coverage(sq)
                            if sq_dom and compute_term_coverage(sq_dom, cov_text) >= 0.50:
                                sub_match = True
                                break
                    if explicit_match or strong_semantic or solid_hybrid or sub_match:
                        gated.append(res)
                scored = gated

            # 5. Apply document diversity for comparison / cross-document queries
            if intent.intent == "comparison" and len(explicit_file_set) >= 2 and scored:
                explicit_only = [
                    r for r in scored if r.chunk.file_name.lower() in explicit_file_set
                ]
                found_names = {r.chunk.file_name.lower() for r in explicit_only}
                # If all explicitly named documents were retrieved, focus results strictly on them
                if explicit_file_set.issubset(found_names):
                    results = _diversify_results(
                        explicit_only,
                        top_k=top_k,
                        explicit_files=intent.explicit_files,
                    )
                else:
                    results = _diversify_results(
                        scored,
                        top_k=top_k,
                        explicit_files=intent.explicit_files,
                    )
            elif intent.needs_diversity and scored:
                results = _diversify_results(
                    scored,
                    top_k=top_k,
                    explicit_files=intent.explicit_files,
                )
            elif intent.topic == "security" and scored:
                # Never discard a relevant IT/security chunk because another doc scored higher
                sec_hits = [r for r in scored if is_security_document(r.chunk)]
                if sec_hits and len(sec_hits) < len(scored):
                    results = _diversify_results(scored, top_k=top_k)
                else:
                    results = scored[:top_k]
            else:
                results = scored[:top_k]

            for rank, res in enumerate(results, start=1):
                res.rank = rank
                if res.chunk.injection_detected:
                    note = (
                        f"Prompt-injection pattern detected and neutralized in "
                        f"{res.chunk.file_name}."
                    )
                    if note not in notes:
                        notes.append(note)

            return results, notes
