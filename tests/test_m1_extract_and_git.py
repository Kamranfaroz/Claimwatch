"""M1 tests: Markdown citation extraction, isolated git heal branch, and sample_vault run."""

from __future__ import annotations

from pathlib import Path

import pytest
from git import Repo

from claimwatch.agent.extract import extract_citations, replace_citation_url
from claimwatch.agent.loop import run_once
from claimwatch.config import Config
from claimwatch.safety.policy import PolicyViolation
from claimwatch.tools.vault_git import VaultWorkspace


def test_extract_inline_reference_footnote_and_bare_urls() -> None:
    md = (
        "# Study\n\n"
        "PEP 517 defines build hooks [PEP 517](https://peps.python.org/pep-0517/).\n"
        "PEP 621 defines metadata [PEP 621][pep621].\n"
        "See also footnote[^1] and bare https://docs.python.org/3/library/pathlib.html.\n"
        "<!-- was: https://old.example.com/ignored -->\n"
        "```python\n"
        "url = 'https://code-block.example.com/ignored'\n"
        "```\n\n"
        "[pep621]: https://peps.python.org/pep-0621/\n"
        "[^1]: https://arxiv.org/abs/1706.03762\n"
    )
    extracted = extract_citations(md, "study.md")
    urls = [c.url for c in extracted]
    assert "https://peps.python.org/pep-0517/" in urls
    assert "https://peps.python.org/pep-0621/" in urls
    assert "https://arxiv.org/abs/1706.03762" in urls
    assert "https://docs.python.org/3/library/pathlib.html" in urls
    assert "https://old.example.com/ignored" not in urls
    assert "https://code-block.example.com/ignored" not in urls


def test_replace_citation_url_preserves_old_url_in_comment() -> None:
    src = "See [docs](https://example.com/old) for details.\n"
    updated, changed = replace_citation_url(src, "https://example.com/old", "https://example.com/new")
    assert changed is True
    assert "[docs](https://example.com/new) <!-- was: https://example.com/old -->" in updated


def test_vault_workspace_isolates_git_and_refuses_main_commit(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "note.md").write_text("Hello [PEP](https://peps.python.org/pep-0517/)\n", encoding="utf-8")

    workdir = tmp_path / "workdir"
    ws = VaultWorkspace.create(vault, workdir, "20261128-000001")
    assert ws.repo.active_branch.name == "agent/heal-20261128-000001"
    assert "main" in [h.name for h in ws.repo.heads]
    # Original vault must not have .git
    assert not (vault / ".git").exists()

    # Attempting to commit while on main must raise PolicyViolation
    ws.repo.git.checkout("main")
    (ws.vault_dir / "note.md").write_text("edited", encoding="utf-8")
    with pytest.raises(PolicyViolation):
        ws.commit_changes("should fail on main")


def test_m1_sample_vault_end_to_end_mock(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    sample_vault = repo_root / "sample_vault"
    cfg = Config.load(project_root=repo_root, force_mock=True)
    # Redirect workdir and traces to tmp_path so test leaves repo clean
    cfg = Config(
        project_root=cfg.project_root,
        workdir_root=tmp_path / "workdir",
        traces_dir=tmp_path / "traces",
        fixtures_dir=repo_root / "fixtures",
        cache_dir=tmp_path / ".cache",
        model_name=cfg.model_name,
        fallback_model=cfg.fallback_model,
        gemini_api_key="",
        llm_base_url="",
        llm_api_key="",
        keenable_api_key="",
        max_llm_calls=cfg.max_llm_calls,
        max_tool_calls=cfg.max_tool_calls,
        max_runtime_seconds=cfg.max_runtime_seconds,
        mock_mode=True,
    )
    result = run_once(sample_vault, cfg)
    assert result.notes_scanned == 4
    assert result.citations_found >= 7
    assert result.heal_branch.startswith("agent/heal-")
    repo = Repo(result.workdir / "vault")
    assert repo.active_branch.name == result.heal_branch
    assert "VERIFICATION_REPORT.md" in (result.report_path).name
    assert result.report_path.is_file()
