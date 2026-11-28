"""Kill switch controller placeholder (3 channels implemented in M4)."""

from __future__ import annotations

import threading


class KillSwitch:
    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason: str = ""

    def trigger(self, reason: str = "manual") -> None:
        self.reason = reason
        self._event.set()

    def is_triggered(self) -> bool:
        return self._event.is_set()
