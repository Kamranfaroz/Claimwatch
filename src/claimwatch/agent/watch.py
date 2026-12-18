"""Vault watcher: single-instance OS lock, quiet debounce, batching, failure backoff, and clean shutdown."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from claimwatch.agent.extract import is_ignored_watch_path, scan_vault_inputs
from claimwatch.agent.loop import RunResult, run_once
from claimwatch.config import Config
from claimwatch.safety.killswitch import KillSwitch, KillSwitchTriggered
from claimwatch.safety.watch_lock import WatchInstanceLock, default_watch_lock_path


@dataclass(frozen=True)
class WatchSummary:
    passes_completed: int
    results: list[RunResult]
    stopped_reason: str
    failures_recovered: int = 0
    recovered_stale_lock: bool = False


def snapshot_vault_hashes(vault_path: Path, *, include_sidecars: bool = False) -> dict[str, str]:
    """Compute a deterministic hash map of watched files, skipping dot-dirs and editor swap/temp/sync files."""
    md_files, sidecars = scan_vault_inputs(vault_path, include_sidecars=include_sidecars)
    state: dict[str, str] = {}
    for path in [*md_files, *sidecars]:
        rel_path = path.relative_to(vault_path)
        if is_ignored_watch_path(rel_path):
            continue
        rel = rel_path.as_posix()
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
        state[rel] = digest
    return state


def watch_vault(
    vault_path: Path,
    config: Config,
    *,
    interval_seconds: int = 30,
    max_cycles: int | None = None,
    poll_step_seconds: float = 0.25,
    debounce_seconds: float = 2.0,
    backoff_base_seconds: float = 1.0,
    max_backoff_seconds: float = 30.0,
    lock_path: Path | None = None,
    clock: Callable[[], float] | None = None,
    live_ui: bool = False,
    enable_http_kill: bool = True,
    include_sidecars: bool = False,
    frontmatter_keys: tuple[str, ...] = (),
    on_cycle_start: Callable[[int], None] | None = None,
    on_cycle_end: Callable[[int, RunResult], None] | None = None,
    run_once_fn: Callable[..., RunResult] | None = None,
) -> WatchSummary:
    """Watch vault_path for changes or interval ticks with single-instance lock, debounce, and failure backoff."""
    if not vault_path.is_dir():
        raise FileNotFoundError(f"Vault directory not found: {vault_path}")

    now_fn = clock or time.monotonic
    runner = run_once_fn or run_once
    resolved_lock = lock_path or default_watch_lock_path(config.cache_dir, vault_path)

    ks = KillSwitch(
        flag_path=config.project_root / "STOP.flag",
        control_log_path=config.cache_dir / "control.jsonl",
        enable_keypress=live_ui,
        enable_http=enable_http_kill,
        token_file_path=config.cache_dir / "kill_server.json",
    )
    results: list[RunResult] = []
    last_snapshot: dict[str, str] | None = None
    pending_snapshot: dict[str, str] | None = None
    pending_since: float | None = None
    last_run_at = 0.0
    cycles = 0
    consecutive_failures = 0
    failures_recovered = 0
    stopped_reason = "max_cycles reached"
    recovered_stale = False

    with WatchInstanceLock(resolved_lock, vault_path=vault_path) as instance_lock:
        recovered_stale = instance_lock.recovered_stale_lock
        with ks.armed():
            try:
                while True:
                    if ks.is_triggered():
                        stopped_reason = f"KILL_SWITCH_TRIGGERED: {ks.reason}"
                        break
                    if max_cycles is not None and cycles >= max_cycles:
                        stopped_reason = f"Completed {cycles} cycle(s)"
                        break

                    current_snapshot = snapshot_vault_hashes(vault_path, include_sidecars=include_sidecars)
                    now = now_fn()
                    startup_due = last_snapshot is None
                    change_ready = False

                    if not startup_due:
                        if current_snapshot != last_snapshot:
                            if pending_snapshot != current_snapshot:
                                pending_snapshot = current_snapshot
                                pending_since = now
                            if pending_since is not None and (now - pending_since) >= max(0.0, debounce_seconds):
                                change_ready = True
                        else:
                            pending_snapshot = None
                            pending_since = None

                    interval_due = (now - last_run_at) >= max(1, interval_seconds)

                    if startup_due or change_ready or interval_due:
                        cycles += 1
                        if on_cycle_start:
                            on_cycle_start(cycles)
                        try:
                            res = runner(
                                vault_path,
                                config,
                                kill_switch=ks,
                                live_ui=live_ui,
                                enable_http_kill=False,
                                include_sidecars=include_sidecars,
                                frontmatter_keys=frontmatter_keys,
                            )
                        except KillSwitchTriggered as exc:
                            stopped_reason = f"KILL_SWITCH_TRIGGERED: {exc}"
                            break
                        except Exception as exc:
                            consecutive_failures += 1
                            failures_recovered += 1
                            last_run_at = now_fn()
                            wait_s = min(
                                max(0.05, max_backoff_seconds),
                                max(0.05, backoff_base_seconds) * (2 ** (consecutive_failures - 1)),
                            )
                            if max_cycles is not None and cycles >= max_cycles:
                                stopped_reason = f"Stopped after failure on cycle {cycles}: {exc}"
                                break
                            ks._event.wait(timeout=wait_s)
                            continue

                        consecutive_failures = 0
                        results.append(res)
                        last_snapshot = snapshot_vault_hashes(vault_path, include_sidecars=include_sidecars)
                        pending_snapshot = None
                        pending_since = None
                        last_run_at = now_fn()
                        if on_cycle_end:
                            on_cycle_end(cycles, res)
                        if res.halted_reason and (
                            "KILL_SWITCH_TRIGGERED" in res.halted_reason or "SECRET_EXFIL_BLOCKED" in res.halted_reason
                        ):
                            stopped_reason = res.halted_reason
                            break
                        if max_cycles is not None and cycles >= max_cycles:
                            stopped_reason = f"Completed {cycles} cycle(s)"
                            break

                    ks._event.wait(timeout=poll_step_seconds)
            except KeyboardInterrupt:
                stopped_reason = "Interrupted cleanly (KeyboardInterrupt)"

    return WatchSummary(
        passes_completed=cycles,
        results=results,
        stopped_reason=stopped_reason,
        failures_recovered=failures_recovered,
        recovered_stale_lock=recovered_stale,
    )
