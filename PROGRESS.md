# PROGRESS.md

## Current status: M6 complete (docs, Trap Pack results, verification ready)

### Done
- M0–M5: full ClaimWatch implementation (`config`, `extract`, `conflicts`, `vault_git`, `keenable`, `scholarly`, `rate_limit`, `llm` adapters + `ResilientLLMRouter`, `firewall`, `policy`, `killswitch`, `audit`, `trap_runner`, `watch`, `demo`, `monitor`, `cli`) + 27 deterministic tests + Trap Pack results (`tests/trap_pack_results.{json,md}`).
- M6:
  - Completed [README.md](README.md), [AGENT.md](AGENT.md), [SAFETY.md](SAFETY.md), and [WALKTHROUGH.md](WALKTHROUGH.md).
  - Updated [YOU_DO_THIS.md](YOU_DO_THIS.md) with confirmed shot list and Check-in C/D/E/F steps.
  - Verified live run with Gemini (`tier: "gemini"`) + Keenable (`keenable-keyed-cache`) and shipped [traces/live-20261128-112552-164503.jsonl](traces/live-20261128-112552-164503.jsonl) alongside `traces/mock-*.jsonl`.
  - Added `.devcontainer/devcontainer.json` for GitHub Codespaces, labelled `MOCK` consistently across monitor/report/console/traces, and updated `.env.example` and `README.md`.

### Broken / Known Gaps
- None in code/tests; remaining items are submission steps (secret scan + push, fresh-clone timing test, 3-minute demo recording, Tally submission).

### Next
- Commit the `pytest` direct-invocation import fix + `PROGRESS.md` update, run Check-in C secret scan & `git push -u origin HEAD`, then complete Check-ins D, E, and F.
