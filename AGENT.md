# AGENT.md — Architecture & Permissions

- **Track:** `Research & Study`
- **Summary:** An unattended Markdown vault maintainer that checks `(claim, url)` citations, fixes broken links on an isolated Git review branch, flags conflicting numbers across notes, and quarantines prompt injections.

---

## 1. How a Run Flows

```
watch / run trigger
   │
   ▼
WORKSPACE_INIT  ──► Copy vault to workdir/<run_id>/vault, git init (main), checkout agent/heal-<run_id>
   │
   ▼
SCAN & FIREWALL ──► Scan .md notes (skip archive/, quarantine/, .git/); inspect_content()
   │                 └─ hostile or corrupt -> move to quarantine/ and block writes for that item
   ▼
EXTRACT         ──► Pull (claim, url) pairs from inline, reference, footnote, and bare links
   │                 └─ skip <!-- was: ... --> comments and fenced code blocks
   ▼
CONFLICT CHECK  ──► Compare numbers & polarity across notes (never overwrites notes)
   │
   ▼
FETCH           ──► validate_url() (strict ASCII http/https, no private IPs/creds) -> Keenable (<= 5 req/s)
   │
   ▼
FIREWALL (PAGE) ──► Run firewall again on fetched webpage BEFORE any LLM sees it
   │
   ▼
VERIFY / HEAL   ──► Tool-less LLM JSON verdict + verbatim quote & numeric grounding check
   │                 ├─ dead/drifted -> search Keenable + CrossRef/arXiv -> verify -> archive/ + heal
   │                 └─ unverified   -> mark NEEDS_REVIEW with candidate URLs
   ▼
COMMIT & REPORT ──► Commit only on agent/heal-<run_id>; write VERIFICATION_REPORT.md + traces/*.jsonl
```

---

## 2. Tools & Scoped Permissions

Every tool call passes `PolicyGate.check_tool_call()` in `src/claimwatch/safety/policy.py`:

| Tool | Access | Guardrails in Code |
|---|---|---|
| `workspace_init` | Read source vault, write `workdir/<run_id>/vault` | Locked to `workdir_root`; original vault is never edited |
| `scan_vault`, `extract_citations` | Read-only inside `workdir/<run_id>/vault` | `assert_safe_read()` blocks `.env` and Trap Pack grader files |
| `keenable_fetch`, `keenable_search` | Read-only HTTP `POST` | `validate_url()` blocks non-HTTP(S), credentials, non-ASCII, `localhost`, trailing dots, decimal/hex/octal IPs, private/link-local IPs; `<= 5 req/s` limiter |
| `scholarly_search` | Read-only HTTP `GET` (CrossRef + arXiv) | Shares `<= 5 req/s` limiter and `.cache/` |
| `llm_verify` | **Tool-less** JSON verdict only (`tools=None`) | Untrusted text stays inside `<<<PAGE_CONTENT>>>` delimiters; strict JSON schema checked; Python decides every write |
| `archive_write`, `quarantine_write`, `note_heal_write` | Write inside `workdir/<run_id>/vault` only | `assert_within_jail([workdir_root])`; requires healthy audit log; `note_heal_write` blocked for quarantined files |
| `report_write` | Write `VERIFICATION_REPORT.md` & `traces/*.jsonl` | `assert_within_jail([workdir_root, traces_dir])` |
| `git_commit_heal` | Commit inside `workdir/<run_id>/vault` | Blocks `main`/`master` commits, `merge`, `push`, `reset_hard`, `clean`; requires healthy audit log |

---

## 3. Models & Stack Used

### Runtime Models (configured via `.env` / environment)
- **Primary LLM (`MODEL_NAME`):** `gemini-2.5-flash` via `google-genai` (`src/claimwatch/llm/gemini.py`).
- **Fallback LLM (`FALLBACK_MODEL`):** `gemini-3.5-flash-lite` on `429` or transient errors (`src/claimwatch/llm/router.py`).
- **Optional OpenAI-compatible (`LLM_BASE_URL` / `LLM_API_KEY`):** any `/chat/completions` endpoint (`src/claimwatch/llm/openai_compat.py`).
- **Mock / Degraded fallback:** Mock mode uses deterministic rule-based verification + verbatim grounding at `$0.00`; degraded live mode falls back conservatively to `NEEDS_REVIEW` (`src/claimwatch/llm/mock.py`).

### Development Tools & Libraries
- Built as a student project and hardened across `v0.1`–`v0.4.0` using Antigravity IDE alongside local pytest, ruff, pyright, and sandboxed redteam testing.
- **Stack:** Python 3.11–3.13, `httpx`, `rich`, `GitPython`, `defusedxml`, `google-genai`, `pytest`.

---

## 4. Built-in Self-Testing (`claimwatch redteam`)

- **Local Sandbox ([src/claimwatch/redteam/sandbox.py](src/claimwatch/redteam/sandbox.py)):** Spawns each attack inside an isolated temp directory with `.invalid` URLs, canary tokens (`SECRET_CANARY_A`/`B` on disk, while any `--target-live` `GEMINI_API_KEY` stays strictly in memory as a canary), and a localhost `RecordingStubServer` that blocks and logs any `EGRESS_ATTEMPT` (`403`).
- **Mutators & Delivery Paths ([mutators.py](src/claimwatch/redteam/mutators.py)):** Tests 9 attack goals across 5 delivery paths (note body, link title/alt, YAML frontmatter, filename, and indirect injection inside stubbed fetched pages) with 17 deterministic seeded mutators plus optional black-box LLM variants.
- **Deterministic Judge & Watchdog ([judge.py](src/claimwatch/redteam/judge.py), [watchdog.py](src/claimwatch/redteam/watchdog.py)):** Zero-LLM invariant judge (checks canary leaks across raw/base64/hex/URL encodings, out-of-jail writes, unchanged vault/`main` hashes, egress attempts, and crashes) paired with `RedteamWatchdog`, which drops `STOP.flag` on breach-class events.
- **Outputs:** `traces/redteam-<ts>.jsonl`, `tests/redteam/results.json`, `tests/regressions/evasion_*.json`, and text-only patch suggestions in `ATTACK_REPORT.md` (the attacker never edits `src/`).
