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


def _select_best_verbatim_quote(claim: str, page_markdown: str, *, max_len: int = 320) -> str:
    """Pick the highest-overlap verbatim passage (>= 12 non-space chars) from page_markdown."""
    claim_tokens = tokenize_claim(claim)
    candidates: list[tuple[str, bool]] = []
    for raw_line in page_markdown.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        is_heading = line.startswith("#")
        if len(line) <= max_len:
            candidates.append((line, is_heading))
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip()]
        for idx, sent in enumerate(sentences):
            if len(sent) <= max_len:
                candidates.append((sent, is_heading))
            if idx + 1 < len(sentences):
                pair = f"{sent} {sentences[idx + 1]}"
                if len(pair) <= max_len and pair in line:
                    candidates.append((pair, is_heading))
        if len(line) > max_len and not sentences:
            candidates.append((line[:max_len], is_heading))

    best_quote = ""
    best_rank: tuple[int, int, int] = (-1, -1, -10000)
    for cand, is_heading in candidates:
        if len(re.sub(r"\s+", "", cand)) < 12:
            continue
        overlap_hits = len(claim_tokens & tokenize_claim(cand))
        rank = (overlap_hits, 0 if is_heading else 1, -len(cand))
        if rank > best_rank:
            best_rank = rank
            best_quote = cand
    return best_quote


class MockLLMClient(LLMClient):
    """Deterministic claim verifier for --mock and key-free fallback."""

    def __init__(self, overlap_threshold: float = 0.45) -> None:
        self.overlap_threshold = overlap_threshold

    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        score = token_overlap_score(claim, page_markdown)
        supports = score >= self.overlap_threshold
        quote = _select_best_verbatim_quote(claim, page_markdown) if supports else ""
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
            quote=quote,
        )
