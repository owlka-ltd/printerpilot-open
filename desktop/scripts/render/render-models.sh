#!/bin/bash
# LOOK at the Models screen: the real Models React component, drawing the real Rust output, in a real browser.
#
#   bash desktop/scripts/render/render-models.sh            # writes /tmp/pp-models-render/shots/*.png and calls.txt
#
# Same approach as render-slice.sh and render-queue.sh. What is real: the React code, the CSS, and every answer the screen
# receives (made by `modelwork::library_view` / `inspect_view` / `edit_done` from the hub's own fixture, which
# make-modelwork-fixture.py recorded from the hub's own routes, dumped by an ignored test). What is faked: Tauri's `invoke`.
# No hub, no printer, and NOTHING is edited: pressing "Make the change" calls a mock that reads a file.
# calls.txt records what the form sent in the scenarios that press it (the steps), taken from the page title.
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
OUT=${PP_RENDER_ROOT:-/tmp/pp-models-render}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18473}
rm -rf "$OUT/shots"; mkdir -p "$OUT/shots"; : > "$OUT/calls.txt"

PP_RENDER_OUT="$OUT/model-screens.json" CARGO_TARGET_DIR=${PP_RENDER_TARGET:-/tmp/pp-models-render-target} \
  cargo test --manifest-path src-tauri/Cargo.toml --lib dump_the_model_screens -- --ignored >/dev/null
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.models.config.ts >/dev/null
cp "$OUT/model-screens.json" "$OUT/dist/model-screens.json"

( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1

for s in list library-error ginger kitty stl open bad-part inspect-refused looking form done edit-refused edit-typo; do
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --window-size=1200,2600 \
    --virtual-time-budget=9000 --screenshot="$OUT/shots/$s.png" --dump-dom \
    "http://127.0.0.1:$PORT/models.html?s=$s" 2>/dev/null | grep -o '<title>[^<]*</title>' | sed "s/^/$s /" >> "$OUT/calls.txt" || true
  echo "$OUT/shots/$s.png"
done
cat "$OUT/calls.txt"
