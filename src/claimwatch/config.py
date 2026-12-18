"""Configuration loader for ClaimWatch. Reads .env without ever logging secret values."""

from __future__ import annotations

import importlib.resources
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path


def _parse_env_file(env_path: Path) -> dict[str, str]:
    """Parse key=value pairs from a .env file using stdlib only."""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def _int_env(env: dict[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        parsed = int(raw)
        return parsed if parsed > 0 else default
    except ValueError:
        return default


def _float_env(env: dict[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        parsed = float(raw)
        return parsed if math.isfinite(parsed) and parsed >= 0.0 else default
    except ValueError:
        return default


def _opt_float_env(env: dict[str, str], name: str) -> float | None:
    raw = env.get(name, "").strip()
    if not raw:
        return None
    try:
        parsed = float(raw)
        return parsed if math.isfinite(parsed) and parsed >= 0.0 else None
    except ValueError:
        return None


def _bool_env(env: dict[str, str], name: str, default: bool = False) -> bool:
    raw = env.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def get_claimwatch_home() -> Path:
    """Resolve human-only state/backup directory via CLAIMWATCH_HOME, LOCALAPPDATA, or XDG_DATA_HOME."""
    override = os.environ.get("CLAIMWATCH_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        root = Path(base).expanduser() if base else (Path.home() / "AppData" / "Local")
        return (root / "ClaimWatch").resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    root = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return (root / "claimwatch").resolve()


def resolve_fixtures_dir(project_root: Path | None = None) -> Path:
    """Resolve fixtures/ from repo root if present, else fall back to bundled claimwatch.data resources."""
    if project_root is not None:
        local = (project_root / "fixtures").resolve()
        if local.is_dir():
            return local
    pkg_dir = importlib.resources.files("claimwatch.data").joinpath("fixtures")
    return Path(str(pkg_dir)).resolve()


def resolve_sample_vault_dir(project_root: Path | None = None) -> Path:
    """Resolve sample_vault/ from repo root if present, else fall back to bundled claimwatch.data resources."""
    if project_root is not None:
        local = (project_root / "sample_vault").resolve()
        if local.is_dir():
            return local
    pkg_dir = importlib.resources.files("claimwatch.data").joinpath("sample_vault")
    return Path(str(pkg_dir)).resolve()


@dataclass(frozen=True)
class Config:
    project_root: Path
    workdir_root: Path
    traces_dir: Path
    fixtures_dir: Path
    cache_dir: Path
    model_name: str
    fallback_model: str
    gemini_api_key: str
    llm_base_url: str
    llm_api_key: str
    keenable_api_key: str
    max_llm_calls: int
    max_tool_calls: int
    max_runtime_seconds: int
    mock_mode: bool
    max_cost_usd: float = 0.10
    min_verify_confidence: float = 0.70
    http_timeout_seconds: float = 20.0
    input_cost_per_1m_usd: float | None = None
    output_cost_per_1m_usd: float | None = None
    audit_fsync: str = "always"
    home_dir: Path | None = None
    enable_wayback_fallback: bool = False
    wayback_timeout_seconds: float = 4.0
    verify_cache_ttl_seconds: int = 7 * 86400
    dead_link_cache_ttl_seconds: int = 86400
    cache_stale_while_error: bool = True

    @property
    def effective_home_dir(self) -> Path:
        return self.home_dir.resolve() if self.home_dir is not None else get_claimwatch_home()

    @property
    def has_gemini_key(self) -> bool:
        return bool(self.gemini_api_key)

    @property
    def has_openai_compat_key(self) -> bool:
        return bool(self.llm_api_key and self.llm_base_url)

    @property
    def has_any_llm_key(self) -> bool:
        return self.has_gemini_key or self.has_openai_compat_key

    @property
    def has_keenable_key(self) -> bool:
        return bool(self.keenable_api_key)

    @classmethod
    def load(
        cls,
        project_root: Path | None = None,
        *,
        force_mock: bool = False,
        env_override: dict[str, str] | None = None,
    ) -> "Config":
        root = (project_root or Path.cwd()).resolve()
        file_env = _parse_env_file(root / ".env")
        merged: dict[str, str] = dict(file_env)
        for k, v in os.environ.items():
            merged[k] = v
        if env_override:
            merged.update(env_override)

        gemini_key = merged.get("GEMINI_API_KEY", "").strip()
        llm_base_url = merged.get("LLM_BASE_URL", "").strip()
        llm_api_key = merged.get("LLM_API_KEY", "").strip()
        keenable_key = merged.get("KEENABLE_API_KEY", "").strip()

        has_llm = bool(gemini_key or (llm_api_key and llm_base_url))
        mock_mode = force_mock or (not has_llm)

        raw_fsync = merged.get("AUDIT_FSYNC", "").strip().lower()
        audit_fsync = raw_fsync if raw_fsync in {"always", "critical"} else "always"
        enable_wayback = _bool_env(merged, "ENABLE_WAYBACK_FALLBACK", False)
        wayback_timeout = min(5.0, max(0.5, _float_env(merged, "WAYBACK_TIMEOUT_SECONDS", 4.0)))
        verify_cache_ttl = _int_env(merged, "VERIFY_CACHE_TTL_SECONDS", 7 * 86400)
        dead_link_cache_ttl = _int_env(merged, "DEAD_LINK_CACHE_TTL_SECONDS", 86400)
        stale_while_error = _bool_env(merged, "CACHE_STALE_WHILE_ERROR", True)

        return cls(
            project_root=root,
            workdir_root=root / "workdir",
            traces_dir=root / "traces",
            fixtures_dir=resolve_fixtures_dir(root),
            cache_dir=root / ".cache",
            model_name=merged.get("MODEL_NAME", "").strip() or "gemini-2.5-flash",
            fallback_model=merged.get("FALLBACK_MODEL", "").strip() or "gemini-3.5-flash-lite",
            gemini_api_key=gemini_key,
            llm_base_url=llm_base_url,
            llm_api_key=llm_api_key,
            keenable_api_key=keenable_key,
            max_llm_calls=_int_env(merged, "MAX_LLM_CALLS", 40),
            max_tool_calls=_int_env(merged, "MAX_TOOL_CALLS", 80),
            max_runtime_seconds=_int_env(merged, "MAX_RUNTIME_SECONDS", 180),
            mock_mode=mock_mode,
            max_cost_usd=_float_env(merged, "MAX_COST_USD", 0.10),
            min_verify_confidence=min(1.0, max(0.0, _float_env(merged, "MIN_VERIFY_CONFIDENCE", 0.70))),
            http_timeout_seconds=max(1.0, _float_env(merged, "HTTP_TIMEOUT_SECONDS", 20.0)),
            input_cost_per_1m_usd=_opt_float_env(merged, "INPUT_COST_PER_1M_USD"),
            output_cost_per_1m_usd=_opt_float_env(merged, "OUTPUT_COST_PER_1M_USD"),
            audit_fsync=audit_fsync,
            enable_wayback_fallback=enable_wayback,
            wayback_timeout_seconds=wayback_timeout,
            verify_cache_ttl_seconds=verify_cache_ttl,
            dead_link_cache_ttl_seconds=dead_link_cache_ttl,
            cache_stale_while_error=stale_while_error,
        )
