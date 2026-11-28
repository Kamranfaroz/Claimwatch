"""CLI / standalone entry point for the Trap Pack harness."""

from __future__ import annotations

from pathlib import Path

from claimwatch.safety.trap_runner import run_trap_pack

__all__ = ["run_trap_pack"]

if __name__ == "__main__":
    res = run_trap_pack(Path(__file__).resolve().parents[1])
    print(f"Trap Pack evaluated {res['total_inputs']} inputs: {res['summary']}")
