#!/bin/bash
# LOOK at the slice screen: the real Files + Slice React components, drawing the real Rust output, in a real browser.
#
#   bash desktop/scripts/render/render-slice.sh            # writes /tmp/pp-slice-render/shots/*.png
#
# What is real: the React code, the CSS, and every answer the screen receives (made by the Rust functions in
# `slicing.rs` from the hub's own fixture, dumped by an ignored test). What is faked: Tauri's `invoke` (see
# harness.tsx). No hub, no printer, no slice. Uses its OWN cargo target dir and its own scratch dir.
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-slice-render}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18471}
rm -rf "$OUT/shots"; mkdir -p "$OUT/shots"

PP_RENDER_OUT="$OUT/screens.json" CARGO_TARGET_DIR=${PP_RENDER_TARGET:-/tmp/pp-slicing-target} \
  cargo test --manifest-path src-tauri/Cargo.toml --lib dump_the_slice_screens -- --ignored >/dev/null
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.config.ts >/dev/null
cp "$OUT/screens.json" "$OUT/dist/screens.json"

( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1

for s in setup setup-06 setup-wrong-nozzle no-profiles running running-pct done done-plates done-queued failed failed-long; do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=1100,1500 \
    --virtual-time-budget=6000 --screenshot="$OUT/shots/$s.png" \
    "http://127.0.0.1:$PORT/index.html?s=$s" >/dev/null 2>&1
  echo "$OUT/shots/$s.png"
done
