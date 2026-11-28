"""Keenable tool placeholder (3 tiers, rate limiter, cache implemented in M2)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PageResult:
    url: str
    title: str
    content: str
    tier: str
    ok: bool = True
    error: str = ""
