#!/usr/bin/env bash
# Run the macro straight from source (handy while developing).
set -euo pipefail
cd "$(dirname "$0")"
exec python3 src/king_legacy_macro.py "$@"
