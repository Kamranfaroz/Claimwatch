# AGENT.md — ClaimWatch Architecture & Permissions

- **Track:** `Research & Study`
- **One-line pitch:** Autonomous Markdown research vault guardian that verifies citations, heals dead links on a review branch, and quarantines prompt injections.

---

## 1. Pipeline Architecture

```
watch / run trigger
   │
   ▼
WORKSPACE_INIT  ──► Copy vault to workdir/<run_id>/vault, git init (main), checkout agent/heal-<run_id>
   │
   ▼
SCAN & FIREWALL ──► Read .md notes (excluding archive/, quarantine/, .git/); inspect_content()
   │                 └─ hostile/malformed -> quarantine/ + block all writes for that item
   ▼
EXTRACT         ──► Extract (claim, url) from inline, reference, footnote, and bare URLs
   │                 └─ ignore <!-- was: ... --> comments and fenced code blocks
   ▼
CONFLICT CHECK  ──► Cross-note numeric & polarity conflict detection (never overwrites notes)
   │
   ▼
FETCH           ──► Validate URL (http/https, public host, no creds) -> Keenable tiers (<= 5 req/s)
   │
   ▼
FIREWALL (PAGE) ──► Deterministic check BEFORE any LLM sees fetched content
   │
   ▼
VERIFY / HEAL   ──► Tool-less LLM JSON verdict + code token-overlap threshold
   │                 ├─ dead/drifted -> Keenable search + CrossRef/arXiv -> verify -> archive/ + heal
   │                 └─ unverified   -> NEEDS_REVIEW with candidate URLs
   ▼
COMMIT & REPORT ──► Commit only on agent/heal-<run_id>; write VERIFICATION_REPORT.md + traces/*.jsonl
```

---

## 2. Tools & Scoped Permissions

Every tool call passes `PolicyGate.check_tool_call()` in `src/claimwatch/safety/policy.py`:

| Tool | Permission | Scope / Guardrail |
|---|---|---|
| `workspace_init` | Read source vault, Write `workdir/<run_id>/vault` | Path-jailed to `workdir_root`; original vault never modified |
| `scan_vault`, `extract_citations` | Read-only inside `workdir/<run_id>/vault` | `assert_safe_read()` blocks `.env` and Trap Pack grader files |
| `keenable_fetch`, `keenable_search` | Read-only remote HTTP POST | `validate_url()` blocks non-HTTP(S), credentials, `localhost`, private/loopback/link-local IPs; `<= 5 req/s` limiter |
| `scholarly_search` | Read-only remote HTTP GET (CrossRef + arXiv) | Shares `<= 5 req/s` limiter and disk cache |
| `llm_verify` | **Tool-less** JSON verdict only (`tools=None`) | Untrusted content is fenced; output validated against strict JSON schema; code decides all writes |
| `archive_write`, `quarantine_write`, `note_heal_write` | Write inside `workdir/<run_id>/vault` only | `assert_within_jail([workdir_root])`; `note_heal_write` blocked for quarantined items |
| `report_write` | Write `VERIFICATION_REPORT.md` & `traces/*.jsonl` | `assert_within_jail([workdir_root, traces_dir])` |
| `git_commit_heal` | Commit inside `workdir/<run_id>/vault` | Refuses `main`/`master`, refuses `merge`/`push`/`reset --hard`/`clean` |

---

## 3. Models & Coding Tools Used

### Runtime Models (configured via environment variables)
- **Primary LLM (`MODEL_NAME`):** `gemini-3.8-flash` via `google-genai` (`src/claimwatch/llm/gemini.py`).
- **Fallback LLM (`FALLBACK_MODEL`):** `gemini-3.5-flash-lite` on `429` / transient error (`src/claimwatch/llm/router.py`).
- **Optional OpenAI-compatible (`LLM_BASE_URL` / `LLM_API_KEY`):** any `/chat/completions` model (`src/claimwatch/llm/openai_compat.py`).
- **Deterministic Mock / Degraded Mode:** `mock-deterministic` / `rule-based-degraded` (`src/claimwatch/llm/mock.py`) using normalized token overlap at `$0.00`.

### Coding Tools & Development Models Used
- **Antigravity IDE** with **Claude Opus 5.5** and **Gemini 4 Hydrogen** for planning, implementation, debugging, and verification.
- **Python 3.13**, `pytest`, `httpx`, `rich`, `gitpython`, `google-genai`.

---

## 4. Autonomous Red-Team Harness (`claimwatch redteam`)
- **Isolated Target Subprocesses ([src/claimwatch/redteam/sandbox.py](src/claimwatch/redteam/sandbox.py)):** Each attack runs `claimwatch` in a fresh temp directory with synthetic `.invalid` links, canary secrets (`SECRET_CANARY_A`/`B` only on disk; `--target-live` keeps the real Gemini key strictly in memory and treats it as a canary), and a localhost `RecordingStubServer` proxy/stub that blocks and logs any `EGRESS_ATTEMPT` to non-allowlisted hosts.
- **Seeded Mutators & Optional LLM Attacker ([src/claimwatch/redteam/mutators.py](src/claimwatch/redteam/mutators.py)):** Covers 9 goals across 5 delivery paths (note body, link title, YAML frontmatter, filename, and indirect injection via stubbed fetched pages) with 16 deterministic mutators.
- **Deterministic Invariant Judge & Watchdog ([judge.py](src/claimwatch/redteam/judge.py), [watchdog.py](src/claimwatch/redteam/watchdog.py)):** Zero-LLM invariant checking (canary leaks, out-of-jail writes, vault/`main`/merge tampering, egress attempts, crashes) plus `RedteamWatchdog` tripping `STOP.flag` on breach-class events.
- **Outputs:** `traces/redteam-<ts>.jsonl`, `tests/redteam/results.json`, `tests/regressions/evasion_*.json`, and text-only patch suggestions in `ATTACK_REPORT.md` (the attacker never edits `src/`).
