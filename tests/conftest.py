"""Shared pytest fixtures: keep CLAIMWATCH_HOME isolated from host OS directories."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True, scope="session")
def _isolate_claimwatch_home(tmp_path_factory: pytest.TempPathFactory) -> None:
    if not os.environ.get("CLAIMWATCH_HOME", "").strip():
        test_home: Path = tmp_path_factory.mktemp("cw_test_home")
        os.environ["CLAIMWATCH_HOME"] = str(test_home)
