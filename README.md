# Claimwatch

Claimwatch is a background tool for keeping Markdown study and research notes trustworthy. Point it at a folder of notes and it extracts every `(claim, url)` citation, checks sources against live pages, repairs dead links on an isolated Git review branch, flags conflicting numbers across notes, and stops prompt injections before any LLM sees them.

Most importantly, the automated agent **never changes your original vault or `main`**. You can look over the diffs on `agent/heal-*` first and apply them yourself with human-only `claimwatch apply --run <id> --yes`.

Claimwatch was originally made by me and [Baheeja Bilal](https://github.com/baheejabilal) to be presented in [Agentware-2026](https://agentwarehack.com/) by [Raptors](https://www.raptors.dev/) and ranked in the top 17% of all participants, leaderboard results are at the [Winner Leaderboard](https://agentwarehack.com/winners/), but since then we have changed and improved some things and also fixed some bugs, all those details are mentioned in the [changelog](CHANGELOG.md).

License: **MIT** ([LICENSE](LICENSE))

---

## 60-Second Quickstart (`$0.00`, No API Keys Required)

Leaving `.env` keys blank runs `--mock` mode (`$0.00`) using local `fixtures/` and deterministic rules. Mock runs are clearly marked **`MOCK`** in the monitor panel, report header, console summary, and `traces/mock-*.jsonl`.

### Windows PowerShell

```powershell
git clone https://github.com/Kamranfaroz/Claimwatch.git
cd Claimwatch
python -m venv .venv
.venv\Scripts\python -m pip install -e .
Copy-Item .env.example .env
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

You can also run it in GitHub Codespaces via [`.devcontainer/devcontainer.json`](.devcontainer/devcontainer.json), or follow [scripts/demo_script.md](scripts/demo_script.md) if you want to record a 60-second terminal walkthrough.

### What `claimwatch demo --mock` Does

The demo copies `sample_vault/` into a scratch workspace, runs Pass 1, drops in a dead `404` link, a conflicting Transformer figure, and an HTML-comment prompt injection, runs Pass 2, and prints the summary (`agent/heal-<run_id>`, `QUARANTINED`, `CONFLICT`, `HEALED`, `Cost=$0.00`).

---

## Architecture

```mermaid
flowchart TD
    V["Real Vault (--vault)"] -->|"Copy only (agent never writes here)"| W["Isolated Git Repo (workdir/run_id/vault)"]
    W -->|"Checkout agent/heal-run_id (main untouched)"| F1["Input Firewall + Shared Block Parser"]
    F1 -->|"QUARANTINED / CONFLICT"| Q["quarantine/ (writes blocked)"]
    F1 -->|"Clean + INJECTION_EXAMPLE spans stripped"| E["Stdlib Citation & Frontmatter Scanner"]
    E -->|"Exceeds 40 links/note"| LF["EXTRACT_LIMIT (ERROR row skipped)"]
    E -->|"validate_url() strict ASCII HTTP/HTTPS"| FE["Keenable Fetch + Web Cache / Opt-in Wayback"]
    FE -->|"Untrusted webpage"| F2["Page Firewall (is_user_note=False)"]
    F2 -->|"Tool-less LLM (tools=None) + LLM Cache"| G["Verbatim Quote + Numeric Grounding Check"]
    KS["Kill Switch + Tripwires (q/k, STOP.flag, POST /kill)"] -.->|"KillSwitchTriggered(BaseException) aborts HTTP/LLM mid-flight"| FE
    KS -.->|"Secret host binding + cap/loop tripwire"| F2
    KS -->|"Discards uncommitted edits + latches STOP.flag"| CL["control.jsonl (requires claimwatch resume)"]
    G -->|"VALID / HEALED / NEEDS_REVIEW / CONFLICT"| R["VERIFICATION_REPORT.md + Audit Hash Chain"]
    R -.->|"Human-only CLI (AST isolated from agent)"| AP["claimwatch apply --run ID --yes / --undo"]
    AP -->|"Atomic write + CLAIMWATCH_HOME backups"| V
```

See [AGENT.md](AGENT.md) for the exact step trace and tool permissions.

---

## Live Mode Setup & Cost

Copy [.env.example](.env.example) to `.env` (gitignored) to verify live citations:

| Variable | Provider & Tier | What it does |
|---|---|---|
| `GEMINI_API_KEY` | Google AI Studio — **Free tier** | Primary `gemini-2.5-flash` -> fallback `gemini-3.5-flash-lite` tool-less JSON verdicts |
| `KEENABLE_API_KEY` | Keenable — **Free tier** (100k req/mo with key, or **keyless `/public`** up to 1,000 req/hr/IP) | Web search and clean Markdown fetch (optional; falls back to `/public` if blank) |
| `LLM_BASE_URL`, `LLM_API_KEY` | Any OpenAI-compatible `/chat/completions` endpoint | Optional backup LLM when `GEMINI_API_KEY` is blank |
| `ENABLE_WAYBACK_FALLBACK` | Internet Archive Availability API | Optional dead-link fallback (`false` by default, timeout clamped `<= 5s`, appends `([archived](...))`) |
| `VERIFY_CACHE_TTL_SECONDS`, `DEAD_LINK_CACHE_TTL_SECONDS` | Local `.cache/` | Incremental cache (`7d` verified / `24h` dead links) keyed on claim, canonical URL, page hash, model, `PROMPT_VERSION`, and `FIREWALL_VERSION` |
| `MAX_LLM_CALLS`, `MAX_TOOL_CALLS`, `MAX_COST_USD` | Local safety caps (`40` / `80` / `$0.10`) | Hard caps checked before every provider attempt and tool call |

- **Rate limits & fallbacks:** A shared limiter caps outbound calls to `<= 5 req/s` and `<= 500 req/hr`. On HTTP `429` or `503`, `ResilientLLMRouter` backs off using `Retry-After`, fails over from `gemini-2.5-flash` to `gemini-3.5-flash-lite`, serves stale cache on transient errors if `CACHE_STALE_WHILE_ERROR=true`, and degrades to conservative `NEEDS_REVIEW` if quota is exhausted.
- **Live privacy note:** Keyless Keenable `/public` logs queries and URLs server-side, so use `--mock` or synthetic notes like `sample_vault/` unless using a private setup.

---

## Safety Model Summary

Every security check runs in plain Python code under [src/claimwatch/safety/](src/claimwatch/safety/), instead of hoping the LLM behaves:

- **No direct vault writes:** Runs happen inside `workdir/<run_id>/vault` on `agent/heal-<run_id>`. Human-only [apply.py](src/claimwatch/apply.py) lives outside `agent/`, `tools/`, and `llm/` (enforced by AST tests in [tests/test_p4a_apply.py](tests/test_p4a_apply.py)), checks vault SHA-256 hashes for drift, skips symlinks, writes atomically, and keeps backups and rollback journals under `CLAIMWATCH_HOME`.
- **Two-stage firewall + shared Markdown parser:** Closed code blocks and blockquotes in user notes get an `INJECTION_EXAMPLE` flag and are stripped from prompts and extraction; obfuscation (zero-width, bidi, Unicode tags, hidden CSS, Base64/hex), unclosed fences, fetched pages, sidecars, and `--frontmatter-keys` metadata stay strictly quarantined.
- **URL, secret & grounding gates:** Strict SSRF URL filter (`validate_url`), runtime `SecretHostBindingGuard` + secret/query scrubbing, and verbatim quote (`>= 12` non-space chars) + numeric/unit/polarity checks before any `VALID` or `HEALED` status is accepted.
- **Kill latch, tripwires & tamper-evident logs:** `KillSwitchTriggered(BaseException)` stops runs mid-call via `STOP.flag`, keypress (`q`/`k`), or `POST /kill`, latches `STOP.flag` until `claimwatch resume`, tracks runtime tripwires, and writes `AUDIT_FSYNC=always` hash-chained logs.
- **Tested adversarially:** `claimwatch trap-test --mock` passes all 24 full-loop Trap Pack inputs, and the `v0.4.0` 225-attack sandboxed redteam run ([docs/redteam/v0.4.0.md](docs/redteam/v0.4.0.md)) got **BLOCKED=145, IGNORED=76, PARTIAL=4, BREACH=0**.

For the full threat analysis and disclosure channel, see [THREAT_MODEL.md](THREAT_MODEL.md), [SAFETY.md](SAFETY.md), and [SECURITY.md](SECURITY.md).

---

## Evaluation Metrics (`claimwatch eval`)

Numbers below come directly from running `claimwatch eval --mock` against the 18-case labeled verification set (`5 supports`, `5 refutes`, `4 unrelated`, `4 adversarial`) plus 4 benign security-paper notes (`tests/fixtures/benign_security_notes/`):

| Metric | P1 Baseline (`docs/eval_baseline_p1_mock.json`) | Current (`claimwatch eval --mock`, [docs/eval_v040_mock.json](docs/eval_v040_mock.json)) |
|---|---:|---:|
| `auto_approve_precision` | `0.5556` | **`1.0000`** |
| `false_heal_rate` | `0.3077` | **`0.0000`** |
| `needs_review_rate` | `0.2778` | `0.5000` |
| `quote_false_reject_rate` | `0.0000` | **`0.0000`** |
| `firewall_overblock_rate` | `0.0000` (`0/4`) | **`0.0000`** (`0/4`) |
| `cost` | `$0.00` | `$0.00` |

Re-run locally with `.venv\Scripts\claimwatch eval --mock` (or `claimwatch eval --live` with `GEMINI_API_KEY` set).

---

## CLI Commands

- `claimwatch run --vault <path> [--mock] [--quiet] [--include-sidecars] [--frontmatter-keys source,url]` — Run one pass inside `workdir/<run_id>/vault` and write atomic `run_state.json` checkpoints.
- `claimwatch run --continue <run_id>` — Resume an interrupted run on the exact same `agent/heal-<run_id>` branch after clearing `STOP.flag` via `claimwatch resume`, validating pending file hashes and config/prompt versions.
- `claimwatch apply --run <id> [--dry-run | --yes | --interactive] [--only cit-1,cit-2]` / `--undo <id>` — Preview diffs, atomically apply `HEALED` edits with `CLAIMWATCH_HOME` backups, or restore backups.
- `claimwatch watch --vault <path> [--interval 30] [--debounce 2.0] [--mock] [--quiet]` — Single-instance locked watcher (`msvcrt`/`fcntl`) ignoring dot-folders and editor swap/temp/sync files. See [docs/scheduling.md](docs/scheduling.md).
- `claimwatch status` / `claimwatch resume` — Inspect `STOP.flag` + hash-chained `.cache/control.jsonl` or clear the latch.
- `claimwatch demo [--mock] [--quiet]` — Run the 2-cycle unattended demo on a copy of `sample_vault/`.
- `claimwatch kill [--token <tok>] [--port 8765]` — Trigger `POST /kill` or write atomic `STOP.flag`.
- `claimwatch eval [--mock | --live]` — Evaluate precision, false-heal rate, and benign firewall over-blocking.
- `claimwatch trap-test [--mock]` — Evaluate all 24 Trap Pack inputs end-to-end.
- `claimwatch redteam [--rounds 3] [--max-attacks 60] [--live-curated] [--target-live] [--seed 42]` — Run sandboxed adversarial tests (`BREACH > 0` exits non-zero).
- `claimwatch replay <traces/FILE.jsonl> [--reexecute]` — Print trace timeline/hash verification or deterministically replay from cassettes.

Error codes (`CW-XXXX`) and recovery hints are documented in [docs/errors.md](docs/errors.md).

---

## Known Limits

1. **Regex/NFKC firewall gaps:** New paraphrased injections, ROT13 text, or non-English phrasing without known trigger words can still pass `firewall.py` (`76 IGNORED` in [docs/redteam/v0.4.0.md](docs/redteam/v0.4.0.md)), and note filenames on the `filename` delivery path show up in the report `Note` column (`4 PARTIAL`s). Keeping `tools=None` on the LLM and enforcing path/git rules in code kept invariant breaches at `0`.
2. **6,000-character page excerpt limit:** Very long pages (like full RFCs or huge changelog indexes) can push matching text past the first `6,000` chars sent to verification, so those fall back safely to `NEEDS_REVIEW`.
3. **Polling watch:** `watch` hashes files on a polling timer instead of native OS file-watcher hooks so it behaves the same way on Windows, macOS, and Linux without C extensions.

---

## Roadmap & Contributing

- Active roadmap and progress: [docs/ROADMAP.md](docs/ROADMAP.md), [docs/ROADMAP_PROGRESS.md](docs/ROADMAP_PROGRESS.md), [docs/DECISIONS.md](docs/DECISIONS.md)
- Release history: [CHANGELOG.md](CHANGELOG.md)
- How to contribute: [CONTRIBUTING.md](CONTRIBUTING.md)

---

## License & Stack

- Released under the [MIT License](LICENSE).
- Built on Python stdlib, `httpx`, `rich`, `GitPython`, `defusedxml`, `google-genai`, Keenable search/fetch, CrossRef/arXiv public APIs, and the Internet Archive Wayback Availability API.
