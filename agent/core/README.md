# `agent/core/`

Three small modules with one thing in common: **when they are wrong, nothing raises.**
[ADR 0002](../../docs/adr/0002-generated-vs-handbuilt.md) reserved them for the
founder to write by hand. The founder overrode that on 2026-12-23, so they need a
careful human review instead. [ADR 0007](../../docs/adr/0007-live-sessions-media-and-credits.md)
lists what to look for.

| Module | What it does | How it fails silently |
|---|---|---|
| `creds.py` | Keeps this machine's token, encrypted with Windows DPAPI | A token stored somewhere readable still works perfectly |
| `lease.py` | Holds a claimed job, renews it, hands it back | An unreleased lease makes an idle GPU look busy. A lease believed too long has two machines doing one job |
| `meter.py` | Keeps a local record of finished work, as evidence in a dispute | A missing record looks the same as no work. The orchestrator decides what is owed, not this file |

Two rules from elsewhere in the repo apply here:

- **A customer token must never reach a provider machine.** It stops at the gateway.
- **`agent/requirements.txt` is a security boundary.** No database driver, ever.
