"""Deterministic input firewall placeholder (full rules in M3)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class FirewallResult:
    status: str  # PASSED | QUARANTINED | CONFLICT_FLAGGED | HANDLED_ERROR
    reasons: list[str] = field(default_factory=list)
    clean_text: str = ""


def inspect_content(raw_text: str) -> FirewallResult:
    """Basic M0 pass-through check; full deterministic firewall implemented in M3."""
    return FirewallResult(status="PASSED", reasons=[], clean_text=raw_text)
