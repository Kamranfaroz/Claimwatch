# YOU DO THIS

Only your tasks live here. Do one check-in block (10 minutes or less), then go study.
Commands are for Windows PowerShell. Replace `YOUR-USERNAME` only if needed (`Kamranfaroz`).
Code freeze: **Mon 30 Nov, 18:00 UTC = 11:30 PM IST**.

---

## BEFORE FREEZE

### 1. Secret scan, then first push (Check-in C)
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

### 2. Live run and fresh-clone test (Check-in D, ready now)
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

**It worked if:** `traces\` has a non-mock `live-*.jsonl` trace showing Gemini and Keenable, and step 3 takes under 15 minutes.

### 3. Record the demo, 3 minutes max (Check-in E, shot list confirmed)
Deadline: **Mon 30 Nov, 12:30 UTC = 6:00 PM IST**
Record in the `Claimwatch` folder, with live keys. Never show `.env`.

| Time | Show | Command |
|---|---|---|
| 0:00-0:15 | README title and one-line pitch | none |
| 0:15-2:15 | One full 2-cycle watch + drop-in demo, trigger to report. **Hands off the keyboard and do not cut.** | `.venv\Scripts\claimwatch demo` |
| 2:15-2:35 | Kill switch: start a run, then press `q` mid-run | `.venv\Scripts\claimwatch run --vault sample_vault` |
| 2:35-2:48 | Trap Pack results (24 inputs) | `.venv\Scripts\claimwatch trap-test` |
| 2:48-3:00 | Audit timeline | `.venv\Scripts\claimwatch replay traces\FILE.jsonl` |

1. Record with Snipping Tool's video mode.
2. Upload to YouTube as **Unlisted** and copy the link.

**It worked if:** the video is 3:00 or less and plays in a private window without signing in.

### 4. Submit, then re-check (Check-in F)
Submit by: **Mon 30 Nov, 15:30 UTC = 9:00 PM IST**
Re-check by: **Mon 30 Nov, 17:00 UTC = 10:30 PM IST**
Submission form: https://tally.so/r/WJzRbk
One person submits for the team. You can resubmit before freeze; the latest one is judged.
1. Paste the submission form's questions to the agent. It will fill every field here, ready to paste.
2. Paste the answers (all team members, track **Research & Study**, repo link, video link) and submit.
3. Re-check both links in a private window.

**It worked if:** you get a confirmation and both links open without signing in.

---

## OPTIONAL

### 5. Opt-ins (with task 4)
Deadline: **Mon 30 Nov, 15:30 UTC = 9:00 PM IST**
1. Leave Treg, Cyberwave and Graphify unticked unless the project actually uses them. The current plan uses none. They do not change your main score.

**It worked if:** the submitted form matches what the project uses.

### 6. Near Miss write-up (after your exam)
Deadline: **Mon 7 Dec, 18:00 UTC = 11:30 PM IST**
1. Ask the agent for a draft from `DECISIONS.md` and the traces.
2. Edit it, post it under your name (X, LinkedIn, Dev.to or a blog) and tag **Hackathon Raptors**.

**It worked if:** the post is public and tagged. Your Maths-III exam is Wed 2 Dec, so do this after it.
