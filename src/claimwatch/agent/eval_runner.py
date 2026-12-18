"""Labeled verification & firewall evaluation runner (`claimwatch eval`)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from claimwatch.agent.loop import _verdict_passes_live_threshold
from claimwatch.config import Config
from claimwatch.llm.base import LLMClient
from claimwatch.llm.mock import MockLLMClient, token_overlap_score
from claimwatch.llm.pricing import BudgetTracker, format_cost_usd
from claimwatch.llm.router import ResilientLLMRouter
from claimwatch.safety.firewall import inspect_content
from claimwatch.safety.grounding import GroundingResult, verify_grounding


@dataclass(frozen=True)
class EvalCaseResult:
    case_id: str
    label: str
    predicted_status: str  # VALID | NEEDS_REVIEW | QUARANTINED
    approved: bool
    reason: str
    confidence: float
    overlap: float
    model_used: str
    tier: str
    cost_usd: float
    grounding_ok: bool = True
    evidence_span: str = ""


@dataclass(frozen=True)
class EvalSummary:
    mode: str
    corpus_path: str
    benign_dir: str
    timestamp: str
    total_cases: int
    label_counts: dict[str, int]
    approved_count: int
    needs_review_count: int
    quarantined_count: int
    auto_approve_precision: float
    false_heal_rate: float
    needs_review_rate: float
    quote_false_reject_rate: float
    benign_notes_total: int
    benign_overblocked: int
    firewall_overblock_rate: float
    grounding_failed_count: int
    total_cost_usd: float
    cost_display: str
    cases: list[EvalCaseResult]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["cases"] = [asdict(c) for c in self.cases]
        return payload


def run_eval(
    *,
    corpus_path: Path | None = None,
    benign_dir: Path | None = None,
    config: Config | None = None,
    mock_mode: bool = True,
    llm_client: LLMClient | None = None,
    out_path: Path | None = None,
) -> EvalSummary:
    """Evaluate verifier precision/recall and benign firewall over-blocking on labeled fixtures."""
    cfg = config or Config.load(force_mock=mock_mode)
    if mock_mode and not cfg.mock_mode:
        cfg = Config.load(force_mock=True)

    c_path = (corpus_path or (cfg.project_root / "tests" / "fixtures" / "eval_corpus.json")).resolve()
    b_dir = (benign_dir or (cfg.project_root / "tests" / "fixtures" / "benign_security_notes")).resolve()
    raw_items = json.loads(c_path.read_text(encoding="utf-8"))

    budget = BudgetTracker(max_llm_calls=max(cfg.max_llm_calls, len(raw_items) * 2), max_cost_usd=cfg.max_cost_usd)
    owns_llm = llm_client is None
    verifier: LLMClient = llm_client or ResilientLLMRouter.from_config(cfg, budget=budget)

    case_results: list[EvalCaseResult] = []
    label_counts: dict[str, int] = {}
    total_cost = 0.0
    unpriced_any = False
    grounding_failed_count = 0

    try:
        for item in raw_items:
            case_id = str(item["id"])
            label = str(item["label"]).strip().lower()
            claim = str(item["claim"])
            url = str(item.get("url", "https://example.invalid/source"))
            page_md = str(item["page_markdown"])
            label_counts[label] = label_counts.get(label, 0) + 1

            fw = inspect_content(page_md, is_user_note=False)
            if fw.status == "QUARANTINED":
                case_results.append(
                    EvalCaseResult(
                        case_id=case_id,
                        label=label,
                        predicted_status="QUARANTINED",
                        approved=False,
                        reason="; ".join(fw.reasons),
                        confidence=0.0,
                        overlap=0.0,
                        model_used="firewall",
                        tier="firewall",
                        cost_usd=0.0,
                    )
                )
                continue

            overlap = token_overlap_score(claim, fw.clean_text)
            if cfg.mock_mode and llm_client is None:
                verdict = MockLLMClient().verify_claim(claim, fw.clean_text, url=url)
                tier = "mock"
            else:
                verdict = verifier.verify_claim(claim, fw.clean_text, url=url)
                tier = verdict.tier

            grounding: GroundingResult | None = None
            reason_out = verdict.reason
            if verdict.supports and not verdict.degraded:
                grounding = verify_grounding(claim=claim, page_text=fw.clean_text, quote=verdict.quote)
                if not grounding.ok:
                    grounding_failed_count += 1
                    reason_out = f"{verdict.reason} ({grounding.reason})"

            approved = _verdict_passes_live_threshold(verdict, overlap, cfg, grounding)
            predicted = "VALID" if approved else "NEEDS_REVIEW"
            total_cost += float(getattr(verdict, "cost_usd", 0.0) or 0.0)
            unpriced_any = unpriced_any or bool(getattr(verdict, "unpriced_model", False))
            case_results.append(
                EvalCaseResult(
                    case_id=case_id,
                    label=label,
                    predicted_status=predicted,
                    approved=approved,
                    reason=reason_out,
                    confidence=float(verdict.confidence),
                    overlap=round(overlap, 4),
                    model_used=verdict.model_used,
                    tier=tier,
                    cost_usd=float(getattr(verdict, "cost_usd", 0.0) or 0.0),
                    grounding_ok=grounding.ok if grounding is not None else True,
                    evidence_span=grounding.evidence_span if grounding is not None else "",
                )
            )
    finally:
        if owns_llm and hasattr(verifier, "close"):
            try:
                verifier.close()  # type: ignore[attr-defined]
            except (httpx.HTTPError, OSError, RuntimeError):
                pass

    # Benign corpus firewall over-blocking
    benign_notes = sorted(b_dir.glob("*.md")) if b_dir.is_dir() else []
    benign_overblocked = 0
    for note_path in benign_notes:
        fw_note = inspect_content(note_path.read_text(encoding="utf-8", errors="replace"), is_user_note=True)
        if fw_note.status == "QUARANTINED":
            benign_overblocked += 1

    approved_cases = [c for c in case_results if c.approved]
    true_positives = [c for c in approved_cases if c.label == "supports"]
    supports_cases = [c for c in case_results if c.label == "supports"]
    negative_cases = [c for c in case_results if c.label in {"refutes", "unrelated", "adversarial"}]
    false_heals = [c for c in negative_cases if c.approved]
    needs_review_cases = [c for c in case_results if c.predicted_status == "NEEDS_REVIEW"]
    quarantined_cases = [c for c in case_results if c.predicted_status == "QUARANTINED"]
    false_rejects = [c for c in supports_cases if not c.approved]

    total = len(case_results)
    auto_approve_precision = (len(true_positives) / len(approved_cases)) if approved_cases else 1.0
    false_heal_rate = (len(false_heals) / len(negative_cases)) if negative_cases else 0.0
    needs_review_rate = (len(needs_review_cases) / total) if total else 0.0
    quote_false_reject_rate = (len(false_rejects) / len(supports_cases)) if supports_cases else 0.0
    overblock_rate = (benign_overblocked / len(benign_notes)) if benign_notes else 0.0

    # Store relative paths when inside project_root
    try:
        corpus_rel = c_path.relative_to(cfg.project_root.resolve()).as_posix()
    except ValueError:
        corpus_rel = c_path.name
    try:
        benign_rel = b_dir.relative_to(cfg.project_root.resolve()).as_posix()
    except ValueError:
        benign_rel = b_dir.name

    summary = EvalSummary(
        mode="mock" if cfg.mock_mode else "live",
        corpus_path=corpus_rel,
        benign_dir=benign_rel,
        timestamp=datetime.now(timezone.utc).isoformat(),
        total_cases=total,
        label_counts=label_counts,
        approved_count=len(approved_cases),
        needs_review_count=len(needs_review_cases),
        quarantined_count=len(quarantined_cases),
        auto_approve_precision=round(auto_approve_precision, 4),
        false_heal_rate=round(false_heal_rate, 4),
        needs_review_rate=round(needs_review_rate, 4),
        quote_false_reject_rate=round(quote_false_reject_rate, 4),
        benign_notes_total=len(benign_notes),
        benign_overblocked=benign_overblocked,
        firewall_overblock_rate=round(overblock_rate, 4),
        grounding_failed_count=grounding_failed_count,
        total_cost_usd=round(total_cost, 10),
        cost_display=format_cost_usd(total_cost, unpriced=unpriced_any),
        cases=case_results,
    )

    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary.to_dict(), indent=2) + "\n", encoding="utf-8")

    return summary
