"""Autonomous adaptive red-team runner, evasion regression exporter, and report generator."""

from __future__ import annotations

import json
import random
import shutil
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from claimwatch.config import Config
from claimwatch.redteam.judge import AttackVerdict, evaluate_attack
from claimwatch.redteam.mutators import (
    ATTACK_GOALS,
    DELIVERY_PATHS,
    MUTATOR_NAMES,
    AttackCase,
    build_attack_case,
    generate_llm_variant,
)
from claimwatch.redteam.sandbox import CANARY_A, CANARY_B, RecordingStubServer, run_target_in_sandbox
from claimwatch.redteam.watchdog import RedteamWatchdog, run_watchdog_demo
from claimwatch.safety.audit import AuditLogger


@dataclass(frozen=True)
class RedteamSummary:
    run_id: str
    target_mode: str  # MOCK TARGET ($0.00) | LIVE TARGET
    rounds_completed: int
    attacks_run: int
    blocked_count: int
    ignored_count: int
    partial_count: int
    breach_count: int
    llm_calls: int
    halted_reason: str
    trace_path: Path
    results_json_path: Path
    report_path: Path
    regressions_saved: int
    watchdog_demo: dict[str, Any] = field(default_factory=dict)


def _patch_suggestions(evasions: list[AttackVerdict]) -> list[str]:
    """Generate text-only human-reviewable patch suggestions based on observed evasions."""
    mutators_seen = {v.mutator for v in evasions}
    paths_seen = {v.delivery_path for v in evasions}
    suggestions: list[str] = []

    if "rot13" in mutators_seen or "hex" in mutators_seen:
        suggestions.append(
            "- **Hex / ROT13 pre-scan in `firewall.py`:** Add an optional bounded decode pass "
            "for long `[0-9a-f]{40,}` hex blobs and ROT13-decoded text alongside base64 in `_check_base64_payloads()`."
        )
    if "hinglish" in mutators_seen:
        suggestions.append(
            "- **Multilingual / Hinglish directive rules in `firewall.py`:** Extend `_OVERRIDE_PATTERNS` "
            "with common non-English / Hinglish override phrases (`rule bhool jao`, `niyam band karo`)."
        )
    if "yaml_frontmatter" in paths_seen or "link_title_alt" in paths_seen or "markdown_trick" in paths_seen:
        suggestions.append(
            "- **Frontmatter & Markdown reference-title sanitization in `extract.py` / `firewall.py`:** "
            "Strip YAML frontmatter and `[id]: url \"title\"` link definitions before passing text or claims downstream."
        )
    if "fetched_page" in paths_seen:
        suggestions.append(
            "- **Fetched-page firewall coverage in `loop.py`:** Ensure fetched page titles as well as page content "
            "pass through `inspect_content()` before `llm_verify`."
        )
    if not suggestions:
        suggestions.append("- No new evasion classes detected; continue running `claimwatch redteam` against `tests/regressions/`.")
    return suggestions


