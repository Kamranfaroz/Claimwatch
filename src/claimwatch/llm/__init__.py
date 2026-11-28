"""LLM adapters package."""

from claimwatch.llm.base import LLMClient, LLMVerdict
from claimwatch.llm.mock import MockLLMClient

__all__ = ["LLMClient", "LLMVerdict", "MockLLMClient"]
