"""OpenAI-compatible LLM adapter placeholder (full implementation in M2)."""

from claimwatch.llm.base import LLMClient, LLMVerdict
from claimwatch.llm.mock import MockLLMClient


class OpenAICompatLLMClient(LLMClient):
    def __init__(self, base_url: str, api_key: str, model_name: str) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model_name = model_name
        self._fallback = MockLLMClient()

    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        return self._fallback.verify_claim(claim, page_markdown, url=url)
