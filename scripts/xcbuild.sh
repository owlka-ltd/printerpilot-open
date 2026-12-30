#!/bin/bash
# xcbuild.sh — run an xcodebuild and REFUSE to report success without a terminal verdict.
#
# WHY THIS EXISTS. Three separate agents reported a green Swift result that was not one. The shape is always the
# same and it is not an agent being careless, it is the shell behaving as specified:
#
#   1. The build arbiter shim (`~/.local/bin/xcodebuild`) caps heavy builds
#      at TWO concurrent and REFUSES a caller that waits more than 600 s, exiting 75 and printing
#      `[build-arb] ERROR: gave up waiting for a build slot after 600s`.
#   2. The caller writes `xcodebuild … | tail -30`, and a pipeline's exit status is the LAST command's. `tail`
#      succeeds. So `$?` is 0.
#   3. `tail -30` of a refusal contains no `** TEST FAILED **` either, so a grep for failure finds nothing.
#
# Exit 0 and no visible failure reads as success. One agent then ran a MUTATION against a baseline that had
# never executed and compared the two, which is worse than no evidence because it looks like evidence.
#
# THE RULE THIS ENFORCES: a build has only three honest outcomes — a terminal verdict, a refused slot, or
# something we cannot classify — and the third must never be silent. There is no spelling of a pipeline that
# makes `$?` tell the truth, so the verdict has to come from the LOG.
#
# Usage:  scripts/xcbuild.sh <logfile> <xcodebuild args...>
#   e.g.  scripts/xcbuild.sh /tmp/b12.log test -project PrinterPilot.xcodeproj -scheme PrinterPilot \
#             -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
#             -derivedDataPath /tmp/my-own-dd -only-testing:PrinterPilotTests
#
# Exit codes:  0 succeeded · 1 failed · 75 refused a slot (RETRY, this is not a code failure) · 2 unclassifiable
#
# The WHOLE log is kept, never tailed into oblivion: the assertion text that explains a failure is in the
# middle of it, and an agent that tails the end cannot tell you which test broke or why.
set -uo pipefail

if [ $# -lt 2 ]; then
    echo "usage: $0 <logfile> <xcodebuild args...>" >&2
    exit 2
fi
LOG="$1"; shift

# A PRIVATE derivedDataPath is not optional. A shared one has produced false greens on this machine
# repeatedly: a stale binary passes a test whose source was changed, and a revert-check then proves nothing.
case " $* " in
    *" -derivedDataPath "*) : ;;
    *) echo "REFUSED: pass -derivedDataPath, and make it yours alone. A shared DerivedData is how a revert-check comes back green against a stale build." >&2
       exit 2 ;;
esac

: > "$LOG"
xcodebuild "$@" >> "$LOG" 2>&1
RAW=$?

# The arbiter's refusal, checked FIRST: it is the outcome most likely to be mistaken for a result.
if grep -q "gave up waiting for a build slot" "$LOG" || [ "$RAW" = "75" ]; then
    echo "REFUSED A SLOT after waiting (raw exit $RAW). This is NOT a code failure — retry later."
    echo "  log: $LOG"
    exit 75
fi

# BEING KILLED IS NOT A CODE FAILURE EITHER, and this wrapper did not know that until then. 143 is SIGTERM
# (128+15) and 130 is SIGINT; xcodebuild prints `** BUILD INTERRUPTED **`. Several sessions share this Mac and any
# of them can signal the process — a stray `pkill -x xcodebuild` killed the user's release CI for build 173
# sixty-eight minutes in, and at 06:38 today the same thing killed build 12's suite two minutes in.
# `build_and_upload.sh` already learned this and reports 75; this wrapper was returning 2 (unclassifiable), which
# stopped the ship pipeline dead instead of retrying it. Same lesson, two files, and only one of them had it.
if [ "$RAW" = "143" ] || [ "$RAW" = "130" ] || grep -q "^\*\* BUILD INTERRUPTED \*\*" "$LOG"; then
    echo "KILLED (raw exit $RAW), not failed — another process on this Mac signalled xcodebuild."
    echo "  Nothing is wrong with the code. Retry, exactly as for a refused slot."
    echo "  log: $LOG"
    exit 75
fi

SUCC=$(grep -c "^\*\* \(TEST\|BUILD\) SUCCEEDED \*\*" "$LOG" || true)
FAIL=$(grep -c "^\*\* \(TEST\|BUILD\) FAILED \*\*" "$LOG" || true)

if [ "$FAIL" -gt 0 ]; then
    echo "FAILED (raw exit $RAW)"
    grep -E "^Test Case .* failed|\.swift:[0-9]+: error|error: " "$LOG" | head -20
    echo "  full log: $LOG"
    exit 1
fi

if [ "$SUCC" -gt 0 ]; then
    grep -E "Executed [0-9]+ test" "$LOG" | tail -2
    echo "SUCCEEDED (raw exit $RAW)"
    echo "  full log: $LOG"
    exit 0
fi

# No verdict either way. THIS is the case that used to pass for success.
echo "UNCLASSIFIABLE: no '** TEST/BUILD SUCCEEDED **' and no '** TEST/BUILD FAILED **' in the log."
echo "  raw exit was $RAW, which on its own means nothing — a pipeline or a refused slot can both give 0."
echo "  Do NOT treat this as green. Read the log: $LOG"
tail -15 "$LOG"
exit 2
