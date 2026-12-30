#!/bin/bash
# Take a built PrinterPilot .dmg, mount it, and run the REAL app inside it against a THROWAWAY home directory:
# install, start the bundled hub on a spare port, upgrade over the top, "Remove", and check customer data survived.
#
# Usage: verify_app.sh <PrinterPilot-x.dmg>
#
# What this does NOT do, deliberately: write to the real ~/Library, call launchctl, touch the Keychain, use port 8095 or
# announce on Bonjour (it sets HOME to a sandbox, PP_SKIP_LAUNCHCTL, PRINTERPILOT_NO_BONJOUR). What it therefore cannot
# prove: that launchd loads the generated plist and starts the hub at login, and what a customer's first-run dialogs
# look like (PP_NO_DIALOG prints them instead).
set -euo pipefail
DMG="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
SB="$(mktemp -d /tmp/pp-verify.XXXXXX)"
MNT="$SB/mnt"; mkdir -p "$MNT"
HUBPID=""
cleanup() { [ -n "$HUBPID" ] && kill "$HUBPID" 2>/dev/null || true; hdiutil detach "$MNT" -quiet 2>/dev/null || true; rm -rf "$SB"; }
trap cleanup EXIT

hdiutil attach "$DMG" -nobrowse -readonly -mountpoint "$MNT" -quiet
APP="$MNT/PrinterPilot Hub.app"
test -d "$APP"

export HOME="$SB/home" PP_SKIP_LAUNCHCTL=1 PP_NO_DIALOG=1 PRINTERPILOT_NO_BONJOUR=1
unset PRINTERPILOT_DATA_DIR PRINTERPILOT_CONFIG_DIR PRINTERPILOT_FOLDER_DIR PRINTERPILOT_CLAUDE_DIR PP_PROGRAM_DIR PP_AGENT_DIR PP_PAYLOAD PP_ANSWER
mkdir -p "$HOME"
PROGRAM="$HOME/Library/Application Support/PrinterPilot"
AGENT="$HOME/Library/LaunchAgents/com.owlkaltd.printerpilot.hub.plist"
step() { echo "-- $*"; }

step "the app's signature (as shipped on the disk image)"
codesign --verify --deep --strict --verbose=1 "$APP" 2>&1 | tail -2 || true
spctl -a -t exec -vv "$APP" 2>&1 | head -3 || true

step "install by running the app's own executable"
"$APP/Contents/MacOS/PrinterPilotHub"
test -f "$PROGRAM/VERSION"; test -x "$PROGRAM/bin/printerpilot-hub"; test -x "$PROGRAM/python/bin/python3"; test -x "$PROGRAM/uninstall.sh"
plutil -lint "$AGENT"
grep -q "$PROGRAM/bin/printerpilot-hub" "$AGENT"
if grep -q "@PROGRAM@" "$AGENT"; then echo "FAIL: placeholder left in the LaunchAgent"; exit 1; fi

step "the installed copy is still validly signed after the copy, and carries no quarantine"
codesign --verify --strict "$PROGRAM/python/bin/python3.11" && echo "python3.11 signature intact"
xattr -lr "$PROGRAM" | grep -q quarantine && { echo "FAIL: quarantine copied"; exit 1; } || true

step "no developer machine paths, no system python"
if grep -rIl "/Users/alex\|\.venv" "$PROGRAM/bin" "$AGENT" "$PROGRAM/uninstall.sh"; then echo "FAIL: personal path"; exit 1; fi
otool -L "$PROGRAM/python/bin/python3" | grep -E "homebrew|/Users/" && { echo "FAIL: python links outside the install"; exit 1; } || true
test ! -d "$PROGRAM/site-packages/pytest"

step "every library the hub imports is present"
PYTHONPATH="$PROGRAM/hub:$PROGRAM/site-packages" "$PROGRAM/python/bin/python3" -c \
  "import printerpilot_hub.server, printerpilot_hub.hub, claude_tab.session, appserver.apns, aiohttp, zeroconf, cryptography, PIL, paho.mqtt.client, httpx, h2, fast_simplification; print('imports ok')"

