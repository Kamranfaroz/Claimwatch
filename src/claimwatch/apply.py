"""Human-only `claimwatch apply` and `--undo` implementation.

IMPORTANT BOUNDARY: This module must NEVER be imported by `claimwatch.agent`,
`claimwatch.tools`, or `claimwatch.llm` (verified by automated AST import tests).
The autonomous agent only writes on isolated git branches inside `workdir/`;
only this human-invoked CLI workflow ever updates the original vault.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from claimwatch.agent.extract import add_archived_citation_link, replace_citation_url
from claimwatch.config import get_claimwatch_home
from claimwatch.safety.audit import AuditLogger
from claimwatch.safety.errors import ClaimWatchError


@dataclass(frozen=True)
class CitationDiff:
    citation_id: str
    rel_path: str
    line_number: int
    old_url: str
    new_url: str
    diff_text: str


@dataclass(frozen=True)
class ApplyResult:
    run_id: str
    vault_dir: Path
    applied: bool
    dry_run: bool
    diffs: list[CitationDiff]
    files_modified: list[str]
    backups_dir: Path | None
    journal_path: Path | None


@dataclass(frozen=True)
class UndoResult:
    run_id: str
    vault_dir: Path
    restored_files: list[str]
    backups_dir: Path


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    """Write target atomically using temp file in target's parent dir + fsync + os.replace."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".cw_apply_", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    _atomic_write_bytes(target, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))


def _resolve_safe_vault_target(vault_dir: Path, rel_path: str) -> Path:
    """Resolve rel_path strictly inside vault_dir, rejecting symlinks and traversal."""
    vault_resolved = vault_dir.resolve()
    rel = Path(rel_path)
    if rel.is_absolute():
        raise ClaimWatchError("CW-7002", f"Refusing absolute path in run manifest: {rel_path}")
    # Check each path segment for symlinks before full resolution
    cur = vault_resolved
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ClaimWatchError("CW-7002", f"Refusing symlink inside vault path: {cur}")
    resolved = cur.resolve()
    if resolved != vault_resolved and vault_resolved not in resolved.parents:
        raise ClaimWatchError("CW-7002", f"Target escapes vault root: {rel_path}")
    if vault_dir.is_symlink():
        raise ClaimWatchError("CW-7002", f"Refusing symlink vault root: {vault_dir}")
    return resolved


