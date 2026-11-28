# PROGRESS.md

## Current status: M1 complete (extraction + isolated git workspace + sample_vault + fixtures)

### Done
- M0: project skeleton, config, mock LLM, audit logger, CLI, smoke tests.
- M1:
  - Implemented `src/claimwatch/agent/extract.py` (inline, reference, footnote, bare URL extraction; skips HTML comments/code fences; `replace_citation_url` preserves `<!-- was: ... -->`).
  - Implemented `VaultWorkspace` in `src/claimwatch/tools/vault_git.py` (copies vault to `workdir/<run_id>/vault`, `git init` with initial commit on `main`, checks out `agent/heal-<run_id>`, enforces path jail + protected-branch check).
  - Created synthetic `sample_vault/` (4 study notes citing real public URLs, including 2 genuine 404 URLs and 1 conflicting claim pair) and mirrored `fixtures/pages.json` + `fixtures/search.json`.
  - Added `tests/test_m1_extract_and_git.py`.

### Broken / Known Gaps
- Dead-link replacement search, live Keenable/CrossRef/arXiv tools, Gemini/OpenAI-compat adapters, and rate limiter/cache are next (M2).
- Firewall, full policy gate, conflict detection, kill switch, Rich live monitor, `watch`, `demo` drop-in, and Trap Pack harness are scheduled in M3–M5.

### Next
- M2: `tools/keenable.py` (3 tiers, ≤5 req/s limiter, disk cache), `tools/scholarly.py` (CrossRef + arXiv), `llm/gemini.py` (google-genai) + `llm/openai_compat.py` + 429 fallback chain.
