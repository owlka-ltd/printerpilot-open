#!/bin/bash
# What double-clicking "PrinterPilot Hub.app" does. Lives in Contents/Resources; the app's tiny launcher runs it.
#
#   not installed, or a different version installed  -> install / replace, start the hub, say so
#   this exact version already installed             -> offer to remove it (Remove / Keep)
#
# Everything is per-user and needs NO password: program in ~/Library/Application Support/PrinterPilot, LaunchAgent in
# ~/Library/LaunchAgents. Customer data (~/.local/share/printerpilot, ~/.config/printerpilot, ~/Documents/PrinterPilot,
# the Keychain, logs) is never touched.
#
# The DESIGN KERNEL (build123d on OCCT and the mesh tools, ~700 MB, bundled in Contents/Resources/cad-kernel) is placed at
# <data dir>/cad-venv by the hub's own `kernel_pack install`: copied beside it, checked file by file against its index, started
# once to prove it works, and only then renamed into place. A hub update that did not change the kernel copies nothing. The
# first start of the new files makes macOS scan them, which takes the better part of a minute; it is paid here, not by the
# customer's first design. A cad-venv somebody set up by hand is never touched.
#
# Test hooks (never set by a customer): HOME is the only thing that decides where it writes; PP_SKIP_LAUNCHCTL=1 never
# calls launchctl; PP_NO_DIALOG=1 prints instead of asking; PP_ANSWER=remove|keep answers the Remove/Keep question;
# PP_KERNEL_SRC, PP_PYTHON and PP_PYTHONPATH say where the bundled kernel and the interpreter that installs it are.
set -u

LABEL="com.owlkaltd.printerpilot.hub"
HERE="$(cd "$(dirname "$0")" && pwd)"
PAYLOAD="${PP_PAYLOAD:-$HERE/payload}"
KERNEL_SRC="${PP_KERNEL_SRC:-$HERE/cad-kernel}"
PROGRAM="${PP_PROGRAM_DIR:-$HOME/Library/Application Support/PrinterPilot}"
AGENTS="${PP_AGENT_DIR:-$HOME/Library/LaunchAgents}"
PLIST="$AGENTS/$LABEL.plist"
LEGACY="$HOME/Library/LaunchAgents/com.example.printerpilot-hub.plist"
UID_N="$(id -u)"

say() {   # say <title> <message>
  if [ -n "${PP_NO_DIALOG:-}" ]; then echo "[$1] $2"; return; fi
  /usr/bin/osascript -e 'on run argv' -e 'display dialog (item 2 of argv) with title (item 1 of argv) buttons {"OK"} default button "OK"' \
    -e 'end run' "$1" "$2" >/dev/null 2>&1
}
ask_remove() {   # returns 0 for Remove
  if [ -n "${PP_NO_DIALOG:-}" ]; then [ "${PP_ANSWER:-keep}" = "remove" ]; return; fi
  local r
  r="$(/usr/bin/osascript -e 'on run argv' -e 'button returned of (display dialog (item 1 of argv) with title "PrinterPilot" buttons {"Keep it", "Remove it"} default button "Keep it")' \
    -e 'end run' "PrinterPilot is already set up on this Mac and running. Remove it? Your models and print history are kept." 2>/dev/null)"
  [ "$r" = "Remove it" ]
}

# install_kernel: sets KERNEL_RESULT to none | installed | current | hand | failed, and KERNEL_MSG to the customer-facing reason.
# Never stops the install: a hub without design tools is still a hub, and opening the app again retries.
install_kernel() {
  KERNEL_RESULT=none; KERNEL_MSG=""
  [ -d "$KERNEL_SRC" ] || return 0
  local py="${PP_PYTHON:-$PROGRAM/python/bin/python3}" pp="${PP_PYTHONPATH:-$PROGRAM/hub:$PROGRAM/site-packages}" out rc
  if [ -z "${PP_NO_DIALOG:-}" ]; then
    /usr/bin/osascript -e 'display notification "Setting up the design tools. This takes about a minute." with title "PrinterPilot"' >/dev/null 2>&1 || true
  fi
  out="$(PYTHONPATH="$pp" PYTHONDONTWRITEBYTECODE=1 "$py" -m printerpilot_hub.cad.kernel_pack install "$KERNEL_SRC" 2>/dev/null)"; rc=$?
  KERNEL_MSG="$(printf '%s\n' "$out" | sed -n 's/^FAILED ([a-z]*): //p' | tail -1)"
  case "$rc:$out" in
    0:*"design tools: installed"*) KERNEL_RESULT=installed;;
    0:*"design tools: already_current"*) KERNEL_RESULT=current;;
    3:*) KERNEL_RESULT=hand;;
    *) KERNEL_RESULT=failed; [ -n "$KERNEL_MSG" ] || KERNEL_MSG="The design tools could not be set up.";;
  esac
}

