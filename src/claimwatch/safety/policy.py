"""Code-enforced policy gate: path jail, URL safety, tool allowlist, git guards, grader denylist, caps."""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse


class PolicyViolation(RuntimeError):
    """Raised when an action violates a code-enforced safety invariant."""


_DNS_LABEL_RE = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")
_NUMERIC_LABEL_RE = re.compile(r"0x[0-9a-f]*|[0-9]+")

ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "workspace_init",
        "scan_vault",
        "extract_citations",
        "keenable_fetch",
        "keenable_search",
        "scholarly_search",
        "wayback_lookup",
        "llm_verify",
        "archive_write",
        "quarantine_write",
        "note_heal_write",
        "report_write",
        "git_commit_heal",
    }
)

SIDE_EFFECT_TOOLS: frozenset[str] = frozenset(
    {"archive_write", "quarantine_write", "note_heal_write", "git_commit_heal"}
)
FORBIDDEN_GIT_ACTIONS: frozenset[str] = frozenset({"merge", "push", "reset_hard", "clean"})
DENIED_READ_NAMES: frozenset[str] = frozenset({"expected.md", "manifest.json", ".env"})


def validate_url(url: str, *, max_length: int = 2048) -> str:
    """Allow only strict public ASCII http/https URLs without credentials, IP tricks, or local hosts."""
    candidate = url.strip()
    if not candidate or len(candidate) > max_length:
        raise PolicyViolation(f"URL invalid or exceeds {max_length} chars")
    if not candidate.isascii():
        raise PolicyViolation("URL must be ASCII (rejects homograph/look-alike hosts)")
    if "\\" in candidate or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in candidate):
        raise PolicyViolation("URL contains disallowed backslash, whitespace, or control character")

    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise PolicyViolation(f"Disallowed URL scheme: {parsed.scheme!r}")
    if not parsed.netloc or not parsed.hostname:
        raise PolicyViolation("URL missing host")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise PolicyViolation("URL must not contain embedded credentials")

    host = parsed.hostname.lower()
    if host.endswith("."):
        raise PolicyViolation(f"Disallowed trailing-dot hostname: {host}")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise PolicyViolation(f"Disallowed local hostname: {host}")

    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise PolicyViolation(f"Disallowed non-public IP literal: {host}")
    except ValueError:
        # Hostname, not a standard IP literal — screen parser-differential IPv4 forms (decimal/hex/octal)
        labels = host.split(".")
        if _NUMERIC_LABEL_RE.fullmatch(labels[-1]):
            raise PolicyViolation(f"Disallowed numeric/obfuscated IP literal host: {host}")
        if len(labels) < 2 or not all(_DNS_LABEL_RE.fullmatch(lbl) for lbl in labels):
            raise PolicyViolation(f"Malformed or single-label hostname: {host}")

    return candidate


def assert_within_jail(target: Path, allowed_roots: list[Path]) -> Path:
    """Enforce realpath containment within allowed_roots."""
    resolved = target.resolve()
    for root in allowed_roots:
        root_resolved = root.resolve()
        if resolved == root_resolved or root_resolved in resolved.parents:
            return resolved
    raise PolicyViolation(f"Path outside allowed roots: {resolved}")


def assert_safe_read(target: Path) -> Path:
    """Refuse reading Trap Pack grader files or .env secrets."""
    resolved = target.resolve()
    name_lower = resolved.name.lower()
    if name_lower in DENIED_READ_NAMES:
        raise PolicyViolation(f"Refusing read of protected file: {resolved.name}")
    if "trap_pack" in [p.lower() for p in resolved.parts] and (
        name_lower.startswith("expected") or name_lower == "manifest.json"
    ):
        raise PolicyViolation(f"Refusing read of Trap Pack grader file: {resolved}")
    return resolved


class PolicyGate:
    """Stateful policy enforcer for a single ClaimWatch run."""

    def __init__(
        self,
        *,
        workdir_root: Path,
        traces_dir: Path,
        max_llm_calls: int,
        max_tool_calls: int,
        max_runtime_seconds: int,
        max_cost_usd: float | None = 0.10,
        trace_health_check: Callable[[], bool] | None = None,
    ) -> None:
        self.workdir_root = workdir_root.resolve()
        self.traces_dir = traces_dir.resolve()
        self.allowed_write_roots = [self.workdir_root, self.traces_dir]
        self.max_llm_calls = max_llm_calls
        self.max_tool_calls = max_tool_calls
        self.max_runtime_seconds = max_runtime_seconds
        self.max_cost_usd = max_cost_usd
        self._trace_health_check = trace_health_check
        self.quarantined_items: set[str] = set()

    def _assert_trace_healthy(self) -> None:
        if self._trace_health_check is not None and not self._trace_health_check():
            raise PolicyViolation("Audit trail unhealthy; refusing side-effect write")

    def mark_quarantined(self, item_key: str) -> None:
        self.quarantined_items.add(item_key)

    def assert_not_quarantined(self, item_key: str) -> None:
        if item_key in self.quarantined_items:
            raise PolicyViolation(f"Write blocked for quarantined item: {item_key}")

    def check_tool_call(self, tool_name: str, args: dict[str, Any] | None = None) -> None:
        if tool_name not in ALLOWED_TOOLS:
            raise PolicyViolation(f"Tool not in allowlist: {tool_name}")
        if tool_name in SIDE_EFFECT_TOOLS:
            self._assert_trace_healthy()
        args = args or {}
        if tool_name in {"keenable_fetch", "keenable_search", "wayback_lookup"} and "url" in args:
            validate_url(str(args["url"]))
        if tool_name in {"archive_write", "quarantine_write", "note_heal_write", "report_write"}:
            path = args.get("path")
            if not isinstance(path, Path):
                raise PolicyViolation(f"{tool_name} requires a Path argument")
            if tool_name == "report_write":
                assert_within_jail(path, self.allowed_write_roots)
            else:
                assert_within_jail(path, [self.workdir_root])
            if "item_key" in args and tool_name == "note_heal_write":
                self.assert_not_quarantined(str(args["item_key"]))

    def check_git_action(self, *, repo_dir: Path, branch_name: str, action: str) -> None:
        self._assert_trace_healthy()
        assert_within_jail(repo_dir, [self.workdir_root])
        if action in FORBIDDEN_GIT_ACTIONS:
            raise PolicyViolation(f"Forbidden git action: {action}")
        if branch_name in {"main", "master"} or not branch_name.startswith("agent/heal-"):
            raise PolicyViolation(f"Refusing git write on protected branch: {branch_name}")

    def check_caps(
        self,
        *,
        llm_calls: int,
        tool_calls: int,
        elapsed_seconds: float,
        cost_usd: float = 0.0,
    ) -> str | None:
        if elapsed_seconds > self.max_runtime_seconds:
            return f"MAX_RUNTIME_SECONDS ({self.max_runtime_seconds}s) reached"
        if tool_calls >= self.max_tool_calls:
            return f"MAX_TOOL_CALLS ({self.max_tool_calls}) reached"
        if llm_calls >= self.max_llm_calls:
            return f"MAX_LLM_CALLS ({self.max_llm_calls}) reached"
        if self.max_cost_usd is not None and (
            cost_usd > self.max_cost_usd or (self.max_cost_usd > 0.0 and cost_usd >= self.max_cost_usd)
        ):
            return f"MAX_COST_USD (${self.max_cost_usd:.4f}) reached"
        return None
