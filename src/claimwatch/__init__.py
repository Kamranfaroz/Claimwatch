"""ClaimWatch: autonomous Markdown research vault verification and healing agent."""

from __future__ import annotations

import importlib.metadata
import tomllib
from pathlib import Path


def get_version() -> str:
    """Return package version from installed metadata or editable checkout pyproject.toml."""
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            ver = str((data.get("project") or {}).get("version") or "").strip()
            if ver:
                return ver
        except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
            pass
    try:
        return importlib.metadata.version("claimwatch")
    except importlib.metadata.PackageNotFoundError:
        return "0.4.3"


__version__ = get_version()