step "the design kernel was placed where the hub looks, and the hub's own sandbox builds a box with it"
DATA="$HOME/.local/share/printerpilot"
test -f "$DATA/cad-venv/.pack/receipt.json"; test -x "$DATA/cad-venv/bin/python"
test ! -e "$PROGRAM/cad-kernel"        # not kept twice
PYTHONPATH="$PROGRAM/hub:$PROGRAM/site-packages" "$PROGRAM/python/bin/python3" -m printerpilot_hub.cad.kernel_pack verify "$DATA/cad-venv" | grep -qx OK
KOUT="$(PYTHONDONTWRITEBYTECODE=1 PRINTERPILOT_DATA_DIR="$DATA" PYTHONPATH="$PROGRAM/hub:$PROGRAM/site-packages" "$PROGRAM/python/bin/python3" -c "
from printerpilot_hub.cad import interpreter, sandbox, kernel_pack
py, how = interpreter.resolve()
r = sandbox.run_script('from build123d import *\nresult = Box(10, 20, 30)\n')
print(how, r.ok, r.kind, r.reason, round(r.seconds, 1), r.info.get('volume_mm3'), kernel_pack.status()['state'])")"
echo "$KOUT"
echo "$KOUT" | grep -q '^conventional path True'
echo "$KOUT" | grep -q '6000'

step "start the installed hub on a spare port"
PORT=$((20000 + RANDOM % 20000))
"$PROGRAM/bin/printerpilot-hub" run --host 127.0.0.1 --port "$PORT" >"$SB/hub.out" 2>&1 &
HUBPID=$!
for _ in $(seq 1 40); do curl -s -o /dev/null "http://127.0.0.1:$PORT/v1/health" && break; sleep 0.5; done
CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/v1/health")"
echo "GET /v1/health unauthenticated -> $CODE (401 = hub is up and refusing strangers)"
[ "$CODE" = "401" ] || { echo "FAIL: expected 401"; cat "$SB/hub.out" "$HOME/Library/Logs/PrinterPilot/hub.log" 2>/dev/null; exit 1; }
kill "$HUBPID"; wait "$HUBPID" 2>/dev/null || true; HUBPID=""

step "opening it again at the same version offers removal and, if declined, changes nothing (and copies no kernel)"
RECEIPT_BEFORE="$(cat "$DATA/cad-venv/.pack/receipt.json")"
"$APP/Contents/MacOS/PrinterPilotHub"
test "$(cat "$DATA/cad-venv/.pack/receipt.json")" = "$RECEIPT_BEFORE"
test -x "$PROGRAM/bin/printerpilot-hub"

step "upgrade: a different version replaces the program, customer data is kept"
mkdir -p "$HOME/.local/share/printerpilot" "$HOME/Documents/PrinterPilot"
echo history > "$HOME/.local/share/printerpilot/ledger.sqlite"
echo model > "$HOME/Documents/PrinterPilot/benchy.3mf"
echo stale > "$PROGRAM/stale-file-from-old-version"
echo "0.0.1-older" > "$PROGRAM/VERSION"
"$APP/Contents/MacOS/PrinterPilotHub"
test ! -e "$PROGRAM/stale-file-from-old-version"
test "$(cat "$PROGRAM/VERSION")" = "$(cat "$APP/Contents/Resources/payload/VERSION")"
test "$(cat "$DATA/cad-venv/.pack/receipt.json")" = "$RECEIPT_BEFORE"      # the kernel did not change, so nothing was copied

step "opening it again puts back design tools that went missing"
rm -rf "$DATA/cad-venv/lib/python3.11/site-packages/build123d"
"$APP/Contents/MacOS/PrinterPilotHub"
PYTHONPATH="$PROGRAM/hub:$PROGRAM/site-packages" "$PROGRAM/python/bin/python3" -m printerpilot_hub.cad.kernel_pack verify "$DATA/cad-venv" | grep -qx OK

step "a hand-made hub present: installed, but nothing is started and the wrapper stands aside"
touch "$HOME/Library/LaunchAgents/com.example.printerpilot-hub.plist"
"$PROGRAM/bin/printerpilot-hub" run 2>&1 | grep -q "standing aside"
rm "$HOME/Library/LaunchAgents/com.example.printerpilot-hub.plist"

step "remove (the app, answered Remove)"
"$PROGRAM/uninstall.sh" --dry-run >/dev/null; test -d "$PROGRAM"
PP_ANSWER=remove "$APP/Contents/MacOS/PrinterPilotHub"
test ! -e "$PROGRAM"; test ! -e "$AGENT"; test ! -e "$DATA/cad-venv"
test -f "$HOME/.local/share/printerpilot/ledger.sqlite"; test -f "$HOME/Documents/PrinterPilot/benchy.3mf"
echo "VERIFIED: install, start, reopen, upgrade, remove all behaved (sandbox only)"
