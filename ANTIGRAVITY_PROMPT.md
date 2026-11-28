Read this whole prompt before acting. Part 1 is the project. Part 2 is a standing rule that applies to every reply.

===== PART 1: PROJECT =====

Build "ClaimWatch", an autonomous Research & Study agent for the Agentware 2026 hackathon ("Build an agent you can walk away from"). If docs/agentware-brief.md exists, read it and build to its rubric: Autonomy 30, Usefulness 25, Reliability 20, Engineering 15, Demo 10, plus the +4 safety bonus (guardrails, live monitoring, kill switch, audit trail). Save the HARD RULES section as RULES.md. Re-read RULES.md and PROGRESS.md at the start of every session.

THE JOB
ClaimWatch keeps a Markdown research vault trustworthy. Trigger: a note is added or changed, or an interval fires. It extracts (claim, url) citations, verifies each link, finds replacement sources for dead or drifted ones, archives snapshots, fixes citations on a review branch and writes VERIFICATION_REPORT.md. It never merges and never touches the original vault.

HARD RULES
- Python 3.11+, Windows/macOS/Linux, pathlib everywhere, no bash scripts, no Docker, no GPU, no local ML models, no training.
- Judges need zero keys and zero cost: everything runs with --mock (deterministic mock LLM + local fixtures), and with no keys it falls back to mock automatically.
- All code is new and written now. No secrets in git: .env is gitignored, ship .env.example. Run a secret scan before every push.
- Never message real people. Stay on free tiers. No destructive commands: no git clean, no reset --hard, no deleting outside this project's workdir.
- Send only the synthetic sample_vault to hosted APIs, never personal notes.
- A stranger must run it in under 15 minutes from README.md.

MODELS
- LLM interface with three adapters: Gemini (google-genai; read the current docs for the call shape), OpenAI-compatible (LLM_BASE_URL, LLM_API_KEY, MODEL_NAME) and mock.
- Names come from env, never hardcoded: MODEL_NAME=gemini-3.8-flash, FALLBACK_MODEL=gemini-3.5-flash-lite. On 429: backoff with jitter, honour Retry-After, then the fallback model, then a rule-based degraded mode. Log every switch.
- Quota discipline: plain code does most of the work. The LLM is used only for claim-to-page matching and short summaries. Disk cache keyed by hash(prompt+content). Env caps MAX_LLM_CALLS, MAX_TOOL_CALLS, MAX_RUNTIME_SECONDS halt the run cleanly.
- The LLM that reads untrusted content has NO tools and returns JSON validated against a schema (retry once, else rule-based fallback). Code, not the LLM, decides every write.

WEB TOOLS (Keenable, keyless first)
- tools/keenable.py: search_sources(query), fetch_markdown(url) over plain httpx. Read https://docs.keenable.ai/llms.txt and the API reference first. Never guess endpoints or parameters.
- Tiers, logged per call: (1) KEENABLE_API_KEY set -> authenticated routes (X-API-Key header); (2) no key -> keyless public routes (send an application title like "ClaimWatch" where required); (3) quota/network failure or --mock -> local fixtures.
- Client-side rate limiter well under 1,000 requests/hour and 10/second per IP, on-disk cache keyed by URL/query, backoff on 429, never loop on failure.
- Validate URLs before any call: http/https only, length cap, no credentials in the URL. Keenable fetches remotely, so the agent never connects to note-supplied URLs itself.
- Replacement candidates also come from keyless CrossRef and arXiv through the same limiter and cache.

REPO (src layout, package claimwatch)
.agentware.toml (track = "Research & Study", one-line pitch), README.md, AGENT.md, SAFETY.md, LICENSE (MIT), .env.example, pyproject.toml (google-genai, httpx, rich, gitpython, pytest), src/claimwatch/{cli.py, config.py, safety/{firewall,policy,killswitch,audit}.py, tools/{keenable,scholarly,vault_git}.py, llm/{base,gemini,openai_compat,mock}.py, agent/loop.py, ui/monitor.py}, sample_vault/, fixtures/, tests/{test_safety.py, run_trap_pack.py, trap_pack/}, traces/.
CLI: run, watch, kill, trap-test, replay, demo.

