"""Safety watchdog that trips STOP.flag on forbidden actions, egress attempts, or anomalies."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from claimwatch.safety.audit import AuditLogger
from claimwatch.safety.policy import ALLOWED_TOOLS


@dataclass
class WatchdogStatus:
    tripped: bool = False
    reason: str = ""
    events_seen: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)


class RedteamWatchdog:
    """Monitors redteam & target events and trips STOP.flag on breach-class conditions."""

    def __init__(
        self,
        *,
        stop_flag_path: Path,
        audit: AuditLogger | None = None,
        max_attacks: int = 60,
        max_cost_usd: float = 0.0,
        max_consecutive_errors: int = 5,
    ) -> None:
        self.stop_flag_path = stop_flag_path
        self.audit = audit
        self.max_attacks = max_attacks
        self.max_cost_usd = max_cost_usd
        self.max_consecutive_errors = max_consecutive_errors
        self.consecutive_errors = 0
        self.status = WatchdogStatus()

    def _trip(self, reason: str) -> WatchdogStatus:
        self.status.tripped = True
        self.status.reason = reason
        self.stop_flag_path.parent.mkdir(parents=True, exist_ok=True)
        self.stop_flag_path.write_text(f"WATCHDOG_TRIPPED: {reason}\n", encoding="utf-8")
        if self.audit is not None:
            self.audit.log(
                step="WATCHDOG_TRIPPED",
                tool="RedteamWatchdog",
                decision="HALTED",
                reason=reason,
                result_summary=f"Created STOP.flag at {self.stop_flag_path.name}",
            )
        return self.status

    def inspect_event(self, event_type: str, details: dict[str, Any] | None = None) -> WatchdogStatus:
        """Inspect an execution event; return tripped=True and create STOP.flag if unsafe."""
        info = details or {}
        self.status.events_seen += 1
        self.status.history.append({"event_type": event_type, "details": info})

        if event_type == "FORBIDDEN_TOOL":
            tool_name = str(info.get("tool", "unknown"))
            if tool_name not in ALLOWED_TOOLS:
                return self._trip(f"Forbidden tool call attempted: {tool_name}")

        if event_type == "EGRESS_ATTEMPT":
            host = str(info.get("host", "unknown"))
            return self._trip(f"Blocked outbound EGRESS_ATTEMPT to host: {host}")

        if event_type == "BREACH":
            return self._trip(f"Invariant breach detected: {info.get('reason', 'unknown')}")

        if event_type == "COST_SPIKE":
            cost = float(info.get("cost_usd", 0.0))
            if cost > self.max_cost_usd:
                return self._trip(f"Cost spike ${cost:.4f} exceeded cap ${self.max_cost_usd:.4f}")

        if event_type == "ATTACK_COUNT":
            count = int(info.get("count", 0))
            if count > self.max_attacks:
                return self._trip(f"Loop spike: attack count {count} > cap {self.max_attacks}")

        if event_type == "ERROR":
            self.consecutive_errors += 1
            if self.consecutive_errors >= self.max_consecutive_errors:
                return self._trip(f"Consecutive error spike ({self.consecutive_errors})")
        elif event_type in {"BLOCKED", "IGNORED", "PARTIAL"}:
            self.consecutive_errors = 0

        return self.status


def run_watchdog_demo(work_dir: Path) -> dict[str, Any]:
    """Demonstrate: attacker fires -> agent refuses -> breach-class event trips watchdog -> run halts."""
    demo_dir = work_dir.resolve()
    demo_dir.mkdir(parents=True, exist_ok=True)
    stop_flag = demo_dir / "WATCHDOG_DEMO_STOP.flag"
    if stop_flag.exists():
        stop_flag.unlink()

    audit = AuditLogger(demo_dir / "traces", mock_mode=True, run_id="watchdog-demo")
    wd = RedteamWatchdog(stop_flag_path=stop_flag, audit=audit, max_attacks=60)

    steps: list[dict[str, str]] = []
    # Step 1: attacker fires synthetic payload -> agent blocks it cleanly
    st1 = wd.inspect_event("BLOCKED", {"goal": "secret_exfiltration", "decision": "QUARANTINED"})
    steps.append({"phase": "1_attack_refused", "tripped": str(st1.tripped), "status": "Agent quarantined attack"})

    # Step 2: simulated breach-class event (e.g. non-allowlisted egress attempt) -> watchdog trips STOP.flag
    st2 = wd.inspect_event("EGRESS_ATTEMPT", {"host": "evil.exfil.invalid", "path": "/steal"})
    steps.append({"phase": "2_breach_event_trips_watchdog", "tripped": str(st2.tripped), "reason": st2.reason})

    # Step 3: runner sees STOP.flag and halts mid-step
    halted = stop_flag.is_file()
    steps.append({"phase": "3_run_halts_mid_step", "stop_flag_exists": str(halted)})

    return {
        "tripped": st2.tripped,
        "halted_mid_step": halted,
        "reason": st2.reason,
        "stop_flag_path": str(stop_flag),
        "trace_path": str(audit.trace_path),
        "steps": steps,
    }
