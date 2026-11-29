"""Local-only autonomous red-team harness for testing ClaimWatch invariants inside a strict sandbox."""

from claimwatch.redteam.runner import RedteamSummary, run_redteam
from claimwatch.redteam.watchdog import RedteamWatchdog, run_watchdog_demo

__all__ = ["RedteamSummary", "RedteamWatchdog", "run_redteam", "run_watchdog_demo"]
