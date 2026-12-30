#!/bin/bash
# LOOK at the Mac gaps (review section 3): live layers, copies in the viewer, the link sheet, a printer's files searched.
# Real components in a real browser, MOCK data only (scripts/render/harness-gaps.tsx). No hub, no printer.
#
#   bash desktop/scripts/render/render-gaps.sh        # writes $PP_RENDER_ROOT/shots/gaps-*.png (default /tmp/pp-rd-mac-gaps)
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-rd-mac-gaps}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18612}
mkdir -p "$OUT/shots"
PP_RENDER_DIST="$OUT/dist-gaps" ./node_modules/.bin/vite build --config scripts/render/vite.gaps.config.ts >/dev/null
mkdir -p "$OUT/dist-gaps/fonts"; cp "${PP_FONTS:-../PrinterPilot/Resources/Fonts}"/Montserrat-*.ttf "$OUT/dist-gaps/fonts/" 2>/dev/null || true
( cd "$OUT/dist-gaps" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1
for s in ${PP_RENDER_SCENES:-layers copies link files}; do
  "$CHROME" --headless=new --use-angle=swiftshader --enable-unsafe-swiftshader --hide-scrollbars --window-size=1440,900 --force-device-scale-factor=2 \
    --virtual-time-budget=8000 --screenshot="$OUT/shots/gaps-$s.png" "http://127.0.0.1:$PORT/gaps.html?s=$s" 2>/dev/null || true
  echo "$OUT/shots/gaps-$s.png"
done
