#!/bin/bash
# LOOK at the named-queue Queue tab and the Lists screen: the real React components, drawing the real Rust output, in a real
# browser. Same approach as render-queue.sh. Faked: Tauri's `invoke`. No hub, no printer, and NOTHING is started.
#
#   bash desktop/scripts/render/render-named.sh        # writes $OUT/shots/*.png
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-named-render}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18473}
SHOTS=${PP_SHOTS:-$OUT/shots}
rm -rf "$OUT/dist"; mkdir -p "$OUT" "$SHOTS"

PP_RENDER_OUT="$OUT/named-screens.json" CARGO_TARGET_DIR=${PP_RENDER_TARGET:-/tmp/pp-named-render-target} \
  cargo test --manifest-path src-tauri/Cargo.toml --lib dump_the_named_screens -- --ignored >/dev/null
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.named.config.ts >/dev/null
cp "$OUT/named-screens.json" "$OUT/dist/named-screens.json"

( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1

for s in queue manage old lists printers addto; do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=1100,1500 \
    --virtual-time-budget=6000 --screenshot="$SHOTS/$s.png" "http://127.0.0.1:$PORT/named.html?s=$s" >/dev/null 2>&1 || true
  echo "$SHOTS/$s.png"
done
