#!/bin/bash
# THE MAC UX SWEEP: the real Mac app (React) in headless Chrome, its every `invoke` answered by the REAL Rust command
# (the sweep bridge, `desktop/src-tauri/src/sweep_bridge.rs`) against the REAL hub of the made-up workshop
# (`tools/madeup_workshop.py`). Never a real printer, never a running hub on 8095.
#
#   tools/run_mac_sweep.sh                         every desktop/sweep/SweepMac*.mjs, then the actions check for Mac rows
#   tools/run_mac_sweep.sh SweepMacPrinters ...    only the scripts named (the actions check still runs; see --no-check)
#   tools/run_mac_sweep.sh --no-check Sweep...     skip the actions check (for working on one script)
#
# Everything lands in $PP_SWEEP_OUT (default /tmp/pp-mac-sweep): shots/mac-<script>-<NN>-<step>.png, covered/<row id>,
# logs/ (each script's console, tap latencies, bridge, workshop), workshop/ (commands.jsonl etc.).
# Ports: workshop PP_PORT_OFFSET (default 400: hub 18495, control 18541); bridge PP_SWEEP_BRIDGE_PORT (default 18575).
# Cargo: its own target dir (PP_SWEEP_TARGET, default /tmp/pp-mac-sweep-target), `-j 2`. Kills everything it started on exit.
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
DESKTOP="$ROOT/desktop"
OUT=${PP_SWEEP_OUT:-/tmp/pp-mac-sweep}
export PP_PORT_OFFSET=${PP_PORT_OFFSET:-400}
BRIDGE_PORT=${PP_SWEEP_BRIDGE_PORT:-18575}
TARGET=${PP_SWEEP_TARGET:-/tmp/pp-mac-sweep-target}
CHECK=1
SCRIPTS=()
for a in "$@"; do
  case "$a" in
    --no-check) CHECK=0 ;;
    *) SCRIPTS+=("${a%.mjs}") ;;
  esac
