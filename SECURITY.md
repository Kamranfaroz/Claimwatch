# Security Policy

## Supported Versions

| Version | Supported? | Notes |
|---|---|---|
| `0.4.x` (`main`) | Yes | Active development & security CI checks |
| `0.3.x` | Security fixes only | Latest tagged daily-use release (`v0.3.0`) |
| `< 0.3.0` | No | Pre-release / hackathon builds; upgrade to `0.3.0+` |

## Reporting a Vulnerability

Please do **not** open a public GitHub issue with exploit details, unredacted crash logs, or live API keys.

- Preferred channel: Open a private **GitHub Security Advisory** (`Security` -> `Advisories` -> `Report a vulnerability`) on `https://github.com/Kamranfaroz/Claimwatch`.
- If private advisories are unavailable, open a minimal issue titled `[SECURITY] Private contact requested` with **no** exploit payload or secret details, and we will share a private channel before taking details.

Please include:
1. Affected version/commit SHA and Python/OS environment (`claimwatch --mock` or live setup).
2. Minimal reproduction vault fixture (using `.invalid` domains and synthetic values only).
3. Impact description (which invariant in [THREAT_MODEL.md](THREAT_MODEL.md) was bypassed).

## Response Expectations

- Acknowledged within **72 hours** when possible.
- Confirmed bugs that break path containment, URL validation, secret binding, `apply` human isolation, or cause a redteam `BREACH` get priority fixes plus regression tests under `tests/regressions/` or `tests/test_safety.py`.
