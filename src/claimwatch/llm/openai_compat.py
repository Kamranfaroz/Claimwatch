"""Tool-less OpenAI-compatible LLM adapter over httpx with usage extraction."""

from __future__ import annotations

from dataclasses import replace
from typing import Callable

import httpx

from claimwatch.llm.base import LLMClient, LLMVerdict, validate_verdict_payload
from claimwatch.llm.gemini import _SYSTEM_INSTRUCTION, RateLimitOrTransientError, _build_prompt
from claimwatch.llm.pricing import BudgetExceededError, TokenUsage
from claimwatch.safety.killswitch import KillSwitchTriggered
from claimwatch.safety.tripwires import SecretHostBindingGuard, build_secret_guard
from claimwatch.tools.rate_limit import parse_retry_after


class OpenAICompatLLMClient(LLMClient):
    """Calls any OpenAI-compatible /chat/completions endpoint with no tools."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model_name: str,
        *,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 20.0,
        on_attempt: Callable[[int], None] | None = None,
        secret_guard: SecretHostBindingGuard | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self._http = http_client or httpx.Client(timeout=timeout_seconds)
        self._owns_http = http_client is None
        self._on_attempt = on_attempt
        guard = secret_guard or build_secret_guard(llm_api_key=api_key, llm_base_url=self.base_url)
        guard.attach_to_httpx(self._http)

    def close(self) -> None:
        if self._owns_http:
            try:
                self._http.close()
            except (httpx.HTTPError, OSError, RuntimeError):
                pass

    def _call_once(
        self,
        prompt: str,
        *,
        on_attempt: Callable[[int], None] | None = None,
    ) -> tuple[str, TokenUsage]:
        hook = on_attempt or self._on_attempt
        if hook is not None:
            hook(len(prompt))

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model_name,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _SYSTEM_INSTRUCTION},
                {"role": "user", "content": prompt},
            ],
        }
        resp = self._http.post(f"{self.base_url}/chat/completions", headers=headers, json=body)
        if resp.status_code == 429 or resp.status_code >= 500 or resp.status_code == 404:
            raise RateLimitOrTransientError(
                f"OpenAI-compat HTTP {resp.status_code}: {resp.text[:200]}",
                retry_after=parse_retry_after(resp.headers.get("Retry-After")),
                is_rate_limit=(resp.status_code == 429),
            )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        usage_raw = data.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
            output_tokens=int(usage_raw.get("completion_tokens") or 0),
            thoughts_tokens=0,
        )
        return content, usage

    def verify_claim(
        self,
        claim: str,
        page_markdown: str,
        *,
        url: str = "",
        on_attempt: Callable[[int], None] | None = None,
        on_usage: Callable[[TokenUsage], None] | None = None,
    ) -> LLMVerdict:
        prompt = _build_prompt(claim, page_markdown, url)
        total_usage = TokenUsage()
        attempts_made = 0
        last_err: Exception | None = None
        for attempt in range(2):
            attempts_made += 1
            call_prompt = prompt if attempt == 0 else prompt + "\nReturn valid JSON only."
            raw, usage = self._call_once(call_prompt, on_attempt=on_attempt)
            total_usage = total_usage.add(usage)
            if on_usage is not None:
                on_usage(usage)
            try:
                verdict = validate_verdict_payload(raw, model_used=self.model_name, tier="openai-compat")
                return replace(
                    verdict,
                    prompt_tokens=total_usage.prompt_tokens,
                    output_tokens=total_usage.output_tokens,
                    thoughts_tokens=total_usage.thoughts_tokens,
                    attempts=attempts_made,
                    raw_response=raw[:1500],
                )
            except (BudgetExceededError, KillSwitchTriggered):
                raise
            except ValueError as exc:
                last_err = exc
        raise ValueError(f"OpenAI-compat returned invalid verdict JSON twice: {last_err}")
