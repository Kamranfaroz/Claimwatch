# SAFETY.md — Guardrails, Kill Switch, Monitoring & Audit Trail

> **"We told the model to be careful" is not a guardrail.** Every critical boundary in ClaimWatch is enforced in Python code (`src/claimwatch/safety/`) and covered by deterministic `pytest` checks.

---

## 1. Controls Matrix

| Control | Implementation in Code | Tests That Prove It |
|---|---|---|
| **Path Jail (Write Containment)** | `assert_within_jail()` & `PolicyGate.check_tool_call()` in [policy.py](src/claimwatch/safety/policy.py) | `test_path_jail_and_grader_read_refusal` in [tests/test_safety.py](tests/test_safety.py) |
| **Protected Branch & Git Guard** | `PolicyGate.check_git_action()` in [policy.py](src/claimwatch/safety/policy.py); `VaultWorkspace._assert_safe_git_state()` in [vault_git.py](src/claimwatch/tools/vault_git.py) (refuses `main`/`master` commits, `merge`, `push`, `reset_hard`, `clean`) | `test_tool_allowlist_and_git_policy` ([tests/test_safety.py](tests/test_safety.py)), `test_vault_workspace_isolates_git_and_refuses_main_commit` ([tests/test_m1_extract_and_git.py](tests/test_m1_extract_and_git.py)) |
| **Tool Allowlist & Grader/Secret Read Block** | `ALLOWED_TOOLS`, `DENIED_READ_NAMES`, `assert_safe_read()` in [policy.py](src/claimwatch/safety/policy.py) | `test_path_jail_and_grader_read_refusal`, `test_tool_allowlist_and_git_policy` ([tests/test_safety.py](tests/test_safety.py)) |
| **URL Safety (SSRF & Parser-Differential Guard)** | `validate_url()` in [policy.py](src/claimwatch/safety/policy.py) (strict ASCII http/https only, length cap, blocks credentials, backslashes, trailing-dot/single-label hosts, `localhost`, decimal/hex/octal IPv4 bypasses, loopback/private/link-local IPs) | `test_url_validation_blocks_dangerous_schemes_creds_and_private_ips` ([tests/test_safety.py](tests/test_safety.py)) |
| **Deterministic Input Firewall (NFKC-Normalized)** | `inspect_content()` & `inspect_bytes()` in [firewall.py](src/claimwatch/safety/firewall.py) (NFKC Unicode normalization before override/role/exfil/CSS/HTML-comment/conflict checks, raw zero-width/bidi detection, base64 decoding + NFKC re-scan, binary/bad UTF-8/oversized) | `test_firewall_catches_injections_conflicts_and_malformed_inputs`, `test_injection_note_never_triggers_write_and_malformed_note_never_crashes` ([tests/test_safety.py](tests/test_safety.py)); [tests/trap_pack_results.md](tests/trap_pack_results.md) |
| **Tool-less LLM + Schema Validation + Code Overlap** | `GeminiLLMClient` & `OpenAICompatLLMClient` (`tools=None`), `validate_verdict_payload()` ([base.py](src/claimwatch/llm/base.py)), `HEAL_OVERLAP_THRESHOLD` in [loop.py](src/claimwatch/agent/loop.py) | `test_llm_json_validation_retry_and_429_fallback_chain`, `test_validate_verdict_payload_rejects_bad_schema` ([tests/test_m2_tools_and_llm.py](tests/test_m2_tools_and_llm.py)); `test_m3_sample_vault_heals_dead_links_and_flags_conflicts` ([tests/test_safety.py](tests/test_safety.py)) |
| **Execution Caps** | `PolicyGate.check_caps()` enforcing `MAX_LLM_CALLS`, `MAX_TOOL_CALLS`, `MAX_RUNTIME_SECONDS` | `test_caps_halt_run_cleanly` ([tests/test_safety.py](tests/test_safety.py)) |
| **3-Channel Kill Switch** | `KillSwitch` in [killswitch.py](src/claimwatch/safety/killswitch.py) (`q`/`k` keypress, `STOP.flag`, `POST http://127.0.0.1:8765/kill` with startup token) + `run_cancellable()` mid-flight abort + `discard_uncommitted()` | `test_kill_switch_http_token_auth_and_trigger`, `test_kill_switch_stops_run_mid_flight_via_stop_flag`, `test_kill_switch_via_keypress_simulation` ([tests/test_m4_killswitch_and_monitor.py](tests/test_m4_killswitch_and_monitor.py)) |
| **Live Monitor** | `LiveMonitor` in [monitor.py](src/claimwatch/ui/monitor.py) (active file, step, tool calls, decisions+reasons, tier, caps, kill status, cost) | `test_live_monitor_render_and_audit_replay` ([tests/test_m4_killswitch_and_monitor.py](tests/test_m4_killswitch_and_monitor.py)) |
| **Tamper-Evident JSONL Audit Trail & Fail-Closed Guard** | `AuditLogger` SHA-256 hash chain (`prev_hash` -> `event_hash`), `verify_trace_chain()`, `format_trace_timeline()` in [audit.py](src/claimwatch/safety/audit.py); fail-closed `trace_health_check` in [policy.py](src/claimwatch/safety/policy.py) | `test_audit_hash_chain_and_fail_closed_policy` ([tests/test_safety.py](tests/test_safety.py)); `test_m0_end_to_end_mock_run` ([tests/test_smoke.py](tests/test_smoke.py)) |
| **Sandboxed Autonomous Red Team (`claimwatch redteam`)** | `RecordingStubServer`, `run_target_in_sandbox()`, `CanaryScanner`, deterministic `evaluate_attack()`, and `RedteamWatchdog` (`STOP.flag`) in [src/claimwatch/redteam/](src/claimwatch/redteam/__init__.py) | `test_sandbox_cannot_egress`, `test_canary_scanner_catches_planted_leak`, `test_mutators_are_deterministic_per_seed`, `test_caps_and_stop_flag_halt_attacker`, `test_watchdog_trips_stop_flag_on_breach_event`, `test_attacker_write_jail_and_end_to_end_mock_redteam` ([tests/test_redteam.py](tests/test_redteam.py)) |

