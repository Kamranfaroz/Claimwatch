# Claimwatch Roadmap Progress

Last updated: 2026-12-17 | Current stage: **Stage 1 (`feat/v0.2.1`) - P1 next**

## Done
- **Stage 0 (`main` @ `v0.2.0`):** Cleaned stray redteam outputs, promoted 2 regression fixtures, verified 0 secrets in git history, tagged `v0.1-agentware-submission` and `v0.2.0`.
- **Stage 1 / P0 (`feat/v0.2.1`):** Configured `ruff` and `pyright` (`src/claimwatch/safety`), moved dev extras, switched `scholarly.py` XML parsing to `defusedxml`, added `CHANGELOG.md`, documented `pyright` baseline (`D-007`).
- **Stage 1 / Firewall Policy (`feat/v0.2.1`):** Implemented `src/claimwatch/safety/markdown_blocks.py` shared across `firewall.py`, `extract.py`, `loop.py`, and `gemini.py`; plain-text injection quotes in closed fences/inline code/blockquotes of user notes emit `INJECTION_EXAMPLE`, while obfuscations, unclosed fences, fetched pages, and sidecars remain strictly quarantined (`49 passed, 1 deselected`).

## In Progress
- **Stage 1 / P1:** Fixes `#1-#4` and `#6-#9`, pure-stdlib Markdown scanner cross-checked against `markdown-it-py` + `hypothesis`, filename hardening, and `claimwatch eval` baseline.

## Blocked / Waiting on Approval
- None on `feat/v0.2.1` (push/merge/tags wait for Stage 1 completion).

## Next
- **Stage 1 / P2:** Verbatim quote check (ellipsis fragments, `>= 12` non-space chars, not satisfiable by claim alone) + numeric/date/unit agreement + honest live tests.
- **Stage 1 / P3:** Hearth-style `KillSwitchTriggered(BaseException)`, `STOP.flag` latch + `control.jsonl` + `resume`/`status`, redesigned tripwires, `AUDIT_FSYNC` benchmark, `CW-XXXX` error codes + `docs/errors.md`, `--debug`, scrubbed crash logs, and a small mock redteam verification run.
