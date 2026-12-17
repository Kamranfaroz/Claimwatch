"""File-locked, hash-chained control log and atomic STOP.flag helpers.

Note: The local SHA-256 chain in control.jsonl is tamper-evident (cuts or edits
break verification), not tamper-proof against an attacker with full local write
access who recomputes the whole file.

Credits:
- Latched STOP.flag, file-locked control.jsonl, and explicit `resume` flow are
  inspired by Hearth's kill-switch design (reimplemented here using stdlib only).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

_CONTROL_GENESIS = hashlib.sha256(b"CLAIMWATCH-CONTROL-GENESIS").hexdigest()


@contextmanager
def _file_lock(lock_path: Path, *, timeout_seconds: float = 2.0) -> Iterator[None]:
    """Cross-platform stdlib advisory/mandatory file lock with short polling retry."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_seconds
    fh = lock_path.open("a+b")
    locked = False
    try:
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    fh.seek(0)
                    if fh.seek(0, os.SEEK_END) == 0:
                        fh.write(b" ")
                        fh.flush()
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for control lock: {lock_path}")
                time.sleep(0.02)
        yield
    finally:
        if locked:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def _compute_control_hash(prev_hash: str, body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(prev_hash.encode("ascii") + b"|" + canonical).hexdigest()


def _load_control_events(control_path: Path) -> list[dict[str, Any]]:
    if not control_path.is_file():
        return []
    events: list[dict[str, Any]] = []
    for raw in control_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        events.append(json.loads(line))
    return events


def append_control_event(
    control_path: Path,
    *,
    action: str,
    reason: str = "",
    actor: str = "system",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append a tamper-evident hash-chained event to control.jsonl under a file lock + fsync."""
    lock_path = control_path.parent / f"{control_path.name}.lock"
    with _file_lock(lock_path):
        prev_hash = _CONTROL_GENESIS
        if control_path.is_file():
            existing = _load_control_events(control_path)
            if existing:
                last = existing[-1]
                prev_hash = str(last.get("event_hash") or _CONTROL_GENESIS)

        body: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "actor": actor,
            "pid": os.getpid(),
            "reason": reason[:300],
            "details": details or {},
            "prev_hash": prev_hash,
        }
        event_hash = _compute_control_hash(prev_hash, body)
        record = {**body, "event_hash": event_hash}
        control_path.parent.mkdir(parents=True, exist_ok=True)
        with control_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return record


def verify_control_chain(control_path: Path) -> tuple[bool, str, list[dict[str, Any]]]:
    """Verify hash-chain integrity of control.jsonl (tamper-evident, not tamper-proof)."""
    if not control_path.is_file():
        return True, "EMPTY (no control events)", []
    try:
        events = _load_control_events(control_path)
    except Exception as exc:
        return False, f"CORRUPT JSON in control log: {exc}", []

    if not events:
        return True, "EMPTY (no control events)", []

    expected_prev = _CONTROL_GENESIS
    for idx, ev in enumerate(events, start=1):
        if ev.get("prev_hash") != expected_prev:
            return False, f"TAMPERED at event {idx}: parent hash mismatch", events
        body = {k: v for k, v in ev.items() if k != "event_hash"}
        recomputed = _compute_control_hash(expected_prev, body)
        if ev.get("event_hash") != recomputed:
            return False, f"TAMPERED at event {idx}: event hash mismatch", events
        expected_prev = recomputed
    return True, f"INTACT ({len(events)} events; tamper-evident, not tamper-proof)", events


def write_stop_flag_atomic(flag_path: Path, *, reason: str, source: str = "killswitch") -> None:
    """Atomically write STOP.flag (temp file + flush + fsync + os.replace)."""
    flag_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "latched": True,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "pid": os.getpid(),
        "source": source,
        "reason": reason[:300],
    }
    raw = json.dumps(payload, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".stop_flag_", suffix=".tmp", dir=str(flag_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, flag_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def read_stop_flag(flag_path: Path) -> dict[str, Any] | None:
    """Read STOP.flag whether written as JSON or legacy plain text."""
    if not flag_path.exists():
        return None
    try:
        raw = flag_path.read_text(encoding="utf-8", errors="replace").strip()
        if raw.startswith("{"):
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        return {"latched": True, "source": "legacy_text", "reason": raw[:300] or "STOP.flag present"}
    except Exception as exc:
        return {"latched": True, "source": "unreadable", "reason": str(exc)[:200]}


def clear_stop_flag_and_resume(
    flag_path: Path,
    control_path: Path,
    *,
    reason: str = "manual resume",
    actor: str = "cli",
) -> bool:
    """Remove STOP.flag under lock and record a RESUME event in control.jsonl."""
    lock_path = control_path.parent / f"{control_path.name}.lock"
    with _file_lock(lock_path):
        was_latched = flag_path.exists()
        if was_latched:
            flag_path.unlink(missing_ok=True)
    append_control_event(
        control_path,
        action="RESUME",
        reason=reason,
        actor=actor,
        details={"cleared_stop_flag": was_latched},
    )
    return was_latched


def get_workspace_status(project_root: Path) -> dict[str, Any]:
    """Inspect STOP.flag latch state, tamper-evident control chain, and listener PID (no secrets)."""
    root = project_root.resolve()
    flag_path = root / "STOP.flag"
    control_path = root / ".cache" / "control.jsonl"
    kill_server_path = root / ".cache" / "kill_server.json"

    flag_info = read_stop_flag(flag_path)
    chain_ok, chain_status, events = verify_control_chain(control_path)

    listener: dict[str, Any] | None = None
    if kill_server_path.is_file():
        try:
            raw = json.loads(kill_server_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                listener = {
                    "host": raw.get("host"),
                    "port": raw.get("port"),
                    "pid": raw.get("pid"),
                }
        except Exception:
            listener = None

    last_event = events[-1] if events else None
    return {
        "workspace": str(root),
        "latched": flag_info is not None,
        "stop_flag": flag_info,
        "control_chain_ok": chain_ok,
        "control_chain_status": chain_status,
        "control_event_count": len(events),
        "last_event": last_event,
        "listener": listener,
    }
