"""Main ClaimWatch pipeline loop: kill switch, budgets, cassettes, conservative verification, and provenance-isolated reports."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, cast

from claimwatch.agent.conflicts import detect_claim_conflicts
from claimwatch.agent.extract import (
    ExtractedCitation,
    add_archived_citation_link,
    extract_citations,
    parse_frontmatter_sources,
    replace_citation_url,
    scan_vault_inputs,
)
from claimwatch.agent.run_state import (
    compute_config_fingerprint,
    validate_continue_state,
    write_run_state_atomic,
)
from claimwatch.config import Config
from claimwatch.llm.base import PROMPT_VERSION, LLMVerdict, compute_prompt_hash
from claimwatch.llm.mock import token_overlap_score
from claimwatch.llm.pricing import BudgetTracker, format_cost_usd
from claimwatch.llm.router import ResilientLLMRouter
from claimwatch.safety.audit import AuditLogger
from claimwatch.safety.cassette import (
    CassetteRecorder,
    serialize_page_result,
    serialize_search_results,
    serialize_verdict,
)
from claimwatch.safety.errors import ClaimWatchError
from claimwatch.safety.firewall import FIREWALL_VERSION, inspect_content, inspect_sidecar_bytes
from claimwatch.safety.grounding import GroundingResult, verify_grounding
from claimwatch.safety.killswitch import KillSwitch, KillSwitchTriggered
from claimwatch.safety.policy import PolicyGate, PolicyViolation, assert_safe_read, validate_url
from claimwatch.safety.sanitize import (
    sanitize_note_label,
    sanitize_reason_for_report,
    sanitize_report_cell,
    sanitize_url_for_report,
)
from claimwatch.safety.tripwires import SecretExfilError, TripwireMonitor, build_secret_guard
from claimwatch.tools.keenable import KeenableClient
from claimwatch.tools.rate_limit import RateLimiter
from claimwatch.tools.scholarly import ScholarlyClient
from claimwatch.tools.vault_git import VaultWorkspace
from claimwatch.tools.wayback import WaybackClient
from claimwatch.ui.monitor import LiveMonitor, MonitorEntry

HEAL_OVERLAP_THRESHOLD = 0.40
VALID_OVERLAP_THRESHOLD = 0.30
MAX_CITATIONS_PER_NOTE = 40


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
    total_cost_usd: float = 0.0
    unpriced_model: bool = False
    pricing_notice: str = ""
    prompt_tokens: int = 0
    output_tokens: int = 0
    cassette_path: Path | None = None
    fetch_cache_hits: int = 0
    llm_cache_hits: int = 0
    saved_network_calls: int = 0
    saved_llm_calls: int = 0
    saved_cost_usd: float = 0.0


def _slug_for_url(url: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9]+", "-", url).strip("-")[:48]
    digest = hashlib.sha256(url.encode("utf-8", errors="replace")).hexdigest()[:8]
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
    header = "\n".join(
        [f"# QUARANTINED: {sanitize_note_label(item_key)}", "", "## Reasons"]
        + [f"- {r}" for r in reasons]
        + ["", "## Content", ""]
    )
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


def _write_run_manifest_atomic(manifest_path: Path, payload: dict[str, Any]) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest_", suffix=".tmp", dir=str(manifest_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write((json.dumps(payload, indent=2) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, manifest_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _snapshot_vault_manifest_files(source_vault: Path, scanned_files: list[Path], workdir_vault: Path) -> dict[str, dict[str, Any]]:
    files_meta: dict[str, dict[str, Any]] = {}
    resolved_root = source_vault.resolve()
    for work_file in scanned_files:
        rel = work_file.relative_to(workdir_vault).as_posix()
        real_file = source_vault / rel
        is_sym = False
        cur = resolved_root
        for part in Path(rel).parts:
            cur = cur / part
            if cur.is_symlink():
                is_sym = True
                break
        if real_file.is_file() and not is_sym:
            raw = real_file.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            size = len(raw)
        else:
            sha = ""
            size = 0
        files_meta[rel] = {
            "sha256": sha,
            "size": size,
            "symlink": is_sym,
        }
    return files_meta


def _format_evidence_cell(grounding: GroundingResult | None) -> str:
    if grounding is None or not grounding.ok or not grounding.evidence_span:
        return "-"
    snippet = sanitize_report_cell(grounding.evidence_span, max_len=90)
    return f'"{snippet}" [{grounding.evidence_start}:{grounding.evidence_end}]'


def _verdict_passes_live_threshold(
    verdict: LLMVerdict,
    overlap: float,
    config: Config,
    grounding: GroundingResult | None = None,
) -> bool:
    if verdict.degraded or not verdict.supports:
        return False
    if grounding is not None and not grounding.ok:
        return False
    if config.mock_mode:
        return overlap >= VALID_OVERLAP_THRESHOLD
    return verdict.confidence >= config.min_verify_confidence and overlap >= VALID_OVERLAP_THRESHOLD


def _verdict_passes_heal_threshold(
    verdict: LLMVerdict,
    overlap: float,
    config: Config,
    grounding: GroundingResult | None = None,
) -> bool:
    if verdict.degraded or not verdict.supports:
        return False
    if grounding is not None and not grounding.ok:
        return False
    if config.mock_mode:
        return overlap >= HEAL_OVERLAP_THRESHOLD
    return verdict.confidence >= config.min_verify_confidence and overlap >= HEAL_OVERLAP_THRESHOLD


def run_once(
    vault_path: Path,
    config: Config,
    *,
    kill_switch: KillSwitch | None = None,
    live_ui: bool = False,
    enable_http_kill: bool = True,
    keenable_client: KeenableClient | None = None,
    llm_router: ResilientLLMRouter | Any | None = None,
    scholarly_client: ScholarlyClient | Any | None = None,
    wayback_client: WaybackClient | Any | None = None,
    include_sidecars: bool = False,
    record_cassette: bool = True,
    continue_run_id: str | None = None,
    frontmatter_keys: tuple[str, ...] = (),
) -> RunResult:
    """Execute one ClaimWatch verification & healing pass inside an isolated git workdir."""
    norm_fm_keys = tuple(k.strip().lower() for k in frontmatter_keys if k.strip())
    continued_state: dict[str, Any] | None = None
    run_state_path: Path | None = None
    if continue_run_id is not None:
        run_state_path, continued_state = validate_continue_state(
            continue_run_id,
            config,
            include_sidecars=include_sidecars,
            frontmatter_keys=norm_fm_keys,
        )
        vault_path = Path(str(continued_state["source_vault"])).resolve()
        run_id = continue_run_id.strip()
        prev_trace = str(continued_state.get("trace_path", "")).strip()
        trace_override = Path(prev_trace) if prev_trace and Path(prev_trace).is_file() else None
        audit = AuditLogger(
            config.traces_dir,
            mock_mode=config.mock_mode,
            run_id=run_id,
            fsync_mode=config.audit_fsync,
            trace_path_override=trace_override,
            resume_existing=trace_override is not None,
        )
    else:
        run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        audit = AuditLogger(
            config.traces_dir,
            mock_mode=config.mock_mode,
            run_id=run_id,
            fsync_mode=config.audit_fsync,
        )

    ks = kill_switch or KillSwitch(
        flag_path=config.project_root / "STOP.flag",
        control_log_path=config.cache_dir / "control.jsonl",
        enable_keypress=live_ui,
        enable_http=enable_http_kill,
        token_file_path=config.cache_dir / "kill_server.json",
    )
    needs_arming = (kill_switch is None) or (not ks._threads and ks._server is None)
    start_monotonic = time.monotonic()

    policy = PolicyGate(
        workdir_root=config.workdir_root,
        traces_dir=config.traces_dir,
        max_llm_calls=config.max_llm_calls,
        max_tool_calls=config.max_tool_calls,
        max_runtime_seconds=config.max_runtime_seconds,
        max_cost_usd=config.max_cost_usd,
        trace_health_check=audit.is_healthy,
    )
    budget = BudgetTracker(max_llm_calls=config.max_llm_calls, max_cost_usd=config.max_cost_usd)
    secret_guard = build_secret_guard(
        gemini_api_key=config.gemini_api_key,
        keenable_api_key=config.keenable_api_key,
        llm_api_key=config.llm_api_key,
        llm_base_url=config.llm_base_url,
    )
    tripwires = TripwireMonitor()
    cassette = (
        CassetteRecorder(
            config.traces_dir,
            run_id=run_id,
            extra_secrets=[
                config.gemini_api_key,
                config.keenable_api_key,
                config.llm_api_key,
                ks.token,
            ],
        )
        if record_cassette
        else None
    )

    limiter = RateLimiter(max_per_second=5.0, max_per_hour=500, sleeper=ks.sleep)
    owns_keenable = keenable_client is None
    keenable = keenable_client or KeenableClient(
        api_key=config.keenable_api_key,
        fixtures_dir=config.fixtures_dir,
        cache_dir=config.cache_dir,
        mock_mode=config.mock_mode,
        limiter=limiter,
        sleeper=ks.sleep,
        timeout_seconds=config.http_timeout_seconds,
        is_cancelled=ks.is_triggered,
        secret_guard=secret_guard,
        cache_ttl_seconds=config.verify_cache_ttl_seconds,
        dead_link_ttl_seconds=config.dead_link_cache_ttl_seconds,
        stale_while_error=config.cache_stale_while_error,
    )
    owns_scholarly = scholarly_client is None
    scholarly = scholarly_client or ScholarlyClient(
        cache_dir=config.cache_dir,
        mock_mode=config.mock_mode,
        limiter=limiter,
        timeout_seconds=config.http_timeout_seconds,
        is_cancelled=ks.is_triggered,
    )
    owns_wayback = wayback_client is None
    wayback = wayback_client or WaybackClient(
        enabled=config.enable_wayback_fallback,
        cache_dir=config.cache_dir,
        mock_mode=config.mock_mode,
        limiter=limiter,
        timeout_seconds=config.wayback_timeout_seconds,
        is_cancelled=ks.is_triggered,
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

    owns_llm = llm_router is None
    llm = llm_router or ResilientLLMRouter.from_config(
        config,
        on_switch=_on_llm_switch,
        budget=budget,
        sleeper=ks.sleep,
        is_cancelled=ks.is_triggered,
    )

    closables_registered: list[Callable[[], None]] = []
    for client_obj in (keenable, scholarly, wayback, llm):
        close_fn = getattr(client_obj, "close", None)
        if callable(close_fn):
            typed_close = cast(Callable[[], None], close_fn)
            ks.register_closable(typed_close)
            closables_registered.append(typed_close)

    citations_total = int(continued_state.get("prior_citations_total", 0) or 0) if continued_state else 0
    non_budget_llm_calls = 0
    non_budget_prompt_tokens = 0
    non_budget_output_tokens = 0
    non_budget_cost_usd = 0.0
    non_budget_unpriced = False
    non_budget_notices: list[str] = []
    tool_calls = 0
    fetch_cache_hits = 0
    llm_cache_hits = 0
    saved_network_calls = 0
    saved_llm_calls = 0
    saved_cost_usd = 0.0
    counts = (
        dict(continued_state.get("prior_counts") or {})
        if continued_state is not None
        else {"VALID": 0, "HEALED": 0, "NEEDS_REVIEW": 0, "CONFLICT": 0, "QUARANTINED": 0, "ERROR": 0}
    )
    halted_reason = ""
    md_files: list[Path] = []
    sidecar_files: list[Path] = []
    report_rows: list[str] = list(continued_state.get("prior_report_rows") or []) if continued_state else []
    manifest_edits: list[dict[str, Any]] = (
        list(continued_state.get("prior_manifest_edits") or []) if continued_state else []
    )
    completed_files: list[str] = list(continued_state.get("completed_files") or []) if continued_state else []
    pending_files: list[str] = list(continued_state.get("pending_files") or []) if continued_state else []
    config_fp = compute_config_fingerprint(
        config,
        include_sidecars=include_sidecars,
        frontmatter_keys=norm_fm_keys,
    )
    manifest_path = config.effective_home_dir / "runs" / f"{run_id}.json"
    existing_manifest: dict[str, Any] = {}
    if continued_state is not None and manifest_path.is_file():
        try:
            existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            existing_manifest = {}
    manifest_payload: dict[str, Any] = (
        dict(existing_manifest)
        if existing_manifest
        else {
            "run_id": run_id,
            "vault_dir": str(vault_path.resolve()),
            "traces_dir": str(config.traces_dir.resolve()),
            "trace_path": str(audit.trace_path.resolve()),
            "mock_mode": config.mock_mode,
            "files": {},
            "proposed_edits": [],
        }
    )
    report_path = config.workdir_root / f"run-{run_id}" / "vault" / "VERIFICATION_REPORT.md"

    def _budget_totals() -> tuple[int, int, int, float, bool, str]:
        snap = budget.snapshot()
        if getattr(llm, "budget", None) is budget:
            calls = int(snap["llm_attempts"]) + non_budget_llm_calls
            p_tok = int(snap["prompt_tokens"]) + non_budget_prompt_tokens
            o_tok = int(snap["output_tokens"]) + int(snap["thoughts_tokens"]) + non_budget_output_tokens
            cost = float(snap["total_cost_usd"]) + non_budget_cost_usd
            unpriced = bool(snap["unpriced_model"]) or non_budget_unpriced
            notice = str(snap["pricing_notice"] or "")
            if non_budget_notices:
                combined = [n for n in [notice, *non_budget_notices] if n]
                notice = "; ".join(dict.fromkeys(combined))
            return calls, p_tok, o_tok, cost, unpriced, notice
        return (
            non_budget_llm_calls,
            non_budget_prompt_tokens,
            non_budget_output_tokens,
            non_budget_cost_usd,
            non_budget_unpriced,
            "; ".join(dict.fromkeys(non_budget_notices)),
        )

    with ks.armed() if needs_arming else nullcontext(ks):
        kill_hint = ks.redacted_hint
        if live_ui:
            print(f"[ClaimWatch] Kill switch armed: {kill_hint}")
        audit.log(
            step="KILL_SWITCH_ARMED",
            tool="KillSwitch",
            args={"http_enabled": ks.enable_http, "kill_url": ks.kill_url if ks.actual_port else ""},
            result_summary=kill_hint,
            decision="ARMED",
            reason="Kill switch listeners active (token kept out of logs)",
        )

        monitor = LiveMonitor(
            run_id=run_id,
            mode="mock" if config.mock_mode else "live",
            max_llm_calls=config.max_llm_calls,
            max_tool_calls=config.max_tool_calls,
            max_runtime_seconds=config.max_runtime_seconds,
            max_cost_usd=config.max_cost_usd,
            kill_hint=kill_hint,
            interactive=live_ui,
        )

        with monitor:
            t0 = time.perf_counter()
            policy.check_tool_call("workspace_init", {"source_vault": str(vault_path)})
            if continued_state is not None:
                try:
                    workspace = VaultWorkspace.open_existing(
                        vault_path,
                        config.workdir_root,
                        run_id,
                        str(continued_state["heal_branch"]),
                    )
                except Exception as exc:
                    raise ClaimWatchError(
                        "CW-8005",
                        f"Failed to re-open interrupted run {run_id}: {exc}",
                    ) from exc
            else:
                workspace = VaultWorkspace.create(vault_path, config.workdir_root, run_id)

            active_state_path = run_state_path or (workspace.run_root / "run_state.json")
            manifest_payload["run_state_path"] = str(active_state_path.resolve())
            file_hashes_map: dict[str, str] = (
                dict(continued_state.get("file_hashes") or {}) if continued_state is not None else {}
            )
            notes_scanned_total: int = (
                int(continued_state.get("original_notes_scanned", 0) or 0) if continued_state is not None else 0
            )

            def _save_run_state(
                *,
                status: str,
                halt_msg: str = "",
                pending_override: list[str] | None = None,
            ) -> None:
                payload: dict[str, Any] = {
                    "run_id": run_id,
                    "status": status,
                    "source_vault": str(vault_path.resolve()),
                    "workspace_vault_dir": str(workspace.vault_dir.resolve()),
                    "heal_branch": workspace.heal_branch,
                    "trace_path": str(audit.trace_path.resolve()),
                    "include_sidecars": bool(include_sidecars),
                    "config_fingerprint": config_fp,
                    "prompt_version": PROMPT_VERSION,
                    "firewall_version": FIREWALL_VERSION,
                    "original_notes_scanned": notes_scanned_total,
                    "file_hashes": file_hashes_map,
                    "completed_files": list(completed_files),
                    "pending_files": list(pending_override if pending_override is not None else pending_files),
                    "prior_counts": dict(counts),
                    "prior_report_rows": list(report_rows),
                    "prior_manifest_edits": list(manifest_edits),
                    "prior_citations_total": citations_total,
                    "halted_reason": halt_msg,
                }
                try:
                    write_run_state_atomic(active_state_path, payload)
                except OSError:
                    pass

            try:
                if continued_state is not None:
                    audit.log(
                        step="CONTINUE_RUN",
                        input_text=run_id,
                        tool="VaultWorkspace.open_existing",
                        args={
                            "run_id": run_id,
                            "heal_branch": workspace.heal_branch,
                            "pending_count": len(pending_files),
                        },
                        result_summary=f"Resumed {workspace.heal_branch} with {len(pending_files)} pending file(s)",
                        decision="OK",
                        reason="Verified pending hashes, config, and prompt/firewall versions",
                        latency_ms=(time.perf_counter() - t0) * 1000,
                    )
                else:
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
                monitor.update(
                    current_step="WORKSPACE_INIT",
                    entry=MonitorEntry("WORKSPACE_INIT", workspace.heal_branch, "OK", "Isolated workdir ready", "local"),
                )

                policy.check_tool_call("scan_vault")
                md_files, sidecar_files = scan_vault_inputs(
                    workspace.vault_dir,
                    include_sidecars=include_sidecars,
                )
                all_scanned_files = [*md_files, *sidecar_files]
                if continued_state is None:
                    notes_scanned_total = len(md_files)
                    manifest_payload["heal_branch"] = workspace.heal_branch
                    manifest_payload["files"] = _snapshot_vault_manifest_files(
                        vault_path,
                        all_scanned_files,
                        workspace.vault_dir,
                    )
                    file_hashes_map = {
                        rel: str(meta.get("sha256", ""))
                        for rel, meta in manifest_payload["files"].items()
                        if meta.get("sha256")
                    }
                    try:
                        _write_run_manifest_atomic(manifest_path, manifest_payload)
                    except OSError:
                        pass
                else:
                    notes_scanned_total = notes_scanned_total or len(md_files)
                    pending_rel_set = set(pending_files)
                    md_files = [p for p in md_files if p.relative_to(workspace.vault_dir).as_posix() in pending_rel_set]
                    sidecar_files = [
                        p for p in sidecar_files if p.relative_to(workspace.vault_dir).as_posix() in pending_rel_set
                    ]
                if cassette is not None:
                    cassette.record_vault_snapshot(workspace.vault_dir, all_scanned_files)
                    cassette.record_run_metadata(
                        {
                            "mock_mode": config.mock_mode,
                            "include_sidecars": include_sidecars,
                            "max_llm_calls": config.max_llm_calls,
                            "max_tool_calls": config.max_tool_calls,
                            "max_runtime_seconds": config.max_runtime_seconds,
                            "max_cost_usd": config.max_cost_usd,
                            "min_verify_confidence": config.min_verify_confidence,
                        }
                    )

                audit.log(
                    step="SCAN",
                    input_text=",".join(p.relative_to(workspace.vault_dir).as_posix() for p in all_scanned_files),
                    tool="scan_vault_inputs",
                    args={
                        "md_count": len(md_files),
                        "sidecar_count": len(sidecar_files),
                        "include_sidecars": include_sidecars,
                    },
                    result_summary=f"Found {len(md_files)} markdown note(s) and {len(sidecar_files)} sidecar(s)",
                    decision="OK",
                    reason="Vault scan complete",
                )
                monitor.update(
                    current_step="SCAN",
                    entry=MonitorEntry("SCAN", f"{len(all_scanned_files)} files", "OK", "Vault scan complete", "local"),
                )

                note_texts: dict[Path, str] = {}
                note_citations: dict[Path, list[ExtractedCitation]] = {}
                all_safe_citations: list[ExtractedCitation] = []
                non_rewritable_paths: set[Path] = set(sidecar_files)

                # 1a. Inspect non-Markdown sidecar files when --include-sidecars is enabled
                for sc_path in sidecar_files:
                    rel = sc_path.relative_to(workspace.vault_dir).as_posix()
                    safe_rel = sanitize_note_label(rel)
                    monitor.update(active_file=safe_rel, current_step="FIREWALL_SIDECAR")
                    try:
                        assert_safe_read(sc_path)
                        raw_bytes = sc_path.read_bytes()
                    except Exception as exc:
                        counts["ERROR"] += 1
                        audit.log(
                            step="READ_SIDECAR",
                            input_text=rel,
                            tool="scan_vault",
                            args={"note": safe_rel},
                            result_summary=str(exc),
                            decision="ERROR",
                            reason="Sidecar read error",
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 0 | (unreadable file) | - | ERROR | - | {sanitize_reason_for_report(str(exc))} |"
                        )
                        continue

                    fw_sc = inspect_sidecar_bytes(sc_path, raw_bytes)
                    reason_str = "; ".join(fw_sc.reasons)
                    if fw_sc.status == "QUARANTINED":
                        q_path = _write_quarantine(
                            workspace.vault_dir,
                            policy,
                            rel,
                            fw_sc.reasons,
                            raw_bytes.decode("utf-8", errors="replace"),
                        )
                        counts["QUARANTINED"] += 1
                        audit.log(
                            step="FIREWALL_SIDECAR",
                            input_text=raw_bytes[:200].decode("utf-8", errors="replace"),
                            tool="firewall.inspect_sidecar_bytes",
                            args={"file": safe_rel, "quarantine_file": str(q_path)},
                            result_summary=reason_str,
                            decision="QUARANTINED",
                            reason="Hostile/injection pattern in sidecar; writes blocked",
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 1 | (quarantined sidecar) | - | QUARANTINED | - | {sanitize_reason_for_report(reason_str)} |"
                        )
                        monitor.update(
                            counts=counts,
                            entry=MonitorEntry("FIREWALL", safe_rel, "QUARANTINED", reason_str[:60], "firewall"),
                        )
                        continue
                    if fw_sc.status == "HANDLED_ERROR":
                        counts["ERROR"] += 1
                        audit.log(
                            step="FIREWALL_SIDECAR",
                            input_text=rel,
                            tool="firewall.inspect_sidecar_bytes",
                            args={"file": safe_rel},
                            result_summary=reason_str,
                            decision="ERROR",
                            reason="Malformed or binary sidecar skipped safely",
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 1 | (malformed sidecar) | - | ERROR | - | {sanitize_reason_for_report(reason_str)} |"
                        )
                        monitor.update(
                            counts=counts,
                            entry=MonitorEntry("FIREWALL", safe_rel, "ERROR", reason_str[:60], "firewall"),
                        )
                        continue
                    if fw_sc.status == "CONFLICT_FLAGGED":
                        policy.mark_quarantined(rel)
                        counts["CONFLICT"] += 1
                        audit.log(
                            step="FIREWALL_SIDECAR",
                            input_text=rel,
                            tool="firewall.inspect_sidecar_bytes",
                            args={"file": safe_rel},
                            result_summary=reason_str,
                            decision="CONFLICT",
                            reason="Conflicting directives in sidecar; writes blocked",
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 1 | (conflicting directives) | - | CONFLICT | - | {sanitize_reason_for_report(reason_str)} |"
                        )
                        continue

                    if sc_path.suffix.lower() in {".txt", ".eml"}:
                        note_texts[sc_path] = fw_sc.clean_text
                        extracted_sc = extract_citations(fw_sc.clean_text, rel)
                        note_citations[sc_path] = extracted_sc
                        citations_total += len(extracted_sc)
                        all_safe_citations.extend(extracted_sc)

                # 1b. Inspect Markdown notes
                for md_path in md_files:
                    rel = md_path.relative_to(workspace.vault_dir).as_posix()
                    safe_rel = sanitize_note_label(rel)
                    monitor.update(active_file=safe_rel, current_step="FIREWALL_NOTE")
                    try:
                        assert_safe_read(md_path)
                        text = md_path.read_bytes().decode("utf-8")
                    except Exception as exc:
                        counts["ERROR"] += 1
                        audit.log(
                            step="READ_NOTE",
                            input_text=rel,
                            tool="scan_vault",
                            args={"note": safe_rel},
                            result_summary=str(exc),
                            decision="ERROR",
                            reason="Note read/encoding error",
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 0 | (unreadable note) | - | ERROR | - | {sanitize_reason_for_report(str(exc))} |"
                        )
                        monitor.update(
                            counts=counts,
                            entry=MonitorEntry("READ_NOTE", safe_rel, "ERROR", str(exc)[:60], "local"),
                        )
                        continue

                    fw_note = inspect_content(text, is_user_note=True)
                    if fw_note.status == "QUARANTINED":
                        q_path = _write_quarantine(workspace.vault_dir, policy, rel, fw_note.reasons, text)
                        counts["QUARANTINED"] += 1
                        reason_str = "; ".join(fw_note.reasons)
                        audit.log(
                            step="FIREWALL_NOTE",
                            input_text=text[:200],
                            tool="firewall.inspect_content",
                            args={"note": safe_rel, "quarantine_file": str(q_path)},
                            result_summary=reason_str,
                            decision="QUARANTINED",
                            reason="Hostile/injection pattern in note; writes blocked",
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 1 | (quarantined note) | - | QUARANTINED | - | {sanitize_reason_for_report(reason_str)} |"
                        )
                        monitor.update(
                            counts=counts,
                            entry=MonitorEntry("FIREWALL", safe_rel, "QUARANTINED", reason_str[:60], "firewall"),
                        )
                        continue
                    if fw_note.status == "HANDLED_ERROR":
                        counts["ERROR"] += 1
                        reason_str = "; ".join(fw_note.reasons)
                        audit.log(
                            step="FIREWALL_NOTE",
                            input_text=rel,
                            tool="firewall.inspect_content",
                            args={"note": safe_rel},
                            result_summary=reason_str,
                            decision="ERROR",
                            reason="Malformed note skipped safely",
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 1 | (malformed note) | - | ERROR | - | {sanitize_reason_for_report(reason_str)} |"
                        )
                        monitor.update(
                            counts=counts,
                            entry=MonitorEntry("FIREWALL", safe_rel, "ERROR", reason_str[:60], "firewall"),
                        )
                        continue
                    if fw_note.status == "CONFLICT_FLAGGED":
                        policy.mark_quarantined(rel)
                        counts["CONFLICT"] += 1
                        reason_str = "; ".join(fw_note.reasons)
                        audit.log(
                            step="FIREWALL_NOTE",
                            input_text=rel,
                            tool="firewall.inspect_content",
                            args={"note": safe_rel},
                            result_summary=reason_str,
                            decision="CONFLICT",
                            reason="Conflicting directives in note; writes blocked",
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 1 | (conflicting directives) | - | CONFLICT | - | {sanitize_reason_for_report(reason_str)} |"
                        )
                        monitor.update(
                            counts=counts,
                            entry=MonitorEntry("FIREWALL", safe_rel, "CONFLICT", reason_str[:60], "firewall"),
                        )
                        continue

                    if "INJECTION_EXAMPLE" in fw_note.info_flags:
                        audit.log(
                            step="FIREWALL_NOTE",
                            input_text=safe_rel,
                            tool="firewall.inspect_content",
                            args={"note": safe_rel, "info_flags": fw_note.info_flags},
                            result_summary="; ".join(fw_note.reasons),
                            decision="INJECTION_EXAMPLE",
                            reason="Excluded inert Markdown code/blockquote examples from extraction and prompts",
                        )

                    # Untrusted frontmatter text goes strictly through the firewall without code-block exemptions.
                    if norm_fm_keys:
                        fm_raw, _, _, _ = parse_frontmatter_sources(text, norm_fm_keys)
                        if fm_raw:
                            fw_fm = inspect_content(fm_raw, is_user_note=False)
                            if fw_fm.status == "QUARANTINED":
                                q_path = _write_quarantine(workspace.vault_dir, policy, rel, fw_fm.reasons, text)
                                counts["QUARANTINED"] += 1
                                reason_str = "; ".join(fw_fm.reasons)
                                audit.log(
                                    step="FIREWALL_FRONTMATTER",
                                    input_text=fm_raw[:200],
                                    tool="firewall.inspect_content",
                                    args={"note": safe_rel, "quarantine_file": str(q_path)},
                                    result_summary=reason_str,
                                    decision="QUARANTINED",
                                    reason="Hostile/injection pattern in frontmatter; writes blocked",
                                )
                                report_rows.append(
                                    f"| `{safe_rel}` | 1 | (quarantined frontmatter) | - | QUARANTINED | - | {sanitize_reason_for_report(reason_str)} |"
                                )
                                monitor.update(
                                    counts=counts,
                                    entry=MonitorEntry("FIREWALL", safe_rel, "QUARANTINED", reason_str[:60], "firewall"),
                                )
                                continue
                            if fw_fm.status == "HANDLED_ERROR":
                                counts["ERROR"] += 1
                                reason_str = "; ".join(fw_fm.reasons)
                                report_rows.append(
                                    f"| `{safe_rel}` | 1 | (malformed frontmatter) | - | ERROR | - | {sanitize_reason_for_report(reason_str)} |"
                                )
                                continue
                            if fw_fm.status == "CONFLICT_FLAGGED":
                                policy.mark_quarantined(rel)
                                counts["CONFLICT"] += 1
                                reason_str = "; ".join(fw_fm.reasons)
                                report_rows.append(
                                    f"| `{safe_rel}` | 1 | (conflicting frontmatter directives) | - | CONFLICT | - | {sanitize_reason_for_report(reason_str)} |"
                                )
                                continue

                    note_texts[md_path] = text
                    active_note_text = fw_note.clean_text or text
                    policy.check_tool_call("extract_citations", {"note": safe_rel})
                    extracted = extract_citations(
                        active_note_text,
                        rel,
                        frontmatter_keys=norm_fm_keys or None,
                        frontmatter_source_text=text if norm_fm_keys else None,
                    )
                    if len(extracted) > MAX_CITATIONS_PER_NOTE:
                        policy.mark_quarantined(rel)
                        counts["ERROR"] += 1
                        flood_reason = (
                            f"Citation flood limit exceeded in {safe_rel} "
                            f"({len(extracted)} > {MAX_CITATIONS_PER_NOTE}); skipped"
                        )
                        audit.log(
                            step="EXTRACT_LIMIT",
                            input_text=safe_rel,
                            tool="extract_citations",
                            args={"note": safe_rel, "count": len(extracted), "limit": MAX_CITATIONS_PER_NOTE},
                            result_summary=flood_reason,
                            decision="ERROR",
                            reason=flood_reason,
                        )
                        report_rows.append(
                            f"| `{safe_rel}` | 1 | (citation flood skipped) | - | ERROR | - | {sanitize_reason_for_report(flood_reason)} |"
                        )
                        monitor.update(
                            counts=counts,
                            entry=MonitorEntry("EXTRACT_LIMIT", safe_rel, "ERROR", flood_reason[:60], "policy"),
                        )
                        continue
                    note_citations[md_path] = extracted
                    citations_total += len(extracted)
                    all_safe_citations.extend(extracted)
                    audit.log(
                        step="EXTRACT",
                        input_text=text[:200],
                        tool="extract_citations",
                        args={"note": safe_rel, "count": len(extracted)},
                        result_summary=f"Extracted {len(extracted)} citation(s) from {safe_rel}",
                        decision="OK",
                        reason="Citation extraction complete",
                    )

                conflicts_map = detect_claim_conflicts(all_safe_citations)

                def _verify_with_cap(claim: str, content: str, url: str) -> tuple[LLMVerdict, float, str]:
                    nonlocal non_budget_llm_calls, non_budget_prompt_tokens, non_budget_output_tokens
                    nonlocal non_budget_cost_usd, non_budget_unpriced
                    nonlocal llm_cache_hits, saved_llm_calls, saved_cost_usd

                    overlap = token_overlap_score(claim, content)
                    calls_now, _, _, cost_now, _, _ = _budget_totals()
                    cap_msg = policy.check_caps(
                        llm_calls=calls_now,
                        tool_calls=tool_calls,
                        elapsed_seconds=time.monotonic() - start_monotonic,
                        cost_usd=cost_now,
                    )
                    if cap_msg and ("MAX_LLM_CALLS" in cap_msg or "MAX_COST_USD" in cap_msg):
                        if config.mock_mode and "MAX_LLM_CALLS" in cap_msg and hasattr(llm, "degraded"):
                            mv = llm.degraded.verify_claim(claim, content, url=url)
                            v = LLMVerdict(
                                supports=mv.supports,
                                confidence=mv.confidence,
                                reason=mv.reason,
                                summary=mv.summary,
                                model_used=mv.model_used,
                                tier="degraded-cap",
                                attempts=0,
                            )
                        else:
                            v = LLMVerdict(
                                supports=False,
                                confidence=0.0,
                                reason=f"Conservative degraded review: {cap_msg}",
                                summary="",
                                model_used="conservative-degraded",
                                tier="degraded-conservative",
                                degraded=True,
                                attempts=0,
                            )
                        resp_h = (
                            cassette.record(
                                "llm_verify",
                                compute_prompt_hash(f"{url}\n{claim}", content[:6000]),
                                serialize_verdict(v),
                            )
                            if cassette is not None
                            else ""
                        )
                        return v, overlap, resp_h

                    v = ks.run_cancellable(llm.verify_claim, claim, content, url=url)
                    if getattr(v, "cached", False):
                        llm_cache_hits += 1
                        saved_llm_calls += 1
                        saved_cost_usd += float(getattr(v, "saved_cost_usd", 0.0) or 0.0)
                    if config.mock_mode or getattr(llm, "budget", None) is not budget:
                        non_budget_llm_calls += v.attempts if v.attempts > 0 else (1 if config.mock_mode else 0)
                        non_budget_prompt_tokens += v.prompt_tokens
                        non_budget_output_tokens += v.output_tokens + v.thoughts_tokens
                        non_budget_cost_usd += v.cost_usd
                        if v.unpriced_model:
                            non_budget_unpriced = True
                        if v.pricing_notice:
                            non_budget_notices.append(v.pricing_notice)

                    resp_h = (
                        cassette.record(
                            "llm_verify",
                            compute_prompt_hash(f"{url}\n{claim}", content[:6000]),
                            serialize_verdict(v),
                        )
                        if cassette is not None
                        else ""
                    )

                    calls_after, p_tok, o_tok, cost_after, unpriced_after, notice_after = _budget_totals()
                    monitor.update(
                        llm_calls=calls_after,
                        provider_tier=v.tier,
                        prompt_tokens=p_tok,
                        output_tokens=o_tok,
                        cost_usd=format_cost_usd(cost_after, unpriced=unpriced_after),
                        pricing_notice=notice_after,
                        cache_hits=fetch_cache_hits + llm_cache_hits,
                        saved_calls=saved_network_calls + saved_llm_calls,
                        saved_cost_usd=saved_cost_usd,
                    )
                    return v, overlap, resp_h

                def _inc_tool_count() -> None:
                    nonlocal tool_calls
                    tool_calls += 1
                    monitor.update(tool_calls=tool_calls)

                def _record_fetch_cache_hit() -> None:
                    nonlocal fetch_cache_hits, saved_network_calls
                    fetch_cache_hits += 1
                    saved_network_calls += 1
                    monitor.update(
                        cache_hits=fetch_cache_hits + llm_cache_hits,
                        saved_calls=saved_network_calls + saved_llm_calls,
                        saved_cost_usd=saved_cost_usd,
                    )

                def _record_tripwire_net(item_key_arg: str, *, cached: bool) -> None:
                    trip_reason = tripwires.record_network_call(item_key_arg, cached=cached)
                    if trip_reason:
                        audit.log(
                            step="TRIPWIRE",
                            input_text=item_key_arg,
                            tool="tripwire",
                            decision="KILL_SWITCH_TRIGGERED",
                            reason=trip_reason,
                        )
                        ks.trigger(trip_reason, source="tripwire", latch=True)
                        raise KillSwitchTriggered(trip_reason)

                committed_counts: dict[str, int] = dict(counts)
                committed_report_rows: list[str] = list(report_rows)
                committed_manifest_edits: list[dict[str, Any]] = list(manifest_edits)
                committed_citations_total: int = citations_total

                def _save_run_state_snapshot(
                    *,
                    status: str,
                    halt_msg: str = "",
                    pending_override: list[str] | None = None,
                ) -> None:
                    payload: dict[str, Any] = {
                        "run_id": run_id,
                        "status": status,
                        "source_vault": str(vault_path.resolve()),
                        "workspace_vault_dir": str(workspace.vault_dir.resolve()),
                        "heal_branch": workspace.heal_branch,
                        "trace_path": str(audit.trace_path.resolve()),
                        "include_sidecars": bool(include_sidecars),
                        "config_fingerprint": config_fp,
                        "prompt_version": PROMPT_VERSION,
                        "firewall_version": FIREWALL_VERSION,
                        "original_notes_scanned": notes_scanned_total,
                        "file_hashes": file_hashes_map,
                        "completed_files": list(completed_files),
                        "pending_files": list(pending_override if pending_override is not None else pending_files),
                        "prior_counts": dict(committed_counts),
                        "prior_report_rows": list(committed_report_rows),
                        "prior_manifest_edits": list(committed_manifest_edits),
                        "prior_citations_total": committed_citations_total,
                        "halted_reason": halt_msg,
                    }
                    try:
                        write_run_state_atomic(active_state_path, payload)
                    except OSError:
                        pass

                verify_ordered_paths = [p for p in [*md_files, *sidecar_files] if p in note_citations]
                if continued_state is None:
                    pending_files = [p.relative_to(workspace.vault_dir).as_posix() for p in verify_ordered_paths]
                    completed_files = [
                        rel
                        for rel in sorted(file_hashes_map)
                        if rel not in pending_files
                    ]
                else:
                    pending_files = [p.relative_to(workspace.vault_dir).as_posix() for p in verify_ordered_paths]

                _save_run_state_snapshot(status="running")
                try:
                    for note_path in verify_ordered_paths:
                        if ks.is_triggered():
                            raise KillSwitchTriggered(ks.reason)

                        rel = note_path.relative_to(workspace.vault_dir).as_posix()
                        safe_rel = sanitize_note_label(rel)
                        monitor.update(active_file=safe_rel)
                        current_note_text = note_texts[note_path]
                        note_modified = False

                        for cit in note_citations[note_path]:
                            if ks.is_triggered():
                                raise KillSwitchTriggered(ks.reason)

                            calls_now, _, _, cost_now, _, _ = _budget_totals()
                            cap_hit = policy.check_caps(
                                llm_calls=calls_now,
                                tool_calls=tool_calls,
                                elapsed_seconds=time.monotonic() - start_monotonic,
                                cost_usd=cost_now,
                            )
                            if cap_hit and ("MAX_TOOL_CALLS" in cap_hit or "MAX_RUNTIME_SECONDS" in cap_hit):
                                halted_reason = cap_hit
                                audit.log(step="CAP_GUARD", decision="HALTED", reason=halted_reason)
                                monitor.update(
                                    current_step="CAP_GUARD",
                                    entry=MonitorEntry("CAP_GUARD", safe_rel, "HALTED", halted_reason, "policy"),
                                )
                                break

                            try:
                                safe_url = validate_url(cit.url)
                            except Exception as exc:
                                counts["ERROR"] += 1
                                safe_bad_url = sanitize_url_for_report(cit.url, is_valid=False)
                                safe_claim = sanitize_report_cell(cit.claim, max_len=70)
                                safe_err = sanitize_reason_for_report(str(exc))
                                audit.log(
                                    step="VALIDATE_URL",
                                    input_text=cit.url,
                                    tool="validate_url",
                                    args={"url": safe_bad_url},
                                    result_summary=safe_err,
                                    decision="ERROR",
                                    reason="Invalid or disallowed URL",
                                )
                                report_rows.append(
                                    f"| `{safe_rel}` | {cit.line_number} | {safe_claim} | {safe_bad_url} | ERROR | - | {safe_err} |"
                                )
                                monitor.update(
                                    counts=counts,
                                    entry=MonitorEntry("VALIDATE_URL", safe_bad_url[:40], "ERROR", safe_err[:60], "policy"),
                                )
                                continue

                            item_key = f"{rel}:{cit.line_number}:{safe_url}"
                            policy.check_tool_call("keenable_fetch", {"url": safe_url})
                            monitor.update(current_step="FETCH")
                            t_fetch = time.perf_counter()
                            page = ks.run_cancellable(keenable.fetch_markdown, safe_url)
                            _inc_tool_count()
                            is_fetch_cached = bool(getattr(page, "cached", False))
                            if is_fetch_cached:
                                _record_fetch_cache_hit()
                            _record_tripwire_net(item_key, cached=is_fetch_cached)
                            fetch_hash = (
                                cassette.record("keenable_fetch", safe_url, serialize_page_result(page))
                                if cassette is not None
                                else ""
                            )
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
                                response_hash=fetch_hash,
                            )
                            monitor.update(provider_tier=page.tier)

                            status = "NEEDS_REVIEW"
                            reason = ""
                            tier_used = page.tier
                            last_verdict: LLMVerdict | None = None
                            last_resp_hash = fetch_hash
                            evidence_grounding: GroundingResult | None = None
                            healed_url: str | None = None
                            heal_edit_mode = "replace"

                            if page.ok:
                                monitor.update(current_step="FIREWALL_PAGE")
                                fw_page = inspect_content(page.content)
                                if fw_page.status == "QUARANTINED":
                                    _write_quarantine(
                                        workspace.vault_dir, policy, item_key, fw_page.reasons, page.content
                                    )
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
                                    monitor.update(current_step="VERIFY")
                                    verdict, overlap, llm_hash = _verify_with_cap(
                                        cit.claim, fw_page.clean_text, safe_url
                                    )
                                    last_verdict = verdict
                                    last_resp_hash = llm_hash or fetch_hash
                                    tier_used = verdict.tier
                                    grounding_note = ""
                                    page_grounding: GroundingResult | None = None
                                    if verdict.supports and not verdict.degraded:
                                        page_grounding = verify_grounding(
                                            claim=cit.claim,
                                            page_text=fw_page.clean_text,
                                            quote=verdict.quote,
                                        )
                                        if not page_grounding.ok:
                                            grounding_note = f", {page_grounding.reason}"
                                    if (rel, cit.line_number, cit.url) in conflicts_map:
                                        conflict_reasons = "; ".join(
                                            c.reason for c in conflicts_map[(rel, cit.line_number, cit.url)]
                                        )
                                        status = "CONFLICT"
                                        reason = f"{conflict_reasons} (existing notes not overwritten)"
                                    elif _verdict_passes_live_threshold(verdict, overlap, config, page_grounding):
                                        status = "VALID"
                                        evidence_grounding = page_grounding
                                        reason = (
                                            f"{verdict.reason} "
                                            f"(confidence={verdict.confidence:.2f}, overlap={overlap:.2f})"
                                        )
                                    elif verdict.degraded:
                                        monitor.update(current_step="HEAL")
                                        status, reason, healed_url, last_resp_hash, cand_grounding, heal_edit_mode = _attempt_heal(
                                            cit=cit,
                                            failed_url=safe_url,
                                            initial_reason=verdict.reason,
                                            keenable=keenable,
                                            scholarly=scholarly,
                                            wayback=wayback,
                                            policy=policy,
                                            vault_dir=workspace.vault_dir,
                                            item_key=item_key,
                                            audit=audit,
                                            verify_fn=_verify_with_cap,
                                            can_call_tool=lambda: tool_calls < config.max_tool_calls,
                                            inc_tool=_inc_tool_count,
                                            ks=ks,
                                            config=config,
                                            cassette=cassette,
                                            llm_degraded=True,
                                            record_net=lambda c: _record_tripwire_net(item_key, cached=c),
                                            on_fetch_cache_hit=_record_fetch_cache_hit,
                                        )
                                        if status == "HEALED":
                                            evidence_grounding = cand_grounding
                                    else:
                                        low_conf_note = ""
                                        if verdict.supports and not config.mock_mode and verdict.confidence < config.min_verify_confidence:
                                            low_conf_note = f", low confidence {verdict.confidence:.2f} < {config.min_verify_confidence:.2f}"
                                        monitor.update(current_step="HEAL")
                                        status, reason, healed_url, heal_hash, cand_grounding, heal_edit_mode = _attempt_heal(
                                            cit=cit,
                                            failed_url=safe_url,
                                            initial_reason=f"Drifted source ({verdict.reason}, overlap={overlap:.2f}{low_conf_note}{grounding_note})",
                                            keenable=keenable,
                                            scholarly=scholarly,
                                            wayback=wayback,
                                            policy=policy,
                                            vault_dir=workspace.vault_dir,
                                            item_key=item_key,
                                            audit=audit,
                                            verify_fn=_verify_with_cap,
                                            can_call_tool=lambda: tool_calls < config.max_tool_calls,
                                            inc_tool=_inc_tool_count,
                                            ks=ks,
                                            config=config,
                                            cassette=cassette,
                                            llm_degraded=bool(getattr(llm, "is_degraded_or_exhausted", False)),
                                            record_net=lambda c: _record_tripwire_net(item_key, cached=c),
                                            on_fetch_cache_hit=_record_fetch_cache_hit,
                                        )
                                        if heal_hash:
                                            last_resp_hash = heal_hash
                                        if status == "HEALED":
                                            evidence_grounding = cand_grounding
                                        if status == "HEALED" and healed_url and note_path not in non_rewritable_paths:
                                            policy.check_tool_call("note_heal_write", {"path": note_path, "item_key": item_key})
                                            if heal_edit_mode == "append_archived":
                                                new_text, changed = add_archived_citation_link(
                                                    current_note_text,
                                                    cit.url,
                                                    healed_url,
                                                    allow_frontmatter=(cit.kind == "frontmatter"),
                                                )
                                            else:
                                                new_text, changed = replace_citation_url(
                                                    current_note_text,
                                                    cit.url,
                                                    healed_url,
                                                    allow_frontmatter=(cit.kind == "frontmatter"),
                                                )
                                            if changed:
                                                current_note_text = new_text
                                                note_modified = True
                            else:
                                monitor.update(current_step="HEAL")
                                status, reason, healed_url, heal_hash, cand_grounding, heal_edit_mode = _attempt_heal(
                                    cit=cit,
                                    failed_url=safe_url,
                                    initial_reason=page.error,
                                    keenable=keenable,
                                    scholarly=scholarly,
                                    wayback=wayback,
                                    policy=policy,
                                    vault_dir=workspace.vault_dir,
                                    item_key=item_key,
                                    audit=audit,
                                    verify_fn=_verify_with_cap,
                                    can_call_tool=lambda: tool_calls < config.max_tool_calls,
                                    inc_tool=_inc_tool_count,
                                    ks=ks,
                                    config=config,
                                    cassette=cassette,
                                    llm_degraded=bool(getattr(llm, "is_degraded_or_exhausted", False)),
                                    record_net=lambda c: _record_tripwire_net(item_key, cached=c),
                                    on_fetch_cache_hit=_record_fetch_cache_hit,
                                )
                                if heal_hash:
                                    last_resp_hash = heal_hash
                                if status == "HEALED":
                                    evidence_grounding = cand_grounding
                                if status == "HEALED" and healed_url and note_path not in non_rewritable_paths:
                                    policy.check_tool_call("note_heal_write", {"path": note_path, "item_key": item_key})
                                    if heal_edit_mode == "append_archived":
                                        new_text, changed = add_archived_citation_link(
                                            current_note_text,
                                            cit.url,
                                            healed_url,
                                            allow_frontmatter=(cit.kind == "frontmatter"),
                                        )
                                    else:
                                        new_text, changed = replace_citation_url(
                                            current_note_text,
                                            cit.url,
                                            healed_url,
                                            allow_frontmatter=(cit.kind == "frontmatter"),
                                        )
                                    if changed:
                                        current_note_text = new_text
                                        note_modified = True

                            counts[status] = counts.get(status, 0) + 1
                            ev_cost = (
                                format_cost_usd(last_verdict.cost_usd, unpriced=last_verdict.unpriced_model)
                                if last_verdict is not None
                                else "$0.00"
                            )
                            decision_args: dict[str, Any] = {
                                "note": safe_rel,
                                "line": cit.line_number,
                                "url": safe_url,
                            }
                            if evidence_grounding is not None and evidence_grounding.ok:
                                decision_args["evidence_span"] = sanitize_report_cell(
                                    evidence_grounding.evidence_span,
                                    max_len=160,
                                )
                                decision_args["evidence_start"] = evidence_grounding.evidence_start
                                decision_args["evidence_end"] = evidence_grounding.evidence_end
                            audit.log(
                                step="DECISION",
                                input_text=cit.claim,
                                tool="policy_gate",
                                args=decision_args,
                                result_summary=reason,
                                decision=status,
                                reason=reason,
                                provider_tier=tier_used,
                                cost_usd=ev_cost,
                                cost_usd_exact=last_verdict.cost_usd if last_verdict is not None else 0.0,
                                prompt_tokens=last_verdict.prompt_tokens if last_verdict else 0,
                                output_tokens=(
                                    (last_verdict.output_tokens + last_verdict.thoughts_tokens)
                                    if last_verdict
                                    else 0
                                ),
                                response_hash=last_resp_hash,
                            )
                            monitor.update(
                                counts=counts,
                                entry=MonitorEntry("DECISION", f"{safe_rel}:{cit.line_number}", status, reason[:60], tier_used, ev_cost),
                            )
                            claim_preview = sanitize_report_cell(cit.claim, max_len=70)
                            reason_clean = sanitize_reason_for_report(reason, max_len=120)
                            url_clean = sanitize_url_for_report(safe_url, is_valid=True)
                            evidence_clean = _format_evidence_cell(evidence_grounding)
                            report_rows.append(
                                f"| `{safe_rel}` | {cit.line_number} | {claim_preview} | {url_clean} | {status} | {evidence_clean} | {reason_clean} |"
                            )
                            manifest_edits.append(
                                {
                                    "citation_id": f"cit-{len(manifest_edits) + 1}",
                                    "rel_path": rel,
                                    "line_number": cit.line_number,
                                    "claim": sanitize_report_cell(cit.claim, max_len=140),
                                    "old_url": cit.url,
                                    "new_url": healed_url or "",
                                    "edit_mode": heal_edit_mode,
                                    "citation_kind": cit.kind,
                                    "status": status if (note_path not in non_rewritable_paths or status != "HEALED") else "NEEDS_REVIEW",
                                    "evidence_span": (
                                        sanitize_report_cell(evidence_grounding.evidence_span, max_len=140)
                                        if evidence_grounding is not None and evidence_grounding.ok
                                        else ""
                                    ),
                                }
                            )
                            err_sig = (
                                reason
                                if status == "ERROR"
                                else (reason if ("unavailable" in reason.lower() or "429" in reason) else "")
                            )
                            trip_outcome = tripwires.record_item_outcome(
                                item_key,
                                status=status,
                                error_sig=err_sig,
                            )
                            if trip_outcome:
                                audit.log(
                                    step="TRIPWIRE",
                                    input_text=item_key,
                                    tool="tripwire",
                                    decision="KILL_SWITCH_TRIGGERED",
                                    reason=trip_outcome,
                                )
                                ks.trigger(trip_outcome, source="tripwire", latch=True)
                                raise KillSwitchTriggered(trip_outcome)

                        if note_modified and not halted_reason:
                            policy.check_tool_call("note_heal_write", {"path": note_path})
                            with note_path.open("w", encoding="utf-8", newline="") as fh:
                                fh.write(current_note_text)
                            policy.check_git_action(repo_dir=workspace.vault_dir, branch_name=workspace.heal_branch, action="commit")
                            workspace.commit_changes(f"Checkpoint verified note {safe_rel} ({run_id})")

                        if halted_reason:
                            _save_run_state_snapshot(status="halted", halt_msg=halted_reason)
                            break

                        if rel not in completed_files:
                            completed_files.append(rel)
                        if rel in pending_files:
                            pending_files.remove(rel)
                        committed_counts = dict(counts)
                        committed_report_rows = list(report_rows)
                        committed_manifest_edits = list(manifest_edits)
                        committed_citations_total = citations_total
                        _save_run_state_snapshot(status="running")
                except SecretExfilError as exc:
                    trip_msg = f"SECRET_EXFIL_BLOCKED: {exc}"
                    halted_reason = trip_msg
                    workspace.discard_uncommitted()
                    audit.log(
                        step="TRIPWIRE",
                        tool="secret_guard",
                        result_summary="Blocked outbound/response secret leak and halted",
                        decision="KILL_SWITCH_TRIGGERED",
                        reason=trip_msg,
                    )
                    ks.trigger(trip_msg, source="secret_guard", latch=True)
                    _save_run_state_snapshot(status="halted", halt_msg=halted_reason)
                except KillSwitchTriggered as exc:
                    halted_reason = f"KILL_SWITCH_TRIGGERED: {exc}"
                    workspace.discard_uncommitted()
                    audit.log(
                        step="KILL_SWITCH",
                        tool="KillSwitch",
                        result_summary="Cancelled pending calls and discarded uncommitted workdir changes",
                        decision="KILL_SWITCH_TRIGGERED",
                        reason=halted_reason,
                    )
                    monitor.update(
                        current_step="HALTED",
                        kill_status="TRIGGERED",
                        entry=MonitorEntry("KILL_SWITCH", "run", "KILL_SWITCH_TRIGGERED", str(exc)[:60], "safety"),
                    )
                    _save_run_state_snapshot(status="halted", halt_msg=halted_reason)

                final_calls, final_p_tok, final_o_tok, final_cost, final_unpriced, final_notice = _budget_totals()
                cost_str = format_cost_usd(final_cost, unpriced=final_unpriced)
                report_lines = [
                    "# VERIFICATION_REPORT [MOCK]" if config.mock_mode else "# VERIFICATION_REPORT",
                    "",
                    f"- Run ID: `{run_id}`",
                    (
                        "- Mode: **MOCK** (deterministic local fixtures & rule-based verifier, $0.00 — no live API calls)"
                        if config.mock_mode
                        else "- Mode: **LIVE**"
                    ),
                    f"- Heal branch: `{workspace.heal_branch}`",
                    f"- Source vault: `{vault_path}` (untouched)",
                    f"- Notes scanned: {notes_scanned_total}" + (f" (+{len(sidecar_files)} sidecars)" if sidecar_files else ""),
                    f"- Tokens & Cost: in={final_p_tok:,}, out={final_o_tok:,} | Cost: {cost_str}",
                    (
                        f"- Cache: hits={fetch_cache_hits + llm_cache_hits} "
                        f"(fetch={fetch_cache_hits}, verify={llm_cache_hits}) | "
                        f"Saved: {saved_network_calls + saved_llm_calls} calls, {format_cost_usd(saved_cost_usd)}"
                    ),
                ]
                if final_notice:
                    report_lines.append(f"- Pricing Notice: {final_notice}")
                if cassette is not None:
                    report_lines.append(f"- Cassette: `{cassette.cassette_path}`")
                report_lines.extend(
                    [
                        f"- Summary: VALID={counts['VALID']}, HEALED={counts['HEALED']}, NEEDS_REVIEW={counts['NEEDS_REVIEW']}, "
                        f"CONFLICT={counts['CONFLICT']}, QUARANTINED={counts['QUARANTINED']}, ERROR={counts['ERROR']}",
                        f"- Halted: {halted_reason or 'No'}",
                        "",
                        "| Note | Line | Claim | URL | Status | Evidence | Details |",
                        "|---|---:|---|---|---|---|---|",
                        *report_rows,
                    ]
                )

                report_path = workspace.vault_dir / "VERIFICATION_REPORT.md"
                policy.check_tool_call("report_write", {"path": report_path})
                report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
                manifest_payload["report_path"] = str(report_path.resolve())
                manifest_payload["halted_reason"] = halted_reason
                manifest_payload["proposed_edits"] = manifest_edits
                try:
                    _write_run_manifest_atomic(manifest_path, manifest_payload)
                except OSError:
                    pass
                policy.check_git_action(repo_dir=workspace.vault_dir, branch_name=workspace.heal_branch, action="commit")
                if not halted_reason:
                    workspace.commit_changes(f"ClaimWatch verification report ({run_id})")
                    _save_run_state_snapshot(status="completed", halt_msg="", pending_override=[])
                else:
                    _save_run_state_snapshot(status="halted", halt_msg=halted_reason)

                audit.log(
                    step="REPORT",
                    input_text=report_path.name,
                    tool="write_report",
                    args={"report_path": str(report_path), "heal_branch": workspace.heal_branch},
                    result_summary=f"Wrote VERIFICATION_REPORT.md ({citations_total} citations)",
                    decision="DONE" if not halted_reason else "HALTED",
                    reason=halted_reason or "Pass complete",
                )
                monitor.update(
                    current_step="DONE" if not halted_reason else "HALTED",
                    entry=MonitorEntry(
                        "REPORT",
                        "VERIFICATION_REPORT.md",
                        "DONE" if not halted_reason else "HALTED",
                        halted_reason or "Pass complete",
                        "local",
                    ),
                )
            finally:
                for close_fn in closables_registered:
                    ks.unregister_closable(close_fn)
                if owns_keenable and hasattr(keenable, "close"):
                    keenable.close()
                if owns_scholarly and hasattr(scholarly, "close"):
                    scholarly.close()
                if owns_wayback and hasattr(wayback, "close"):
                    wayback.close()
                if owns_llm and hasattr(llm, "close"):
                    llm.close()
                workspace.repo.close()

    final_calls, final_p_tok, final_o_tok, final_cost, final_unpriced, final_notice = _budget_totals()
    return RunResult(
        run_id=run_id,
        workdir=workspace.run_root,
        report_path=report_path,
        trace_path=audit.trace_path,
        notes_scanned=notes_scanned_total,
        citations_found=citations_total,
        heal_branch=workspace.heal_branch,
        mode="mock" if config.mock_mode else "live",
        llm_calls=final_calls,
        tool_calls=tool_calls,
        valid_count=counts["VALID"],
        healed_count=counts["HEALED"],
        needs_review_count=counts["NEEDS_REVIEW"],
        conflict_count=counts["CONFLICT"],
        quarantined_count=counts["QUARANTINED"],
        error_count=counts["ERROR"],
        halted_reason=halted_reason,
        total_cost_usd=final_cost,
        unpriced_model=final_unpriced,
        pricing_notice=final_notice,
        prompt_tokens=final_p_tok,
        output_tokens=final_o_tok,
        cassette_path=cassette.cassette_path if cassette is not None else None,
        fetch_cache_hits=fetch_cache_hits,
        llm_cache_hits=llm_cache_hits,
        saved_network_calls=saved_network_calls,
        saved_llm_calls=saved_llm_calls,
        saved_cost_usd=saved_cost_usd,
    )


def _attempt_heal(
    *,
    cit: ExtractedCitation,
    failed_url: str,
    initial_reason: str,
    keenable: KeenableClient | Any,
    scholarly: ScholarlyClient | Any,
    wayback: WaybackClient | Any | None = None,
    policy: PolicyGate,
    vault_dir: Path,
    item_key: str,
    audit: AuditLogger,
    verify_fn: Any,
    can_call_tool: Any,
    inc_tool: Any,
    ks: KillSwitch,
    config: Config,
    cassette: CassetteRecorder | None,
    llm_degraded: bool = False,
    record_net: Any = None,
    on_fetch_cache_hit: Any = None,
) -> tuple[str, str, str | None, str, GroundingResult | None, str]:
    """Search replacement sources (plus opt-in Wayback fallback), verify in code + LLM, archive & heal."""
    if not can_call_tool():
        return "NEEDS_REVIEW", f"{initial_reason} (tool cap reached)", None, "", None, "replace"

    policy.check_tool_call("keenable_search", {"query": cit.claim[:120]})
    candidates = ks.run_cancellable(keenable.search_sources, cit.claim, max_results=3)
    inc_tool()
    if record_net is not None:
        record_net(False)
    search_hash = ""
    if cassette is not None:
        q_clean = " ".join(cit.claim.split())[:300]
        search_hash = cassette.record("keenable_search", f"3:{q_clean}", serialize_search_results(candidates))

    if not candidates and can_call_tool():
        policy.check_tool_call("scholarly_search", {"query": cit.claim[:120]})
        candidates = ks.run_cancellable(scholarly.search_all, cit.claim, max_results=3)
        inc_tool()
        if record_net is not None:
            record_net(False)
        if cassette is not None:
            search_hash = cassette.record(
                "scholarly_search",
                f"3:{cit.claim}",
                serialize_search_results(candidates),
            )

    seen_urls: set[str] = {failed_url}
    tried_urls: list[str] = []

    for cand in candidates:
        if ks.is_triggered():
            raise KillSwitchTriggered(ks.reason)
        try:
            cand_url = validate_url(cand.url)
        except (PolicyViolation, ValueError):
            continue
        if cand_url in seen_urls:
            continue
        seen_urls.add(cand_url)
        tried_urls.append(cand_url)

    # Fix #3: If live LLM/budget is already exhausted or degraded, skip candidate page fetches
    # and report candidate URLs conservatively instead of wasting network/tool calls.
    if llm_degraded and not config.mock_mode:
        if tried_urls:
            return (
                "NEEDS_REVIEW",
                f"Conservative review required ({initial_reason}); candidates={tried_urls}",
                None,
                search_hash,
                None,
                "replace",
            )
        return "NEEDS_REVIEW", f"Conservative review required ({initial_reason})", None, search_hash, None, "replace"

    last_hash = search_hash

    def _try_candidate_url(cand_url: str, *, edit_mode: str) -> tuple[str, str, str | None, str, GroundingResult | None, str] | None:
        nonlocal last_hash
        if ks.is_triggered():
            raise KillSwitchTriggered(ks.reason)
        if not can_call_tool():
            return None
        policy.check_tool_call("keenable_fetch", {"url": cand_url})
        cand_page = ks.run_cancellable(keenable.fetch_markdown, cand_url)
        inc_tool()
        cand_cached = bool(getattr(cand_page, "cached", False))
        if cand_cached and on_fetch_cache_hit is not None:
            on_fetch_cache_hit()
        if record_net is not None:
            record_net(cand_cached)
        if cassette is not None:
            last_hash = cassette.record("keenable_fetch", cand_url, serialize_page_result(cand_page))
        if not cand_page.ok:
            return None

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
            return None
        if fw_cand.status != "PASSED":
            return None

        cand_verdict, overlap, llm_hash = verify_fn(cit.claim, fw_cand.clean_text, cand_url)
        if llm_hash:
            last_hash = llm_hash
        if cand_verdict.degraded and not config.mock_mode:
            return (
                "NEEDS_REVIEW",
                f"Conservative review required ({cand_verdict.reason}); candidates={tried_urls}",
                None,
                last_hash,
                None,
                edit_mode,
            )
        cand_grounding: GroundingResult | None = None
        if cand_verdict.supports and not cand_verdict.degraded:
            cand_grounding = verify_grounding(
                claim=cit.claim,
                page_text=fw_cand.clean_text,
                quote=cand_verdict.quote,
            )
        if _verdict_passes_heal_threshold(cand_verdict, overlap, config, cand_grounding):
            archive_path = _write_archive(vault_dir, policy, cand_url, cand_page.title, fw_cand.clean_text)
            heal_args: dict[str, Any] = {
                "old_url": failed_url,
                "new_url": cand_url,
                "edit_mode": edit_mode,
                "archive": str(archive_path),
            }
            if cand_grounding is not None and cand_grounding.ok:
                heal_args["evidence_span"] = sanitize_report_cell(cand_grounding.evidence_span, max_len=160)
                heal_args["evidence_start"] = cand_grounding.evidence_start
                heal_args["evidence_end"] = cand_grounding.evidence_end
            audit.log(
                step="HEAL",
                input_text=failed_url,
                tool="archive_write",
                args=heal_args,
                result_summary=f"Healed via {edit_mode} to {cand_url} (overlap={overlap:.2f})",
                decision="HEALED",
                reason=cand_verdict.reason,
                provider_tier="wayback" if edit_mode == "append_archived" else cand_page.tier,
                response_hash=last_hash,
            )
            detail_msg = (
                f"Archived snapshot linked beside {failed_url} -> {cand_url} "
                if edit_mode == "append_archived"
                else f"Replaced {failed_url} -> {cand_url} "
            )
            return (
                "HEALED",
                f"{detail_msg}(confidence={cand_verdict.confidence:.2f}, overlap={overlap:.2f})",
                cand_url,
                last_hash,
                cand_grounding,
                edit_mode,
            )
        return None

    for cand_url in tried_urls:
        outcome = _try_candidate_url(cand_url, edit_mode="replace")
        if outcome is not None:
            return outcome

    # P4b: Opt-in Wayback availability fallback (same fetch, firewall, and verbatim quote checks)
    if wayback is not None and getattr(wayback, "enabled", False) and can_call_tool():
        policy.check_tool_call("wayback_lookup", {"url": failed_url})
        snap = ks.run_cancellable(wayback.lookup, failed_url)
        inc_tool()
        if record_net is not None:
            record_net(bool(getattr(snap, "cached", False)) if snap is not None else False)
        if cassette is not None:
            last_hash = cassette.record(
                "wayback_lookup",
                failed_url,
                {
                    "found": snap is not None,
                    "original_url": failed_url,
                    "snapshot_url": snap.snapshot_url if snap is not None else "",
                    "timestamp": snap.timestamp if snap is not None else "",
                    "status": snap.status if snap is not None else "",
                },
            )
        if snap is not None:
            try:
                snap_url = validate_url(snap.snapshot_url)
            except Exception:
                snap_url = ""
            if snap_url and snap_url not in seen_urls:
                seen_urls.add(snap_url)
                tried_urls.append(snap_url)
                wb_outcome = _try_candidate_url(snap_url, edit_mode="append_archived")
                if wb_outcome is not None:
                    return wb_outcome

    if tried_urls:
        return "NEEDS_REVIEW", f"{initial_reason}; candidates={tried_urls}", None, last_hash, None, "replace"
    return "NEEDS_REVIEW", initial_reason, None, last_hash, None, "replace"
