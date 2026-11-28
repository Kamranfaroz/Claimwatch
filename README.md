# ClaimWatch

Autonomous Research & Study agent that watches a Markdown research vault, verifies every `(claim, url)` citation, finds and verifies replacements for dead or drifted links on an isolated review branch, quarantines prompt injections, and writes `VERIFICATION_REPORT.md` without touching the original vault.

*(Full documentation will be completed in M6. Quick check: `python -m venv .venv`, `.venv\Scripts\python -m pip install -e .`, `.venv\Scripts\claimwatch run --mock --vault sample_vault`.)*
