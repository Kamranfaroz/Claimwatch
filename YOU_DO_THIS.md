# YOU DO THIS

Only your tasks live here. Do one check-in block (10 minutes or less), then go study.
Commands are for Windows PowerShell. Replace `YOUR-USERNAME` only if needed (`Kamranfaroz`).
Code freeze: **Mon 30 Nov, 18:00 UTC = 11:30 PM IST**.

---

## BLOCKING (Check-in A, remaining ~3 min)
Deadline: **Sat 28 Nov, 14:30 UTC = 8:00 PM IST**

### 1. Join Discord and save event links
You already registered on Tally and Python 3.13 + Git are configured.
1. Join https://discord.gg/NG7Drqm2PT if you haven't already.
2. Save the Trap Pack link and submission form link from Discord or email.

**It worked if:** you can see the Hackathon Raptors Discord channels and have both links saved.

---

## BEFORE FREEZE

### 2. Add your Gemini key (Check-in B)
Deadline: **Sun 29 Nov, 06:30 UTC = 12:00 PM IST**
1. At https://aistudio.google.com, click **Get API key** and copy it.
2. `.env.example` is now in the repo. Run:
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

### 3. Add the official Trap Pack (Check-in B)
Deadline: **Sun 29 Nov, 06:30 UTC = 12:00 PM IST**
1. Download the official files from Discord or email.
2. Copy them, unedited, into `tests\trap_pack\`.
3. Run:
   ```powershell
   Get-ChildItem tests\trap_pack -Recurse
   ```

**It worked if:** every official file is listed.

### 4. Secret scan, then first push (Check-in C)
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

### 5. Live run and fresh-clone test (Check-in D, only after M6)
Deadline: **Mon 30 Nov, 08:30 UTC = 2:00 PM IST**
The agent will confirm these commands after M6.
1. In `Claimwatch`, run:
   ```powershell
   .venv\Scripts\claimwatch run --vault sample_vault
   ```
2. Ask the agent to commit the live trace, then repeat task 4.
3. Time this from start to finish:
   ```powershell
   cd ..
   git clone https://github.com/Kamranfaroz/Claimwatch.git claimwatch-fresh
   cd claimwatch-fresh
   python -m venv .venv
   .venv\Scripts\python -m pip install -e .
   .venv\Scripts\claimwatch demo
   ```

**It worked if:** `traces\` has a non-mock trace showing Gemini and Keenable, and step 3 takes under 15 minutes.

### 6. Record the demo, 3 minutes max (Check-in E)
Deadline: **Mon 30 Nov, 12:30 UTC = 6:00 PM IST**
Record in the `Claimwatch` folder, with live keys. Never show `.env`. The agent will confirm the shot list after M5.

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

### 7. Submit, then re-check (Check-in F)
Submit by: **Mon 30 Nov, 15:30 UTC = 9:00 PM IST**
Re-check by: **Mon 30 Nov, 17:00 UTC = 10:30 PM IST**
One person submits for the team. You can resubmit before freeze; the latest one is judged.
1. Paste the submission form's questions to the agent. It will fill every field here, ready to paste.
2. Paste the answers (all team members, track **Research & Study**, repo link, video link) and submit.
3. Re-check both links in a private window.

**It worked if:** you get a confirmation and both links open without signing in.

---

## OPTIONAL

### 8. Keenable key (Check-in B)
Deadline: **Sun 29 Nov, 06:30 UTC = 12:00 PM IST**
1. At https://app.keenable.ai, open **API keys** and create one.
2. Add `KEENABLE_API_KEY=keen_...` to `.env`.
3. If you have not used the code `AGENTWARE`, enter it under Promo code on the Billing page.

**It worked if:** `git check-ignore .env` still prints `.env`.

### 9. Opt-ins (with task 7)
Deadline: **Mon 30 Nov, 15:30 UTC = 9:00 PM IST**
1. Leave Treg, Cyberwave and Graphify unticked unless the project actually uses them. The current plan uses none. They do not change your main score.

**It worked if:** the submitted form matches what the project uses.

### 10. Near Miss write-up (after your exam)
Deadline: **Mon 7 Dec, 18:00 UTC = 11:30 PM IST**
1. Ask the agent for a draft from `DECISIONS.md` and the traces.
2. Edit it, post it under your name (X, LinkedIn, Dev.to or a blog) and tag **Hackathon Raptors**.

**It worked if:** the post is public and tagged. Your Maths-III exam is Wed 2 Dec, so do this after it.
