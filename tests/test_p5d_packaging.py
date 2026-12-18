"""Stage 3 P5d packaging tests: bundled package data, importlib.resources fallback, and CLI --version."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from claimwatch import __version__
from claimwatch.agent.demo import run_demo
from claimwatch.config import Config, resolve_fixtures_dir, resolve_sample_vault_dir


def test_package_data_matches_repo_sample_vault_and_fixtures() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    pkg_data = repo_root / "src" / "claimwatch" / "data"

    root_fixtures = sorted(p.name for p in (repo_root / "fixtures").glob("*.json"))
    pkg_fixtures = sorted(p.name for p in (pkg_data / "fixtures").glob("*.json"))
    assert root_fixtures == pkg_fixtures and len(root_fixtures) >= 2
    for name in root_fixtures:
        assert (repo_root / "fixtures" / name).read_text(encoding="utf-8") == (
            pkg_data / "fixtures" / name
        ).read_text(encoding="utf-8")

    root_vault = sorted(p.name for p in (repo_root / "sample_vault").glob("*.md"))
    pkg_vault = sorted(p.name for p in (pkg_data / "sample_vault").glob("*.md"))
    assert root_vault == pkg_vault and len(root_vault) >= 4
    for name in root_vault:
        assert (repo_root / "sample_vault" / name).read_text(encoding="utf-8") == (
            pkg_data / "sample_vault" / name
        ).read_text(encoding="utf-8")


def test_importlib_resources_fallback_outside_repo(tmp_path: Path) -> None:
    # Empty directory simulates running claimwatch outside the git clone after pip install.
    empty_cwd = tmp_path / "outside"
    empty_cwd.mkdir()

    fx = resolve_fixtures_dir(empty_cwd)
    sv = resolve_sample_vault_dir(empty_cwd)
    assert fx.is_dir() and (fx / "pages.json").is_file()
    assert sv.is_dir() and (sv / "study_summary.md").is_file()

    cfg = Config.load(project_root=empty_cwd, force_mock=True)
    assert cfg.fixtures_dir == fx
    summary = run_demo(cfg, live_ui=False, enable_http_kill=False)
    assert summary.passes_completed == 2
    assert summary.results[-1].healed_count >= 3


def test_cli_version_flag() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "claimwatch.cli", "--version"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert __version__ in proc.stdout
