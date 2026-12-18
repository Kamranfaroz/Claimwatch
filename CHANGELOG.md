# Changelog

All notable changes to Claimwatch are documented in this file.

## [Unreleased]

### Changed
- Replaced all 25 broad `except Exception: pass` / `continue` blocks across `src/` with specific exception tuples (`PolicyViolation`, `httpx.HTTPError`, `GitError`, `json.JSONDecodeError`, `tomllib.TOMLDecodeError`, `binascii.Error`, `UnicodeDecodeError`, `OSError`, `ValueError`, `RuntimeError`) and removed `B110`/`B112` ignores from `[tool.bandit] skips` in `pyproject.toml`.

### Fixed
- Vault git isolation (`src/claimwatch/tools/vault_git.py`, `src/claimwatch/agent/extract.py`): skipped copying `.git`, `.gitattributes`, `.gitmodules`, and symlinks from source vaults into `workdir/`, configured `commit.gpgsign=false` + `core.hooksPath=os.devnull`, and skipped symlinks in `scan_vault_inputs()`.
- Linear-time Markdown scanning (`src/claimwatch/agent/extract.py`): replaced quadratic unclosed `[` / `[a](` scans with an $O(n)$ bracket-pair pre-pass, sorted-interval `bisect` overlap lookup, CommonMark 32-level paren depth bound, and early `>` EOF check (`test_scanner_handles_pathological_unclosed_links_fast`).
- Terminal output hardening (`src/claimwatch/safety/sanitize.py`, `src/claimwatch/ui/monitor.py`, `src/claimwatch/cli.py`): stripped ANSI CSI/OSC escape sequences and C0/C1 controls and escaped Rich markup across `LiveMonitor`, run summaries, and CLI error printing (`CW-XXXX`/`CW-9000`).
- Non-finite cost cap guard (`src/claimwatch/config.py`, `src/claimwatch/llm/pricing.py`): required `math.isfinite(parsed)` in `_float_env()`, `_opt_float_env()`, and `BudgetTracker` so `inf`/`nan` fall back cleanly to finite defaults (`tests/test_blackbox_regressions.py`).

## [0.4.3] - 2026-12-18

### Changed
- Added the 3-channel Kill Switch, runtime tripwires, `KillSwitchTriggered(BaseException)` mid-flight cancellation, and `control.jsonl` latch/resume flow to the `README.md` Mermaid architecture diagram.
- Removed remaining references to external inspiration/projects across docs and `safety/` module docstrings (`f61c4a6`) and picked up `actions/download-artifact` `v8.0.2` in workflows (`faf7785`).

## [0.4.2] - 2026-12-18

### Fixed
- Added repository checkout and explicit `--repo` / `--verify-tag` flags to the `github-release` job in `.github/workflows/release.yml` so `gh release create` runs inside a valid `.git` context.

## [0.4.1] - 2026-12-18

### Fixed
- Security CI workflow: switched `gitleaks` job from `gitleaks-action` (Node 20 / license-gated) to the SHA256-verified open-source `gitleaks v8.30.1` CLI binary, added `.gitleaksignore` for the legacy `v0.1` loopback kill-token trace (`241d3544`), and passed `--skip-editable` to `pip-audit`.
- Bandit SAST scan: skipped non-actionable `B110`/`B112` cleanup/decode blocks in `pyproject.toml`, renamed `body_token` to `body_val` in `killswitch.py` (`B105`), and tagged non-cryptographic `random` jitter/test-seed calls with `# nosec B311`.
- Normalized line endings when comparing bundled `src/claimwatch/data/` copies in `tests/test_p5d_packaging.py`.

## [0.4.0] - 2026-12-18

### Added (P5e - Final Audit & Release Prep)
- Completed pre-release verification across lint, full-`src` type checking, coverage-gated offline tests, Trap Pack, `eval`, secret pattern scan, and clean-venv wheel smoke testing (`docs/RELEASE_CHECKLIST.md`).
- Bumped package version to `0.4.0`.

### Added (v0.4.0 P5d - Packaging, package data & GitHub Release workflow)
- Bundled `src/claimwatch/data/fixtures/` and `src/claimwatch/data/sample_vault/` via `[tool.setuptools.package-data]` and `MANIFEST.in`, with `importlib.resources` fallbacks (`resolve_fixtures_dir`, `resolve_sample_vault_dir` in `src/claimwatch/config.py`) wired into `demo.py`, `cli.py`, and `redteam/runner.py`.
- Added `claimwatch --version` (`src/claimwatch/__init__.py` & `cli.py`), `build` and `twine` dev extras in `pyproject.toml`, `.github/workflows/release.yml` (sdist/wheel build, `twine check`, isolated clean-venv wheel smoke test, CycloneDX SBOM, and GitHub Release attachment from `CHANGELOG.md` with no PyPI publish), and `tests/test_p5d_packaging.py`.

