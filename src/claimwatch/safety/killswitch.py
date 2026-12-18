"""Three-channel kill switch: keypress (q/k), STOP.flag, and token-authenticated local HTTP POST /kill."""

from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar
from urllib.parse import parse_qs, urlparse

import httpx

from claimwatch.safety.control_log import append_control_event, write_stop_flag_atomic

T = TypeVar("T")


class KillSwitchTriggered(BaseException):
    """Raised when the kill switch cancels a pending operation mid-flight (uncatchable by except Exception)."""


class KillSwitch:
    """Thread-safe kill switch with keypress, atomic STOP.flag, control.jsonl, and HTTP POST /kill."""

    def __init__(
        self,
        *,
        flag_path: Path | None = None,
        control_log_path: Path | None = None,
        http_host: str = "127.0.0.1",
        http_port: int = 8765,
        enable_keypress: bool = True,
        enable_http: bool = True,
        token: str | None = None,
        token_file_path: Path | None = None,
    ) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self.reason: str = ""
        self.flag_path = flag_path
        self.control_log_path = control_log_path
        self.http_host = http_host
        self.http_port = http_port
        self.enable_keypress = enable_keypress
        self.enable_http = enable_http
        self.token = token or secrets.token_urlsafe(12)
        self.token_file_path = token_file_path
        self.actual_port: int | None = None

        self._closables: list[Callable[[], None]] = []
        self._stop_listeners = threading.Event()
        self._threads: list[threading.Thread] = []
        self._server: ThreadingHTTPServer | None = None

    @property
    def kill_url(self) -> str:
        port = self.actual_port or self.http_port
        return f"http://{self.http_host}:{port}/kill"

    @property
    def redacted_hint(self) -> str:
        """Human/audit-safe kill hint that never leaks the raw kill token."""
        hint = "q/k | STOP.flag"
        if self.actual_port:
            hint += f" | claimwatch kill (POST {self.kill_url}, header X-Kill-Token)"
        return hint

    def register_closable(self, close_fn: Callable[[], None]) -> None:
        with self._lock:
            if close_fn not in self._closables:
                self._closables.append(close_fn)

    def unregister_closable(self, close_fn: Callable[[], None]) -> None:
        with self._lock:
            if close_fn in self._closables:
                self._closables.remove(close_fn)

    def sleep(self, seconds: float) -> None:
        """Interruptible sleep that aborts immediately when the kill switch fires."""
        if self.is_triggered():
            raise KillSwitchTriggered(self.reason)
        if seconds > 0:
            self._event.wait(timeout=seconds)
        if self.is_triggered():
            raise KillSwitchTriggered(self.reason)

    def trigger(self, reason: str = "manual", *, source: str = "killswitch", latch: bool = True) -> None:
        closables: list[Callable[[], None]] = []
        should_record = False
        with self._lock:
            if not self._event.is_set():
                self.reason = reason
                self._event.set()
                should_record = True
            closables = list(self._closables)
        # Close active HTTP/LLM transports outside the lock so blocked socket reads abort at once.
        for close_fn in closables:
            try:
                close_fn()
            except (httpx.HTTPError, OSError, RuntimeError):
                pass
        if should_record:
            if latch and self.flag_path is not None and not self.flag_path.exists():
                try:
                    write_stop_flag_atomic(self.flag_path, reason=reason, source=source)
                except OSError:
                    pass
            if self.control_log_path is not None:
                try:
                    append_control_event(
                        self.control_log_path,
                        action="KILL",
                        reason=reason,
                        actor=source,
                        details={"latched": bool(latch and self.flag_path is not None)},
                    )
                except (OSError, ValueError):
                    pass

    def is_triggered(self) -> bool:
        if not self._event.is_set() and self.flag_path is not None and self.flag_path.exists():
            self.trigger(f"STOP.flag detected ({self.flag_path})", source="stop_flag", latch=False)
        return self._event.is_set()

    def start(self) -> None:
        if self.flag_path is not None and self.flag_path.exists():
            self.trigger(f"STOP.flag detected ({self.flag_path})", source="stop_flag", latch=False)

        if self.flag_path is not None:
            t_flag = threading.Thread(target=self._watch_flag, daemon=True, name="cw-kill-flag")
            t_flag.start()
            self._threads.append(t_flag)

        if self.enable_keypress:
            t_key = threading.Thread(target=self._watch_keypress, daemon=True, name="cw-kill-key")
            t_key.start()
            self._threads.append(t_key)

        if self.enable_http:
            self._start_http_server()
            self._write_token_file()

    def _write_token_file(self) -> None:
        if self.token_file_path is None or not self.actual_port:
            return
        try:
            self.token_file_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "host": self.http_host,
                "port": self.actual_port,
                "token": self.token,
                "pid": os.getpid(),
            }
            self.token_file_path.write_text(json.dumps(payload), encoding="utf-8")
            if os.name == "posix":
                os.chmod(self.token_file_path, 0o600)
        except OSError:
            pass

    def _cleanup_token_file(self) -> None:
        if self.token_file_path is None or not self.token_file_path.exists():
            return
        try:
            data = json.loads(self.token_file_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("pid") == os.getpid():
                self.token_file_path.unlink(missing_ok=True)
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    def stop(self) -> None:
        self._stop_listeners.set()
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except (OSError, RuntimeError):
                pass
            self._server = None
        for thread in list(self._threads):
            if thread.is_alive():
                thread.join(timeout=0.2)
        self._threads.clear()
        self._cleanup_token_file()

    @contextmanager
    def armed(self) -> Iterator["KillSwitch"]:
        self.start()
        try:
            yield self
        finally:
            self.stop()

    def run_cancellable(self, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Execute fn in a worker thread while polling the kill event so it aborts immediately."""
        if self.is_triggered():
            raise KillSwitchTriggered(self.reason)

        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cw-tool")
        future = executor.submit(fn, *args, **kwargs)
        try:
            while not future.done():
                if self.is_triggered():
                    future.cancel()
                    # Allow worker thread to unwind briefly after socket close before advancing.
                    wait_budget = 0.25 if self._closables else 0.05
                    try:
                        future.result(timeout=wait_budget)
                    except BaseException:
                        pass
                    raise KillSwitchTriggered(self.reason)
                time.sleep(0.05)
            if self.is_triggered():
                raise KillSwitchTriggered(self.reason)
            return future.result()
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _watch_flag(self) -> None:
        while not self._stop_listeners.is_set() and not self._event.is_set():
            if self.flag_path is not None and self.flag_path.exists():
                self.trigger(f"STOP.flag detected ({self.flag_path})", source="stop_flag", latch=False)
                return
            self._stop_listeners.wait(0.1)

    def _watch_keypress(self) -> None:
        try:
            if sys.platform == "win32":
                import msvcrt

                while not self._stop_listeners.is_set() and not self._event.is_set():
                    if msvcrt.kbhit():
                        ch = msvcrt.getwch()
                        if ch.lower() in {"q", "k"}:
                            self.trigger(f"Keypress '{ch.lower()}'", source="keypress", latch=True)
                            return
                    self._stop_listeners.wait(0.08)
            else:
                if not sys.stdin or not sys.stdin.isatty():
                    return
                import select
                import termios
                import tty

                fd = sys.stdin.fileno()
                old = termios.tcgetattr(fd)
                try:
                    tty.setcbreak(fd)
                    while not self._stop_listeners.is_set() and not self._event.is_set():
                        ready, _, _ = select.select([sys.stdin], [], [], 0.1)
                        if ready:
                            ch = sys.stdin.read(1)
                            if ch.lower() in {"q", "k"}:
                                self.trigger(f"Keypress '{ch.lower()}'", source="keypress", latch=True)
                                return
                finally:
                    termios.tcsetattr(fd, termios.TCSADRAIN, old)
        except Exception:
            # Non-interactive stream / headless pytest environment
            return

    def _start_http_server(self) -> None:
        ks = self

        class _KillHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path != "/kill":
                    self.send_response(404)
                    self.end_headers()
                    return

                length = int(self.headers.get("Content-Length", "0") or "0")
                raw_body = self.rfile.read(min(length, 4096)) if length > 0 else b""
                body_val = ""
                if raw_body:
                    try:
                        body_val = str(json.loads(raw_body.decode("utf-8")).get("token", ""))
                    except Exception:
                        body_val = ""

                query_token = (parse_qs(parsed.query).get("token") or [""])[0]
                auth_header = self.headers.get("Authorization", "")
                bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
                header_token = self.headers.get("X-Kill-Token", "").strip()

                supplied = header_token or bearer or query_token or body_val
                if not secrets.compare_digest(supplied, ks.token):
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error":"invalid_kill_token"}')
                    return

                ks.trigger("HTTP POST /kill", source="http_kill", latch=True)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status":"killed"}')

            def log_message(self, format: str, *args: Any) -> None:
                return

        try:
            server = ThreadingHTTPServer((self.http_host, self.http_port), _KillHandler)
        except OSError:
            server = ThreadingHTTPServer((self.http_host, 0), _KillHandler)

        self._server = server
        self.actual_port = int(server.server_address[1])
        t_http = threading.Thread(target=server.serve_forever, daemon=True, name="cw-kill-http")
        t_http.start()
        self._threads.append(t_http)
