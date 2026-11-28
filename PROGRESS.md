# PROGRESS.md

## Current status: M2 complete (Keenable + Scholarly + Gemini/OpenAI-compat + fallback chain + cache/limiter)

### Done
- M0: project skeleton, config, mock LLM, audit logger, CLI, smoke tests.
- M1: Markdown citation extractor, isolated git workspace (`main` + `agent/heal-<ts>`), synthetic `sample_vault/`, mirrored `fixtures/`.
- M2:
  - Implemented `src/claimwatch/tools/rate_limit.py`: thread-safe rate limiter (`<= 5 req/s`, `<= 500 req/hr`), `DiskWebCache`, and `Retry-After` exponential backoff with jitter.
  - Implemented `src/claimwatch/tools/keenable.py`: 3-tier `KeenableClient` (`keenable-keyed`, `keenable-keyless` `/public` with `X-Keenable-Title: ClaimWatch`, and `mock` / `fixture-fallback`), URL validation, and caching.
  - Implemented `src/claimwatch/tools/scholarly.py`: keyless CrossRef + arXiv Atom search sharing the limiter and disk cache.
  - Implemented `src/claimwatch/llm/gemini.py` (tool-less `google-genai`), `src/claimwatch/llm/openai_compat.py`, and `src/claimwatch/llm/router.py` (cache -> primary -> 429 backoff -> fallback model -> rule-based degraded mode, logging every switch).
  - Wired M2 into `src/claimwatch/agent/loop.py` with cap checks (`MAX_LLM_CALLS`, `MAX_TOOL_CALLS`, `MAX_RUNTIME_SECONDS`).
  - Added deterministic tests in `tests/test_m2_tools_and_llm.py`.

### Broken / Known Gaps
- Dead links currently record candidate URLs as `NEEDS_REVIEW` rather than verifying & healing them in place + archiving snapshots (M3).
- Prompt-injection firewall, full policy gate, and cross-note conflict detection arrive in M3.
- Kill switch channels, Rich live monitor, `watch`, `demo`, and Trap Pack harness arrive in M4–M5.
- Official Trap Pack was placed in `agentware-trap-pack/` at repo root; awaiting your approval to move/copy into `tests/trap_pack/`.

### Next
- M3: Deterministic firewall, full policy gate, dead-link healing (`archive/` + `<!-- was: ... -->`), conflict detection, and `tests/test_safety.py`.