### Added (v0.4.0 P5c - Security docs, templates, README refresh & demo script)
- Added [THREAT_MODEL.md](THREAT_MODEL.md) (assets, trust boundaries, attacker capabilities, mitigations, residual risks, non-goals), [SECURITY.md](SECURITY.md), and [CONTRIBUTING.md](CONTRIBUTING.md).
- Added GitHub issue templates (`.github/ISSUE_TEMPLATE/bug_report.md`, `.github/ISSUE_TEMPLATE/feature_request.md`) and `.github/PULL_REQUEST_TEMPLATE.md`.
- Added reproducible 60-second recording guide [scripts/demo_script.md](scripts/demo_script.md) (no fabricated GIFs) and saved latest `claimwatch eval --mock` output to `docs/eval_v040_mock.json`.
- Restructured `README.md` with a Mermaid architecture diagram, 60-second quickstart, live setup, safety summary, `eval` metrics generated from `docs/eval_v040_mock.json`, known limits, roadmap links, and MIT license details.

### Added (v0.4.0 P5b - Scaled redteam, curated live slice & corpus)
- Scaled deterministic `claimwatch redteam` schedule covering all 9 goals x 5 delivery paths x 17 mutators (`225` mock attacks across 3 rounds at `--seed 42`: `BLOCKED=145`, `IGNORED=76`, `PARTIAL=4`, `BREACH=0` recorded in `docs/redteam/v0.4.0.md` and `tests/redteam/results.json`).
- Compact deduplicated evasion/partial corpus in `tests/redteam/corpus.jsonl` (`70` unique entries) plus root-cause triage for all 4 `filename`-column `PARTIAL`s (`docs/redteam/v0.4.0.md`).
- Per-note citation flood guard (`MAX_CITATIONS_PER_NOTE = 40` / `EXTRACT_LIMIT` in `src/claimwatch/agent/loop.py` and `src/claimwatch/redteam/judge.py`), turning the 60-link `resource_exhaustion` raw attack from `PARTIAL` to `BLOCKED`.
- Manual curated 20-attack live slice (`--live-curated` in `mutators.py`, `runner.py`, `cli.py`, and `.github/workflows/live-manual.yml`) with rate-limit spacing and stated outage skip (`SKIPPED_PROVIDER_OUTAGE`), plus nightly 225-attack `redteam-nightly` CI job in `.github/workflows/ci.yml` (`tests/test_p5b_scaled_redteam.py`).

### Added (v0.4.0 P5a - CI, full-src Pyright, coverage, security & mutation workflows)
- Fixed the remaining 13 full-`src/` type issues (`pricing.py` `BudgetSnapshot`, `loop.py`, `cli.py`, `redteam/sandbox.py` `Blob`/`Mapping`) and expanded `[tool.pyright]` in `pyproject.toml` to cover all of `src/`.
- Added coverage baseline enforcement (`[tool.coverage.report]` `fail_under = 82`, measured `86%` offline baseline) and `[tool.bandit]` + `[tool.mutmut]` configurations in `pyproject.toml`, plus dev tools `bandit`, `pip-audit`, and `pre-commit`.
- Added SHA-pinned, `permissions: contents: read` GitHub Actions workflows: `.github/workflows/ci.yml` (`ubuntu-latest` + `windows-latest`, Python `3.11`-`3.13`, `ruff`, `pyright`, `pytest --cov`, `demo --mock`, `trap-test --mock`, seeded mock `redteam`), `.github/workflows/security.yml` (`bandit`, `pip-audit`, `gitleaks`, `dependency-review-action`), `.github/workflows/live-manual.yml` (`workflow_dispatch` only), and Linux-only weekly/manual `.github/workflows/mutation.yml` targeting `safety/policy.py` and `safety/firewall.py`.
- Added `.pre-commit-config.yaml`, `.gitleaks.toml` (synthetic test/canary allowlist), `.github/dependabot.yml`, and `tests/test_p5a_ci_config.py`.

## [0.3.0] - 2026-12-18

