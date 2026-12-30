#!/bin/bash
# Builds the fast model reader (hub/mesh) and puts it where a hub that runs from source looks for it: <data folder>/bin
# (printerpilot_hub/fast_mesh.py). The app builds carry their own copy (installer/build_app.sh, windows/build-hub-payload.ps1).
# To take it out again, delete that one file: the hub then reads models in Python, more slowly. No restart either way.
set -euo pipefail
HUB="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${PRINTERPILOT_DATA_DIR:-$HOME/.local/share/printerpilot}/bin"
TARGET="$(mktemp -d)"
trap 'rm -rf "$TARGET"' EXIT
cargo build --release --locked -j4 --manifest-path "$HUB/mesh/Cargo.toml" --target-dir "$TARGET"
EXE="$(find "$TARGET" -path '*release/printerpilot-mesh' -type f | head -1)"
"$EXE" serve </dev/null | grep -q '"protocol"' || { echo "it was built but does not start"; exit 1; }
mkdir -p "$DEST"
cp "$EXE" "$DEST/.printerpilot-mesh.new" && chmod 755 "$DEST/.printerpilot-mesh.new"
mv -f "$DEST/.printerpilot-mesh.new" "$DEST/printerpilot-mesh"
echo "installed $DEST/printerpilot-mesh"
