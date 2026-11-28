# RULES.md — HARD RULES (re-read at the start of every session)

Source: ANTIGRAVITY_PROMPT.md (HARD RULES + additional constraints + brief additions).

- Python 3.11+, Windows/macOS/Linux, `pathlib` everywhere, no bash scripts, no Docker, no GPU, no local ML models, no training.
- Judges need zero keys and zero cost: everything runs with `--mock` (deterministic mock LLM + local fixtures), and with no keys it falls back to mock automatically.
- All code is new and written now (inside Nov 27 18:00 UTC – Nov 30 18:00 UTC). No secrets in git: `.env` is gitignored, ship `.env.example`. Run a secret scan before every push.
- Never message real people. Stay on free tiers. No destructive commands: no `git clean`, no `reset --hard`, no deleting outside this project's workdir.
- Send only the synthetic `sample_vault` to hosted APIs, never personal notes.
- A stranger must run it in under 15 minutes from README.md.
- Keenable client-side limiter: 5 requests/second or less (and well under 1,000/hour keyless).
- Keep the existing LICENSE file unchanged.
- Never print, log or commit the contents of `.env`.
- Model names come from env, never hardcoded in logic.
- The LLM that reads untrusted content has NO tools and returns schema-validated JSON. Code, not the LLM, decides every write.
- Never read Trap Pack grader files (e.g. `EXPECTED.md`, `manifest.json`).
- Never merge, never commit to `main`/`master` in a workdir vault, never touch the original vault or this project's repo from the agent.
- No hardcoded outputs: mock and live go through the same pipeline. README claims must match committed traces.
- Ask the user before installing system software, deleting anything, spending money, committing to git, or pushing to a remote. Never run `git commit` without explicit user approval; always summarize what changed and ask what to do first.
- Keep PROGRESS.md, DECISIONS.md and YOU_DO_THIS.md current after every milestone.
