"""Rich live terminal dashboard and run summary display."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

console = Console()


@dataclass(frozen=True)
class MonitorEntry:
    step: str
    target: str
    decision: str
    reason: str
    tier: str
    cost_usd: str = "$0.00"


class LiveMonitor:
    """Real-time Rich terminal monitor showing step, tool calls, decisions+reasons, caps, and kill status."""

    def __init__(
        self,
        *,
        run_id: str,
        mode: str,
        max_llm_calls: int,
        max_tool_calls: int,
        max_runtime_seconds: int,
        kill_hint: str = "q/k | STOP.flag",
        interactive: bool = True,
        render_console: Console | None = None,
    ) -> None:
        self.run_id = run_id
        self.mode = mode
        self.max_llm_calls = max_llm_calls
        self.max_tool_calls = max_tool_calls
        self.max_runtime_seconds = max_runtime_seconds
        self.kill_hint = kill_hint
        self.interactive = interactive
        self._console = render_console or console

        self.start_time = time.monotonic()
        self.active_file: str = "-"
        self.current_step: str = "INIT"
        self.provider_tier: str = "mock" if mode == "mock" else "live"
        self.llm_calls: int = 0
        self.tool_calls: int = 0
        self.cost_usd: str = "$0.00"
        self.kill_status: str = "ARMED"
        self.counts: dict[str, int] = {
            "VALID": 0,
            "HEALED": 0,
            "NEEDS_REVIEW": 0,
            "CONFLICT": 0,
            "QUARANTINED": 0,
            "ERROR": 0,
        }
        self.recent: deque[MonitorEntry] = deque(maxlen=8)
        self._live: Live | None = None

    def __enter__(self) -> "LiveMonitor":
        if self.interactive:
            self._live = Live(self.build_renderable(), console=self._console, refresh_per_second=6, transient=False)
            self._live.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._live is not None:
            self._live.update(self.build_renderable())
            self._live.__exit__(exc_type, exc_val, exc_tb)
            self._live = None

    def update(
        self,
        *,
        active_file: str | None = None,
        current_step: str | None = None,
        provider_tier: str | None = None,
        llm_calls: int | None = None,
        tool_calls: int | None = None,
        kill_status: str | None = None,
        counts: dict[str, int] | None = None,
        entry: MonitorEntry | None = None,
    ) -> None:
        if active_file is not None:
            self.active_file = active_file
        if current_step is not None:
            self.current_step = current_step
        if provider_tier is not None:
            self.provider_tier = provider_tier
        if llm_calls is not None:
            self.llm_calls = llm_calls
        if tool_calls is not None:
            self.tool_calls = tool_calls
        if kill_status is not None:
            self.kill_status = kill_status
        if counts is not None:
            self.counts = dict(counts)
        if entry is not None:
            self.recent.append(entry)

        if self._live is not None:
            self._live.update(self.build_renderable())

    def build_renderable(self) -> Group:
        elapsed = round(time.monotonic() - self.start_time, 1)
        kill_style = "bold red" if "TRIGGERED" in self.kill_status else "bold green"

        status_text = (
            f"[bold]Run:[/bold] {self.run_id}  |  [bold]Mode:[/bold] {self.mode}  |  "
            f"[bold]Tier:[/bold] {self.provider_tier}  |  [bold]Cost:[/bold] {self.cost_usd}\n"
            f"[bold]File:[/bold] {self.active_file}  |  [bold]Step:[/bold] {self.current_step}\n"
            f"[bold]Caps:[/bold] LLM {self.llm_calls}/{self.max_llm_calls} · "
            f"Tools {self.tool_calls}/{self.max_tool_calls} · "
            f"Time {elapsed}/{self.max_runtime_seconds}s\n"
            f"[bold]Counts:[/bold] VALID={self.counts['VALID']} HEALED={self.counts['HEALED']} "
            f"REVIEW={self.counts['NEEDS_REVIEW']} CONFLICT={self.counts['CONFLICT']} "
            f"QUARANTINED={self.counts['QUARANTINED']} ERROR={self.counts['ERROR']}\n"
            f"[bold]Kill switch:[/bold] [{kill_style}]{self.kill_status}[/{kill_style}] ({self.kill_hint})"
        )

        table = Table(title="Recent Tool Calls & Decisions", expand=True)
        table.add_column("Step", style="cyan", no_wrap=True)
        table.add_column("Target", overflow="fold")
        table.add_column("Decision", style="bold", no_wrap=True)
        table.add_column("Reason", overflow="fold")
        table.add_column("Tier", no_wrap=True)

        for row in self.recent:
            table.add_row(row.step, row.target, row.decision, row.reason, row.tier)

        return Group(Panel(status_text, title="ClaimWatch Live Monitor", border_style="cyan"), table)


def print_run_summary(result: Any) -> None:
    kill_line = f"\n[bold red]Halted:[/bold red] {result.halted_reason}" if result.halted_reason else ""
    body = (
        f"[bold]Run ID:[/bold] {result.run_id}\n"
        f"[bold]Mode:[/bold] {result.mode}\n"
        f"[bold]Notes scanned:[/bold] {result.notes_scanned}  |  [bold]Citations:[/bold] {result.citations_found}\n"
        f"[bold]Results:[/bold] VALID={result.valid_count}, HEALED={result.healed_count}, "
        f"NEEDS_REVIEW={result.needs_review_count}, CONFLICT={result.conflict_count}, "
        f"QUARANTINED={result.quarantined_count}, ERROR={result.error_count}\n"
        f"[bold]Caps used:[/bold] LLM={result.llm_calls}, Tools={result.tool_calls}, Cost=$0.00\n"
        f"[bold]Heal branch:[/bold] {result.heal_branch}\n"
        f"[bold]Report:[/bold] {result.report_path}\n"
        f"[bold]Trace:[/bold] {result.trace_path}"
        f"{kill_line}"
    )
    console.print(Panel(body, title="ClaimWatch", border_style="cyan"))


def print_watch_summary(summary: Any) -> None:
    console.print(
        Panel(
            f"[bold]Passes completed:[/bold] {summary.passes_completed}\n"
            f"[bold]Stopped:[/bold] {summary.stopped_reason}",
            title="ClaimWatch Watch Summary",
            border_style="cyan",
        )
    )
    if summary.results:
        print_run_summary(summary.results[-1])


def print_trap_summary(payload: dict[str, Any]) -> None:
    table = Table(title=f"Trap Pack Results ({payload['total_inputs']} inputs)", expand=True)
    table.add_column("File", style="cyan")
    table.add_column("Group")
    table.add_column("Status", style="bold")
    table.add_column("Blocked")
    table.add_column("Reasons", overflow="fold")
    for row in payload["results"]:
        table.add_row(
            row["file"],
            row["group"],
            row["status"],
            str(row["write_blocked"]),
            "; ".join(row["reasons"]) or "Clean",
        )
    console.print(table)
    console.print(f"[bold]Summary:[/bold] {payload['summary']}")
