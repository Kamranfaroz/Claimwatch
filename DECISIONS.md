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

