# Project Decisions

Simple notes on why key architecture choices were made. All paths are repo-relative.

| ID | Date | Choice | Why |
|---|---|---|---|
| D-001 | 2026-12-17 | Keep `ROADMAP.md`, `ROADMAP_PROGRESS.md`, and `DECISIONS.md` inside `docs/` with relative paths only. | Keeps the repo root clutter-free and avoids machine-specific local paths in commits. |
| D-002 | 2026-12-17 | Keep Markdown scanning pure stdlib at runtime; add `defusedxml` for arXiv XML; keep `pytest`, `ruff`, `pyright`, `markdown-it-py`, `hypothesis`, and `pytest-cov` in `dev` extras. | Lightweight runtime install without XML parser warnings, while keeping full property/differential testing in dev and CI. |
| D-003 | 2026-12-17 | Ignore raw `traces/redteam-*.jsonl` and `tests/regressions/evasion_*_*.json`; promote interesting cases under readable names. | Stops one-off redteam runs from flooding the repo while keeping meaningful regression cases tracked cleanly. |
| D-004 | 2026-12-17 | Shared Markdown block parser for Stage 1 firewall policy (`INJECTION_EXAMPLE` inside closed code/quotes of user notes; strict quarantine for obfuscation, unclosed fences, fetched pages, and sidecars). | Avoids false alarms when studying security papers without weakening defense on untrusted web content. |
| D-005 | 2026-12-17 | Isolate `claimwatch apply` (Stage 2) in its own human-only module backed by `CLAIMWATCH_HOME` manifests/backups and enforce non-importability from `agent/`, `tools/`, and `llm/`. | Preserves the strict rule that the autonomous agent never writes directly to the user's real vault. |
| D-006 | 2026-12-17 | Credit Hearth (`BaseException` kill switch, `control.jsonl`, `resume`, tripwires, `fsync`ed traces) and Durella (verbatim quote checks) and reimplement ideas from scratch. | Clean license hygiene and natural fit with Claimwatch's Git-branch workflow. |
| D-007 | 2026-12-17 | Scope `pyright` (`basic`) to `src/claimwatch/safety` first (`0` errors); track full-`src/` baseline (13 errors, including `gitpython` `TraversedTreeTup.data_stream` attribute typing in `redteam/sandbox.py` and `BudgetTracker.snapshot` dict typing in `agent/loop.py`) to burn down in Stage 3. | Lets safety-critical code stay type-checked now without blocking early phases on `gitpython` tree-traversal stub quirks. |
| D-008 | 2026-12-17 | Record `claimwatch eval --mock` baseline (`docs/eval_baseline_p1_mock.json`) before changing verification logic in P2, and normalize cassette snapshot writes to exact UTF-8 bytes so Windows `\r\n` never becomes `\r\r\n`. | Gives an honest before/after measurement for P2 quote + numeric grounding while keeping cassette replay byte-identical across platforms. |
