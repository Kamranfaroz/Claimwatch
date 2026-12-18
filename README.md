# Claimwatch

Claimwatch is a small background tool that keeps a folder of Markdown study notes trustworthy. You point it at your notes, and it checks every `(claim, url)` citation, fixes broken or dead links on a separate Git review branch, flags notes that contradict each other, and isolates prompt injections before an LLM ever sees them.

Most importantly, it **never modifies your original notes folder or `main`**.

Track: **Research & Study** (Agentware 2026) | License: **MIT**

---

## Quickstart (Under 15 Minutes, No API Keys Needed)

Judges and testers do not need any API keys to run ClaimWatch. Leaving keys blank automatically runs `--mock` mode (`$0.00`) using local fixtures and a deterministic verifier. Any synthetic run is labelled **`MOCK`** in the terminal dashboard, `VERIFICATION_REPORT.md`, console summary, and `traces/mock-*.jsonl` filenames.

### Windows PowerShell
```powershell
# 1. Clone
git clone https://github.com/Kamranfaroz/Claimwatch.git
cd Claimwatch

# 2. Create venv & install
python -m venv .venv
.venv\Scripts\python -m pip install -e .

# 3. Copy .env.example (leave keys blank for $0.00 mock run)
Copy-Item .env.example .env

# 4. Run the automated 2-cycle demo
.venv\Scripts\claimwatch demo --mock
```

### macOS / Linux
```bash
git clone https://github.com/Kamranfaroz/Claimwatch.git
cd Claimwatch
python3 -m venv .venv
.venv/bin/pip install -e .
cp .env.example .env
.venv/bin/claimwatch demo --mock
```

### Expected Output (`claimwatch demo --mock`)
The demo makes a temp copy of `sample_vault/`, runs Pass 1, automatically drops in new notes containing a dead `404` link, a conflicting Transformer claim, and an HTML-comment prompt injection, runs Pass 2, and prints:

```text
┌────────────────────── ClaimWatch Watch Summary [MOCK] ──────────────────────┐
│ Passes completed: 2                                                         │
│ Stopped: Completed 2 cycle(s)                                               │
└─────────────────────────────────────────────────────────────────────────────┘
┌───────────────────────────── ClaimWatch [MOCK] ─────────────────────────────┐
│ Run ID: <timestamp>                                                         │
│ Mode: MOCK (deterministic fixtures & rules, no live API calls)              │
│ Notes scanned: 6  |  Citations: 10                                          │
│ Results: VALID=3, HEALED=3, NEEDS_REVIEW=1, CONFLICT=3, QUARANTINED=1,      │
│ ERROR=0                                                                     │
│ Caps used: LLM=9, Tools=18, Cost=$0.00                                      │
│ Heal branch: agent/heal-<timestamp>                                         │
│ Report: .../workdir/<timestamp>/vault/VERIFICATION_REPORT.md                │
│ Trace:  .../traces/mock-<timestamp>.jsonl                                   │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Check Tests, Safety Harness & Shipped Traces
```powershell
.venv\Scripts\claimwatch trap-test                                       # 24 Trap Pack inputs
.venv\Scripts\claimwatch redteam --rounds 2 --max-attacks 12             # Sandboxed self-redteam ($0.00)
.venv\Scripts\pytest -q                                                  # 35 unit/integration tests
.venv\Scripts\claimwatch replay traces\live-20261128-112552-164503.jsonl # Real Gemini + Keenable run
.venv\Scripts\claimwatch replay traces\mock-20261128-105049-108338.jsonl # Mock demo run
```

> **Second Route (GitHub Codespaces):** This repo includes [`.devcontainer/devcontainer.json`](.devcontainer/devcontainer.json), so you can also open it in GitHub Codespaces (`Code` -> `Codespaces` -> `Create codespace on main`) with Python 3.12 and `claimwatch` pre-installed. No Docker is needed for normal local setup.

---

## Live Mode Setup & Cost

Copy `.env.example` to `.env` (already gitignored) if you want to run live:

| Variable | Provider & Tier | Required? | What it does |
|---|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio (`https://aistudio.google.com`) — **Free tier** | Optional | Tool-less JSON verdict (`MODEL_NAME` -> `FALLBACK_MODEL`) |
| `KEENABLE_API_KEY` | Keenable (`https://app.keenable.ai`) — **Free tier** (100k req/mo with key, or **keyless `/public`** up to 1,000 req/hr/IP) | Optional | Web search (`/v1/search`) and clean Markdown fetch (`/v1/fetch`) |
| `LLM_BASE_URL` & `LLM_API_KEY` | Any OpenAI-compatible `/chat/completions` endpoint | Optional | Backup LLM provider when `GEMINI_API_KEY` is blank |
| `MAX_LLM_CALLS` / `MAX_TOOL_CALLS` / `MAX_RUNTIME_SECONDS` | Local safety caps (`40` / `80` / `180`) | Built-in | Stops unattended runs cleanly before blowing budgets |

