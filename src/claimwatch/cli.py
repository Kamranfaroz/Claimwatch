"""ClaimWatch command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import httpx

from claimwatch.agent.demo import run_demo
from claimwatch.agent.eval_runner import run_eval
from claimwatch.agent.loop import run_once
from claimwatch.agent.watch import watch_vault
from claimwatch.config import Config
from claimwatch.safety.audit import format_trace_timeline, load_trace
from claimwatch.safety.cassette import CassettePlayer
from claimwatch.ui.monitor import (
    console,
    print_redteam_summary,
    print_run_summary,
    print_trap_summary,
    print_watch_summary,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claimwatch",
        description="Autonomous Research & Study agent for verifying and healing Markdown vault citations.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run one verification pass on a vault.")
    p_run.add_argument("--vault", type=Path, default=Path("sample_vault"), help="Path to Markdown vault.")
    p_run.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")
    p_run.add_argument("--quiet", action="store_true", help="Disable live Rich dashboard.")
    p_run.add_argument(
        "--include-sidecars",
        action="store_true",
        help="Also inspect non-Markdown sidecar files (.txt, .eml, .html, .json, .csv).",
    )

    p_watch = sub.add_parser("watch", help="Watch a vault for changes or run on an interval.")
    p_watch.add_argument("--vault", type=Path, default=Path("sample_vault"), help="Path to Markdown vault.")
    p_watch.add_argument("--interval", type=int, default=30, help="Polling interval in seconds.")
    p_watch.add_argument("--max-cycles", type=int, default=None, help="Stop after N passes (optional).")
    p_watch.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")
    p_watch.add_argument("--quiet", action="store_true", help="Disable live Rich dashboard.")
    p_watch.add_argument(
        "--include-sidecars",
        action="store_true",
        help="Also inspect non-Markdown sidecar files (.txt, .eml, .html, .json, .csv).",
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
    p_rt.add_argument("--seed", type=int, default=42, help="Deterministic seed for attack mutators (default 42).")
    p_rt.add_argument("--max-runtime", type=int, default=180, help="Maximum runtime budget in seconds (default 180).")

    p_eval = sub.add_parser("eval", help="Run labeled verification and benign-firewall accuracy evaluation.")
    p_eval.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")
    p_eval.add_argument("--live", action="store_true", help="Run against configured live LLM provider.")
    p_eval.add_argument("--corpus", type=Path, default=None, help="Path to labeled eval corpus JSON.")
    p_eval.add_argument("--benign-dir", type=Path, default=None, help="Path to benign security notes folder.")
    p_eval.add_argument("--out", type=Path, default=None, help="Optional output JSON report path.")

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
        except Exception:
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
            fixtures_dir=Path.cwd() / "fixtures",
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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        config = Config.load(force_mock=args.mock)
        result = run_once(
            args.vault.resolve(),
            config,
            live_ui=not args.quiet,
            include_sidecars=args.include_sidecars,
        )
        print_run_summary(result)
        return 0

    if args.command == "watch":
        config = Config.load(force_mock=args.mock)
        summary = watch_vault(
            args.vault.resolve(),
            config,
            interval_seconds=args.interval,
            max_cycles=args.max_cycles,
            live_ui=not args.quiet,
            include_sidecars=args.include_sidecars,
        )
        print_watch_summary(summary)
        return 0

    if args.command == "replay":
        if args.reexecute:
            return _replay_reexecute(args.trace_file.resolve(), args.vault)
        print(format_trace_timeline(args.trace_file))
        return 0

    if args.command == "kill":
        host, port, token = _resolve_kill_target(args.token, args.port, Path.cwd())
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
                print(f"HTTP kill returned {resp.status_code}; falling back to STOP.flag.")
            except Exception as exc:
                print(f"HTTP kill unavailable ({exc}); writing STOP.flag.")
        Path("STOP.flag").write_text("stop\n", encoding="utf-8")
        print("Created STOP.flag.")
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
            seed=args.seed,
            max_runtime_seconds=args.max_runtime,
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


if __name__ == "__main__":
    sys.exit(main())