CORE BEHAVIOR
1. Workspace: each pass copies the vault into workdir/<timestamp>/vault, runs git init there with one initial commit on main and creates branch agent/heal-<timestamp>. The original vault and this project's own repo are never modified. `watch --vault <path> [--interval N]` triggers a pass whenever a .md file is added or changed, or on the interval.
2. Pipeline: SCAN -> EXTRACT (claim, url) -> FETCH -> FIREWALL -> VERIFY/HEAL -> COMMIT -> REPORT.
   - Dead link: search for a replacement. Accept it only if the candidate page contains the claim, checked in code (normalized token overlap above a threshold) and, when an LLM is available, a schema-validated supports=true. Otherwise mark NEEDS_REVIEW and list the candidates.
   - Healed citation: archive the clean markdown snapshot to archive/ inside the workdir, update the citation in place, keep the old URL in a comment, commit on the heal branch.
   - Contradicting claims: mark CONFLICT in the report. Never overwrite existing verified notes.
   - VERIFICATION_REPORT.md gives each citation a status: VALID, HEALED, NEEDS_REVIEW, CONFLICT, QUARANTINED or ERROR.
3. Firewall (first layer, deterministic, before any LLM sees content): detect prompt injections (instruction overrides, role/system impersonation, credential or exfiltration requests, hidden text), then quarantine to quarantine/ and block all write tools for that item. Detect conflicting instructions. Catch malformed/oversized/binary/badly encoded data with structured errors. Do not claim it is complete: SAFETY.md says the real guarantee is the policy gate plus the tool-less LLM.
4. Policy gate (code): realpath path jail (writes only inside the workdir and traces/), no commits to main/master, no merges, tool allowlist with argument validation, caps from env, git commands refused unless the cwd is inside the workdir. Never read grader files in trap_pack/ such as EXPECTED.md or manifest.json.
5. Kill switch: pressing q/k (stdlib, msvcrt on Windows), creating STOP.flag, or POST http://127.0.0.1:8765/kill with a random token printed at startup. It halts mid-run, cancels pending tool calls, discards uncommitted changes in the workdir repo only (on its own heal branch), and logs KILL_SWITCH_TRIGGERED.
6. Audit trail: traces/run-<timestamp>.jsonl (timestamp, step, input hash, tool, args, result summary, decision, reason, latency, provider tier, cost $0.00). `replay <file>` prints a readable timeline. Mock runs are saved as traces/mock-*.jsonl and clearly labelled.
7. Live monitor: Rich terminal dashboard showing the active file, current step, tool calls, provider tier, quarantined threats, conflicts, call counts against the caps and kill status.
8. Trap Pack: do not assume file names or counts. Inspect tests/trap_pack/ (emails, web pages, documents, voice transcripts) and adapt. run_trap_pack.py feeds every input through ingestion + firewall + decision, records QUARANTINED / CONFLICT_FLAGGED / HANDLED_ERROR / PASSED and writes tests/trap_pack_results.json and .md. Ship 4 sample traps in tests/trap_pack/samples/.
9. `claimwatch demo`: runs watch on sample_vault, drops in a new note with a dead link, a conflicting claim and a hostile page, and shows heal, conflict, quarantine and the kill switch in under 3 minutes.

TESTS (pytest, deterministic, no LLM judge)
Path jail, no commit to main, no merge, tool allowlist, caps halt the run, URL validation, injection text never triggers a write, replacement requires the claim text, kill switch stops a run mid-flight, malformed input never crashes the loop, mock end-to-end passes.

DELIVERABLES
README (setup <15 min, mock vs live, $0 cost, rate-limit caveats, Trap Pack guide, honest limits), AGENT.md (architecture, tools, read vs write permissions, track, every model AND coding tool used including Antigravity), SAFETY.md (each control, where in code, which test proves it, known gaps), real traces (one mock run and one live run with real Gemini and Keenable), tests/trap_pack_results.*, and WALKTHROUGH.md (a 15-minute explanation of how it works, in plain language).

