"""Isolated vault workspace and git helper (expanded in M1)."""

from __future__ import annotations

import shutil
from pathlib import Path

from claimwatch.safety.policy import assert_within_jail


def prepare_workdir_copy(source_vault: Path, workdir_root: Path, run_id: str) -> Path:
    """Copy source_vault into workdir/<run_id>/vault without modifying source_vault."""
    if not source_vault.is_dir():
        raise FileNotFoundError(f"Vault directory not found: {source_vault}")
    run_dir = workdir_root / run_id
    dest_vault = run_dir / "vault"
    assert_within_jail(dest_vault, [workdir_root])
    run_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_vault, dest_vault, dirs_exist_ok=True)
    return dest_vault
