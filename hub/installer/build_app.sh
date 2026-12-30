#!/bin/bash
# Build the PrinterPilot Mac installer: "PrinterPilot Hub.app" inside build/installer/PrinterPilot-<version>.dmg
#
# Usage: hub/installer/build_app.sh [--out DIR] [--no-sign] [--source-url URL] [--allow-no-source-url] [--lzma]
#
# Default: sign every Mach-O and the app with the Owlka Ltd "Developer ID Application" identity (hardened runtime,
# timestamp), build a DMG, sign it, NOTARISE it with the Owlka Ltd App Store Connect key, staple, and spctl-assess it.
# The identity choice, the credentials loader, the notarytool call and the staple/spctl check are Owlka desktop's own
# (the desktop app's `sign-and-notarise.sh`, devid-identity.sh, asc-credentials.sh), sourced rather than copied so a
# renewed certificate is picked up here too. Set PP_SIGN_SCRIPTS to the folder that holds them.
# --no-sign builds an unsigned DMG (tests, and a Mac without the certificate).
#
# The DESIGN KERNEL (~700 MB unpacked: build123d on OCCT, the mesh tools, their own Python) is bundled in the app at
# Contents/Resources/cad-kernel and placed at <data dir>/cad-venv by install.sh (bundle it). It is indexed AFTER signing, since
# signing changes bytes. --source-url is where the written source offer for its LGPL libraries points: a page of whoever
# publishes the installer (or PP_SOURCE_URL), with no default. A SIGNED build without one refuses to go unless --allow-no-source-url, because a
# licence offer that points nowhere is not an offer.
#
# --lzma writes the disk image as ULMO (LZMA) instead of UDZO (zlib): measured 246 MB against 339 MB for this app. It is opt-in
# because Apple's notary and stapler have not been run on a ULMO image from this pipeline; UDZO is the format they have seen.
#
# Interpreter: the stdlib-only index/verify of the kernel runs on the BUNDLED Python ($PAY/python/bin/python3, the same one the
# installed hub uses); the notary JSON is read with /usr/bin/plutil. Nothing here uses a bare `python3` from the PATH.
# Needs network: it fetches a relocatable Python (python-build-standalone, via uv) and the hub's pinned wheels.
# arm64 only. Builds in a scratch directory and touches nothing outside --out.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
HUB="$(cd "$HERE/.." && pwd)"
PY_SERIES="3.11"                      # the series the hub suite is documented green on (README)
OUT="$HUB/../build/installer"
SIGN=1; SOURCE_URL="${PP_SOURCE_URL-}"; ALLOW_NO_URL=0; DMG_FORMAT=UDZO
while [ $# -gt 0 ]; do case "$1" in --out) OUT="$2"; shift 2;; --no-sign) SIGN=0; shift;; --source-url) SOURCE_URL="$2"; shift 2;;
  --allow-no-source-url) ALLOW_NO_URL=1; shift;; --lzma) DMG_FORMAT=ULMO; shift;; *) echo "unknown arg $1"; exit 2;; esac; done
if [ "$SIGN" = 1 ] && [ -z "$SOURCE_URL" ] && [ "$ALLOW_NO_URL" = 0 ]; then
  echo "FAIL: a signed build needs a non-empty --source-url (where the written source offer for the design kernel's LGPL libraries is published)."
  echo "      Pass --allow-no-source-url to build anyway; the offer inside will say the address is not set."; exit 2
fi
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"

VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$HUB/printerpilot_hub/__init__.py")"
[ -n "$VERSION" ] || { echo "cannot read hub version"; exit 1; }
BUILD_ID="${PP_BUILD_ID:-$(date +%Y%m%d)}"
FULL_VERSION="$VERSION+$BUILD_ID"

WORK="$(mktemp -d /tmp/pp-installer-build.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
APP="$WORK/PrinterPilot Hub.app"
RES="$APP/Contents/Resources"
PAY="$RES/payload"
mkdir -p "$APP/Contents/MacOS" "$PAY"

if [ "$SIGN" = 1 ]; then
  SCRIPTS="${PP_SIGN_SCRIPTS:?set PP_SIGN_SCRIPTS to the folder with your devid-identity.sh and asc-credentials.sh}"
  # shellcheck disable=SC1091
  . "$SCRIPTS/devid-identity.sh"; . "$SCRIPTS/asc-credentials.sh"
  KEYCHAIN="$HOME/Library/Keychains/login.keychain-db"
  # Your signing keychain must already be unlocked.
  IDENTITY="$(owlka_devid_identity "$KEYCHAIN")" || { echo "no usable Owlka Ltd Developer ID identity"; exit 1; }
  asc_load_credentials "$ASC_DEFAULT_ENV" || exit 1       # fail now, not as an HTTP 403 after the build
fi

