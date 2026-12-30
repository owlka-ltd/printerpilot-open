#!/bin/bash
# LOOK at the Filament card's "How full is this reel?" line: the real React component, drawing the real Rust output, in a real
# browser. Faked: Tauri's `invoke`. No hub, no printer, and NOTHING is sent.
#
#   bash desktop/scripts/render/render-fullness.sh        # writes $OUT/shots/*.png
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-fullness-render}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18474}
SHOTS=${PP_SHOTS:-$OUT/shots}
rm -rf "$OUT/dist"; mkdir -p "$OUT" "$SHOTS"

PP_RENDER_OUT="$OUT/fullness-screens.json" CARGO_TARGET_DIR=${PP_RENDER_TARGET:-/tmp/pp-fullness-render-target} \
  cargo test --manifest-path src-tauri/Cargo.toml --lib dump_the_fullness_screens -- --ignored >/dev/null
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.fullness.config.ts >/dev/null
cp "$OUT/fullness-screens.json" "$OUT/dist/fullness-screens.json"

( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1

for s in asking refused after; do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=640,420 \
    --virtual-time-budget=6000 --screenshot="$SHOTS/$s.png" "http://127.0.0.1:$PORT/fullness.html?s=$s" >/dev/null 2>&1 || true
  echo "$SHOTS/$s.png"
done
