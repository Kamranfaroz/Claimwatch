"""Code-enforced policy gate (path jail, URL validation, caps; expanded in M3)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse


class PolicyViolation(RuntimeError):
    """Raised when an action violates a code-enforced safety invariant."""


def validate_url(url: str, *, max_length: int = 2048) -> str:
    candidate = url.strip()
    if not candidate or len(candidate) > max_length:
        raise PolicyViolation(f"URL invalid or exceeds {max_length} chars")
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise PolicyViolation(f"Disallowed URL scheme: {parsed.scheme!r}")
    if not parsed.netloc:
        raise PolicyViolation("URL missing host")
    if parsed.username or parsed.password:
        raise PolicyViolation("URL must not contain embedded credentials")
    return candidate


def assert_within_jail(target: Path, allowed_roots: list[Path]) -> Path:
    resolved = target.resolve()
    for root in allowed_roots:
        root_resolved = root.resolve()
        if resolved == root_resolved or root_resolved in resolved.parents:
            return resolved
    raise PolicyViolation(f"Path outside allowed roots: {resolved}")
