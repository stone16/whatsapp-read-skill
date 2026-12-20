# Media and path safety

Lists attachment metadata, filters locally downloaded files before applying `--limit`, excludes link previews, and rejects unsafe or escaping local paths.

## Sub-features

- `media-attachments`: `media --json` returns attachment rows (`kind == "attachment"`) and excludes `link_preview` and empty `ZWAMEDIAITEM` stubs.
- `media-downloaded-only`: `media --downloaded-only --json` returns only regular files verified under `Message/` and reports `downloaded == true` with resolved `local_path`.
- `media-plain-markers`: Plain-text `media` labels verified files `LOCAL <path>` and unverified files `REMOTE`.
- `media-unsafe-paths`: Absolute paths, `../` parent traversals, symlinks escaping `Message/`, and NUL-byte paths are rejected and never returned by `--downloaded-only`.

## How to get to it (user POV)

- Run `python3 skills/whatsapp-read/scripts/wa_read.py media [--chat <selector>] [--downloaded-only] [--limit N] [--json]`.

## Driving it with verify.sh

Preconditions: Doctor passes (`/bin/bash .agents/skills/verify/scripts/verify.sh --doctor` exits `0`).

- **Run media and path-safety verification**: `/bin/bash .agents/skills/verify/scripts/verify.sh --feature media-safety` -> exits `0` with `results["media-safety"].status == "passed"`, `attachments_total == 2`, `downloaded_only == 1`, and `unsafe_paths_rejected == 4`.
- **Inspect proof**: Confirm `transcript.log` in `evidence_dir` shows both the primary container `media` checks and the dedicated `unsafe_container` `--downloaded-only` check returning `count == 0`.

## Gotchas

- `media` never opens or executes attachment files; it checks filesystem presence only.
- Symlinks on any path component under `Message/` (including `Message/` itself) must be rejected.
