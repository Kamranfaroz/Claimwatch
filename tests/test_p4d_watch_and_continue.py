"""Stage 2 P4d tests: OS watch lockfile, ignored files, debounce/renames, backoff, run_state.json, and --continue."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from git import Repo

from claimwatch.agent.extract import is_ignored_watch_path, scan_vault_inputs
from claimwatch.agent.loop import RunResult, run_once
from claimwatch.agent.watch import snapshot_vault_hashes, watch_vault
from claimwatch.apply import apply_run
from claimwatch.cli import main as cli_main
from claimwatch.config import Config
from claimwatch.safety.control_log import clear_stop_flag_and_resume
from claimwatch.safety.errors import ClaimWatchError
from claimwatch.safety.firewall import FIREWALL_VERSION
from claimwatch.safety.killswitch import KillSwitch
from claimwatch.safety.watch_lock import WatchInstanceLock, is_pid_alive
from claimwatch.tools.keenable import KeenableClient, PageResult


def _cfg(repo_root: Path, tmp_path: Path, **overrides: Any) -> Config:
    base = Config.load(project_root=repo_root, force_mock=True)
    kwargs: dict[str, Any] = {
        "project_root": tmp_path,
        "workdir_root": tmp_path / "workdir",
        "traces_dir": tmp_path / "traces",
        "fixtures_dir": repo_root / "fixtures",
        "cache_dir": tmp_path / ".cache",
        "model_name": base.model_name,
        "fallback_model": base.fallback_model,
        "gemini_api_key": "",
        "llm_base_url": "",
        "llm_api_key": "",
        "keenable_api_key": "",
        "max_llm_calls": base.max_llm_calls,
        "max_tool_calls": base.max_tool_calls,
        "max_runtime_seconds": base.max_runtime_seconds,
        "mock_mode": True,
        "home_dir": tmp_path / "cw_home",
    }
    kwargs.update(overrides)
    return Config(**kwargs)


def test_watch_single_instance_lock_and_stale_recovery(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    lock_file = tmp_path / ".cache" / "watch-test.lock"

    # 1. Active lock blocks a second concurrent watcher with CW-3004.
    with WatchInstanceLock(lock_file, vault_path=vault) as first:
        assert lock_file.is_file()
        assert first.recovered_stale_lock is False
        with pytest.raises(ClaimWatchError) as exc_info:
            WatchInstanceLock(lock_file, vault_path=vault).acquire()
        assert exc_info.value.code == "CW-3004"

    # 2. Exit removes lock cleanly.
    assert not lock_file.exists()

    # 3. Synthetic stale lock from dead PID is recovered cleanly.
    dead_pid = 999_999_99
    assert is_pid_alive(dead_pid) is False
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file.write_bytes(b" " + json.dumps({"pid": dead_pid, "vault": str(vault)}).encode("utf-8"))

    with WatchInstanceLock(lock_file, vault_path=vault) as recovered:
        assert recovered.recovered_stale_lock is True
        assert recovered.stale_pid == dead_pid


def test_watch_ignores_swap_temp_sync_files_and_dot_folders(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "real.md").write_text("Real note [PEP 517](https://peps.python.org/pep-0517/).\n", encoding="utf-8")

    # Ignored clutter inside vault root and dot-folders
    (vault / ".obsidian").mkdir()
    (vault / ".obsidian" / "workspace.md").write_text("ignored", encoding="utf-8")
    (vault / ".DS_Store").write_text("junk", encoding="utf-8")
    (vault / ".#real.md").write_text("emacs lock", encoding="utf-8")
    (vault / "#real.md#").write_text("emacs autosave", encoding="utf-8")
    (vault / "real.md~").write_text("tilde backup", encoding="utf-8")
    (vault / "real.md.swp").write_text("vim swap", encoding="utf-8")
    (vault / "sync.tmp").write_text("temp", encoding="utf-8")
    (vault / "download.part").write_text("part", encoding="utf-8")
    (vault / "~syncthing~real.md.tmp").write_text("syncthing", encoding="utf-8")
    (vault / "4913").write_text("vim probe", encoding="utf-8")

    assert is_ignored_watch_path(Path("real.md")) is False
    assert is_ignored_watch_path(Path(".obsidian/workspace.md")) is True
    assert is_ignored_watch_path(Path("real.md.swp")) is True
    assert is_ignored_watch_path(Path(".#real.md")) is True

    md_files, _ = scan_vault_inputs(vault)
    assert [p.name for p in md_files] == ["real.md"]
    snap = snapshot_vault_hashes(vault)
    assert list(snap.keys()) == ["real.md"]


def test_watch_debounce_batches_changes_handles_renames_and_backoff(tmp_path: Path) -> None:
    import time

    repo_root = Path(__file__).resolve().parents[1]
    cfg = _cfg(repo_root, tmp_path)
    vault = tmp_path / "vault"
    vault.mkdir()
    note_a = vault / "alpha.md"
    note_a.write_text("Initial note.", encoding="utf-8")

    call_log: list[tuple[float, dict[str, str]]] = []
    burst_finished_at = [0.0]
    fail_once = [True]

    def fake_runner(v_path: Path, c: Config, **_kwargs: Any) -> RunResult:
        snap = snapshot_vault_hashes(v_path)
        call_log.append((time.monotonic(), snap))
        if len(call_log) == 2 and fail_once[0]:
            fail_once[0] = False
            raise RuntimeError("transient runner error")
        return RunResult(
            run_id=f"r{len(call_log)}",
            workdir=tmp_path / "workdir" / f"r{len(call_log)}",
            report_path=tmp_path / "r.md",
            trace_path=tmp_path / "t.jsonl",
            notes_scanned=len(snap),
            citations_found=0,
            heal_branch=f"agent/heal-r{len(call_log)}",
            mode="mock",
        )

    def on_end(cycle: int, _res: RunResult) -> None:
        if cycle == 1:
            # Rapid burst: edit alpha, rename alpha -> beta, and drop ignored .swp.
            note_a.write_text("Burst 1", encoding="utf-8")
            note_a.rename(vault / "beta.md")
            (vault / "beta.md.swp").write_text("noise", encoding="utf-8")
            burst_finished_at[0] = time.monotonic()

    summary = watch_vault(
        vault,
        cfg,
        interval_seconds=60,
        max_cycles=3,
        poll_step_seconds=0.05,
        debounce_seconds=0.35,
        backoff_base_seconds=0.05,
        max_backoff_seconds=0.1,
        live_ui=False,
        enable_http_kill=False,
        on_cycle_end=on_end,
        run_once_fn=fake_runner,
    )
    # Cycle 1 startup; Cycle 2 waited >= debounce (~0.35s), hit RuntimeError & backed off; Cycle 3 recovered cleanly.
    assert summary.failures_recovered == 1
    assert len(summary.results) == 2
    assert (call_log[1][0] - burst_finished_at[0]) >= 0.30
    assert list(call_log[0][1].keys()) == ["alpha.md"]
    assert list(call_log[-1][1].keys()) == ["beta.md"]


def test_run_state_and_continue_on_same_heal_branch_with_drift_and_latch_checks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = _cfg(repo_root, tmp_path)
    monkeypatch.setenv("CLAIMWATCH_HOME", str(cfg.effective_home_dir))

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "a_first.md").write_text(
        "The `pathlib` module offers object-oriented filesystem path classes (`PurePath` and `Path`) across Windows and POSIX "
        "[docs](https://docs.python.org/3/library/nonexistent-module-404.html).\n",
        encoding="utf-8",
    )
    note_b = vault / "b_second.md"
    note_b.write_text(
        "PEP 517 defines build hooks [PEP 517](https://peps.python.org/pep-0517/).\n",
        encoding="utf-8",
    )

    flag_path = tmp_path / "STOP.flag"

    class KillOnSecondFileKeenable(KeenableClient):
        def __init__(self, **kw: Any) -> None:
            super().__init__(**kw)
            self.seen: list[str] = []

        def fetch_markdown(self, url: str) -> PageResult:
            self.seen.append(url)
            if "pep-0517" in url:
                ks.trigger("Interrupted on second note", source="test", latch=True)
            return super().fetch_markdown(url)

    ks = KillSwitch(
        flag_path=flag_path,
        control_log_path=cfg.cache_dir / "control.jsonl",
        enable_keypress=False,
        enable_http=False,
    )
    keenable_1 = KillOnSecondFileKeenable(
        fixtures_dir=repo_root / "fixtures",
        cache_dir=cfg.cache_dir,
        mock_mode=True,
    )

    res1 = run_once(vault, cfg, kill_switch=ks, enable_http_kill=False, keenable_client=keenable_1)
    assert "KILL_SWITCH_TRIGGERED" in res1.halted_reason
    assert res1.healed_count == 1
    assert flag_path.is_file()

    state_path = res1.workdir / "run_state.json"
    assert state_path.is_file()
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["status"] == "halted"
    assert state["completed_files"] == ["a_first.md"]
    assert state["pending_files"] == ["b_second.md"]
    assert state["heal_branch"] == res1.heal_branch

    # 1. Refuses --continue while STOP.flag is still latched (CW-3001).
    with pytest.raises(ClaimWatchError) as e_latch:
        run_once(vault, cfg, enable_http_kill=False, continue_run_id=res1.run_id)
    assert e_latch.value.code == "CW-3001"

    # 2. Clear STOP.flag via latch resume first.
    clear_stop_flag_and_resume(flag_path, cfg.cache_dir / "control.jsonl", reason="resume for continue", actor="test")

    # 3. Unknown run_id refuses with CW-8001.
    with pytest.raises(ClaimWatchError) as e_missing:
        run_once(vault, cfg, enable_http_kill=False, continue_run_id="nonexistent-run")
    assert e_missing.value.code == "CW-8001"

    # 4. Config/prompt/firewall version mismatch refuses with CW-8003.
    cfg_diff = _cfg(repo_root, tmp_path, max_llm_calls=cfg.max_llm_calls + 5)
    with pytest.raises(ClaimWatchError) as e_cfg:
        run_once(vault, cfg_diff, enable_http_kill=False, continue_run_id=res1.run_id)
    assert e_cfg.value.code == "CW-8003"
    assert state["firewall_version"] == FIREWALL_VERSION

    # 5. Modifying pending file on disk refuses with CW-8004, then restoring hash allows continue.
    orig_b = note_b.read_text(encoding="utf-8")
    note_b.write_text(orig_b + "\nExtra line\n", encoding="utf-8")
    with pytest.raises(ClaimWatchError) as e_drift:
        run_once(vault, cfg, enable_http_kill=False, continue_run_id=res1.run_id)
    assert e_drift.value.code == "CW-8004"
    note_b.write_text(orig_b, encoding="utf-8")

    # 6. Clean continue finishes pending b_second.md on the exact same heal branch without re-fetching a_first.md!
    fetched_on_continue: list[str] = []

    class TrackingKeenable(KeenableClient):
        def fetch_markdown(self, url: str) -> PageResult:
            fetched_on_continue.append(url)
            return super().fetch_markdown(url)

    keenable_2 = TrackingKeenable(
        fixtures_dir=repo_root / "fixtures",
        cache_dir=cfg.cache_dir,
        mock_mode=True,
    )
    res2 = run_once(
        vault,
        cfg,
        enable_http_kill=False,
        keenable_client=keenable_2,
        continue_run_id=res1.run_id,
    )
    assert res2.halted_reason == ""
    assert res2.run_id == res1.run_id
    assert res2.heal_branch == res1.heal_branch
    assert res2.healed_count == 1
    assert res2.valid_count == 1
    assert fetched_on_continue == ["https://peps.python.org/pep-0517/"]

    final_state = json.loads(state_path.read_text(encoding="utf-8"))
    assert final_state["status"] == "completed"
    assert final_state["pending_files"] == []
    assert set(final_state["completed_files"]) == {"a_first.md", "b_second.md"}

    report_text = res2.report_path.read_text(encoding="utf-8")
    assert "`a_first.md`" in report_text
    assert "`b_second.md`" in report_text

    repo = Repo(res2.workdir / "vault")
    assert repo.active_branch.name == res1.heal_branch
    assert len(list(repo.iter_commits("main"))) == 1
    repo.close()

    # 7. Completed run refuses another --continue with CW-8002.
    with pytest.raises(ClaimWatchError) as e_done:
        run_once(vault, cfg, enable_http_kill=False, continue_run_id=res1.run_id)
    assert e_done.value.code == "CW-8002"

    # 8. apply --run still works cleanly on the continued run manifest.
    applied = apply_run(res2.run_id, yes=True)
    assert applied.applied is True
    assert len(applied.diffs) == 1
    assert hashlib.sha256((vault / "a_first.md").read_bytes()).hexdigest() != state["file_hashes"]["a_first.md"]


def test_cli_run_continue_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAIMWATCH_HOME", str(tmp_path / "cw_home"))
    fixtures_src = repo_root / "fixtures"
    (tmp_path / "fixtures").mkdir()
    for f in fixtures_src.iterdir():
        if f.is_file():
            (tmp_path / "fixtures" / f.name).write_bytes(f.read_bytes())

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("PEP 517 defines build hooks [PEP 517](https://peps.python.org/pep-0517/).\n", encoding="utf-8")

    # Missing run ID returns clean exit code 2 with [CW-8001]
    rc = cli_main(["run", "--vault", str(vault), "--mock", "--quiet", "--continue", "does-not-exist"])
    out = capsys.readouterr().out
    assert rc == 2
    assert "[CW-8001]" in out
