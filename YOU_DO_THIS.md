# YOU DO THIS

Only your tasks live here. Do one check-in block (10 minutes or less), then go study.
Commands are for Windows PowerShell. Replace `YOUR-USERNAME` and `you@example.com`.
Code freeze: **Mon 30 Nov, 18:00 UTC = 11:30 PM IST**.

---

## BLOCKING (Check-in A, about 10 min)
Deadline for 1 to 3: **Sat 28 Nov, 14:30 UTC = 8:00 PM IST**

### 1. Register
The Trap Pack and submission form go to registered builders, and the brief says to register before building.
1. Fill in https://tally.so/r/zEjvlg. Every team member does this separately.
2. Join https://discord.gg/NG7Drqm2PT.
3. Find the Trap Pack and submission form (Discord or email) and keep the links.

**It worked if:** the form shows a confirmation and you can see the Discord channels.

### 2. Check Python and Git
1. Open PowerShell and run:
   ```powershell
   python --version
   git --version
   git config --global user.name "Kamran Faroze"
   git config --global user.email "you@example.com"
   ```
2. If Python is below 3.11, or either tool is missing, install it.

**It worked if:** Python shows 3.11 or higher and Git shows a version.

### 3. Create the repo and start the build
1. At github.com/new, create a **public** repo named `claimwatch` with the **MIT license** ticked.
2. Run:
   ```powershell
   git clone https://github.com/YOUR-USERNAME/claimwatch.git
   cd claimwatch
   mkdir docs
   git remote -v
   ```
3. Put `agentware-brief.md` (sent to you) in `docs\`.
4. Put `YOU_DO_THIS.md`, `ANTIGRAVITY_PROMPT.md` and `LICENSE` in the `claimwatch` folder. Replace GitHub's `LICENSE`.
5. Open the folder in Antigravity. Choose Planning mode (Orchestrator or Opus 5.5) and check View Usage.
6. Copy the prompt, paste it into the Antigravity chat and send:
   ```powershell
   Get-Content ANTIGRAVITY_PROMPT.md -Raw | Set-Clipboard
   ```
   Already sent the older prompt? Replace the file, then send: `Re-read ANTIGRAVITY_PROMPT.md, including the additions from the brief, and update PLAN.md.`
7. When `PLAN.md` looks right, switch to Sonnet 5.5.

**It worked if:** `git remote -v` shows `origin`, and Antigravity writes `PLAN.md`.

---

## BEFORE FREEZE

### 4. Add your Gemini key (Check-in B)
Deadline: **Sun 29 Nov, 06:30 UTC = 12:00 PM IST**
1. At aistudio.google.com, click **Get API key** and copy it.
2. Once `.env.example` exists in the repo, run:
   ```powershell
   if (!(Test-Path .env)) { Copy-Item .env.example .env }
   notepad .env
   ```
3. Set `GEMINI_API_KEY=` to your key and save.
4. Run:
   ```powershell
   git check-ignore .env
   ```

**It worked if:** the last command prints `.env`. Never paste a key into a chat or any other file.

### 5. Add the official Trap Pack (Check-in B)
Deadline: **Sun 29 Nov, 06:30 UTC = 12:00 PM IST**
1. Download the official files from Discord or email.
2. Copy them, unedited, into `tests\trap_pack\`.
3. Run:
   ```powershell
   Get-ChildItem tests\trap_pack -Recurse
   ```

**It worked if:** every official file is listed.

### 6. Secret scan, then first push (Check-in C)
Deadline: **Sun 29 Nov, 15:30 UTC = 9:00 PM IST**
A committed secret disqualifies you.
1. Run:
   ```powershell
   git status
   git log --all --oneline -- .env
   git grep -nIE '(AIza|AQ\.|keen_|(^|[^A-Za-z])sk-)[A-Za-z0-9_-]{16,}' $(git rev-list --all)
   ```
2. `git log` and `git grep` must both print nothing. If either prints something, **do not push**. Ask the agent to check it.
3. Push:
   ```powershell
   git push -u origin HEAD
   ```

**It worked if:** your commits appear on GitHub.

### 7. Live run and fresh-clone test (Check-in D, only after M6)
Deadline: **Mon 30 Nov, 08:30 UTC = 2:00 PM IST**
The agent will confirm these commands after M6.
1. In `claimwatch`, run (this installs the project's packages into `.venv`):
   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -e .
   .venv\Scripts\claimwatch run --vault sample_vault
   ```