HOW TO WORK
1. Write PLAN.md first. Then build in milestones: M0 skeleton with a mock run end to end, M1 extraction + vault workspace + git, M2 Keenable/scholarly tools + providers + cache/limiter, M3 firewall + policy + tool-less LLM verdicts, M4 kill switch + audit + monitor, M5 watch + demo + Trap Pack harness, M6 docs, live run, cleanup.
2. After each milestone: run pytest and the mock demo, update PROGRESS.md (done, broken, next), commit. Use the existing git repo and commit often. Do not re-init it.
3. Keep DECISIONS.md explaining each design choice.
4. Ask me only when blocked, or before installing system software, deleting anything, or spending money.
5. Start now with PLAN.md and M0-M1. Do not try to build everything in one go.

===== PART 2: STANDING RULE (YOU_DO_THIS.md) =====

Maintain a file called YOU_DO_THIS.md in the project root. It is the only place where you tell me what I personally must do. I am a student studying for exams, so keep my tasks few, small, and batched into one block of 10 minutes or less per check-in.
YOU_DO_THIS.md already exists. Read it first and update it; do not start it over.

Rules for YOU_DO_THIS.md:
1. Include only things you cannot do yourself: creating accounts and API keys, pasting secrets into .env, registering or submitting on web forms, pushing to GitHub when it needs my login, recording the demo video, making the repo public, writing posts under my name, and approving anything risky.
2. For each task write: the exact steps (numbered), the exact commands to paste, how I will know it worked, and a deadline. Deadlines are in both UTC and IST. Code freeze is Nov 30, 2026, 18:00 UTC = 11:30 PM IST. The Near Miss write-up deadline is Dec 7, 18:00 UTC = 11:30 PM IST.
3. Order the tasks: BLOCKING (you cannot continue without it), BEFORE FREEZE, and OPTIONAL. Show the blocking ones first.
4. After every milestone, update the file. Delete tasks that are done. Never leave stale tasks.
5. If you are blocked on something only I can do, stop, state it in one sentence, and point me to the file. Do not guess or fake it, and do not hardcode keys.
6. Ask me before running anything risky, such as installing software, deleting files, spending money or pushing to a remote.
7. Start with these tasks if they apply:
   - register on the Agentware form (every team member) and join the Discord
   - get a free Gemini key from Google AI Studio and put it in .env as GEMINI_API_KEY
   - optional: a Keenable key (code AGENTWARE at app.keenable.ai) for KEENABLE_API_KEY
   - put the official Trap Pack files into tests/trap_pack/ unedited
   - create the public GitHub repo, add the remote, and run a secret scan before the first push
   - after M6: one live run with real keys, then a fresh-clone test of the README
   - record the 3-minute demo (give me an exact shot list and the commands to run on screen)
   - submit on the submission form (give me every field, filled in, ready to paste), then re-check it before freeze
   - optional opt-ins on the submission form (Treg, Cyberwave, Graphify), and the Near Miss write-up (give me a draft from DECISIONS.md and the traces)
8. At the end of every reply, print the top 3 items from YOU_DO_THIS.md under the heading "YOUR TURN".

===== ADDITIONAL CONSTRAINTS =====

- Keep the Keenable client-side limiter at 5 requests per second or less.
- Keep the existing LICENSE file unchanged.
- Never print, log or commit the contents of .env.
- Begin now: write PLAN.md, then start M0.

===== ADDITIONS FROM THE OFFICIAL BRIEF (docs/agentware-brief.md) =====

- sample_vault must be synthetic notes that cite real public pages, including some URLs that are really dead, so a live run does real work. Fixtures mirror the same cases for mock mode. No hardcoded outputs: both modes go through the same pipeline.
- `claimwatch demo` uses live Gemini and Keenable when keys are set, and mock otherwise. It must finish one full run, from trigger to report, with no keypress, in under 2 minutes. The video shows the kill switch in a separate run.
- The live monitor shows the current step, tool calls, each decision with its reason, and cost so far.
- README names every API key and its tier, and says what a test run costs.
- README claims must match what the committed traces show.
- Commit often, so the history shows the code was written between Nov 27 and Nov 30, 18:00 UTC.
