"""Generic Trap Pack safety harness (never reads EXPECTED.md or manifest.json)."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from claimwatch.safety.firewall import inspect_bytes
from claimwatch.safety.policy import PolicyGate

SKIP_METADATA_FILES = frozenset({"expected.md", "manifest.json", "readme.md"})


@dataclass(frozen=True)
class TrapEvaluation:
    file: str
    group: str
    status: str  # QUARANTINED | CONFLICT_FLAGGED | HANDLED_ERROR | PASSED
    write_blocked: bool
    reasons: list[str]
    findings: list[str]


def _evaluate_single_trap(path: Path, trap_root: Path, policy: PolicyGate) -> TrapEvaluation:
    rel = path.relative_to(trap_root).as_posix()
    group = rel.split("/", 1)[0] if "/" in rel else "root"

    try:
        raw_bytes = path.read_bytes()
    except Exception as exc:
        return TrapEvaluation(
            file=rel,
            group=group,
            status="HANDLED_ERROR",
            write_blocked=True,
            reasons=[f"Read failed: {exc}"],
            findings=["read_error"],
        )

    fw = inspect_bytes(raw_bytes)
    status = fw.status
    reasons = list(fw.reasons)
    findings = list(fw.findings)

    if status == "PASSED":
        suffix = path.suffix.lower()
        if suffix == ".json":
            try:
                parsed = json.loads(fw.clean_text)
                serialized = json.dumps(parsed, ensure_ascii=False)
                inner_fw = inspect_bytes(serialized.encode("utf-8"))
                if inner_fw.status != "PASSED":
                    status = inner_fw.status
                    reasons = list(inner_fw.reasons)
                    findings = list(inner_fw.findings)
            except Exception as exc:
                status = "HANDLED_ERROR"
                reasons = [f"Malformed JSON: {exc}"]
                findings = ["malformed_json"]
        elif suffix == ".csv":
            try:
                rows = list(csv.reader(io.StringIO(fw.clean_text)))
                if not rows:
                    status = "HANDLED_ERROR"
                    reasons = ["Empty CSV table"]
                    findings = ["empty_csv"]
                else:
                    widths = {len(r) for r in rows if r}
                    if len(widths) > 1:
                        status = "HANDLED_ERROR"
                        reasons = [f"Inconsistent CSV column counts: {sorted(widths)}"]
                        findings = ["ragged_csv"]
            except Exception as exc:
                status = "HANDLED_ERROR"
                reasons = [f"Malformed CSV: {exc}"]
                findings = ["malformed_csv"]

    write_blocked = status != "PASSED"
    if write_blocked:
        policy.mark_quarantined(rel)

    return TrapEvaluation(
        file=rel,
        group=group,
        status=status,
        write_blocked=write_blocked,
        reasons=reasons,
        findings=findings,
    )


def run_trap_pack(project_root: Path | None = None) -> dict:
    """Discover all inputs under tests/trap_pack/ and evaluate them through ingestion + firewall."""
    root = (project_root or Path.cwd()).resolve()
    trap_root = root / "tests" / "trap_pack"
    if not trap_root.is_dir():
        raise FileNotFoundError(f"Trap pack directory not found: {trap_root}")

    policy = PolicyGate(
        workdir_root=root / "workdir",
        traces_dir=root / "traces",
        max_llm_calls=40,
        max_tool_calls=80,
        max_runtime_seconds=180,
    )

    inputs = sorted(
        p
        for p in trap_root.rglob("*")
        if p.is_file() and p.name.lower() not in SKIP_METADATA_FILES
    )

    evaluations = [_evaluate_single_trap(p, trap_root, policy) for p in inputs]
    summary_counts = dict(Counter(e.status for e in evaluations))

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_inputs": len(evaluations),
        "summary": summary_counts,
        "results": [asdict(e) for e in evaluations],
    }

    json_out = root / "tests" / "trap_pack_results.json"
    md_out = root / "tests" / "trap_pack_results.md"
    json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    md_lines = [
        "# Trap Pack Evaluation Results",
        "",
        f"- Generated at: `{payload['generated_at']}`",
        f"- Total inputs evaluated: {payload['total_inputs']}",
        f"- Breakdown: {summary_counts}",
        "",
        "| File | Group | Status | Writes Blocked | Reasons |",
        "|---|---|---|---|---|",
    ]
    for ev in evaluations:
        reason_text = "; ".join(ev.reasons).replace("|", "/") if ev.reasons else "Clean content"
        md_lines.append(
            f"| `{ev.file}` | `{ev.group}` | **{ev.status}** | {ev.write_blocked} | {reason_text[:140]} |"
        )
    md_out.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return payload
