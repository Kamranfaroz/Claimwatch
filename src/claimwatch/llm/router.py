"""Resilient LLM router: disk cache, 429 backoff + Retry-After, fallback model, and rule-based degradation."""

from __future__ import annotations

import time
from typing import Callable

from claimwatch.config import Config
from claimwatch.llm.base import DiskLLMCache, LLMClient, LLMVerdict, compute_prompt_hash
from claimwatch.llm.gemini import GeminiLLMClient, RateLimitOrTransientError
from claimwatch.llm.mock import MockLLMClient
from claimwatch.llm.openai_compat import OpenAICompatLLMClient
from claimwatch.tools.rate_limit import compute_backoff_seconds


class ResilientLLMRouter(LLMClient):
    """Routes claim verification across cache -> primary -> fallback -> rule-based degraded mode."""

    def __init__(
        self,
        *,
        primary: LLMClient | None,
        fallback: LLMClient | None,
        degraded: MockLLMClient | None = None,
        cache: DiskLLMCache | None = None,
        mock_mode: bool = False,
        sleeper: Callable[[float], None] | None = None,
        on_switch: Callable[[str, str], None] | None = None,
        max_429_retries: int = 2,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.degraded = degraded or MockLLMClient()
        self.cache = cache
        self.mock_mode = mock_mode
        self._sleeper = sleeper or time.sleep
        self.on_switch = on_switch
        self.max_429_retries = max_429_retries
        self.switches: list[tuple[str, str]] = []

    @classmethod
    def from_config(
        cls,
        config: Config,
        *,
        on_switch: Callable[[str, str], None] | None = None,
    ) -> "ResilientLLMRouter":
        cache = DiskLLMCache(config.cache_dir)
        if config.mock_mode:
            return cls(
                primary=None,
                fallback=None,
                degraded=MockLLMClient(),
                cache=cache,
                mock_mode=True,
                on_switch=on_switch,
            )

        if config.has_gemini_key:
            primary = GeminiLLMClient(config.gemini_api_key, config.model_name)
            fallback = (
                GeminiLLMClient(config.gemini_api_key, config.fallback_model)
                if config.fallback_model and config.fallback_model != config.model_name
                else None
            )
        elif config.has_openai_compat_key:
            primary = OpenAICompatLLMClient(config.llm_base_url, config.llm_api_key, config.model_name)
            fallback = (
                OpenAICompatLLMClient(config.llm_base_url, config.llm_api_key, config.fallback_model)
                if config.fallback_model and config.fallback_model != config.model_name
                else None
            )
        else:
            primary = None
            fallback = None

        return cls(
            primary=primary,
            fallback=fallback,
            degraded=MockLLMClient(),
            cache=cache,
            mock_mode=False,
            on_switch=on_switch,
        )

    def _record_switch(self, target: str, reason: str) -> None:
        self.switches.append((target, reason))
        if self.on_switch:
            self.on_switch(target, reason)

    def _call_with_backoff(self, client: LLMClient, claim: str, page_markdown: str, url: str) -> LLMVerdict:
        for attempt in range(self.max_429_retries + 1):
            try:
                return client.verify_claim(claim, page_markdown, url=url)
            except RateLimitOrTransientError as exc:
                if attempt < self.max_429_retries:
                    wait_s = compute_backoff_seconds(attempt, retry_after=exc.retry_after)
                    self._sleeper(wait_s)
                    continue
                raise

    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        if self.mock_mode or self.primary is None:
            return self.degraded.verify_claim(claim, page_markdown, url=url)

        cache_key = compute_prompt_hash(f"{url}\n{claim}", page_markdown[:6000])
        if self.cache is not None:
            cached = self.cache.get(cache_key)
            if cached is not None:
                return cached

        try:
            verdict = self._call_with_backoff(self.primary, claim, page_markdown, url)
            if self.cache is not None:
                self.cache.put(cache_key, verdict)
            return verdict
        except Exception as primary_exc:
            self._record_switch("fallback_model", f"Primary failed: {primary_exc}")

        if self.fallback is not None:
            try:
                verdict = self._call_with_backoff(self.fallback, claim, page_markdown, url)
                if self.cache is not None:
                    self.cache.put(cache_key, verdict)
                return verdict
            except Exception as fb_exc:
                self._record_switch("degraded_rule_based", f"Fallback failed: {fb_exc}")

        self._record_switch("degraded_rule_based", "Using deterministic rule-based verifier")
        degraded_verdict = self.degraded.verify_claim(claim, page_markdown, url=url)
        return LLMVerdict(
            supports=degraded_verdict.supports,
            confidence=degraded_verdict.confidence,
            reason=f"Degraded rule-based: {degraded_verdict.reason}",
            summary=degraded_verdict.summary,
            model_used="rule-based-degraded",
            tier="degraded-rule",
        )
