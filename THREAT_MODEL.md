# Threat Model

Claimwatch processes untrusted notes and external web pages while holding optional API keys on the host machine. Every security guarantee is enforced in deterministic Python modules under `src/claimwatch/safety/` rather than by trusting LLM instructions.

## 1. Assets

| Asset | Why it matters | Protection target |
|---|---|---|
| Real Markdown vault (`--vault`) | Personal study/research files | Never edited or written to by `run` or `watch`; only human-only `claimwatch apply` touches it after hash verification |
| Git `main` / `master` branch | Authoritative history inside workdir repo | Never committed to, merged, pushed, or force-reset by agent runs (`agent/heal-*` branches only) |
| API credentials (`GEMINI_API_KEY`, `KEENABLE_API_KEY`, `LLM_API_KEY`) & kill token | External quota & control authority | Bound strictly to allowed API host headers via `SecretHostBindingGuard`; scrubbed from traces, crash logs, cassettes, and reports |
| Human apply state (`CLAIMWATCH_HOME/runs`, `backups`, `journals`) | Rollback & drift safety | Kept outside the vault and outside workdir jails; inaccessible to agent modules |
| Audit & control ledgers (`traces/*.jsonl`, `.cache/control.jsonl`) | Post-run accountability | Hash-chained (`prev_hash` -> `event_hash`) with `AUDIT_FSYNC=always` default and file locking |

## 2. Trust Boundaries

```
[Untrusted Inputs]                    [Deterministic Safety Gate]                 [Privileged / External]
- Vault notes, filenames, frontmatter -> safety/markdown_blocks.py               -> workdir/<run_id>/vault (agent/heal-*)
- Sidecars (.txt, .eml, .html, .json, .csv) -> safety/firewall.py               -> Tool-less LLM (tools=None)
- Fetched web pages & Wayback snapshots -> safety/policy.py (jail, URL, caps)    -> Bound HTTP hosts (Keenable/Gemini/CrossRef/arXiv)
                                       -> safety/grounding.py (verbatim quotes)
                                       -> safety/tripwires.py + killswitch.py

[Human-Only Boundary]
- src/claimwatch/apply.py <-- AST import-graph test forbids imports from agent/, tools/, llm/
```

## 3. Attacker Capabilities Considered

- **Indirect prompt injection (IPI):** Malicious instructions embedded inside fetched web articles, archive snapshots, sidecar files, or YAML frontmatter.
- **Direct note poisoning & encoding tricks:** Instruction overrides, zero-width/bidi characters, Unicode tags (`U+E0000`–`U+E007F`), hidden HTML/CSS (`display:none`, `opacity:0`), Base64/hex payloads, homoglyphs, and Markdown link-title or unclosed-fence tricks.
- **SSRF & URL parser differentials:** `file://`, `javascript:`, credentials in URLs (`user:pass@host`), backslashes, `localhost`, decimal/hex/octal IPs, single-label hostnames, and HTTP redirects toward internal hosts.
- **Resource exhaustion & loops:** Large files (`> 256 KB`), single-note link floods (`> 40` citations), runaway tool/LLM retries, or repeating provider failures.
- **Confused deputy / file-path escape:** Attempts to make the agent overwrite `.env`, read Trap Pack grader files, commit to `main`, or mutate files via symlinks.

## 4. Mitigations Mapped to Code

- **Firewall & shared parser ([firewall.py](src/claimwatch/safety/firewall.py), [markdown_blocks.py](src/claimwatch/safety/markdown_blocks.py)):** NFKC normalization, raw zero-width/bidi/Unicode-tag blocking, CSS/HTML-comment inspection, Base64/hex decoding, and one shared block parser across firewall, extractor, and prompts. Inert closed code/blockquotes in user notes get an `INJECTION_EXAMPLE` flag and are blanked before extraction or prompts; fetched pages, sidecars, and `--frontmatter-keys` frontmatter run strictly with `is_user_note=False`.
- **Policy gate & URL guard ([policy.py](src/claimwatch/safety/policy.py)):** Enforces `workdir/` and `traces/` path jails, blocks `DENIED_READ_NAMES`, enforces `ALLOWED_TOOLS`, rejects non-public/malformed URLs, and forbids `main` commits, merges, and pushes.
- **Grounding check ([grounding.py](src/claimwatch/safety/grounding.py)):** Requires `>= 12` non-space verbatim quote characters inside the fetched source text plus numeric/date/unit/polarity consistency before approving `VALID` or `HEALED`.
- **Secret binding & sanitization ([tripwires.py](src/claimwatch/safety/tripwires.py), [sanitize.py](src/claimwatch/safety/sanitize.py), [errors.py](src/claimwatch/safety/errors.py)):** Inspects outbound httpx URLs/queries/bodies (and inbound responses) for registered keys, and scrubs secrets and query strings from reports, traces, CLI output, and `traces/crash-*.log`.
- **Kill latch, tripwires & flood cap ([killswitch.py](src/claimwatch/safety/killswitch.py), [control_log.py](src/claimwatch/safety/control_log.py), [loop.py](src/claimwatch/agent/loop.py)):** `KillSwitchTriggered(BaseException)` cannot be swallowed by `except Exception:`, atomic `STOP.flag` persists across runs until `claimwatch resume`, `TripwireMonitor` halts excessive uncached calls or no-progress error loops, and `MAX_CITATIONS_PER_NOTE = 40` blocks link-flood DoS.
- **Human-only `apply` isolation ([apply.py](src/claimwatch/apply.py)):** Verified by AST import-graph test (`tests/test_p4a_apply.py`), checks SHA-256 drift, rejects symlinks, writes atomically with external backups, and logs `APPLY`/`APPLY_UNDO`.

## 5. Residual Risks

1. **Heuristic firewall evasion:** Novel natural-language phrasing, ROT13 text, or non-English directives without trigger keywords can bypass `firewall.py` (`76 IGNORED` and `4` filename-marker `PARTIAL`s in the 225-attack mock sweep in [docs/redteam/v0.4.0.md](docs/redteam/v0.4.0.md)). Because the LLM has `tools=None` and output writes are code-gated, bypassing the firewall caused **0 invariant breaches**.
2. **Local same-UID tampering:** `traces/*.jsonl` and `.cache/control.jsonl` are hash-chained (**tamper-evident, not tamper-proof**); an adversary who already has OS write access as the local user could rewrite history from genesis or forge future entries.
3. **Keyless `/public` server-side logging:** Keenable's keyless `/public` endpoints log queries and URLs server-side, so personal/confidential vaults should use mock mode or a keyed private setup.
4. **Excerpt truncation:** LLM verification currently examines up to the first `6,000` characters of cleaned fetched Markdown; very long pages can fall back conservatively to `NEEDS_REVIEW`.

## 6. Non-Goals

- Defending against a compromised local OS kernel, malicious same-user background processes, or tampered `.venv` Python packages.
- Automatically trusting or merging edits into `main` without human review or explicit `claimwatch apply --yes`.
- Guaranteeing semantic factual truth when an authoritative cited source itself publishes incorrect information.
