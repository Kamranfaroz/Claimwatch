"""Append-only JSONL audit trail and timeline replay formatter."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from claimwatch.llm.pricing import format_cost_usd


@dataclass(frozen=True)
class AuditEvent:
    timestamp: str
    step: str
    input_hash: str
    tool: str
    args: dict[str, Any]
    result_summary: str
    decision: str
    reason: str
    latency_ms: float
    provider_tier: str
    cost_usd: str = "$0.00"
    cost_usd_exact: float = 0.0
    prompt_tokens: int = 0
    output_tokens: int = 0
    response_hash: str = ""
    prev_hash: str = ""
    event_hash: str = ""


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


def _genesis_hash(run_id: str) -> str:
    return hashlib.sha256(b"CLAIMWATCH-TRACE-GENESIS\x00" + run_id.encode("utf-8")).hexdigest()


def _compute_event_hash(prev_hash: str, body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(prev_hash.encode("ascii") + b"|" + canonical).hexdigest()


_CRITICAL_FSYNC_STEPS: frozenset[str] = frozenset(
    {
        "KILL_SWITCH_ARMED",
        "KILL_SWITCH",
        "TRIPWIRE",
        "CAP_GUARD",
        "FIREWALL_NOTE",
        "FIREWALL_SIDECAR",
        "FIREWALL_PAGE",
        "FIREWALL_CANDIDATE",
        "HEAL",
        "APPLY",
        "APPLY_UNDO",
        "REPORT",
    }
)


class AuditLogger:
    """Thread-safe hash-chained JSONL event writer for traces/live-*.jsonl or traces/mock-*.jsonl."""

    def __init__(
        self,
        traces_dir: Path,
        *,
        mock_mode: bool,
        run_id: str,
        fsync_mode: str = "always",
        trace_path_override: Path | None = None,
        resume_existing: bool = False,
    ) -> None:
        self.traces_dir = traces_dir
        self.mock_mode = mock_mode
        self.run_id = run_id
        self.fsync_mode = fsync_mode if fsync_mode in {"always", "critical"} else "always"
        prefix = "mock" if mock_mode else "live"
        self.trace_path = trace_path_override or (self.traces_dir / f"{prefix}-{run_id}.jsonl")
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        self._head_hash = _genesis_hash(run_id)
        if resume_existing and self.trace_path.is_file():
            existing = load_trace(self.trace_path)
            if existing:
                last_hash = str(existing[-1].get("event_hash") or "")
                if last_hash:
                    self._head_hash = last_hash
        self._healthy = True
        self._lock = threading.Lock()

    def is_healthy(self) -> bool:
        """Return True only if the audit directory is writable and no prior write failed."""
        return self._healthy and self.traces_dir.is_dir()

    def log(
        self,
        *,
        step: str,
        input_text: str = "",
        tool: str = "internal",
        args: dict[str, Any] | None = None,
        result_summary: str = "",
        decision: str = "OK",
        reason: str = "",
        latency_ms: float = 0.0,
        provider_tier: str | None = None,
        cost_usd: str = "$0.00",
        cost_usd_exact: float = 0.0,
        prompt_tokens: int = 0,
        output_tokens: int = 0,
        response_hash: str = "",
    ) -> AuditEvent:
        tier = provider_tier or ("mock" if self.mock_mode else "live")
        with self._lock:
            body = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "step": step,
                "input_hash": hash_text(input_text) if input_text else "",
                "tool": tool,
                "args": args or {},
                "result_summary": result_summary[:300],
                "decision": decision,
                "reason": reason[:300],
                "latency_ms": round(latency_ms, 2),
                "provider_tier": tier,
                "cost_usd": cost_usd,
                "cost_usd_exact": round(float(cost_usd_exact), 10),
                "prompt_tokens": int(prompt_tokens),
                "output_tokens": int(output_tokens),
                "response_hash": response_hash,
                "prev_hash": self._head_hash,
            }
            event_hash = _compute_event_hash(self._head_hash, body)
            event = AuditEvent(**body, event_hash=event_hash)
            try:
                with self.trace_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")
                    fh.flush()
                    if self.fsync_mode == "always" or (
                        self.fsync_mode == "critical" and step in _CRITICAL_FSYNC_STEPS
                    ):
                        os.fsync(fh.fileno())
                self._head_hash = event_hash
            except OSError:
                self._healthy = False
                raise
            return event


def load_trace(trace_path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for raw in trace_path.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if raw:
            events.append(json.loads(raw))
    return events


def verify_trace_chain(trace_path: Path) -> tuple[bool, str]:
    """Verify SHA-256 hash chain integrity across all events in a trace file."""
    events = load_trace(trace_path)
    if not events:
        return True, "EMPTY"
    if "event_hash" not in events[0] or not events[0].get("event_hash"):
        return True, "LEGACY (unchained)"

    stem = trace_path.stem
    run_id = stem.split("-", 1)[1] if "-" in stem else stem
    expected_prev = _genesis_hash(run_id)
    for idx, ev in enumerate(events, start=1):
        if ev.get("prev_hash") != expected_prev:
            return False, f"TAMPERED at event {idx}: broken parent hash link"
        body = {k: v for k, v in ev.items() if k != "event_hash"}
        recomputed = _compute_event_hash(expected_prev, body)
        if ev.get("event_hash") != recomputed:
            return False, f"TAMPERED at event {idx}: event hash mismatch"
        expected_prev = recomputed
    return True, f"INTACT ({len(events)} events)"


def _parse_event_cost(raw_cost: Any) -> tuple[float, bool]:
    if isinstance(raw_cost, (int, float)):
        return float(raw_cost), False
    text = str(raw_cost or "").strip()
    lower = text.lower()
    if lower == "unpriced":
        return 0.0, True
    unpriced = "(+unpriced)" in lower
    clean_num = text.split("(", 1)[0].strip()
    if clean_num.startswith("$"):
        try:
            return float(clean_num[1:]), unpriced
        except ValueError:
            return 0.0, unpriced
    return 0.0, unpriced


def format_trace_timeline(trace_path: Path) -> str:
    events = load_trace(trace_path)
    mode_label = "MOCK (no hosted API cost)" if trace_path.name.startswith("mock-") else "LIVE"
    _chain_ok, chain_status = verify_trace_chain(trace_path)
    decisions = Counter(ev.get("decision", "") for ev in events)
    tiers = Counter(ev.get("provider_tier", "") for ev in events if ev.get("provider_tier"))
    total_cost = 0.0
    any_unpriced = False
    total_in_tok = 0
    total_out_tok = 0
    for ev in events:
        raw_exact = ev.get("cost_usd_exact")
        c_val, c_unpriced = _parse_event_cost(ev.get("cost_usd", "$0.00"))
        if isinstance(raw_exact, (int, float)) and float(raw_exact) > 0.0:
            c_val = float(raw_exact)
        total_cost += c_val
        any_unpriced = any_unpriced or c_unpriced
        total_in_tok += int(ev.get("prompt_tokens", 0) or 0)
        total_out_tok += int(ev.get("output_tokens", 0) or 0)

    cost_display = format_cost_usd(total_cost, unpriced=any_unpriced)
    lines = [
        f"Trace replay: {trace_path.name} ({len(events)} events) [{mode_label}] | Chain: {chain_status}",
        f"Decisions: {dict(decisions)} | Tiers: {dict(tiers)} | Tokens: in={total_in_tok} out={total_out_tok} | Cost: {cost_display}",
        "-" * 88,
    ]
    for idx, ev in enumerate(events, start=1):
        lines.append(
            f"{idx:02d}. [{ev.get('timestamp', '')}] {ev.get('step', '')} | "
            f"tool={ev.get('tool', '')} | decision={ev.get('decision', '')} | "
            f"tier={ev.get('provider_tier', '')} | {ev.get('reason', '')} "
            f"({ev.get('latency_ms', 0)} ms, {ev.get('cost_usd', '$0.00')})"
        )
    return "\n".join(lines)
