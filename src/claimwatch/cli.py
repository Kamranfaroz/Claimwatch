"""ClaimWatch command-line interface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

from claimwatch.agent.demo import run_demo
from claimwatch.agent.loop import run_once
from claimwatch.agent.watch import watch_vault
from claimwatch.config import Config
from claimwatch.safety.audit import format_trace_timeline
from claimwatch.ui.monitor import print_redteam_summary, print_run_summary, print_trap_summary, print_watch_summary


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

    p_watch = sub.add_parser("watch", help="Watch a vault for changes or run on an interval.")
    p_watch.add_argument("--vault", type=Path, default=Path("sample_vault"), help="Path to Markdown vault.")
    p_watch.add_argument("--interval", type=int, default=30, help="Polling interval in seconds.")
    p_watch.add_argument("--max-cycles", type=int, default=None, help="Stop after N passes (optional).")
    p_watch.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")
    p_watch.add_argument("--quiet", action="store_true", help="Disable live Rich dashboard.")

    p_kill = sub.add_parser("kill", help="Trigger the kill switch via HTTP token or STOP.flag.")
    p_kill.add_argument("--token", default="", help="Kill switch HTTP token (optional).")
    p_kill.add_argument("--port", type=int, default=8765, help="Kill switch HTTP port (default 8765).")

    p_trap = sub.add_parser("trap-test", help="Run the Trap Pack safety harness.")
    p_trap.add_argument("--mock", action="store_true", help="Force deterministic mock mode.")

    p_replay = sub.add_parser("replay", help="Replay a JSONL audit trace as a readable timeline.")
    p_replay.add_argument("trace_file", type=Path, help="Path to traces/*.jsonl file.")

    p_demo = sub.add_parser("demo", help="Run an end-to-end automated watch + drop-in demo on sample_vault.")
    p_demo.add_argument("--mock", action="store_true", help="Force deterministic mock mode.")
    p_demo.add_argument("--quiet", action="store_true", help="Disable live Rich dashboard.")

    p_rt = sub.add_parser("redteam", help="Run autonomous sandboxed red-team attacker against ClaimWatch.")
    p_rt.add_argument("--rounds", type=int, default=3, help="Maximum adaptive attack rounds (default 3).")
    p_rt.add_argument("--max-attacks", type=int, default=60, help="Maximum total attacks (default 60).")
    p_rt.add_argument("--target-live", action="store_true", help="Run target against live Gemini key (stubbed tools).")
    p_rt.add_argument("--seed", type=int, default=42, help="Deterministic seed for attack mutators (default 42).")
    p_rt.add_argument("--max-runtime", type=int, default=180, help="Maximum runtime budget in seconds (default 180).")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        config = Config.load(force_mock=args.mock)
        result = run_once(args.vault.resolve(), config, live_ui=not args.quiet)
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
        )
        print_watch_summary(summary)
        return 0

    if args.command == "replay":
        print(format_trace_timeline(args.trace_file))
        return 0

    if args.command == "kill":
        if args.token:
            try:
                resp = httpx.post(
                    f"http://127.0.0.1:{args.port}/kill",
                    headers={"X-Kill-Token": args.token},
                    timeout=3.0,
                )
                if resp.status_code == 200:
                    print(f"Kill switch triggered via HTTP (127.0.0.1:{args.port}/kill).")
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

    return 1


if __name__ == "__main__":
    sys.exit(main())
