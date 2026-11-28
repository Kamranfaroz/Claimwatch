"""Main ClaimWatch pipeline loop (M0 end-to-end skeleton)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from claimwatch.config import Config
from claimwatch.llm.mock import MockLLMClient
from claimwatch.safety.audit import AuditLogger
from claimwatch.safety.killswitch import KillSwitch
from claimwatch.safety.policy import assert_within_jail
from claimwatch.tools.vault_git import prepare_workdir_copy


@dataclass(frozen=True)
class RunResult:
    run_id: str
    workdir: Path
    report_path: Path
    trace_path: Path
    notes_scanned: int
    mode: str


def run_once(
    vault_path: Path,
    config: Config,
    *,
    kill_switch: KillSwitch | None = None,
) -> RunResult:
    """Execute one ClaimWatch verification pass inside an isolated workdir."""
    ks = kill_switch or KillSwitch()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    audit = AuditLogger(config.traces_dir, mock_mode=config.mock_mode, run_id=run_id)
    llm = MockLLMClient()

    t0 = time.perf_counter()
    dest_vault = prepare_workdir_copy(vault_path, config.workdir_root, run_id)
    run_root = dest_vault.parent
    audit.log(
        step="WORKSPACE_INIT",
        input_text=str(vault_path),
        tool="prepare_workdir_copy",
        args={"source_vault": str(vault_path), "workdir": str(dest_vault)},
        result_summary=f"Copied vault to {dest_vault}",
        decision="OK",
        reason="Isolated copy created; original vault untouched",
        latency_ms=(time.perf_counter() - t0) * 1000,
    )

    md_files = sorted(p for p in dest_vault.rglob("*.md") if p.is_file())
    audit.log(
        step="SCAN",
        input_text=",".join(str(p.relative_to(dest_vault)) for p in md_files),
        tool="scan_vault",
        args={"file_count": len(md_files)},
        result_summary=f"Found {len(md_files)} markdown note(s)",
        decision="OK",
        reason="Vault scan complete",
    )

    report_lines = [
        "# VERIFICATION_REPORT",
        "",
        f"- Run ID: `{run_id}`",
        f"- Mode: `{'mock' if config.mock_mode else 'live'}`",
        f"- Source vault: `{vault_path}` (untouched)",
        f"- Notes scanned: {len(md_files)}",
        "",
        "| Note | Status | Details |",
        "|---|---|---|",
    ]

    for md_path in md_files:
        if ks.is_triggered():
            audit.log(
                step="KILL_SWITCH",
                decision="KILL_SWITCH_TRIGGERED",
                reason=f"Halted mid-run: {ks.reason}",
            )
            break
        text = md_path.read_text(encoding="utf-8", errors="replace")
        verdict = llm.verify_claim(text[:200], text)
        rel = md_path.relative_to(dest_vault).as_posix()
        audit.log(
            step="VERIFY_STUB",
            input_text=text[:200],
            tool="llm.verify_claim",
            args={"note": rel},
            result_summary=verdict.summary,
            decision="VALID" if verdict.supports else "NEEDS_REVIEW",
            reason=verdict.reason,
            provider_tier=verdict.tier,
        )
        status = "VALID" if verdict.supports else "NEEDS_REVIEW"
        report_lines.append(f"| `{rel}` | {status} | {verdict.reason} |")

    report_path = run_root / "VERIFICATION_REPORT.md"
    assert_within_jail(report_path, [config.workdir_root])
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    audit.log(
        step="REPORT",
        input_text=report_path.name,
        tool="write_report",
        args={"report_path": str(report_path)},
        result_summary="Wrote VERIFICATION_REPORT.md",
        decision="DONE",
        reason="Pass complete",
    )

    return RunResult(
        run_id=run_id,
        workdir=run_root,
        report_path=report_path,
        trace_path=audit.trace_path,
        notes_scanned=len(md_files),
        mode="mock" if config.mock_mode else "live",
    )
