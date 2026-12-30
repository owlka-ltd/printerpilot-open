#!/bin/bash
# LOOK at the redesigned Printers home, printer page, failure alert and bell (mockups mac-01, 02, 04, 05, 13, 19): the real
# App drawn in a real browser, with Tauri's `invoke` replaced by a fake that answers from home/__tests__/homeFixtures.ts.
#
#   bash desktop/scripts/render/render-home.sh        # writes $PP_RENDER_ROOT/shots/*.png (default /tmp/pp-home-render)
#
# NOTHING HERE TALKS TO A HUB OR A PRINTER. Every press in the page lands in the fake, which never answers a command
# (a press stays "Sending…") and records it in the page title.
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-home-render}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18473}
FIX=${PP_RENDER_FIXTURES:-$OUT/fixtures}
DESIGN=${PP_DESIGN_SRC:-$HOME/code/reviews-2026-11-14/design/printerpilot/src}
[ -d "$DESIGN" ] && python3 scripts/render/home-fixture-pictures.py "$DESIGN" "$FIX"
rm -rf "$OUT/shots"; mkdir -p "$OUT/shots"
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.home.config.ts >/dev/null
mkdir -p "$OUT/dist/fixtures" "$OUT/dist/fonts"; cp "$FIX"/*.svg "$OUT/dist/fixtures/" 2>/dev/null || true
cp "${PP_FONTS:-../PrinterPilot/Resources/Fonts}"/Montserrat-*.ttf "$OUT/dist/fonts/" 2>/dev/null || true
( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1
for s in ${PP_RENDER_SCENES:-home stale alert bell page page-filament unlock bed-off fine}; do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=1440,900 --force-device-scale-factor=2 \
    --virtual-time-budget=8000 --screenshot="$OUT/shots/$s.png" "http://127.0.0.1:$PORT/home.html?s=$s" 2>/dev/null || true
  echo "$OUT/shots/$s.png"
done
