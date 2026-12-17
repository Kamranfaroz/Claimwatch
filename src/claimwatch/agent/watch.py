"""Vault watcher: polls Markdown (and optional sidecar) files for additions/changes or runs on an interval."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from claimwatch.agent.extract import scan_vault_inputs
from claimwatch.agent.loop import RunResult, run_once
from claimwatch.config import Config
from claimwatch.safety.killswitch import KillSwitch


@dataclass(frozen=True)
class WatchSummary:
    passes_completed: int
    results: list[RunResult]
    stopped_reason: str


def snapshot_vault_hashes(vault_path: Path, *, include_sidecars: bool = False) -> dict[str, str]:
    """Compute a deterministic hash map of all watched files in vault_path."""
    md_files, sidecars = scan_vault_inputs(vault_path, include_sidecars=include_sidecars)
    state: dict[str, str] = {}
    for path in [*md_files, *sidecars]:
        rel = path.relative_to(vault_path).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        state[rel] = digest
    return state


def watch_vault(
    vault_path: Path,
    config: Config,
    *,
    interval_seconds: int = 30,
    max_cycles: int | None = None,
    poll_step_seconds: float = 0.25,
    live_ui: bool = False,
    enable_http_kill: bool = True,
    include_sidecars: bool = False,
    on_cycle_start: Callable[[int], None] | None = None,
    on_cycle_end: Callable[[int, RunResult], None] | None = None,
) -> WatchSummary:
    """Watch vault_path for changes or interval ticks, running ClaimWatch passes unattended."""
    if not vault_path.is_dir():
        raise FileNotFoundError(f"Vault directory not found: {vault_path}")

    ks = KillSwitch(
        flag_path=config.project_root / "STOP.flag",
        control_log_path=config.cache_dir / "control.jsonl",
        enable_keypress=live_ui,
        enable_http=enable_http_kill,
        token_file_path=config.cache_dir / "kill_server.json",
    )
    results: list[RunResult] = []
    last_snapshot: dict[str, str] | None = None
    last_run_at = 0.0
    cycles = 0
    stopped_reason = "max_cycles reached"

    with ks.armed():
        while True:
            if ks.is_triggered():
                stopped_reason = f"KILL_SWITCH_TRIGGERED: {ks.reason}"
                break
            if max_cycles is not None and cycles >= max_cycles:
                stopped_reason = f"Completed {cycles} cycle(s)"
                break

            current_snapshot = snapshot_vault_hashes(vault_path, include_sidecars=include_sidecars)
            now = time.monotonic()
            changed = last_snapshot is None or current_snapshot != last_snapshot
            interval_due = (now - last_run_at) >= max(1, interval_seconds)

            if changed or interval_due:
                cycles += 1
                if on_cycle_start:
                    on_cycle_start(cycles)
                res = run_once(
                    vault_path,
                    config,
                    kill_switch=ks,
                    live_ui=live_ui,
                    enable_http_kill=False,  # Outer watch owns the KillSwitch
                    include_sidecars=include_sidecars,
                )
                results.append(res)
                last_snapshot = snapshot_vault_hashes(vault_path, include_sidecars=include_sidecars)
                last_run_at = time.monotonic()
                if on_cycle_end:
                    on_cycle_end(cycles, res)
                if res.halted_reason and "KILL_SWITCH_TRIGGERED" in res.halted_reason:
                    stopped_reason = res.halted_reason
                    break
                if max_cycles is not None and cycles >= max_cycles:
                    stopped_reason = f"Completed {cycles} cycle(s)"
                    break

            ks._event.wait(timeout=poll_step_seconds)

    return WatchSummary(passes_completed=cycles, results=results, stopped_reason=stopped_reason)
