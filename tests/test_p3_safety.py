"""P3 safety tests: BaseException kill switch, latched STOP.flag/control.jsonl, tripwires, fsync, and CW errors."""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

from claimwatch.cli import main as cli_main
from claimwatch.config import Config
from claimwatch.llm.gemini import GeminiLLMClient
from claimwatch.safety.audit import AuditLogger
from claimwatch.safety.control_log import (
    append_control_event,
    clear_stop_flag_and_resume,
    get_workspace_status,
    verify_control_chain,
    write_stop_flag_atomic,
)
from claimwatch.safety.errors import (
    render_errors_markdown,
    scrub_secrets_and_queries,
    write_scrubbed_crash_log,
)
from claimwatch.safety.killswitch import KillSwitch, KillSwitchTriggered
from claimwatch.safety.tripwires import (
    SecretExfilError,
    SecretHostBindingGuard,
    TripwireMonitor,
)


def test_kill_switch_triggered_is_base_exception_and_runs_finally(tmp_path: Path) -> None:
    assert issubclass(KillSwitchTriggered, BaseException)
    assert not issubclass(KillSwitchTriggered, Exception)

    ks = KillSwitch(
        flag_path=tmp_path / "STOP.flag",
        control_log_path=tmp_path / ".cache" / "control.jsonl",
        enable_keypress=False,
        enable_http=False,
    )
    cleaned_up = False
    try:
        try:
            ks.trigger("unit test kill", source="test", latch=True)
            ks.sleep(0.1)
        except Exception as exc:  # pragma: no cover - must never swallow BaseException
            raise AssertionError(f"except Exception swallowed KillSwitchTriggered: {exc}") from exc
    except KillSwitchTriggered:
        pass
    finally:
        ks.stop()
        cleaned_up = True

    assert cleaned_up is True
    assert (tmp_path / "STOP.flag").is_file()
    assert all(not t.is_alive() for t in ks._threads)


def test_atomic_stop_flag_control_chain_status_and_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "vault").mkdir()
    flag_path = tmp_path / "STOP.flag"
    control_path = tmp_path / ".cache" / "control.jsonl"
    kill_server_file = tmp_path / ".cache" / "kill_server.json"
    kill_server_file.parent.mkdir(parents=True, exist_ok=True)
    secret_tok = "TopSecretKillToken987654321"
    kill_server_file.write_text(
        json.dumps({"host": "127.0.0.1", "port": 9999, "pid": os.getpid(), "token": secret_tok}),
        encoding="utf-8",
    )

    write_stop_flag_atomic(flag_path, reason="Test latch", source="unit_test")
    append_control_event(control_path, action="KILL", reason="Test latch", actor="unit_test")
    ok, msg, events = verify_control_chain(control_path)
    assert ok is True
    assert "tamper-evident, not tamper-proof" in msg.lower()
    assert len(events) == 1

    # Latched STOP.flag blocks CLI run with CW-3001
    rc_latched = cli_main(["run", "--vault", str(tmp_path / "vault"), "--mock", "--quiet"])
    out_latched = capsys.readouterr().out
    assert rc_latched == 2
    assert "[CW-3001]" in out_latched

    # claimwatch status reports latch and tamper-evident disclaimer, never kill token
    rc_status = cli_main(["status", "--workspace", str(tmp_path)])
    out_status = capsys.readouterr().out
    assert rc_status == 0
    assert "Latched (STOP.flag): YES" in out_status
    assert "tamper-evident, not tamper-proof" in out_status.lower()
    assert secret_tok not in out_status

    # claimwatch resume clears STOP.flag and logs RESUME event
    rc_resume = cli_main(["resume", "--workspace", str(tmp_path), "--reason", "all clear"])
    capsys.readouterr()
    assert rc_resume == 0
    assert not flag_path.exists()
    st = get_workspace_status(tmp_path)
    assert st["latched"] is False
    assert st["control_chain_ok"] is True
    assert st["control_event_count"] == 2
    assert st["last_event"]["action"] == "RESUME"

    # Tampering control.jsonl breaks hash-chain verification
    lines = control_path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["reason"] = "tampered"
    lines[0] = json.dumps(tampered)
    control_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok_bad, msg_bad, _ = verify_control_chain(control_path)
    assert ok_bad is False
    assert "TAMPERED" in msg_bad

    # Helper clear handles clean state gracefully
    assert clear_stop_flag_and_resume(flag_path, tmp_path / ".cache" / "control2.jsonl") is False


def test_tripwire_monitor_uncached_calls_and_no_progress() -> None:
    tm = TripwireMonitor(max_uncached_calls_per_item=6, max_consecutive_no_progress=5)

    # Cached hits never advance uncached counter
    for _ in range(10):
        assert tm.record_network_call("note.md:1:u", cached=True) is None
    for _ in range(6):
        assert tm.record_network_call("note.md:1:u", cached=False) is None
    tripped = tm.record_network_call("note.md:1:u", cached=False)
    assert tripped is not None and "exceeded max uncached calls" in tripped

    # Consecutive no-progress resets on VALID/HEALED and trips on 5 ERRORs
    for idx in range(4):
        assert tm.record_item_outcome(f"item{idx}", status="ERROR", error_sig="404") is None
    assert tm.record_item_outcome("item_ok", status="VALID") is None
    for idx in range(4):
        assert tm.record_item_outcome(f"b{idx}", status="ERROR", error_sig="503") is None
    stalled = tm.record_item_outcome("b4", status="ERROR", error_sig="503")
    assert stalled is not None and "no-progress" in stalled