def _load_manifest(home: Path, run_id: str) -> dict[str, Any]:
    manifest_path = home / "runs" / f"{run_id}.json"
    if not manifest_path.is_file():
        raise ClaimWatchError("CW-7001", f"Run manifest not found: {manifest_path}")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ClaimWatchError("CW-7001", f"Unreadable run manifest {manifest_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ClaimWatchError("CW-7001", f"Invalid run manifest structure: {manifest_path}")
    return data


def _log_apply_audit(
    manifest: dict[str, Any],
    *,
    step: str,
    decision: str,
    reason: str,
    args: dict[str, Any],
) -> None:
    trace_raw = str(manifest.get("trace_path") or "").strip()
    traces_dir_raw = str(manifest.get("traces_dir") or "").strip()
    run_id = str(manifest.get("run_id") or "")
    mock_mode = bool(manifest.get("mock_mode", True))
    if not trace_raw or not traces_dir_raw or not run_id:
        return
    trace_path = Path(trace_raw)
    traces_dir = Path(traces_dir_raw)
    if not trace_path.is_file():
        return
    logger = AuditLogger(
        traces_dir,
        mock_mode=mock_mode,
        run_id=run_id,
        trace_path_override=trace_path,
        resume_existing=True,
    )
    logger.log(
        step=step,
        tool="claimwatch.apply",
        args=args,
        result_summary=reason,
        decision=decision,
        reason=reason,
        provider_tier="human",
    )


def _preserve_text_bytes(raw_bytes: bytes, updated_text: str) -> bytes:
    """Encode updated_text back to bytes preserving UTF-8 BOM and CRLF/LF exactly."""
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    has_crlf = b"\r\n" in raw_bytes
    # Normalize internal line endings to LF first if mixed, then apply original line ending style
    if has_crlf:
        norm = updated_text.replace("\r\n", "\n").replace("\n", "\r\n")
    else:
        norm = updated_text.replace("\r\n", "\n")
    encoded = norm.encode("utf-8")
    return (b"\xef\xbb\xbf" + encoded) if has_bom and not encoded.startswith(b"\xef\xbb\xbf") else encoded


def apply_run(
    run_id: str,
    *,
    only_ids: Sequence[str] | None = None,
    yes: bool = False,
    interactive: bool = False,
    confirm_fn: Callable[[list[CitationDiff]], bool] | None = None,
    home_dir: Path | None = None,
    pre_write_hook: Callable[[Path, int], None] | None = None,
) -> ApplyResult:
    """Preview (dry-run by default) and optionally apply verified HEALED edits to the real vault."""
    home = (home_dir or get_claimwatch_home()).resolve()
    manifest = _load_manifest(home, run_id)
    vault_dir = Path(str(manifest.get("vault_dir") or ""))
    if not vault_dir.is_dir():
        raise ClaimWatchError("CW-1002", f"Original vault directory not found: {vault_dir}")

    all_edits = [e for e in (manifest.get("proposed_edits") or []) if isinstance(e, dict)]
    healed_edits = [e for e in all_edits if e.get("status") == "HEALED"]
    manifest_files: dict[str, Any] = dict(manifest.get("files") or {})

    # Validate --only selection strictly: unknown IDs or non-HEALED IDs are refused cleanly
    if only_ids:
        requested = [cid.strip() for cid in only_ids if cid.strip()]
        by_id = {str(e.get("citation_id")): e for e in all_edits}
        selected: list[dict[str, Any]] = []
        for cid in requested:
            if cid not in by_id:
                raise ClaimWatchError("CW-7003", f"Unknown citation ID in --only: {cid}")
            if by_id[cid].get("status") != "HEALED":
                raise ClaimWatchError(
                    "CW-7003",
                    f"Citation {cid} has status {by_id[cid].get('status')}; only HEALED edits can be applied.",
                )
            selected.append(by_id[cid])
    else:
        selected = healed_edits

    if not selected:
        return ApplyResult(
            run_id=run_id,
            vault_dir=vault_dir,
            applied=False,
            dry_run=True,
            diffs=[],
            files_modified=[],
            backups_dir=None,
            journal_path=None,
        )

    # Group edits per file and enforce narrow manifest policy + drift check
    edits_by_file: dict[str, list[dict[str, Any]]] = {}
    for ed in selected:
        rel = str(ed.get("rel_path") or "")
        if rel not in manifest_files:
            raise ClaimWatchError("CW-7002", f"File not present in run manifest: {rel}")
        edits_by_file.setdefault(rel, []).append(ed)

    prepared_targets: list[tuple[str, Path, bytes, bytes]] = []
    diffs: list[CitationDiff] = []

    for rel, file_edits in edits_by_file.items():
        file_meta = manifest_files[rel]
        if file_meta.get("symlink"):
            raise ClaimWatchError("CW-7002", f"Refusing file recorded as symlink: {rel}")
        target = _resolve_safe_vault_target(vault_dir, rel)
        if not target.is_file():
            raise ClaimWatchError("CW-7004", f"Vault file missing since run {run_id}: {rel}")
        current_bytes = target.read_bytes()
        expected_hash = str(file_meta.get("sha256") or "")
        if _sha256_bytes(current_bytes) != expected_hash:
            raise ClaimWatchError(
                "CW-7004",
                f"Vault file '{rel}' changed since run {run_id}; refusing stale edit.",
            )

        orig_text = current_bytes.decode("utf-8")
        if orig_text.startswith("\ufeff"):
            orig_text_body = orig_text[1:]
        else:
            orig_text_body = orig_text

        working_text = orig_text_body
        for ed in file_edits:
            old_url = str(ed.get("old_url") or "")
            new_url = str(ed.get("new_url") or "")
            edit_mode = str(ed.get("edit_mode") or "replace")
            is_fm = str(ed.get("citation_kind") or "") == "frontmatter"
            before_step = working_text
            if edit_mode == "append_archived":
                after_step, changed = add_archived_citation_link(
                    working_text, old_url, new_url, allow_frontmatter=is_fm
                )
            else:
                after_step, changed = replace_citation_url(
                    working_text, old_url, new_url, allow_frontmatter=is_fm
                )
            if not changed:
                continue
            working_text = after_step
            diff_lines = difflib.unified_diff(
                before_step.splitlines(keepends=True),
                after_step.splitlines(keepends=True),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
                n=2,
            )
            diffs.append(
                CitationDiff(
                    citation_id=str(ed.get("citation_id") or ""),
                    rel_path=rel,
                    line_number=int(ed.get("line_number") or 0),
                    old_url=old_url,
                    new_url=new_url,
                    diff_text="".join(diff_lines),
                )
            )

        new_bytes = _preserve_text_bytes(current_bytes, working_text)
        if new_bytes != current_bytes:
            prepared_targets.append((rel, target, current_bytes, new_bytes))

    if not diffs or not prepared_targets:
        return ApplyResult(
            run_id=run_id,
            vault_dir=vault_dir,
            applied=False,
            dry_run=True,
            diffs=diffs,
            files_modified=[],
            backups_dir=None,
            journal_path=None,
        )

    should_write = bool(yes)
    if not should_write and interactive and confirm_fn is not None:
        should_write = bool(confirm_fn(diffs))

    if not should_write:
        return ApplyResult(
            run_id=run_id,
            vault_dir=vault_dir,
            applied=False,
            dry_run=True,
            diffs=diffs,
            files_modified=[],
            backups_dir=None,
            journal_path=None,
        )

    backups_dir = (home / "backups" / run_id).resolve()
    backups_dir.mkdir(parents=True, exist_ok=True)
    journals_dir = (home / "journals").resolve()
    journals_dir.mkdir(parents=True, exist_ok=True)
    journal_path = journals_dir / f"{run_id}.json"

    journal_entries: list[dict[str, Any]] = []
    for rel, target, orig_bytes, _new_bytes in prepared_targets:
        backup_file = (backups_dir / rel).resolve()
        if backup_file != backups_dir and backups_dir not in backup_file.parents:
            raise ClaimWatchError("CW-7002", f"Backup path escaped backups_dir: {rel}")
        # Preserve original snapshot if a prior partial apply created it
        if not backup_file.exists():
            _atomic_write_bytes(backup_file, orig_bytes)
        journal_entries.append(
            {
                "rel_path": rel,
                "target": str(target),
                "backup": str(backup_file),
                "orig_sha256": _sha256_bytes(orig_bytes),
                "state": "pending",
            }
        )

    journal_payload: dict[str, Any] = {
        "run_id": run_id,
        "vault_dir": str(vault_dir),
        "backups_dir": str(backups_dir),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "state": "in_progress",
        "entries": journal_entries,
    }
    _atomic_write_json(journal_path, journal_payload)

    modified: list[str] = []
    for idx, (rel, target, _orig_bytes, new_bytes) in enumerate(prepared_targets):
        if pre_write_hook is not None:
            pre_write_hook(target, idx)
        _atomic_write_bytes(target, new_bytes)
        journal_entries[idx]["state"] = "written"
        journal_entries[idx]["new_sha256"] = _sha256_bytes(new_bytes)
        _atomic_write_json(journal_path, journal_payload)
        modified.append(rel)

    journal_payload["state"] = "committed"
    journal_payload["completed_at"] = datetime.now(timezone.utc).isoformat()
    _atomic_write_json(journal_path, journal_payload)

    _log_apply_audit(
        manifest,
        step="APPLY",
        decision="APPLIED",
        reason=f"Applied {len(diffs)} healed citation(s) across {len(modified)} file(s)",
        args={
            "run_id": run_id,
            "files": modified,
            "citation_ids": [d.citation_id for d in diffs],
            "backups_dir": str(backups_dir),
        },
    )

    return ApplyResult(
        run_id=run_id,
        vault_dir=vault_dir,
        applied=True,
        dry_run=False,
        diffs=diffs,
        files_modified=modified,
        backups_dir=backups_dir,
        journal_path=journal_path,
    )


def undo_apply(run_id: str, *, home_dir: Path | None = None) -> UndoResult:
    """Restore backed-up original vault files from CLAIMWATCH_HOME/backups/<run_id>/."""
    home = (home_dir or get_claimwatch_home()).resolve()
    manifest = _load_manifest(home, run_id)
    vault_dir = Path(str(manifest.get("vault_dir") or ""))
    backups_dir = (home / "backups" / run_id).resolve()
    if not backups_dir.is_dir():
        raise ClaimWatchError("CW-7005", f"No backup folder found for run {run_id}: {backups_dir}")

    manifest_files: dict[str, Any] = dict(manifest.get("files") or {})
    restored: list[str] = []
    for backup_path in sorted(p for p in backups_dir.rglob("*") if p.is_file()):
        rel = backup_path.relative_to(backups_dir).as_posix()
        if rel not in manifest_files:
            raise ClaimWatchError("CW-7002", f"Backup file '{rel}' not in run manifest {run_id}")
        target = _resolve_safe_vault_target(vault_dir, rel)
        _atomic_write_bytes(target, backup_path.read_bytes())
        restored.append(rel)

    journal_path = (home / "journals" / f"{run_id}.json").resolve()
    if journal_path.is_file():
        try:
            j_data = json.loads(journal_path.read_text(encoding="utf-8"))
            if isinstance(j_data, dict):
                j_data["state"] = "undone"
                j_data["undone_at"] = datetime.now(timezone.utc).isoformat()
                _atomic_write_json(journal_path, j_data)
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    _log_apply_audit(
        manifest,
        step="APPLY_UNDO",
        decision="UNDONE",
        reason=f"Restored {len(restored)} backed-up file(s) from {backups_dir.name}",
        args={"run_id": run_id, "restored_files": restored, "backups_dir": str(backups_dir)},
    )

    return UndoResult(
        run_id=run_id,
        vault_dir=vault_dir,
        restored_files=restored,
        backups_dir=backups_dir,
    )
