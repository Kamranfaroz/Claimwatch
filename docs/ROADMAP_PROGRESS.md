# Claimwatch Roadmap Progress

Last updated: 2026-12-18 | Current stage: **Stage 2 (`feat/v0.3.0`) - P4c verification complete, awaiting commit approval**

## Done
- **Stage 0 (`main` @ `v0.2.0`):** Cleaned stray redteam outputs, promoted 2 regression fixtures, verified 0 secrets in git history, tagged `v0.1-agentware-submission` and `v0.2.0`.
- **Stage 1 (`main` @ `v0.2.1`):** Completed P0, Firewall Policy, P1, P2, and P3; passed offline suite + live Gemini tests (`gemini-2.5-flash` / `gemini-3.5-flash-lite`), merged and tagged `v0.2.1`.
- **Stage 2 / P4a (`feat/v0.3.0` @ `c5d25b0`):** Human-only `claimwatch apply --run <id>` & `--undo`, `CLAIMWATCH_HOME` manifests/backups/journals, drift/symlink checks, and BOM/CRLF preservation (`73 passed`).
- **Stage 2 / P4b (`feat/v0.3.0` @ `3d5e7fd`):** Opt-in Wayback Machine fallback (`ENABLE_WAYBACK_FALLBACK=false`, `<= 5s` timeout, fail-soft, negative cache, side-by-side archived links) plus URL sanitizer and tripwire budget fixes (`77 passed`).

## In Progress
- **Stage 2 / P4c (`feat/v0.3.0`):** Incremental verification cache (`PROMPT_VERSION`/`FIREWALL_VERSION` keyed verdicts, TTL + dead-link shorter TTL, stale-while-error, conditional `304` when headers exist, and cache savings counters; ready for commit approval).

## Blocked / Waiting on Approval
- Wait for user approval before committing P4c on `feat/v0.3.0`.

## Next
- **Stage 2 / P4d:** Watch single-instance lock (`msvcrt`/`fcntl`), debounce, atomic `run_state.json`, `claimwatch run --continue <run_id>`, and Task Scheduler / systemd docs.
- **Stage 2 / P4e (optional):** `--frontmatter-keys source,url` minimal stdlib extraction through firewall.
