# Claimwatch Roadmap

Notes on how Claimwatch is going from its hackathon build (`v0.1.0`) to a reliable tool I can run on my own Markdown vaults (`v0.4.0`). All paths below are relative to the repo root.

## How We Work

- One stage and one branch at a time (`feat/v0.2.1`, `feat/v0.3.0`, `feat/v0.4.0`).
- After each phase: run `pytest -q -m "not live"`, `ruff`, and `pyright` (on `src/claimwatch/safety/`), update `CHANGELOG.md` and `docs/ROADMAP_PROGRESS.md`, and commit on the stage branch.
- Stop at the end of every stage with test results and open risks, and wait for `"go stage N"`. Never push, tag, merge, or install tools without asking.
- Never commit `.env`, `.cache/`, or `traces/cassettes/`. Keep API keys and local paths out of logs and docs.
- Reimplement good ideas from other repos myself and credit them properly (Hearth, Durella) after checking licenses.

## Stage 0: Clean v0.2.0 Baseline (`main`)

- Check repo history and changed files for leaked API keys (`AIza...`, `AQ....`, `keen_...`).
- Ignore noisy runtime/redteam files in `.gitignore` (`.env`, `.cache/`, `traces/cassettes/`, `traces/redteam-*.jsonl`, `tests/regressions/evasion_*_*.json`).
- Inspect the Stage 0 redteam `PARTIAL` and save useful edge cases under clear names.
- Split the `v0.2.0` work into clean commits, set version `0.2.0` in `pyproject.toml`, and tag `v0.1-agentware-submission` + `v0.2.0`.

## Stage 1: Correctness, Grounding, and Safer Failures (`v0.2.1`, `feat/v0.2.1`)

- **P0 (Tooling & deps):** Add `ruff` and `pyright` config (`src/claimwatch/safety/` first, noting `gitpython` stub limits). Move `pytest` along with `markdown-it-py`, `hypothesis`, and `pytest-cov` to `[project.optional-dependencies] dev`. Keep the runtime scanner pure stdlib and swap `xml.etree` in `src/claimwatch/tools/scholarly.py` for `defusedxml`.
- **Firewall Policy (first):** Build one shared Markdown block parser (closed code fences, inline code, blockquotes) shared by `safety/firewall.py`, `agent/extract.py`, and LLM prompt building. Plain-text injection phrases inside closed code/quote blocks of user notes trigger an `INJECTION_EXAMPLE` note instead of quarantining the whole file, while getting stripped from prompts, citations, and reports. Obfuscation tricks (zero-width, bidi, Unicode tags, hidden CSS/HTML, base64/hex) and unclosed fences still quarantine immediately. Fetched pages and sidecars remain strictly quarantined. Add a benign security-notes set to `eval`.
- **P1 (Correctness & baseline eval):** Fix bugs `#1-#4` and `#6-#9` (`replay --reexecute` degraded state + sidecars + full outcome match, 6-decimal Flash-Lite costs + `(+unpriced)`, strict `MAX_COST_USD=0.0`, counting paid tokens on bad JSON responses, strict `trap_runner.py` status counts, filename `<script>`/Windows-reserved/bidi/long-name sanitizing). Cross-check the stdlib citation scanner against `markdown-it-py` with `hypothesis` property tests (parens in URLs, `<>` destinations, refs, autolinks, titles, CRLF/BOM). Add `claimwatch eval` and record a baseline before touching verification.
- **P2 (Grounding):** Check that the LLM's verbatim `"quote"` actually appears in the cleaned page text (NFKC, case/whitespace-insensitive, ordered ellipsis pieces, at least 12 non-space chars, not just copied from the claim) plus numeric/date/unit checks, and show the quote in the report. Tighten live tests (retry + skip cleanly on outages, separate failover test, `tier == "gemini"` on primary only, thinking-token billing check, never put keys in URLs).
- **P3 (Safety & error codes):** Reimplement Hearth's `KillSwitchTriggered(BaseException)`, atomic `STOP.flag`, file-locked hash-chained `traces/control.jsonl`, `resume`/`status` CLI commands (noting tamper-evident vs tamper-proof), and runtime tripwires (uncached tool calls per item, no-progress check, key-to-host binding without inspecting auth headers). Benchmark `AUDIT_FSYNC=always|critical` before picking the default. Add `CW-XXXX` error codes + generated `docs/errors.md`, `--debug`, secret/query-scrubbed crash logs, and a small mock redteam check.

