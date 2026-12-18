# Contributing to ClaimWatch

Thanks for helping keep ClaimWatch simple, safe, and easy to run offline.

## Local Setup

```bash
git clone https://github.com/Kamranfaroz/Claimwatch.git
cd Claimwatch
python -m venv .venv
# Windows: .venv\Scripts\python -m pip install -e ".[dev]"
# macOS/Linux: .venv/bin/pip install -e ".[dev]"
pre-commit install
```

## Checks Before Opening a PR

Run the offline checks locally (`$0.00`, no API keys needed):

```bash
ruff check src tests
pyright
pytest -q -m "not live" --cov=claimwatch --cov-fail-under=82
claimwatch demo --mock --quiet
claimwatch trap-test --mock
claimwatch eval --mock
```

## Ground Rules

- **Never commit secrets or local scratch outputs:** Keep `.env`, `.cache/`, `traces/cassettes/`, `traces/redteam-*.jsonl`, and personal paths out of git commits.
- **No direct vault writes by the agent:** Anything under `agent/`, `tools/`, or `llm/` must stay isolated to `workdir/` and `agent/heal-*` branches. Human vault edits belong strictly in `src/claimwatch/apply.py` (enforced by AST tests).
- **Keep docs concise & repo-relative:** Update [CHANGELOG.md](CHANGELOG.md) under `## [Unreleased]` following Keep a Changelog sections (`Added`, `Changed`, `Fixed`), and update [THREAT_MODEL.md](THREAT_MODEL.md) or [SAFETY.md](SAFETY.md) if changing a trust boundary or firewall rule.
- **External ideas & licenses:** Check licenses before borrowing any code; prefer reimplementing small patterns yourself and crediting the project clearly.
