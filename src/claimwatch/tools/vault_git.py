"""Isolated vault workspace and policy-guarded GitPython operations."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from git import Repo

from claimwatch.safety.policy import PolicyViolation, assert_within_jail


def _ignore_vault_copy_entries(dirpath: str, names: list[str]) -> set[str]:
    """Never copy untrusted .git metadata/hooks/filters or follow symlinks from the user's vault."""
    ignored: set[str] = set()
    for name in names:
        if name in {".git", ".gitattributes", ".gitmodules"}:
            ignored.add(name)
            continue
        full = os.path.join(dirpath, name)
        try:
            if os.path.islink(full):
                ignored.add(name)
        except OSError:
            ignored.add(name)
    return ignored


@dataclass
class VaultWorkspace:
    source_vault: Path
    workdir_root: Path
    run_root: Path
    vault_dir: Path
    heal_branch: str
    repo: Repo

    @classmethod
    def create(cls, source_vault: Path, workdir_root: Path, run_id: str) -> "VaultWorkspace":
        if not source_vault.is_dir():
            raise FileNotFoundError(f"Vault directory not found: {source_vault}")

        run_root = (workdir_root / run_id).resolve()
        vault_dir = run_root / "vault"
        assert_within_jail(vault_dir, [workdir_root])

        run_root.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_vault, vault_dir, dirs_exist_ok=True, ignore=_ignore_vault_copy_entries)

        repo = Repo.init(vault_dir)
        with repo.config_writer() as cw:
            cw.set_value("user", "name", "ClaimWatch")
            cw.set_value("user", "email", "claimwatch@local")
            cw.set_value("commit", "gpgsign", "false")
            cw.set_value("core", "hooksPath", os.devnull)

        if repo.head.is_valid():
            repo.active_branch.rename("main", force=True)
        else:
            repo.git.checkout("-b", "main")

        repo.git.add(A=True)
        if repo.is_dirty(untracked_files=True) or not repo.head.is_valid():
            repo.index.commit("Initial vault snapshot")

        heal_branch = f"agent/heal-{run_id}"
        repo.git.checkout("-b", heal_branch)

        return cls(
            source_vault=source_vault.resolve(),
            workdir_root=workdir_root.resolve(),
            run_root=run_root,
            vault_dir=vault_dir,
            heal_branch=heal_branch,
            repo=repo,
        )

    @classmethod
    def open_existing(
        cls,
        source_vault: Path,
        workdir_root: Path,
        run_id: str,
        heal_branch: str,
    ) -> "VaultWorkspace":
        """Re-open an existing isolated heal workspace on the exact same agent/heal-* branch."""
        run_root = (workdir_root / run_id).resolve()
        vault_dir = run_root / "vault"
        assert_within_jail(vault_dir, [workdir_root])
        if not vault_dir.is_dir():
            raise FileNotFoundError(f"Existing workdir vault not found: {vault_dir}")

        repo = Repo(vault_dir)
        active = repo.active_branch.name
        if active != heal_branch or active in {"main", "master"} or not active.startswith("agent/heal-"):
            repo.close()
            raise PolicyViolation(
                f"Expected active heal branch {heal_branch!r}, found {active!r}"
            )
        return cls(
            source_vault=source_vault.resolve(),
            workdir_root=workdir_root.resolve(),
            run_root=run_root,
            vault_dir=vault_dir,
            heal_branch=heal_branch,
            repo=repo,
        )

    def _assert_safe_git_state(self) -> None:
        assert_within_jail(self.vault_dir, [self.workdir_root])
        repo_wd = Path(self.repo.working_tree_dir or "").resolve()
        assert_within_jail(repo_wd, [self.workdir_root])
        branch_name = self.repo.active_branch.name
        if branch_name in {"main", "master"} or not branch_name.startswith("agent/heal-"):
            raise PolicyViolation(f"Refusing git write on protected branch: {branch_name}")

    def commit_changes(self, message: str) -> str | None:
        """Stage and commit modified/added files on the heal branch only."""
        self._assert_safe_git_state()
        self.repo.git.add(A=True)
        if not self.repo.is_dirty(index=True, working_tree=True, untracked_files=True):
            return None
        commit = self.repo.index.commit(message)
        return commit.hexsha

    def discard_uncommitted(self) -> None:
        """Discard uncommitted edits inside the isolated heal workspace (used by kill switch)."""
        self._assert_safe_git_state()
        self.repo.git.checkout("--", ".")
        for item in self.repo.untracked_files:
            candidate = (self.vault_dir / item).resolve()
            assert_within_jail(candidate, [self.vault_dir])
            if candidate.is_file():
                candidate.unlink()
