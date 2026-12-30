#!/bin/bash
# LOOK at the Mac layer preview's picture: the real Rust turns a replay of the hub's windows into segments, the real LayerMeshes
# and Stage3D draw them in a real browser.
#
#   bash desktop/scripts/render/render-layers.sh <replay dir> <out dir> [name] [zoom x,y,dist] [cx,cy]
# Writes <out dir>/<name>-fit.png and, with a zoom, <name>-zoom.png. Nothing is sent to a hub or a printer.
set -euo pipefail
cd "$(dirname "$0")/../.."          # desktop/
REPLAY=$1; OUT=$2; NAME=${3:-layers}; ZOOM=${4:-}; CENTRE=${5:-135.5,136}
CHROME=${CHROME:-"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"}
PORT=${PP_RENDER_PORT:-18473}
mkdir -p "$OUT"
PP_REPLAY_DIR="$REPLAY" PP_RENDER_OUT="$OUT/layers.json" CARGO_TARGET_DIR=${PP_RENDER_TARGET:-/tmp/pp-layers-render-target} \
  cargo test --manifest-path src-tauri/Cargo.toml --lib dump_the_layers_for_the_render_check -- --ignored >/dev/null
PP_RENDER_DIST="$OUT/dist" ./node_modules/.bin/vite build --config scripts/render/vite.layers.config.ts >/dev/null
cp "$OUT/layers.json" "$OUT/dist/layers.json"
( cd "$OUT/dist" && exec python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 ) &
SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
sleep 1
shoot() {
  "$CHROME" --headless=new --use-angle=swiftshader --enable-unsafe-swiftshader --hide-scrollbars --window-size=1100,800 \
    --virtual-time-budget=15000 --screenshot="$OUT/$1.png" "http://127.0.0.1:$PORT/layers.html$2" >/dev/null 2>&1 || true
  echo "$OUT/$1.png"
}
shoot "$NAME-fit" ""
[ -n "$ZOOM" ] && shoot "$NAME-zoom" "?zoom=$ZOOM&cx=${CENTRE%,*}&cy=${CENTRE#*,}"
true
