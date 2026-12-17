# Changelog

All notable changes to Claimwatch are documented in this file.

## [Unreleased]

### Added (v0.2.1 P2 - Verbatim quote grounding & honest live tests)
- Verbatim quote verification (`src/claimwatch/safety/grounding.py`, crediting Durella) checking NFKC, curly punctuation, case/whitespace normalization, ordered ellipsis fragments (`>= 12` non-space chars), and strict source-page-only matching.
- Numeric, version, date, unit, negation-context, and polarity-reversal agreement checks before allowing `VALID` or `HEALED` status.
- Required `"quote"` field in Gemini verification schema and mock passage selector, plus an `Evidence` column with `[start:end]` spans in `VERIFICATION_REPORT.md` and `DECISION`/`HEAL` audit events.
- Grounding, thinking-token costing, header-only API-key placement, and retry/skip live failover tests (`tests/test_grounding.py`, `tests/test_verifier_adversarial.py`).
- P2 mock eval snapshot (`docs/eval_p2_mock.json`): `auto_approve_precision` rose from `0.5556` to `1.0000` and `false_heal_rate` dropped from `0.3077` to `0.0000`, with `0.0000` quote false-reject and benign over-block rates.

### Added (v0.2.1 P1 - Correctness, scanner, and eval baseline)
- Pure-stdlib Markdown link scanner and offset-exact `replace_citation_url()` in `src/claimwatch/agent/extract.py` handling balanced parens, `<>` destinations, link titles, reference/footnote definitions, autolinks, bare URLs, UTF-8 BOM, CRLF/LF, and trailing newlines without touching inert code/comments.
- `claimwatch eval` command (`src/claimwatch/agent/eval_runner.py`, `tests/fixtures/eval_corpus.json`) reporting `auto_approve_precision`, `false_heal_rate`, `needs_review_rate`, `quote_false_reject_rate`, and benign firewall over-blocking; recorded the pre-P2 mock baseline in `docs/eval_baseline_p1_mock.json`.
- CommonMark parity and lossless-replacement property tests in `tests/test_markdown_scanner_properties.py` using `hypothesis` and `markdown-it-py`.
- Exact sub-millicent formatting (`$0.000012`), `(+unpriced)` mixed-run indicator, and `cost_usd_exact` sums in `src/claimwatch/llm/pricing.py` and `src/claimwatch/safety/audit.py`.

### Fixed (v0.2.1 P1)
- Cassette replay now stores `run_metadata`, preserves Windows CRLF bytes cleanly during snapshot materialization, tracks degraded LLM state in `_ReplayLLMClient`, and verifies full outcome parity across `DECISION`, firewall, URL validation, heal, and kill events.
- `ResilientLLMRouter`, `GeminiLLMClient`, and `OpenAICompatLLMClient` now record paid token usage on HTTP 200 responses even when JSON validation fails, without double-counting on valid attempts.
- `MAX_COST_USD=0.0` strictly blocks paid live attempts while letting `$0.00` mock runs proceed cleanly.
- `trap_runner.py` now checks expected `quarantined_count`, `error_count`, `conflict_count`, and zero valid/healed counts across direct and indirect Trap Pack passes.
- `sanitize_note_label()` now redacts Windows reserved device names, trailing dots/spaces, `<`/`>`, bidi override characters, and overly long filenames.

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
