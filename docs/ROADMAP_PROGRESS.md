# Claimwatch Roadmap Progress

Last updated: 2026-12-17 | Current stage: **Stage 1 (`feat/v0.2.1`) - Firewall Policy next**

## Done
- **Stage 0 (`main` @ `v0.2.0`):** Cleaned stray redteam outputs, promoted 2 descriptive regression fixtures, verified 0 secrets in git history, tagged `v0.1-agentware-submission` and `v0.2.0`.
- **Stage 1 / P0 (`feat/v0.2.1`):** Configured `ruff` and `pyright` (`src/claimwatch/safety`), moved dev extras (`pytest`, `pytest-cov`, `markdown-it-py`, `hypothesis`, `ruff`, `pyright`), switched `scholarly.py` XML parsing to `defusedxml`, added `CHANGELOG.md`, and documented the `pyright` / `gitpython` baseline (`D-007`).

## In Progress
- **Stage 1 / Firewall Policy:** Implement the shared Markdown block parser (`closed fences`, `inline code`, `blockquotes`) across `safety/firewall.py`, `agent/extract.py`, and LLM prompts, plus benign security-notes handling.

## Blocked / Waiting on Approval
- None on `feat/v0.2.1` (push/merge/tags still require explicit approval at Stage 1 completion).

## Next
- **Stage 1 / P1:** Fixes `#1-#4` and `#6-#9`, pure-stdlib citation scanner cross-checked against `markdown-it-py` + `hypothesis`, extended filename checks, and `claimwatch eval` baseline.
- **Stage 1 / P2:** Verbatim quote verification (ellipsis fragments, `>= 12` non-space chars, not satisfiable by claim alone) + numeric/date/unit checks + live test reliability.
- **Stage 1 / P3:** Hearth-style `KillSwitchTriggered(BaseException)`, `STOP.flag` latch + `control.jsonl` + `resume`/`status`, redesigned tripwires, `AUDIT_FSYNC` benchmark, `CW-XXXX` error codes + `docs/errors.md`, `--debug`, scrubbed crash logs, and a small mock redteam verification run.
