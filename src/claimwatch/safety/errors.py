"""Centralized CW-XXXX error catalog, secret/query scrubber, and scrubbed crash logs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

_QUERY_STRING_RE = re.compile(r"(https?://[^\s?#<>\"']+)\?([^\s#<>\"']+)")
_PARAM_SECRET_RE = re.compile(r"([?&](?:token|key|api_key|apikey|secret|password|auth)=)[^\s&#\"']+", re.IGNORECASE)
_KEY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"keen_[A-Za-z0-9_-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
)
_AUTH_HEADER_RE = re.compile(r"(?i)((?:authorization|x-api-key|x-goog-api-key|x-kill-token)\s*[:=]\s*['\"]?)(?:bearer\s+)?([^\s'\",}]+)")
_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}")


@dataclass(frozen=True)
class ErrorSpec:
    code: str
    title: str
    category: str
    hint: str


ERROR_CATALOG: tuple[ErrorSpec, ...] = (
    ErrorSpec(
        code="CW-1001",
        title="Invalid or incomplete configuration",
        category="config",
        hint="Check `.env` against `.env.example` or pass `--mock` for a key-free run.",
    ),
    ErrorSpec(
        code="CW-1002",
        title="Vault or input path not found",
        category="input",
        hint="Pass an existing folder to `--vault <path>` (for example `sample_vault`).",
    ),
    ErrorSpec(
        code="CW-1003",
        title="Trace or replay cassette not found",
        category="replay",
        hint="Pass a valid `traces/*.jsonl` file recorded with cassette snapshots enabled.",
    ),
    ErrorSpec(
        code="CW-2001",
        title="Policy gate violation",
        category="safety",
        hint="Check that all target paths stay inside the active workdir/traces jail and heal branches.",
    ),
    ErrorSpec(
        code="CW-2002",
        title="Disallowed or unsafe URL rejected",
        category="safety",
        hint="Use public `https://` or `http://` URLs; private IPs, localhost, credentials, and non-HTTP schemes are blocked.",
    ),
    ErrorSpec(
        code="CW-2003",
        title="Hostile or obfuscated content quarantined",
        category="safety",
        hint="Inspect the quarantined copy inside the isolated workdir before trusting the source.",
    ),
    ErrorSpec(
        code="CW-2004",
        title="Secret-to-host binding violation",
        category="safety",
        hint="Registered API keys may travel only in auth headers to their bound API host.",
    ),
    ErrorSpec(
        code="CW-3001",
        title="Workspace halted by STOP.flag latch",
        category="control",
        hint="Run `claimwatch status` to inspect the latch reason, then `claimwatch resume` once safe.",
    ),
    ErrorSpec(
        code="CW-3002",
        title="Kill switch triggered mid-run",
        category="control",
        hint="Inspect `traces/` and `.cache/control.jsonl`, then clear the latch with `claimwatch resume`.",
    ),
    ErrorSpec(
        code="CW-3003",
        title="Runtime safety tripwire tripped",
        category="control",
        hint="Check repeated uncached calls or consecutive errors in traces; reset latch via `claimwatch resume`.",
    ),
    ErrorSpec(
        code="CW-3004",
        title="Another watch instance holds the workspace lock",
        category="control",
        hint="Stop the running `claimwatch watch` process first or wait for it to exit cleanly.",
    ),
    ErrorSpec(
        code="CW-4001",
        title="LLM call or cost budget exceeded",
        category="budget",
        hint="Increase `MAX_LLM_CALLS` or `MAX_COST_USD` in `.env`, or run with `--mock`.",
    ),
    ErrorSpec(
        code="CW-5001",
        title="Deterministic replay mismatch",
        category="replay",
        hint="Verify the cassette matches the trace run and no recorded outcome step diverged.",
    ),
    ErrorSpec(
        code="CW-5002",
        title="Audit or control ledger integrity error",
        category="audit",
        hint="Verify filesystem permissions and check `traces/*.jsonl` and `.cache/control.jsonl` chains.",
    ),
    ErrorSpec(
        code="CW-6001",
        title="External provider authentication, quota, or availability error",
        category="provider",
        hint="Verify provider keys/credits or pass `--mock` to test offline.",
    ),
    ErrorSpec(
        code="CW-7001",
        title="Run manifest not found for apply or undo",
        category="apply",
        hint="Verify the run ID exists under `CLAIMWATCH_HOME/runs/` before running `claimwatch apply`.",
    ),
    ErrorSpec(
        code="CW-7002",
        title="Unsafe symlink or out-of-vault target refused during apply",
        category="apply",
        hint="Remove symlinks or paths outside the manifest's vault root; `apply` only touches real files listed in the run manifest.",
    ),
    ErrorSpec(
        code="CW-7003",
        title="Invalid or non-HEALED citation selection for apply",
        category="apply",
        hint="Only `HEALED` citation IDs from the run manifest may be passed to `--only`; `NEEDS_REVIEW`, `CONFLICT`, `QUARANTINED`, and `ERROR` items are never applied.",
    ),
    ErrorSpec(
        code="CW-7004",
        title="Vault file modified since run (drift detected)",
        category="apply",
        hint="Re-run `claimwatch run` on the updated vault before applying changes.",
    ),
    ErrorSpec(
        code="CW-7005",
        title="No backup found to undo run apply",
        category="apply",
        hint="Only runs where `claimwatch apply --yes` wrote backups under `CLAIMWATCH_HOME/backups/` can be undone.",
    ),
    ErrorSpec(
        code="CW-8001",
        title="Run state not found for --continue",
        category="resume",
        hint="Verify `run_state.json` exists for that run ID inside `workdir/` or `CLAIMWATCH_HOME/runs/`.",
    ),
    ErrorSpec(
        code="CW-8002",
        title="Run already completed; nothing pending to continue",
        category="resume",
        hint="Start a new `claimwatch run` pass instead of passing `--continue` on a finished run.",
    ),
    ErrorSpec(
        code="CW-8003",
        title="Configuration, prompt, or firewall version changed since interrupted run",
        category="resume",
        hint="Start a fresh `claimwatch run` instead of `--continue` so verdicts stay consistent.",
    ),
    ErrorSpec(
        code="CW-8004",
        title="Pending vault file missing or modified since interrupted run",
        category="resume",
        hint="Start a fresh `claimwatch run` on the updated vault rather than continuing a stale run.",
    ),
    ErrorSpec(
        code="CW-8005",
        title="Interrupted run workdir or heal branch unavailable",
        category="resume",
        hint="Check that `workdir/<run_id>/vault` and its `agent/heal-<run_id>` branch are intact, or start a new run.",
    ),
    ErrorSpec(
        code="CW-9000",
        title="Unexpected internal error",
        category="internal",
        hint="Check the scrubbed crash log written under `traces/` or re-run with `--debug`.",
    ),
)

_CATALOG_BY_CODE: dict[str, ErrorSpec] = {spec.code: spec for spec in ERROR_CATALOG}


class ClaimWatchError(Exception):
    """Structured CLI error backed by a documented CW-XXXX code."""

    def __init__(self, code: str, message: str, *, hint: str = "") -> None:
        self.code = code if code in _CATALOG_BY_CODE else "CW-9000"
        spec = _CATALOG_BY_CODE[self.code]
        self.message = message
        self.hint = hint or spec.hint
        super().__init__(f"[{self.code}] {message}")


def get_error_spec(code: str) -> ErrorSpec:
    return _CATALOG_BY_CODE.get(code, _CATALOG_BY_CODE["CW-9000"])


def scrub_secrets_and_queries(text: str, *, extra_secrets: Sequence[str] = ()) -> str:
    """Scrub API keys, bearer/kill tokens, and URL query strings before printing or logging."""
    cleaned = text or ""
    for secret in extra_secrets:
        s = (secret or "").strip()
        if len(s) >= 6:
            cleaned = cleaned.replace(s, "[REDACTED_SECRET]")
    cleaned = _QUERY_STRING_RE.sub(r"\1?<redacted-query>", cleaned)
    cleaned = _PARAM_SECRET_RE.sub(r"\1[REDACTED]", cleaned)
    for pat in _KEY_PATTERNS:
        cleaned = pat.sub("[REDACTED_KEY]", cleaned)
    cleaned = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _BEARER_RE.sub(r"\1[REDACTED_TOKEN]", cleaned)
    return cleaned


def write_scrubbed_crash_log(
    traces_dir: Path,
    *,
    code: str,
    exc: BaseException,
    traceback_text: str,
    extra_secrets: Sequence[str] = (),
) -> Path:
    """Persist a secret- and query-scrubbed crash log under traces/."""
    traces_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    crash_path = traces_dir / f"crash-{ts}.log"
    scrubbed_msg = scrub_secrets_and_queries(str(exc), extra_secrets=extra_secrets)
    scrubbed_tb = scrub_secrets_and_queries(traceback_text, extra_secrets=extra_secrets)
    body = "\n".join(
        [
            f"timestamp={datetime.now(timezone.utc).isoformat()}",
            f"code={code}",
            f"exception_type={type(exc).__name__}",
            f"message={scrubbed_msg}",
            "",
            scrubbed_tb.rstrip(),
            "",
        ]
    )
    crash_path.write_text(body, encoding="utf-8")
    return crash_path


def render_errors_markdown() -> str:
    """Render docs/errors.md deterministically from ERROR_CATALOG."""
    lines = [
        "# ClaimWatch Error Codes",
        "",
        "Every error code below maps directly to `src/claimwatch/safety/errors.py`. Regenerate this file instead of editing it by hand.",
        "",
        "| Code | Category | Title | What to do |",
        "|---|---|---|---|",
    ]
    for spec in ERROR_CATALOG:
        lines.append(f"| `{spec.code}` | {spec.category} | {spec.title} | {spec.hint} |")
    lines.append("")
    return "\n".join(lines)


def generate_errors_doc(out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_errors_markdown(), encoding="utf-8")
    return out_path
