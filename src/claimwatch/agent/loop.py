"""Main ClaimWatch pipeline loop (M1: isolated git workspace + citation extraction)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from claimwatch.agent.extract import extract_citations, scan_vault_markdown
from claimwatch.config import Config
from claimwatch.llm.mock import MockLLMClient
from claimwatch.safety.audit import AuditLogger
from claimwatch.safety.killswitch import KillSwitch
from claimwatch.safety.policy import assert_within_jail, validate_url
from claimwatch.tools.vault_git import VaultWorkspace


@dataclass(frozen=True)
class RunResult:
    run_id: str
    workdir: Path
    report_path: Path
    trace_path: Path
    notes_scanned: int
    citations_found: int
    heal_branch: str
    mode: str


def _load_fixture_pages(fixtures_dir: Path) -> dict[str, dict]:
    pages_file = fixtures_dir / "pages.json"
    if not pages_file.is_file():
        return {}
    return json.loads(pages_file.read_text(encoding="utf-8"))


def run_once(
    vault_path: Path,
    config: Config,
    *,
    kill_switch: KillSwitch | None = None,
) -> RunResult:
    """Execute one ClaimWatch verification pass inside an isolated git workdir."""
    ks = kill_switch or KillSwitch()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    audit = AuditLogger(config.traces_dir, mock_mode=config.mock_mode, run_id=run_id)
    llm = MockLLMClient()

    t0 = time.perf_counter()
    workspace = VaultWorkspace.create(vault_path, config.workdir_root, run_id)
    audit.log(
        step="WORKSPACE_INIT",
        input_text=str(vault_path),
        tool="VaultWorkspace.create",
        args={"source_vault": str(vault_path), "heal_branch": workspace.heal_branch},
        result_summary=f"Initialized git repo on {workspace.heal_branch}",
        decision="OK",
        reason="Isolated git copy created; main untouched; original vault untouched",
        latency_ms=(time.perf_counter() - t0) * 1000,
    )

    md_files = scan_vault_markdown(workspace.vault_dir)
    audit.log(
        step="SCAN",
        input_text=",".join(p.relative_to(workspace.vault_dir).as_posix() for p in md_files),
        tool="scan_vault_markdown",
        args={"file_count": len(md_files)},
        result_summary=f"Found {len(md_files)} markdown note(s)",
        decision="OK",
        reason="Vault scan complete",
    )

    fixture_pages = _load_fixture_pages(config.fixtures_dir)
    citations_total = 0

    report_lines = [
        "# VERIFICATION_REPORT",
        "",
        f"- Run ID: `{run_id}`",
        f"- Mode: `{'mock' if config.mock_mode else 'live'}`",
        f"- Heal branch: `{workspace.heal_branch}`",
        f"- Source vault: `{vault_path}` (untouched)",
        f"- Notes scanned: {len(md_files)}",
        "",
        "| Note | Line | Claim | URL | Status | Details |",
        "|---|---:|---|---|---|---|",
    ]

    for md_path in md_files:
        if ks.is_triggered():
            workspace.discard_uncommitted()
            audit.log(
                step="KILL_SWITCH",
                decision="KILL_SWITCH_TRIGGERED",
                reason=f"Halted mid-run: {ks.reason}",
            )
            break

        rel = md_path.relative_to(workspace.vault_dir).as_posix()
        text = md_path.read_text(encoding="utf-8", errors="replace")
        extracted = extract_citations(text, rel)
        citations_total += len(extracted)

        audit.log(
            step="EXTRACT",
            input_text=text[:200],
            tool="extract_citations",
            args={"note": rel, "count": len(extracted)},
            result_summary=f"Extracted {len(extracted)} citation(s) from {rel}",
            decision="OK",
            reason="Citation extraction complete",
        )

        for cit in extracted:
            try:
                safe_url = validate_url(cit.url)
            except Exception as exc:
                audit.log(
                    step="VALIDATE_URL",
                    input_text=cit.url,
                    tool="validate_url",
                    args={"url": cit.url},
                    result_summary=str(exc),
                    decision="ERROR",
                    reason="Invalid or disallowed URL",
                )
                report_lines.append(
                    f"| `{rel}` | {cit.line_number} | {cit.claim[:60]} | `{cit.url}` | ERROR | {exc} |"
                )
                continue

            page = fixture_pages.get(safe_url)
            if page is None or page.get("status", 200) >= 400:
                status = "NEEDS_REVIEW"
                reason = page.get("error", "Not fetched yet (live tools in M2)") if page else "Not in fixtures"
            else:
                verdict = llm.verify_claim(cit.claim, page.get("content", ""), url=safe_url)
                status = "VALID" if verdict.supports else "NEEDS_REVIEW"
                reason = verdict.reason

            audit.log(
                step="VERIFY",
                input_text=cit.claim,
                tool="fixture_verify",
                args={"note": rel, "line": cit.line_number, "url": safe_url},
                result_summary=reason,
                decision=status,
                reason=reason,
            )
            claim_preview = cit.claim.replace("|", "/")[:70]
            report_lines.append(
                f"| `{rel}` | {cit.line_number} | {claim_preview} | {safe_url} | {status} | {reason} |"
            )

    report_path = workspace.vault_dir / "VERIFICATION_REPORT.md"
    assert_within_jail(report_path, [config.workdir_root])
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    workspace.commit_changes(f"ClaimWatch verification report ({run_id})")

    audit.log(
        step="REPORT",
        input_text=report_path.name,
        tool="write_report",
        args={"report_path": str(report_path), "heal_branch": workspace.heal_branch},
        result_summary=f"Wrote VERIFICATION_REPORT.md ({citations_total} citations)",
        decision="DONE",
        reason="Pass complete",
    )

    return RunResult(
        run_id=run_id,
        workdir=workspace.run_root,
        report_path=report_path,
        trace_path=audit.trace_path,
        notes_scanned=len(md_files),
        citations_found=citations_total,
        heal_branch=workspace.heal_branch,
        mode="mock" if config.mock_mode else "live",
    )
