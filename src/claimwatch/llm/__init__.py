"""LLM adapters package."""

from claimwatch.llm.base import LLMClient, LLMVerdict
from claimwatch.llm.gemini import GeminiLLMClient
from claimwatch.llm.mock import MockLLMClient
from claimwatch.llm.openai_compat import OpenAICompatLLMClient
from claimwatch.llm.router import ResilientLLMRouter

__all__ = [
    "GeminiLLMClient",
    "LLMClient",
    "LLMVerdict",
    "MockLLMClient",
    "OpenAICompatLLMClient",
    "ResilientLLMRouter",
]
