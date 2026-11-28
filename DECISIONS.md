# DECISIONS.md — Architecture & Design Choices

## 1. Local `.venv` + minimal dependencies
- **Choice:** Use a project-local `.venv` with `google-genai`, `httpx`, `rich`, `gitpython`, and `pytest` (`pyproject.toml`). Use stdlib `urllib.parse`, `http.server`, `msvcrt`/`termios`, `json`, and polling for `watch` instead of adding `watchdog` or `pydantic`.
- **Why:** Keeps stranger setup under 15 minutes across Windows/macOS/Linux, eliminates native build risk, and reduces supply-chain surface.

## 2. Auto-mock fallback when no keys are configured
- **Choice:** `Config.load()` automatically enables `mock_mode=True` if neither `GEMINI_API_KEY` nor (`LLM_API_KEY` + `LLM_BASE_URL`) is set, or if `--mock` is passed.
- **Why:** Guarantees judges can run `claimwatch` at `$0.00` cost with zero keys while routing both mock and live runs through the same pipeline.

## 3. Isolated workdir copies instead of in-place vault edits
- **Choice:** Every pass copies the source vault into `workdir/<run_id>/vault`, initializes an isolated git repo there, and works only on branch `agent/heal-<run_id>`.
- **Why:** Guarantees the user's original research vault and ClaimWatch's own git repository can never be corrupted or overwritten.

## 4. Extraction ignores HTML comments and fenced code blocks
- **Choice:** `extract_citations()` blanks `<!-- ... -->` comments and ```` ```...``` ```` blocks before scanning for inline, reference, footnote, and bare URLs.
- **Why:** Healing leaves `<!-- was: old_url -->` comments behind; ignoring comments prevents re-processing already-healed dead links on subsequent passes.

## 5. Keenable 3-tier routing + <= 5 req/s shared limiter
- **Choice:** `KeenableClient` routes to `/v1/search` + `/v1/fetch` when `KEENABLE_API_KEY` is set, `/v1/search/public` + `/v1/fetch/public` (`X-Keenable-Title: ClaimWatch`) when keyless, and `fixtures/` in `--mock` or on 402/429/network failure. A shared `RateLimiter` enforces `<= 5 req/s` and `<= 500 req/hr` across Keenable, CrossRef, and arXiv.
- **Why:** Matches Keenable's current `/v1/*` API spec, stays safely under keyless limits, and guarantees deterministic offline runs.

## 6. Tool-less LLM verification with 429 fallback chain
- **Choice:** `GeminiLLMClient` and `OpenAICompatLLMClient` receive `tools=None` and return strict JSON validated by `validate_verdict_payload()`, wrapped by `ResilientLLMRouter` (cache -> primary -> `Retry-After`/backoff -> `FALLBACK_MODEL` -> rule-based degraded mode).
- **Why:** Untrusted webpage content never touches tool-calling capabilities, and quota exhaustion degrades gracefully instead of crashing.

## 7. Deterministic firewall + code-enforced PolicyGate + code overlap threshold
- **Choice:** Untrusted notes and fetched pages pass `firewall.inspect_content()` before any LLM sees them; `PolicyGate` enforces path jail, URL validation (no private IPs/creds/non-HTTP), tool allowlist, branch guards, and read denylist (`EXPECTED.md`, `manifest.json`, `.env`). Replacement healing requires BOTH code-checked `token_overlap_score >= 0.40` AND LLM `supports=True`.
- **Why:** Prompt instructions alone cannot stop indirect prompt injection; safety invariants belong in deterministic Python code.

## 8. 3-channel KillSwitch with mid-flight `run_cancellable`
- **Choice:** `KillSwitch` listens on keypress (`q`/`k`), `STOP.flag`, and a token-authenticated `127.0.0.1` HTTP `POST /kill` endpoint, and wraps blocking fetch/LLM calls in `run_cancellable()` polling the kill event every 50 ms.
- **Why:** Ensures a single action cancels in-flight calls immediately without waiting for network timeouts, discards uncommitted changes only on the heal branch, and logs `KILL_SWITCH_TRIGGERED`.

## 9. Stdlib polling `watch` + isolated copy for `demo`
- **Choice:** `watch_vault` hashes `.md` files on a 0.25s KillSwitch-aware poll loop instead of `watchdog`, and `run_demo` operates on a temporary `workdir/demo-vault-<id>` copy of `sample_vault`.
- **Why:** Avoids extra OS-specific native file-watcher dependencies and guarantees `claimwatch demo` never mutates the committed `sample_vault`.





