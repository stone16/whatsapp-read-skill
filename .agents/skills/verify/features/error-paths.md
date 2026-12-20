# Error paths

Distinguishes expected CLI argument/selector failures (exit `2`) from storage/schema failures (exit `1`), emits clean single-channel stderr errors without Python tracebacks, and keeps default-path lookups inside isolated `HOME`.

## Sub-features

- `error-exit-2-args`: `--limit 0`, `--hours nan`, invalid `--since`, empty search query `""`, and empty `WHATSAPP_CONTAINER_DIR=""` exit `2` with empty stdout and no Traceback.
- `error-exit-2-selectors`: Ambiguous chat substring (`--chat Alpha`) lists candidate IDs and names and exits `2`; missing chat (`--chat 999`) exits `2`.
- `error-exit-1-storage`: Missing `ChatStorage.sqlite` (both explicit container and unset `WHATSAPP_CONTAINER_DIR` under isolated empty `HOME`) exits `1` with empty stdout and no Traceback.
- `error-exit-1-schema`: Database missing `ZWAMESSAGE` exits `1` with `ERROR:` on stderr and no Traceback.

## How to get to it (user POV)

- Trigger invalid arguments, unresolved/ambiguous `--chat`, empty `WHATSAPP_CONTAINER_DIR`, missing database, or incompatible schema via `skills/whatsapp-read/scripts/wa_read.py`.

## Driving it with verify.sh

Preconditions: Doctor passes (`/bin/bash .agents/skills/verify/scripts/verify.sh --doctor` exits `0`).

- **Run error-paths verification**: `/bin/bash .agents/skills/verify/scripts/verify.sh --feature error-paths` -> exits `0` with `results["error-paths"].status == "passed"`, `exit_2_cases == 7`, and `exit_1_cases == 3`.
- **Inspect proof**: Confirm `transcript.log` in `evidence_dir` records exact exit codes `2` and `1` and stderr messages without tracebacks, including `<UNSET>` `WHATSAPP_CONTAINER_DIR` failing cleanly inside isolated `HOME`.

## Gotchas

- Never run the unset `WHATSAPP_CONTAINER_DIR` test outside an isolated temporary `HOME`, or the CLI would look in the real `~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/`.
- Do not confuse expected CLI exit `1`/`2` inside `error-paths` with verification harness exit codes (`1` assertion fail, `2` zero executed/all skipped, `3` env error).
