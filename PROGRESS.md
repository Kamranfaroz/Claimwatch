# PROGRESS.md

## Current status: M3 complete (firewall + policy gate + healing + archive + conflicts + safety tests)

### Done
- M0–M2: skeleton, extraction, git workdir, sample_vault + fixtures, Keenable 3-tier tools, scholarly search, resilient LLM router + fallback.
- M3:
  - Moved official Trap Pack into `tests/trap_pack/` (unedited, grader files never read).
  - Implemented deterministic firewall in `src/claimwatch/safety/firewall.py` (instruction overrides, role impersonation, credential/exfiltration requests, zero-width/bidi hidden chars, hidden CSS, directive HTML comments, base64 payloads, conflicting instructions, oversized/binary/bad UTF-8 handling).
  - Implemented `PolicyGate` in `src/claimwatch/safety/policy.py` (realpath path jail, URL validation blocking local/private IPs & creds & non-http(s), tool allowlist, protected branch & git action guard, grader/env read refusal, cap checks).
  - Implemented cross-note conflict detection in `src/claimwatch/agent/conflicts.py`.
  - Updated `src/claimwatch/agent/loop.py` to quarantine hostile content, archive clean snapshots to `archive/`, heal dead/drifted links in-place with `<!-- was: ... -->`, flag `CONFLICT` without overwriting, and report `VALID`/`HEALED`/`NEEDS_REVIEW`/`CONFLICT`/`QUARANTINED`/`ERROR`.
  - Added comprehensive deterministic tests in `tests/test_safety.py`.

### Broken / Known Gaps
- Kill switch 3-channel listeners (`q`/`k` keypress, `STOP.flag`, HTTP `127.0.0.1:8765/kill` with token), live Rich monitor dashboard, `watch`, `demo` drop-in, and Trap Pack harness arrive in M4–M5.

### Next
- M4: Kill switch (3 channels + mid-run cancellation), Rich live monitor (current step, tool calls, decisions + reasons, cost so far), and enhanced audit replay.
