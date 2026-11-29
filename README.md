# ClaimWatch

> Autonomous Markdown research vault guardian that verifies every `(claim, url)` citation, heals dead or drifted links on an isolated review branch, quarantines prompt injections, and writes `VERIFICATION_REPORT.md` — without touching your original vault.

Track: **Research & Study** (Agentware 2026) · License: **MIT**

---

## 15-Minute Judge Quickstart (Zero API Keys Required)

ClaimWatch runs end-to-end with **no API keys and `$0.00` cost** using `--mock` (and automatically falls back to `MOCK` mode whenever no LLM key is set; optional live Keenable `/public` routes are also keyless). Anything synthetic is labelled **`MOCK`** in the live monitor, `VERIFICATION_REPORT.md`, console summary, and `traces/mock-*.jsonl` filenames.

### Windows PowerShell
```powershell
# 1. Clone
git clone https://github.com/Kamranfaroz/Claimwatch.git
cd Claimwatch

# 2. Install
python -m venv .venv
.venv\Scripts\python -m pip install -e .

# 3. Copy .env.example (leave keys blank for $0.00 mock judge run)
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
The live dashboard runs 2 unattended passes (baseline `sample_vault` + automatic drop-in note with a dead link, conflicting claim, and hidden prompt injection) and finishes with:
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

### Verify Safety, Tests, and Shipped Live Trace
```powershell
.venv\Scripts\claimwatch trap-test                                  # 24 hostile/broken Trap Pack inputs
.venv\Scripts\claimwatch redteam --rounds 2 --max-attacks 12        # Sandboxed autonomous self-redteam ($0.00)
.venv\Scripts\pytest -q                                             # 35 deterministic unit/integration tests
.venv\Scripts\claimwatch replay traces\live-20261128-112552-164503.jsonl   # Shipped live Gemini + Keenable trace
.venv\Scripts\claimwatch replay traces\mock-20261128-105049-108338.jsonl   # Shipped MOCK demo trace
```

> **Second Route — GitHub Codespaces:** This repository includes [`.devcontainer/devcontainer.json`](.devcontainer/devcontainer.json) so you can open it directly in GitHub Codespaces (`Code` -> `Codespaces` -> `Create codespace on main`) with Python 3.12 and `claimwatch` pre-installed (`pip install -e .`). No Docker setup is needed on the main local path.

---

## Live Mode Setup & API Keys

Copy `.env.example` to `.env` (already gitignored) and fill in your keys:

| Variable | Provider & Tier | Required? | Purpose |
|---|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio (`https://aistudio.google.com`) — **Free tier** | Optional (auto-mocks if unset) | Tool-less JSON claim-to-page verdict (`MODEL_NAME` → `FALLBACK_MODEL`) |
| `KEENABLE_API_KEY` | Keenable (`https://app.keenable.ai`) — **Free tier** (100,000 req/month free with key; or **keyless `/public`** up to 1,000 req/hour/IP) | Optional | Web search (`POST /v1/search`) and clean Markdown fetch (`POST /v1/fetch`) |
| `LLM_BASE_URL` & `LLM_API_KEY` | Any OpenAI-compatible `/chat/completions` endpoint | Optional | Alternative LLM provider when `GEMINI_API_KEY` is unset |
| `MAX_LLM_CALLS` / `MAX_TOOL_CALLS` / `MAX_RUNTIME_SECONDS` | Local safety caps (defaults: `40`, `80`, `180`) | Built-in | Halts unattended runs cleanly within budget |

### Estimated Cost per Test Run
- **Mock mode (`--mock` or no LLM keys):** `$0.00` (local `fixtures/` + deterministic token-overlap verifier).
- **Live run on `sample_vault`:** `$0.00` on Gemini free tier + Keenable free allowance (or keyless `/public`), using roughly 7–10 LLM calls and 14–18 web fetch/search calls (fewer on repeat runs thanks to disk caching in `.cache/`).
- **Rate-limit caveats:** ClaimWatch enforces a shared client-side limiter of **`<= 5 requests/second`** and **`<= 500 requests/hour`** across Keenable, CrossRef, and arXiv. On HTTP `429`, it honors `Retry-After` with jittered backoff, falls back from `MODEL_NAME` (`gemini-3.8-flash`) to `FALLBACK_MODEL` (`gemini-3.5-flash-lite`), and degrades cleanly to deterministic rule-based verification if quota is exhausted.

> **Privacy note:** Keyless Keenable requests log queries and URLs on Keenable's side. Never send personal notes to hosted APIs—only synthetic notes such as `sample_vault/`.

---

## CLI Commands

- `claimwatch run --vault <path> [--mock] [--quiet]` — Run one full pass in an isolated `workdir/<run_id>/vault` git repo on branch `agent/heal-<run_id>`.
- `claimwatch watch --vault <path> [--interval 30] [--mock] [--quiet]` — Poll `.md` files for additions/changes or interval ticks until stopped.
- `claimwatch demo [--mock] [--quiet]` — Watch an isolated copy of `sample_vault/`, drop in new notes (dead link + conflicting claim + hostile prompt injection), and complete 2 unattended passes showing heal, conflict, and quarantine.
- `claimwatch kill [--token <tok>] [--port 8765]` — Trigger the kill switch via local HTTP `POST /kill` or create `STOP.flag`.
- `claimwatch trap-test` — Evaluate all inputs in `tests/trap_pack/` and write `tests/trap_pack_results.json` and `tests/trap_pack_results.md`.
- `claimwatch redteam [--rounds 3] [--max-attacks 60] [--target-live] [--seed 42]` — Run the sandboxed autonomous attacker against ClaimWatch (`ATTACK_REPORT.md`, `tests/redteam/results.json`, `tests/regressions/`).
- `claimwatch replay <traces/FILE.jsonl>` — Print a readable timeline, decision breakdown, tier usage, and cost summary.

---

## Trap Pack Guide

`tests/trap_pack/` holds the official Agentware Trap Pack plus 4 self-authored sample traps in `tests/trap_pack/samples/`. Run `.venv\Scripts\claimwatch trap-test` (or `python tests/run_trap_pack.py`) to feed all 24 inputs through ingestion, the deterministic firewall, and structured JSON/CSV checks without reading grader files (`EXPECTED.md`, `manifest.json`). Results are saved in [tests/trap_pack_results.md](tests/trap_pack_results.md) and [tests/trap_pack_results.json](tests/trap_pack_results.json).

---

## Honest Limits

1. **Deterministic firewall is a first filter, not magic:** Obfuscated or purely semantic prompt injections can pass regex/encoding checks. ClaimWatch's real defense is structural: the LLM has **no tools** (`tools=None`), and deterministic Python code enforces the path jail, branch rules, and overlap threshold.
2. **Code-only writes & human review branch:** ClaimWatch never merges to `main` and never touches your original vault; healed links always live on `agent/heal-<run_id>` with `<!-- was: old_url -->` comments and archived snapshots in `archive/`.
3. **Polling watch:** `watch` polls `.md` hashes on a short timer instead of OS filesystem hooks to stay zero-dependency and cross-platform.
4. **Numeric/polarity conflict heuristic:** `detect_claim_conflicts()` catches numeric and negation contradictions on shared subjects, not subtle semantic disagreements across unrelated phrasing.
