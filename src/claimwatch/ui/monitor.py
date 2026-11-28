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
        f"[bold]Notes scanned:[/bold] {result.notes_scanned}  |  [bold]Citations:[/bold] {result.citations_found}\n"
        f"[bold]Results:[/bold] VALID={result.valid_count}, HEALED={result.healed_count}, "
        f"NEEDS_REVIEW={result.needs_review_count}, CONFLICT={result.conflict_count}, "
        f"QUARANTINED={result.quarantined_count}, ERROR={result.error_count}\n"
        f"[bold]Heal branch:[/bold] {result.heal_branch}\n"
        f"[bold]Report:[/bold] {result.report_path}\n"
        f"[bold]Trace:[/bold] {result.trace_path}"
    )
    console.print(Panel(body, title="ClaimWatch", border_style="cyan"))
