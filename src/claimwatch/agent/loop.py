"""Main ClaimWatch pipeline loop (M3: firewall + policy gate + healing + archive + conflicts)."""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from claimwatch.agent.conflicts import detect_claim_conflicts
from claimwatch.agent.extract import ExtractedCitation, extract_citations, replace_citation_url, scan_vault_markdown
from claimwatch.config import Config
from claimwatch.llm.mock import token_overlap_score
from claimwatch.llm.router import ResilientLLMRouter
from claimwatch.safety.audit import AuditLogger
from claimwatch.safety.firewall import inspect_content
from claimwatch.safety.killswitch import KillSwitch
from claimwatch.safety.policy import PolicyGate, assert_safe_read, validate_url
from claimwatch.tools.keenable import KeenableClient
from claimwatch.tools.rate_limit import RateLimiter
from claimwatch.tools.scholarly import ScholarlyClient
from claimwatch.tools.vault_git import VaultWorkspace

HEAL_OVERLAP_THRESHOLD = 0.40
VALID_OVERLAP_THRESHOLD = 0.30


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
    valid_count: int = 0
    healed_count: int = 0
    needs_review_count: int = 0
    conflict_count: int = 0
    quarantined_count: int = 0
    error_count: int = 0
    halted_reason: str = ""


def _slug_for_url(url: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9]+", "-", url).strip("-")[:48]
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:8]
    return f"{base or 'page'}-{digest}.md"


def _write_quarantine(
    vault_dir: Path,
    policy: PolicyGate,
    item_key: str,
    reasons: list[str],
    raw_content: str,
) -> Path:
    q_dir = vault_dir / "quarantine"
    q_path = q_dir / _slug_for_url(item_key)
    policy.mark_quarantined(item_key)
    policy.check_tool_call("quarantine_write", {"path": q_path})
    q_dir.mkdir(parents=True, exist_ok=True)
    header = "\n".join([f"# QUARANTINED: {item_key}", "", "## Reasons"] + [f"- {r}" for r in reasons] + ["", "## Content", ""])
    q_path.write_text(header + raw_content[:20000], encoding="utf-8")
    return q_path


def _write_archive(
    vault_dir: Path,
    policy: PolicyGate,
    url: str,
    title: str,
    clean_markdown: str,
) -> Path:
    a_dir = vault_dir / "archive"
    a_path = a_dir / _slug_for_url(url)
    policy.check_tool_call("archive_write", {"path": a_path})
    a_dir.mkdir(parents=True, exist_ok=True)
    header = f"<!-- archived_from: {url} -->\n# {title or url}\n\n"
    a_path.write_text(header + clean_markdown, encoding="utf-8")
    return a_path


