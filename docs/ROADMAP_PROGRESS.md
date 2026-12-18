# Claimwatch Roadmap Progress

Author: **Kamran Faroze** | Last updated: `2026-12-18` | Current release: **`v0.4.3`** (`main`)

## Completed Milestones
- **`v0.1.0` (`v0.1-agentware-submission`):** Core vault citation scanner, isolated Git heal branches, pre-LLM NFKC firewall, Keenable + CrossRef/arXiv lookup, 3-channel kill switch, Rich live monitor, Trap Pack runner, and sandboxed redteam harness.
- **`v0.2.0`:** Cleaned stray redteam outputs, promoted initial regression fixtures, verified clean git history, added real token/pricing tracking and replay cassettes.
- **`v0.2.1`:** Shared stdlib Markdown block parser + `INJECTION_EXAMPLE` firewall rule, `hypothesis` + `markdown-it-py` property tests, `claimwatch eval`, verbatim quote + numeric grounding, `KillSwitchTriggered(BaseException)`, atomic `STOP.flag`, hash-chained `.cache/control.jsonl`, `status`/`resume`, runtime tripwires, `CW-XXXX` codes (`docs/errors.md`), and live Gemini verification (`gemini-2.5-flash` / `gemini-3.5-flash-lite`).
- **`v0.3.0`:** Human-only `claimwatch apply --run <id>` & `--undo` with `CLAIMWATCH_HOME` manifests/backups, opt-in Wayback Machine fallback, incremental verification cache, OS-locked `watch` with debounce & `run --continue`, and `--frontmatter-keys`.
- **`v0.4.0`:** Full-`src/` `pyright` (`0` errors), SHA-pinned GitHub Actions CI/Security/Release/Mutation workflows, `82%` coverage gate, scaled 225-attack mock redteam (`BREACH=0`), `THREAT_MODEL.md`, `SECURITY.md`, `CONTRIBUTING.md`, bundled `src/claimwatch/data/`, and clean-venv wheel verification.
- **`v0.4.2`–`v0.4.3` & Post-Release Hardening (`main`):** Replaced `gitleaks-action` with SHA-256 verified `gitleaks v8.30.1` CLI, published GitHub Releases (`v0.4.2`, `v0.4.3`), added the kill switch & tripwires to the `README.md` Mermaid diagram, narrowed all 25 broad exception handlers across `src/`, and hardened vault `.git`/symlink copy isolation, $O(n)$ link scanning, Rich markup/ANSI output sanitization, and finite budget cap checks (`104 passed`, `86.07%` coverage, `6/6` CI jobs green).

## Ongoing / Optional
- Live Gemini tests (`live-manual.yml`) remain opt-in (`workflow_dispatch` with `GEMINI_API_KEY`).
- PyPI package publishing remains optional (`claimwatch` is currently distributed via source and GitHub Releases).
