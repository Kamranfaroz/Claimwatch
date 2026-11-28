"""Tool-less OpenAI-compatible LLM adapter over httpx."""

from __future__ import annotations

import httpx

from claimwatch.llm.base import LLMClient, LLMVerdict, validate_verdict_payload
from claimwatch.llm.gemini import RateLimitOrTransientError, _SYSTEM_INSTRUCTION, _build_prompt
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
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self._http = http_client or httpx.Client(timeout=30.0)
        self._owns_http = http_client is None

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def _call_once(self, prompt: str) -> str:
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
        return data["choices"][0]["message"]["content"]

    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        prompt = _build_prompt(claim, page_markdown, url)
        last_err: Exception | None = None
        for attempt in range(2):
            raw = self._call_once(
                prompt if attempt == 0 else prompt + "\nReturn valid JSON only."
            )
            try:
                return validate_verdict_payload(raw, model_used=self.model_name, tier="openai-compat")
            except ValueError as exc:
                last_err = exc
        raise ValueError(f"OpenAI-compat returned invalid verdict JSON twice: {last_err}")