done
if [ ${#SCRIPTS[@]} -eq 0 ]; then
  for f in "$DESKTOP"/sweep/SweepMac*.mjs; do SCRIPTS+=("$(basename "${f%.mjs}")"); done
fi

NODE=${PP_NODE22:-}
for c in "$NODE" /opt/homebrew/opt/node@22/bin/node /usr/local/opt/node@22/bin/node "$(command -v node)"; do
  if [ -n "$c" ] && [ -x "$c" ] && [ "$("$c" --version | cut -c2-3)" = "22" ]; then NODE=$c; break; fi
done
[ -n "$NODE" ] && [ "$("$NODE" --version | cut -c2-3)" = "22" ] || { echo "run_mac_sweep: needs Node 22 (brew install node@22, or PP_NODE22)"; exit 2; }

build_harness() {
  ( cd "$DESKTOP" && PATH="$(dirname "$NODE"):$PATH" PP_SWEEP_DIST="$OUT/dist" nice ./node_modules/.bin/vite build --config sweep/harness/vite.config.ts ) \
    > "$OUT/logs/harness-build.log" 2>&1 || { tail -20 "$OUT/logs/harness-build.log"; return 1; }
  ( cd "$DESKTOP/src-tauri" && CARGO_TARGET_DIR="$TARGET" nice cargo build -j 2 --features sweep-bridge --example sweep_bridge ) \
    > "$OUT/logs/bridge-build.log" 2>&1 || { grep -E "^error" -A8 "$OUT/logs/bridge-build.log" | head -40; return 1; }
}

T0=$(date +%s)
rm -rf "$OUT/shots" "$OUT/covered" "$OUT/bridge" "$OUT/workshop" "$OUT/logs"
mkdir -p "$OUT/shots" "$OUT/covered" "$OUT/logs" "$OUT/bridge/home"

PIDS=()
# The interpreter with psutil that the workshop itself re-execs into (madeup_workshop.py `_hub_python`).
WS_PY=${PP_WORKSHOP_PYTHON:-$ROOT/hub/.venv/bin/python}
[ -x "$WS_PY" ] || WS_PY=python3
# NEVER LEAVE A HUB BEHIND. SIGKILLing the workshop at once, while it is still stopping its hub, leaves that hub running
# (it has its own session) and holding the port, so later runs on the same PP_PORT_OFFSET cannot start. So: SIGTERM, wait up
# to 20 s for a clean exit, SIGKILL only then, and finally kill anything still carrying this run's out dir.
CLEANED=0
cleanup() {
  [ $CLEANED = 1 ] && return
  CLEANED=1
  trap '' INT TERM
  for p in "${PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null; done
  for _ in $(seq 1 80); do
    alive=0
    for p in "${PIDS[@]:-}"; do [ -n "$p" ] && kill -0 "$p" 2>/dev/null && alive=1; done
    [ $alive = 0 ] && break
    sleep 0.25
  done
  for p in "${PIDS[@]:-}"; do [ -n "$p" ] && kill -9 "$p" 2>/dev/null; done
  "$WS_PY" "$ROOT/tools/workshop/reclaim.py" --kill-out "$OUT/workshop" 2>/dev/null
  # the sweep bridge's deliberately broken token file, and (if the workshop was killed hard) its TLS key and token store
  rm -rf "$OUT/bridge/broken-hub-config" "$OUT/workshop/tls" "$OUT/workshop/hub/config/tokens.json"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

wait_for() { # <seconds> <description> <command...>
  local n=$1 what=$2; shift 2
  for _ in $(seq 1 $((n * 4))); do "$@" >/dev/null 2>&1 && return 0; sleep 0.25; done
  echo "run_mac_sweep: $what did not come up in ${n}s"; return 1
}

# 1. The made-up workshop (its own ports, its own folder).
"$ROOT/tools/madeup_workshop.py" --out "$OUT/workshop" > "$OUT/logs/workshop.log" 2>&1 &
PIDS+=($!)
wait_for 120 "the workshop" grep -q "WORKSHOP READY" "$OUT/logs/workshop.log" || { tail -20 "$OUT/logs/workshop.log"; exit 1; }
CTL="http://127.0.0.1:$((18100 + PP_PORT_OFFSET + 41))"

# 2. The harness page, then the bridge (which serves it).
build_harness || exit 1
# HOME is a scratch folder, so nothing the app resolves through its home (config, app state) is your real one.
HOME="$OUT/bridge/home" PRINTERPILOT_CONFIG_DIR="$OUT/workshop/hub/config" PRINTERPILOT_RELAY_URL=http://127.0.0.1:9 \
  PRINTERPILOT_HUB_URL="http://$(cat "$OUT/workshop/hub_address")" \
  "$TARGET/debug/examples/sweep_bridge" --workshop "$OUT/workshop" --out "$OUT/bridge" \
  --listen "127.0.0.1:$BRIDGE_PORT" --static "$OUT/dist" > "$OUT/logs/bridge.log" 2>&1 &
PIDS+=($!)
wait_for 30 "the sweep bridge" curl -sf "http://127.0.0.1:$BRIDGE_PORT/health" || { cat "$OUT/logs/bridge.log"; exit 1; }
echo "workshop hub $(cat "$OUT/workshop/hub_address"), bridge http://127.0.0.1:$BRIDGE_PORT, ready in $(( $(date +%s) - T0 )) s"

# 3. The scripts, one at a time (each reseeds the workshop first).
export PP_SWEEP_URL="http://127.0.0.1:$BRIDGE_PORT" PP_SWEEP_OUT="$OUT" PP_WORKSHOP_OUT="$OUT/workshop" PP_WORKSHOP_CTL="$CTL"
FAILED=()
for s in "${SCRIPTS[@]}"; do
  f="$DESKTOP/sweep/$s.mjs"
  [ -f "$f" ] || { echo "FAIL $s: no such script $f"; FAILED+=("$s"); continue; }
  "$NODE" "$f"; rc=$?
  # 75: the test lost its own connection to a Chrome that is still running, which says nothing about the app. Once more, said
  # out loud; a second time is a failure. Every other failure counts the first time.
  if [ $rc -eq 75 ]; then echo "RUN AGAIN $s: the test lost its connection to the browser"; "$NODE" "$f"; rc=$?; fi
  [ $rc -eq 0 ] || FAILED+=("$s")
done

# 4. Every Mac row of docs/ACTIONS.md proved in THIS run.
RC=0
if [ ${#FAILED[@]} -gt 0 ]; then echo "MAC SWEEP FAILED: ${FAILED[*]}"; RC=1; fi
if [ $CHECK = 1 ] && [ ! -f "$ROOT/docs/ACTIONS.md" ]; then
  echo "ACTIONS CHECK NOT RUN: docs/ACTIONS.md is not on this branch yet, so nothing says which Mac rows must be proved."
elif [ $CHECK = 1 ]; then
  python3 "$ROOT/tools/check_actions.py" --covered "$OUT/covered" mac || RC=1
fi
echo "mac sweep: ${#SCRIPTS[@]} script(s), $(ls "$OUT/shots" | wc -l | tr -d ' ') screenshots, $(ls "$OUT/covered" | wc -l | tr -d ' ') rows proved, $(( $(date +%s) - T0 )) s; out $OUT"
exit $RC
