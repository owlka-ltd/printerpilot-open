#!/usr/bin/env bash
# Prove the Windows half of this app COMPILES, from a Mac.
#
# What this does and does not establish, stated plainly because the difference matters:
#
#   IT PROVES   the Rust compiles and links for x86_64-pc-windows-msvc: no POSIX-only call, no
#               unix-gated code on a path Windows needs, no dependency that has no Windows build.
#               That is the class of breakage that otherwise waits until someone has a PC.
#
#   IT DOES NOT prove the app RUNS. It does not launch a window, it does not touch WebView2, and
#               it does not exercise a single line of the Windows file behaviour -- the ACL that
#               `restrict_to_owner` relies on instead of chmod, the delete-then-rename in
#               `write_store`, or `%LOCALAPPDATA%` actually being where the hub put its config.
#               Those need a Windows machine. There is not one here.
#
#   IT DOES NOT build an installer. The NSIS bundle needs `makensis`, which is not on this Mac.
#               the desktop app builds its Windows installer on a Linux server with this same
#               cargo-xwin runner plus makensis (scripts/build-windows.sh); that is the path this
#               app should follow, and it has not been run for this app yet.
#
# Needs: rustup target x86_64-pc-windows-msvc, and cargo-xwin. Both are installed on this Mac.
# cargo-xwin downloads the MSVC SDK on first run (~1 GB, cached).
set -euo pipefail
cd "$(dirname "$0")/.."

export XWIN_ACCEPT_LICENSE=1
TRIPLE="x86_64-pc-windows-msvc"

if ! command -v cargo-xwin >/dev/null 2>&1; then
  echo "FATAL: cargo-xwin not found. Install it with: cargo install cargo-xwin" >&2
  exit 1
fi
if ! rustup target list --installed | grep -qx "$TRIPLE"; then
  echo "FATAL: the $TRIPLE target is not installed. Add it with: rustup target add $TRIPLE" >&2
  exit 1
fi

# The frontend is platform-independent (it is a bundle of HTML, CSS and JS), but tauri-build reads
# frontendDist at compile time, so it has to exist or the build fails for the wrong reason.
if [ ! -f dist/index.html ]; then
  echo "=== frontend (needed by tauri-build) ==="
  npm run build
fi

echo "=== cargo xwin check --target $TRIPLE ==="
# `check` rather than `build`: it runs the whole front end of the compiler, including every
# cfg-gated path and every dependency's build script, which is what finds a Windows-incompatible
# call. It is several minutes rather than the much longer link.
CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-/tmp/pp-desktop-target-win}" \
  cargo xwin check --manifest-path src-tauri/Cargo.toml --target "$TRIPLE" --all-targets

echo
echo "=== cargo xwin test --no-run --target $TRIPLE ==="
# Compile the TESTS for Windows too. They cannot be executed here -- there is no Windows to run
# them on -- but a test that does not compile for Windows is a test nobody will ever run there,
# and that is worth knowing now rather than later.
CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-/tmp/pp-desktop-target-win}" \
  cargo xwin test --manifest-path src-tauri/Cargo.toml --target "$TRIPLE" --no-run

echo
echo "OK: the Rust half of this app compiles for Windows, and so do its tests."
echo "NOT ESTABLISHED: that it runs, that WebView2 hosts it, or that the Windows file"
echo "behaviour is right. Those need a Windows machine."
