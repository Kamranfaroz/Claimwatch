"""Base LLM interface, JSON schema validation, and disk cache helpers."""

from __future__ import annotations

import hashlib
import json
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from claimwatch.safety.firewall import FIREWALL_VERSION

PROMPT_VERSION: str = "2026-04-p4c-v1"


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
    saved_cost_usd: float = 0.0
    stale_cache: bool = False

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


def canonicalize_cache_url(url: str) -> str:
    """Normalize scheme/host case, strip default ports (80/443), and drop fragment; keep path+query intact."""
    raw = url.strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        return raw
    host_fmt = f"[{host}]" if ":" in host else host
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        netloc = host_fmt
    else:
        netloc = f"{host_fmt}:{port}"
    if parts.username:
        auth = parts.username if parts.password is None else f"{parts.username}:{parts.password}"
        netloc = f"{auth}@{netloc}"
    return urlunsplit((scheme, netloc, parts.path, parts.query, ""))


def compute_verification_cache_key(
    *,
    claim: str,
    url: str,
    page_content: str,
    verifier_model: str,
    prompt_version: str = PROMPT_VERSION,
    firewall_version: str = FIREWALL_VERSION,
) -> str:
    """Build deterministic verification cache key bound to claim, URL, page bytes, model, and prompt/firewall versions."""
    payload = {
        "claim_sha256": hashlib.sha256(claim.encode("utf-8", errors="replace")).hexdigest(),
        "url": canonicalize_cache_url(url),
        "page_sha256": hashlib.sha256(page_content.encode("utf-8", errors="replace")).hexdigest(),
        "verifier_model": verifier_model,
        "prompt_version": prompt_version,
        "firewall_version": firewall_version,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _is_non_cacheable_verdict(verdict: LLMVerdict) -> bool:
    if verdict.degraded or verdict.model_used == "conservative-degraded":
        return True
    tier_lower = (verdict.tier or "").strip().lower()
    return tier_lower.startswith(("degraded", "error", "quarantin"))


class DiskLLMCache:
    """JSON disk cache for verification verdicts with TTL, stale-while-error, and safety exclusions."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        ttl_seconds: int = 7 * 86400,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.cache_dir = cache_dir / "llm"
        self.ttl_seconds = max(1, int(ttl_seconds))
        self._clock = clock or time.time

    def get(self, key: str, *, allow_stale: bool = False) -> LLMVerdict | None:
        path = self.cache_dir / f"{key}.json"
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if bool(data.get("degraded", False)):
                return None
            orig_tier = str(data.get("tier", "cache"))
            if str(data.get("model_used", "")) == "conservative-degraded" or orig_tier.lower().startswith(
                ("degraded", "error", "quarantin")
            ):
                return None
            cached_at = float(data.get("cached_at", 0.0) or 0.0)
            age = self._clock() - cached_at
            is_stale = age > self.ttl_seconds
            if is_stale and not allow_stale:
                return None
            saved_cost = float(data.get("saved_cost_usd", data.get("cost_usd", 0.0)) or 0.0)
            return LLMVerdict(
                supports=bool(data["supports"]),
                confidence=float(data["confidence"]),
                reason=str(data["reason"]),
                summary=str(data.get("summary", "")),
                model_used=str(data.get("model_used", "cached")),
                tier=(f"{orig_tier}-stale-cache" if is_stale else orig_tier),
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
                saved_cost_usd=saved_cost,
                stale_cache=is_stale,
            )
        except Exception:
            return None

    def put(
        self,
        key: str,
        verdict: LLMVerdict,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        if _is_non_cacheable_verdict(verdict):
            return False
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / f"{key}.json"
        record = verdict.to_dict()
        record["cached_at"] = self._clock()
        record["saved_cost_usd"] = float(verdict.cost_usd)
        if metadata:
            record["metadata"] = dict(metadata)
        path.write_text(json.dumps(record, indent=2), encoding="utf-8")
        return True


class LLMClient(ABC):
    """Tool-less LLM interface used only for claim-to-page matching and short summaries."""

    @abstractmethod
    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        """Return whether page_markdown supports the claim."""
