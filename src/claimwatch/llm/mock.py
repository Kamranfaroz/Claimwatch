"""Deterministic mock LLM adapter using normalized token overlap (zero network, zero cost)."""

from __future__ import annotations

import re

from claimwatch.llm.base import LLMClient, LLMVerdict

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
        "has", "have", "in", "is", "it", "its", "of", "on", "or", "that",
        "the", "their", "this", "to", "was", "were", "will", "with",
    }
)


def tokenize_claim(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]{2,}", text.lower())
    return {t for t in tokens if t not in _STOPWORDS}


def token_overlap_score(claim: str, page_markdown: str) -> float:
    claim_tokens = tokenize_claim(claim)
    if not claim_tokens:
        return 0.0
    page_tokens = tokenize_claim(page_markdown)
    matched = claim_tokens & page_tokens
    return len(matched) / len(claim_tokens)


class MockLLMClient(LLMClient):
    """Deterministic claim verifier for --mock and key-free fallback."""

    def __init__(self, overlap_threshold: float = 0.45) -> None:
        self.overlap_threshold = overlap_threshold

    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        score = token_overlap_score(claim, page_markdown)
        supports = score >= self.overlap_threshold
        first_line = next(
            (ln.strip("# ").strip() for ln in page_markdown.splitlines() if ln.strip()),
            "Empty page",
        )
        reason = (
            f"Mock overlap {score:.2f} >= {self.overlap_threshold:.2f}"
            if supports
            else f"Mock overlap {score:.2f} < {self.overlap_threshold:.2f}"
        )
        return LLMVerdict(
            supports=supports,
            confidence=round(min(0.99, max(0.05, score)), 2),
            reason=reason,
            summary=first_line[:160],
            model_used="mock-deterministic",
            tier="mock",
        )