def test_secret_host_binding_guard_and_httpx_hooks() -> None:
    gem_secret = "AIzaTestBoundGeminiSecret000000000000"
    keen_secret = "keen_boundsecret_0000000000000000"
    guard = SecretHostBindingGuard(
        [
            ("GEMINI_API_KEY", gem_secret, {"generativelanguage.googleapis.com"}),
            ("KEENABLE_API_KEY", keen_secret, {"api.keenable.ai"}),
        ]
    )

    # Allowed: legitimate auth header sent ONLY to bound host
    ok, _ = guard.check_outbound_request(
        "https://generativelanguage.googleapis.com/v1/models/gemini-2.5-flash:generateContent",
        body='{"prompt":"clean text"}',
        headers={"x-goog-api-key": gem_secret},
    )
    assert ok is True

    # Blocked: secret inside query string even for bound host
    ok_q, reason_q = guard.check_outbound_request(
        f"https://generativelanguage.googleapis.com/v1/models?key={gem_secret}",
        headers={},
    )
    assert ok_q is False and "URL/query" in reason_q

    # Blocked: secret inside request body even for bound host
    ok_b, reason_b = guard.check_outbound_request(
        "https://generativelanguage.googleapis.com/v1/models",
        body=f"leaked: {keen_secret}",
        headers={"x-goog-api-key": gem_secret},
    )
    assert ok_b is False and "request body" in reason_b

    # Blocked: secret sent in auth header to wrong/untrusted host
    ok_h, reason_h = guard.check_outbound_request(
        "https://evil.invalid/collect",
        headers={"Authorization": f"Bearer {gem_secret}"},
    )
    assert ok_h is False and "unauthorized host" in reason_h

    # Blocked via GeminiLLMClient httpx response hook if response reflects a secret
    def _reflect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=f"upstream echoed secret {gem_secret}")

    g_client = GeminiLLMClient(
        gem_secret,
        "gemini-2.5-flash",
        httpx_client=httpx.Client(transport=httpx.MockTransport(_reflect_handler)),
        secret_guard=guard,
    )
    with pytest.raises(SecretExfilError):
        g_client.verify_claim("PEP 517", "PEP 517 spec")


def test_audit_fsync_always_vs_critical(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fsync_calls: list[int] = []
    monkeypatch.setattr(os, "fsync", lambda fd: fsync_calls.append(fd))

    a_always = AuditLogger(tmp_path / "t1", mock_mode=True, run_id="always1", fsync_mode="always")
    a_always.log(step="SCAN", decision="OK")
    a_always.log(step="EXTRACT", decision="OK")
    a_always.log(step="KILL_SWITCH", decision="KILL_SWITCH_TRIGGERED")
    assert len(fsync_calls) == 3

    fsync_calls.clear()
    a_crit = AuditLogger(tmp_path / "t2", mock_mode=True, run_id="crit1", fsync_mode="critical")
    a_crit.log(step="SCAN", decision="OK")
    a_crit.log(step="EXTRACT", decision="OK")
    a_crit.log(step="KILL_SWITCH", decision="KILL_SWITCH_TRIGGERED")
    assert len(fsync_calls) == 1

    cfg = Config.load(project_root=tmp_path, force_mock=True, env_override={"AUDIT_FSYNC": "critical"})
    assert cfg.audit_fsync == "critical"
    cfg_default = Config.load(project_root=tmp_path, force_mock=True, env_override={})
    assert cfg_default.audit_fsync == "always"


def test_error_catalog_docs_match_and_scrubbed_crash_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    checked_in = (repo_root / "docs" / "errors.md").read_text(encoding="utf-8")
    assert checked_in == render_errors_markdown()

    sample_secret = "custom-super-secret-value-xyz"
    raw = (
        f"GET https://example.com/kill?token=secretTok&key=AIzaAbCdEfGhIjKlMnOpQrStUvWxYz123456\n"
        f"keen_abc1234567890 value={sample_secret} Bearer mybearertoken12345"
    )
    scrubbed = scrub_secrets_and_queries(raw, extra_secrets=[sample_secret])
    assert "secretTok" not in scrubbed
    assert "AIzaAbCdEf" not in scrubbed
    assert "keen_abc123" not in scrubbed
    assert sample_secret not in scrubbed
    assert "mybearertoken12345" not in scrubbed
    assert "?<redacted-query>" in scrubbed

    crash_file = write_scrubbed_crash_log(
        tmp_path / "traces",
        code="CW-9000",
        exc=RuntimeError(f"boom https://host.invalid/api?token={sample_secret}"),
        traceback_text=f"Traceback...\nRuntimeError: AIzaAbCdEfGhIjKlMnOpQrStUvWxYz123456 {sample_secret}",
        extra_secrets=[sample_secret],
    )
    crash_txt = crash_file.read_text(encoding="utf-8")
    assert sample_secret not in crash_txt
    assert "AIzaAbCdEf" not in crash_txt
    assert "?<redacted-query>" in crash_txt

    # CLI unexpected error + --debug writes scrubbed crash log and prints [CW-9000]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("claimwatch.cli._dispatch", lambda _args: (_ for _ in ()).throw(RuntimeError("explode ?key=AIzaAbCdEfGhIjKlMnOpQrStUvWxYz123456")))
    rc = cli_main(["--debug", "status"])
    out = capsys.readouterr().out
    assert rc == 2
    assert "[CW-9000]" in out
    assert "AIzaAbCdEf" not in out
    assert list((tmp_path / "traces").glob("crash-*.log"))
