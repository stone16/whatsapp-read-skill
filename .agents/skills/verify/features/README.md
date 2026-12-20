# WhatsApp Read Skill Verification Map

This directory is the maintained source for verifying the user-facing behavior of `stone16/whatsapp-read-skill`. Read this index before driving the CLI, then follow the matching feature file.

## Baseline preconditions

- Run `/bin/bash .agents/skills/verify/scripts/verify.sh --doctor` and require exit `0` (`python_version_ok`, `cli_exists`, `static_no_network_imports`, `temp_isolation_writable`).
- Never point `WHATSAPP_CONTAINER_DIR` at a real macOS WhatsApp container or run without isolated temporary `HOME`/`XDG_*`.
- Use the harness's disposable synthetic `ChatStorage.sqlite` containing chats `#1 Alpha Team` (group, unread, base64 `ZLASTMESSAGETEXT`), `#2 Alpha Ops` (direct, downloaded attachment), `#3 Status` (`status@broadcast`), and `#4 Removed Chat` (`ZREMOVED=1`, remote attachment).

## Driving conventions

- Run all verification commands through `/bin/bash .agents/skills/verify/scripts/verify.sh` so `HOME`, `XDG_*`, and `WHATSAPP_CONTAINER_DIR` stay isolated and `PYTHONDONTWRITEBYTECODE=1` is set.
- Keep quoted names and flags literal.
- Verify both `--json` structured output and plain-text output where applicable.
- Do not remove `evidence_dir` during cleanup.

## Proof and skip reporting

- Every run writes `summary.json` and `transcript.log` to `evidence_dir`.
- CLI proof captures the command, exit code, stdout, and stderr.
- Read-only proof verifies the `ChatStorage.sqlite` SHA-256 is unchanged after reads.
- WAL write-then-readback proof verifies committed rows appear immediately while uncommitted rows stay hidden.
- Zero executed checks or all-skipped runs must exit `2` (`no_checks_executed`), never `0`.
- Report any skipped feature explicitly; never claim a feature is verified via a different feature.

## Feature entry contract

Each feature file starts with an H1 title and one summary paragraph, followed by four H2 sections in order:

1. `Sub-features`
2. `How to get to it (user POV)`
3. `Driving it with verify.sh`
4. `Gotchas`

## Features

- [List chats](./chats.md) covers visible chats, `--unread`, `--all`, base64 preview avoidance, plain-text folding, and read-only immutability.
- [Messages and search](./messages-and-search.md) covers chat selectors (ID, name, JID, substring), chronological order, `--since`, literal `%` search, and media-title search.
- [Recent and live WAL](./recent-and-wal.md) covers `recent --hours`, `status@broadcast` exclusion, and live WAL write-then-readback isolation.
- [Media and path safety](./media-and-safety.md) covers `media`, `--downloaded-only`, `LOCAL`/`REMOTE` markers, link-preview exclusion, and traversal/symlink rejection.
- [Error paths](./error-paths.md) covers expected CLI exit `2` argument/selector errors and exit `1` storage/schema errors under isolated `HOME`.