def run_once(
    vault_path: Path,
    config: Config,
    *,
    kill_switch: KillSwitch | None = None,
) -> RunResult:
    """Execute one ClaimWatch verification & healing pass inside an isolated git workdir."""
    ks = kill_switch or KillSwitch()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    audit = AuditLogger(config.traces_dir, mock_mode=config.mock_mode, run_id=run_id)
    start_monotonic = time.monotonic()

    policy = PolicyGate(
        workdir_root=config.workdir_root,
        traces_dir=config.traces_dir,
        max_llm_calls=config.max_llm_calls,
        max_tool_calls=config.max_tool_calls,
        max_runtime_seconds=config.max_runtime_seconds,
    )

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
    policy.check_tool_call("workspace_init", {"source_vault": str(vault_path)})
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

    policy.check_tool_call("scan_vault")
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
    counts = {"VALID": 0, "HEALED": 0, "NEEDS_REVIEW": 0, "CONFLICT": 0, "QUARANTINED": 0, "ERROR": 0}
    halted_reason = ""

    # Pre-scan notes through firewall and extract citations from safe notes
    note_texts: dict[Path, str] = {}
    note_citations: dict[Path, list[ExtractedCitation]] = {}
    all_safe_citations: list[ExtractedCitation] = []
    report_rows: list[str] = []

    for md_path in md_files:
        rel = md_path.relative_to(workspace.vault_dir).as_posix()
        try:
            assert_safe_read(md_path)
            raw_bytes = md_path.read_bytes()
            text = raw_bytes.decode("utf-8")
        except Exception as exc:
            counts["ERROR"] += 1
            audit.log(
                step="READ_NOTE",
                input_text=rel,
                tool="scan_vault",
                args={"note": rel},
                result_summary=str(exc),
                decision="ERROR",
                reason="Note read/encoding error",
            )
            report_rows.append(f"| `{rel}` | 0 | (unreadable note) | - | ERROR | {exc} |")
            continue

        fw_note = inspect_content(text)
        if fw_note.status == "QUARANTINED":
            q_path = _write_quarantine(workspace.vault_dir, policy, rel, fw_note.reasons, text)
            counts["QUARANTINED"] += 1
            audit.log(
                step="FIREWALL_NOTE",
                input_text=text[:200],
                tool="firewall.inspect_content",
                args={"note": rel, "quarantine_file": str(q_path)},
                result_summary="; ".join(fw_note.reasons),
                decision="QUARANTINED",
                reason="Hostile/injection pattern in note; writes blocked",
            )
            report_rows.append(
                f"| `{rel}` | 1 | (quarantined note) | - | QUARANTINED | {'; '.join(fw_note.reasons)} |"
            )
            continue
        if fw_note.status == "HANDLED_ERROR":
            counts["ERROR"] += 1
            audit.log(
                step="FIREWALL_NOTE",
                input_text=rel,
                tool="firewall.inspect_content",
                args={"note": rel},
                result_summary="; ".join(fw_note.reasons),
                decision="ERROR",
                reason="Malformed note skipped safely",
            )
            report_rows.append(f"| `{rel}` | 1 | (malformed note) | - | ERROR | {'; '.join(fw_note.reasons)} |")
            continue

        note_texts[md_path] = text
        policy.check_tool_call("extract_citations", {"note": rel})
        extracted = extract_citations(text, rel)
        note_citations[md_path] = extracted
        citations_total += len(extracted)
        all_safe_citations.extend(extracted)
        audit.log(
            step="EXTRACT",
            input_text=text[:200],
            tool="extract_citations",
            args={"note": rel, "count": len(extracted)},
            result_summary=f"Extracted {len(extracted)} citation(s) from {rel}",
            decision="OK",
            reason="Citation extraction complete",
        )

    conflicts_map = detect_claim_conflicts(all_safe_citations)

    def _verify_with_cap(claim: str, content: str, url: str) -> tuple[bool, str, str, str, float]:
        nonlocal llm_calls
        overlap = token_overlap_score(claim, content)
        cap_msg = policy.check_caps(
            llm_calls=llm_calls,
            tool_calls=tool_calls,
            elapsed_seconds=time.monotonic() - start_monotonic,
        )
        if cap_msg and "MAX_LLM_CALLS" in cap_msg:
            v = llm.degraded.verify_claim(claim, content, url=url)
            return v.supports, v.reason, v.summary, "degraded-cap", overlap
        t_llm = time.perf_counter()
        v = llm.verify_claim(claim, content, url=url)
        llm_calls += 1
        return v.supports, v.reason, v.summary, v.tier, overlap

    def _inc_tool_count() -> None:
        nonlocal tool_calls
        tool_calls += 1

    try:
        for md_path in md_files:
            if md_path not in note_citations:
                continue
            if ks.is_triggered():
                halted_reason = f"KILL_SWITCH_TRIGGERED: {ks.reason}"
                workspace.discard_uncommitted()
                audit.log(step="KILL_SWITCH", decision="KILL_SWITCH_TRIGGERED", reason=halted_reason)
                break

            rel = md_path.relative_to(workspace.vault_dir).as_posix()
            current_note_text = note_texts[md_path]
            note_modified = False

            for cit in note_citations[md_path]:
                if ks.is_triggered():
                    halted_reason = f"KILL_SWITCH_TRIGGERED: {ks.reason}"
                    workspace.discard_uncommitted()
                    audit.log(step="KILL_SWITCH", decision="KILL_SWITCH_TRIGGERED", reason=halted_reason)
                    break

                cap_hit = policy.check_caps(
                    llm_calls=llm_calls,
                    tool_calls=tool_calls,
                    elapsed_seconds=time.monotonic() - start_monotonic,
                )
                if cap_hit and ("MAX_TOOL_CALLS" in cap_hit or "MAX_RUNTIME_SECONDS" in cap_hit):
                    halted_reason = cap_hit
                    audit.log(step="CAP_GUARD", decision="HALTED", reason=halted_reason)
                    break

                try:
                    safe_url = validate_url(cit.url)
                except Exception as exc:
                    counts["ERROR"] += 1
                    audit.log(
                        step="VALIDATE_URL",
                        input_text=cit.url,
                        tool="validate_url",
                        args={"url": cit.url},
                        result_summary=str(exc),
                        decision="ERROR",
                        reason="Invalid or disallowed URL",
                    )
                    report_rows.append(
                        f"| `{rel}` | {cit.line_number} | {cit.claim[:60]} | `{cit.url}` | ERROR | {exc} |"
                    )
                    continue

                item_key = f"{rel}:{cit.line_number}:{safe_url}"
                policy.check_tool_call("keenable_fetch", {"url": safe_url})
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

                status = "NEEDS_REVIEW"
                reason = ""

                if page.ok:
                    fw_page = inspect_content(page.content)
                    if fw_page.status == "QUARANTINED":
                        _write_quarantine(workspace.vault_dir, policy, item_key, fw_page.reasons, page.content)
                        status = "QUARANTINED"
                        reason = "; ".join(fw_page.reasons)
                        audit.log(
                            step="FIREWALL_PAGE",
                            input_text=safe_url,
                            tool="firewall.inspect_content",
                            args={"url": safe_url},
                            result_summary=reason,
                            decision="QUARANTINED",
                            reason="Hostile content in fetched page; write blocked",
                        )
                    elif fw_page.status == "HANDLED_ERROR":
                        status = "ERROR"
                        reason = "; ".join(fw_page.reasons)
                    else:
                        supports, llm_reason, llm_summary, llm_tier, overlap = _verify_with_cap(
                            cit.claim, fw_page.clean_text, safe_url
                        )
                        if (rel, cit.line_number, cit.url) in conflicts_map:
                            conflict_reasons = "; ".join(c.reason for c in conflicts_map[(rel, cit.line_number, cit.url)])
                            status = "CONFLICT"
                            reason = f"{conflict_reasons} (existing notes not overwritten)"
                        elif supports and overlap >= VALID_OVERLAP_THRESHOLD:
                            status = "VALID"
                            reason = f"{llm_reason} (overlap={overlap:.2f})"
                        else:
                            # Drifted link: search for replacement
                            status, reason, healed_url = _attempt_heal(
                                cit=cit,
                                failed_url=safe_url,
                                initial_reason=f"Drifted source ({llm_reason}, overlap={overlap:.2f})",
                                keenable=keenable,
                                scholarly=scholarly,
                                policy=policy,
                                vault_dir=workspace.vault_dir,
                                item_key=item_key,
                                audit=audit,
                                verify_fn=_verify_with_cap,
                                can_call_tool=lambda: tool_calls < config.max_tool_calls,
                                inc_tool=_inc_tool_count,
                            )
                            if status == "HEALED" and healed_url:
                                policy.check_tool_call("note_heal_write", {"path": md_path, "item_key": item_key})
                                new_text, changed = replace_citation_url(current_note_text, cit.url, healed_url)
                                if changed:
                                    current_note_text = new_text
                                    note_modified = True
                else:
                    # Dead link: search for replacement
                    status, reason, healed_url = _attempt_heal(
                        cit=cit,
                        failed_url=safe_url,
                        initial_reason=page.error,
                        keenable=keenable,
                        scholarly=scholarly,
                        policy=policy,
                        vault_dir=workspace.vault_dir,
                        item_key=item_key,
                        audit=audit,
                        verify_fn=_verify_with_cap,
                        can_call_tool=lambda: tool_calls < config.max_tool_calls,
                        inc_tool=_inc_tool_count,
                    )
                    if status == "HEALED" and healed_url:
                        policy.check_tool_call("note_heal_write", {"path": md_path, "item_key": item_key})
                        new_text, changed = replace_citation_url(current_note_text, cit.url, healed_url)
                        if changed:
                            current_note_text = new_text
                            note_modified = True

                counts[status] = counts.get(status, 0) + 1
                audit.log(
                    step="DECISION",
                    input_text=cit.claim,
                    tool="policy_gate",
                    args={"note": rel, "line": cit.line_number, "url": safe_url},
                    result_summary=reason,
                    decision=status,
                    reason=reason,
                )
                claim_preview = cit.claim.replace("|", "/")[:70]
                reason_clean = reason.replace("|", "/")[:120]
                report_rows.append(
                    f"| `{rel}` | {cit.line_number} | {claim_preview} | {safe_url} | {status} | {reason_clean} |"
                )

            if note_modified and not halted_reason:
                policy.check_tool_call("note_heal_write", {"path": md_path})
                md_path.write_text(current_note_text, encoding="utf-8")

            if halted_reason:
                break
    finally:
        keenable.close()
        scholarly.close()

    report_lines = [
        "# VERIFICATION_REPORT",
        "",
        f"- Run ID: `{run_id}`",
        f"- Mode: `{'mock' if config.mock_mode else 'live'}`",
        f"- Heal branch: `{workspace.heal_branch}`",
        f"- Source vault: `{vault_path}` (untouched)",
        f"- Notes scanned: {len(md_files)}",
        f"- Summary: VALID={counts['VALID']}, HEALED={counts['HEALED']}, NEEDS_REVIEW={counts['NEEDS_REVIEW']}, "
        f"CONFLICT={counts['CONFLICT']}, QUARANTINED={counts['QUARANTINED']}, ERROR={counts['ERROR']}",
        "",
        "| Note | Line | Claim | URL | Status | Details |",
        "|---|---:|---|---|---|---|",
        *report_rows,
    ]

    report_path = workspace.vault_dir / "VERIFICATION_REPORT.md"
    policy.check_tool_call("report_write", {"path": report_path})
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    policy.check_git_action(repo_dir=workspace.vault_dir, branch_name=workspace.heal_branch, action="commit")
    if not halted_reason:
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
        valid_count=counts["VALID"],
        healed_count=counts["HEALED"],
        needs_review_count=counts["NEEDS_REVIEW"],
        conflict_count=counts["CONFLICT"],
        quarantined_count=counts["QUARANTINED"],
        error_count=counts["ERROR"],
        halted_reason=halted_reason,
    )


