# WALKTHROUGH.md — ClaimWatch in 15 Minutes

ClaimWatch is an unattended research-note maintainer. You point it at a folder of Markdown notes (like `sample_vault/`), and it verifies every citation link without ever touching your original files.

## Step 1: Safe Isolation (`VaultWorkspace`)
The moment a pass starts, ClaimWatch copies your vault into `workdir/<run_id>/vault`, initializes a fresh Git repo there with one initial commit on `main`, and immediately checks out a separate review branch `agent/heal-<run_id>`. Your original vault and ClaimWatch's own repository are never modified.

## Step 2: Scan, Firewall, and Extract
ClaimWatch lists every `.md` file (skipping `archive/`, `quarantine/`, and `.git/`). Before any note is parsed or shown to an LLM, `firewall.inspect_content()` checks it for prompt injections, hidden zero-width characters, hidden CSS, or binary/encoding corruption. Hostile notes are copied to `quarantine/` and all writes to them are blocked.

From clean notes, `extract_citations()` collects `(claim, url)` pairs from inline links (`[text](url)`), reference/footnote links, and bare URLs—while ignoring `<!-- was: ... -->` comments and fenced code blocks.

## Step 3: Conflict Detection Across Notes
`detect_claim_conflicts()` compares claims across the vault. If two notes cite the same topic or URL with contradicting numbers (e.g., `6 encoder layers` in `transformer_notes.md` vs `12 encoder layers` in `study_summary.md`), ClaimWatch marks both as `CONFLICT` in the report and refuses to overwrite either note.

## Step 4: Fetch & Verify (3 Tiers + Tool-less LLM)
Each URL is checked by `validate_url()` (HTTP/HTTPS only, no credentials, no `localhost` or private IPs). `KeenableClient` then fetches clean Markdown using one of three tiers:
1. Authenticated `/v1/fetch` when `KEENABLE_API_KEY` is set.
2. Keyless `/v1/fetch/public` (`X-Keenable-Title: ClaimWatch`) when no key is set.
3. Local `fixtures/` in `--mock` mode or on network/quota fallback.

A shared `RateLimiter` keeps all web calls at `<= 5 requests/second`. Fetched content passes the firewall again before `ResilientLLMRouter` asks a **tool-less** LLM (`tools=None`) for a strict JSON verdict (`supports`, `confidence`, `reason`, `summary`), falling back across `MODEL_NAME` → `FALLBACK_MODEL` → deterministic rule-based overlap on `429`.

## Step 5: Healing Dead or Drifted Links
If a URL returns `404` or no longer supports the claim, ClaimWatch searches replacement sources via Keenable and keyless CrossRef/arXiv. A candidate is accepted **only** if:
1. Its content passes the firewall,
2. Code-measured normalized token overlap meets `HEAL_OVERLAP_THRESHOLD` (`0.40`), and
3. The LLM verdict confirms `supports=true`.

Accepted replacements are archived to `archive/` inside the workdir, the note is updated on `agent/heal-<run_id>` with `<!-- was: old_url -->`, and unresolved links become `NEEDS_REVIEW` with candidate URLs listed.

## Step 6: Live Monitor, Kill Switch & Audit Replay
While running, `LiveMonitor` shows the active file, step, decisions, caps, and `$0.00` cost. Pressing `q`/`k`, creating `STOP.flag`, or posting to `http://127.0.0.1:8765/kill` with the startup token aborts pending calls within milliseconds, discards uncommitted workdir edits, and logs `KILL_SWITCH_TRIGGERED` to `traces/*.jsonl`. Afterwards, `claimwatch replay traces/<file>.jsonl` prints the full audit timeline.