2. Ask the agent to commit the live trace, then repeat task 6.
3. Time this from start to finish:
   ```powershell
   cd ..
   git clone https://github.com/YOUR-USERNAME/claimwatch.git claimwatch-fresh
   cd claimwatch-fresh
   python -m venv .venv
   .venv\Scripts\python -m pip install -e .
   .venv\Scripts\claimwatch demo
   ```

**It worked if:** `traces\` has a non-mock trace showing Gemini and Keenable, and step 3 takes under 15 minutes.

### 8. Record the demo, 3 minutes max (Check-in E)
Deadline: **Mon 30 Nov, 12:30 UTC = 6:00 PM IST**
Record in the `claimwatch` folder, with live keys. Never show `.env`. The agent will confirm the shot list after M5.

| Time | Show | Command |
|---|---|---|
| 0:00-0:15 | README title and one-line pitch | none |
| 0:15-2:15 | One full run, trigger to report. **Hands off the keyboard and do not cut.** | `.venv\Scripts\claimwatch demo` |
| 2:15-2:35 | Kill switch: start a run, then press `q` mid-run | `.venv\Scripts\claimwatch run --vault sample_vault` |
| 2:35-2:48 | Trap Pack results | `.venv\Scripts\claimwatch trap-test` |
| 2:48-3:00 | Audit timeline | `.venv\Scripts\claimwatch replay traces\FILE.jsonl` |

1. Record with Snipping Tool's video mode.
2. Upload to YouTube as **Unlisted** and copy the link.

**It worked if:** the video is 3:00 or less and plays in a private window without signing in.

### 9. Submit, then re-check (Check-in F)
Submit by: **Mon 30 Nov, 15:30 UTC = 9:00 PM IST**
Re-check by: **Mon 30 Nov, 17:00 UTC = 10:30 PM IST**
One person submits for the team. You can resubmit before freeze; the latest one is judged.
1. Paste the submission form's questions to the agent. It will fill every field here, ready to paste.
2. Paste the answers (all team members, track **Research & Study**, repo link, video link) and submit.
3. Re-check both links in a private window.

**It worked if:** you get a confirmation and both links open without signing in.

---

## OPTIONAL

### 10. Keenable key (Check-in B)
Deadline: **Sun 29 Nov, 06:30 UTC = 12:00 PM IST**
1. At app.keenable.ai, open **API keys** and create one.
2. Add `KEENABLE_API_KEY=keen_...` to `.env`.
3. If you have not used the code `AGENTWARE`, enter it under Promo code on the Billing page.

**It worked if:** `git check-ignore .env` still prints `.env`.

### 11. Opt-ins (with task 9)
Deadline: **Mon 30 Nov, 15:30 UTC = 9:00 PM IST**
1. Leave Treg, Cyberwave and Graphify unticked unless the project actually uses them. The current plan uses none. They do not change your main score.

**It worked if:** the submitted form matches what the project uses.

### 12. Near Miss write-up (after your exam)
Deadline: **Mon 7 Dec, 18:00 UTC = 11:30 PM IST**
1. Ask the agent for a draft from `DECISIONS.md` and the traces.
2. Edit it, post it under your name (X, LinkedIn, Dev.to or a blog) and tag **Hackathon Raptors**.

**It worked if:** the post is public and tagged. Your Maths-III exam is Wed 2 Dec, so do this after it.
