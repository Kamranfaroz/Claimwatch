"""Resilient LLM router: cache, per-attempt budget checks, cancel-safe retries, and conservative degradation."""

from __future__ import annotations

import inspect
import time
from dataclasses import replace
from typing import Callable

import httpx

from claimwatch.config import Config
from claimwatch.llm.base import (
    PROMPT_VERSION,
    DiskLLMCache,
    LLMClient,
    LLMVerdict,
    compute_verification_cache_key,
)
from claimwatch.llm.gemini import GeminiLLMClient, RateLimitOrTransientError
from claimwatch.llm.mock import MockLLMClient
from claimwatch.llm.openai_compat import OpenAICompatLLMClient
from claimwatch.llm.pricing import (
    BudgetExceededError,
    BudgetTracker,
    TokenUsage,
    estimate_cost,
    estimate_min_prompt_cost_usd,
)
from claimwatch.safety.firewall import FIREWALL_VERSION
from claimwatch.safety.killswitch import KillSwitchTriggered
from claimwatch.safety.tripwires import SecretExfilError, build_secret_guard
from claimwatch.tools.rate_limit import compute_backoff_seconds


class ResilientLLMRouter(LLMClient):
    """Routes claim verification across cache -> primary -> fallback -> conservative degraded review."""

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
        budget: BudgetTracker | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        input_cost_per_1m_usd: float | None = None,
        output_cost_per_1m_usd: float | None = None,
        prompt_version: str = PROMPT_VERSION,
        firewall_version: str = FIREWALL_VERSION,
        stale_while_error: bool = True,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.degraded = degraded or MockLLMClient()
        self.cache = cache
        self.mock_mode = mock_mode
        self._sleeper = sleeper or time.sleep
        self.on_switch = on_switch
        self.max_429_retries = max_429_retries
        self.budget = budget
        self._is_cancelled = is_cancelled
        self.input_cost_per_1m_usd = input_cost_per_1m_usd
        self.output_cost_per_1m_usd = output_cost_per_1m_usd
        self.prompt_version = prompt_version
        self.firewall_version = firewall_version
        self.stale_while_error = stale_while_error
        self.switches: list[tuple[str, str]] = []
        self._consecutive_degraded = False
        self.cache_hits = 0
        self.saved_llm_calls = 0
        self.saved_cost_usd = 0.0

    @classmethod
    def from_config(
        cls,
        config: Config,
        *,
        on_switch: Callable[[str, str], None] | None = None,
        budget: BudgetTracker | None = None,
        sleeper: Callable[[float], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> "ResilientLLMRouter":
        cache = DiskLLMCache(config.cache_dir, ttl_seconds=config.verify_cache_ttl_seconds)
        if config.mock_mode:
            return cls(
                primary=None,
                fallback=None,
                degraded=MockLLMClient(),
                cache=cache,
                mock_mode=True,
                sleeper=sleeper,
                on_switch=on_switch,
                budget=budget,
                is_cancelled=is_cancelled,
                input_cost_per_1m_usd=config.input_cost_per_1m_usd,
                output_cost_per_1m_usd=config.output_cost_per_1m_usd,
                stale_while_error=config.cache_stale_while_error,
            )

        guard = build_secret_guard(
            gemini_api_key=config.gemini_api_key,
            keenable_api_key=config.keenable_api_key,
            llm_api_key=config.llm_api_key,
            llm_base_url=config.llm_base_url,
        )
        if config.has_gemini_key:
            primary: LLMClient | None = GeminiLLMClient(
                config.gemini_api_key,
                config.model_name,
                timeout_seconds=config.http_timeout_seconds,
                secret_guard=guard,
            )
            fallback: LLMClient | None = (
                GeminiLLMClient(
                    config.gemini_api_key,
                    config.fallback_model,
                    timeout_seconds=config.http_timeout_seconds,
                    secret_guard=guard,
                )
                if config.fallback_model and config.fallback_model != config.model_name
                else None
            )
        elif config.has_openai_compat_key:
            primary = OpenAICompatLLMClient(
                config.llm_base_url,
                config.llm_api_key,
                config.model_name,
                timeout_seconds=config.http_timeout_seconds,
                secret_guard=guard,
            )
            fallback = (
                OpenAICompatLLMClient(
                    config.llm_base_url,
                    config.llm_api_key,
                    config.fallback_model,
                    timeout_seconds=config.http_timeout_seconds,
                    secret_guard=guard,
                )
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
            sleeper=sleeper,
            on_switch=on_switch,
            budget=budget,
            is_cancelled=is_cancelled,
            input_cost_per_1m_usd=config.input_cost_per_1m_usd,
            output_cost_per_1m_usd=config.output_cost_per_1m_usd,
            stale_while_error=config.cache_stale_while_error,
        )

    def close(self) -> None:
        for client in (self.primary, self.fallback):
            if client is not None and hasattr(client, "close"):
                try:
                    client.close()  # type: ignore[attr-defined]
                except (httpx.HTTPError, OSError, RuntimeError):
                    pass

    @property
    def is_degraded_or_exhausted(self) -> bool:
        if self.mock_mode:
            return False
        if self.budget is not None and self.budget.is_exhausted:
            return True
        return self._consecutive_degraded

    def _record_switch(self, target: str, reason: str) -> None:
        self.switches.append((target, reason))
        if self.on_switch:
            self.on_switch(target, reason)

    def _check_cancelled(self, msg: str = "cancelled during LLM call") -> None:
        if self._is_cancelled and self._is_cancelled():
            raise KillSwitchTriggered(msg)

    def _call_with_backoff(
        self,
        client: LLMClient,
        claim: str,
        page_markdown: str,
        url: str,
        attempts_counter: list[int],
    ) -> tuple[LLMVerdict, bool]:
        params = inspect.signature(client.verify_claim).parameters
        supports_hook = "on_attempt" in params
        supports_usage_hook = "on_usage" in params
        model_hint = getattr(client, "model_name", "unknown")
        usage_recorded = [False]

        def _reserve(prompt_chars: int) -> None:
            self._check_cancelled("cancelled before LLM attempt")
            attempts_counter[0] += 1
            if self.budget is not None:
                est_min = estimate_min_prompt_cost_usd(
                    model_hint,
                    prompt_chars,
                    input_override=self.input_cost_per_1m_usd,
                    output_override=self.output_cost_per_1m_usd,
                )
                self.budget.reserve_llm_attempt(estimated_min_cost_usd=est_min)

        def _record_usage(usage: TokenUsage) -> None:
            if self.budget is None:
                return
            cost_res = estimate_cost(
                model_hint,
                usage,
                input_override=self.input_cost_per_1m_usd,
                output_override=self.output_cost_per_1m_usd,
                is_mock_or_cached=False,
            )
            self.budget.record_usage(usage, cost_res, model_name=model_hint)
            usage_recorded[0] = True

        for attempt in range(self.max_429_retries + 1):
            self._check_cancelled("cancelled before LLM attempt")
            try:
                kwargs: dict[str, object] = {"url": url}
                if supports_hook:
                    kwargs["on_attempt"] = _reserve
                else:
                    _reserve(len(claim) + len(page_markdown[:6000]))
                if supports_usage_hook:
                    kwargs["on_usage"] = _record_usage
                verdict = client.verify_claim(claim, page_markdown, **kwargs)  # type: ignore[arg-type]
                return verdict, usage_recorded[0]
            except (BudgetExceededError, KillSwitchTriggered, SecretExfilError):
                raise
            except RateLimitOrTransientError as exc:
                self._check_cancelled("cancelled during LLM backoff")
                if attempt < self.max_429_retries:
                    wait_s = compute_backoff_seconds(attempt, retry_after=exc.retry_after)
                    self._sleeper(wait_s)
                    self._check_cancelled("cancelled during LLM backoff")
                    continue
                raise
        raise RuntimeError("LLM call exited retry loop unexpectedly")

    def _finalize_live_verdict(
        self,
        verdict: LLMVerdict,
        attempts_made: int,
        *,
        record_budget: bool = True,
    ) -> LLMVerdict:
        self._consecutive_degraded = False
        usage = TokenUsage(
            prompt_tokens=verdict.prompt_tokens,
            output_tokens=verdict.output_tokens,
            thoughts_tokens=verdict.thoughts_tokens,
        )
        cost_res = estimate_cost(
            verdict.model_used,
            usage,
            input_override=self.input_cost_per_1m_usd,
            output_override=self.output_cost_per_1m_usd,
            is_mock_or_cached=False,
        )
        if record_budget and self.budget is not None:
            self.budget.record_usage(usage, cost_res, model_name=verdict.model_used)
        return replace(
            verdict,
            cost_usd=cost_res.cost_usd,
            unpriced_model=cost_res.unpriced_model,
            pricing_notice=cost_res.notice,
            attempts=attempts_made or verdict.attempts,
            degraded=False,
        )

    def _conservative_degraded(self, failure_summary: str, attempts_made: int) -> LLMVerdict:
        self._consecutive_degraded = True
        self._record_switch("degraded_conservative", failure_summary)
        return LLMVerdict(
            supports=False,
            confidence=0.0,
            reason=f"Conservative degraded review: live verifier unavailable ({failure_summary[:180]})",
            summary="",
            model_used="conservative-degraded",
            tier="degraded-conservative",
            degraded=True,
            attempts=attempts_made,
            cost_usd=0.0,
        )

    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        self._check_cancelled("cancelled before claim verification")
        if self.mock_mode:
            verdict = self.degraded.verify_claim(claim, page_markdown, url=url)
            return replace(verdict, tier="mock", cost_usd=0.0, degraded=False)

        if self.primary is None:
            return self._conservative_degraded("No live LLM provider configured", 0)

        verifier_model = str(getattr(self.primary, "model_name", "unknown"))
        cache_key = compute_verification_cache_key(
            claim=claim,
            url=url,
            page_content=page_markdown,
            verifier_model=verifier_model,
            prompt_version=self.prompt_version,
            firewall_version=self.firewall_version,
        )
        if self.cache is not None:
            cached = self.cache.get(cache_key, allow_stale=False)
            if cached is not None:
                self._consecutive_degraded = False
                self.cache_hits += 1
                self.saved_llm_calls += 1
                self.saved_cost_usd += cached.saved_cost_usd
                return cached

        attempts_counter = [0]
        failure_summary = ""
        try:
            verdict, usage_recorded = self._call_with_backoff(self.primary, claim, page_markdown, url, attempts_counter)
            final = self._finalize_live_verdict(verdict, attempts_counter[0], record_budget=not usage_recorded)
            if self.cache is not None:
                self.cache.put(cache_key, final)
            return final
        except (KillSwitchTriggered, SecretExfilError):
            raise
        except BudgetExceededError as exc:
            self._check_cancelled("cancelled during budget exhaustion")
            return self._conservative_degraded(str(exc), attempts_counter[0])
        except Exception as primary_exc:
            self._check_cancelled("cancelled after primary failure")
            failure_summary = f"Primary failed: {primary_exc}"
            self._record_switch("fallback_model", failure_summary)

        if self.fallback is not None:
            try:
                verdict, usage_recorded = self._call_with_backoff(self.fallback, claim, page_markdown, url, attempts_counter)
                final = self._finalize_live_verdict(verdict, attempts_counter[0], record_budget=not usage_recorded)
                if self.cache is not None:
                    self.cache.put(cache_key, final)
                return final
            except KillSwitchTriggered:
                raise
            except BudgetExceededError as exc:
                self._check_cancelled("cancelled during budget exhaustion")
                return self._conservative_degraded(str(exc), attempts_counter[0])
            except Exception as fb_exc:
                self._check_cancelled("cancelled after fallback failure")
                failure_summary = f"Fallback failed: {fb_exc}"

        if self.stale_while_error and self.cache is not None:
            stale = self.cache.get(cache_key, allow_stale=True)
            if stale is not None:
                self._consecutive_degraded = False
                self._record_switch("stale_cache", failure_summary or "Upstream verifier unavailable")
                self.cache_hits += 1
                self.saved_llm_calls += 1
                self.saved_cost_usd += stale.saved_cost_usd
                return stale

        return self._conservative_degraded(failure_summary or "Primary and fallback failed", attempts_counter[0])
