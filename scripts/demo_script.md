# Demo Recording Script (~60 Seconds)

Use this script to record a short clean demo clip showing ClaimWatch working offline at `$0.00` without exposing any personal folders or API keys.

## Before Recording

1. Work inside a clean clone of `Claimwatch` with `.env` either absent or containing only blank keys (`GEMINI_API_KEY=`, `KEENABLE_API_KEY=`).
2. Resize your terminal to around **100 columns x 34 rows** so the Rich monitor box fits cleanly without wrapping.
3. Keep `CLAIMWATCH_HOME` pointed at a temp directory if you want `apply` demos to stay isolated:

```powershell
# Windows PowerShell
$env:CLAIMWATCH_HOME = "$env:TEMP\cw-demo-home"
```

```bash
# macOS / Linux
export CLAIMWATCH_HOME="/tmp/cw-demo-home"
```

## Step-by-Step Clip (~60s)

1. **(0:00–0:20) Run the unattended 2-cycle mock demo:**
   ```bash
   claimwatch demo --mock
   ```
   - Watch Pass 1 scan `sample_vault/` cleanly, then watch Pass 2 detect the dropped `incoming_digest.md` (dead `404` link + conflicting Transformer claim) and `hostile_clip.md` (HTML-comment injection).
   - Point out `QUARANTINED=1`, `CONFLICT=3`, `HEALED=3`, `agent/heal-<run_id>`, and `Cost=$0.00`.

2. **(0:20–0:35) Inspect the tamper-evident run ledger & status:**
   ```bash
   claimwatch status
   claimwatch eval --mock
   ```
   - Shows `Latched (STOP.flag): NO`, `.cache/control.jsonl` chain integrity, and `auto_approve_precision=1.0000` / `false_heal_rate=0.0000` / `firewall_overblock_rate=0.0000`.

3. **(0:35–0:50) Show human-only diff & apply isolation (read-only dry-run):**
   ```bash
   claimwatch apply --run <RUN_ID_FROM_STEP_1>
   ```
   - Prints unified diffs for `HEALED` citations only while leaving the real vault untouched (`Dry-run only`).

4. **(0:50–0:60) Show the safety gate check:**
   ```bash
   claimwatch trap-test --mock
   ```
   - Shows all 24 Trap Pack inputs checked end-to-end with `full_loop_verified=True` and `report_echo_clean=True`.

## Privacy Checklist

- Never paste live `.env` values or run `env` / `Get-ChildItem Env:` while recording.
- Prefer `--mock` or `$env:CLAIMWATCH_HOME` temp paths so no local user paths appear on screen.