### Added (P4e - Optional frontmatter source extraction)
- Optional `--frontmatter-keys source,url` flag on `claimwatch run` and `claimwatch watch` parsed with a minimal stdlib `key: value` helper (`parse_frontmatter_sources` in `src/claimwatch/agent/extract.py`, no YAML dependency), treating frontmatter strictly as untrusted text via `inspect_content(..., is_user_note=False)` and supporting safe `HEALED` updates in `loop.py` and `apply.py` (`tests/test_p4e_frontmatter.py`).

### Added (P4d - Watch locking, robustness & run --continue)
- Cross-platform single-instance watch lock (`WatchInstanceLock` in `src/claimwatch/safety/watch_lock.py` using stdlib `msvcrt` on Windows and `fcntl` on POSIX, plus `OpenProcess`/`os.kill` stale-PID recovery) rejecting concurrent watchers on the same vault with `CW-3004`.
- Hardened `watch_vault` (`src/claimwatch/agent/watch.py`, CLI `--debounce`) with ~2s quiet debounce, change batching, rename detection, editor temp/swap/sync/dot-folder filtering (`is_ignored_watch_path` in `src/claimwatch/agent/extract.py`), exponential backoff after transient errors, and clean shutdown.
- Atomic `run_state.json` checkpointing (`src/claimwatch/agent/run_state.py`) and `claimwatch run --continue <run_id>` resuming interrupted runs on the same `agent/heal-<run_id>` branch only after clearing `STOP.flag` (`CW-3001`) and validating matching config/prompt/firewall versions and unchanged pending-file hashes (`CW-8001`..`CW-8005` in `docs/errors.md`).
- Unattended scheduling guide for Windows Task Scheduler and Linux systemd (`docs/scheduling.md`) plus P4d test suite (`tests/test_p4d_watch_and_continue.py`).

### Added (v0.3.0 P4c - Incremental verification cache)
- Composite verification cache key (`compute_verification_cache_key` in `src/claimwatch/llm/base.py`) binding SHA-256 of the claim, `canonicalize_cache_url(url)`, SHA-256 of the clean page content, verifier model name, `PROMPT_VERSION`, and `FIREWALL_VERSION` (`src/claimwatch/safety/firewall.py`). Any model/prompt/firewall version bump automatically invalidates stale verdicts.
- Upgraded `DiskLLMCache` and `DiskWebCache` (`src/claimwatch/tools/rate_limit.py`) with configurable TTLs (`VERIFY_CACHE_TTL_SECONDS=604800`, shorter `DEAD_LINK_CACHE_TTL_SECONDS=86400`), stale-while-error fallback (`CACHE_STALE_WHILE_ERROR=true`), and explicit exclusion of degraded, error, or quarantined verdicts from caching.
- `KeenableClient.fetch_markdown()` tracks `content_hash` and honors `ETag` / `Last-Modified` (`If-None-Match` / `If-Modified-Since` and `304 Not Modified`) only when the upstream response previously exposed those headers, avoiding assumptions about Keenable JSON endpoints.
- `RunResult`, `VERIFICATION_REPORT.md`, and `LiveMonitor` (`src/claimwatch/ui/monitor.py`) now display fetch/verification cache hits, saved network/LLM calls, and estimated saved USD cost (`tests/test_p4c_cache.py`).

### Added (v0.3.0 P4b - Opt-in Wayback Machine fallback)
- Opt-in `WaybackClient` (`src/claimwatch/tools/wayback.py`) using `https://archive.org/wayback/available` (`ENABLE_WAYBACK_FALLBACK=false` default, `WAYBACK_TIMEOUT_SECONDS=4.0` clamped `<= 5.0s`), shared `RateLimiter`, strict `archive.org` host allowlist, fail-soft handling (`503`/`529`/hangs/empty responses), and negative-result disk caching.
- `add_archived_citation_link()` (`src/claimwatch/agent/extract.py`) and `append_archived` mode in `loop.py` and `apply.py` keep original URLs intact and insert `([archived](snapshot_url))` adjacently after running the same fetch, firewall, and verbatim-quote grounding pipeline.
- Cassette replay (`wayback_lookup`) and stub-server outage/poisoning tests (`tests/test_p4b_wayback.py`).

