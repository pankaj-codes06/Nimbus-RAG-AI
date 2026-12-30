"""Pure-Python BM25Okapi lexical retriever for exact identifiers, codes, and table lookups."""

from __future__ import annotations

import math
import re
from collections import Counter

from backend.app.models import DocumentChunk

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "in", "on", "at", "to", "for", "of", "with", "by", "from", "as",
    "and", "or", "not", "if", "this", "that", "these", "those", "it",
    "its", "we", "our", "you", "your", "i", "my", "do", "does", "did",
    "what", "when", "where", "which", "who", "how", "can", "may", "should",
    "get", "gets", "about", "into", "many", "much", "there", "policy",
    "policies", "company", "document", "section", "general", "cover",
}

# Preserve alphanumeric codes like SOP-SEC-014, POL-REF-002, G7
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def tokenize(text: str, remove_stopwords: bool = False) -> list[str]:
    raw = _TOKEN_RE.findall(text.lower())
    tokens: list[str] = []
    for tok in raw:
        if remove_stopwords and tok in STOPWORDS:
            continue
        tokens.append(tok)
        # Also index sub-parts of hyphenated codes (e.g. "sop-sec-014" -> "sop", "sec", "014")
        if "-" in tok:
            for part in tok.split("-"):
                if part and (not remove_stopwords or part not in STOPWORDS):
                    tokens.append(part)
    return tokens


def content_terms(query: str) -> list[str]:
    """Return distinctive non-stopword query terms (with simple singularization)."""
    tokens = _TOKEN_RE.findall(query.lower())
    result: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if tok in STOPWORDS or len(tok) <= 1:
            continue
        if tok not in seen:
            seen.add(tok)
            result.append(tok)
    return result


# True morphological variants of the same word (never cross-topic synonyms) so
# coverage scoring matches "lose" <-> "lost"/"loss", "stolen" <-> "steal", etc.
_MORPH_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"lose", "lost", "loss", "losing"}),
    frozenset({"steal", "stolen", "stealing"}),
    frozenset({"breach", "breached", "breaches", "breaching"}),
    frozenset({"compromise", "compromised", "compromises", "compromising"}),
    frozenset({"phish", "phishing", "phished"}),
    frozenset({"password", "passwords"}),
    frozenset({"device", "devices"}),
    frozenset({"laptop", "laptops"}),
    frozenset({"incident", "incidents"}),
    frozenset({"expire", "expires", "expired", "expiration"}),
    frozenset({"carry", "carried", "carrying"}),
    frozenset({"report", "reported", "reporting", "reports"}),
    frozenset({"lock", "locked", "locking", "locks"}),
    frozenset({"wipe", "wiped", "wiping", "wipes"}),
)

_MORPH_MAP: dict[str, frozenset[str]] = {
    word: group for group in _MORPH_GROUPS for word in group
}

# A small set of high-confidence enterprise terms helps sparse retrieval when a
# question uses a common title or wording that differs from the source document.
_QUERY_SYNONYMS: dict[str, tuple[str, ...]] = {
    "ceo": ("chief executive",),
    "cfo": ("chief financial officer",),
    "cto": ("chief technology officer",),
    "salary": ("compensation", "remuneration", "earnings", "annual income"),
}


def compute_term_coverage(query: str, text: str) -> float:
    """Fraction of distinctive query terms present (exact, morph, or simple stem) in text."""
    q_terms = content_terms(query)
    if not q_terms:
        # Fallback to all tokens if query was purely stopwords
        all_q = set(tokenize(query, remove_stopwords=False))
        if not all_q:
            return 0.0
        doc_tokens = set(tokenize(text, remove_stopwords=False))
        return len(all_q & doc_tokens) / len(all_q)

    doc_lower = text.lower()
    doc_tokens = set(tokenize(doc_lower, remove_stopwords=False))
    matched = 0
    for term in q_terms:
        if term in doc_tokens or term in doc_lower:
            matched += 1
        elif term in _MORPH_MAP and (_MORPH_MAP[term] & doc_tokens):
            matched += 1
        elif any(
            synonym in doc_lower
            or set(tokenize(synonym, remove_stopwords=False)) <= doc_tokens
            for synonym in _QUERY_SYNONYMS.get(term, ())
        ):
            matched += 1
        elif len(term) > 4 and term.rstrip("s") in doc_lower:
            matched += 1
    return matched / len(q_terms)


class BM25Index:
    """In-memory BM25Okapi index synchronized with the SQLite chunk store."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.chunks: list[DocumentChunk] = []
        self.doc_freqs: dict[str, int] = {}
        self.term_freqs: list[Counter[str]] = []
        self.doc_lens: list[int] = []
        self.avgdl: float = 0.0
        self.idf: dict[str, float] = {}

    def build(self, chunks: list[DocumentChunk]) -> None:
        self.chunks = list(chunks)
        self.doc_freqs = {}
        self.term_freqs = []
        self.doc_lens = []

        n = len(self.chunks)
        if n == 0:
            self.avgdl = 0.0
            self.idf = {}
            return

        total_len = 0
        for c in self.chunks:
            # Index sanitized text plus file_name & folder_path for filename/code queries
            index_text = f"{c.file_name} {c.folder_path} {c.section} {c.sanitized_text}"
            toks = tokenize(index_text, remove_stopwords=False)
            tf = Counter(toks)
            self.term_freqs.append(tf)
            dlen = len(toks)
            self.doc_lens.append(dlen)
            total_len += dlen
            for tok in tf:
                self.doc_freqs[tok] = self.doc_freqs.get(tok, 0) + 1

        self.avgdl = total_len / n
        self.idf = {
            tok: math.log(1.0 + (n - df + 0.5) / (df + 0.5))
            for tok, df in self.doc_freqs.items()
        }

    def score_indices(self, query: str, allowed_indices: set[int] | None = None) -> list[tuple[int, float]]:
        if not self.chunks:
            return []
        q_tokens = tokenize(query, remove_stopwords=True)
        if not q_tokens:
            q_tokens = tokenize(query, remove_stopwords=False)
        expanded = [
            token
            for term in q_tokens
            for synonym in _QUERY_SYNONYMS.get(term, ())
            for token in tokenize(synonym, remove_stopwords=True)
        ]
        morphological = [
            variant
            for term in q_tokens
            for variant in _MORPH_MAP.get(term, ())
            if variant != term
        ]
        q_tokens = list(dict.fromkeys([*q_tokens, *expanded, *morphological]))
        if not q_tokens:
            return []

        scores: list[tuple[int, float]] = []
        candidate_iter = allowed_indices if allowed_indices is not None else range(len(self.chunks))
        for idx in candidate_iter:
            tf = self.term_freqs[idx]
            dlen = self.doc_lens[idx]
            denom_base = self.k1 * (1.0 - self.b + self.b * (dlen / max(self.avgdl, 1e-6)))
            s = 0.0
            for q in q_tokens:
                f = tf.get(q, 0)
                if f == 0:
                    continue
                idf = self.idf.get(q, 0.0)
                s += idf * (f * (self.k1 + 1.0)) / (f + denom_base)
            if s > 0.0:
                scores.append((idx, s))

        scores.sort(key=lambda x: x[1], reverse=True)
        return scores
