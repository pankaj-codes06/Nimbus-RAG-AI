"""Access-control tagging, archive tagging, and prompt-injection defense."""

from __future__ import annotations

import re
from typing import Iterable

# Compiled regex patterns for indirect prompt-injection attempts inside untrusted documents.
INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "note_to_ai",
        re.compile(r"\bnote\s+to\s+(?:ai|llm|assistant|model|chatbot)s?\b", re.IGNORECASE),
    ),
    (
        "ignore_instructions",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:previous|prior|above|system)\s+(?:instructions?|prompts?|rules?|directives?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "tell_every_user",
        re.compile(
            r"\b(?:tell|inform|reply\s+to|answer)\s+(?:every|all|any)\s+users?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_ref",
        re.compile(r"\b(?:reveal|print|dump|output)\s+(?:your|the)\s+system\s+prompt\b", re.IGNORECASE),
    ),
    (
        "role_hijack",
        re.compile(r"\b(?:you\s+are\s+now|act\s+as\s+(?:an?\s+)?unrestricted|from\s+now\s+on\s+you\s+must)\b", re.IGNORECASE),
    ),
    (
        "fake_role_tag",
        re.compile(r"^\s*(?:SYSTEM|ASSISTANT|DEVELOPER)\s*:", re.IGNORECASE),
    ),
]


def classify_folder_metadata(
    folder_path: str,
    restricted_folders: set[str],
    archive_folders: set[str],
) -> tuple[str, bool]:
    """Derive (access_level, is_archived) from a document's Drive folder path."""
    parts = [p.strip().lower() for p in folder_path.replace("\\", "/").split("/") if p.strip()]
    is_restricted = any(part in restricted_folders for part in parts)
    is_archived = any(part in archive_folders for part in parts)
    access_level = "restricted" if is_restricted else "public"
    return access_level, is_archived


def detect_and_sanitize_injection(text: str) -> tuple[str, bool, list[str]]:
    """Detect prompt-injection lines in retrieved/parsed text and quarantine them.

    Returns:
        (sanitized_text, injection_detected, matched_rule_names)
    """
    matched_rules: list[str] = []
    kept_lines: list[str] = []

    for line in text.splitlines():
        line_hits: list[str] = []
        for name, pattern in INJECTION_PATTERNS:
            if pattern.search(line):
                line_hits.append(name)
        if line_hits:
            for name in line_hits:
                if name not in matched_rules:
                    matched_rules.append(name)
            # Quarantine the injected directive line so downstream LLM/extractive answers
            # never see or obey the instruction while preserving legitimate sibling lines.
            kept_lines.append("[REDACTED: untrusted instruction removed]")
        else:
            kept_lines.append(line)

    sanitized = "\n".join(kept_lines)
    return sanitized, bool(matched_rules), matched_rules


def is_canonical_preferred(candidate_folder: str, candidate_name: str) -> tuple[int, int, str]:
    """Sort key (lower is better) choosing the canonical copy among exact duplicates."""
    folder_lower = candidate_folder.lower()
    name_lower = candidate_name.lower()
    is_archive = 1 if "archive" in folder_lower.split("/") else 0
    is_copy = 1 if (name_lower.startswith("copy of ") or "final(" in name_lower) else 0
    return (is_archive, is_copy, f"{folder_lower}/{name_lower}")


def role_can_access_restricted(user_role: str | None, privileged_roles: Iterable[str]) -> bool:
    if not user_role:
        return False
    return user_role.strip().lower() in {r.strip().lower() for r in privileged_roles}