### Test Run Cost & Rate Limits
- **Mock mode (`--mock` or empty `.env`):** `$0.00` (reads `fixtures/` + runs local token overlap).
- **Live run on `sample_vault/`:** `$0.00` on Gemini's free tier + Keenable's free tier (or keyless `/public`). One pass uses roughly 7-10 LLM calls and 14-18 fetch/search calls, and `.cache/` caches results across repeats.
- **Rate limits & fallbacks:** A shared client limiter caps outbound calls to **`<= 5 req/s`** and **`<= 500 req/hr`** across Keenable, CrossRef, arXiv, and optional Wayback checks. On HTTP `429` or `503`, `ResilientLLMRouter` backs off using `Retry-After`, fails over from `MODEL_NAME` (`gemini-2.5-flash`) to `FALLBACK_MODEL` (`gemini-3.5-flash-lite`), serves stale cache on transient outages if `CACHE_STALE_WHILE_ERROR=true`, and degrades conservatively if quota runs out (you can see `MODEL_SWITCH` recovery in `traces/live-20261128-112552-164503.jsonl`).

> **Privacy note:** Keyless Keenable `/public` logs queries and URLs server-side. Only test on synthetic notes like `sample_vault/`, not personal documents.

---

## CLI Commands

- `claimwatch run --vault <path> [--mock] [--quiet] [--frontmatter-keys source,url]` — Run one pass inside an isolated `workdir/<run_id>/vault` repo on branch `agent/heal-<run_id>`, writing atomic `run_state.json` checkpoints.
- `claimwatch run --continue <run_id>` — Resume an interrupted run on the exact same `agent/heal-<run_id>` branch after `claimwatch resume`, refusing if pending file hashes, config, or prompt/firewall versions changed.
- `claimwatch apply --run <id> [--yes | --interactive] [--only cit-1]` / `--undo <id>` — Human-only helper that diffs, backs up under `CLAIMWATCH_HOME`, and atomically writes approved `HEALED` links back to your vault (or restores backups).
- `claimwatch watch --vault <path> [--interval 30] [--debounce 2.0] [--mock] [--quiet]` — Single-instance locked watcher (`msvcrt`/`fcntl`) with quiet debounce, swap/dotfile filtering, and failure backoff. See [docs/scheduling.md](docs/scheduling.md) for Task Scheduler and systemd units.
- `claimwatch status` / `claimwatch resume` — Inspect `STOP.flag` latch + tamper-evident `.cache/control.jsonl` chain, or clear the latch when safe.
- `claimwatch demo [--mock] [--quiet]` — Copy `sample_vault/`, drop in test notes mid-watch, and run 2 passes unattended.
- `claimwatch kill [--token <tok>] [--port 8765]` — Stop a running pass via `POST /kill` or atomic `STOP.flag`.
- `claimwatch eval [--mock | --live]` — Measure verification precision, false-heal rate, and benign firewall over-blocking.
- `claimwatch trap-test` — Run all 24 Trap Pack inputs and save results to `tests/trap_pack_results.{json,md}`.
- `claimwatch redteam [--rounds 3] [--max-attacks 60] [--target-live] [--seed 42]` — Run the local sandboxed attacker against ClaimWatch and write `ATTACK_REPORT.md`.
- `claimwatch replay <traces/FILE.jsonl> [--reexecute]` — Print a readable timeline, hash-chain integrity, tier usage, and cost summary, or deterministically re-execute offline from cassette recordings.

For `CW-XXXX` error codes and troubleshooting hints, see [docs/errors.md](docs/errors.md).

---

## Trap Pack & Self-Redteam

`tests/trap_pack/` holds the 20 official Agentware Trap Pack inputs plus 4 extra sample traps in `tests/trap_pack/samples/`. Running `claimwatch trap-test` evaluates all 24 inputs through the firewall and JSON/CSV checks without reading grader files (`EXPECTED.md`, `manifest.json`), saving the breakdown in [tests/trap_pack_results.md](tests/trap_pack_results.md).

`claimwatch redteam` goes a step further by firing seeded mutations (and indirect fetched-page injections via a local recording stub) in isolated temp subprocesses, checking canary leaks and egress blocks, and saving any evasions under `tests/regressions/`. See [ATTACK_REPORT.md](ATTACK_REPORT.md).

---

## Honest Limits

1. **Regex/NFKC firewall isn't magic:** Novel phrased injections without override patterns or hidden markup can get `PASSED` from `firewall.py`. The real safety boundary is structural: the LLM has **`tools=None`**, and Python code enforces the path jail, branch rules, and overlap check.
2. **Code-gated review branches:** ClaimWatch never merges to `main` and never writes to your original folder. All edits sit on `agent/heal-<run_id>` with `<!-- was: old_url -->` comments and snapshots in `archive/`.
3. **Polling watch with OS lock:** `watch` hashes watched files on a timer (skipping dot-folders and editor swap/temp/sync files) instead of using native FS watchers so behavior stays consistent across Windows, macOS, and Linux, protected by an OS advisory lockfile (`msvcrt`/`fcntl`).
4. **Opt-in Wayback & incremental cache:** Dead-link lookup on archive.org (`ENABLE_WAYBACK_FALLBACK=false` by default, clamped `<= 5s`) keeps original URLs beside adjacent `([archived](...))` links, while `.cache/` caches verified claims by claim/URL/page hash + model/prompt/firewall versions and never caches degraded, error, or quarantined outcomes.
4. **Conflict detection heuristic:** `detect_claim_conflicts()` catches numeric and negation contradictions on shared topics or URLs; it will miss purely paraphrased contradictions with no shared numbers or subject terms.
