"""Rich terminal summary/monitor helper (live dashboard expanded in M4)."""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel

from claimwatch.agent.loop import RunResult

console = Console()


def print_run_summary(result: RunResult) -> None:
    body = (
        f"[bold]Run ID:[/bold] {result.run_id}\n"
        f"[bold]Mode:[/bold] {result.mode}\n"
        f"[bold]Notes scanned:[/bold] {result.notes_scanned}\n"
        f"[bold]Citations found:[/bold] {result.citations_found}\n"
        f"[bold]Heal branch:[/bold] {result.heal_branch}\n"
        f"[bold]Report:[/bold] {result.report_path}\n"
        f"[bold]Trace:[/bold] {result.trace_path}"
    )
    console.print(Panel(body, title="ClaimWatch", border_style="cyan"))
