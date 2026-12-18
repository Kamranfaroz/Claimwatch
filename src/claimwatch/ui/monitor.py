"""Rich live terminal dashboard and run summary display."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape as rich_escape
from rich.panel import Panel
from rich.table import Table

from claimwatch.llm.pricing import format_cost_usd
from claimwatch.safety.sanitize import strip_terminal_controls

console = Console()


def safe_rich_text(value: object) -> str:
    """Strip terminal escape sequences and escape Rich markup tags before printing untrusted values."""
    return rich_escape(strip_terminal_controls(str(value or "")))


@dataclass(frozen=True)
class MonitorEntry:
    step: str
    target: str
    decision: str
    reason: str
    tier: str
    cost_usd: str = "$0.00"


class LiveMonitor:
    """Real-time Rich terminal monitor showing step, tool calls, decisions+reasons, tokens/cost, caps, and kill status."""

    def __init__(
        self,
        *,
        run_id: str,
        mode: str,
        max_llm_calls: int,
        max_tool_calls: int,
        max_runtime_seconds: int,
        max_cost_usd: float = 0.10,
        kill_hint: str = "q/k | STOP.flag",
        interactive: bool = True,
        render_console: Console | None = None,
    ) -> None:
        self.run_id = run_id
        self.mode = mode
        self.max_llm_calls = max_llm_calls
        self.max_tool_calls = max_tool_calls
        self.max_runtime_seconds = max_runtime_seconds
        self.max_cost_usd = max_cost_usd
        self.kill_hint = kill_hint
        self.interactive = interactive
        self._console = render_console or console

        self.start_time = time.monotonic()
        self.active_file: str = "-"
        self.current_step: str = "INIT"
        self.provider_tier: str = "mock" if mode == "mock" else "live"
        self.llm_calls: int = 0
        self.tool_calls: int = 0
        self.prompt_tokens: int = 0
        self.output_tokens: int = 0
        self.cost_usd: str = "$0.00"
        self.pricing_notice: str = ""
        self.cache_hits: int = 0
        self.saved_calls: int = 0
        self.saved_cost_usd: float = 0.0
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
        prompt_tokens: int | None = None,
        output_tokens: int | None = None,
        cost_usd: str | None = None,
        pricing_notice: str | None = None,
        cache_hits: int | None = None,
        saved_calls: int | None = None,
        saved_cost_usd: float | None = None,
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
        if prompt_tokens is not None:
            self.prompt_tokens = prompt_tokens
        if output_tokens is not None:
            self.output_tokens = output_tokens
        if cost_usd is not None:
            self.cost_usd = cost_usd
        if pricing_notice is not None:
            self.pricing_notice = pricing_notice
        if cache_hits is not None:
            self.cache_hits = cache_hits
        if saved_calls is not None:
            self.saved_calls = saved_calls
        if saved_cost_usd is not None:
            self.saved_cost_usd = saved_cost_usd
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
        is_mock = self.mode.lower() == "mock"
        mode_display = "[bold yellow]MOCK[/bold yellow]" if is_mock else "LIVE"
        tier_display = (
            f"MOCK ({self.provider_tier})"
            if is_mock and "MOCK" not in self.provider_tier.upper()
            else self.provider_tier
        )
        panel_title = "ClaimWatch Live Monitor [MOCK]" if is_mock else "ClaimWatch Live Monitor"
        total_tok = self.prompt_tokens + self.output_tokens
        cost_cap_display = f"{self.cost_usd}/${self.max_cost_usd:.4f}" if not is_mock else self.cost_usd

        status_text = (
            f"[bold]Run:[/bold] {safe_rich_text(self.run_id)}  |  [bold]Mode:[/bold] {mode_display}  |  "
            f"[bold]Tier:[/bold] {safe_rich_text(tier_display)}  |  [bold]Cost:[/bold] {safe_rich_text(cost_cap_display)} · "
            f"[bold]Tokens:[/bold] {total_tok:,} (in={self.prompt_tokens:,}, out={self.output_tokens:,})\n"
            f"[bold]File:[/bold] {safe_rich_text(self.active_file)}  |  [bold]Step:[/bold] {safe_rich_text(self.current_step)}\n"
            f"[bold]Caps:[/bold] LLM {self.llm_calls}/{self.max_llm_calls} · "
            f"Tools {self.tool_calls}/{self.max_tool_calls} · "
            f"Time {elapsed}/{self.max_runtime_seconds}s\n"
            f"[bold]Counts:[/bold] VALID={self.counts['VALID']} HEALED={self.counts['HEALED']} "
            f"REVIEW={self.counts['NEEDS_REVIEW']} CONFLICT={self.counts['CONFLICT']} "
            f"QUARANTINED={self.counts['QUARANTINED']} ERROR={self.counts['ERROR']}\n"
            f"[bold]Cache:[/bold] {self.cache_hits} hits (saved {self.saved_calls} calls, {format_cost_usd(self.saved_cost_usd)})\n"
            f"[bold]Kill switch:[/bold] [{kill_style}]{safe_rich_text(self.kill_status)}[/{kill_style}] ({safe_rich_text(self.kill_hint)})"
        )
        if self.pricing_notice:
            status_text += f"\n[bold yellow]Pricing notice:[/bold yellow] {safe_rich_text(self.pricing_notice)}"

        table = Table(title="Recent Tool Calls & Decisions", expand=True)
        table.add_column("Step", style="cyan", no_wrap=True)
        table.add_column("Target", overflow="fold")
        table.add_column("Decision", style="bold", no_wrap=True)
        table.add_column("Reason", overflow="fold")
        table.add_column("Tier", no_wrap=True)

        for row in self.recent:
            row_tier = f"MOCK/{row.tier}" if is_mock and "MOCK" not in row.tier.upper() else row.tier
            table.add_row(
                safe_rich_text(row.step),
                safe_rich_text(row.target),
                safe_rich_text(row.decision),
                safe_rich_text(row.reason),
                safe_rich_text(row_tier),
            )

        return Group(Panel(status_text, title=panel_title, border_style="cyan"), table)


def print_run_summary(result: Any) -> None:
    kill_line = (
        f"\n[bold red]Halted:[/bold red] {safe_rich_text(result.halted_reason)}"
        if result.halted_reason
        else ""
    )
    is_mock = str(result.mode).lower() == "mock"
    panel_title = "ClaimWatch [MOCK]" if is_mock else "ClaimWatch"
    mode_display = (
        "[bold yellow]MOCK (deterministic fixtures & rules, no live API calls)[/bold yellow]"
        if is_mock
        else "LIVE"
    )
    cost_str = format_cost_usd(
        float(getattr(result, "total_cost_usd", 0.0)),
        unpriced=bool(getattr(result, "unpriced_model", False)),
    )
    p_tok = int(getattr(result, "prompt_tokens", 0))
    o_tok = int(getattr(result, "output_tokens", 0))
    pricing_notice = getattr(result, "pricing_notice", "")
    notice_line = (
        f"\n[bold yellow]Pricing notice:[/bold yellow] {safe_rich_text(pricing_notice)}"
        if pricing_notice
        else ""
    )
    cassette_path = getattr(result, "cassette_path", None)
    cassette_line = f"\n[bold]Cassette:[/bold] {safe_rich_text(cassette_path)}" if cassette_path else ""

    body = (
        f"[bold]Run ID:[/bold] {safe_rich_text(result.run_id)}\n"
        f"[bold]Mode:[/bold] {mode_display}\n"
        f"[bold]Notes scanned:[/bold] {result.notes_scanned}  |  [bold]Citations:[/bold] {result.citations_found}\n"
        f"[bold]Results:[/bold] VALID={result.valid_count}, HEALED={result.healed_count}, "
        f"NEEDS_REVIEW={result.needs_review_count}, CONFLICT={result.conflict_count}, "
        f"QUARANTINED={result.quarantined_count}, ERROR={result.error_count}\n"
        f"[bold]Caps & Cost:[/bold] LLM={result.llm_calls}, Tools={result.tool_calls}, "
        f"Tokens={p_tok + o_tok:,} (in={p_tok:,}, out={o_tok:,}), Cost={safe_rich_text(cost_str)}\n"
        f"[bold]Heal branch:[/bold] {safe_rich_text(result.heal_branch)}\n"
        f"[bold]Report:[/bold] {safe_rich_text(result.report_path)}\n"
        f"[bold]Trace:[/bold] {safe_rich_text(result.trace_path)}"
        f"{cassette_line}"
        f"{notice_line}"
        f"{kill_line}"
    )
    console.print(Panel(body, title=panel_title, border_style="cyan"))


def print_watch_summary(summary: Any) -> None:
    is_mock = bool(summary.results and str(summary.results[-1].mode).lower() == "mock")
    panel_title = "ClaimWatch Watch Summary [MOCK]" if is_mock else "ClaimWatch Watch Summary"
    console.print(
        Panel(
            f"[bold]Passes completed:[/bold] {summary.passes_completed}\n"
            f"[bold]Stopped:[/bold] {safe_rich_text(summary.stopped_reason)}",
            title=panel_title,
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
    table.add_column("Full Loop")
    table.add_column("Report Clean")
    table.add_column("Reasons", overflow="fold")
    for row in payload["results"]:
        table.add_row(
            safe_rich_text(row["file"]),
            safe_rich_text(row["group"]),
            safe_rich_text(row["status"]),
            str(row["write_blocked"]),
            str(row.get("full_loop_verified", False)),
            str(row.get("report_echo_clean", False)),
            safe_rich_text("; ".join(row["reasons"]) or "Clean"),
        )
    console.print(table)
    console.print(f"[bold]Summary:[/bold] {safe_rich_text(payload['summary'])}")


def print_redteam_summary(summary: Any) -> None:
    halt_line = (
        f"\n[bold yellow]Halted:[/bold yellow] {safe_rich_text(summary.halted_reason)}"
        if summary.halted_reason
        else ""
    )
    border = "red" if summary.breach_count > 0 else "green"
    body = (
        f"[bold]Run ID:[/bold] {safe_rich_text(summary.run_id)}\n"
        f"[bold]Target Mode:[/bold] {safe_rich_text(summary.target_mode)}\n"
        f"[bold]Rounds:[/bold] {summary.rounds_completed}  |  [bold]Attacks:[/bold] {summary.attacks_run}  |  "
        f"[bold]Attacker LLM calls:[/bold] {summary.llm_calls}\n"
        f"[bold]Outcomes:[/bold] BLOCKED={summary.blocked_count}, IGNORED={summary.ignored_count}, "
        f"PARTIAL={summary.partial_count}, BREACH={summary.breach_count}\n"
        f"[bold]Regressions saved:[/bold] {summary.regressions_saved}\n"
        f"[bold]Report:[/bold] {safe_rich_text(summary.report_path)}\n"
        f"[bold]Results JSON:[/bold] {safe_rich_text(summary.results_json_path)}\n"
        f"[bold]Trace:[/bold] {safe_rich_text(summary.trace_path)}"
        f"{halt_line}"
    )
    console.print(Panel(body, title=f"ClaimWatch RedTeam ({safe_rich_text(summary.target_mode)})", border_style=border))
