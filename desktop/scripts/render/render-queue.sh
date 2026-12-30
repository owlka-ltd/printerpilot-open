#!/bin/bash
# LOOK at the Queue screen: the real Queue React component, drawing the real Rust output, in a real browser.
#
#   bash desktop/scripts/render/render-queue.sh            # writes /tmp/pp-queue-render/shots/*.png and calls.txt
#
# Same approach as render-slice.sh. What is real: the React code, the CSS, and every answer the screen receives (made by
# `queue::build` / `queue::start_refusal` from the hub's own fixture, dumped by an ignored test). What is faked:
# Tauri's `invoke`. No hub, no printer, and NOTHING is started: pressing Start in the page calls a mock that reads a file.
# calls.txt records what each scenario's presses asked for (the entry, the printer, send_anyway), taken from the page title.
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-queue-render}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18472}
rm -rf "$OUT/shots"; mkdir -p "$OUT/shots"; : > "$OUT/calls.txt"

PP_RENDER_OUT="$OUT/queue-screens.json" CARGO_TARGET_DIR=${PP_RENDER_TARGET:-/tmp/pp-queue-render-target} \
  cargo test --manifest-path src-tauri/Cargo.toml --lib dump_the_queue_screens -- --ignored >/dev/null
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.queue.config.ts >/dev/null
cp "$OUT/queue-screens.json" "$OUT/dist/queue-screens.json"

( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1

for s in ready stop anyway no-room sending; do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=1100,1100 \
    --virtual-time-budget=6000 --screenshot="$OUT/shots/$s.png" --dump-dom \
    "http://127.0.0.1:$PORT/queue.html?s=$s" 2>/dev/null | grep -o '<title>[^<]*</title>' | sed "s/^/$s /" >> "$OUT/calls.txt" || true
  echo "$OUT/shots/$s.png"
done
cat "$OUT/calls.txt"
