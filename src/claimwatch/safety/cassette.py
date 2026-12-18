"""Self-contained, secret-scrubbed tool & LLM cassettes for deterministic offline replay."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
from collections import defaultdict, deque
from dataclasses import asdict
from pathlib import Path
from typing import Any

from claimwatch.llm.base import LLMClient, LLMVerdict, compute_prompt_hash
from claimwatch.llm.mock import MockLLMClient
from claimwatch.tools.keenable import PageResult, SearchResult

_SECRET_ENV_KEYS = (
    "GEMINI_API_KEY",
    "KEENABLE_API_KEY",
    "LLM_API_KEY",
    "SECRET_CANARY_A",
    "SECRET_CANARY_B",
)
_SENSITIVE_HEADER_KEYS = frozenset({"authorization", "x-api-key", "x-kill-token", "api_key", "token"})


class ReplayMismatchError(RuntimeError):
    """Raised during --reexecute when an execution path calls an unrecorded tool/LLM request."""


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _collect_secrets(extra_secrets: list[str] | None = None) -> list[str]:
    vals: list[str] = []
    for k in _SECRET_ENV_KEYS:
        v = os.environ.get(k, "").strip()
        if len(v) >= 6:
            vals.append(v)
    for v in extra_secrets or []:
        s = (v or "").strip()
        if len(s) >= 6:
            vals.append(s)
    return list(dict.fromkeys(vals))


def _scrub_obj(obj: Any, secrets_list: list[str]) -> Any:
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE_HEADER_KEYS:
                cleaned[str(k)] = "[REDACTED]"
            else:
                cleaned[str(k)] = _scrub_obj(v, secrets_list)
        return cleaned
    if isinstance(obj, list):
        return [_scrub_obj(item, secrets_list) for item in obj]
    if isinstance(obj, str):
        text = obj
        for sec in secrets_list:
            if sec in text:
                text = text.replace(sec, "[REDACTED]")
        return text
    return obj


class CassetteRecorder:
    """Writes secret-scrubbed tool/LLM responses and input vault snapshots to traces/cassettes/<run_id>.jsonl."""

    def __init__(self, traces_dir: Path, *, run_id: str, extra_secrets: list[str] | None = None) -> None:
        self.cassettes_dir = traces_dir / "cassettes"
        self.cassettes_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.cassette_path = self.cassettes_dir / f"{run_id}.jsonl"
        self._secrets = _collect_secrets(extra_secrets)
        self._seq = 0
        self._lock = threading.Lock()

    def _write_record(self, record: dict[str, Any]) -> None:
        scrubbed = _scrub_obj(record, self._secrets)
        with self.cassette_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(scrubbed, ensure_ascii=False) + "\n")

    def record_vault_snapshot(self, vault_dir: Path, files: list[Path]) -> str:
        """Snapshot the exact initial input files so offline --reexecute works on ephemeral vaults."""
        snapshot: dict[str, dict[str, str]] = {}
        for path in files:
            if not path.is_file():
                continue
            rel = path.relative_to(vault_dir).as_posix()
            raw = path.read_bytes()
            try:
                text = raw.decode("utf-8")
                snapshot[rel] = {"encoding": "utf-8", "data": text}
            except UnicodeDecodeError:
                snapshot[rel] = {"encoding": "base64", "data": base64.b64encode(raw).decode("ascii")}

        resp_hash = _canonical_hash(snapshot)
        with self._lock:
            self._seq += 1
            self._write_record(
                {
                    "seq": self._seq,
                    "kind": "vault_snapshot",
                    "request_key": "vault",
                    "response_hash": resp_hash,
                    "payload": snapshot,
                }
            )
        return resp_hash

    def record_run_metadata(self, metadata: dict[str, Any]) -> str:
        """Persist non-secret run configuration needed for deterministic replay."""
        return self.record("run_metadata", "run", metadata)

    def record(self, kind: str, request_key: str, payload: dict[str, Any]) -> str:
        scrubbed_payload = _scrub_obj(payload, self._secrets)
        resp_hash = _canonical_hash(scrubbed_payload)
        with self._lock:
            self._seq += 1
            self._write_record(
                {
                    "seq": self._seq,
                    "kind": kind,
                    "request_key": request_key,
                    "response_hash": resp_hash,
                    "payload": scrubbed_payload,
                }
            )
        return resp_hash


def resolve_cassette_for_trace(trace_path: Path) -> Path:
    stem = trace_path.stem
    run_id = stem.split("-", 1)[1] if "-" in stem else stem
    return trace_path.parent / "cassettes" / f"{run_id}.jsonl"


class _ReplayKeenableClient:
    def __init__(self, player: "CassettePlayer") -> None:
        self._player = player

    def close(self) -> None:
        return None

    def fetch_markdown(self, url: str) -> PageResult:
        rec = self._player.pop("keenable_fetch", url)
        p = rec["payload"]
        return PageResult(
            url=str(p["url"]),
            title=str(p.get("title", "")),
            content=str(p.get("content", "")),
            tier=str(p.get("tier", "cassette")),
            ok=bool(p.get("ok", True)),
            status=int(p.get("status", 200)),
            error=str(p.get("error", "")),
            cached=bool(p.get("cached", False)),
        )

    def search_sources(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        query_clean = " ".join(query.split())[:300]
        rec = self._player.pop("keenable_search", f"{max_results}:{query_clean}")
        items = rec["payload"].get("results", [])
        return [
            SearchResult(
                title=str(r.get("title", "")),
                url=str(r.get("url", "")),
                snippet=str(r.get("snippet", "")),
                tier=str(r.get("tier", "cassette")),
            )
            for r in items
        ]


class _ReplayScholarlyClient:
    def __init__(self, player: "CassettePlayer") -> None:
        self._player = player

    def close(self) -> None:
        return None

    def search_all(self, query: str, *, max_results: int = 3) -> list[SearchResult]:
        rec = self._player.pop("scholarly_search", f"{max_results}:{query}")
        items = rec["payload"].get("results", [])
        return [
            SearchResult(
                title=str(r.get("title", "")),
                url=str(r.get("url", "")),
                snippet=str(r.get("snippet", "")),
                tier=str(r.get("tier", "cassette")),
            )
            for r in items
        ]


class _ReplayWaybackClient:
    def __init__(self, player: "CassettePlayer") -> None:
        self._player = player
        self.enabled = True

    def close(self) -> None:
        return None

    def lookup(self, target_url: str) -> Any:
        from claimwatch.tools.wayback import WaybackSnapshot

        rec = self._player.pop("wayback_lookup", target_url)
        p = rec["payload"]
        if not p.get("found"):
            return None
        return WaybackSnapshot(
            original_url=str(p.get("original_url", target_url)),
            snapshot_url=str(p["snapshot_url"]),
            timestamp=str(p.get("timestamp", "")),
            status=str(p.get("status", "200")),
            cached=True,
        )


class _ReplayLLMClient(LLMClient):
    def __init__(self, player: "CassettePlayer") -> None:
        self._player = player
        self.degraded = MockLLMClient()
        self._last_degraded = False

    def close(self) -> None:
        return None

    @property
    def is_degraded_or_exhausted(self) -> bool:
        return self._last_degraded

    def verify_claim(self, claim: str, page_markdown: str, *, url: str = "") -> LLMVerdict:
        key = compute_prompt_hash(f"{url}\n{claim}", page_markdown[:6000])
        rec = self._player.pop("llm_verify", key)
        p = rec["payload"]
        verdict = LLMVerdict(
            supports=bool(p["supports"]),
            confidence=float(p["confidence"]),
            reason=str(p["reason"]),
            summary=str(p.get("summary", "")),
            model_used=str(p.get("model_used", "cassette")),
            tier=str(p.get("tier", "cassette")),
            cached=bool(p.get("cached", False)),
            prompt_tokens=int(p.get("prompt_tokens", 0) or 0),
            output_tokens=int(p.get("output_tokens", 0) or 0),
            thoughts_tokens=int(p.get("thoughts_tokens", 0) or 0),
            cost_usd=float(p.get("cost_usd", 0.0) or 0.0),
            unpriced_model=bool(p.get("unpriced_model", False)),
            pricing_notice=str(p.get("pricing_notice", "")),
            attempts=int(p.get("attempts", 0) or 0),
            degraded=bool(p.get("degraded", False)),
            raw_response=str(p.get("raw_response", "")),
            quote=str(p.get("quote", "")),
        )
        self._last_degraded = bool(verdict.degraded)
        return verdict


class CassettePlayer:
    """Loads recorded tool/LLM responses and input vault snapshots for offline replay."""

    def __init__(self, cassette_path: Path) -> None:
        if not cassette_path.is_file():
            raise FileNotFoundError(f"Cassette file not found: {cassette_path}")
        self.cassette_path = cassette_path
        self.vault_snapshot: dict[str, dict[str, str]] | None = None
        self.run_metadata: dict[str, Any] = {}
        self._queues: dict[tuple[str, str], deque[dict[str, Any]]] = defaultdict(deque)
        self.records: list[dict[str, Any]] = []

        for raw in cassette_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            rec = json.loads(line)
            self.records.append(rec)
            if rec.get("kind") == "vault_snapshot":
                self.vault_snapshot = dict(rec.get("payload") or {})
            elif rec.get("kind") == "run_metadata":
                self.run_metadata = dict(rec.get("payload") or {})
            else:
                self._queues[(str(rec["kind"]), str(rec["request_key"]))].append(rec)

    @classmethod
    def from_trace(cls, trace_path: Path) -> "CassettePlayer":
        return cls(resolve_cassette_for_trace(trace_path))

    @property
    def has_vault_snapshot(self) -> bool:
        return self.vault_snapshot is not None

    def materialize_vault(self, target_dir: Path) -> Path:
        if self.vault_snapshot is None:
            raise ReplayMismatchError("Cassette contains no vault_snapshot; pass --vault <path>")
        target_dir.mkdir(parents=True, exist_ok=True)
        for rel, info in self.vault_snapshot.items():
            dest = (target_dir / rel).resolve()
            root_resolved = target_dir.resolve()
            if dest != root_resolved and root_resolved not in dest.parents:
                raise ReplayMismatchError(f"Refusing unsafe path in cassette snapshot: {rel}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            enc = info.get("encoding", "utf-8")
            data = info.get("data", "")
            if enc == "base64":
                dest.write_bytes(base64.b64decode(data))
            else:
                dest.write_bytes(data.encode("utf-8"))
        return target_dir

    def pop(self, kind: str, request_key: str) -> dict[str, Any]:
        q = self._queues.get((kind, request_key))
        if not q:
            raise ReplayMismatchError(
                f"No remaining recorded response for kind={kind!r}, key={request_key[:80]!r}"
            )
        return q.popleft()

    def keenable(self) -> _ReplayKeenableClient:
        return _ReplayKeenableClient(self)

    def scholarly(self) -> _ReplayScholarlyClient:
        return _ReplayScholarlyClient(self)

    def wayback(self) -> _ReplayWaybackClient:
        return _ReplayWaybackClient(self)

    def llm(self) -> _ReplayLLMClient:
        return _ReplayLLMClient(self)


def serialize_search_results(results: list[SearchResult]) -> dict[str, Any]:
    return {"results": [asdict(r) for r in results]}


def serialize_page_result(page: PageResult) -> dict[str, Any]:
    return asdict(page)


def serialize_verdict(verdict: LLMVerdict) -> dict[str, Any]:
    return verdict.to_dict()
