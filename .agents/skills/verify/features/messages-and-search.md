# Messages and search

Reads chronological message windows for a selected chat and searches literal text and media titles across chats with optional chat and `--since` filters.

## Sub-features

- `messages-selectors`: Resolves `--chat` by numeric ID, exact name, exact JID, and unique substring.
- `messages-chronological`: Returns matching messages in ascending chronological order with Apple Core Data timestamps (`+978307200`), group sender names, empty media stubs dropped, and link previews typed as `link_preview`.
- `messages-since`: Filters messages inclusively on/after an ISO timestamp (`--since`).
- `search-literal`: Matches literal `%` without SQL `LIKE` wildcard expansion and matches media titles case-insensitively.
- `search-empty-and-scoped`: Returns exit `0` with `count == 0` when no message matches a valid query or chat scope, and never matches `ZLASTMESSAGETEXT`.

## How to get to it (user POV)

- Run `python3 skills/whatsapp-read/scripts/wa_read.py messages --chat <selector> [--since <iso>] [--limit N] [--json]`.
- Run `python3 skills/whatsapp-read/scripts/wa_read.py search <query> [--chat <selector>] [--since <iso>] [--limit N] [--json]`.

## Driving it with verify.sh

Preconditions: Doctor passes (`/bin/bash .agents/skills/verify/scripts/verify.sh --doctor` exits `0`).

- **Run messages and search verification**: `/bin/bash .agents/skills/verify/scripts/verify.sh --feature messages,search` -> exits `0` with `executed == 2`, `results.messages.status == "passed"`, and `results.search.status == "passed"`.
- **Inspect proof**: Confirm `transcript.log` in `evidence_dir` records `messages` lookups for `1`, `Alpha Team`, `alpha@g.us`, `Ops`, `--since 2001-01-01T00:00:20Z`, and `search` calls for `100%`, `linkpreviewtitle`, `CgR0ZXN0`, and a non-matching token.

## Gotchas

- `messages` queries newest rows first and reverses them for chronological output; checking order matters when `--limit` truncates.
- SQLite `lower()` performs ASCII case folding only; do not assume Unicode locale folding.
