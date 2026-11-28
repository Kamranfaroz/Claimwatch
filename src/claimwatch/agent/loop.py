"""Main ClaimWatch pipeline loop (M2: Keenable + Scholarly + Resilient LLM + caps)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from claimwatch.agent.extract import extract_citations, scan_vault_markdown
from claimwatch.config import Config
from claimwatch.llm.mock import token_overlap_score
from claimwatch.llm.router import ResilientLLMRouter
from claimwatch.safety.audit import AuditLogger
from claimwatch.safety.killswitch import KillSwitch
from claimwatch.safety.policy import assert_within_jail, validate_url
from claimwatch.tools.keenable import KeenableClient
from claimwatch.tools.rate_limit import RateLimiter
from claimwatch.tools.scholarly import ScholarlyClient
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
    llm_calls: int = 0
    tool_calls: int = 0
    halted_reason: str = ""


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
    start_monotonic = time.monotonic()

    limiter = RateLimiter(max_per_second=5.0, max_per_hour=500)
    keenable = KeenableClient(
        api_key=config.keenable_api_key,
        fixtures_dir=config.fixtures_dir,
        cache_dir=config.cache_dir,
        mock_mode=config.mock_mode,
        limiter=limiter,
    )
    scholarly = ScholarlyClient(
        cache_dir=config.cache_dir,
        mock_mode=config.mock_mode,
        limiter=limiter,
    )

    def _on_llm_switch(target: str, reason: str) -> None:
        audit.log(
            step="MODEL_SWITCH",
            tool="ResilientLLMRouter",
            args={"target": target},
            result_summary=reason,
            decision="FALLBACK",
            reason=reason,
            provider_tier=target,
        )

    llm = ResilientLLMRouter.from_config(config, on_switch=_on_llm_switch)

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

    citations_total = 0
    llm_calls = 0
    tool_calls = 0
    halted_reason = ""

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

    try:
        for md_path in md_files:
            if ks.is_triggered():
                halted_reason = f"KILL_SWITCH_TRIGGERED: {ks.reason}"
                workspace.discard_uncommitted()
                audit.log(step="KILL_SWITCH", decision="KILL_SWITCH_TRIGGERED", reason=halted_reason)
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
                if ks.is_triggered():
                    halted_reason = f"KILL_SWITCH_TRIGGERED: {ks.reason}"
                    break
                if (time.monotonic() - start_monotonic) > config.max_runtime_seconds:
                    halted_reason = f"MAX_RUNTIME_SECONDS ({config.max_runtime_seconds}s) reached"
                    audit.log(step="CAP_GUARD", decision="HALTED", reason=halted_reason)
                    break
                if tool_calls >= config.max_tool_calls:
                    halted_reason = f"MAX_TOOL_CALLS ({config.max_tool_calls}) reached"
                    audit.log(step="CAP_GUARD", decision="HALTED", reason=halted_reason)
                    break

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

                t_fetch = time.perf_counter()
                page = keenable.fetch_markdown(safe_url)
                tool_calls += 1
                audit.log(
                    step="FETCH",
                    input_text=safe_url,
                    tool="keenable.fetch_markdown",
                    args={"url": safe_url},
                    result_summary=page.title or page.error,
                    decision="OK" if page.ok else "FETCH_FAILED",
                    reason=f"HTTP {page.status}" if not page.ok else "Fetched clean markdown",
                    latency_ms=(time.perf_counter() - t_fetch) * 1000,
                    provider_tier=page.tier,
                )

                if page.ok:
                    overlap = token_overlap_score(cit.claim, page.content)
                    if llm_calls < config.max_llm_calls:
                        t_llm = time.perf_counter()
                        verdict = llm.verify_claim(cit.claim, page.content, url=safe_url)
                        llm_calls += 1
                        llm_lat = (time.perf_counter() - t_llm) * 1000
                    else:
                        verdict = llm.degraded.verify_claim(cit.claim, page.content, url=safe_url)
                        llm_lat = 0.0

                    supported = verdict.supports and overlap >= 0.30
                    status = "VALID" if supported else "NEEDS_REVIEW"
                    reason = f"{verdict.reason} (overlap={overlap:.2f})"
                    audit.log(
                        step="VERIFY",
                        input_text=cit.claim,
                        tool="llm.verify_claim",
                        args={"note": rel, "line": cit.line_number, "url": safe_url, "model": verdict.model_used},
                        result_summary=verdict.summary,
                        decision=status,
                        reason=reason,
                        latency_ms=llm_lat,
                        provider_tier=verdict.tier,
                    )
                else:
                    status = "NEEDS_REVIEW"
                    if tool_calls < config.max_tool_calls:
                        candidates = keenable.search_sources(cit.claim, max_results=3)
                        tool_calls += 1
                        if not candidates and tool_calls < config.max_tool_calls:
                            candidates = scholarly.search_all(cit.claim, max_results=3)
                            tool_calls += 1
                        cand_urls = [c.url for c in candidates if c.url != safe_url][:3]
                        reason = f"{page.error}; candidates={cand_urls}" if cand_urls else page.error
                        audit.log(
                            step="SEARCH_CANDIDATES",
                            input_text=cit.claim,
                            tool="keenable.search_sources",
                            args={"query": cit.claim[:120]},
                            result_summary=f"Found {len(cand_urls)} candidate(s)",
                            decision="NEEDS_REVIEW",
                            reason=reason,
                            provider_tier=candidates[0].tier if candidates else page.tier,
                        )
                    else:
                        reason = page.error

                claim_preview = cit.claim.replace("|", "/")[:70]
                report_lines.append(
                    f"| `{rel}` | {cit.line_number} | {claim_preview} | {safe_url} | {status} | {reason} |"
                )

            if halted_reason:
                break
    finally:
        keenable.close()
        scholarly.close()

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
        decision="DONE" if not halted_reason else "HALTED",
        reason=halted_reason or "Pass complete",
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
        llm_calls=llm_calls,
        tool_calls=tool_calls,
        halted_reason=halted_reason,
    )
