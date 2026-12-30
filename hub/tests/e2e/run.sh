#!/bin/bash
# One line to run the chat engine's end-to-end scenarios against a REAL claude (spends subscription; never the real cards
# or phone). From anywhere: hub/tests/e2e/run.sh (extra args go to pytest, e.g. -k reply)
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${PP_E2E_PYTHON:-}"
for c in .venv/bin/python "$HOME/code/PrinterPilot/hub/.venv/bin/python" python3; do
    [ -n "$PY" ] && break
    if [ -x "$c" ] || command -v "$c" >/dev/null 2>&1; then PY="$c"; fi
done
PP_E2E=1 exec "$PY" -m pytest tests/e2e -v -p no:cacheprovider "$@"
