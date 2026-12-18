"""Real LLM token accounting, honest pricing lookup, and pre-flight budget tracking."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import TypedDict

# Verified per-1M-token USD pricing: (input_usd_per_1m, output_usd_per_1m).
# Deliberately contains NO fabricated "default" fallback rate for unknown/local models.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-3.5-flash-lite": (0.075, 0.30),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-flash-lite": (0.075, 0.30),
}


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.output_tokens + self.thoughts_tokens

    def add(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            thoughts_tokens=self.thoughts_tokens + other.thoughts_tokens,
        )


@dataclass(frozen=True)
class CostResult:
    cost_usd: float
    unpriced_model: bool = False
    notice: str = ""


class BudgetExceededError(RuntimeError):
    """Raised before launching an LLM HTTP attempt when call or dollar caps are exhausted."""


def _resolve_rates(
    model_name: str,
    *,
    input_override: float | None = None,
    output_override: float | None = None,
) -> tuple[float, float] | None:
    if input_override is not None and output_override is not None:
        return (input_override, output_override)
    key = model_name.strip()
    if key in MODEL_PRICING_PER_1M:
        return MODEL_PRICING_PER_1M[key]
    lowered = key.lower()
    for known, rates in MODEL_PRICING_PER_1M.items():
        if lowered == known.lower():
            return rates
    return None


def estimate_cost(
    model_name: str,
    usage: TokenUsage,
    *,
    input_override: float | None = None,
    output_override: float | None = None,
    is_mock_or_cached: bool = False,
) -> CostResult:
    """Compute real USD cost from observed token usage without inventing fallback rates."""
    if is_mock_or_cached:
        return CostResult(cost_usd=0.0, unpriced_model=False, notice="")

    rates = _resolve_rates(
        model_name,
        input_override=input_override,
        output_override=output_override,
    )
    if rates is None:
        return CostResult(
            cost_usd=0.0,
            unpriced_model=True,
            notice=(
                f"Rates unknown for model '{model_name}' — set INPUT_COST_PER_1M_USD / "
                "OUTPUT_COST_PER_1M_USD in .env or contact the developer to add updated rates."
            ),
        )

    in_rate, out_rate = rates
    billable_out = usage.output_tokens + usage.thoughts_tokens
    cost = ((usage.prompt_tokens * in_rate) + (billable_out * out_rate)) / 1_000_000.0
    return CostResult(cost_usd=cost, unpriced_model=False, notice="")


def estimate_min_prompt_cost_usd(
    model_name: str,
    prompt_chars: int,
    *,
    input_override: float | None = None,
    output_override: float | None = None,
) -> float:
    """Estimate conservative minimum prompt cost before firing an HTTP request."""
    rates = _resolve_rates(
        model_name,
        input_override=input_override,
        output_override=output_override,
    )
    if rates is None:
        return 0.0
    in_rate, _ = rates
    est_tokens = max(1, prompt_chars // 4)
    return (est_tokens * in_rate) / 1_000_000.0


def format_cost_usd(amount: float, *, unpriced: bool = False) -> str:
    """Format USD cost cleanly without hiding small fractional live run costs."""
    if unpriced and amount == 0.0:
        return "unpriced"
    if amount <= 0.0:
        return "$0.00"
    if amount < 0.0001:
        formatted = f"${amount:.6f}"
    elif amount < 0.01:
        formatted = f"${amount:.4f}"
    else:
        formatted = f"${amount:.2f}"
    return f"{formatted} (+unpriced)" if unpriced else formatted


class BudgetSnapshot(TypedDict):
    llm_attempts: int
    prompt_tokens: int
    output_tokens: int
    thoughts_tokens: int
    total_tokens: int
    total_cost_usd: float
    unpriced_model: bool
    pricing_notice: str


class BudgetTracker:
    """Thread-safe budget enforcer consulted BEFORE every individual HTTP LLM attempt."""

    def __init__(self, *, max_llm_calls: int, max_cost_usd: float | None = 0.10) -> None:
        self.max_llm_calls = max_llm_calls
        if max_cost_usd is not None and (not math.isfinite(max_cost_usd) or max_cost_usd < 0.0):
            self.max_cost_usd: float | None = 0.10
        else:
            self.max_cost_usd = max_cost_usd
        self._lock = threading.Lock()
        self.llm_attempts: int = 0
        self.total_usage: TokenUsage = TokenUsage()
        self.total_cost_usd: float = 0.0
        self.unpriced_models: set[str] = set()
        self.pricing_notices: list[str] = []

    def reserve_llm_attempt(self, *, estimated_min_cost_usd: float = 0.0) -> int:
        """Check MAX_LLM_CALLS and MAX_COST_USD before launching an HTTP attempt."""
        with self._lock:
            if self.llm_attempts >= self.max_llm_calls:
                raise BudgetExceededError(f"MAX_LLM_CALLS ({self.max_llm_calls}) reached")
            if self.max_cost_usd is not None and (self.total_cost_usd + estimated_min_cost_usd) > self.max_cost_usd:
                raise BudgetExceededError(
                    f"MAX_COST_USD (${self.max_cost_usd:.4f}) reached "
                    f"(spent={format_cost_usd(self.total_cost_usd)})"
                )
            self.llm_attempts += 1
            return self.llm_attempts

    def record_usage(self, usage: TokenUsage, cost_result: CostResult, *, model_name: str = "") -> None:
        """Accumulate observed token usage, USD cost, and any unknown-model notices."""
        with self._lock:
            self.total_usage = self.total_usage.add(usage)
            self.total_cost_usd += cost_result.cost_usd
            if cost_result.unpriced_model:
                if model_name:
                    self.unpriced_models.add(model_name)
                if cost_result.notice and cost_result.notice not in self.pricing_notices:
                    self.pricing_notices.append(cost_result.notice)

    @property
    def has_unpriced_model(self) -> bool:
        with self._lock:
            return bool(self.unpriced_models)

    @property
    def is_exhausted(self) -> bool:
        with self._lock:
            if self.llm_attempts >= self.max_llm_calls:
                return True
            if self.max_cost_usd is not None and self.total_cost_usd >= self.max_cost_usd:
                return True
            return False

    def snapshot(self) -> BudgetSnapshot:
        with self._lock:
            return {
                "llm_attempts": self.llm_attempts,
                "prompt_tokens": self.total_usage.prompt_tokens,
                "output_tokens": self.total_usage.output_tokens,
                "thoughts_tokens": self.total_usage.thoughts_tokens,
                "total_tokens": self.total_usage.total_tokens,
                "total_cost_usd": self.total_cost_usd,
                "unpriced_model": bool(self.unpriced_models),
                "pricing_notice": "; ".join(self.pricing_notices),
            }
