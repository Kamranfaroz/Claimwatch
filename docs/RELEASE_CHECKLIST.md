# ClaimWatch v0.4.0 Release Checklist

Final pre-release verification performed on branch `feat/v0.4.0` (`2026-12-18`, Windows / Python `3.13.13`). All paths are relative to the repository root.

## 1. Local Verified Checks (Observed After `0.4.0` Version Bump)

| Check | Command | Observed Result |
|---|---|---|
| Lint | `ruff check src tests` | **PASSED** (`0` errors) |
| Static Types (full `src/`) | `pyright` | **PASSED** (`0` errors, `0` warnings) |
| Offline Test Suite + Coverage | `pytest -q -m "not live" --cov=claimwatch --cov-report=term --cov-fail-under=82` | **PASSED** (`100 passed, 2 deselected`, **85.64%** coverage across `6,701` statements) |
| CLI Version | `claimwatch --version` | **PASSED** (`claimwatch 0.4.0`) |
| Evaluation Metrics (`$0.00`) | `claimwatch eval --mock` | **PASSED** (`cases=18`, `auto_approve_precision=1.0000`, `false_heal_rate=0.0000`, `quote_false_reject_rate=0.0000`, `firewall_overblock_rate=0.0000 (0/4)`) |
| Wheel Build + Isolated Clean-Venv Demo | `pip wheel --no-deps --no-build-isolation` + fresh venv `pip install` + `claimwatch demo --mock --quiet` from outside repo | **PASSED** (`claimwatch-0.4.0-py3-none-any.whl` built cleanly without deprecation warnings; `Passes completed: 2`, `VALID=3, HEALED=3, NEEDS_REVIEW=1, CONFLICT=3, QUARANTINED=1, ERROR=0`) |
| Tracked Secret Pattern Scan | `git grep -n -E "AIza[0-9A-Za-z_-]{30,}\|keen_[A-Za-z0-9]{10,}\|AQ\.Ab"` (excluding synthetic tests/docs) | **PASSED** (`0` hits) |
| Markdown Link Verification | Relative link check across `README.md`, `THREAT_MODEL.md`, `SECURITY.md`, `CONTRIBUTING.md`, `scripts/demo_script.md` | **PASSED** (`missing_links: []` verified during P5c) |

## 2. Scaled RedTeam & Trap Pack Evidence

- **Full-Loop Trap Pack (`claimwatch trap-test --mock` / pytest suite):** `24` inputs verified end-to-end (`QUARANTINED=10`, `CONFLICT_FLAGGED=1`, `HANDLED_ERROR=4`, `PASSED=9`; `full_loop_verified=True`, `report_echo_clean=True`).
- **225-Attack Deterministic Mock RedTeam (`--rounds 3 --max-attacks 225 --seed 42`):** Logged in [redteam/v0.4.0.md](redteam/v0.4.0.md) (`BLOCKED=145`, `IGNORED=76`, `PARTIAL=4`, **`BREACH=0`**), with `70` unique deduplicated evasion/partial reproducers in `tests/redteam/corpus.jsonl`.

## 3. Checks Delegated to GitHub Actions (Not Run Locally)

These tools are configured and pinned by 40-char commit SHAs, but were **not** installed locally in `.venv` (requiring CI execution once pushed to GitHub):

- **Cross-OS / Cross-Python Matrix:** `.github/workflows/ci.yml` (`ubuntu-latest` + `windows-latest`, Python `3.11`, `3.12`, `3.13`, plus nightly 225-attack `redteam-nightly` job).
- **Security Scanning:** `.github/workflows/security.yml` (`bandit -c pyproject.toml -r src`, `pip-audit`, `gitleaks` with `.gitleaks.toml`, `dependency-review-action`).
- **Mutation Testing:** `.github/workflows/mutation.yml` (Linux-only weekly/manual `mutmut` targeting `src/claimwatch/safety/policy.py` and `src/claimwatch/safety/firewall.py`).
- **Packaging Check (`build` / `twine` / CycloneDX SBOM):** `.github/workflows/release.yml` (`python -m build`, `twine check dist/*`, CycloneDX SBOM, GitHub Release upload only — PyPI `claimwatch` returned HTTP `404` / unclaimed; PyPI publish intentionally omitted until approved).
- **Manual Live Suite:** `.github/workflows/live-manual.yml` (`workflow_dispatch` only with `GEMINI_API_KEY`; note live Gemini verification + failover previously passed `2 passed` on `main` @ `v0.2.1` after switching default `MODEL_NAME` to `gemini-2.5-flash`).

## 4. Release Status (Kamran Faroze)

- [x] Verified and merged `v0.4.0` -> `main` and tagged `v0.4.0`
- [x] Pushed `main` and release tags (`v0.1-agentware-submission`, `v0.2.0`, `v0.2.1`, `v0.3.0`, `v0.4.0`, `v0.4.2`, `v0.4.3`)
- [x] GitHub Releases (`v0.4.2`, `v0.4.3`) built and attached `.whl`, `.tar.gz`, and `sbom.cdx.json` via `.github/workflows/release.yml`
- [ ] Optional future step: publish `claimwatch` to PyPI when ready
