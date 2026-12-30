#!/usr/bin/env bash
# Does the UNIT TEST target compile? Answered in a minute, with no build slot.
#
# WHY THIS EXISTS, separately from typecheck_app_target.sh. The app target type-checked clean and the
# integrated test run still came back `** TEST FAILED **` with zero failing test cases -- because
# `PrinterPilotTests/CrashSenderTests.swift` would not compile ("'async' call in an autoclosure that
# does not support concurrency", three sites). A test target that does not build fails exactly like a
# test target that builds and fails, and it costs a full build slot to find out, on a machine where
# that queue has run to two hours.
#
# The two checks are not interchangeable. Check BOTH on every merge.
#
#   bash scripts/typecheck_test_target.sh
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

# `@testable import PrinterPilot` needs the app built as a module WITH testing enabled, so step one
# is to emit that module. This is also a second, stricter check on the app target than -typecheck.
files_of PrinterPilot > "$WORK/app.txt" || exit 2
"$SWIFTC" -emit-module -module-name PrinterPilot -enable-testing \
  -sdk "$SDK" -target "$TRIPLE" -emit-module-path "$WORK/PrinterPilot.swiftmodule" \
  @"$WORK/app.txt" 2> "$WORK/app.err"
if [ $? -ne 0 ]; then
  echo "FAILED: the app target does not build as a module."
  grep -E "error:" "$WORK/app.err" | grep -v "^ *|" | head -20
  exit 1
fi

# XCTest lives in the PLATFORM, not the SDK. Without this you get a wall of "cannot find
# XCTAssertEqual in scope", which is a missing search path and not a real error.
files_of PrinterPilotTests > "$WORK/tests.txt" || exit 2
"$SWIFTC" -typecheck -sdk "$SDK" -target "$TRIPLE" \
  -I "$WORK" -I "$PLATFORM/Developer/usr/lib" -F "$PLATFORM/Developer/Library/Frameworks" \
  @"$WORK/tests.txt" 2> "$WORK/tests.err"
rc=$?
if [ $rc -ne 0 ]; then
  echo "FAILED: the unit test target does not type-check (exit $rc)."
  grep -E "error:" "$WORK/tests.err" | grep -v "^ *|" | head -20
  exit 1
fi
echo "OK: the app module builds and the unit test target type-checks ($(wc -l < "$WORK/tests.txt" | tr -d ' ') test files, iOS $DEPTGT)."
