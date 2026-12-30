#!/usr/bin/env bash
# Does the UI TEST target compile? Answered in well under a minute, with no build slot.
#
# WHY THIS EXISTS, as a THIRD check beside typecheck_app_target.sh and typecheck_test_target.sh. The
# UI test target is built by `xcodebuild test` whatever `-only-testing:` names, so one compile error
# in it turns every unit-test run into `** TEST FAILED **` with no failing test case to point at --
# and costs a full build slot to discover, on a Mac whose build queue has run to two hours. It is
# also the target that went unnoticed-broken for a day (memory: "ONE target green looks exactly like
# ALL targets green").
#
# It is cheap because the UI tests import only XCTest and UIKit -- never `@testable import
# PrinterPilot` -- so the app module does not have to be emitted first. If a UI test ever does import
# the app module this script will say so rather than quietly passing.
#
# Check ALL THREE on every merge.
#
#   bash scripts/typecheck_uitest_target.sh
#
# Exit 0 if it type-checks. Non-zero otherwise, with the real errors printed.

set -uo pipefail
cd "$(dirname "$0")/.."

SWIFTC="$(xcrun -f swiftc)"
SDK="$(xcrun --sdk iphonesimulator --show-sdk-path)"
PLATFORM="$(xcrun --sdk iphonesimulator --show-sdk-platform-path)"

# The deployment target is READ FROM THE PROJECT, never passed in. Guessing it produces a wall of
# "only available in iOS 26.0 or newer" errors that have nothing to do with the code -- which cost
# a round of investigation the first time.
DEPTGT="$(ruby -e '
require "xcodeproj"
pr = Xcodeproj::Project.open("PrinterPilot.xcodeproj")
t = pr.targets.find { |x| x.name == "PrinterPilot" }
v = t.build_configurations.first.build_settings["IPHONEOS_DEPLOYMENT_TARGET"] ||
    pr.build_configurations.first.build_settings["IPHONEOS_DEPLOYMENT_TARGET"]
print v
')"
[ -n "$DEPTGT" ] || { echo "could not read IPHONEOS_DEPLOYMENT_TARGET from the project"; exit 2; }
TRIPLE="arm64-apple-ios${DEPTGT}-simulator"

files_of() {
  ruby -e '
    require "xcodeproj"
    pr = Xcodeproj::Project.open("PrinterPilot.xcodeproj")
    t = pr.targets.find { |x| x.name == ARGV[0] }
    abort("no target #{ARGV[0]}") unless t
    puts t.source_build_phase.files.map { |f| f.file_ref&.real_path }.compact
             .select { |p| p.to_s.end_with?(".swift") }
  ' "$1"
}

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

files_of PrinterPilotUITests > "$WORK/ui.txt" || exit 2
if grep -l "@testable import PrinterPilot" $(cat "$WORK/ui.txt") 2>/dev/null | head -1 | grep -q .; then
  echo "FAILED: a UI test imports the app module, which this cheap check cannot provide."
  echo "Add the -emit-module step from typecheck_test_target.sh, or keep UI tests free of it."
  exit 2
fi

# XCTest lives in the PLATFORM, not the SDK. Without this you get a wall of "cannot find
# XCTAssertEqual in scope", which is a missing search path and not a real error.
"$SWIFTC" -typecheck -sdk "$SDK" -target "$TRIPLE" \
  -I "$PLATFORM/Developer/usr/lib" -F "$PLATFORM/Developer/Library/Frameworks" \
  @"$WORK/ui.txt" 2> "$WORK/ui.err"
rc=$?
if [ $rc -ne 0 ]; then
  echo "FAILED: the UI test target does not type-check (exit $rc)."
  grep -E "error:" "$WORK/ui.err" | grep -v "^ *|" | head -20
  exit 1
fi
echo "OK: the UI test target type-checks ($(wc -l < "$WORK/ui.txt" | tr -d ' ') test files, iOS $DEPTGT)."
