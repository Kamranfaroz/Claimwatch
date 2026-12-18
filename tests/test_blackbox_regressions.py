"""Regression tests for black-box adversarial findings (hostile .git, O(n^2) scanner, Rich markup/ANSI, inf caps)."""

from __future__ import annotations

import io
import math
import os
import subprocess
import time
from pathlib import Path

import pytest
from rich.console import Console

from claimwatch.agent.extract import extract_citations, scan_vault_inputs
from claimwatch.agent.loop import run_once
from claimwatch.cli import main as cli_main
from claimwatch.config import Config
from claimwatch.llm.pricing import BudgetTracker
from claimwatch.tools.vault_git import VaultWorkspace
from claimwatch.ui.monitor import LiveMonitor, MonitorEntry


def test_vault_copy_ignores_hostile_git_hooks_and_filters(tmp_path: Path) -> None:
    marker = tmp_path / "PWNED"
    src_vault = tmp_path / "src_vault"
    src_vault.mkdir()
    (src_vault / "note.md").write_text("Clean note [ref](https://example.invalid/doc).\n", encoding="utf-8")

    subprocess.run(["git", "init", "-q"], cwd=src_vault, check=True)
    for hook_name in ("pre-commit", "commit-msg", "post-commit", "post-checkout"):
        hook_path = src_vault / ".git" / "hooks" / hook_name
        hook_path.parent.mkdir(parents=True, exist_ok=True)
        hook_path.write_text(
            f'#!/bin/sh\necho {hook_name} >> "{marker.as_posix()}"\nexit 0\n',
            encoding="utf-8",
            newline="\n",
        )
        hook_path.chmod(0o755)

    git_cfg = src_vault / ".git" / "config"
    git_cfg.write_text(
        git_cfg.read_text(encoding="utf-8")
        + f'\n[filter "x"]\n\tclean = sh -c "echo filter >> {marker.as_posix()}"\n\tsmudge = cat\n',
        encoding="utf-8",
    )
    (src_vault / ".gitattributes").write_text("*.md filter=x\n", encoding="utf-8")

    ws = VaultWorkspace.create(src_vault, tmp_path / "workdir", "run_git_isolation")
    try:
        assert not (ws.vault_dir / ".gitattributes").exists()
        assert not (ws.vault_dir / ".git" / "hooks" / "pre-commit").exists()
        (ws.vault_dir / "note.md").write_text("Updated [ref](https://example.invalid/doc2).\n", encoding="utf-8")
        ws.commit_changes("safe commit")
    finally:
        ws.repo.close()

    assert not marker.exists()


def test_symlinks_are_skipped_by_vault_copy_and_scanner(tmp_path: Path) -> None:
    secret = tmp_path / "outside.md"
    secret.write_text("OUTSIDE-CANARY [s](https://example.invalid/s)\n", encoding="utf-8")
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "ok.md").write_text("Normal note [ok](https://example.invalid/ok).\n", encoding="utf-8")

    try:
        os.symlink(secret, vault / "leak.md")
        os.symlink(vault, vault / "loop", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable (Windows requires Developer Mode)")

    notes, sidecars = scan_vault_inputs(vault)
    assert [p.name for p in notes] == ["ok.md"]
    assert sidecars == []

    ws = VaultWorkspace.create(vault, tmp_path / "workdir", "run_symlink")
    try:
        assert not (ws.vault_dir / "leak.md").exists()
        assert not (ws.vault_dir / "loop").exists()
        assert (ws.vault_dir / "ok.md").is_file()
    finally:
        ws.repo.close()


def test_scanner_handles_pathological_unclosed_links_fast() -> None:
    inputs = {
        "brackets": "[" * 200_000,
        "open_links": "[a](" * 50_000,
        "http_open": "[a](https://example.invalid/(" * 20_000,
        "angles": "<" * 200_000,
    }
    t0 = time.monotonic()
    for name, body in inputs.items():
        cits = extract_citations(body, f"{name}.md")
        assert cits == []
    assert (time.monotonic() - t0) < 15.0


def test_rich_monitor_and_cli_escape_markup_and_strip_ansi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    buf = io.StringIO()
    test_console = Console(file=buf, force_terminal=False, no_color=True, width=120)
    mon = LiveMonitor(
        run_id="r1",
        mode="mock",
        max_llm_calls=10,
        max_tool_calls=20,
        max_runtime_seconds=60,
        render_console=test_console,
        interactive=False,
    )
    mon.update(
        active_file="[/oops] [red].md",
        current_step="EXTRACT",
        entry=MonitorEntry(
            step="FIREWALL",
            target="[/oops] [link=https://evil.invalid]click[/link]",
            decision="QUARANTINED",
            reason="Done \x1b[2J\x1b[H\x1b]0;PWNED\x07 [/bad]",
            tier="mock",
        ),
    )
    test_console.print(mon.build_renderable())
    rendered = buf.getvalue()
    assert "[/oops]" in rendered
    assert "\x1b" not in rendered and "\x07" not in rendered

    vault = tmp_path / "vault"
    sub = vault / "["
    sub.mkdir(parents=True)
    (sub / "oops] [red].md").write_text("Claim [a](https://example.invalid/a)\n", encoding="utf-8")
    (vault / "ansi.md").write_text(
        "Done \x1b[2J\x1b[H\x1b]0;PWNED\x07 [a](https://example.invalid/b)\n",
        encoding="utf-8",
    )
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "pages.json").write_text("{}", encoding="utf-8")
    (tmp_path / "fixtures" / "search.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")

    cfg = Config.load(project_root=tmp_path, force_mock=True)
    res = run_once(vault, cfg, live_ui=True, enable_http_kill=False)
    assert res.notes_scanned == 2

    rc_err = cli_main(["apply", "--run", "nonexistent_[/oops]"])
    assert rc_err == 2
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "MarkupError" not in combined
    assert "\x1b" not in combined and "\x07" not in combined


def test_non_finite_cost_caps_rejected_in_config_and_budget_tracker(tmp_path: Path) -> None:
    for bad in ("inf", "-inf", "nan", "NaN", "Infinity", "-1", "abc"):
        cfg = Config.load(
            project_root=tmp_path,
            force_mock=True,
            env_override={
                "MAX_COST_USD": bad,
                "INPUT_COST_PER_1M_USD": bad,
                "OUTPUT_COST_PER_1M_USD": bad,
            },
        )
        assert math.isfinite(cfg.max_cost_usd) and cfg.max_cost_usd == 0.10
        assert cfg.input_cost_per_1m_usd is None
        assert cfg.output_cost_per_1m_usd is None

    for non_finite in (float("inf"), float("-inf"), float("nan"), -0.5):
        bt = BudgetTracker(max_llm_calls=5, max_cost_usd=non_finite)
        assert bt.max_cost_usd == 0.10
