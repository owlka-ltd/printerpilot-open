#!/bin/bash
# LOOK at the sketch editor and the workbench's variables: the real React components drawing views the real Rust produced, in
# a real browser. Same approach as render-named.sh. Faked: Tauri's `invoke`. No hub, no printer.
#
#   PP_VIEWS=/tmp/ppmac2-live bash desktop/scripts/render/render-sketch.sh     # writes $PP_SHOTS/*.png
#
# PP_VIEWS holds `<scenario>.json` views plus words.json and shapes-words.json (dumped by driving `cad::flow` against a hub).
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-sketch-render}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18474}
SHOTS=${PP_SHOTS:-$OUT/shots}
VIEWS=${PP_VIEWS:?name the folder of dumped views}
rm -rf "$OUT/dist"; mkdir -p "$OUT" "$SHOTS"
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.sketch.config.ts >/dev/null
cp "$VIEWS"/*.json "$OUT/dist/"

( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1

for f in "$VIEWS"/[0-9]*.json; do
  s=$(basename "$f" .json)
  size=1400,1000
  grep -q '"badge"' "$f" || size=1400,2600      # the workbench is a long page; the editor is one sheet
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=$size --force-device-scale-factor=2 \
    --virtual-time-budget=6000 --screenshot="$SHOTS/$s.png" "http://127.0.0.1:$PORT/sketch.html?s=$s" >/dev/null 2>&1 || true
  echo "$SHOTS/$s.png"
done
