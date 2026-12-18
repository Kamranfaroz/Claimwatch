---
name: Bug report
about: Report an unexpected bug, false heal, or safety error (use mock/scrubbed output only)
title: "[Bug]: "
labels: bug
---

## Summary
A short description of what happened vs what you expected.

## Steps to Reproduce
1. Version / commit (`git rev-parse --short HEAD` or `pyproject.toml` version):
2. Command run (e.g. `claimwatch run --vault sample_vault --mock --quiet`):
3. Minimal synthetic Markdown snippet (use `.invalid` URLs, never paste real API keys):

## Error Output / Logs
- `CW-XXXX` code (if shown):
- Output from `traces/crash-*.log` (confirm all keys and query strings are scrubbed):

## Environment
- OS: (e.g., Windows 11 / Ubuntu 24.04)
- Python version: (e.g., 3.12.x)