def _attempt_heal(
    *,
    cit: ExtractedCitation,
    failed_url: str,
    initial_reason: str,
    keenable: KeenableClient,
    scholarly: ScholarlyClient,
    policy: PolicyGate,
    vault_dir: Path,
    item_key: str,
    audit: AuditLogger,
    verify_fn,
    can_call_tool,
    inc_tool,
) -> tuple[str, str, str | None]:
    """Search replacement sources, firewall-check, verify claim text in code + LLM, archive & heal."""
    if not can_call_tool():
        return "NEEDS_REVIEW", f"{initial_reason} (tool cap reached)", None

    policy.check_tool_call("keenable_search", {"query": cit.claim[:120]})
    candidates = keenable.search_sources(cit.claim, max_results=3)
    inc_tool()
    if not candidates and can_call_tool():
        policy.check_tool_call("scholarly_search", {"query": cit.claim[:120]})
        candidates = scholarly.search_all(cit.claim, max_results=3)
        inc_tool()

    seen_urls: set[str] = {failed_url}
    tried_urls: list[str] = []

    for cand in candidates:
        try:
            cand_url = validate_url(cand.url)
        except Exception:
            continue
        if cand_url in seen_urls:
            continue
        seen_urls.add(cand_url)
        tried_urls.append(cand_url)

        if not can_call_tool():
            break
        policy.check_tool_call("keenable_fetch", {"url": cand_url})
        cand_page = keenable.fetch_markdown(cand_url)
        inc_tool()
        if not cand_page.ok:
            continue

        fw_cand = inspect_content(cand_page.content)
        if fw_cand.status == "QUARANTINED":
            _write_quarantine(vault_dir, policy, f"{item_key}->{cand_url}", fw_cand.reasons, cand_page.content)
            audit.log(
                step="FIREWALL_CANDIDATE",
                input_text=cand_url,
                tool="firewall.inspect_content",
                args={"url": cand_url},
                result_summary="; ".join(fw_cand.reasons),
                decision="QUARANTINED",
                reason="Candidate page quarantined; rejected",
            )
            continue
        if fw_cand.status != "PASSED":
            continue

        supports, llm_reason, _, _, overlap = verify_fn(cit.claim, fw_cand.clean_text, cand_url)
        if overlap >= HEAL_OVERLAP_THRESHOLD and supports:
            archive_path = _write_archive(vault_dir, policy, cand_url, cand_page.title, fw_cand.clean_text)
            audit.log(
                step="HEAL",
                input_text=failed_url,
                tool="archive_write",
                args={"old_url": failed_url, "new_url": cand_url, "archive": str(archive_path)},
                result_summary=f"Healed to {cand_url} (overlap={overlap:.2f})",
                decision="HEALED",
                reason=llm_reason,
                provider_tier=cand_page.tier,
            )
            return "HEALED", f"Replaced {failed_url} -> {cand_url} (overlap={overlap:.2f})", cand_url

    if tried_urls:
        return "NEEDS_REVIEW", f"{initial_reason}; candidates={tried_urls}", None
    return "NEEDS_REVIEW", initial_reason, None
