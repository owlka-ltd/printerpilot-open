#!/usr/bin/env bash
# Cross-compile PrinterPilot desktop for Windows AND bundle the NSIS installer, from a Mac.
#
# So this produces the floor: `PrinterPilot_<version>_x64-setup.exe`, a per-user installer that needs
# no administrator.
#
# WHAT THIS ESTABLISHES, and nothing more:
#   * the Rust compiles and LINKS for x86_64-pc-windows-msvc
#   * the frontend bundle is produced
#   * makensis packages both into a real installer executable
#
# WHAT IT DOES NOT ESTABLISH -- say it in these words, because "an installer builds" and "it runs
# on Windows" are different claims:
#   * no WebView2 has been exercised
#   * no UI has ever been rendered on Windows
#   * no click has ever been registered
#   * the installer has never been RUN, so nothing has ever been installed or launched
#   * not one line of the Windows-only file behaviour has been observed: the ACL inheritance that
#     `restrict_to_owner` leans on instead of chmod, the delete-then-rename in `write_store`, or
#     %LOCALAPPDATA% actually being where the hub put its config
# All of that needs a Windows machine, and there is not one here.
#
# UNSIGNED BY DEFAULT. `--sign` signs the installer afterwards with Owlka Ltd's Azure Trusted Signing,
# by calling the desktop app's own script (the same one that signs the Owlka Windows app, reused, not
# copied; override its path with PP_SIGN_WINDOWS). Without --sign, SmartScreen will warn. Signing is a
# RELEASE step: run it only when an installer is going to a person, because the script refuses to
# sign an already-signed file and each run is a real signature on Owlka Ltd's certificate.
#
# Host prerequisites, all present on this Mac: rustup target add x86_64-pc-windows-msvc cargo install
#   cargo-xwin brew install makensis
# cargo-xwin downloads the MSVC SDK on first run (~1 GB, cached under ~/.cache/cargo-xwin).
#
# This is the same shape as the desktop app's `build-windows.sh`, which has produced shipping
# Windows installers on a Linux server -- cargo-xwin for the compile, native makensis for the
# bundle. Reused rather than invented.
set -euo pipefail
cd "$(dirname "$0")/.."

SIGN=0
for arg in "$@"; do
  case "$arg" in
    --sign) SIGN=1 ;;
    *) echo "usage: build-windows.sh [--sign]" >&2; exit 2 ;;
  esac
done
SIGN_SCRIPT="${PP_SIGN_WINDOWS:-}"
if [ "$SIGN" = 1 ] && [ ! -x "$SIGN_SCRIPT" ]; then
  echo "FATAL: --sign needs a signing script: set PP_SIGN_WINDOWS to its path." >&2
  exit 1
fi

TRIPLE="x86_64-pc-windows-msvc"
export XWIN_ACCEPT_LICENSE=1
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-/tmp/pp-desktop-target-win}"

for tool in makensis cargo-xwin; do
  command -v "$tool" >/dev/null 2>&1 || {
    echo "FATAL: $tool not found." >&2
    [ "$tool" = makensis ] && echo "  brew install makensis" >&2
    [ "$tool" = cargo-xwin ] && echo "  cargo install cargo-xwin" >&2
    exit 1
  }
done
rustup target list --installed | grep -qx "$TRIPLE" || {
  echo "FATAL: run: rustup target add $TRIPLE" >&2
  exit 1
}

# Clear stale installers FIRST. The bundle directory is never cleaned by tauri, and a leftover
# installer from an older version sorts before the new one alphabetically -- the desktop app's
# dry run picked up a three-month-old build that way, so the version is asserted at the end.
BUNDLE_DIR="$CARGO_TARGET_DIR/$TRIPLE/release/bundle/nsis"
rm -f "$BUNDLE_DIR"/*-setup.exe

VERSION="$(node -p "require('./src-tauri/tauri.conf.json').version")"
echo "=== building PrinterPilot $VERSION for $TRIPLE ==="

npm run fonts
npm run build

# --runner cargo-xwin makes the Tauri CLI drive the cross-compile; the bundler then runs makensis
# natively on this Mac. The windows config overlay narrows the targets to nsis only -- without it
# the bundler would also try for a .dmg on a Windows target.
npx tauri build \
  --runner cargo-xwin \
  --target "$TRIPLE" \
  --config src-tauri/tauri.windows.conf.json

echo
echo "=== what was produced ==="
EXE="$CARGO_TARGET_DIR/$TRIPLE/release/printerpilot-desktop.exe"
ls -la "$EXE"
file "$EXE"

SETUP="$(ls -1 "$BUNDLE_DIR"/*-setup.exe 2>/dev/null | head -1 || true)"
if [ -z "$SETUP" ]; then
  echo "FAIL: no NSIS installer was produced in $BUNDLE_DIR" >&2
  exit 1
fi
ls -la "$SETUP"
file "$SETUP"

# The version assert: prove this installer is THIS build and not a leftover.
case "$(basename "$SETUP")" in
  *"$VERSION"*) ;;
  *) echo "FAIL: $(basename "$SETUP") does not carry version $VERSION -- stale artefact" >&2; exit 1;;
esac

if [ "$SIGN" = 1 ]; then
  echo
  echo "=== signing $(basename "$SETUP") with Owlka Ltd's Azure Trusted Signing ==="
  "$SIGN_SCRIPT" "$SETUP"
  echo
  echo "OK: a Windows .exe and a SIGNED per-user NSIS installer were built on this Mac."
else
  echo
  echo "OK: a Windows .exe and an unsigned per-user NSIS installer were built on this Mac."
fi
echo "NOT ESTABLISHED HERE: that the INSTALLER runs. Whether the app itself starts and draws on"
echo "Windows is what .github/workflows/desktop-windows.yml shows (dispatch it, then read its screenshot)."
