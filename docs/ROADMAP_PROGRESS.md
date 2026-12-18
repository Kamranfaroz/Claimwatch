# Claimwatch Roadmap Progress

Last updated: 2026-12-18 | Current stage: **Stage 3 (`feat/v0.4.0`) - P5a CI & security complete, awaiting commit approval**

## Done
- **Stage 0 (`main` @ `v0.2.0`):** Cleaned stray redteam outputs, promoted 2 regression fixtures, verified 0 secrets in git history, tagged `v0.1-agentware-submission` and `v0.2.0`.
- **Stage 1 (`main` @ `v0.2.1`):** Completed P0, Firewall Policy, P1, P2, and P3; passed offline suite + live Gemini tests (`gemini-2.5-flash` / `gemini-3.5-flash-lite`), merged and tagged `v0.2.1`.
- **Stage 2 (`main` @ `v0.3.0`):** Completed P4a (`apply`/`--undo`), P4b (opt-in Wayback), P4c (incremental verification cache), P4d (watch OS lock, debounce, `run --continue`), and P4e (`--frontmatter-keys`), merged and tagged `v0.3.0` (`81bacd9`).

## In Progress
- **Stage 3 / P5a (`feat/v0.4.0`):** Expanded `pyright` to full `src/` (`0` errors), added `ci.yml`, `security.yml`, `live-manual.yml`, `mutation.yml` (all SHA-pinned, `contents: read`), `.pre-commit-config.yaml`, `.gitleaks.toml`, `dependabot.yml`, and coverage gate (`fail_under = 82` on `86%` baseline).

## Blocked / Waiting on Approval
- Wait for user approval before committing P5a on `feat/v0.4.0`.

## Next
- **Stage 3 / P5b:** Scaled deterministic mock redteam (`200+` attacks, `BREACH = 0`), curated live redteam slice, `PARTIAL` triage, `tests/redteam/corpus.jsonl`, and `docs/redteam/v0.4.0.md`.
- **Stage 3 / P5c:** `THREAT_MODEL.md`, `SECURITY.md`, Mermaid diagram & `README.md` refresh with generated `eval` numbers, `CONTRIBUTING.md`, issue/PR templates, and `scripts/demo_script.md`.
- **Stage 3 / P5d:** `pyproject.toml` package data (`sample_vault`, `fixtures`), `python -m build` + `twine check`, fresh venv wheel smoke test, release workflow.
- **Stage 3 / P5e:** Full audit, `docs/RELEASE_CHECKLIST.md`, bump to `0.4.0`, final hard stop.
