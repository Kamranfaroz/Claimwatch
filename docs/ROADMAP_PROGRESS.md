# Claimwatch Roadmap Progress

Last updated: 2026-12-18 | Current stage: **Stage 2 COMPLETE (`feat/v0.3.0` @ `v0.3.0` candidate) - HARD STOP waiting for "go stage 3"**

## Done
- **Stage 0 (`main` @ `v0.2.0`):** Cleaned stray redteam outputs, promoted 2 regression fixtures, verified 0 secrets in git history, tagged `v0.1-agentware-submission` and `v0.2.0`.
- **Stage 1 (`main` @ `v0.2.1`):** Completed P0, Firewall Policy, P1, P2, and P3; passed offline suite + live Gemini tests (`gemini-2.5-flash` / `gemini-3.5-flash-lite`), merged and tagged `v0.2.1`.
- **Stage 2 / P4a (`feat/v0.3.0` @ `c5d25b0`):** Human-only `claimwatch apply --run <id>` & `--undo`, `CLAIMWATCH_HOME` manifests/backups/journals, drift/symlink checks, and BOM/CRLF preservation (`73 passed`).
- **Stage 2 / P4b (`feat/v0.3.0` @ `3d5e7fd`):** Opt-in Wayback Machine fallback (`ENABLE_WAYBACK_FALLBACK=false`, `<= 5s` timeout, fail-soft, negative cache, side-by-side archived links) plus URL sanitizer and tripwire budget fixes (`77 passed`).
- **Stage 2 / P4c (`feat/v0.3.0` @ `6f7e175`):** Incremental verification cache (`PROMPT_VERSION`/`FIREWALL_VERSION` keyed verdicts, TTL + dead-link shorter TTL, stale-while-error, conditional `304` when headers exist, and cache savings counters; `84 passed`).
- **Stage 2 / P4d (`feat/v0.3.0`):** Watch single-instance lock (`msvcrt`/`fcntl`), debounce, atomic `run_state.json`, `claimwatch run --continue <run_id>`, and Task Scheduler / systemd docs (`89 passed`).
- **Stage 2 / P4e (`feat/v0.3.0`):** Optional `--frontmatter-keys` stdlib extraction routed strictly through the firewall (`is_user_note=False`), version bumped to `0.3.0`, README & CHANGELOG updated.

## In Progress
- None (Stage 2 verification complete; ready to commit & await `"go stage 3"`).

## Blocked / Waiting on Approval
- Wait for user approval to commit P4d + P4e on `feat/v0.3.0`, merge/tag `v0.3.0`, and reply `"go stage 3"` before starting Stage 3.

## Next
- **Stage 3 (`v0.4.0` on `feat/v0.4.0`):** P5a CI/security/mutation workflows, P5b scaled redteam (`200+` mock + curated live), P5c THREAT_MODEL/SECURITY/README polish, P5d wheel packaging, and P5e release checklist.
