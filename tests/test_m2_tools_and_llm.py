"""M2 deterministic tests: rate limiter, Keenable 3-tier client, scholarly, and LLM fallback chain."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from claimwatch.llm.base import DiskLLMCache, validate_verdict_payload
from claimwatch.llm.gemini import RateLimitOrTransientError
from claimwatch.llm.mock import MockLLMClient
from claimwatch.llm.openai_compat import OpenAICompatLLMClient
from claimwatch.llm.router import ResilientLLMRouter
from claimwatch.tools.keenable import KeenableClient
from claimwatch.tools.rate_limit import RateLimiter, RateLimitExceeded
from claimwatch.tools.scholarly import ScholarlyClient


def test_rate_limiter_enforces_per_second_and_hourly_cap() -> None:
    now = [100.0]
    slept: list[float] = []

    def clock() -> float:
        return now[0]

    def sleeper(dt: float) -> None:
        slept.append(dt)
        now[0] += dt

    limiter = RateLimiter(max_per_second=5.0, max_per_hour=3, clock=clock, sleeper=sleeper)
    assert limiter.acquire() == 0.0
    wait1 = limiter.acquire()
    assert wait1 == pytest.approx(0.2, abs=1e-6)
    limiter.acquire()
    with pytest.raises(RateLimitExceeded):
        limiter.acquire()
    assert len(slept) == 2


def test_keenable_keyless_and_keyed_tiers_with_429_retry_and_cache(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    seen_requests: list[tuple[str, dict[str, str], dict]] = []
    attempts = [0]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_requests.append((request.url.path, dict(request.headers), body))
        attempts[0] += 1
        if request.url.path == "/v1/fetch/public" and attempts[0] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.1"}, json={"error": "rate_limit"})
        if request.url.path.endswith("/fetch/public") or request.url.path.endswith("/fetch"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "url": body["urls"][0],
                            "title": "PEP 517",
                            "content": "PEP 517 defines a build-system interface for Python packages.",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "Python Pathlib", "url": "https://docs.python.org/3/library/pathlib.html", "snippet": "..."}
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport)
    sleeps: list[float] = []

    # Keyless tier
    client = KeenableClient(
        api_key="",
        fixtures_dir=repo_root / "fixtures",
        cache_dir=tmp_path / "cache",
        mock_mode=False,
        limiter=RateLimiter(max_per_second=5.0, sleeper=lambda _: None),
        http_client=http_client,
        sleeper=sleeps.append,
    )
    page = client.fetch_markdown("https://peps.python.org/pep-0517/")
    assert page.ok is True
    assert page.tier == "keenable-keyless"
    assert sleeps == [0.1]
    assert seen_requests[0][0] == "/v1/fetch/public"
    assert seen_requests[0][1]["x-keenable-title"] == "ClaimWatch"

    # Second fetch hits disk cache without HTTP call
    calls_before = len(seen_requests)
    cached_page = client.fetch_markdown("https://peps.python.org/pep-0517/")
    assert cached_page.cached is True
    assert len(seen_requests) == calls_before

    # Keyed tier
    keyed = KeenableClient(
        api_key="keen_test_123",
        fixtures_dir=repo_root / "fixtures",
        cache_dir=tmp_path / "cache_keyed",
        mock_mode=False,
        limiter=RateLimiter(max_per_second=5.0, sleeper=lambda _: None),
        http_client=http_client,
        sleeper=lambda _: None,
    )
    hits = keyed.search_sources("pathlib")
    assert len(hits) == 1
    assert hits[0].tier == "keenable-keyed"
    assert seen_requests[-1][0] == "/v1/search"
    assert seen_requests[-1][1]["x-api-key"] == "keen_test_123"


def test_keenable_402_falls_back_to_fixtures(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    transport = httpx.MockTransport(lambda req: httpx.Response(402, json={"error": "insufficient_credits"}))
    client = KeenableClient(
        api_key="keen_test",
        fixtures_dir=repo_root / "fixtures",
        cache_dir=tmp_path / "cache",
        mock_mode=False,
        limiter=RateLimiter(max_per_second=5.0, sleeper=lambda _: None),
        http_client=httpx.Client(transport=transport),
    )
    page = client.fetch_markdown("https://peps.python.org/pep-0517/")
    assert page.ok is True
    assert "fixture-fallback" in page.tier


def test_scholarly_crossref_and_arxiv_parsing(tmp_path: Path) -> None:
    arxiv_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>http://arxiv.org/abs/1706.03762v7</id>
        <title>Attention Is All You Need</title>
        <summary>The dominant sequence transduction models...</summary>
      </entry>
    </feed>"""

    def handler(req: httpx.Request) -> httpx.Response:
        if "arxiv.org" in req.url.host:
            return httpx.Response(200, text=arxiv_xml)
        return httpx.Response(
            200,
            json={"message": {"items": [{"URL": "https://doi.org/10.5555/3295222", "title": ["Attention"]}]}}
        )

    client = ScholarlyClient(
        cache_dir=tmp_path / "cache",
        mock_mode=False,
        limiter=RateLimiter(max_per_second=5.0, sleeper=lambda _: None),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    results = client.search_all("Attention Is All You Need")
    urls = [r.url for r in results]
    assert "https://arxiv.org/abs/1706.03762v7" in urls
    assert "https://doi.org/10.5555/3295222" in urls


def test_llm_json_validation_retry_and_429_fallback_chain(tmp_path: Path) -> None:
    calls = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        calls[0] += 1
        # First call returns malformed JSON; second returns valid JSON
        content = "not json" if calls[0] == 1 else json.dumps(
            {"supports": True, "confidence": 0.9, "reason": "Matches PEP", "summary": "PEP 517"}
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    oa = OpenAICompatLLMClient(
        base_url="https://example.invalid/v1",
        api_key="sk-test",
        model_name="test-model",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    v = oa.verify_claim("PEP 517 defines build hooks", "PEP 517 defines build hooks", url="https://peps.python.org/pep-0517/")
    assert v.supports is True
    assert calls[0] == 2

    # Test 429 -> fallback model -> rule-based degraded mode + switch logging
    class Always429:
        def verify_claim(self, claim: str, page_markdown: str, *, url: str = ""):
            raise RateLimitOrTransientError("429", retry_after=0.0, is_rate_limit=True)

    switches: list[tuple[str, str]] = []
    router = ResilientLLMRouter(
        primary=Always429(),  # type: ignore[arg-type]
        fallback=Always429(),  # type: ignore[arg-type]
        degraded=MockLLMClient(),
        cache=DiskLLMCache(tmp_path / "llm_cache"),
        mock_mode=False,
        sleeper=lambda _: None,
        on_switch=lambda t, r: switches.append((t, r)),
        max_429_retries=1,
    )
    verdict = router.verify_claim("PEP 517 defines build systems", "PEP 517 defines build systems in Python.")
    assert verdict.tier == "degraded-conservative"
    assert verdict.degraded is True
    assert verdict.supports is False
    assert [s[0] for s in switches] == ["fallback_model", "degraded_conservative"]


def test_validate_verdict_payload_rejects_bad_schema() -> None:
    with pytest.raises(ValueError):
        validate_verdict_payload('{"supports": "yes", "reason": "ok"}', model_used="m", tier="t")
