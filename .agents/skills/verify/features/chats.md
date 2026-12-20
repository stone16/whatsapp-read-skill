# List chats

Lists locally synced WhatsApp chats ordered by latest message timestamp, supporting unread filtering, status-broadcast inclusion, JSON export, and single-line plain text without modifying the database.

## Sub-features

- `chats-visible`: Default `chats --json` hides `status@broadcast` and `ZREMOVED=1` sessions and follows `ZLASTMESSAGE` instead of base64 `ZLASTMESSAGETEXT`.
- `chats-unread`: `chats --unread --json` returns only unread sessions and preserves embedded newlines in JSON `last_text`.
- `chats-all`: `chats --all --json` includes `status@broadcast` while still hiding `ZREMOVED=1` sessions.
- `chats-plain`: Plain-text `chats` folds multiline text into one line per chat and never prints raw base64 `ZLASTMESSAGETEXT`.
- `chats-readonly`: SHA-256 of `ChatStorage.sqlite` is unchanged before and after read queries.

## How to get to it (user POV)

- Run `python3 skills/whatsapp-read/scripts/wa_read.py chats [--unread] [--all] [--limit N] [--json]` with `WHATSAPP_CONTAINER_DIR` set to a container directory.

## Driving it with verify.sh

Preconditions: Doctor passes (`/bin/bash .agents/skills/verify/scripts/verify.sh --doctor` exits `0`).

- **Run chats verification**: `/bin/bash .agents/skills/verify/scripts/verify.sh --feature chats` -> exits `0` with `results.chats.status == "passed"`, `visible_chats == 2`, `unread_chats == 1`, and `readonly_hash_preserved == true`.
- **Inspect proof**: Read `summary.json` and `transcript.log` in the printed `evidence_dir` to confirm `chats`, `chats --unread --json`, and `chats --all --json` all ran against the isolated synthetic container.

## Gotchas

- `ZWACHATSESSION.ZLASTMESSAGETEXT` can contain base64 protobuf bytes; if a regression reads it instead of joining `ZLASTMESSAGE`, `chats` leaks `CgR0ZXN0` and fails `chats-plain`.
- Plain-text output folds line breaks to spaces; JSON output must keep `\n` intact.
