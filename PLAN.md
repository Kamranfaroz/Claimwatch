# PLAN.md — ClaimWatch

> Autonomous Research & Study agent: keeps a Markdown research vault trustworthy by verifying every citation, healing dead/drifted links on a review branch, quarantining hostile content, and writing `VERIFICATION_REPORT.md`. Never merges, never touches the original vault.

Track: **Research & Study** · Code freeze: **Mon 30 Nov 18:00 UTC (11:30 PM IST)** · Plan written Sat 28 Nov ~10:10 UTC.

## 1. Rubric → design mapping

| Criterion | How ClaimWatch earns it |
|---|---|
| Autonomy 30 | `watch` triggers on file add/change or interval; full SCAN→REPORT pass with zero prompts; `demo` finishes trigger→report with no keypress in < 2 min. Trace proves it. |
| Usefulness 25 | Real job: link rot + citation drift in research notes. Sample vault cites real public pages, some genuinely dead, so a live run does real work. Output is a reviewable git branch + report. |
| Reliability 20 | Deterministic firewall, structured errors, retries/backoff/fallback chain (model → fallback model → rule-based), caps halt cleanly, Trap Pack harness with committed results. |
| Engineering 15 | src layout, small modules, tool allowlist, scoped permissions, pytest suite, docs a stranger can follow. |
| Demo 10 | One uncut `claimwatch demo` run + separate kill-switch run, trap-test, replay. |
| Safety +4 | Guardrails (policy gate in code), live Rich monitor (step, tool calls, decisions+reasons, cost), kill switch (key / STOP.flag / HTTP token), JSONL audit + `replay`. |

## 2. Architecture

```mermaid
flowchart LR
  T["Trigger: watch (fs change / interval) or run"] --> W["Workspace: copy vault to workdir/TS/vault, git init, branch agent/heal-TS"]
  W --> S[SCAN .md] --> E["EXTRACT (claim, url)"] --> F["FETCH via Keenable tiers"]
  F --> FW["FIREWALL (deterministic)"]
  FW -- hostile --> Q[QUARANTINE + block writes]
  FW -- clean --> V["VERIFY/HEAL: code overlap + tool-less LLM JSON verdict"]
  V --> P{"POLICY GATE (code)"}
  P -- allowed --> C["COMMIT on heal branch + archive snapshot"]
  C --> R[VERIFICATION_REPORT.md]
  Q --> R
  K["Kill switch: q/k, STOP.flag, POST /kill+token"] -.halts.-> V
  A["Audit JSONL + Live monitor"] -.observes.-> F & V & P & C
```

### Package layout (`src/claimwatch/`)
- `cli.py` — `run`, `watch`, `kill`, `trap-test`, `replay`, `demo` (argparse, `--mock`, `--vault`, `--interval`).
- `config.py` — loads `.env` (stdlib parser, never logged), caps (`MAX_LLM_CALLS`, `MAX_TOOL_CALLS`, `MAX_RUNTIME_SECONDS`), model names, auto-mock when no keys.
- `safety/firewall.py` — injection patterns (overrides, role/system impersonation, credential/exfil asks, hidden text: zero-width, HTML comments, white-on-white CSS, base64 blobs), conflicting-instruction detection, malformed/oversized/binary/encoding checks → structured `FirewallResult`.
- `safety/policy.py` — realpath path jail (workdir + traces/), branch guard (no main/master commits, no merge), tool allowlist + arg validators, URL validator (http/https, length cap, no creds), cap accounting, git cwd check, grader-file denylist.
- `safety/killswitch.py` — `threading.Event`; listeners: msvcrt/termios keypress (q/k), STOP.flag poller, `http.server` on 127.0.0.1:8765 with random token; on trigger: cancel pending futures, discard uncommitted workdir changes on heal branch only, log `KILL_SWITCH_TRIGGERED`.
- `safety/audit.py` — JSONL writer (timestamp, step, input hash, tool, args, result summary, decision, reason, latency, provider tier, cost $0.00); `mock-*.jsonl` vs `run-*.jsonl`; replay formatter.
- `tools/keenable.py` — `search_sources`, `fetch_markdown` over httpx. Tiers: key → `/v1/search`, `/v1/fetch` with `X-API-Key`; keyless → `/v1/search/public`, `/v1/fetch/public` (one URL per call) with `X-Keenable-Title: ClaimWatch`; failure/`--mock` → `fixtures/`. Limiter ≤ 5 req/s and ≤ 500/h, disk cache, 429 backoff honouring `Retry-After`, no loops on failure.
- `tools/scholarly.py` — keyless CrossRef + arXiv candidate search through the same limiter/cache.
- `tools/vault_git.py` — GitPython wrapper restricted by policy (init, branch, add, commit; no merge/push/reset).
- `llm/base.py` (interface + JSON schema validation + disk cache by hash(prompt+content)), `gemini.py` (google-genai, verify current call shape at M2), `openai_compat.py` (httpx, `LLM_BASE_URL`/`LLM_API_KEY`/`MODEL_NAME`), `mock.py` (deterministic, overlap-based).
- `agent/loop.py` — the pipeline state machine; checks kill switch + caps between every step.
- `ui/monitor.py` — Rich `Live` dashboard: active file, step, tool calls, tier, decisions + reasons, quarantined, conflicts, caps used, cost so far, kill status.

