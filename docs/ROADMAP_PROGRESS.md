# Claimwatch Roadmap Progress

Last updated: 2026-12-17 | Current stage: **Stage 1 (`feat/v0.2.1`) - P3 next**

## Done
- **Stage 0 (`main` @ `v0.2.0`):** Cleaned stray redteam outputs, promoted 2 regression fixtures, verified 0 secrets in git history, tagged `v0.1-agentware-submission` and `v0.2.0`.
- **Stage 1 / P0 (`feat/v0.2.1`):** Configured `ruff` and `pyright` (`src/claimwatch/safety`), moved dev extras, switched `scholarly.py` XML parsing to `defusedxml`, added `CHANGELOG.md`, documented `pyright` baseline (`D-007`).
- **Stage 1 / Firewall Policy (`feat/v0.2.1`):** Implemented `src/claimwatch/safety/markdown_blocks.py` shared across `firewall.py`, `extract.py`, `loop.py`, and `gemini.py`; plain-text injection quotes in closed fences/inline code/blockquotes of user notes emit `INJECTION_EXAMPLE`, while obfuscations, unclosed fences, fetched pages, and sidecars remain strictly quarantined (`49 passed, 1 deselected`).
- **Stage 1 / P1 (`feat/v0.2.1` @ `573b205`):** Completed fixes `#1-#4` and `#6-#9`, rewrote `extract.py` with a pure-stdlib scanner checked against `markdown-it-py` + `hypothesis`, tightened `trap_runner.py` and `sanitize_note_label()`, added `claimwatch eval` (`tests/fixtures/eval_corpus.json`), and recorded the pre-P2 mock baseline (`docs/eval_baseline_p1_mock.json`).
- **Stage 1 / P2 (`feat/v0.2.1`):** Implemented `src/claimwatch/safety/grounding.py` (verbatim quote `>= 12` non-space chars + numeric/date/unit/negation agreement), added `"quote"` to `LLMVerdict`/prompts, recorded evidence spans in `VERIFICATION_REPORT.md` & traces, upgraded live/failover tests, and improved `claimwatch eval --mock` (`docs/eval_p2_mock.json`: precision `1.0000`, false-heal `0.0000`).

## In Progress
- None (ready to plan **Stage 1 / P3**).

## Blocked / Waiting on Approval
- None on `feat/v0.2.1` (push/merge/tags wait for Stage 1 completion).

## Next
- **Stage 1 / P3:** Hearth-style `KillSwitchTriggered(BaseException)`, `STOP.flag` latch + `control.jsonl` + `resume`/`status`, redesigned tripwires, `AUDIT_FSYNC` benchmark, `CW-XXXX` error codes + `docs/errors.md`, `--debug`, scrubbed crash logs, and a small mock redteam verification run.
