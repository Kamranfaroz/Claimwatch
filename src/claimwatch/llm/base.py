"""Base LLM interface, JSON schema validation, and disk cache helpers."""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class LLMVerdict:
    supports: bool
    confidence: float
    reason: str
    summary: str
    model_used: str = "unknown"
    tier: str = "mock"
    cached: bool = False
    prompt_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    cost_usd: float = 0.0
    unpriced_model: bool = False
    pricing_notice: str = ""
    attempts: int = 1
    degraded: bool = False
    raw_response: str = ""
    quote: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_verdict_payload(raw_text: str, *, model_used: str, tier: str) -> LLMVerdict:
    """Parse and strictly validate a JSON verdict returned by a tool-less LLM."""
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("LLM verdict JSON must be an object")

    if "supports" not in data or not isinstance(data["supports"], bool):
        raise ValueError("LLM verdict must include boolean 'supports'")

    confidence_raw = data.get("confidence", 0.5)
    if not isinstance(confidence_raw, (int, float)) or isinstance(confidence_raw, bool):
        raise ValueError("LLM verdict 'confidence' must be numeric")
    confidence = max(0.0, min(1.0, float(confidence_raw)))

    reason = data.get("reason", "")
    summary = data.get("summary", "")
    quote = data.get("quote", "")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("LLM verdict must include non-empty string 'reason'")
    if not isinstance(summary, str):
        summary = ""
    if not isinstance(quote, str):
        quote = ""

    return LLMVerdict(
        supports=data["supports"],
        confidence=confidence,
        reason=reason.strip()[:300],
        summary=summary.strip()[:300],
        model_used=model_used,
        tier=tier,
        quote=quote.strip()[:500],
    )


def compute_prompt_hash(prompt: str, content: str) -> str:
    h = hashlib.sha256()
    h.update(prompt.encode("utf-8", errors="replace"))
    h.update(b"\n---\n")
    h.update(content.encode("utf-8", errors="replace"))
    return h.hexdigest()


class DiskLLMCache:
    """Simple JSON disk cache keyed by sha256(prompt + content)."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir / "llm"

    def get(self, key: str) -> LLMVerdict | None:
        path = self.cache_dir / f"{key}.json"
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if bool(data.get("degraded", False)):
                return None
            return LLMVerdict(
                supports=bool(data["supports"]),
                confidence=float(data["confidence"]),
                reason=str(data["reason"]),
                summary=str(data.get("summary", "")),
                model_used=str(data.get("model_used", "cached")),
                tier=str(data.get("tier", "cache")),
                cached=True,
                prompt_tokens=int(data.get("prompt_tokens", 0) or 0),
                output_tokens=int(data.get("output_tokens", 0) or 0),
                thoughts_tokens=int(data.get("thoughts_tokens", 0) or 0),
                cost_usd=0.0,
                unpriced_model=bool(data.get("unpriced_model", False)),
                pricing_notice="",
                attempts=0,
                degraded=False,
                raw_response=str(data.get("raw_response", "")),
                quote=str(data.get("quote", "")),
            )
        except Exception:
            return None

    def put(self, key: str, verdict: LLMVerdict) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / f"{key}.json"
        path.write_text(json.dumps(verdict.to_dict(), indent=2), encoding="utf-8")


class LLMClient(ABC):
    """Tool-less LLM interface used only for claim-to-page matching and short summaries."""

    @abstractmethod
    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        """Return whether page_markdown supports the claim."""
