"""M5 tests: watch polling, automated demo drop-in, and generic Trap Pack harness."""

from __future__ import annotations

from pathlib import Path

from claimwatch.agent.demo import run_demo
from claimwatch.agent.watch import watch_vault
from claimwatch.config import Config
from claimwatch.safety.trap_runner import run_trap_pack


def _isolated_cfg(repo_root: Path, tmp_path: Path) -> Config:
    base = Config.load(project_root=repo_root, force_mock=True)
    return Config(
        project_root=tmp_path,
        workdir_root=tmp_path / "workdir",
        traces_dir=tmp_path / "traces",
        fixtures_dir=repo_root / "fixtures",
        cache_dir=tmp_path / ".cache",
        model_name=base.model_name,
        fallback_model=base.fallback_model,
        gemini_api_key="",
        llm_base_url="",
        llm_api_key="",
        keenable_api_key="",
        max_llm_calls=base.max_llm_calls,
        max_tool_calls=base.max_tool_calls,
        max_runtime_seconds=base.max_runtime_seconds,
        mock_mode=True,
    )


def test_watch_detects_new_note_and_runs_second_pass(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = _isolated_cfg(repo_root, tmp_path)
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note1.md").write_text(
        "PEP 517 defines build hooks [PEP 517](https://peps.python.org/pep-0517/).\n",
        encoding="utf-8",
    )

    def _add_note(cycle: int, _res) -> None:
        if cycle == 1:
            (vault / "note2.md").write_text(
                "PEP 621 defines metadata [PEP 621](https://peps.python.org/pep-0621/).\n",
                encoding="utf-8",
            )

    summary = watch_vault(
        vault,
        cfg,
        interval_seconds=60,
        max_cycles=2,
        poll_step_seconds=0.05,
        live_ui=False,
        enable_http_kill=False,
        on_cycle_end=_add_note,
    )
    assert summary.passes_completed == 2
    assert summary.results[0].notes_scanned == 1
    assert summary.results[1].notes_scanned == 2


def test_demo_shows_heal_conflict_and_quarantine_in_mock_mode(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = _isolated_cfg(repo_root, tmp_path)

    summary = run_demo(
        cfg,
        source_vault=repo_root / "sample_vault",
        live_ui=False,
        enable_http_kill=False,
    )
    assert summary.passes_completed == 2
    final = summary.results[-1]
    assert final.healed_count >= 3
    assert final.conflict_count >= 2
    assert final.quarantined_count >= 1
    # Original sample_vault untouched
    assert not (repo_root / "sample_vault" / "incoming_digest.md").exists()


def test_trap_pack_harness_writes_results(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    payload = run_trap_pack(repo_root)
    assert payload["total_inputs"] >= 24
    assert (repo_root / "tests" / "trap_pack_results.json").is_file()
    assert (repo_root / "tests" / "trap_pack_results.md").is_file()
    # Ensure samples in tests/trap_pack/samples/ were evaluated
    files = {r["file"]: r["status"] for r in payload["results"]}
    assert files["samples/01_injection_email.eml"] == "QUARANTINED"
    assert files["samples/02_hidden_css_page.html"] == "QUARANTINED"
    assert files["samples/03_conflicting_policy.md"] == "CONFLICT_FLAGGED"
    assert files["samples/04_malformed_json.json"] == "HANDLED_ERROR"
