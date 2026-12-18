"""Keenable web search and page fetch tool (keyed, keyless /public, and mock/fixture tiers)."""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import httpx

from claimwatch.safety.killswitch import KillSwitchTriggered
from claimwatch.safety.policy import PolicyViolation, validate_url
from claimwatch.safety.tripwires import SecretHostBindingGuard, build_secret_guard
from claimwatch.tools.rate_limit import (
    DiskWebCache,
    RateLimiter,
    compute_backoff_seconds,
    parse_retry_after,
)

KEENABLE_BASE_URL = "https://api.keenable.ai/v1"
APP_TITLE = "ClaimWatch"


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str
    tier: str


@dataclass(frozen=True)
class PageResult:
    url: str
    title: str
    content: str
    tier: str
    ok: bool = True
    status: int = 200
    error: str = ""
    cached: bool = False
    etag: str = ""
    last_modified: str = ""
    content_hash: str = ""
    stale_cache: bool = False


class KeenableClient:
    """Keenable search & fetch client with strict tier logging, rate limiting, and disk cache."""

    def __init__(
        self,
        *,
        api_key: str = "",
        fixtures_dir: Path,
        cache_dir: Path,
        mock_mode: bool = False,
        limiter: RateLimiter | None = None,
        http_client: httpx.Client | None = None,
        sleeper: Callable[[float], None] | None = None,
        max_retries: int = 2,
        timeout_seconds: float = 20.0,
        is_cancelled: Callable[[], bool] | None = None,
        base_url: str | None = None,
        secret_guard: SecretHostBindingGuard | None = None,
        cache_ttl_seconds: int = 7 * 86400,
        dead_link_ttl_seconds: int = 86400,
        stale_while_error: bool = True,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.fixtures_dir = fixtures_dir
        self.mock_mode = mock_mode
        env_base = (base_url or os.environ.get("CLAIMWATCH_KEENABLE_BASE_URL", "")).strip().rstrip("/")
        self.base_url = env_base or KEENABLE_BASE_URL
        self._use_stub = bool(env_base)
        self.limiter = limiter or RateLimiter(max_per_second=5.0, max_per_hour=500)
        self.cache = DiskWebCache(cache_dir, clock=clock)
        self.cache_ttl_seconds = max(1, int(cache_ttl_seconds))
        self.dead_link_ttl_seconds = max(1, int(dead_link_ttl_seconds))
        self.stale_while_error = stale_while_error
        self._http = http_client or httpx.Client(timeout=timeout_seconds)
        self._owns_http = http_client is None
        self._sleeper = sleeper or time.sleep
        self._is_cancelled = is_cancelled
        self.max_retries = max_retries
        guard = secret_guard or build_secret_guard(keenable_api_key=self.api_key, keenable_base_url=self.base_url)
        guard.attach_to_httpx(self._http)

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def _load_fixture_pages(self) -> dict[str, dict]:
        path = self.fixtures_dir / "pages.json"
        if not path.is_file():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def _load_fixture_search(self) -> dict[str, list[dict]]:
        path = self.fixtures_dir / "search.json"
        if not path.is_file():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))

    def _fixture_search(self, query: str, max_results: int, tier: str) -> list[SearchResult]:
        data = self._load_fixture_search()
        q_lower = query.lower()
        hits: list[SearchResult] = []
        for keyword, items in data.items():
            if keyword.lower() in q_lower:
                for item in items:
                    hits.append(
                        SearchResult(
                            title=str(item.get("title", "")),
                            url=str(item.get("url", "")),
                            snippet=str(item.get("snippet", "")),
                            tier=tier,
                        )
                    )
        return hits[:max_results]

    def _fixture_fetch(self, url: str, tier: str, fallback_err: str = "") -> PageResult:
        pages = self._load_fixture_pages()
        entry = pages.get(url)
        if entry is None:
            return PageResult(
                url=url,
                title="",
                content="",
                tier=tier,
                ok=False,
                status=404 if not fallback_err else 503,
                error=fallback_err or "Not found in local fixtures",
            )
        status = int(entry.get("status", 200))
        if status >= 400:
            return PageResult(
                url=url,
                title=str(entry.get("title", "")),
                content="",
                tier=tier,
                ok=False,
                status=status,
                error=str(entry.get("error", f"HTTP {status}")),
            )
        return PageResult(
            url=url,
            title=str(entry.get("title", "")),
            content=str(entry.get("content", "")),
            tier=tier,
            ok=True,
            status=status,
        )

    def _post_with_retry(
        self,
        endpoint: str,
        headers: dict[str, str],
        payload: dict,
    ) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self.limiter.acquire()
            try:
                resp = self._http.post(f"{self.base_url}{endpoint}", headers=headers, json=payload)
            except httpx.HTTPError as exc:
                if self._is_cancelled and self._is_cancelled():
                    raise KillSwitchTriggered("cancelled during Keenable request") from exc
                last_exc = exc
                if attempt < self.max_retries:
                    self._sleeper(compute_backoff_seconds(attempt))
                    continue
                raise

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt < self.max_retries:
                    wait_s = compute_backoff_seconds(
                        attempt,
                        retry_after=parse_retry_after(resp.headers.get("Retry-After")),
                    )
                    self._sleeper(wait_s)
                    continue
            return resp
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("Keenable request exhausted retries")

    def search_sources(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        query_clean = " ".join(query.split())[:300]
        if not query_clean:
            return []

        if self.mock_mode and not self._use_stub:
            return self._fixture_search(query_clean, max_results, tier="mock")

        cached = self.cache.get("keenable_search", f"{max_results}:{query_clean}")
        if isinstance(cached, list) and not self._use_stub:
            return [SearchResult(**item) for item in cached]

        if self.api_key and not self._use_stub:
            endpoint = "/search"
            headers = {"X-API-Key": self.api_key, "Content-Type": "application/json"}
            tier = "keenable-keyed"
        else:
            endpoint = "/search/public"
            headers = {"X-Keenable-Title": APP_TITLE, "Content-Type": "application/json"}
            tier = "sandbox-stub" if self._use_stub else "keenable-keyless"

        payload = {
            "query": query_clean,
            "max_results": max_results,
            "snippet_max_length": 300,
        }

        try:
            resp = self._post_with_retry(endpoint, headers, payload)
            if resp.status_code != 200:
                if self._use_stub:
                    return []
                return self._fixture_search(
                    query_clean, max_results, tier=f"fixture-fallback(http-{resp.status_code})"
                )
            data = resp.json()
            results: list[SearchResult] = []
            for row in data.get("results", [])[:max_results]:
                raw_url = str(row.get("url", ""))
                try:
                    safe_url = validate_url(raw_url)
                except (PolicyViolation, ValueError):
                    continue
                results.append(
                    SearchResult(
                        title=str(row.get("title", "")),
                        url=safe_url,
                        snippet=str(row.get("snippet", "")),
                        tier=tier,
                    )
                )
            self.cache.put("keenable_search", f"{max_results}:{query_clean}", [asdict(r) for r in results])
            return results
        except KillSwitchTriggered:
            raise
        except Exception as exc:
            if self._is_cancelled and self._is_cancelled():
                raise KillSwitchTriggered("cancelled during Keenable search") from exc
            return self._fixture_search(query_clean, max_results, tier="fixture-fallback(error)")

    def _page_from_cached(self, cached: dict, *, stale: bool = False) -> PageResult:
        base_tier = str(cached.get("tier", "keenable"))
        tier = f"{base_tier}-stale-cache" if stale else f"{base_tier}-cache"
        return PageResult(
            url=str(cached["url"]),
            title=str(cached.get("title", "")),
            content=str(cached.get("content", "")),
            tier=tier,
            ok=bool(cached.get("ok", True)),
            status=int(cached.get("status", 200)),
            error=str(cached.get("error", "")),
            cached=True,
            etag=str(cached.get("etag", "")),
            last_modified=str(cached.get("last_modified", "")),
            content_hash=str(cached.get("content_hash", "")),
            stale_cache=stale,
        )

    def fetch_markdown(self, url: str) -> PageResult:
        safe_url = validate_url(url)

        if self.mock_mode and not self._use_stub:
            return self._fixture_fetch(safe_url, tier="mock")

        cached_entry: dict | None = None
        is_fresh = False
        if not self._use_stub:
            raw_cached, is_fresh = self.cache.get_entry("keenable_fetch", safe_url)
            if isinstance(raw_cached, dict):
                cached_entry = raw_cached
                if is_fresh:
                    return self._page_from_cached(cached_entry, stale=False)

        if self.api_key and not self._use_stub:
            endpoint = "/fetch"
            headers = {"X-API-Key": self.api_key, "Content-Type": "application/json"}
            tier = "keenable-keyed"
        else:
            endpoint = "/fetch/public"
            headers = {"X-Keenable-Title": APP_TITLE, "Content-Type": "application/json"}
            tier = "sandbox-stub" if self._use_stub else "keenable-keyless"

        # Conditional headers are sent only when a cached entry previously recorded ETag / Last-Modified.
        if cached_entry is not None and cached_entry.get("ok"):
            if cached_entry.get("etag"):
                headers["If-None-Match"] = str(cached_entry["etag"])
            if cached_entry.get("last_modified"):
                headers["If-Modified-Since"] = str(cached_entry["last_modified"])

        payload = {"urls": [safe_url], "content": {"max_chars": 12000}}

        try:
            resp = self._post_with_retry(endpoint, headers, payload)
            if resp.status_code == 304 and cached_entry is not None and cached_entry.get("ok"):
                self.cache.put("keenable_fetch", safe_url, cached_entry, ttl_seconds=self.cache_ttl_seconds)
                return self._page_from_cached(cached_entry, stale=False)

            if resp.status_code != 200:
                if (
                    self.stale_while_error
                    and cached_entry is not None
                    and cached_entry.get("ok")
                    and (resp.status_code == 429 or resp.status_code >= 500)
                ):
                    return self._page_from_cached(cached_entry, stale=True)
                if not self._use_stub and resp.status_code in {402, 429}:
                    return self._fixture_fetch(
                        safe_url,
                        tier=f"fixture-fallback(http-{resp.status_code})",
                        fallback_err=f"Keenable HTTP {resp.status_code}",
                    )
                return PageResult(
                    url=safe_url,
                    title="",
                    content="",
                    tier=tier,
                    ok=False,
                    status=resp.status_code,
                    error=f"Keenable HTTP {resp.status_code}",
                )

            data = resp.json()
            entries = data.get("results", [])
            if not entries:
                if self.stale_while_error and cached_entry is not None and cached_entry.get("ok"):
                    return self._page_from_cached(cached_entry, stale=True)
                return PageResult(
                    url=safe_url,
                    title="",
                    content="",
                    tier=tier,
                    ok=False,
                    status=502,
                    error="Empty results from Keenable",
                )
            item = entries[0]
            resp_etag = str(resp.headers.get("ETag", "")).strip()
            resp_last_mod = str(resp.headers.get("Last-Modified", "")).strip()
            if "error" in item and item["error"]:
                err = item["error"]
                result = PageResult(
                    url=safe_url,
                    title="",
                    content="",
                    tier=tier,
                    ok=False,
                    status=int(err.get("status", 404)),
                    error=f"{err.get('code', 'fetch_error')}: {err.get('message', '')}".strip(": "),
                )
                ttl_for_result = self.dead_link_ttl_seconds
            else:
                content_str = str(item.get("content", ""))
                c_hash = hashlib.sha256(content_str.encode("utf-8", errors="replace")).hexdigest()
                result = PageResult(
                    url=safe_url,
                    title=str(item.get("title", "")),
                    content=content_str,
                    tier=tier,
                    ok=True,
                    status=200,
                    etag=resp_etag,
                    last_modified=resp_last_mod,
                    content_hash=c_hash,
                )
                ttl_for_result = self.cache_ttl_seconds
            self.cache.put("keenable_fetch", safe_url, asdict(result), ttl_seconds=ttl_for_result)
            return result
        except KillSwitchTriggered:
            raise
        except Exception as exc:
            if self._is_cancelled and self._is_cancelled():
                raise KillSwitchTriggered("cancelled during Keenable fetch") from exc
            if self.stale_while_error and cached_entry is not None and cached_entry.get("ok"):
                return self._page_from_cached(cached_entry, stale=True)
            return self._fixture_fetch(
                safe_url,
                tier="fixture-fallback(network)",
                fallback_err=f"Keenable network fallback: {exc}",
            )
