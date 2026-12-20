---
name: verify
description: Verify stone16/whatsapp-read-skill end-to-end against isolated synthetic SQLite fixtures without touching real WhatsApp databases, Keychain, credentials, or the network. Use for /verify, pre-PR verification, or after changing wa_read.py, SKILL.md, or tests.
---

# Verify `whatsapp-read-skill`

Drives the real read-only CLI (`skills/whatsapp-read/scripts/wa_read.py`) and the repository test suite (`tests/test_wa_read.py`) against disposable synthetic `ChatStorage.sqlite` containers inside an isolated temporary `HOME` and `XDG_*` environment.

## Safety and Isolation Rules

- Never read, copy, or probe real local WhatsApp/WeChat databases, `~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/`, Keychain, credentials, account configs, or user home app data.
- Never invoke the real WhatsApp Desktop app, network calls, message sending, or external deployments.
- Every verification subprocess runs with a fresh temporary `HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, and synthetic `WHATSAPP_CONTAINER_DIR`.
- Even the default-path missing-DB check runs with `WHATSAPP_CONTAINER_DIR` unset inside the isolated empty `HOME`, proving the CLI never falls back to real user files.

## Launch

`wa_read.py` is a short-lived Python 3.9+ standard-library CLI with no daemon, server, or build step. Each verification run creates a fresh temporary workspace containing:

- A synthetic `ChatStorage.sqlite` matching the WhatsApp Desktop tables (`ZWACHATSESSION`, `ZWAMESSAGE`, `ZWAGROUPMEMBER`, `ZWAMEDIAITEM`)
- A synthetic `Message/` directory with a downloaded sample attachment
- A separate WAL-mode container for live write-then-readback verification
- Dedicated containers for unsafe media paths, missing DB, and broken schema checks

No background processes are started. Concurrent runs are isolated in separate temporary directories.

## Doctor

Run the read-only preflight before driving features whenever the environment is unknown or something looks off:

```sh
/bin/bash .agents/skills/verify/scripts/verify.sh --doctor
```

Doctor checks:
- Python version is 3.9+ and `sqlite3` is available.
- `skills/whatsapp-read/scripts/wa_read.py` exists.
- Static AST scan confirms `wa_read.py` imports no network or subprocess modules (`urllib`, `http`, `socket`, `ssl`, `requests`, `subprocess`, etc.).
- A disposable temporary directory can be created and written for isolated fixtures.

Doctor exits `0` when ready or `3` on environment failure.

## Drive

Run the full verification suite (all 6 synthetic CLI feature groups + the repository `unittest` suite):

```sh
/bin/bash .agents/skills/verify/scripts/verify.sh
```

Run a single mapped feature or subset:

```sh
/bin/bash .agents/skills/verify/scripts/verify.sh --list-features
/bin/bash .agents/skills/verify/scripts/verify.sh --feature chats
/bin/bash .agents/skills/verify/scripts/verify.sh --feature recent-wal,media-safety
```

Write proof artifacts to a known directory:

```sh
/bin/bash .agents/skills/verify/scripts/verify.sh --evidence-dir /tmp/wa-verify-proof
```

### Exit Code Contract

| Code | Meaning |
| --- | --- |
| `0` | Pass: `executed > 0`, `failed == 0`, `env_errors == 0`. |
| `1` | Fail: one or more behavioral assertions or unit tests failed. |
| `2` | Invalid / No-op: `0` checks executed, all checks skipped, inner `unit-tests` discovered 0 tests or skipped all tests, or invalid/unknown feature/argument. Never fake-green. |
| `3` | Environment error: missing `python3`, Python < 3.9, missing/unsafe CLI script, or unexpected runtime I/O error. |

Expected CLI error codes are verified explicitly inside `error-paths` and distinguished from environment exceptions:
- CLI exit `2`: invalid arguments (`--limit 0`, `--hours nan`, invalid `--since`, empty search query), empty `WHATSAPP_CONTAINER_DIR`, unresolved or ambiguous `--chat` selector.
- CLI exit `1`: missing `ChatStorage.sqlite` (both explicit container and unset env under isolated `HOME`), broken/missing SQLite schema.
- Any Python `Traceback` in stderr or non-empty stdout on a failing CLI call fails verification.

## Evidence

Every run writes two artifacts into `--evidence-dir` (or `/tmp/wa-read-verify-evidence-<run-id>-<rand>` printed in stdout JSON as `evidence_dir`):

- `summary.json`: run ID, overall status, exit code, `executed`/`passed`/`failed`/`skipped`/`env_errors` counts, and per-feature results.
- `transcript.log`: executed CLI commands, container override status, exit codes, and truncated stdout/stderr.

Proof standards enforced by the harness:
- Exercises the real CLI entrypoint `skills/whatsapp-read/scripts/wa_read.py` as a subprocess, not only unit tests.
- Verifies both `--json` schema (`count`, `freshness`, payload key, preserved newlines) and plain-text single-line record folding.
- Verifies non-empty positive results and expected failure paths.
- Verifies WAL write-then-readback (committed write visible immediately; uncommitted write hidden; `wal_mtime` populated).
- Verifies `ChatStorage.sqlite` SHA-256 is unchanged before and after CLI reads (SQLite `mode=ro` and `PRAGMA query_only` enforcement is covered by `unit-tests` / `test_readonly`).

## Cleanup

`verify_wa_read.py` creates all synthetic databases, media files, and isolated `HOME`/`XDG_*` directories inside `tempfile.TemporaryDirectory`, which is automatically removed on exit (including on failure). Cleanup never removes `evidence_dir`, so `summary.json` and `transcript.log` survive teardown. Remove the evidence directory manually only after inspection.

## Helpers

- [verify.sh](scripts/verify.sh): macOS `/bin/bash` 3.2 compatible wrapper that sets `PYTHONDONTWRITEBYTECODE=1`, checks `python3`, and `exec`s `verify_wa_read.py` preserving exact exit codes.
- [verify_wa_read.py](scripts/verify_wa_read.py): Python 3.9+ stdlib verification harness implementing `--doctor`, `--list-features`, `--feature`, `--skip`, `--evidence-dir`, `--cli`, and `--tests-dir`.

## Feature Map

Read [features/README.md](features/README.md) before driving individual journeys:
- [chats](features/chats.md)
- [messages-and-search](features/messages-and-search.md)
- [recent-and-wal](features/recent-and-wal.md)
- [media-and-safety](features/media-and-safety.md)
- [error-paths](features/error-paths.md)

## Manual and Uncovered Boundaries

Synthetic verification proves CLI behavior against the documented Core Data SQLite schema, but does **not** cover:
- Real macOS WhatsApp Desktop installation, account linking, or live cloud sync lag.
- macOS Privacy & Security (TCC / Full Disk Access) permission prompts on real user containers.
- Undocumented upstream WhatsApp Desktop schema changes in future macOS releases.
- Networked skill installation via `npx skills add stone16/whatsapp-read-skill`.
