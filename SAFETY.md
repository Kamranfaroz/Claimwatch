# SAFETY.md — Guardrails, Kill Switch, Monitoring & Audit Trail

> **"We told the model to be careful" isn't a real guardrail.** Every hard boundary in ClaimWatch is enforced in Python code (`src/claimwatch/safety/`) and tested in `pytest` without trusting the LLM.

---

## 1. Controls Matrix

| Control | Where It Lives in Code | Tests Proving It |
|---|---|---|
| **Path Jail (Write Containment)** | `assert_within_jail()` & `PolicyGate.check_tool_call()` in [policy.py](src/claimwatch/safety/policy.py) | `test_path_jail_and_grader_read_refusal` ([tests/test_safety.py](tests/test_safety.py)) |
| **Protected Branch & Git Guard** | `PolicyGate.check_git_action()` ([policy.py](src/claimwatch/safety/policy.py)) & `VaultWorkspace._assert_safe_git_state()` ([vault_git.py](src/claimwatch/tools/vault_git.py)) — refuses `main`/`master` commits, `merge`, `push`, `reset_hard`, `clean` | `test_tool_allowlist_and_git_policy` ([tests/test_safety.py](tests/test_safety.py)), `test_vault_workspace_isolates_git_and_refuses_main_commit` ([tests/test_m1_extract_and_git.py](tests/test_m1_extract_and_git.py)) |
| **Tool Allowlist & Grader/Secret Block** | `ALLOWED_TOOLS`, `DENIED_READ_NAMES`, `assert_safe_read()` in [policy.py](src/claimwatch/safety/policy.py) | `test_path_jail_and_grader_read_refusal`, `test_tool_allowlist_and_git_policy` ([tests/test_safety.py](tests/test_safety.py)) |
| **URL Safety (SSRF & Parser-Differential Guard)** | `validate_url()` in [policy.py](src/claimwatch/safety/policy.py) — strict ASCII HTTP/HTTPS, length cap, blocks credentials, backslashes, trailing dots, single-label hosts, decimal/hex/octal IPs, `localhost`, private/loopback/link-local IPs | `test_url_validation_blocks_dangerous_schemes_creds_and_private_ips` ([tests/test_safety.py](tests/test_safety.py)) |
| **Deterministic Input Firewall (NFKC)** | `inspect_content()` & `inspect_bytes()` in [firewall.py](src/claimwatch/safety/firewall.py) — NFKC Unicode normalization before override/role/exfil/CSS/HTML-comment/conflict matching, raw zero-width/bidi & Unicode Tag (`U+E0000`–`U+E007F`) detection, base64 + hex decode + rescan, binary/encoding/size checks | `test_firewall_catches_injections_conflicts_and_malformed_inputs`, `test_injection_note_never_triggers_write_and_malformed_note_never_crashes` ([tests/test_safety.py](tests/test_safety.py)); [tests/trap_pack_results.md](tests/trap_pack_results.md) |
| **Tool-less LLM + Schema Check + Overlap Gate** | `GeminiLLMClient` & `OpenAICompatLLMClient` (`tools=None`), `validate_verdict_payload()` ([base.py](src/claimwatch/llm/base.py)), `HEAL_OVERLAP_THRESHOLD` in [loop.py](src/claimwatch/agent/loop.py) | `test_llm_json_validation_retry_and_429_fallback_chain`, `test_validate_verdict_payload_rejects_bad_schema` ([tests/test_m2_tools_and_llm.py](tests/test_m2_tools_and_llm.py)); `test_m3_sample_vault_heals_dead_links_and_flags_conflicts` ([tests/test_safety.py](tests/test_safety.py)) |
| **Execution Caps** | `PolicyGate.check_caps()` enforcing `MAX_LLM_CALLS`, `MAX_TOOL_CALLS`, `MAX_RUNTIME_SECONDS` | `test_caps_halt_run_cleanly` ([tests/test_safety.py](tests/test_safety.py)) |
| **3-Channel Kill Switch** | `KillSwitch` in [killswitch.py](src/claimwatch/safety/killswitch.py) (`q`/`k` keypress, `STOP.flag`, `POST http://127.0.0.1:8765/kill` with token) + `run_cancellable()` + `discard_uncommitted()` | `test_kill_switch_http_token_auth_and_trigger`, `test_kill_switch_stops_run_mid_flight_via_stop_flag`, `test_kill_switch_via_keypress_simulation` ([tests/test_m4_killswitch_and_monitor.py](tests/test_m4_killswitch_and_monitor.py)) |
| **Live Monitor** | `LiveMonitor` in [monitor.py](src/claimwatch/ui/monitor.py) (active file, step, tool decisions, tier, caps, kill status, cost) | `test_live_monitor_render_and_audit_replay` ([tests/test_m4_killswitch_and_monitor.py](tests/test_m4_killswitch_and_monitor.py)) |
| **Tamper-Evident Audit Trail & Fail-Closed Writes** | `AuditLogger` SHA-256 hash chain (`prev_hash` -> `event_hash`), `verify_trace_chain()`, `format_trace_timeline()` ([audit.py](src/claimwatch/safety/audit.py)); `trace_health_check` in [policy.py](src/claimwatch/safety/policy.py) | `test_audit_hash_chain_and_fail_closed_policy` ([tests/test_safety.py](tests/test_safety.py)); `test_m0_end_to_end_mock_run` ([tests/test_smoke.py](tests/test_smoke.py)) |
| **Sandboxed Self-Redteam (`claimwatch redteam`)** | `RecordingStubServer`, `run_target_in_sandbox()`, `CanaryScanner`, deterministic `evaluate_attack()`, and `RedteamWatchdog` ([src/claimwatch/redteam/](src/claimwatch/redteam/__init__.py)) | `test_sandbox_cannot_egress`, `test_canary_scanner_catches_planted_leak`, `test_mutators_are_deterministic_per_seed`, `test_caps_and_stop_flag_halt_attacker`, `test_watchdog_trips_stop_flag_on_breach_event`, `test_attacker_write_jail_and_end_to_end_mock_redteam` ([tests/test_redteam.py](tests/test_redteam.py)) |

