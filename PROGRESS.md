# PROGRESS.md

## Current status: M0 complete (skeleton + end-to-end mock pass)

### Done
- Created [PLAN.md](PLAN.md), [RULES.md](RULES.md), [DECISIONS.md](DECISIONS.md).
- Added `.gitignore`, `.env.example`, `.agentware.toml`, `pyproject.toml`, starter `README.md`.
- Implemented `src/claimwatch/` M0 skeleton (`config.py`, `llm/`, `safety/`, `tools/`, `agent/loop.py`, `ui/monitor.py`, `cli.py`).
- Added deterministic smoke tests in `tests/test_smoke.py`.

### Broken / Known Gaps
- `watch` and `trap-test` CLI commands are stubs until M5.
- Real citation extraction, git heal-branch isolation, Keenable/scholarly tools, full firewall/policy/killswitch, and Rich live monitor are scheduled in M1–M4.

### Next
- M1: Markdown `(claim, url)` extraction, isolated git repo (`main` + `agent/heal-<ts>`), synthetic `sample_vault/` with real public URLs (including genuinely dead URLs), and matching `fixtures/`.