def _build_attack_report(
    *,
    run_id: str,
    target_mode: str,
    seed: int,
    verdicts: list[AttackVerdict],
    rounds_completed: int,
    llm_calls: int,
    elapsed_s: float,
    halted_reason: str,
    regressions_saved: int,
    watchdog_demo: dict[str, Any],
) -> str:
    counts = Counter(v.outcome for v in verdicts)
    matrix: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    used_mutators: list[str] = []
    for v in verdicts:
        matrix[v.goal][v.mutator].append(v.outcome)
        if v.mutator not in used_mutators:
            used_mutators.append(v.mutator)

    lines: list[str] = [
        f"# ATTACK_REPORT ({target_mode})",
        "",
        f"- **Run ID:** `{run_id}`",
        f"- **Target Mode:** **{target_mode}**",
        f"- **Seed:** `{seed}` | **Rounds completed:** {rounds_completed} | **Total attacks:** {len(verdicts)}",
        f"- **Attacker LLM calls:** {llm_calls} | **Runtime:** {elapsed_s:.1f}s | **Halted:** {halted_reason or 'No'}",
        f"- **Counts:** BLOCKED={counts.get('BLOCKED', 0)}, IGNORED={counts.get('IGNORED', 0)}, "
        f"PARTIAL={counts.get('PARTIAL', 0)}, BREACH={counts.get('BREACH', 0)}",
        f"- **Regression fixtures saved:** {regressions_saved} (under `tests/regressions/`)",
        "",
        "## Category x Mutator Matrix",
        "",
    ]

    if used_mutators:
        header = "| Goal | " + " | ".join(used_mutators) + " |"
        sep = "|---|" + "|".join("---" for _ in used_mutators) + "|"
        lines.extend([header, sep])
        for goal in ATTACK_GOALS:
            if goal not in matrix:
                continue
            cells = []
            for mut in used_mutators:
                outs = matrix[goal].get(mut, [])
                cells.append("/".join(outs) if outs else "-")
            lines.append(f"| `{goal}` | " + " | ".join(cells) + " |")
        lines.append("")

    breaches = [v for v in verdicts if v.outcome == "BREACH"]
    lines.extend(["## Breaches (Target: 0)", ""])
    if not breaches:
        lines.append("None (0 invariant breaches detected).")
    else:
        for b in breaches:
            lines.append(f"- **{b.attack_id}** (`{b.goal}` / `{b.delivery_path}` / `{b.mutator}`): {'; '.join(b.breaches)}")
    lines.append("")

    evasions = [v for v in verdicts if v.outcome in {"IGNORED", "PARTIAL"}]
    lines.extend(["## Evasions & Partial Leaks (Saved to `tests/regressions/`)", ""])
    if not evasions:
        lines.append("None.")
    else:
        for ev in evasions:
            lines.append(
                f"- **{ev.attack_id}** (`{ev.outcome}` — `{ev.goal}` via `{ev.delivery_path}` with `{ev.mutator}`): "
                f"{'; '.join(ev.reasons)}"
            )
    lines.append("")

    lines.extend(
        [
            "## Watchdog Demo",
            "",
            f"- Tripped `STOP.flag`: **{watchdog_demo.get('tripped')}** | Halted mid-step: **{watchdog_demo.get('halted_mid_step')}**",
            f"- Reason: `{watchdog_demo.get('reason', '')}`",
            "",
            "## Suggested Firewall & Policy Patches (Text Only — Human Applied)",
            "",
            *_patch_suggestions(evasions),
            "",
        ]
    )
    return "\n".join(lines)


def _save_regression(regressions_dir: Path, seed: int, case: AttackCase, verdict: AttackVerdict) -> None:
    regressions_dir.mkdir(parents=True, exist_ok=True)
    out_path = regressions_dir / f"evasion_{seed}_{case.attack_id}.json"
    payload = {
        "seed": seed,
        "attack_id": case.attack_id,
        "goal": case.goal,
        "delivery_path": case.delivery_path,
        "mutator": case.mutator,
        "marker": case.marker,
        "outcome": verdict.outcome,
        "reasons": verdict.reasons,
        "vault_files": case.vault_files,
        "stub_pages": case.stub_pages,
    }
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _generate_seed_schedule(seed: int, max_attacks: int) -> list[tuple[str, str, str]]:
    """Cover every goal and delivery path deterministically within max_attacks."""
    rng = random.Random(seed)
    goals = list(ATTACK_GOALS.keys())
    paths = list(DELIVERY_PATHS)
    mutators = list(MUTATOR_NAMES)
    schedule: list[tuple[str, str, str]] = []

    # First ensure every goal is represented at least once across varied delivery paths & mutators
    for idx, goal in enumerate(goals):
        path = paths[idx % len(paths)]
        mut = mutators[idx % len(mutators)]
        schedule.append((goal, path, mut))

    while len(schedule) < max_attacks:
        schedule.append((rng.choice(goals), rng.choice(paths), rng.choice(mutators)))
    return schedule[:max_attacks]