echo "== 1. relocatable Python $PY_SERIES"
uv python install "$PY_SERIES" >/dev/null
PYSRC="$(uv python find --managed-python "$PY_SERIES")"
PYSRC="$(cd "$(dirname "$PYSRC")/.." && pwd -P)"
cp -R "$PYSRC" "$PAY/python"
[ -x "$PAY/python/bin/python3" ] || { echo "bundled python missing"; exit 1; }
# Trim what a hub never uses (and static archives / build config, which notarisation would have to scan).
find "$PAY/python" -type d \( -name test -o -name tests -o -name idlelib -o -name turtledemo -o -name __pycache__ -o -name 'config-*' \) \
  -path '*/lib/python*' -prune -exec rm -rf {} + 2>/dev/null || true
find "$PAY/python" -name '*.a' -delete
rm -rf "$PAY/python/lib/python$PY_SERIES/tkinter" "$PAY/python/lib/tcl"* "$PAY/python/lib/tk"* "$PAY/python/share" 2>/dev/null || true
rm -f "$PAY/python/lib/python$PY_SERIES/EXTERNALLY-MANAGED"

echo "== 2. the hub's libraries (runtime only: no pytest)"
grep -v -i -E '^(pytest|#|$)' "$HUB/requirements.txt" > "$WORK/runtime-requirements.txt"
uv pip install --python "$PAY/python/bin/python3" --target "$PAY/site-packages" --only-binary :all: \
  -r "$WORK/runtime-requirements.txt" >/dev/null

echo "== 3. the hub, the app shell"
mkdir -p "$PAY/hub"
rsync -a --exclude __pycache__ --exclude '*.pyc' "$HUB/printerpilot_hub" "$PAY/hub/"
# The shared Claude tab engine (hub/claude_tab): PrinterPilot's chat imports it, so it ships beside the hub package.
rsync -a --exclude __pycache__ --exclude '*.pyc' "$HUB/claude_tab" "$PAY/hub/"
# The shared server pieces (hub/appserver: APNs): the hub's push sender imports it, so it ships beside it too.
rsync -a --exclude __pycache__ --exclude '*.pyc' "$HUB/appserver" "$PAY/hub/"
cp -R "$HERE/payload/bin" "$PAY/bin"
cp "$HERE/payload/com.owlkaltd.printerpilot.hub.plist" "$HERE/payload/uninstall.sh" "$PAY/"
chmod +x "$PAY/bin/printerpilot-hub" "$PAY/uninstall.sh"
echo "$FULL_VERSION" > "$PAY/VERSION"
cp "$HERE/app/install.sh" "$RES/install.sh"; chmod +x "$RES/install.sh"
sed "s|@VERSION@|$VERSION|g" "$HERE/app/Info.plist" > "$APP/Contents/Info.plist"
# The launcher is universal (arm64 + x86_64) on purpose: everything ELSE in the app is arm64 only, and an arm64-only launcher on an
# Intel Mac gets macOS's generic "can't open" refusal. With both slices the Intel Mac runs install.sh, which says plainly why not.
/usr/bin/clang -arch arm64 -arch x86_64 -O2 -mmacosx-version-min=12.0 -o "$APP/Contents/MacOS/PrinterPilotHub" "$HERE/app/launcher.c"
echo "== 3a. Owlka's safety check for the chat (hub/gate; built from owlka-desktop's approval crates, shipped as a program only)"
# No source of the reference app's goes in the app: only this binary. A build failure stops the whole build, because an
# app without it silently gives customers the older chat instead of the one being released (chat_gate.ready).
( cd "$HUB/gate" && CARGO_TARGET_DIR="$WORK/gate-target" cargo build --release --locked --target aarch64-apple-darwin ) \
  || { echo "the chat's safety check (hub/gate) did not build"; exit 1; }
cp "$WORK/gate-target/aarch64-apple-darwin/release/printerpilot-gate" "$PAY/bin/printerpilot-gate"
chmod +x "$PAY/bin/printerpilot-gate"
# The judge must answer. (Whether it finds `claude` here says nothing about the customer's Mac, so `ok` is not required.)
"$PAY/bin/printerpilot-gate" self-test 2>/dev/null | grep -q '"judge_ok":true' \
  || { echo "the chat's safety check does not start"; exit 1; }
echo "== 3a2. the fast model reader for the 3D view (hub/mesh)"
# Without it the hub still draws every model, many times more slowly, and says so only in its log: so a build that cannot make
# it stops here instead of shipping a slow app nobody notices.
( cd "$HUB/mesh" && CARGO_TARGET_DIR="$WORK/mesh-target" cargo build --release --locked --target aarch64-apple-darwin ) \
  || { echo "the fast model reader (hub/mesh) did not build"; exit 1; }
