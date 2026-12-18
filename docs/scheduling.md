# Scheduling ClaimWatch Unattended

You can run ClaimWatch on a timer or leave the watcher running in the background. Either way, ClaimWatch writes proposed edits to an isolated `agent/heal-*` workspace branch and leaves your real vault untouched until you run `claimwatch apply`.

## What to Keep in Mind

- Set `CLAIMWATCH_HOME` if you run from a scheduled service user so run manifests, backups, and rollback journals land in a predictable folder.
- Only one `claimwatch watch` process can hold the workspace lock for a given vault at once (a second instance exits with `CW-3004`).
- If a run hits the kill switch or a tripwire, `STOP.flag` stays latched until you inspect `claimwatch status` and clear it with `claimwatch resume`. If notes were partially processed before the halt, resume that exact run with `claimwatch run --continue <run_id>`.

## Windows Task Scheduler

For periodic checks (for example every hour) with `schtasks`, run `claimwatch run --quiet` from inside your ClaimWatch checkout so `.env` and `traces/` stay in the project directory:

```powershell
$Action = New-ScheduledTaskAction `
  -Execute "C:\path\to\Claimwatch\.venv\Scripts\claimwatch.exe" `
  -Argument 'run --vault "C:\Users\you\Notes" --quiet' `
  -WorkingDirectory "C:\path\to\Claimwatch"

$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours 1)
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

Register-ScheduledTask `
  -TaskName "ClaimWatch-VaultCheck" `
  -Action $Action `
  -Trigger $Trigger `
  -Settings $Settings `
  -Description "Verify citations in Markdown notes on a schedule"
```

If you prefer continuous file watching at login instead of an hourly pass, swap the argument to:

```text
watch --vault "C:\Users\you\Notes" --interval 300 --debounce 2.0 --quiet
```

## Linux systemd (User Service + Timer)

For periodic passes with a systemd user timer, put both unit files under `~/.config/systemd/user/`:

`claimwatch.service`:

```ini
[Unit]
Description=ClaimWatch citation verification pass
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=/home/you/Claimwatch
Environment=CLAIMWATCH_HOME=/home/you/.local/share/claimwatch
ExecStart=/home/you/Claimwatch/.venv/bin/claimwatch run --vault /home/you/notes --quiet
```

`claimwatch.timer`:

```ini
[Unit]
Description=Run ClaimWatch hourly

[Timer]
OnCalendar=hourly
Persistent=true
RandomizedDelaySec=60

[Install]
WantedBy=timers.target
```

Enable and check status:

```bash
systemctl --user daemon-reload
systemctl --user enable --now claimwatch.timer
systemctl --user list-timers claimwatch.timer
```

For a continuous watcher service instead of a timer, set `Type=simple`, `Restart=on-failure`, `RestartSec=10`, and `ExecStart=/home/you/Claimwatch/.venv/bin/claimwatch watch --vault /home/you/notes --interval 300 --debounce 2.0 --quiet` (and drop the `.timer` file).

## Checking Status & Resuming After a Halt

```bash
claimwatch status
claimwatch resume --reason "checked trace"
claimwatch run --continue <run_id> --quiet
```

See [errors.md](errors.md) for `CW-3004` (watch lock held) and `CW-8001` through `CW-8005` (`--continue` validation codes).
