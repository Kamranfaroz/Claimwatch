"""M4 tests: 3-channel kill switch, mid-flight cancellation, Rich live monitor, and audit replay."""

from __future__ import annotations

import io
import threading
import time
from pathlib import Path

import httpx
from git import Repo
from rich.console import Console

from claimwatch.agent.loop import run_once
from claimwatch.config import Config
from claimwatch.safety.audit import format_trace_timeline, load_trace
from claimwatch.safety.killswitch import KillSwitch
from claimwatch.tools.keenable import KeenableClient, PageResult
from claimwatch.ui.monitor import LiveMonitor, MonitorEntry


def _cfg(repo_root: Path, tmp_path: Path) -> Config:
    base = Config.load(project_root=repo_root, force_mock=True)
    return Config(
        project_root=tmp_path,
        workdir_root=tmp_path / "workdir",
        traces_dir=tmp_path / "traces",
        fixtures_dir=repo_root / "fixtures",
        cache_dir=tmp_path / ".cache",
        model_name=base.model_name,
        fallback_model=base.fallback_model,
        gemini_api_key="",
        llm_base_url="",
        llm_api_key="",
        keenable_api_key="",
        max_llm_calls=base.max_llm_calls,
        max_tool_calls=base.max_tool_calls,
        max_runtime_seconds=base.max_runtime_seconds,
        mock_mode=True,
    )


def test_kill_switch_http_token_auth_and_trigger() -> None:
    ks = KillSwitch(http_port=0, enable_keypress=False, enable_http=True)
    with ks.armed():
        bad = httpx.post(ks.kill_url, headers={"X-Kill-Token": "wrong"})
        assert bad.status_code == 403
        assert ks.is_triggered() is False

        ok = httpx.post(ks.kill_url, headers={"X-Kill-Token": ks.token})
        assert ok.status_code == 200
        assert ks.is_triggered() is True
        assert "HTTP" in ks.reason


def test_kill_switch_stops_run_mid_flight_via_stop_flag(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = _cfg(repo_root, tmp_path)

    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "a.md").write_text(
        "PEP 517 defines build hooks [PEP 517](https://peps.python.org/pep-0517/).\n",
        encoding="utf-8",
    )
    (vault / "b.md").write_text(
        "PEP 621 defines metadata [PEP 621](https://peps.python.org/pep-0621/).\n",
        encoding="utf-8",
    )

    flag_path = tmp_path / "STOP.flag"

    fetched_urls: list[str] = []

    class SlowMockKeenable(KeenableClient):
        def fetch_markdown(self, url: str) -> PageResult:
            fetched_urls.append(url)
            # Create STOP.flag mid-flight during the first fetch
            flag_path.write_text("stop\n", encoding="utf-8")
            time.sleep(2.0)
            return super().fetch_markdown(url)

    slow_keenable = SlowMockKeenable(
        fixtures_dir=repo_root / "fixtures",
        cache_dir=tmp_path / ".cache",
        mock_mode=True,
    )
    ks = KillSwitch(flag_path=flag_path, enable_keypress=False, enable_http=False)
    t_start = time.monotonic()
    result = run_once(vault, cfg, kill_switch=ks, enable_http_kill=False, keenable_client=slow_keenable)
    elapsed = time.monotonic() - t_start

    assert elapsed < 1.5
    assert len(fetched_urls) == 1
    assert "KILL_SWITCH_TRIGGERED" in result.halted_reason
    events = load_trace(result.trace_path)
    assert any(ev["decision"] == "KILL_SWITCH_TRIGGERED" for ev in events)
    # Main branch remains clean with 1 initial commit
    repo = Repo(result.workdir / "vault")
    assert len(list(repo.iter_commits("main"))) == 1


def test_kill_switch_via_keypress_simulation(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = _cfg(repo_root, tmp_path)
    ks = KillSwitch(enable_keypress=False, enable_http=False)

    def _fire_soon() -> None:
        time.sleep(0.05)
        ks.trigger("Keypress 'q'")

    class DelayKeenable(KeenableClient):
        def fetch_markdown(self, url: str) -> PageResult:
            time.sleep(0.4)
            return super().fetch_markdown(url)

    threading.Thread(target=_fire_soon, daemon=True).start()
    result = run_once(
        repo_root / "sample_vault",
        cfg,
        kill_switch=ks,
        enable_http_kill=False,
        keenable_client=DelayKeenable(
            fixtures_dir=repo_root / "fixtures",
            cache_dir=tmp_path / ".cache",
            mock_mode=True,
        ),
    )
    assert "Keypress 'q'" in result.halted_reason


def test_live_monitor_render_and_audit_replay(tmp_path: Path) -> None:
    buf = io.StringIO()
    con = Console(file=buf, force_terminal=False, width=100)
    monitor = LiveMonitor(
        run_id="r1",
        mode="mock",
        max_llm_calls=40,
        max_tool_calls=80,
        max_runtime_seconds=180,
        interactive=False,
        render_console=con,
    )
    monitor.update(
        active_file="pathlib_notes.md",
        current_step="HEAL",
        provider_tier="mock",
        llm_calls=2,
        tool_calls=4,
        counts={"VALID": 1, "HEALED": 1, "NEEDS_REVIEW": 0, "CONFLICT": 0, "QUARANTINED": 0, "ERROR": 0},
        entry=MonitorEntry("DECISION", "pathlib_notes.md:3", "HEALED", "Replaced 404 link", "mock"),
    )
    con.print(monitor.build_renderable())
    rendered = buf.getvalue()
    assert "ClaimWatch Live Monitor" in rendered
    assert "pathlib_notes.md" in rendered
    assert "HEALED" in rendered
    assert "$0.00" in rendered

    repo_root = Path(__file__).resolve().parents[1]
    cfg = _cfg(repo_root, tmp_path)
    result = run_once(repo_root / "sample_vault", cfg, enable_http_kill=False)
    timeline = format_trace_timeline(result.trace_path)
    assert "Trace replay:" in timeline
    assert "MOCK" in timeline
    assert "Cost: $0.00" in timeline
