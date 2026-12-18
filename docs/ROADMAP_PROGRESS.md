# Claimwatch Roadmap Progress

Last updated: 2026-12-18 | Current stage: **Stage 3 (`feat/v0.4.0`) - P5d packaging verification**

## Done
- **Stage 0 (`main` @ `v0.2.0`):** Cleaned stray redteam outputs, promoted 2 regression fixtures, verified 0 secrets in git history, tagged `v0.1-agentware-submission` and `v0.2.0`.
- **Stage 1 (`main` @ `v0.2.1`):** Completed P0, Firewall Policy, P1, P2, and P3; passed offline suite + live Gemini tests (`gemini-2.5-flash` / `gemini-3.5-flash-lite`), merged and tagged `v0.2.1`.
- **Stage 2 (`main` @ `v0.3.0`):** Completed P4a (`apply`/`--undo`), P4b (opt-in Wayback), P4c (incremental verification cache), P4d (watch OS lock, debounce, `run --continue`), and P4e (`--frontmatter-keys`), merged and tagged `v0.3.0` (`81bacd9`).
- **Stage 3 / P5a (`feat/v0.4.0` @ `10164b7`):** Expanded `pyright` to full `src/` (`0` errors), added SHA-pinned CI/security/live-manual/mutation workflows, `.pre-commit-config.yaml`, `.gitleaks.toml`, `dependabot.yml`, and `82%` coverage gate (`94 passed`, `85.77%`).
- **Stage 3 / P5b (`feat/v0.4.0` @ `67bc2bf`):** Completed 225-attack deterministic mock sweep (`BLOCKED=145`, `IGNORED=76`, `PARTIAL=4`, `BREACH=0`), deduplicated `tests/redteam/corpus.jsonl` (`70` entries), triaged all `PARTIAL`s, fixed `resource_exhaustion` raw flood via `MAX_CITATIONS_PER_NOTE=40`, and wired `--live-curated` + nightly CI job (`97 passed`).

## In Progress
- **Stage 3 / P5c–P5d (`feat/v0.4.0`):** P5c docs (`THREAT_MODEL.md`, `SECURITY.md`, `CONTRIBUTING.md`, templates, `README.md`, `scripts/demo_script.md`) ready; P5d added package data (`src/claimwatch/data/`), `importlib.resources` fallbacks, `--version`, `MANIFEST.in`, `.github/workflows/release.yml`, and `tests/test_p5d_packaging.py` (PyPI `claimwatch` returned HTTP `404` / unclaimed).

## Blocked / Waiting on Approval
- Wait for user approval to commit P5c + P5d (or install `build`/`twine` locally if local `dist/` check is desired) before P5e final audit.

## Next
- **Stage 3 / P5e:** Full audit, `docs/RELEASE_CHECKLIST.md`, bump to `0.4.0`, final hard stop.
- **Stage 3 / P5d:** `pyproject.toml` package data (`sample_vault`, `fixtures`), `python -m build` + `twine check`, fresh venv wheel smoke test, release workflow.
- **Stage 3 / P5e:** Full audit, `docs/RELEASE_CHECKLIST.md`, bump to `0.4.0`, final hard stop.
