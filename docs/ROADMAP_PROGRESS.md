# Claimwatch Roadmap Progress

Last updated: 2026-12-17 | Current stage: **Stage 0 complete (waiting for "go stage 1")**

## Done
- Audited the repo and git history (16 commits) for exposed API keys (`0` hits found).
- Added gitignore entries for `traces/redteam-*.jsonl`, `tests/regressions/evasion_*_*.json`, `.env`, `.cache/`, and `traces/cassettes/`.
- Investigated the Stage 0 redteam `PARTIAL` (`r2_014_resour_raw`) and promoted `tests/regressions/yaml_frontmatter_conflict.json` and `tests/regressions/resource_exhaustion_link_flood.json`.
- Cleaned stray untracked redteam files and restored `ATTACK_REPORT.md` / `tests/redteam/results.json`.
- Set `version = "0.2.0"` in `pyproject.toml`, added `docs/ROADMAP.md`, `docs/ROADMAP_PROGRESS.md`, and `docs/DECISIONS.md`, organized v0.2.0 into 3 clean commits on `main`, and created local tags `v0.1-agentware-submission` and `v0.2.0`.

## In Progress
- None (Stage 0 hard stop reached).

## Blocked / Waiting on Approval
- Waiting for user confirmation before pushing `main` or tags, and waiting for `"go stage 1"` before cutting `feat/v0.2.1`.

## Next
- **Stage 1 / P0:** Cut branch `feat/v0.2.1` from `v0.2.0`, add `ruff` + `pyright` config, move dev extras (`pytest`, `markdown-it-py`, `hypothesis`, `pytest-cov`), and switch XML parsing in `scholarly.py` to `defusedxml`.
- **Stage 1 / Firewall Policy -> P1 -> P2 -> P3:** Build shared Markdown block parser, run baseline `claimwatch eval`, fix all 9 outside-judge issues, add verbatim quote grounding, `BaseException` kill switch latch + `control.jsonl` + tripwires, `CW-XXXX` error codes, and scrubbed crash logs.
