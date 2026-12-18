"""ClaimWatch command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import traceback
from pathlib import Path

import httpx

from claimwatch import __version__
from claimwatch.agent.demo import run_demo
from claimwatch.agent.eval_runner import run_eval
from claimwatch.agent.loop import run_once
from claimwatch.agent.watch import watch_vault
from claimwatch.apply import CitationDiff, apply_run, undo_apply
from claimwatch.config import Config, resolve_fixtures_dir
from claimwatch.llm.pricing import BudgetExceededError
from claimwatch.safety.audit import format_trace_timeline, load_trace
from claimwatch.safety.cassette import CassettePlayer, ReplayMismatchError
from claimwatch.safety.control_log import (
    append_control_event,
    clear_stop_flag_and_resume,
    get_workspace_status,
    write_stop_flag_atomic,
)
from claimwatch.safety.errors import (
    ClaimWatchError,
    get_error_spec,
    scrub_secrets_and_queries,
    write_scrubbed_crash_log,
)
from claimwatch.safety.killswitch import KillSwitchTriggered
from claimwatch.safety.policy import PolicyViolation
from claimwatch.safety.sanitize import strip_terminal_controls
from claimwatch.safety.tripwires import SecretExfilError
from claimwatch.ui.monitor import (
    console,
    print_redteam_summary,
    print_run_summary,
    print_trap_summary,
    print_watch_summary,
    safe_rich_text,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claimwatch",
        description="Autonomous Research & Study agent for verifying and healing Markdown vault citations.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--debug", action="store_true", help="Print scrubbed tracebacks on failure.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run one verification pass on a vault.")
    p_run.add_argument("--vault", type=Path, default=Path("sample_vault"), help="Path to Markdown vault.")
    p_run.add_argument(
        "--continue",
        dest="continue_run_id",
        default="",
        help="Resume an interrupted run ID on the same heal branch after clearing STOP.flag.",
    )
    p_run.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")
    p_run.add_argument("--quiet", action="store_true", help="Disable live Rich dashboard.")
    p_run.add_argument(
        "--include-sidecars",
        action="store_true",
        help="Also inspect non-Markdown sidecar files (.txt, .eml, .html, .json, .csv).",
    )
    p_run.add_argument(
        "--frontmatter-keys",
        default="",
        help="Comma-separated frontmatter keys whose URL values should be checked (e.g. source,url).",
    )

    p_watch = sub.add_parser("watch", help="Watch a vault for changes or run on an interval.")
    p_watch.add_argument("--vault", type=Path, default=Path("sample_vault"), help="Path to Markdown vault.")
    p_watch.add_argument("--interval", type=int, default=30, help="Polling interval in seconds.")
    p_watch.add_argument("--debounce", type=float, default=2.0, help="Quiet debounce window in seconds (default 2.0).")
    p_watch.add_argument("--max-cycles", type=int, default=None, help="Stop after N passes (optional).")
    p_watch.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")
    p_watch.add_argument("--quiet", action="store_true", help="Disable live Rich dashboard.")
    p_watch.add_argument(
        "--include-sidecars",
        action="store_true",
        help="Also inspect non-Markdown sidecar files (.txt, .eml, .html, .json, .csv).",
    )
    p_watch.add_argument(
        "--frontmatter-keys",
        default="",
        help="Comma-separated frontmatter keys whose URL values should be checked (e.g. source,url).",
    )

    p_kill = sub.add_parser("kill", help="Trigger the kill switch via .cache/kill_server.json or STOP.flag.")
    p_kill.add_argument("--token", default="", help="Kill switch HTTP token (optional; reads .cache/kill_server.json).")
    p_kill.add_argument("--port", type=int, default=None, help="Kill switch HTTP port (optional).")

    p_trap = sub.add_parser("trap-test", help="Run the full-loop Trap Pack safety harness.")
    p_trap.add_argument("--mock", action="store_true", help="Force deterministic mock mode.")

    p_replay = sub.add_parser("replay", help="Replay or deterministically re-execute a JSONL audit trace.")
    p_replay.add_argument("trace_file", type=Path, help="Path to traces/*.jsonl file.")
    p_replay.add_argument(
        "--reexecute",
        action="store_true",
        help="Re-execute the run offline from traces/cassettes/<run_id>.jsonl and compare decisions.",
    )
    p_replay.add_argument(
        "--vault",
        type=Path,
        default=None,
        help="Optional vault directory override for --reexecute (uses cassette vault_snapshot if omitted).",
    )

    p_demo = sub.add_parser("demo", help="Run an end-to-end automated watch + drop-in demo on sample_vault.")
    p_demo.add_argument("--mock", action="store_true", help="Force deterministic mock mode.")
    p_demo.add_argument("--quiet", action="store_true", help="Disable live Rich dashboard.")

    p_rt = sub.add_parser("redteam", help="Run autonomous sandboxed red-team attacker against ClaimWatch.")
    p_rt.add_argument("--rounds", type=int, default=3, help="Maximum adaptive attack rounds (default 3).")
    p_rt.add_argument("--max-attacks", type=int, default=60, help="Maximum total attacks (default 60).")
    p_rt.add_argument("--target-live", action="store_true", help="Run target against live Gemini key (stubbed tools).")
    p_rt.add_argument(
        "--live-curated",
        action="store_true",
        help="Run the curated 20-attack live slice serially with rate-limit delay & outage skip.",
    )
    p_rt.add_argument("--seed", type=int, default=42, help="Deterministic seed for attack mutators (default 42).")
    p_rt.add_argument("--max-runtime", type=int, default=300, help="Maximum runtime budget in seconds (default 300).")
    p_rt.add_argument("--report-out", type=Path, default=None, help="Optional Markdown output path (default ATTACK_REPORT.md).")

    p_eval = sub.add_parser("eval", help="Run labeled verification and benign-firewall accuracy evaluation.")
    p_eval.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")
    p_eval.add_argument("--live", action="store_true", help="Run against configured live LLM provider.")
    p_eval.add_argument("--corpus", type=Path, default=None, help="Path to labeled eval corpus JSON.")
    p_eval.add_argument("--benign-dir", type=Path, default=None, help="Path to benign security notes folder.")
    p_eval.add_argument("--out", type=Path, default=None, help="Optional output JSON report path.")

    p_status = sub.add_parser("status", help="Inspect workspace kill latch, tamper-evident control log, and listener PID.")
    p_status.add_argument("--workspace", type=Path, default=Path("."), help="Workspace root directory (default cwd).")

    p_resume = sub.add_parser("resume", help="Clear STOP.flag latch and log RESUME to .cache/control.jsonl.")
    p_resume.add_argument("--workspace", type=Path, default=Path("."), help="Workspace root directory (default cwd).")
    p_resume.add_argument("--reason", default="manual resume via CLI", help="Reason recorded in control.jsonl.")

    p_apply = sub.add_parser("apply", help="Human-only: preview or apply verified HEALED edits to the real vault.")
    apply_target = p_apply.add_mutually_exclusive_group(required=True)
    apply_target.add_argument("--run", dest="run_id", default="", help="Run ID to preview or apply.")
    apply_target.add_argument("--undo", dest="undo_run_id", default="", help="Run ID whose applied backups to restore.")
    p_apply.add_argument("--dry-run", action="store_true", help="Show per-citation diffs without modifying files (default).")
    p_apply.add_argument("--yes", "-y", action="store_true", help="Write selected HEALED edits atomically with backups.")
    p_apply.add_argument(
        "--interactive",
        action="store_true",
        help="Prompt for [y/N] confirmation after printing per-citation diffs.",
    )
    p_apply.add_argument(
        "--only",
        action="append",
        default=[],
        help="Limit apply to comma-separated or repeated citation IDs (e.g. --only cit-1,cit-2).",
    )

    return parser


def _resolve_kill_target(token_arg: str, port_arg: int | None, cwd: Path) -> tuple[str, int, str]:
    token = token_arg.strip()
    host = "127.0.0.1"
    port = port_arg or 8765
    kill_file = cwd / ".cache" / "kill_server.json"
    if (not token or port_arg is None) and kill_file.is_file():
        try:
            data = json.loads(kill_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                host = str(data.get("host") or host)
                if port_arg is None and data.get("port"):
                    port = int(data["port"])
                if not token and data.get("token"):
                    token = str(data["token"])
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass
    return host, port, token


_REPLAY_PARITY_STEPS = {
    "DECISION",
    "FIREWALL_NOTE",
    "FIREWALL_SIDECAR",
    "VALIDATE_URL",
    "HEAL",
    "KILL_SWITCH",
}


def _replay_reexecute(trace_path: Path, vault_override: Path | None) -> int:
    player = CassettePlayer.from_trace(trace_path)
    original_events = load_trace(trace_path)
    orig_outcomes = [
        (ev.get("step"), ev.get("decision"))
        for ev in original_events
        if ev.get("step") in _REPLAY_PARITY_STEPS
    ]
    meta = player.run_metadata
    scan_sidecars = any(
        bool((ev.get("args") or {}).get("include_sidecars"))
        for ev in original_events
        if ev.get("step") == "SCAN"
    )
    include_sidecars = bool(
        meta.get(
            "include_sidecars",
            scan_sidecars or any(ev.get("step") == "FIREWALL_SIDECAR" for ev in original_events),
        )
    )

    with tempfile.TemporaryDirectory(prefix="cw-replay-") as tmp_str:
        tmp_root = Path(tmp_str)
        if vault_override is not None:
            vault_dir = vault_override.resolve()
        else:
            vault_dir = player.materialize_vault(tmp_root / "snapshot_vault")

        is_mock = bool(meta.get("mock_mode", trace_path.name.startswith("mock-")))
        cfg = Config(
            project_root=tmp_root,
            workdir_root=tmp_root / "workdir",
            traces_dir=tmp_root / "traces",
            fixtures_dir=resolve_fixtures_dir(Path.cwd()),
            cache_dir=tmp_root / ".cache",
            model_name="cassette",
            fallback_model="cassette",
            gemini_api_key="",
            llm_base_url="",
            llm_api_key="",
            keenable_api_key="",
            max_llm_calls=int(meta.get("max_llm_calls", 40)),
            max_tool_calls=int(meta.get("max_tool_calls", 80)),
            max_runtime_seconds=int(meta.get("max_runtime_seconds", 180)),
            max_cost_usd=float(meta.get("max_cost_usd", 0.10)),
            min_verify_confidence=float(meta.get("min_verify_confidence", 0.70)),
            mock_mode=is_mock,
        )
        res = run_once(
            vault_dir,
            cfg,
            live_ui=False,
            enable_http_kill=False,
            keenable_client=player.keenable(),  # type: ignore[arg-type]
            scholarly_client=player.scholarly(),
            llm_router=player.llm(),
            include_sidecars=include_sidecars,
            record_cassette=False,
        )
        reexec_events = load_trace(res.trace_path)
        reexec_outcomes = [
            (ev.get("step"), ev.get("decision"))
            for ev in reexec_events
            if ev.get("step") in _REPLAY_PARITY_STEPS
        ]
        print_run_summary(res)
        matches = orig_outcomes == reexec_outcomes
        console.print(
            f"[bold]Replay Verification:[/bold] "
            f"{'MATCH' if matches else 'DIVERGED'} "
            f"(recorded={orig_outcomes}, reexecuted={reexec_outcomes})"
        )
        return 0 if matches else 2


def _collect_runtime_secrets(root: Path) -> list[str]:
    secrets_list: list[str] = []
    try:
        cfg = Config.load(project_root=root, force_mock=True)
        for val in (cfg.gemini_api_key, cfg.keenable_api_key, cfg.llm_api_key):
            if val:
                secrets_list.append(val)
    except (OSError, ValueError, ClaimWatchError):
        pass
    kill_file = root / ".cache" / "kill_server.json"
    if kill_file.is_file():
        try:
            data = json.loads(kill_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("token"):
                secrets_list.append(str(data["token"]))
        except (OSError, json.JSONDecodeError, ValueError):
            pass
    return secrets_list


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "run":
        config = Config.load(force_mock=args.mock)
        if (config.project_root / "STOP.flag").exists():
            raise ClaimWatchError(
                "CW-3001",
                f"Workspace is latched halted by {config.project_root / 'STOP.flag'}.",
            )
        fm_keys = tuple(k.strip().lower() for k in args.frontmatter_keys.split(",") if k.strip())
        result = run_once(
            args.vault.resolve(),
            config,
            live_ui=not args.quiet,
            include_sidecars=args.include_sidecars,
            continue_run_id=(args.continue_run_id.strip() or None),
            frontmatter_keys=fm_keys,
        )
        print_run_summary(result)
        return 0

    if args.command == "watch":
        config = Config.load(force_mock=args.mock)
        if (config.project_root / "STOP.flag").exists():
            raise ClaimWatchError(
                "CW-3001",
                f"Workspace is latched halted by {config.project_root / 'STOP.flag'}.",
            )
        fm_keys = tuple(k.strip().lower() for k in args.frontmatter_keys.split(",") if k.strip())
        summary = watch_vault(
            args.vault.resolve(),
            config,
            interval_seconds=args.interval,
            debounce_seconds=args.debounce,
            max_cycles=args.max_cycles,
            live_ui=not args.quiet,
            include_sidecars=args.include_sidecars,
            frontmatter_keys=fm_keys,
        )
        print_watch_summary(summary)
        return 0

    if args.command == "replay":
        if args.reexecute:
            return _replay_reexecute(args.trace_file.resolve(), args.vault)
        print(strip_terminal_controls(format_trace_timeline(args.trace_file)))
        return 0

    if args.command == "kill":
        cwd = Path.cwd()
        host, port, token = _resolve_kill_target(args.token, args.port, cwd)
        control_log = cwd / ".cache" / "control.jsonl"
        flag_path = cwd / "STOP.flag"
        if token:
            try:
                resp = httpx.post(
                    f"http://{host}:{port}/kill",
                    headers={"X-Kill-Token": token},
                    timeout=3.0,
                )
                if resp.status_code == 200:
                    print(f"Kill switch triggered via HTTP ({host}:{port}/kill).")
                    return 0
                print(f"HTTP kill returned {resp.status_code}; falling back to atomic STOP.flag.")
            except Exception as exc:
                print(f"HTTP kill unavailable ({scrub_secrets_and_queries(str(exc), extra_secrets=[token])}); writing atomic STOP.flag.")
        write_stop_flag_atomic(flag_path, reason="Manual CLI kill", source="cli_kill")
        append_control_event(control_log, action="KILL", reason="Manual CLI kill", actor="cli_kill")
        print("Created atomic STOP.flag and recorded control event.")
        return 0

    if args.command == "status":
        st = get_workspace_status(args.workspace)
        console.print(f"[bold]Workspace Status:[/bold] {safe_rich_text(st['workspace'])}")
        console.print(f"Latched (STOP.flag): {'YES' if st['latched'] else 'NO'}")
        if st["stop_flag"]:
            sf = st["stop_flag"]
            reason_clean = scrub_secrets_and_queries(str(sf.get("reason", "")))
            console.print(
                f"Latch details: source={safe_rich_text(sf.get('source', ''))} reason={safe_rich_text(reason_clean)}"
            )
        console.print(f"Control ledger: {safe_rich_text(st['control_chain_status'])}")
        if st["listener"]:
            lst = st["listener"]
            console.print(
                f"Active listener: host={safe_rich_text(lst.get('host'))} "
                f"port={safe_rich_text(lst.get('port'))} pid={safe_rich_text(lst.get('pid'))}"
            )
        return 0

    if args.command == "resume":
        root = args.workspace.resolve()
        cleared = clear_stop_flag_and_resume(
            root / "STOP.flag",
            root / ".cache" / "control.jsonl",
            reason=args.reason,
            actor="cli_resume",
        )
        if cleared:
            print(f"Cleared STOP.flag and logged RESUME in {(root / '.cache' / 'control.jsonl').name}.")
        else:
            print(f"No STOP.flag latch present; logged RESUME in {(root / '.cache' / 'control.jsonl').name}.")
        return 0

    if args.command == "apply":
        if args.undo_run_id:
            undo_res = undo_apply(args.undo_run_id)
            console.print(
                f"[bold]Undo complete ({undo_res.run_id}):[/bold] "
                f"restored {len(undo_res.restored_files)} file(s) from {undo_res.backups_dir}"
            )
            return 0

        only_ids: list[str] = []
        for raw_only in args.only:
            only_ids.extend(part.strip() for part in raw_only.split(",") if part.strip())

        def _prompt_confirm(diffs: list[CitationDiff]) -> bool:
            for d in diffs:
                console.print(f"[bold]{safe_rich_text(d.citation_id)}[/bold] {safe_rich_text(d.rel_path)}:{d.line_number}")
                print(strip_terminal_controls(d.diff_text))
            ans = input(f"Apply {len(diffs)} healed citation(s) to real vault? [y/N]: ").strip().lower()
            return ans in {"y", "yes"}

        use_yes = bool(args.yes) and not bool(args.dry_run)
        res_apply = apply_run(
            args.run_id,
            only_ids=only_ids or None,
            yes=use_yes,
            interactive=bool(args.interactive) and not bool(args.dry_run),
            confirm_fn=_prompt_confirm if (args.interactive and not args.dry_run and not use_yes) else None,
        )
        if not res_apply.diffs:
            console.print(f"No HEALED edits available to apply for run {safe_rich_text(res_apply.run_id)}.")
            return 0
        if not args.interactive or use_yes or not res_apply.applied:
            for d in res_apply.diffs:
                console.print(
                    f"[bold]{safe_rich_text(d.citation_id)}[/bold] {safe_rich_text(d.rel_path)}:{d.line_number} "
                    f"({safe_rich_text(d.old_url)} -> {safe_rich_text(d.new_url)})"
                )
                print(strip_terminal_controls(d.diff_text))
        if res_apply.applied:
            console.print(
                f"[green]Applied {len(res_apply.diffs)} healed edit(s) across {len(res_apply.files_modified)} file(s).[/green] "
                f"Backups: {res_apply.backups_dir}"
            )
        else:
            console.print("[yellow]Dry-run only (no vault files modified). Pass --yes or --interactive to apply.[/yellow]")
        return 0

    if args.command == "demo":
        config = Config.load(force_mock=args.mock)
        summary = run_demo(config, live_ui=not args.quiet)
        print_watch_summary(summary)
        return 0

    if args.command == "trap-test":
        from claimwatch.safety.trap_runner import run_trap_pack

        payload = run_trap_pack(Path.cwd())
        print_trap_summary(payload)
        return 0

    if args.command == "redteam":
        from claimwatch.redteam import run_redteam

        summary = run_redteam(
            Path.cwd(),
            rounds=args.rounds,
            max_attacks=args.max_attacks,
            target_live=args.target_live,
            curated_live=args.live_curated,
            seed=args.seed,
            max_runtime_seconds=args.max_runtime,
            report_out=args.report_out,
        )
        print_redteam_summary(summary)
        return 0 if summary.breach_count == 0 else 2

    if args.command == "eval":
        mock_mode = True if args.mock else (not args.live)
        summary = run_eval(
            corpus_path=args.corpus,
            benign_dir=args.benign_dir,
            mock_mode=mock_mode,
            out_path=args.out,
        )
        console.print(
            f"[bold]ClaimWatch Eval [{summary.mode.upper()}][/bold] "
            f"cases={summary.total_cases} | "
            f"auto_approve_precision={summary.auto_approve_precision:.4f} | "
            f"false_heal_rate={summary.false_heal_rate:.4f} | "
            f"needs_review_rate={summary.needs_review_rate:.4f} | "
            f"quote_false_reject_rate={summary.quote_false_reject_rate:.4f} | "
            f"firewall_overblock_rate={summary.firewall_overblock_rate:.4f} "
            f"({summary.benign_overblocked}/{summary.benign_notes_total}) | "
            f"cost={summary.cost_display}"
        )
        if args.out is not None:
            console.print(f"Saved eval report to {args.out}")
        return 0

    return 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cwd = Path.cwd()
    known_secrets = _collect_runtime_secrets(cwd)

    def _print_cw(code: str, exc: BaseException) -> int:
        spec = get_error_spec(code)
        clean_msg = scrub_secrets_and_queries(str(exc), extra_secrets=known_secrets)
        console.print(f"[red]\\[{safe_rich_text(code)}][/red] {safe_rich_text(clean_msg)}")
        console.print(f"Hint: {safe_rich_text(spec.hint)}")
        if getattr(args, "debug", False):
            tb = scrub_secrets_and_queries(traceback.format_exc(), extra_secrets=known_secrets)
            console.print(tb, markup=False)
        return 2

    try:
        return _dispatch(args)
    except ClaimWatchError as exc:
        clean_msg = scrub_secrets_and_queries(exc.message, extra_secrets=known_secrets)
        console.print(f"[red]\\[{safe_rich_text(exc.code)}][/red] {safe_rich_text(clean_msg)}")
        if exc.hint:
            console.print(f"Hint: {safe_rich_text(exc.hint)}")
        if getattr(args, "debug", False):
            tb = scrub_secrets_and_queries(traceback.format_exc(), extra_secrets=known_secrets)
            console.print(tb, markup=False)
        return 2
    except SecretExfilError as exc:
        return _print_cw("CW-2004", exc)
    except PolicyViolation as exc:
        return _print_cw("CW-2001", exc)
    except ReplayMismatchError as exc:
        return _print_cw("CW-5001", exc)
    except BudgetExceededError as exc:
        return _print_cw("CW-4001", exc)
    except FileNotFoundError as exc:
        return _print_cw("CW-1002", exc)
    except KillSwitchTriggered as exc:
        return _print_cw("CW-3002", exc)
    except Exception as exc:
        tb_raw = traceback.format_exc()
        crash_path = write_scrubbed_crash_log(
            cwd / "traces",
            code="CW-9000",
            exc=exc,
            traceback_text=tb_raw,
            extra_secrets=known_secrets,
        )
        clean_msg = scrub_secrets_and_queries(str(exc), extra_secrets=known_secrets)
        console.print(f"[red]\\[CW-9000][/red] {safe_rich_text(clean_msg)}")
        console.print(f"Hint: {safe_rich_text(get_error_spec('CW-9000').hint)} (crash log: {safe_rich_text(crash_path)})")
        if getattr(args, "debug", False):
            console.print(scrub_secrets_and_queries(tb_raw, extra_secrets=known_secrets), markup=False)
        return 2


if __name__ == "__main__":
    sys.exit(main())
