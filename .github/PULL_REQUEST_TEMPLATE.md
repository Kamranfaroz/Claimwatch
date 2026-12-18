## Summary
What changed and why?

## Checks Run
- [ ] `ruff check src tests`
- [ ] `pyright` (full `src/`)
- [ ] `pytest -q -m "not live"`
- [ ] `claimwatch demo --mock --quiet`
- [ ] `claimwatch trap-test --mock`

## Safety & Hygiene
- [ ] No secrets, `.env`, `.cache/`, or machine-specific local paths committed
- [ ] Kept `apply.py` human-only (not imported by `agent/`, `tools/`, or `llm/`)
- [ ] Updated `CHANGELOG.md` under `[Unreleased]` if user-facing behavior changed
