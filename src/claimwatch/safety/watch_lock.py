"""Cross-platform single-instance watch lockfile (msvcrt on Windows, fcntl on POSIX)."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any

from claimwatch.safety.errors import ClaimWatchError


def is_pid_alive(pid: int) -> bool:
    """Return True if a process with the given OS PID appears to be running (stdlib only)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        ERROR_ACCESS_DENIED = 5
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            err = kernel32.GetLastError()
            return err == ERROR_ACCESS_DENIED
        try:
            exit_code = wintypes.DWORD(0)
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            if not ok:
                return False
            return int(exit_code.value) == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def default_watch_lock_path(cache_dir: Path, vault_path: Path) -> Path:
    digest = hashlib.sha256(str(vault_path.resolve()).encode("utf-8", errors="replace")).hexdigest()[:12]
    return cache_dir / f"watch-{digest}.lock"


def _read_lock_metadata(lock_path: Path) -> dict[str, Any]:
    if not lock_path.is_file():
        return {}
    try:
        raw_bytes = lock_path.read_bytes()
    except OSError:
        return {}
    # Byte 0 may be a space placeholder for the Windows msvcrt lock byte; json.loads ignores leading whitespace.
    for candidate in (raw_bytes, raw_bytes[1:]):
        text = candidate.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, ValueError):
            continue
    return {}


def _try_os_lock(fh: IO[bytes]) -> None:
    if sys.platform == "win32":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release_os_lock(fh: IO[bytes]) -> None:
    if sys.platform == "win32":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class WatchInstanceLock:
    """Advisory single-instance file lock with PID metadata and stale-lock recovery."""

    def __init__(self, lock_path: Path, *, vault_path: Path | None = None) -> None:
        self.lock_path = lock_path
        self.vault_path = vault_path.resolve() if vault_path is not None else None
        self._fh: IO[bytes] | None = None
        self.recovered_stale_lock = False
        self.stale_pid: int | None = None

    def acquire(self) -> "WatchInstanceLock":
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        existing_meta = _read_lock_metadata(self.lock_path)
        prev_pid_raw = existing_meta.get("pid")
        prev_pid = int(prev_pid_raw) if isinstance(prev_pid_raw, int) else None

        fh = self.lock_path.open("a+b")
        locked = False
        try:
            try:
                _try_os_lock(fh)
                locked = True
            except OSError:
                # Re-check if the lock owner exited while releasing the handle.
                time.sleep(0.03)
                existing_meta = _read_lock_metadata(self.lock_path)
                prev_pid_raw = existing_meta.get("pid")
                prev_pid = int(prev_pid_raw) if isinstance(prev_pid_raw, int) else None
                try:
                    _try_os_lock(fh)
                    locked = True
                except OSError as exc:
                    owner = f"pid={prev_pid}" if prev_pid is not None else "unknown PID"
                    alive_note = (
                        "running"
                        if (prev_pid is not None and is_pid_alive(prev_pid))
                        else "holding lock handle"
                    )
                    raise ClaimWatchError(
                        "CW-3004",
                        f"Another claimwatch watch instance is already {alive_note} ({owner}) for lock {self.lock_path.name}.",
                    ) from exc

            if prev_pid is not None and prev_pid != os.getpid() and not is_pid_alive(prev_pid):
                self.recovered_stale_lock = True
                self.stale_pid = prev_pid

            payload = {
                "pid": os.getpid(),
                "vault": str(self.vault_path) if self.vault_path is not None else "",
                "started_at": datetime.now(timezone.utc).isoformat(),
            }
            encoded = b" " + json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n"
            # Preserve byte 0 lock position on Windows while rewriting metadata after byte 0.
            fh.seek(1)
            fh.truncate(1)
            fh.write(encoded[1:])
            fh.flush()
            self._fh = fh
            return self
        finally:
            if not locked:
                try:
                    fh.close()
                except OSError:
                    pass

    def release(self) -> None:
        if self._fh is not None:
            try:
                _release_os_lock(self._fh)
            except OSError:
                pass
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None
        try:
            self.lock_path.unlink(missing_ok=True)
        except OSError:
            pass

    def __enter__(self) -> "WatchInstanceLock":
        return self.acquire()

    def __exit__(self, *_exc: object) -> None:
        self.release()
