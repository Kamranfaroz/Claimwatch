"""Stage 3 P5a sanity checks: pinned workflow SHAs, read-only permissions, and tool configs."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

_PINNED_SHA_RE = re.compile(r"uses:\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@([0-9a-f]{40})\b")
_ANY_USES_RE = re.compile(r"^\s*(?:-\s+)?uses:\s*(.+)$", re.MULTILINE)


def test_github_workflows_are_sha_pinned_and_least_privilege() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    wf_dir = repo_root / ".github" / "workflows"
    workflows = sorted(wf_dir.glob("*.yml"))
    assert {p.name for p in workflows} == {"ci.yml", "live-manual.yml", "mutation.yml", "release.yml", "security.yml"}

    for wf in workflows:
        text = wf.read_text(encoding="utf-8")
        assert "permissions:\n  contents: read" in text, f"{wf.name} must enforce read-only contents permission"
        uses_lines = _ANY_USES_RE.findall(text)
        assert uses_lines, f"{wf.name} should declare actions"
        for line in uses_lines:
            assert _PINNED_SHA_RE.search(f"uses: {line}"), f"Action not pinned by 40-char SHA in {wf.name}: {line}"

        if wf.name == "live-manual.yml":
            assert "workflow_dispatch:" in text
            assert "pull_request:" not in text
            assert "push:" not in text
        elif wf.name == "release.yml":
            assert "pypi" not in text.lower() or "no pypi publish" in text.lower()
            assert "gh-action-pypi-publish" not in text
            assert "twine upload" not in text
            for secret_name in ("GEMINI_API_KEY", "KEENABLE_API_KEY", "LLM_API_KEY", "PYPI_API_TOKEN"):
                assert secret_name not in text
        else:
            for secret_name in ("GEMINI_API_KEY", "KEENABLE_API_KEY", "LLM_API_KEY"):
                assert secret_name not in text, f"PR/push workflow {wf.name} must not reference {secret_name}"


def test_pyproject_and_gitleaks_configs_parse() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    pyproj = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproj["tool"]["pyright"]["include"] == ["src"]
    assert pyproj["tool"]["coverage"]["report"]["fail_under"] >= 82
    assert set(pyproj["tool"]["mutmut"]["paths_to_mutate"]) == {
        "src/claimwatch/safety/policy.py",
        "src/claimwatch/safety/firewall.py",
    }

    gitleaks = tomllib.loads((repo_root / ".gitleaks.toml").read_text(encoding="utf-8"))
    assert gitleaks["extend"]["useDefault"] is True
    assert len(gitleaks["allowlist"]["regexes"]) >= 4
