"""Keyless CrossRef and arXiv candidate lookup using the shared rate limiter and disk cache."""

from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path
from typing import Callable
from urllib.parse import quote_plus

import defusedxml.ElementTree as ET
import httpx

from claimwatch.safety.killswitch import KillSwitchTriggered
from claimwatch.safety.policy import PolicyViolation, validate_url
from claimwatch.tools.keenable import SearchResult
from claimwatch.tools.rate_limit import DiskWebCache, RateLimiter

CROSSREF_API = "https://api.crossref.org/works"
ARXIV_API = "https://export.arxiv.org/api/query"
USER_AGENT = "Claimwatch/0.2 (Research & Study citation healer)"


class ScholarlyClient:
    """Queries keyless CrossRef and arXiv APIs for academic replacement candidates."""

    def __init__(
        self,
        *,
        cache_dir: Path,
        mock_mode: bool = False,
        limiter: RateLimiter | None = None,
        http_client: httpx.Client | None = None,
        timeout_seconds: float = 15.0,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self.mock_mode = mock_mode
        env_crossref = os.environ.get("CLAIMWATCH_CROSSREF_API", "").strip()
        env_arxiv = os.environ.get("CLAIMWATCH_ARXIV_API", "").strip()
        self.crossref_api = env_crossref or CROSSREF_API
        self.arxiv_api = env_arxiv or ARXIV_API
        self._use_stub = bool(env_crossref or env_arxiv)
        self.limiter = limiter or RateLimiter(max_per_second=5.0, max_per_hour=500)
        self.cache = DiskWebCache(cache_dir)
        self._http = http_client or httpx.Client(timeout=timeout_seconds, headers={"User-Agent": USER_AGENT})
        self._owns_http = http_client is None
        self._is_cancelled = is_cancelled

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def search_crossref(self, query: str, *, rows: int = 3) -> list[SearchResult]:
        q = " ".join(query.split())[:200]
        if (self.mock_mode and not self._use_stub) or not q:
            return []
        cached = self.cache.get("crossref", f"{rows}:{q}")
        if isinstance(cached, list) and not self._use_stub:
            return [SearchResult(**r) for r in cached]

        try:
            self.limiter.acquire()
            resp = self._http.get(self.crossref_api, params={"query": q, "rows": rows})
            if resp.status_code != 200:
                return []
            items = resp.json().get("message", {}).get("items", [])
            results: list[SearchResult] = []
            for item in items:
                url = str(item.get("URL", "")).strip()
                if not url:
                    continue
                try:
                    safe_url = validate_url(url)
                except (PolicyViolation, ValueError):
                    continue
                titles = item.get("title") or []
                title = str(titles[0]) if titles else safe_url
                abstract = str(item.get("abstract", ""))[:300]
                results.append(
                    SearchResult(title=title, url=safe_url, snippet=abstract, tier="crossref-keyless")
                )
            self.cache.put("crossref", f"{rows}:{q}", [asdict(r) for r in results])
            return results
        except KillSwitchTriggered:
            raise
        except Exception as exc:
            if self._is_cancelled and self._is_cancelled():
                raise KillSwitchTriggered("cancelled during CrossRef search") from exc
            return []

    def search_arxiv(self, query: str, *, max_results: int = 3) -> list[SearchResult]:
        q = " ".join(query.split())[:200]
        if (self.mock_mode and not self._use_stub) or not q:
            return []
        cached = self.cache.get("arxiv", f"{max_results}:{q}")
        if isinstance(cached, list) and not self._use_stub:
            return [SearchResult(**r) for r in cached]

        try:
            self.limiter.acquire()
            url = f"{self.arxiv_api}?search_query=all:{quote_plus(q)}&start=0&max_results={max_results}"
            resp = self._http.get(url)
            if resp.status_code != 200:
                return []
            root = ET.fromstring(resp.text)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            results: list[SearchResult] = []
            for entry in root.findall("atom:entry", ns):
                id_el = entry.find("atom:id", ns)
                title_el = entry.find("atom:title", ns)
                summary_el = entry.find("atom:summary", ns)
                if id_el is None or not id_el.text:
                    continue
                raw_url = id_el.text.strip().replace("http://arxiv.org/", "https://arxiv.org/")
                try:
                    safe_url = validate_url(raw_url)
                except (PolicyViolation, ValueError):
                    continue
                title = " ".join((title_el.text or safe_url).split()) if title_el is not None else safe_url
                snippet = " ".join((summary_el.text or "").split())[:300] if summary_el is not None else ""
                results.append(
                    SearchResult(title=title, url=safe_url, snippet=snippet, tier="arxiv-keyless")
                )
            self.cache.put("arxiv", f"{max_results}:{q}", [asdict(r) for r in results])
            return results
        except KillSwitchTriggered:
            raise
        except Exception as exc:
            if self._is_cancelled and self._is_cancelled():
                raise KillSwitchTriggered("cancelled during arXiv search") from exc
            return []

    def search_all(self, query: str, *, max_results: int = 3) -> list[SearchResult]:
        if self.mock_mode and not self._use_stub:
            return []
        combined = self.search_arxiv(query, max_results=max_results)
        combined.extend(self.search_crossref(query, rows=max_results))
        return combined