## Stage 2: Daily-Use Features (`v0.3.0`, `feat/v0.3.0`)

- **P4a (`claimwatch apply --run <id>`):** Separate human-only module with an import-graph test so `agent/`, `tools/`, and `llm/` cannot import it. Keep run manifests and backups under `CLAIMWATCH_HOME` (`LOCALAPPDATA` / XDG) with symlink checks, refuse if a vault file hash changed, default to dry-run diff, require `--yes` or confirmation, support `--only`, apply `HEALED` edits only, write atomically preserving CRLF/BOM/trailing newline, support rollback journal + `--undo <run_id>`, and log an `APPLY` audit event.
- **P4b (Opt-in Wayback fallback):** `ENABLE_WAYBACK_FALLBACK=false` by default, timeout `<= 5s`, fail-soft, negative cache, shared allowlist and rate limiter, read archive.org API docs first. Put archived snapshot links next to the original URL instead of deleting it.
- **P4c (Incremental cache):** Key on claim hash, canonical URL, page content hash, model, prompt version, and firewall version, with 7-day TTL, shorter dead-link TTL, stale-while-error, conditional headers only if supported by the tier, and savings shown in report/monitor.
- **P4d (Watch locking & continue):** Stdlib lockfile (`msvcrt`/`fcntl`) with stale-PID check, ~2s debounce, ignore swap/temp/sync files and dot-folders, atomic `run_state.json`, `claimwatch run --continue <run_id>` (hash/version checked; kept separate from latch `resume`), plus Task Scheduler and systemd notes.
- **P4e (Optional frontmatter):** `--frontmatter-keys source,url` stdlib `key: value` parser sent through the firewall.

## Stage 3: CI, Security, and Scaled RedTeam (`v0.4.0`, `feat/v0.4.0`)

- **P5a (CI & checks):** GitHub Actions on `windows-latest` and `ubuntu-latest` for Python `3.11-3.13` (pinned SHAs, `contents: read`), running `ruff`, `pyright`, offline `pytest --cov`, `demo --mock`, `trap-test`, mock redteam, `bandit`, `pip-audit`, `gitleaks`, pre-commit, Dependabot, manual-only live test workflow, and Linux-only weekly mutation testing on `safety/policy.py` and `safety/firewall.py`.
- **P5b (Scaled redteam):** 200+ deterministic mock attacks in CI (`BREACH = 0`) plus a 15-25 attack manual `--target-live` slice, triage all `PARTIAL`s, compact `tests/redteam/corpus.jsonl`, and versioned `docs/redteam/vX.Y.Z.md`.
- **P5c (Docs & demo script):** `THREAT_MODEL.md`, `SECURITY.md`, Mermaid diagram, updated `README.md` with real `eval` output metrics, `CONTRIBUTING.md`, `CHANGELOG.md`, credits/licenses, and `scripts/demo_script.md` for recording a clip myself.
- **P5d (Packaging):** Ship `sample_vault` and `fixtures` as package data with `importlib.resources` fallback in `config.py`/`demo.py`, check `python -m build` + `twine check`, test installing the wheel into a fresh venv, wire GitHub Release artifacts (no auto-PyPI publish).
- **P5e (Final audit):** Run all checks, fill `docs/RELEASE_CHECKLIST.md`, bump to `0.4.0`, final hard stop.
