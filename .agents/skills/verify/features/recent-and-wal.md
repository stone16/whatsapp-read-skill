# Recent and live WAL

Reads recent messages across non-broadcast chats within a rolling hour window and verifies live SQLite WAL write-then-readback behavior while an active writer holds uncommitted frames.

## Sub-features

- `wal-write-readback`: A newly committed row written to a WAL-mode database with `wal_autocheckpoint=0` is immediately visible to `wa_read.py recent --hours 1 --json`.
- `wal-uncommitted-hidden`: Uncommitted frames from the active writer are not visible to the read-only CLI.
- `recent-broadcast-excluded`: `status@broadcast` messages within the window are excluded from `recent`.
- `freshness-wal-mtime`: JSON `freshness.wal_mtime` is populated when `-wal` is active.

## How to get to it (user POV)

- Run `python3 skills/whatsapp-read/scripts/wa_read.py recent [--hours H] [--limit N] [--json]` against a synced (or live WAL) container.

## Driving it with verify.sh

Preconditions: Doctor passes (`/bin/bash .agents/skills/verify/scripts/verify.sh --doctor` exits `0`).

- **Run recent and WAL verification**: `/bin/bash .agents/skills/verify/scripts/verify.sh --feature recent-wal` -> exits `0` with `results["recent-wal"].status == "passed"`, `wal_committed_readback == 2`, and `uncommitted_isolated == true`.
- **Inspect proof**: Confirm `summary.json` and `transcript.log` in `evidence_dir` show `recent --hours 1 --json` returning `wal-committed-2` and `wal-committed-1` without `wal-uncommitted-hidden` or `wal-status-hidden`.

## Gotchas

- Always keep `ChatStorage.sqlite` and its `-wal`/`-shm` sidecars in the same directory; missing sidecars can prevent read-only WAL access.
- `freshness.age_minutes` and `wal_mtime` reflect file modification times only, not WhatsApp server sync completeness.
