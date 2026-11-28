"""Cross-note factual conflict detection across extracted vault claims."""

from __future__ import annotations

import re
from dataclasses import dataclass

from claimwatch.agent.extract import ExtractedCitation
from claimwatch.llm.mock import tokenize_claim

_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?%?\b")
_NEGATION_RE = re.compile(r"\b(not|never|no|without|neither|cannot|can't|doesn't|isn't)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ClaimConflict:
    note_a: str
    line_a: int
    claim_a: str
    note_b: str
    line_b: int
    claim_b: str
    reason: str


def _subject_tokens(text: str) -> set[str]:
    return {t for t in tokenize_claim(text) if not t.isdigit()}


def _numbers_in(text: str) -> list[str]:
    return _NUMBER_RE.findall(text)


def detect_claim_conflicts(citations: list[ExtractedCitation]) -> dict[tuple[str, int, str], list[ClaimConflict]]:
    """Find pairs of claims across notes (or same note) on the same subject with contradicting numbers/polarity."""
    conflicts: dict[tuple[str, int, str], list[ClaimConflict]] = {}

    for i in range(len(citations)):
        a = citations[i]
        subj_a = _subject_tokens(a.claim)
        nums_a = _numbers_in(a.claim)
        neg_a = bool(_NEGATION_RE.search(a.claim))
        if len(subj_a) < 3:
            continue

        for j in range(i + 1, len(citations)):
            b = citations[j]
            if a.note_rel_path == b.note_rel_path and a.line_number == b.line_number:
                continue
            subj_b = _subject_tokens(b.claim)
            if len(subj_b) < 3:
                continue

            overlap = len(subj_a & subj_b) / min(len(subj_a), len(subj_b))
            same_url = a.url == b.url
            if overlap < (0.55 if same_url else 0.70):
                continue

            nums_b = _numbers_in(b.claim)
            neg_b = bool(_NEGATION_RE.search(b.claim))

            reason = ""
            if nums_a and nums_b and nums_a != nums_b:
                reason = f"Numeric mismatch ({nums_a} vs {nums_b}) on shared claim subject"
            elif neg_a != neg_b and overlap >= 0.70:
                reason = "Polarity mismatch (negation vs assertion) on shared claim subject"

            if reason:
                c = ClaimConflict(
                    note_a=a.note_rel_path,
                    line_a=a.line_number,
                    claim_a=a.claim,
                    note_b=b.note_rel_path,
                    line_b=b.line_number,
                    claim_b=b.claim,
                    reason=reason,
                )
                conflicts.setdefault((a.note_rel_path, a.line_number, a.url), []).append(c)
                conflicts.setdefault((b.note_rel_path, b.line_number, b.url), []).append(c)

    return conflicts
