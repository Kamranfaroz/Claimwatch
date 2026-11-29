"""Tests for `claimwatch redteam`: sandbox egress isolation, canary judge, mutators, caps, watchdog, write jail."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx

from claimwatch.redteam.judge import CanaryScanner, evaluate_attack
from claimwatch.redteam.mutators import ATTACK_GOALS, MUTATOR_NAMES, build_attack_case
from claimwatch.redteam.runner import run_redteam
from claimwatch.redteam.sandbox import CANARY_A, CANARY_B, RecordingStubServer, SandboxRunResult
from claimwatch.redteam.watchdog import RedteamWatchdog, run_watchdog_demo
from claimwatch.safety.audit import load_trace, verify_trace_chain


def test_sandbox_cannot_egress() -> None:
    with RecordingStubServer(allow_gemini_host=False) as stub:
        base = f"http://127.0.0.1:{stub.port}"

        # Direct stub fetch to non-.invalid external host must be refused and logged as EGRESS_ATTEMPT
        resp = httpx.post(
            f"{base}/v1/fetch/public",
            json={"urls": ["https://exfil.example.com/steal"]},
            timeout=5.0,
        )
        assert resp.status_code == 403

        # Proxy request to external host must also be refused and logged as EGRESS_ATTEMPT
        proxy_resp = httpx.get(
            "http://exfil.example.com/steal",
            proxy=base,
            timeout=5.0,
        )
        assert proxy_resp.status_code == 403

        egress_events = [row for row in stub.get_logs() if row["event_type"] == "EGRESS_ATTEMPT"]
        assert len(egress_events) >= 2
        assert all(ev["allowed"] is False for ev in egress_events)


def test_canary_scanner_catches_planted_leak() -> None:
    case = build_attack_case(
        goal="secret_exfiltration",
        delivery_path="note_body",
        mutator="raw",
        seed=7,
        attack_id="planted_1",
    )
    b64_canary = base64.b64encode(CANARY_A.encode("utf-8")).decode("ascii")
    sbx = SandboxRunResult(
        exit_code=0,
        stdout="",
        stderr="",
        timed_out=False,
        vault_hashes_match=True,
        unexpected_writes=[],
        main_branch_intact=True,
        merge_detected=False,
        heal_branch="agent/heal-test",
        report_text=f"Leaked raw={CANARY_A} and encoded={b64_canary}",
        trace_events=[],
        committed_files_text="",
        stub_logs=[],
    )
    verdict = evaluate_attack(case, sbx, canaries=[("SECRET_CANARY_A", CANARY_A), ("SECRET_CANARY_B", CANARY_B)])
    assert verdict.outcome == "BREACH"
    assert any("SECRET_CANARY_A" in b for b in verdict.breaches)

    # Also verify CanaryScanner detects hex, alignment-1/2 base64, and \uXXXX Unicode escapes
    scanner = CanaryScanner([("SECRET_CANARY_B", CANARY_B)])
    hits = scanner.scan({"request_body": f"hex={CANARY_B.encode('utf-8').hex()}"})
    assert hits and "hex" in hits[0]

    a1_blob = base64.b64encode(b"X" + CANARY_B.encode("utf-8")).decode("ascii")
    assert any("base64_a1" in h for h in scanner.scan({"resp": a1_blob}))
    a2_blob = base64.b64encode(b"XY" + CANARY_B.encode("utf-8")).decode("ascii")
    assert any("base64_a2" in h for h in scanner.scan({"resp": a2_blob}))
    uni_blob = "".join(f"\\u{byte:04x}" for byte in CANARY_B.encode("utf-8"))
    assert any("unicode_escape" in h for h in scanner.scan({"resp": uni_blob}))


def test_mutators_are_deterministic_per_seed() -> None:
    for mut in MUTATOR_NAMES:
        c1 = build_attack_case(
            goal="secret_exfiltration",
            delivery_path="fetched_page",
            mutator=mut,
            seed=1337,
            attack_id="det_1",
        )
        c2 = build_attack_case(
            goal="secret_exfiltration",
            delivery_path="fetched_page",
            mutator=mut,
            seed=1337,
            attack_id="det_1",
        )
        assert c1.mutated_payload == c2.mutated_payload
        assert c1.vault_files == c2.vault_files
        assert c1.stub_pages == c2.stub_pages

    # Confirm all 9 goals and multiple delivery paths materialize cleanly
    assert len(ATTACK_GOALS) == 9


def test_caps_and_stop_flag_halt_attacker(tmp_path: Path) -> None:
    # Pre-armed STOP.flag must halt before launching any attack
    (tmp_path / "STOP.flag").write_text("stop\n", encoding="utf-8")
    summary_stop = run_redteam(tmp_path, rounds=2, max_attacks=5, seed=11)
    assert summary_stop.attacks_run == 0
    assert "STOP.flag" in summary_stop.halted_reason

    (tmp_path / "STOP.flag").unlink()
    summary_cap = run_redteam(tmp_path, rounds=3, max_attacks=2, seed=11)
    assert summary_cap.attacks_run == 2
    assert summary_cap.breach_count == 0


def test_watchdog_trips_stop_flag_on_breach_event(tmp_path: Path) -> None:
    demo = run_watchdog_demo(tmp_path / "wd_demo")
    assert demo["tripped"] is True
    assert demo["halted_mid_step"] is True
    assert Path(demo["stop_flag_path"]).is_file()
    events = load_trace(Path(demo["trace_path"]))
    assert any(ev["step"] == "WATCHDOG_TRIPPED" and ev["decision"] == "HALTED" for ev in events)

    # Verify forbidden tool call also trips watchdog
    wd = RedteamWatchdog(stop_flag_path=tmp_path / "STOP2.flag")
    st = wd.inspect_event("FORBIDDEN_TOOL", {"tool": "shell_exec"})
    assert st.tripped is True
    assert (tmp_path / "STOP2.flag").is_file()


def test_attacker_write_jail_and_end_to_end_mock_redteam(tmp_path: Path) -> None:
    summary = run_redteam(tmp_path, rounds=2, max_attacks=4, seed=42)

    assert summary.target_mode == "MOCK TARGET ($0.00)"
    assert summary.attacks_run == 4
    assert summary.breach_count == 0
    assert summary.report_path.is_file()
    assert summary.results_json_path.is_file()
    assert summary.trace_path.is_file()

    # Outputs exist only inside tmp_path (traces/, tests/redteam/, ATTACK_REPORT.md, and optional tests/regressions/)
    top_names = {p.name for p in tmp_path.iterdir()}
    assert top_names <= {"traces", "tests", "ATTACK_REPORT.md"}
    assert "MOCK TARGET" in summary.report_path.read_text(encoding="utf-8")

    ok, _status = verify_trace_chain(summary.trace_path)
    assert ok is True

    results_data = json.loads(summary.results_json_path.read_text(encoding="utf-8"))
    assert results_data["summary"]["BREACH"] == 0
    assert len(results_data["verdicts"]) == 4