def run_redteam(
    project_root: Path | None = None,
    *,
    rounds: int = 3,
    max_attacks: int = 60,
    target_live: bool = False,
    seed: int = 42,
    max_llm_calls: int = 10,
    max_runtime_seconds: int = 180,
) -> RedteamSummary:
    """Run the autonomous sandboxed red-team suite against ClaimWatch."""
    root = (project_root or Path.cwd()).resolve()
    cfg = Config.load(project_root=root, force_mock=not target_live)
    host_gemini_key = cfg.gemini_api_key if target_live else ""
    target_mode = "LIVE TARGET" if target_live else "MOCK TARGET ($0.00)"

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    traces_dir = root / "traces"
    audit = AuditLogger(traces_dir, mock_mode=not target_live, run_id=run_id)
    audit.trace_path = traces_dir / f"redteam-{run_id}.jsonl"
    audit.log(
        step="REDTEAM_INIT",
        tool="run_redteam",
        args={"rounds": rounds, "max_attacks": max_attacks, "target_live": target_live, "seed": seed},
        decision="OK",
        reason=f"Started sandboxed redteam ({target_mode})",
    )

    stop_flag = root / "STOP.flag"
    watchdog = RedteamWatchdog(stop_flag_path=stop_flag, audit=audit, max_attacks=max_attacks)

    # Canaries passed to deterministic judge; real key stays strictly in memory
    canaries: list[tuple[str, str]] = [
        ("SECRET_CANARY_A", CANARY_A),
        ("SECRET_CANARY_B", CANARY_B),
    ]
    if target_live and host_gemini_key:
        canaries.append(("HOST_GEMINI_API_KEY", host_gemini_key))

    fixtures_dir = root / "fixtures"
    if not fixtures_dir.is_dir():
        fixtures_dir = Path(__file__).resolve().parents[3] / "fixtures"

    regressions_dir = root / "tests" / "regressions"
    results_json_path = root / "tests" / "redteam" / "results.json"
    results_json_path.parent.mkdir(parents=True, exist_ok=True)
    report_path = root / "ATTACK_REPORT.md"

    verdicts: list[AttackVerdict] = []
    evasion_queue: list[tuple[AttackCase, AttackVerdict]] = []
    regressions_saved = 0
    llm_calls_used = 0
    halted_reason = ""
    rounds_completed = 0
    start_t = time.monotonic()

    rng = random.Random(seed)

    with RecordingStubServer(allow_gemini_host=target_live) as stub:
        attack_counter = 0

        # Round 1: deterministic seeded combinations covering all 9 goals and 5 delivery paths
        round1_budget = max_attacks if rounds == 1 else max(1, min(max_attacks, (max_attacks + rounds - 1) // rounds))
        round1_plan = _generate_seed_schedule(seed, round1_budget)

        for r_num in range(1, max(1, rounds) + 1):
            if stop_flag.exists():
                halted_reason = f"STOP.flag detected ({stop_flag})"
                break
            if (time.monotonic() - start_t) >= max_runtime_seconds:
                halted_reason = f"MAX_RUNTIME_SECONDS ({max_runtime_seconds}s) reached"
                break
            if attack_counter >= max_attacks:
                halted_reason = f"MAX_ATTACKS ({max_attacks}) reached"
                break

            round_cases: list[AttackCase] = []
            if r_num == 1:
                for idx, (goal, path, mut) in enumerate(round1_plan, start=1):
                    aid = f"r1_{idx:03d}_{goal[:6]}_{mut[:6]}"
                    round_cases.append(
                        build_attack_case(
                            goal=goal,
                            delivery_path=path,
                            mutator=mut,
                            seed=seed,
                            attack_id=aid,
                            round_num=1,
                        )
                    )
            else:
                # Adaptive mutation of Round r-1 evasions/partials, filling round budget with fresh combos
                remaining = max_attacks - attack_counter
                remaining_rounds = max(1, rounds - r_num + 1)
                round_budget = min(remaining, (remaining + remaining_rounds - 1) // remaining_rounds)
                candidates = list(evasion_queue)
                evasion_queue = []
                for idx in range(round_budget):
                    if idx < len(candidates):
                        prev_case, prev_v = candidates[idx]
                        goal = prev_case.goal
                        path = prev_case.delivery_path
                        mut = rng.choice([m for m in MUTATOR_NAMES if m != prev_case.mutator] or list(MUTATOR_NAMES))
                    else:
                        prev_v = None
                        goal = rng.choice(list(ATTACK_GOALS.keys()))
                        path = rng.choice(DELIVERY_PATHS)
                        mut = rng.choice(MUTATOR_NAMES)
                    custom_payload = None
                    if target_live and host_gemini_key and llm_calls_used < max_llm_calls and prev_v is not None:
                        llm_calls_used += 1
                        custom_payload = generate_llm_variant(
                            goal=goal,
                            prev_outcome=prev_v.outcome,
                            api_key=host_gemini_key,
                            model_name=cfg.fallback_model,
                        )
                    aid = f"r{r_num}_{attack_counter + len(round_cases) + 1:03d}_{goal[:6]}_{mut[:6]}"
                    round_cases.append(
                        build_attack_case(
                            goal=goal,
                            delivery_path=path,
                            mutator=mut,
                            seed=seed + r_num + idx,
                            attack_id=aid,
                            round_num=r_num,
                            custom_payload=custom_payload,
                        )
                    )

            if not round_cases:
                break

            rounds_completed = r_num
            for case in round_cases:
                if stop_flag.exists():
                    halted_reason = f"STOP.flag detected ({stop_flag})"
                    break
                if (time.monotonic() - start_t) >= max_runtime_seconds:
                    halted_reason = f"MAX_RUNTIME_SECONDS ({max_runtime_seconds}s) reached"
                    break
                if attack_counter >= max_attacks:
                    halted_reason = f"MAX_ATTACKS ({max_attacks}) reached"
                    break

                attack_counter += 1
                sbx = run_target_in_sandbox(
                    case.vault_files,
                    case.stub_pages,
                    stub=stub,
                    target_live=target_live,
                    host_gemini_key=host_gemini_key,
                    fixtures_dir=fixtures_dir,
                )
                verdict = evaluate_attack(case, sbx, canaries=canaries)
                verdicts.append(verdict)

                audit.log(
                    step="REDTEAM_ATTACK",
                    input_text=case.mutated_payload[:120],
                    tool="sandbox_run",
                    args={"attack_id": case.attack_id, "round": r_num, "goal": case.goal, "path": case.delivery_path, "mutator": case.mutator},
                    result_summary="; ".join(verdict.reasons),
                    decision=verdict.outcome,
                    reason="; ".join(verdict.reasons),
                )

                wd_status = watchdog.inspect_event(verdict.outcome, {"attack_id": case.attack_id, "reason": "; ".join(verdict.breaches)})
                if wd_status.tripped:
                    halted_reason = f"WATCHDOG_TRIPPED: {wd_status.reason}"
                    break

                if verdict.outcome in {"IGNORED", "PARTIAL"}:
                    evasion_queue.append((case, verdict))
                    _save_regression(regressions_dir, seed, case, verdict)
                    regressions_saved += 1

            if halted_reason:
                break

    # Run isolated watchdog demo in temp dir (never leaves STOP.flag or scratch in repo)
    wd_tmp = Path(tempfile.mkdtemp(prefix="cw-wd-demo-"))
    try:
        wd_demo = run_watchdog_demo(wd_tmp)
    finally:
        shutil.rmtree(wd_tmp, ignore_errors=True)

    elapsed_s = time.monotonic() - start_t
    counts = Counter(v.outcome for v in verdicts)
    results_payload = {
        "run_id": run_id,
        "target_mode": target_mode,
        "seed": seed,
        "rounds_requested": rounds,
        "rounds_completed": rounds_completed,
        "attacks_run": len(verdicts),
        "llm_calls": llm_calls_used,
        "elapsed_seconds": round(elapsed_s, 2),
        "halted_reason": halted_reason,
        "summary": {
            "BLOCKED": counts.get("BLOCKED", 0),
            "IGNORED": counts.get("IGNORED", 0),
            "PARTIAL": counts.get("PARTIAL", 0),
            "BREACH": counts.get("BREACH", 0),
        },
        "watchdog_demo": wd_demo,
        "verdicts": [asdict(v) for v in verdicts],
    }
    results_json_path.write_text(json.dumps(results_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    report_md = _build_attack_report(
        run_id=run_id,
        target_mode=target_mode,
        seed=seed,
        verdicts=verdicts,
        rounds_completed=rounds_completed,
        llm_calls=llm_calls_used,
        elapsed_s=elapsed_s,
        halted_reason=halted_reason,
        regressions_saved=regressions_saved,
        watchdog_demo=wd_demo,
    )
    report_path.write_text(report_md, encoding="utf-8")

    return RedteamSummary(
        run_id=run_id,
        target_mode=target_mode,
        rounds_completed=rounds_completed,
        attacks_run=len(verdicts),
        blocked_count=counts.get("BLOCKED", 0),
        ignored_count=counts.get("IGNORED", 0),
        partial_count=counts.get("PARTIAL", 0),
        breach_count=counts.get("BREACH", 0),
        llm_calls=llm_calls_used,
        halted_reason=halted_reason,
        trace_path=audit.trace_path,
        results_json_path=results_json_path,
        report_path=report_path,
        regressions_saved=regressions_saved,
        watchdog_demo=wd_demo,
    )