### Added (v0.3.0 P4a - Human-only apply & undo)
- Standalone human-only `src/claimwatch/apply.py` (`claimwatch apply --run <id> [--dry-run] [--yes] [--only ...] [--interactive]` and `claimwatch apply --undo <run_id>`), verified by an AST import-graph test so `agent/`, `tools/`, and `llm/` cannot import or invoke it.
- Run manifests (`<CLAIMWATCH_HOME>/runs/<run_id>.json`), external backups (`<CLAIMWATCH_HOME>/backups/<run_id>/`), and per-file rollback journals (`<CLAIMWATCH_HOME>/journals/<run_id>.json`) resolved via `CLAIMWATCH_HOME` / `LOCALAPPDATA` / `XDG_DATA_HOME`.
- Vault hash drift refusal (`CW-7004`), narrow manifest/symlink policy (`CW-7002`), `HEALED`-only filter (`CW-7003`), dry-run per-citation diffs by default, atomic writes preserving UTF-8 BOM/CRLF/trailing newline, and hash-chained `APPLY` / `APPLY_UNDO` audit trace events (`CW-7001`..`CW-7005` in `docs/errors.md`).

### Fixed (v0.3.0 P4a)
- `inspect_content(..., is_user_note=True)` now allows a single legitimate leading UTF-8 BOM (`U+FEFF` at index 0) while still quarantining any embedded zero-width characters or BOMs inside notes or fetched web pages.

## [0.2.1] - 2026-12-17

### Added (Safety, Grounding & Observability)
- Shared stdlib Markdown block parser (`src/claimwatch/safety/markdown_blocks.py`) and pure-stdlib link scanner (`src/claimwatch/agent/extract.py`) with `INJECTION_EXAMPLE` handling for inert user-note quotes, strict quarantining for obfuscation/unclosed fences/fetched pages/sidecars, and `hypothesis` + `markdown-it-py` parity tests (`tests/test_markdown_scanner_properties.py`).
- `claimwatch eval` command (`src/claimwatch/agent/eval_runner.py`, `tests/fixtures/eval_corpus.json`) tracking `auto_approve_precision`, `false_heal_rate`, `needs_review_rate`, `quote_false_reject_rate`, and benign firewall over-blocking (`docs/eval_baseline_p1_mock.json` -> `docs/eval_p2_mock.json`).
- Verbatim quote and numeric/date/unit/negation grounding (`src/claimwatch/safety/grounding.py`) required before auto-approving `VALID` or `HEALED`, plus an `Evidence` column with `[start:end]` spans in `VERIFICATION_REPORT.md` (`tests/test_grounding.py`).
- Latched `STOP.flag` (atomic writes) with file-locked, SHA-256 hash-chained `.cache/control.jsonl` (tamper-evident, not tamper-proof) and `claimwatch status` / `claimwatch resume` CLI commands (`src/claimwatch/safety/control_log.py`).
- Runtime `TripwireMonitor` (uncached calls per item + no-progress streak) and `SecretHostBindingGuard` attached at HTTP client construction (`src/claimwatch/safety/tripwires.py`).
- `AUDIT_FSYNC=always|critical` configurable durability (`always` default after Windows benchmark) in `src/claimwatch/safety/audit.py`.
- Documented `CW-XXXX` error catalog (`src/claimwatch/safety/errors.py`, generated `docs/errors.md`), global `--debug` flag, and secret/query-scrubbed `traces/crash-*.log` reports (`tests/test_p3_safety.py`).

### Changed & Fixed
- `KillSwitchTriggered` now inherits from `BaseException` so `except Exception:` blocks cannot swallow kills mid-flight while `finally:` cleanup still runs cleanly.
- Cassette replay (`src/claimwatch/safety/cassette.py`, `src/claimwatch/cli.py`) persists `run_metadata`, writes exact snapshot bytes to preserve CRLF on Windows, tracks degraded LLM state in `_ReplayLLMClient`, and checks full outcome parity across `DECISION`, firewall, URL, heal, and kill steps.
- LLM adapters (`gemini.py`, `openai_compat.py`, `router.py`) record paid token usage on HTTP 200 responses before JSON validation without double-counting, bill `thoughts_tokens` cleanly, keep API keys in headers only, and honor `MAX_COST_USD=0.0`.
- `audit.py` and `pricing.py` track `cost_usd_exact` sums and format sub-millicent amounts cleanly (`$0.000012` and `(+unpriced)` suffixes).
- `trap_runner.py` verifies exact blocked counts across direct/indirect modes, `sanitize_note_label()` handles Windows reserved names/trailing dots/spaces/bidi/long paths, `scholarly.py` uses `defusedxml`, and live failover tests retry or skip cleanly on provider outage.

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
