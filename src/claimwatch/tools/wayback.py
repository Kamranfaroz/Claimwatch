"""Opt-in Internet Archive Wayback Machine availability fallback client.

Uses the documented Wayback Availability JSON API:
  GET https://archive.org/wayback/available?url=<url>
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from claimwatch.safety.killswitch import KillSwitchTriggered
from claimwatch.safety.policy import PolicyViolation, validate_url
from claimwatch.tools.rate_limit import RateLimiter

WAYBACK_AVAILABILITY_URL = "https://archive.org/wayback/available"
MAX_WAYBACK_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class WaybackSnapshot:
    original_url: str
    snapshot_url: str
    timestamp: str = ""
    status: str = ""
    cached: bool = False


class WaybackClient:
    """Fail-soft opt-in Wayback Availability lookup with <=5s timeout and negative cache."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        cache_dir: Path,
        mock_mode: bool = False,
        limiter: RateLimiter | None = None,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 4.0,
        negative_ttl_seconds: float = 86400.0,
        outage_ttl_seconds: float = 300.0,
        is_cancelled: Callable[[], bool] | None = None,
        base_url: str = WAYBACK_AVAILABILITY_URL,
    ) -> None:
        self.enabled = bool(enabled)
        self.cache_dir = cache_dir / "wayback"
        self.mock_mode = mock_mode
        self.limiter = limiter or RateLimiter(max_per_second=5.0, max_per_hour=500)
        self.timeout_seconds = min(MAX_WAYBACK_TIMEOUT_SECONDS, max(0.5, float(timeout_seconds)))
        self._http = http_client or httpx.Client(timeout=self.timeout_seconds)
        self._owns_http = http_client is None
        self.negative_ttl_seconds = max(0.0, float(negative_ttl_seconds))
        self.outage_ttl_seconds = max(0.0, float(outage_ttl_seconds))
        self._is_cancelled = is_cancelled
        self.base_url = base_url.strip() or WAYBACK_AVAILABILITY_URL

    def close(self) -> None:
        if self._owns_http:
            try:
                self._http.close()
            except (httpx.HTTPError, OSError, RuntimeError):
                pass

    def _cache_path(self, safe_url: str) -> Path:
        digest = hashlib.sha256(safe_url.encode("utf-8", errors="replace")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, safe_url: str) -> tuple[bool, WaybackSnapshot | None]:
        """Return (cache_hit, snapshot_or_none)."""
        path = self._cache_path(safe_url)
        if not path.is_file():
            return False, None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cached_at = float(data.get("cached_at", 0.0))
            age = time.time() - cached_at
            if data.get("available"):
                snap_url = validate_url(str(data.get("snapshot_url") or ""))
                return True, WaybackSnapshot(
                    original_url=safe_url,
                    snapshot_url=snap_url,
                    timestamp=str(data.get("timestamp", "")),
                    status=str(data.get("status", "")),
                    cached=True,
                )
            ttl = self.outage_ttl_seconds if data.get("reason") == "outage" else self.negative_ttl_seconds
            if age < ttl:
                return True, None
        except Exception:
            return False, None
        return False, None

    def _write_cache(self, safe_url: str, payload: dict[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._cache_path(safe_url).write_text(
                json.dumps({**payload, "cached_at": time.time()}, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    @staticmethod
    def _validate_archive_snapshot_url(raw_url: str) -> str:
        safe = validate_url(raw_url)
        host = (urlparse(safe).hostname or "").lower()
        if host != "archive.org" and not host.endswith(".archive.org"):
            raise PolicyViolation(f"Wayback snapshot host not allowlisted: {host}")
        if safe.startswith("http://web.archive.org/"):
            safe = "https://" + safe[len("http://") :]
        return safe

    def lookup(self, target_url: str) -> WaybackSnapshot | None:
        """Query archive.org/wayback/available fail-softly; return None if disabled, down, or absent."""
        if not self.enabled:
            return None
        if self._is_cancelled and self._is_cancelled():
            raise KillSwitchTriggered("cancelled before wayback lookup")

        safe_url = validate_url(target_url)
        hit, cached_snap = self._read_cache(safe_url)
        if hit:
            return cached_snap

        # Mock mode never hits live archive.org unless explicitly pointed at a local stub URL
        parsed_base = urlparse(self.base_url)
        is_local_stub = (parsed_base.hostname or "").lower() in {"127.0.0.1", "localhost"}
        if self.mock_mode and not is_local_stub:
            return None

        self.limiter.acquire()
        if self._is_cancelled and self._is_cancelled():
            raise KillSwitchTriggered("cancelled during wayback rate wait")

        try:
            resp = self._http.get(
                self.base_url,
                params={"url": safe_url},
                timeout=self.timeout_seconds,
                headers={"User-Agent": "ClaimWatch/0.3 (+https://github.com/claimwatch)"},
            )
            if self._is_cancelled and self._is_cancelled():
                raise KillSwitchTriggered("cancelled after wayback request")
            if resp.status_code in {429, 503, 529} or resp.status_code >= 400:
                self._write_cache(safe_url, {"available": False, "reason": "outage", "http_status": resp.status_code})
                return None

            data = resp.json()
            snapshots = data.get("archived_snapshots") if isinstance(data, dict) else None
            closest = snapshots.get("closest") if isinstance(snapshots, dict) else None
            if not isinstance(closest, dict) or not closest.get("available"):
                self._write_cache(safe_url, {"available": False, "reason": "no_snapshot"})
                return None

            raw_snap_url = str(closest.get("url") or "").strip()
            cap_status = str(closest.get("status") or "200").strip()
            if cap_status and not cap_status.startswith("2"):
                self._write_cache(safe_url, {"available": False, "reason": "non_2xx_capture", "capture_status": cap_status})
                return None

            snap_url = self._validate_archive_snapshot_url(raw_snap_url)
            snap = WaybackSnapshot(
                original_url=safe_url,
                snapshot_url=snap_url,
                timestamp=str(closest.get("timestamp") or ""),
                status=cap_status,
                cached=False,
            )
            self._write_cache(
                safe_url,
                {
                    "available": True,
                    "snapshot_url": snap.snapshot_url,
                    "timestamp": snap.timestamp,
                    "status": snap.status,
                },
            )
            return snap
        except KillSwitchTriggered:
            raise
        except Exception:
            if self._is_cancelled and self._is_cancelled():
                raise KillSwitchTriggered("cancelled during wayback error")
            self._write_cache(safe_url, {"available": False, "reason": "outage"})
            return None
