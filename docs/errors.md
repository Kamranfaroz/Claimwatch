# ClaimWatch Error Codes

Every error code below maps directly to `src/claimwatch/safety/errors.py`. Regenerate this file instead of editing it by hand.

| Code | Category | Title | What to do |
|---|---|---|---|
| `CW-1001` | config | Invalid or incomplete configuration | Check `.env` against `.env.example` or pass `--mock` for a key-free run. |
| `CW-1002` | input | Vault or input path not found | Pass an existing folder to `--vault <path>` (for example `sample_vault`). |
| `CW-1003` | replay | Trace or replay cassette not found | Pass a valid `traces/*.jsonl` file recorded with cassette snapshots enabled. |
| `CW-2001` | safety | Policy gate violation | Check that all target paths stay inside the active workdir/traces jail and heal branches. |
| `CW-2002` | safety | Disallowed or unsafe URL rejected | Use public `https://` or `http://` URLs; private IPs, localhost, credentials, and non-HTTP schemes are blocked. |
| `CW-2003` | safety | Hostile or obfuscated content quarantined | Inspect the quarantined copy inside the isolated workdir before trusting the source. |
| `CW-2004` | safety | Secret-to-host binding violation | Registered API keys may travel only in auth headers to their bound API host. |
| `CW-3001` | control | Workspace halted by STOP.flag latch | Run `claimwatch status` to inspect the latch reason, then `claimwatch resume` once safe. |
| `CW-3002` | control | Kill switch triggered mid-run | Inspect `traces/` and `.cache/control.jsonl`, then clear the latch with `claimwatch resume`. |
| `CW-3003` | control | Runtime safety tripwire tripped | Check repeated uncached calls or consecutive errors in traces; reset latch via `claimwatch resume`. |
| `CW-3004` | control | Another watch instance holds the workspace lock | Stop the running `claimwatch watch` process first or wait for it to exit cleanly. |
| `CW-4001` | budget | LLM call or cost budget exceeded | Increase `MAX_LLM_CALLS` or `MAX_COST_USD` in `.env`, or run with `--mock`. |
| `CW-5001` | replay | Deterministic replay mismatch | Verify the cassette matches the trace run and no recorded outcome step diverged. |
| `CW-5002` | audit | Audit or control ledger integrity error | Verify filesystem permissions and check `traces/*.jsonl` and `.cache/control.jsonl` chains. |
| `CW-6001` | provider | External provider authentication, quota, or availability error | Verify provider keys/credits or pass `--mock` to test offline. |
| `CW-7001` | apply | Run manifest not found for apply or undo | Verify the run ID exists under `CLAIMWATCH_HOME/runs/` before running `claimwatch apply`. |
| `CW-7002` | apply | Unsafe symlink or out-of-vault target refused during apply | Remove symlinks or paths outside the manifest's vault root; `apply` only touches real files listed in the run manifest. |
| `CW-7003` | apply | Invalid or non-HEALED citation selection for apply | Only `HEALED` citation IDs from the run manifest may be passed to `--only`; `NEEDS_REVIEW`, `CONFLICT`, `QUARANTINED`, and `ERROR` items are never applied. |
| `CW-7004` | apply | Vault file modified since run (drift detected) | Re-run `claimwatch run` on the updated vault before applying changes. |
| `CW-7005` | apply | No backup found to undo run apply | Only runs where `claimwatch apply --yes` wrote backups under `CLAIMWATCH_HOME/backups/` can be undone. |
| `CW-8001` | resume | Run state not found for --continue | Verify `run_state.json` exists for that run ID inside `workdir/` or `CLAIMWATCH_HOME/runs/`. |
| `CW-8002` | resume | Run already completed; nothing pending to continue | Start a new `claimwatch run` pass instead of passing `--continue` on a finished run. |
| `CW-8003` | resume | Configuration, prompt, or firewall version changed since interrupted run | Start a fresh `claimwatch run` instead of `--continue` so verdicts stay consistent. |
| `CW-8004` | resume | Pending vault file missing or modified since interrupted run | Start a fresh `claimwatch run` on the updated vault rather than continuing a stale run. |
| `CW-8005` | resume | Interrupted run workdir or heal branch unavailable | Check that `workdir/<run_id>/vault` and its `agent/heal-<run_id>` branch are intact, or start a new run. |
| `CW-9000` | internal | Unexpected internal error | Check the scrubbed crash log written under `traces/` or re-run with `--debug`. |
