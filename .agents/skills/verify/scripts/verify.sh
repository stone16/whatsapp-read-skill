#!/bin/bash
# macOS /bin/bash 3.2 compatible entrypoint for whatsapp-read-skill verification.
set -euo pipefail

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  printf 'ENV_ERROR: python3 not found (PYTHON_BIN=%s)\n' "$PYTHON_BIN" >&2
  exit 3
fi

PYTHONDONTWRITEBYTECODE=1 exec "$PYTHON_BIN" "$SCRIPT_DIR/verify_wa_read.py" "$@"
