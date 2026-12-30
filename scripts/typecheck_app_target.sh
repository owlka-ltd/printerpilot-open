#!/bin/bash
# Type-check the WHOLE PrinterPilot app target, with no build slot and no simulator.
#
# WHY THIS EXISTS. `app/crash-reporting` added a top-level `JSONValue` while
# `PrinterPilot/Hub/HubModels.swift` had declared a top-level `JSONValue` for months. Two top-level types of
# one name in one module make EVERY use of that name ambiguous, so the target stopped compiling -- with
# errors in `HubModels.swift`, `PrinterCommandModel.swift` and `ConsoleView.swift`, none of which the branch
# touched.
#
# THE AUTHOR HAD TYPE-CHECKED, AND IT COULD NOT HAVE FOUND THIS. The check was `swiftc -typecheck` on the
# three new files on their own. A name collision does not exist within a file; it exists relative to the
# other files in the module. A per-file check cannot answer the question, so running it and getting silence
# is not evidence -- which is exactly the shape of false green this repo keeps paying for.
#
# This takes about a minute, needs no build arbiter slot, and is the cheapest check that CAN see a collision.
# It is NOT a substitute for running the tests: it compiles types and never executes anything.
#
# Usage: scripts/typecheck_app_target.sh [extra swiftc args...]
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 2

# THE DEPLOYMENT TARGET IS READ FROM THE PROJECT, NEVER TYPED IN. Guessing it wrong is worse than not
# running this: ios17.0 against an iOS 26 codebase produces a page of bogus "only available in iOS 26"
# errors that have nothing to do with whatever you are checking, and chasing those costs more than the
# collision would have.
TARGET_OS="$(grep -m1 -oE 'IPHONEOS_DEPLOYMENT_TARGET = [0-9.]+' PrinterPilot.xcodeproj/project.pbxproj \
             | grep -oE '[0-9.]+')"
if [ -z "${TARGET_OS:-}" ]; then
    echo "REFUSED: could not read IPHONEOS_DEPLOYMENT_TARGET from the project. Not guessing." >&2
    exit 2
fi

SDK="$(xcrun --sdk iphonesimulator --show-sdk-path)" || exit 2
SWIFTC="$(xcrun -f swiftc)" || exit 2

# The file list comes from the target's OWN compile-sources phase, not from `find`. A file on disk that
# nobody registered is not in the target and must not be type-checked as though it were -- and the opposite
# case is the `ThemeTests.swift` failure, where a committed file had never once executed because it was
# missing from the phase. This list is the truth about what ships.
FILES="$(ruby -e '
require "xcodeproj"
t = Xcodeproj::Project.open("PrinterPilot.xcodeproj").targets.find { |x| x.name == "PrinterPilot" }
abort("no PrinterPilot target") unless t
puts t.source_build_phase.files.map { |f| f.file_ref && f.file_ref.real_path }
       .compact.map(&:to_s).select { |p| p.end_with?(".swift") }
')" || exit 2

COUNT="$(printf '%s\n' "$FILES" | grep -c '\.swift$')"
[ "$COUNT" -gt 0 ] || { echo "REFUSED: the compile-sources phase listed no Swift files." >&2; exit 2; }

echo "type-checking $COUNT Swift files, target arm64-apple-ios${TARGET_OS}-simulator"
# shellcheck disable=SC2086
"$SWIFTC" -typecheck -sdk "$SDK" -target "arm64-apple-ios${TARGET_OS}-simulator" "$@" $FILES
RC=$?
if [ "$RC" = "0" ]; then
    echo "OK: the whole app target type-checks."
else
    echo "FAILED: the app target does not type-check (exit $RC). Errors are above, in full."
fi
exit $RC
