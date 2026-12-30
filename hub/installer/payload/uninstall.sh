#!/bin/bash
# Remove the PrinterPilot Mac hub. Installed at "~/Library/Application Support/PrinterPilot/uninstall.sh"; the app's
# "Remove" button runs it. Per-user: needs no administrator password.
#
# Usage: uninstall.sh [--dry-run]
#
# Side effects (real run): stops the hub and removes its LaunchAgent, the program folder and the design tools PrinterPilot installed. The hub stops answering
# on port 8095. Printers are NOT contacted.
#
# NEVER removed, only listed: the customer's PrinterPilot folder, print history and recordings, printer list, phone
# pairings, logs and the Keychain items. They are the customer's data, and a reinstall picks them straight back up.
set -u

LABEL="com.owlkaltd.printerpilot.hub"
PROGRAM="${PP_PROGRAM_DIR:-$HOME/Library/Application Support/PrinterPilot}"
PLIST="${PP_AGENT_DIR:-$HOME/Library/LaunchAgents}/$LABEL.plist"
DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1

echo "== PrinterPilot uninstall ($([ $DRY = 1 ] && echo dry-run || echo real run)) =="
echo "Program folder : $PROGRAM  ($([ -d "$PROGRAM" ] && echo present || echo absent))"
echo "LaunchAgent    : $PLIST  ($([ -e "$PLIST" ] && echo present || echo absent))"
# The design tools PrinterPilot installed (~700 MB). Regenerable, so removed with the program; but ONLY a folder that carries our
# receipt: a design engine somebody set up by hand in the same place is theirs and is never touched.
DATA="${PRINTERPILOT_DATA_DIR:-$HOME/.local/share/printerpilot}"
PACK="$DATA/cad-venv"
# THESE ARE TWO SEPARATE QUESTIONS AND MUST NOT SHARE ONE FLAG.
#
#   PACK_OURS  -- is `$PACK` itself ours? Only its `.pack` marker can say so, because the customer may have built a
#                 design engine by hand in that exact place and it is theirs.
#   STRAY_OURS -- is there a part-finished install beside it? Both sibling names are ours BY CONSTRUCTION: only
#                 `kernel_pack.install_bundled` ever creates them.
#
# One flag for both was wrong, and reviewed as wrong: a leftover sibling made `$PACK` count as ours, so a hand-made
# `cad-venv` sitting next to a crashed install got deleted and the listing called it "installed by PrinterPilot".
# Reachable without anything exotic -- a crashed install, then the customer builds their own, then they remove us.
#
# Why the siblings need covering at all: ownership used to be read from `$PACK/.pack` alone, so an install killed
# mid-copy (force quit, restart or power loss during the ~1 minute) left up to ~793 MB that no removal ever took --
# uninstall printed "absent" and "OK", and the directory stayed. `install_bundled`'s `finally` only runs while that
# process is alive, so nothing else is ever going to take them.
#
# Braces, not bare `||`, so the precedence is stated rather than inherited: EVERY alternative gates the assignment.
STRAY_INSTALLING="$DATA/cad-venv.installing"
STRAY_REPLACED="$DATA/cad-venv.replaced"
PACK_OURS=0
{ [ -f "$PACK/.pack/receipt.json" ] || [ -d "$PACK/.pack" ]; } && PACK_OURS=1
STRAY_OURS=0
{ [ -e "$STRAY_INSTALLING" ] || [ -e "$STRAY_REPLACED" ]; } && STRAY_OURS=1
# Is there anything of ours to remove at all? Used only for the "would also remove the design tools" wording.
OURS=0; { [ $PACK_OURS = 1 ] || [ $STRAY_OURS = 1 ]; } && OURS=1
if [ -d "$PACK" ]; then
  PACK_DESC="$([ $PACK_OURS = 1 ] && echo "installed by PrinterPilot" || echo "set up by hand, left alone")"
  [ $PACK_OURS = 0 ] && [ $STRAY_OURS = 1 ] && PACK_DESC="$PACK_DESC (a part-finished install beside it will be removed)"
elif [ $STRAY_OURS = 1 ]; then
  PACK_DESC="absent, but a part-finished install is here and will be removed"
else
  PACK_DESC="absent"
fi
echo "Design tools   : $PACK  ($PACK_DESC)"

if [ $DRY = 1 ]; then
  echo "[dry-run] would stop the hub, remove the LaunchAgent and the program folder$([ $OURS = 1 ] && echo ", and the installed design tools")"
else
  [ -z "${PP_SKIP_LAUNCHCTL:-}" ] && launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
  rm -f "$PLIST"
  # `$PACK` goes ONLY on its own marker. The siblings go whenever they exist, which is independent of `$PACK`.
  if [ $PACK_OURS = 1 ]; then rm -rf "$PACK"; fi
  if [ $STRAY_OURS = 1 ]; then rm -rf "$STRAY_INSTALLING" "$STRAY_REPLACED"; fi
  # Only ever remove a folder that is ours (it carries our marker): a wrong PP_PROGRAM_DIR must not become rm -rf.
  if [ -f "$PROGRAM/VERSION" ] && [ "$(basename "$PROGRAM")" = "PrinterPilot" ]; then
    rm -rf "$PROGRAM"
  fi
  # The siblings are checked HERE TOO, not just removed above. The teardown contract is that the final step proves
  # the thing is gone, and a verification that only looks at `$PACK` would have passed on the very case that
  # stranded 793 MB.
  if [ -e "$PLIST" ] || [ -d "$PROGRAM" ] \
     || { [ $PACK_OURS = 1 ] && [ -e "$PACK" ]; } \
     || { [ $STRAY_OURS = 1 ] && { [ -e "$STRAY_INSTALLING" ] || [ -e "$STRAY_REPLACED" ]; }; }; then
    echo "FAIL: the hub's LaunchAgent, program folder or installed design tools are still there"
    exit 1
  fi
  echo "OK: PrinterPilot's hub is removed."
fi

echo
echo "Left in place on purpose (your data; delete by hand only if you want it gone):"
echo "  Your PrinterPilot folder  : ${PRINTERPILOT_FOLDER_DIR:-$HOME/Documents/PrinterPilot}"
echo "  Print history, recordings : ${PRINTERPILOT_DATA_DIR:-$HOME/.local/share/printerpilot}"
echo "  Printers and phone pairing: ${PRINTERPILOT_CONFIG_DIR:-$HOME/.config/printerpilot}"
echo "  Log                       : $HOME/Library/Logs/PrinterPilot"
echo "  Keychain items            : service 'printerpilot-hub' (your printers' passwords and this Mac's phone-pairing key;"
echo "                              deleting the key un-pairs every phone)"
exit 0
