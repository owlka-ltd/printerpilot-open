#!/bin/bash
# Put the klipper_estimator binary where the hub looks for it: <data dir>/bin/klipper_estimator.
# Usage: install_klipper_estimator.sh [path-to-binary]   (default: ~/tools/klipper_estimator/klipper_estimator_osx)
# Release v3.7.3 of github.com/Annex-Engineering/klipper_estimator, macOS x86_64: it runs on Apple silicon under Rosetta 2
# (install with `softwareupdate --install-rosetta` if `arch -x86_64 true` fails). The binary is deliberately not in git.
# Removal: rm "$DEST"; the hub then falls back to the live-pace forecast.
set -euo pipefail
SRC="${1:-$HOME/tools/klipper_estimator/klipper_estimator_osx}"
SHA256="32606ade5aafd9f1f6e09a9ad0a772e8962253037e91b82a91eabab6e68d3c8a"
DEST_DIR="${PRINTERPILOT_DATA_DIR:-$HOME/.local/share/printerpilot}/bin"
DEST="$DEST_DIR/klipper_estimator"
[ -f "$SRC" ] || { echo "no binary at $SRC" >&2; exit 1; }
got=$(shasum -a 256 "$SRC" | cut -d' ' -f1)
[ "$got" = "$SHA256" ] || { echo "sha256 $got is not the reviewed v3.7.3 build" >&2; exit 1; }
mkdir -p "$DEST_DIR"; cp "$SRC" "$DEST"; chmod 755 "$DEST"
"$DEST" --version
echo "installed: $DEST"