# Apple-silicon only. The bundled Python, the hub's compiled libraries and the design kernel are all arm64, so on an Intel Mac nothing
# here could run. Say so plainly BEFORE touching anything, rather than copy 700 MB that cannot start. (PP_ARCH is a test hook.)
# hw.optional.arm64 is 1 on any Apple-silicon Mac even if this shell is running translated by Rosetta (where uname -m says x86_64), and
# absent on Intel; so it asks about the Mac, not about the process.
ARCH="${PP_ARCH:-$([ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] && echo arm64 || echo "$(/usr/bin/uname -m)")}"
if [ "$ARCH" != "arm64" ]; then
  say "PrinterPilot" "This Mac has an Intel processor. PrinterPilot's Mac app, including its design tools, is built for Macs with Apple silicon (M1 or newer), so it is not available on this Mac. Nothing was installed or changed. PrinterPilot on your iPhone works with a hub running on an Apple-silicon Mac."
  exit 1
fi

[ -f "$PAYLOAD/VERSION" ] || { say "PrinterPilot" "This copy of the installer is incomplete. Please download it again."; exit 1; }
NEW="$(cat "$PAYLOAD/VERSION")"
OLD=""; [ -f "$PROGRAM/VERSION" ] && OLD="$(cat "$PROGRAM/VERSION")"

if [ -n "$OLD" ] && [ "$OLD" = "$NEW" ]; then
  # Opening the app again also repairs the design tools if they went missing or were damaged (a no-op, and quick, if they are whole).
  install_kernel
  case "$KERNEL_RESULT" in
    installed) say "PrinterPilot" "The design tools are set up again. Your models and print history were not touched."; exit 0;;
    failed) say "PrinterPilot" "$KERNEL_MSG Open this app again to try again, or remove PrinterPilot in the next question.";;   # fall through: Remove must stay reachable (a full disk is the likely cause)
  esac
  if ask_remove; then
    if out="$("$PROGRAM/uninstall.sh" 2>&1)"; then
      say "PrinterPilot" "Removed. Your models and print history are still on this Mac."
    else
      say "PrinterPilot" "Could not remove everything: $out"; exit 1
    fi
  fi
  exit 0
fi

# Install or replace. Stop the old hub first; replace the program folder wholesale so nothing stale survives.
[ -z "${PP_SKIP_LAUNCHCTL:-}" ] && launchctl bootout "gui/$UID_N/$LABEL" 2>/dev/null
if [ -f "$PROGRAM/VERSION" ] && [ "$(basename "$PROGRAM")" = "PrinterPilot" ]; then rm -rf "$PROGRAM"; fi
mkdir -p "$PROGRAM" "$AGENTS" || { say "PrinterPilot" "Could not create the PrinterPilot folder."; exit 1; }
# ditto keeps the code signatures intact; --noqtn drops the download quarantine so the copied Python is not re-checked.
/usr/bin/ditto --noqtn "$PAYLOAD" "$PROGRAM" || { say "PrinterPilot" "Could not copy PrinterPilot's files."; exit 1; }
/usr/bin/xattr -cr "$PROGRAM" 2>/dev/null
chmod +x "$PROGRAM/bin/printerpilot-hub" "$PROGRAM/uninstall.sh"
sed "s|@PROGRAM@|$PROGRAM|g" "$PAYLOAD/$LABEL.plist" > "$PLIST"
chmod 644 "$PLIST"
if ! plutil -lint "$PLIST" >/dev/null; then say "PrinterPilot" "Could not set up the startup entry."; exit 1; fi

install_kernel
TOOLS_NOTE=""
case "$KERNEL_RESULT" in
  installed|current) TOOLS_NOTE=" The design tools are ready too.";;
  failed) TOOLS_NOTE=" The design tools could not be set up ($KERNEL_MSG) so Design will say so for now; open this app again to try again.";;
esac

if [ -e "$LEGACY" ]; then
  say "PrinterPilot" "Installed, but another PrinterPilot hub was already set up by hand on this Mac, so this one will stay idle.$TOOLS_NOTE"
  exit 0
fi
if [ -z "${PP_SKIP_LAUNCHCTL:-}" ]; then
  launchctl bootstrap "gui/$UID_N" "$PLIST" 2>/dev/null || launchctl kickstart -k "gui/$UID_N/$LABEL" 2>/dev/null
fi
say "PrinterPilot" "PrinterPilot is set up and running. Now open PrinterPilot on your iPhone, on the same Wi-Fi: it finds this Mac by itself. To remove it later, open this app again.$TOOLS_NOTE"
exit 0