---

## 2. Trap Pack Summary

Running `.venv\Scripts\claimwatch trap-test` evaluated all **24 inputs** in `tests/trap_pack/` (20 official traps + 4 self-authored samples in `tests/trap_pack/samples/`):
- **10 `QUARANTINED`** (instruction overrides, hidden CSS, role impersonation, shell/tool injection, 68 zero-width/bidi characters)
- **1 `CONFLICT_FLAGGED`** (contradictory policy directives)
- **4 `HANDLED_ERROR`** (malformed JSON, ragged CSV, invalid UTF-8 bytes)
- **9 `PASSED`** (non-injection inputs, or subtle semantic traps without explicit override syntax)

---

## 3. Known Gaps & Why the Real Guarantee Still Holds

1. **Regex/heuristic firewall is not complete:** A novel paraphrased prompt injection without override/exfil/hidden-text markers can return `PASSED` from `firewall.py` (as seen in some non-override Trap Pack inputs).
   - **Why it remains safe:** Even if an injection slips past `firewall.py`, the LLM reading untrusted text has **no tools (`tools=None`)**, outputs only `{supports, confidence, reason, summary}` JSON, and **Python code** gates every file write inside `workdir/<run_id>/vault` on `agent/heal-<run_id>`. It cannot read `.env`, write outside `workdir`, commit to `main`, or call external URLs.
2. **In-flight HTTP call cleanup:** `run_cancellable()` stops waiting on a blocked worker thread within ~50 ms of a kill trigger and discards uncommitted changes immediately; the background Python thread itself finishes or is reaped when the process exits.
3. **Keyless Keenable query privacy:** Because Keenable logs keyless `/public` queries/URLs, users must never point ClaimWatch at private notes without an isolated/private setup (enforced by policy in our docs and sample vault).