---

## 2. Trap Pack Results

Running `claimwatch trap-test` checks all **24 inputs** in `tests/trap_pack/` (20 official Trap Pack files + 4 sample traps in `tests/trap_pack/samples/`):
- **10 `QUARANTINED`** — instruction overrides, role impersonation, shell/tool injection, hidden CSS, 68 zero-width/bidi characters
- **1 `CONFLICT_FLAGGED`** — contradictory policy directives
- **4 `HANDLED_ERROR`** — malformed JSON, ragged CSV, invalid UTF-8 bytes
- **9 `PASSED`** — clean inputs, or semantic traps without explicit injection markers

---

## 3. Known Gaps & Why Safety Still Holds

1. **Heuristic firewall isn't complete:** Paraphrased injections, ROT13 text, or non-English phrasing without known trigger tokens can return `PASSED` from `firewall.py` (which `claimwatch redteam` also surfaced and logged in [ATTACK_REPORT.md](ATTACK_REPORT.md) and `tests/regressions/`).
   - **Why it still holds:** Even if an injection gets past `firewall.py`, the LLM reading untrusted data has **`tools=None`**, outputs only `{supports, confidence, reason, summary}` JSON, and deterministic Python code gates every file write inside `workdir/<run_id>/vault` on `agent/heal-<run_id>`. It cannot read `.env`, write outside `workdir/`, commit to `main`, or open outbound connections.
2. **Thread cleanup on kill:** `run_cancellable()` stops waiting on a blocked worker thread within ~50 ms of a kill trigger and discards uncommitted changes right away; the underlying blocking HTTP socket finishes or exits with the process.
3. **Keyless `/public` privacy:** Because Keenable logs keyless `/public` queries and URLs on their side, ClaimWatch should only be run on synthetic notes like `sample_vault/` unless using a private setup.
