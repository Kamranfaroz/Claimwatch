"""Atomic run_state.json persistence and integrity validation for `claimwatch run --continue`."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from claimwatch.config import Config
from claimwatch.llm.base import PROMPT_VERSION
from claimwatch.safety.errors import ClaimWatchError
from claimwatch.safety.firewall import FIREWALL_VERSION


def compute_config_fingerprint(
    config: Config,
    *,
    include_sidecars: bool,
    frontmatter_keys: tuple[str, ...] | list[str] = (),
) -> str:
    """Hash runtime behavior settings so `--continue` refuses changed verification configs."""
    payload = {
        "model_name": config.model_name,
        "fallback_model": config.fallback_model,
        "mock_mode": config.mock_mode,
        "max_llm_calls": config.max_llm_calls,
        "max_tool_calls": config.max_tool_calls,
        "max_runtime_seconds": config.max_runtime_seconds,
        "max_cost_usd": config.max_cost_usd,
        "min_verify_confidence": config.min_verify_confidence,
        "enable_wayback_fallback": config.enable_wayback_fallback,
        "wayback_timeout_seconds": config.wayback_timeout_seconds,
        "verify_cache_ttl_seconds": config.verify_cache_ttl_seconds,
        "dead_link_cache_ttl_seconds": config.dead_link_cache_ttl_seconds,
        "cache_stale_while_error": config.cache_stale_while_error,
        "audit_fsync": config.audit_fsync,
        "include_sidecars": bool(include_sidecars),
        "frontmatter_keys": sorted({k.strip().lower() for k in frontmatter_keys if k.strip()}),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def write_run_state_atomic(state_path: Path, payload: dict[str, Any]) -> None:
    """Atomically write run_state.json using temp file + fsync + os.replace."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".run_state_", suffix=".tmp", dir=str(state_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, state_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def resolve_run_state_path(run_id: str, config: Config) -> Path:
    """Locate run_state.json from workdir/<run_id>/ or CLAIMWATCH_HOME/runs/<run_id>.json."""
    clean_id = run_id.strip()
    if not clean_id or "/" in clean_id or "\\" in clean_id or ".." in clean_id:
        raise ClaimWatchError("CW-8001", f"Invalid run ID for --continue: {run_id!r}")

    direct = (config.workdir_root / clean_id / "run_state.json").resolve()
    if direct.is_file():
        return direct

    manifest_path = (config.effective_home_dir / "runs" / f"{clean_id}.json").resolve()
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            raw_state_path = str(manifest.get("run_state_path", "")).strip()
            if raw_state_path:
                candidate = Path(raw_state_path).resolve()
                if candidate.is_file():
                    return candidate
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass

    raise ClaimWatchError(
        "CW-8001",
        f"Run state file not found for run {clean_id!r} (looked in {direct}).",
    )


def _has_symlink_component(root: Path, rel: str) -> bool:
    cur = root.resolve()
    for part in Path(rel).parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def validate_continue_state(
    run_id: str,
    config: Config,
    *,
    include_sidecars: bool,
    frontmatter_keys: tuple[str, ...] | list[str] = (),
) -> tuple[Path, dict[str, Any]]:
    """Verify latch clearance, version match, pending-file hashes, and workdir branch before resuming."""
    if (config.project_root / "STOP.flag").exists():
        raise ClaimWatchError(
            "CW-3001",
            f"Workspace is latched halted by {config.project_root / 'STOP.flag'}. Clear it with `claimwatch resume` before `--continue`.",
        )

    state_path = resolve_run_state_path(run_id, config)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("run_state.json must contain a JSON object")
    except Exception as exc:
        raise ClaimWatchError("CW-8001", f"Failed to parse run_state.json for {run_id}: {exc}") from exc

    pending = [str(p) for p in (state.get("pending_files") or []) if str(p).strip()]
    status = str(state.get("status", "")).strip().lower()
    if status == "completed" or not pending:
        raise ClaimWatchError(
            "CW-8002",
            f"Run {run_id} is already completed with no pending files left to continue.",
        )

    expected_fp = compute_config_fingerprint(
        config,
        include_sidecars=include_sidecars,
        frontmatter_keys=frontmatter_keys,
    )
    if (
        str(state.get("prompt_version", "")) != PROMPT_VERSION
        or str(state.get("firewall_version", "")) != FIREWALL_VERSION
        or str(state.get("config_fingerprint", "")) != expected_fp
    ):
        raise ClaimWatchError(
            "CW-8003",
            f"Config, prompt version, or firewall version changed since run {run_id}; cannot continue safely.",
        )

    source_vault = Path(str(state.get("source_vault", ""))).resolve()
    if not source_vault.is_dir():
        raise ClaimWatchError("CW-8004", f"Original vault directory not found: {source_vault}")

    file_hashes = state.get("file_hashes") or {}
    if not isinstance(file_hashes, dict):
        raise ClaimWatchError("CW-8001", f"Malformed file_hashes in run_state.json for {run_id}")

    for rel in pending:
        if _has_symlink_component(source_vault, rel):
            raise ClaimWatchError("CW-8004", f"Pending file is or traverses a symlink: {rel}")
        target = (source_vault / rel).resolve()
        try:
            target.relative_to(source_vault)
        except ValueError as exc:
            raise ClaimWatchError("CW-8004", f"Pending file escapes vault root: {rel}") from exc
        if not target.is_file():
            raise ClaimWatchError("CW-8004", f"Pending file missing since interrupted run: {rel}")
        expected_sha = str(file_hashes.get(rel, ""))
        actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if not expected_sha or actual_sha != expected_sha:
            raise ClaimWatchError(
                "CW-8004",
                f"Pending file modified since interrupted run ({rel}); start a fresh run.",
            )

    ws_vault = Path(str(state.get("workspace_vault_dir", ""))).resolve()
    heal_branch = str(state.get("heal_branch", "")).strip()
    if not ws_vault.is_dir() or not heal_branch.startswith("agent/heal-"):
        raise ClaimWatchError(
            "CW-8005",
            f"Interrupted workdir or heal branch invalid for run {run_id} ({ws_vault}, {heal_branch!r}).",
        )

    return state_path, state
