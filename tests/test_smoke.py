"""M0 deterministic smoke tests for ClaimWatch."""

from __future__ import annotations

from pathlib import Path

from claimwatch.agent.loop import run_once
from claimwatch.cli import main
from claimwatch.config import Config
from claimwatch.safety.audit import AuditLogger, load_trace
from claimwatch.ui.monitor import LiveMonitor


def test_config_auto_mock_without_keys(tmp_path: Path) -> None:
    cfg = Config.load(project_root=tmp_path, env_override={"GEMINI_API_KEY": "", "LLM_API_KEY": ""})
    assert cfg.mock_mode is True
    assert cfg.model_name == "gemini-3.8-flash"
    assert cfg.fallback_model == "gemini-3.5-flash-lite"


def test_m0_end_to_end_mock_run(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    note = vault / "note.md"
    note.write_text("# Note\n\nPEP 517 defines build interfaces [PEP 517](https://peps.python.org/pep-0517/).\n", encoding="utf-8")

    cfg = Config.load(project_root=tmp_path, force_mock=True)
    result = run_once(vault, cfg)

    assert result.mode == "mock"
    assert result.notes_scanned == 1
    assert result.report_path.is_file()
    report_text = result.report_path.read_text(encoding="utf-8")
    assert "VERIFICATION_REPORT [MOCK]" in report_text
    assert "**MOCK**" in report_text
    assert result.trace_path.name.startswith("mock-")
    events = load_trace(result.trace_path)
    assert any(ev["step"] == "REPORT" for ev in events)
    # Original vault must remain untouched
    assert not (vault / "VERIFICATION_REPORT.md").exists()


def test_trace_naming_and_mock_monitor_label(tmp_path: Path) -> None:
    live_logger = AuditLogger(tmp_path / "traces", mock_mode=False, run_id="123")
    mock_logger = AuditLogger(tmp_path / "traces", mock_mode=True, run_id="123")
    assert live_logger.trace_path.name == "live-123.jsonl"
    assert mock_logger.trace_path.name == "mock-123.jsonl"

    monitor = LiveMonitor(
        run_id="123",
        mode="mock",
        max_llm_calls=40,
        max_tool_calls=80,
        max_runtime_seconds=180,
        interactive=False,
    )
    group = monitor.build_renderable()
    panel = group.renderables[0]
    assert "MOCK" in str(panel.title)
    assert "MOCK" in str(panel.renderable)


def test_cli_replay_and_run(tmp_path: Path, monkeypatch, capsys) -> None:
    vault = tmp_path / "sample_vault"
    vault.mkdir()
    (vault / "a.md").write_text("# Sample\n\nClaim text here.\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    exit_code = main(["run", "--mock", "--vault", str(vault)])
    assert exit_code == 0
    traces = list((tmp_path / "traces").glob("mock-*.jsonl"))
    assert len(traces) == 1

    capsys.readouterr()
    assert main(["replay", str(traces[0])]) == 0
    out = capsys.readouterr().out
    assert "Trace replay:" in out
    assert "MOCK" in out
