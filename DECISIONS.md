# DECISIONS.md — Architecture & Trade-offs

## 1. Local `.venv` and minimal dependencies
- **Choice:** Keep dependencies down to `google-genai`, `httpx`, `rich`, `gitpython`, and `pytest` (`pyproject.toml`), and use Python stdlib (`urllib.parse`, `http.server`, `msvcrt`/`termios`, `json`, `unicodedata`) for URL parsing, kill-switch HTTP/keypress, and polling `watch`.
- **Why:** Anyone cloning the repo can install and run it in ~1-2 minutes across Windows, macOS, and Linux with zero native build headaches.

## 2. Auto-mock fallback with zero keys
- **Choice:** `Config.load()` automatically turns on `mock_mode=True` whenever no LLM key is set (or when `--mock` is passed), and everything mock-related is explicitly tagged `MOCK`.
- **Why:** Judges can evaluate the full pipeline at `$0.00` without needing any API keys, and mock and live runs go through the same pipeline rather than fake shortcuts.

## 3. Isolated workdir copies instead of touching user vaults
- **Choice:** Every run copies the target folder into `workdir/<run_id>/vault`, runs `git init` on `main`, and commits edits only on `agent/heal-<run_id>`.
- **Why:** Even if a bug or bad replacement link slips through, the user's real notes and ClaimWatch's own repo are never touched.

## 4. Skipping HTML comments and code fences during citation extraction
- **Choice:** `extract_citations()` masks out `<!-- ... -->` comments and fenced code blocks before finding inline, reference, footnote, and bare URLs.
- **Why:** Healing leaves `<!-- was: old_url -->` comments inline so humans can inspect what changed. Ignoring comments prevents re-scanning old dead URLs on the next pass.

## 5. Three-tier Keenable routing + shared rate limiter
- **Choice:** `KeenableClient` uses `/v1/search` + `/v1/fetch` when `KEENABLE_API_KEY` is present, falls back to keyless `/public` (`X-Keenable-Title: ClaimWatch`) without a key, and uses `fixtures/` in `--mock` mode or on quota/network failures. A shared limiter caps calls at `<= 5 req/s` and `<= 500 req/hr`.
- **Why:** Fits Keenable's API allowance cleanly without hammering keyless rate limits, while keeping offline runs deterministic.

## 6. Tool-less LLM verification with fallback chain
- **Choice:** Both `GeminiLLMClient` and `OpenAICompatLLMClient` run with `tools=None` and strict JSON parsing (`validate_verdict_payload()`), wrapped by `ResilientLLMRouter` (disk cache -> primary model -> `Retry-After` backoff -> `FALLBACK_MODEL` -> rule-based overlap).
- **Why:** Untrusted webpage text never sits in the same context as executable tools, and live `429`/`503` spikes degrade cleanly instead of crashing the run.

## 7. Code-enforced PolicyGate + NFKC firewall + overlap threshold
- **Choice:** Notes and fetched pages pass `firewall.inspect_content()` (with NFKC normalization) before reaching the LLM. `PolicyGate` enforces path jailing, strict ASCII/anti-SSRF URL validation, tool allowlists, protected branches, `.env`/grader read blocks, and trace health checks. Healing requires both code token-overlap (`>= 0.40`) and LLM `supports=True`.
- **Why:** Prompt instructions alone fail under indirect prompt injection; safety boundaries have to live in plain Python checks.

## 8. Three-channel KillSwitch with `run_cancellable()`
- **Choice:** `KillSwitch` listens on `q`/`k` keypresses, `STOP.flag`, and a token-protected local `POST /kill` endpoint, wrapping network/LLM calls in a 50 ms polling wrapper.
- **Why:** Stops a run mid-flight without hanging on slow HTTP timeouts, rolls back uncommitted edits, and writes `KILL_SWITCH_TRIGGERED` to the trace.

## 9. Stdlib polling `watch` + isolated `demo` + sandboxed `redteam`
- **Choice:** Poll file hashes on a short loop instead of OS-specific watchers, run `demo` on a temp copy of `sample_vault/`, and keep `claimwatch redteam` inside temp sandboxes with a localhost egress-blocking stub.
- **Why:** Avoids platform-specific watcher bugs and lets you stress-test the agent adversarially without risking real files, keys, or hosts.
