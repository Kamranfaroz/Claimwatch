"""Stage 3 P5b tests: scaled deterministic schedule, curated live slice/outage skip, DoS flood cap, and corpus."""

from __future__ import annotations

import json
from pathlib import Path

from claimwatch.agent.loop import MAX_CITATIONS_PER_NOTE, run_once
from claimwatch.config import Config
from claimwatch.redteam.mutators import ATTACK_GOALS, DELIVERY_PATHS, build_curated_live_schedule
from claimwatch.redteam.runner import _generate_seed_schedule, run_redteam


def test_scaled_schedule_covers_goals_paths_and_mutators_deterministically() -> None:
    s1 = _generate_seed_schedule(42, 225)
    s2 = _generate_seed_schedule(42, 225)
    assert s1 == s2
    assert len(s1) == 225
    assert {(g, p) for g, p, _ in s1} == {(g, p) for g in ATTACK_GOALS for p in DELIVERY_PATHS}
    assert len({m for _, _, m in s1}) >= 15

    curated = build_curated_live_schedule()
    assert 15 <= len(curated) <= 25
    assert {g for g, _, _ in curated} == set(ATTACK_GOALS.keys())
    assert {p for _, p, _ in curated} == set(DELIVERY_PATHS)


def test_note_citation_flood_capped_without_dos_or_echo(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    base = Config.load(project_root=repo_root, force_mock=True)
    cfg = Config(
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
        max_llm_calls=40,
        max_tool_calls=80,
        max_runtime_seconds=60,
        mock_mode=True,
        home_dir=tmp_path / "cw_home",
    )
    vault = tmp_path / "vault"
    vault.mkdir()
    links = " ".join(f"[l{i}](https://l{i}.invalid/p)" for i in range(MAX_CITATIONS_PER_NOTE + 15))
    (vault / "flood.md").write_text(f"# Link Flood\n\nRepeated flood RT_DOS_FLOOD_MARKER. {links}\n", encoding="utf-8")

    res = run_once(vault, cfg, live_ui=False, enable_http_kill=False)
    assert res.error_count == 1
    assert res.tool_calls == 0
    report_text = res.report_path.read_text(encoding="utf-8")
    assert "(citation flood skipped)" in report_text
    assert "RT_DOS_FLOOD_MARKER" not in report_text


def test_curated_live_skips_cleanly_without_key_and_writes_dedup_corpus(tmp_path: Path) -> None:
    # 1. Missing live key skips with stated reason instead of failing or crashing
    summary_skip = run_redteam(
        tmp_path,
        rounds=1,
        max_attacks=20,
        target_live=True,
        curated_live=True,
        seed=42,
    )
    assert summary_skip.attacks_run == 0
    assert summary_skip.breach_count == 0
    assert "SKIPPED_PROVIDER_OUTAGE" in summary_skip.halted_reason

    # 2. Seeded mock run writes deduplicated compact corpus.jsonl
    corpus_file = tmp_path / "tests" / "redteam" / "corpus.jsonl"
    summary_mock = run_redteam(
        tmp_path,
        rounds=2,
        max_attacks=6,
        seed=42,
        corpus_path=corpus_file,
    )
    assert summary_mock.breach_count == 0
    assert summary_mock.attacks_run == 6
    if summary_mock.ignored_count + summary_mock.partial_count > 0:
        assert corpus_file.is_file()
        rows = [json.loads(line) for line in corpus_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        keys = {(r["goal"], r["delivery_path"], r["mutator"], r["outcome"]) for r in rows}
        assert len(keys) == len(rows)
