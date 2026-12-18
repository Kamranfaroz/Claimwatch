"""Runtime safety tripwires: uncached call caps, no-progress detection, and secret-to-host binding.

Credits:
- Runaway loop / uncached call and secret-binding tripwire design inspired by Hearth
  (reimplemented cleanly here in pure stdlib).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Callable, Sequence
from urllib.parse import urlparse

import httpx

from claimwatch.safety.policy import PolicyViolation

_ALLOWED_AUTH_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "x-api-key",
        "x-goog-api-key",
    }
)


class SecretExfilError(PolicyViolation):
    """Raised immediately when a bound secret is leaked into a URL, body, wrong host, or response."""


class SecretHostBindingGuard:
    """Enforces that each secret may travel only in an auth header to its bound host(s)."""

    def __init__(self, bindings: Sequence[tuple[str, str, set[str]]] | None = None) -> None:
        self._bindings: list[tuple[str, str, set[str]]] = []
        for label, secret, hosts in bindings or []:
            cleaned = (secret or "").strip()
            if len(cleaned) < 8:
                continue
            norm_hosts = {h.strip().lower() for h in hosts if h and h.strip()}
            self._bindings.append((label, cleaned, norm_hosts))

    @property
    def is_active(self) -> bool:
        return bool(self._bindings)

    def check_outbound_request(
        self,
        url: str,
        *,
        body: str = "",
        headers: dict[str, str] | None = None,
    ) -> tuple[bool, str]:
        if not self._bindings:
            return True, ""
        parsed = urlparse(url)
        host = (parsed.hostname or "").strip().lower()

        for label, secret, allowed_hosts in self._bindings:
            if secret in url:
                return False, f"Blocked secret '{label}' inside outbound URL/query to '{host or 'unknown'}'"
            if body and secret in body:
                return False, f"Blocked secret '{label}' inside outbound request body to '{host or 'unknown'}'"

            for h_name, h_val in (headers or {}).items():
                if secret not in str(h_val):
                    continue
                is_auth_hdr = h_name.strip().lower() in _ALLOWED_AUTH_HEADERS
                if is_auth_hdr and host in allowed_hosts:
                    continue
                return (
                    False,
                    f"Blocked secret '{label}' in header '{h_name}' to unauthorized host '{host or 'unknown'}'",
                )
        return True, ""

    def check_response_body(self, url: str, body: str) -> tuple[bool, str]:
        if not self._bindings or not body:
            return True, ""
        host = (urlparse(url).hostname or "").strip().lower()
        for label, secret, _allowed in self._bindings:
            if secret in body:
                return False, f"Blocked response reflection of secret '{label}' from '{host or 'unknown'}'"
        return True, ""

    def attach_to_httpx(self, client: httpx.Client, *, on_violation: Callable[[str], None] | None = None) -> None:
        """Install request/response httpx event hooks when secrets are configured."""
        if not self._bindings:
            return
        if getattr(client, "_claimwatch_secret_guard_attached", False):
            return

        def _on_request(request: httpx.Request) -> None:
            raw_body = ""
            try:
                content = request.content
                if content:
                    raw_body = content.decode("utf-8", errors="replace")
            except Exception:
                raw_body = ""
            hdrs = {str(k): str(v) for k, v in request.headers.items()}
            ok, reason = self.check_outbound_request(str(request.url), body=raw_body, headers=hdrs)
            if not ok:
                if on_violation is not None:
                    on_violation(reason)
                raise SecretExfilError(reason)

        def _on_response(response: httpx.Response) -> None:
            try:
                response.read()
                text = response.text
            except Exception:
                return
            ok, reason = self.check_response_body(str(response.request.url), text)
            if not ok:
                if on_violation is not None:
                    on_violation(reason)
                raise SecretExfilError(reason)

        client.event_hooks["request"].append(_on_request)
        client.event_hooks["response"].append(_on_response)
        setattr(client, "_claimwatch_secret_guard_attached", True)


class TripwireMonitor:
    """Monitors per-item uncached network volume and consecutive no-progress streaks."""

    def __init__(
        self,
        *,
        max_uncached_calls_per_item: int = 10,
        max_consecutive_no_progress: int = 5,
    ) -> None:
        self.max_uncached_calls_per_item = max_uncached_calls_per_item
        self.max_consecutive_no_progress = max_consecutive_no_progress
        self._uncached_per_item: dict[str, int] = defaultdict(int)
        self._no_progress_streak: int = 0
        self._last_failure_sig: str = ""
        self.triggered_reason: str = ""

    def record_network_call(self, item_key: str, *, cached: bool) -> str | None:
        if cached:
            return None
        self._uncached_per_item[item_key] += 1
        count = self._uncached_per_item[item_key]
        if count > self.max_uncached_calls_per_item:
            reason = (
                f"Tripwire: exceeded max uncached calls per item "
                f"({count} > {self.max_uncached_calls_per_item}) for {item_key}"
            )
            self.triggered_reason = reason
            return reason
        return None

    def record_item_outcome(self, item_key: str, *, status: str, error_sig: str = "") -> str | None:
        if status in {"VALID", "HEALED", "CONFLICT", "QUARANTINED"}:
            self._no_progress_streak = 0
            self._last_failure_sig = ""
            return None

        clean_sig = (error_sig or "").strip()[:120]
        if status == "ERROR":
            self._no_progress_streak += 1
            self._last_failure_sig = clean_sig or "ERROR"
        elif clean_sig and clean_sig == self._last_failure_sig:
            self._no_progress_streak += 1
        elif clean_sig:
            self._no_progress_streak = 1
            self._last_failure_sig = clean_sig
        else:
            self._no_progress_streak = 0
            self._last_failure_sig = ""

        if self._no_progress_streak >= self.max_consecutive_no_progress:
            reason = (
                f"Tripwire: {self._no_progress_streak} consecutive no-progress outcomes "
                f"(last={self._last_failure_sig or status}, item={item_key})"
            )
            self.triggered_reason = reason
            return reason
        return None


def build_secret_guard(
    *,
    gemini_api_key: str = "",
    keenable_api_key: str = "",
    llm_api_key: str = "",
    llm_base_url: str = "",
    keenable_base_url: str = "https://api.keenable.ai/v1",
) -> SecretHostBindingGuard:
    """Build host-bound secret rules from configured keys at client construction time."""
    bindings: list[tuple[str, str, set[str]]] = []
    if gemini_api_key.strip():
        bindings.append(("GEMINI_API_KEY", gemini_api_key.strip(), {"generativelanguage.googleapis.com"}))
    if keenable_api_key.strip():
        k_host = (urlparse(keenable_base_url).hostname or "api.keenable.ai").lower()
        bindings.append(("KEENABLE_API_KEY", keenable_api_key.strip(), {k_host}))
    if llm_api_key.strip():
        l_host = (urlparse(llm_base_url).hostname or "").lower()
        bindings.append(("LLM_API_KEY", llm_api_key.strip(), {l_host} if l_host else set()))
    return SecretHostBindingGuard(bindings)