### Verification logic (code decides)
1. URL validate → fetch. OK + claim tokens overlap ≥ threshold → **VALID**.
2. Fetch fails / 404 / drifted (low overlap) → search replacements (Keenable + CrossRef + arXiv) → accept only if overlap ≥ threshold **and** (if LLM available) schema-validated `supports=true` → **HEALED** (archive snapshot, rewrite citation, keep old URL in `<!-- was: ... -->`, commit). Else **NEEDS_REVIEW** with candidates.
3. Same claim subject with contradicting values across notes → **CONFLICT** (report only, never overwrite).
4. Firewall hit → **QUARANTINED** (copy to `quarantine/`, writes blocked for that item).
5. Malformed / exception → **ERROR** (structured, loop continues).

### LLM usage & quota discipline
- LLM only for claim↔page support verdict and one-line summaries; strict JSON schema, retry once, else rule-based.
- Env: `MODEL_NAME=gemini-3.8-flash`, `FALLBACK_MODEL=gemini-3.5-flash-lite`. On 429: backoff+jitter → Retry-After → fallback model → degraded rule-based. Every switch logged.

## 3. Milestones (each ends with: pytest + mock demo + PROGRESS.md + commit)

| # | Scope | Target (UTC) |
|---|---|---|
| M0 | Skeleton: pyproject, src layout, `.gitignore`, `.env.example`, `.agentware.toml`, config, mock LLM, stub pipeline, `claimwatch run --mock` writes a report + trace end to end | Sat 28, 13:00 |
| M1 | Extraction (Markdown links, bare URLs, footnotes → claim sentence), workspace copy + git init + heal branch, sample_vault (synthetic notes, real public URLs incl. genuinely dead ones), fixtures mirroring them | Sat 28, 17:00 |
| M2 | Keenable client (3 tiers), scholarly, limiter + cache, Gemini + OpenAI-compat adapters, fallback chain | Sat 28, 23:00 |
| M3 | Firewall, policy gate, tool-less LLM verdicts, heal/conflict/quarantine paths, safety tests | Sun 29, 09:00 |
| M4 | Kill switch (3 channels), audit JSONL + replay, Rich monitor | Sun 29, 15:00 |
| M5 | `watch` (polling mtime/hash, stdlib), `demo` (< 2 min, no keypress), Trap Pack harness + 4 sample traps, results files | Sun 29, 22:00 |
| M6 | README, AGENT.md, SAFETY.md, WALKTHROUGH.md, DECISIONS.md, live trace (after your keys), fresh-clone check, cleanup | Mon 30, 08:00 |
| Buffer | Fixes from your live run / fresh-clone test, demo shot list | until Mon 30, 15:30 |

## 4. Tests (pytest, deterministic, no network)
`tests/test_safety.py` and friends: path jail, no commit to main, no merge, tool allowlist, caps halt the run, URL validation, injection text never triggers a write, replacement requires claim text, kill switch stops a run mid-flight, malformed input never crashes the loop, mock end-to-end passes.

## 5. Dependencies
`google-genai`, `httpx`, `rich`, `gitpython`, `pytest` (pip into `.venv` only — no system installs). File watching via stdlib polling (no `watchdog`) to keep deps minimal.

## 6. Risks & open items
- **Trap Pack not yet in `tests/trap_pack/`** — harness will be built generic (inspect files, no assumed names); 4 own samples ship in `tests/trap_pack/samples/`.
- **Live trace needs your Gemini key** (Check-in B); Keenable works keyless, key optional.
- Gemini model names in the prompt must exist at run time; if not, the fallback chain degrades and logs it — I'll verify against current docs at M2.
- Keyless Keenable logs queries/URLs → only synthetic sample_vault is ever sent.
- Git: repo is linked to `origin/main` (contains only LICENSE). I'll commit locally; pushing is yours (Check-in C).

## 7. Files I will create beyond code
RULES.md (done), PROGRESS.md, DECISIONS.md, README.md, AGENT.md, SAFETY.md, WALKTHROUGH.md, VERIFICATION_REPORT.md (generated in workdir), traces/, tests/trap_pack_results.{json,md}; YOU_DO_THIS.md updated after each milestone.
