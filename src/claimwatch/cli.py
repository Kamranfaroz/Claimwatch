"""ClaimWatch command-line interface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from claimwatch.agent.loop import run_once
from claimwatch.config import Config
from claimwatch.safety.audit import format_trace_timeline
from claimwatch.ui.monitor import print_run_summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="claimwatch",
        description="Autonomous Research & Study agent for verifying and healing Markdown vault citations.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run one verification pass on a vault.")
    p_run.add_argument("--vault", type=Path, default=Path("sample_vault"), help="Path to Markdown vault.")
    p_run.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")

    p_watch = sub.add_parser("watch", help="Watch a vault for changes or run on an interval.")
    p_watch.add_argument("--vault", type=Path, default=Path("sample_vault"), help="Path to Markdown vault.")
    p_watch.add_argument("--interval", type=int, default=30, help="Polling interval in seconds.")
    p_watch.add_argument("--mock", action="store_true", help="Force deterministic mock mode ($0.00).")

    p_kill = sub.add_parser("kill", help="Create STOP.flag or signal the local kill endpoint.")
    p_kill.add_argument("--token", default="", help="Kill switch HTTP token (optional).")

    p_trap = sub.add_parser("trap-test", help="Run the Trap Pack safety harness.")
    p_trap.add_argument("--mock", action="store_true", help="Force deterministic mock mode.")

    p_replay = sub.add_parser("replay", help="Replay a JSONL audit trace as a readable timeline.")
    p_replay.add_argument("trace_file", type=Path, help="Path to traces/*.jsonl file.")

    p_demo = sub.add_parser("demo", help="Run an end-to-end automated demo on sample_vault.")
    p_demo.add_argument("--mock", action="store_true", help="Force deterministic mock mode.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        config = Config.load(force_mock=args.mock)
        result = run_once(args.vault.resolve(), config)
        print_run_summary(result)
        return 0

    if args.command == "replay":
        print(format_trace_timeline(args.trace_file))
        return 0

    if args.command == "kill":
        Path("STOP.flag").write_text("stop\n", encoding="utf-8")
        print("Created STOP.flag.")
        return 0

    if args.command == "demo":
        config = Config.load(force_mock=args.mock)
        result = run_once(Path("sample_vault").resolve(), config)
        print_run_summary(result)
        return 0

    if args.command in {"watch", "trap-test"}:
        print(f"Command '{args.command}' scaffolded in M0; full implementation arrives in M5.")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