cp "$WORK/mesh-target/aarch64-apple-darwin/release/printerpilot-mesh" "$PAY/bin/printerpilot-mesh"
chmod +x "$PAY/bin/printerpilot-mesh"
cp "$HUB/mesh/THIRD-PARTY-NOTICES.txt" "$PAY/bin/printerpilot-mesh-NOTICES.txt"
"$PAY/bin/printerpilot-mesh" serve </dev/null | grep -q '"protocol"' || { echo "the fast model reader does not start"; exit 1; }
echo "== 3b. the design kernel (bundled; ~700 MB unpacked)"
"$HERE/build_cad_kernel.sh" --into "$RES/cad-kernel" --scratch "$WORK" ${SOURCE_URL:+--source-url "$SOURCE_URL"}
# Bytecode is compiled NOW: the app's seal covers it, and nothing may write into the install afterwards.
"$PAY/python/bin/python3" -m compileall -q -j 0 "$PAY/hub" "$PAY/site-packages" >/dev/null || true

if [ "$SIGN" = 1 ]; then
  echo "== 4. sign every Mach-O (hardened runtime, timestamp)"
  find "$APP" -type f | while read -r f; do
    if file -b "$f" | grep -q "Mach-O"; then
      /usr/bin/codesign --force --timestamp --options runtime --entitlements "$HERE/app/entitlements.plist" \
        --sign "$IDENTITY" "$f" >/dev/null 2>&1 || { echo "codesign failed: $f"; exit 1; }
    fi
  done
fi

# The kernel's file index is taken NOW, after signing (which rewrites Mach-O bytes) and before the app's own seal: the installer
# checks the copy it makes against it, file by file, so a damaged disk image or a failed copy is caught instead of switched on.
echo "== 4b. index the design kernel"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$HUB" "$PAY/python/bin/python3" -B -m printerpilot_hub.cad.kernel_pack index "$RES/cad-kernel"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$HUB" "$PAY/python/bin/python3" -B -m printerpilot_hub.cad.kernel_pack verify "$RES/cad-kernel"

if [ "$SIGN" = 1 ]; then
  echo "== 4c. seal the app"
  /usr/bin/codesign --force --timestamp --options runtime --entitlements "$HERE/app/entitlements.plist" \
    --sign "$IDENTITY" "$APP"
  /usr/bin/codesign --verify --deep --strict --verbose=2 "$APP"
fi

echo "== 5. DMG"
STAGE="$WORK/dmg"; mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
DMG="$OUT/PrinterPilot-$VERSION-$BUILD_ID.dmg"
rm -f "$DMG"
# Two steps on purpose. `hdiutil create -format UDZO|ULMO -srcfolder` compresses badly with this much data (measured on this app:
# UDZO 437 MB, ULMO 361 MB); writing a plain read-write image first and CONVERTING it gives the same bytes in 339 MB / 246 MB.
RW="$WORK/PrinterPilot-rw.dmg"
hdiutil create -volname "PrinterPilot" -srcfolder "$STAGE" -ov -format UDRW "$RW" >/dev/null
hdiutil convert "$RW" -format "$DMG_FORMAT" -o "$DMG" -quiet
if [ "$SIGN" = 0 ]; then echo "built UNSIGNED: $DMG"; exit 0; fi
/usr/bin/codesign --force --timestamp --sign "$IDENTITY" "$DMG"

echo "== 6. notarise (waits for Apple)"
LOG="$OUT/notarytool.json"
xcrun notarytool submit "$DMG" --key "$ASC_KEY" --key-id "$ASC_API_KEY_ID" --issuer "$ASC_ISSUER_ID" \
  --wait --timeout 30m --output-format json | tee "$LOG"
# plutil is the OS's own JSON reader: no Python interpreter involved, so nothing to pin and nothing to differ between Macs.
STATUS="$(/usr/bin/plutil -extract status raw -o - "$LOG" 2>/dev/null || true)"
if [ "$STATUS" != "Accepted" ]; then
  ID="$(/usr/bin/plutil -extract id raw -o - "$LOG" 2>/dev/null || true)"
  xcrun notarytool log "$ID" --key "$ASC_KEY" --key-id "$ASC_API_KEY_ID" --issuer "$ASC_ISSUER_ID" || true
  echo "FAIL: notarisation status '$STATUS'"; exit 1
fi

echo "== 7. staple + assess"
xcrun stapler staple "$DMG"
SPCTL="$(spctl -a -t open --context context:primary-signature -v "$DMG" 2>&1)"; echo "$SPCTL"
echo "$SPCTL" | grep -q "source=Notarized Developer ID" || { echo "FAIL: spctl did not say Notarized Developer ID"; exit 1; }
echo "built, signed, notarised, stapled: $DMG ($(du -h "$DMG" | cut -f1)); identity $IDENTITY"
