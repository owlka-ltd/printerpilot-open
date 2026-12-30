#!/bin/bash
# LOOK at the redesigned Make, model page, print sheet, Jobs and Chat: the real React components, in a real browser, at the
# mockups' 1440x900, fed MOCK data (scripts/render/harness-redesign.tsx). No hub, no printer: every answer is in the page.
#
#   bash desktop/scripts/render/render-redesign.sh        # writes $OUT/shots/*.png
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-rd-mac-make}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18493}
mkdir -p "$OUT/shots"
npm run fonts >/dev/null 2>&1 || true
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.redesign.config.ts >/dev/null
cp -R public/fonts "$OUT/dist/fonts" 2>/dev/null || true
( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1
for s in ${PP_SCENARIOS:-make model settings preview sheet failed jobs chat}; do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=2 --window-size=1440,900 \
    --virtual-time-budget=8000 --screenshot="$OUT/shots/$s.png" "http://127.0.0.1:$PORT/redesign.html?s=$s" >/dev/null 2>&1 || true
  echo "$OUT/shots/$s.png"
done
