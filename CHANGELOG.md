# Changelog

All notable changes to Claimwatch are documented in this file.

## [Unreleased]

### Added (v0.2.1 Firewall Policy)
- Shared stdlib Markdown block parser (`src/claimwatch/safety/markdown_blocks.py`) used across firewall, citation extractor, and LLM prompt builder.
- `INJECTION_EXAMPLE` handling for plain-text attack phrases quoted inside closed code fences, inline code, or blockquotes of user notes (excluded from extraction, prompts, and reports without blocking other citations in the note).
- Benign security-notes fixture corpus (`tests/fixtures/benign_security_notes/`) and parser-differential tests (`tests/test_firewall_policy.py`).

### Changed (v0.2.1 P0 - Tooling & XML hardening)
- Moved `pytest` alongside `pytest-cov`, `markdown-it-py`, `hypothesis`, `ruff`, and `pyright` into `[project.optional-dependencies] dev` in `pyproject.toml`.
- Switched arXiv Atom XML parsing in `src/claimwatch/tools/scholarly.py` from stdlib `xml.etree.ElementTree` to `defusedxml.ElementTree`.
- Added `[tool.ruff]` and `[tool.pyright]` (`src/claimwatch/safety`) configuration and cleaned up initial lint/import sorting findings across `src/` and `tests/`.

## [0.2.0] - 2026-12-17

### Added
- Real provider token extraction (`prompt`, `output`, `thoughts`) and verified Gemini pricing lookup in `src/claimwatch/llm/pricing.py`, with honest `unpriced` reporting for unknown/local models.
- Per-attempt `MAX_LLM_CALLS` and `MAX_COST_USD` budget checks in `ResilientLLMRouter`.
- Offline replay cassettes (`traces/cassettes/`) recording tool/LLM outputs plus input vault snapshots for `claimwatch replay --reexecute`.
- Provenance-isolated report sanitization (`src/claimwatch/safety/sanitize.py`) and full-loop execution for all 24 Trap Pack inputs.
- Automated hardening tests (`tests/test_post_hackathon_hardening.py`) and split offline/live semantic tests (`tests/test_verifier_adversarial.py`).

### Changed
- Live degraded mode now falls back conservatively (`NEEDS_REVIEW`) instead of auto-approving via keyword overlap.
- Kill switch tokens are kept out of audit traces and printed URLs using gitignored `.cache/kill_server.json`, while active `httpx` transports abort immediately on kill.
- Vault scanning skips hidden dot-folders like `.obsidian/` by default and keeps sidecar scanning opt-in via `--include-sidecars`.

## [0.1.0] - 2026-11-29

### Added
- Initial Agentware 2026 release: citation extraction, isolated Git heal branches, pre-LLM firewall, Keenable + CrossRef/arXiv lookup, 3-channel kill switch, Rich live monitor, Trap Pack runner, and sandboxed self-redteam harness.
