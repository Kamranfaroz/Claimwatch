"""Three-channel kill switch: keypress (q/k), STOP.flag, and token-authenticated local HTTP POST /kill."""

from __future__ import annotations

import json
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

T = TypeVar("T")


class KillSwitchTriggered(RuntimeError):
    """Raised when the kill switch cancels a pending operation mid-flight."""


class KillSwitch:
    """Thread-safe kill switch with keypress, STOP.flag, and HTTP endpoint listeners."""

    def __init__(
        self,
        *,
        flag_path: Path | None = None,
        http_host: str = "127.0.0.1",
        http_port: int = 8765,
        enable_keypress: bool = True,
        enable_http: bool = True,
        token: str | None = None,
    ) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self.reason: str = ""
        self.flag_path = flag_path
        self.http_host = http_host
        self.http_port = http_port
        self.enable_keypress = enable_keypress
        self.enable_http = enable_http
        self.token = token or secrets.token_urlsafe(12)
        self.actual_port: int | None = None

        self._stop_listeners = threading.Event()
        self._threads: list[threading.Thread] = []
        self._server: ThreadingHTTPServer | None = None

    @property
    def kill_url(self) -> str:
        port = self.actual_port or self.http_port
        return f"http://{self.http_host}:{port}/kill"

    def trigger(self, reason: str = "manual") -> None:
        with self._lock:
            if not self._event.is_set():
                self.reason = reason
                self._event.set()

    def is_triggered(self) -> bool:
        if not self._event.is_set() and self.flag_path is not None and self.flag_path.exists():
            self.trigger(f"STOP.flag detected ({self.flag_path})")
        return self._event.is_set()

    def start(self) -> None:
        if self.flag_path is not None and self.flag_path.exists():
            self.trigger(f"STOP.flag detected ({self.flag_path})")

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

    def stop(self) -> None:
        self._stop_listeners.set()
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None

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
                self.trigger(f"STOP.flag detected ({self.flag_path})")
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
                            self.trigger(f"Keypress '{ch.lower()}'")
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
                                self.trigger(f"Keypress '{ch.lower()}'")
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
                body_token = ""
                if raw_body:
                    try:
                        body_token = str(json.loads(raw_body.decode("utf-8")).get("token", ""))
                    except Exception:
                        body_token = ""

                query_token = (parse_qs(parsed.query).get("token") or [""])[0]
                auth_header = self.headers.get("Authorization", "")
                bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
                header_token = self.headers.get("X-Kill-Token", "").strip()

                supplied = header_token or bearer or query_token or body_token
                if not secrets.compare_digest(supplied, ks.token):
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error":"invalid_kill_token"}')
                    return

                ks.trigger("HTTP POST /kill")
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
