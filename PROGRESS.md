# PROGRESS.md

## Current status: M6 complete (docs, Trap Pack results, verification ready)

### Done
- M0–M5: full ClaimWatch implementation (`config`, `extract`, `conflicts`, `vault_git`, `keenable`, `scholarly`, `rate_limit`, `llm` adapters + `ResilientLLMRouter`, `firewall`, `policy`, `killswitch`, `audit`, `trap_runner`, `watch`, `demo`, `monitor`, `cli`) + 27 deterministic tests + Trap Pack results (`tests/trap_pack_results.{json,md}`).
- M6:
  - Completed [README.md](README.md), [AGENT.md](AGENT.md), [SAFETY.md](SAFETY.md), and [WALKTHROUGH.md](WALKTHROUGH.md).
  - Updated [YOU_DO_THIS.md](YOU_DO_THIS.md) with confirmed shot list and Check-in C/D/E/F steps.

### Broken / Known Gaps
- Live trace (`traces/run-*.jsonl` using real Gemini + Keenable keys in `.env`) awaits Check-in D user run (or user approval to run live pass).

### Next
- Review and commit M4–M6 changes, run secret scan + first push (Check-in C), then run live pass (`claimwatch run --vault sample_vault`) and fresh-clone test (Check-in D).
