"""Append-only JSONL audit trail and timeline replay formatter."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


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


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


class AuditLogger:
    """Writes structured JSONL events to traces/run-*.jsonl or traces/mock-*.jsonl."""

    def __init__(self, traces_dir: Path, *, mock_mode: bool, run_id: str) -> None:
        self.traces_dir = traces_dir
        self.mock_mode = mock_mode
        self.run_id = run_id
        prefix = "mock" if mock_mode else "run"
        self.trace_path = self.traces_dir / f"{prefix}-{run_id}.jsonl"
        self.traces_dir.mkdir(parents=True, exist_ok=True)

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
    ) -> AuditEvent:
        tier = provider_tier or ("mock" if self.mock_mode else "live")
        event = AuditEvent(
            timestamp=datetime.now(timezone.utc).isoformat(),
            step=step,
            input_hash=hash_text(input_text) if input_text else "",
            tool=tool,
            args=args or {},
            result_summary=result_summary[:300],
            decision=decision,
            reason=reason[:300],
            latency_ms=round(latency_ms, 2),
            provider_tier=tier,
            cost_usd=cost_usd,
        )
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")
        return event


def load_trace(trace_path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for raw in trace_path.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if raw:
            events.append(json.loads(raw))
    return events


def format_trace_timeline(trace_path: Path) -> str:
    events = load_trace(trace_path)
    mode_label = "MOCK (no hosted API cost)" if trace_path.name.startswith("mock-") else "LIVE / RUN"
    decisions = Counter(ev.get("decision", "") for ev in events)
    tiers = Counter(ev.get("provider_tier", "") for ev in events if ev.get("provider_tier"))
    lines = [
        f"Trace replay: {trace_path.name} ({len(events)} events) [{mode_label}]",
        f"Decisions: {dict(decisions)} | Tiers: {dict(tiers)} | Cost: $0.00",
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
