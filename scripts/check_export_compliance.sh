#!/usr/bin/env bash
# Is the export-compliance answer in Info.plist still the right answer?
#
# WHY THIS EXISTS. Build 4 uploaded, validated, and showed as VALID in App Store Connect, and never
# appeared in TestFlight. The reason was `usesNonExemptEncryption: null` -- "Missing Compliance". Builds
# 1, 2 and 3 all read `false` because someone had answered the question by hand, in the web UI, once per
# build. Nothing in the repo recorded that, so the answer was one forgotten click away from costing a
# day. `ITSAppUsesNonExemptEncryption` is now in `PrinterPilot/Info.plist` and the answer ships with the
# build.
#
# AND WHY IT IS A CHECK RATHER THAN JUST A KEY. `false` is a DECLARATION TO APPLE under US export rules,
# not a build setting, so it has to stay true of the app as the app changes.
#
# WHAT THE RIGHT QUESTION IS, which this guard got wrong on its first day. It refused the moment the app
# touched cryptography at all, and the relay merge therefore blocked build 6 for a reason that was not a
# reason. Apple's own documentation for this key: set it to NO if the app "doesn't use encryption, or if
# it only uses forms of encryption that are exempt", and "the use of encryption that's built into the
# operating system -- for example, when your app makes HTTPS connections using URLSession -- is exempt
# from export documentation upload requirements, whereas the use of PROPRIETARY encryption is not."
#   https://developer.apple.com/documentation/bundleresources/information-property-list/itsappusesnonexemptencryption
#
# So the line is OS-PROVIDED versus PROPRIETARY, not crypto versus no crypto. The relay seals every request with
# Curve25519 and ChaCha20-Poly1305 -- entirely through CryptoKit, which is part of iOS. That is the exempt side of
# Apple's own sentence, and the user took that decision with the costs of both answers in front of him.
#
# WHAT THIS NOW REFUSES: the app gaining cryptography that is NOT the operating system's -- a third-party
# crypto library, a bundled binary that carries one, or a dependency nobody has looked at. That is the
# change that would make `false` false, and it is the change this guard exists to catch.
#
# HONEST GAP, stated because the output would otherwise overclaim: this cannot see cryptography written
# by hand out of arithmetic. It checks what is IMPORTED and what is LINKED. Nothing in a grep can
# recognise a hand-rolled cipher, and a check that implied otherwise would be worse than this one.
set -uo pipefail

cd "$(dirname "$0")/.."
PLIST="PrinterPilot/Info.plist"
# OUR OWN LOCAL SWIFT PACKAGES. Their sources are the app's own code, compiled into the same binary, so they are searched
# exactly like the two app trees (below, for a crypto library that is not the operating system's) instead of being refused
# for being a package. `ios/ClaudeTabUI` is the chat and top bar the apps that share it share; it imports no cryptography
# at all. A package qualifies only while its own Package.swift pulls in NO further package: anything it depended on would
# be third-party code nobody here has looked at, and that still fails.
OWN_PACKAGES=(ios/ClaudeTabUI)
SRC_DIRS=(PrinterPilot PrinterPilotShare)
for pkg in "${OWN_PACKAGES[@]}"; do SRC_DIRS+=("$pkg/Sources"); done

# THE FILE, BEFORE THE KEY. A review found this failing OPEN: PlistBuddy writes "File Doesn't Exist,
# Will Create" to STDOUT, not stderr, so `2>/dev/null || echo MISSING` captured that sentence instead of
# the word, nothing matched "MISSING", and the script fell through to its success branch and reported
# "declared deliberately" about a file that was not there.
[ -f "$PLIST" ] || { echo "FAIL: $PLIST does not exist, so there is no declaration to check." >&2; exit 1; }

# AND THE DIRECTORIES, BEFORE THE SEARCH. The same review found the other fail-open: with a target
# directory renamed or absent, grep's error was swallowed, no hits were found, and the guard passed
# while having looked at nothing. A check that cannot tell "I found no encryption" from "I searched
# nowhere" is worse than no check, because it reports the same reassuring sentence either way.
for d in "${SRC_DIRS[@]}"; do
  [ -d "$d" ] || { echo "FAIL: $d is not a directory; refusing to report on a search that did not happen." >&2; exit 1; }
done

answer=$(/usr/libexec/PlistBuddy -c "Print :ITSAppUsesNonExemptEncryption" "$PLIST" 2>/dev/null || true)
answer=$(printf '%s' "$answer" | tr -d '[:space:]')
# Only the two answers Apple accepts. Anything else -- empty, a PlistBuddy sentence, a typo -- is not a
# declaration, and must not be waved through as one.
case "$answer" in
  true|false) : ;;
  *) answer="MISSING" ;;
esac
if [ "$answer" = "MISSING" ]; then
  cat >&2 <<'EOF'
FAIL: PrinterPilot/Info.plist has no ITSAppUsesNonExemptEncryption.

Without it, App Store Connect marks the build "Missing Compliance" and TestFlight
will NOT offer it to a tester, however valid the build is. That is what happened
to build 4. Add the key with the answer that is true of this build.
EOF
  exit 1
fi

# A `true` declaration is the non-exempt answer and needs an App Encryption Declaration filed in App
# Store Connect, which nothing here can see. Say so and stop rather than checking the exempt case
# against a build that is not claiming it.
if [ "$answer" = "true" ]; then
  echo "export compliance: ITSAppUsesNonExemptEncryption = true (non-exempt, declared deliberately)."
  echo "  This needs an App Encryption Declaration in App Store Connect, and an annual"
  echo "  self-classification report. Neither is visible from here -- confirm both exist."
  exit 0
fi

# --- the exempt claim, checked -------------------------------------------------
# Cryptography the app performs through the OPERATING SYSTEM. Informational only: finding these is the
# expected, exempt case, and printing them is what makes the declaration auditable from a build log.
APPLE_CRYPTO='import CryptoKit|import CommonCrypto|ChaChaPoly|Curve25519|AES\.(GCM|CBC)|SymmetricKey|CCCrypt|SecKeyCreate(Encrypted|Signature)'
apple_hits=$(grep -rlE "$APPLE_CRYPTO" "${SRC_DIRS[@]}" --include='*.swift' 2>/dev/null | sort || true)

# Cryptography that would NOT be the operating system's. Every name here is a crypto implementation that
# ships INSIDE an app rather than inside iOS -- including `swift-crypto` (`import Crypto`), which is
# Apple's but is still a bundled library and not the system framework, so it deserves a human look
# rather than a silent pass.
#
# THE SHAPE OF AN IMPORT LINE IS WIDER THAN IT LOOKS, and a review found the first version of this
# anchored so tightly to `import X<end of line>` that `import CryptoSwift // note`,
# `@_implementationOnly import CryptoSwift` and `import struct CryptoSwift.AES` all slipped past. So:
# any number of leading attributes, an optional declaration keyword, and the module name ending at a
# dot, a space, a comment or the end of the line.
_ATTR='(@[A-Za-z_][A-Za-z0-9_]*([[:space:]]*\([^)]*\))?[[:space:]]+)*'
_DECL='(struct|class|enum|protocol|func|var|let|typealias)[[:space:]]+'
_MODS='CryptoSwift|Sodium|Clibsodium|SwiftSodium|OpenSSL|BoringSSL|COpenSSL|RNCryptor|Themis|SwiftyRSA'
_MODS="$_MODS"'|CryptorECC|TweetNacl|Curve25519Kit|Crypto|_CryptoExtras|secp256k1|Libgcrypt|NaCl'
FOREIGN_CRYPTO="^[[:space:]]*${_ATTR}import[[:space:]]+(${_DECL})?(${_MODS})([.[:space:];/]|\$)"
foreign=$(grep -rnE "$FOREIGN_CRYPTO" "${SRC_DIRS[@]}" --include='*.swift' | sort || true)

# Anything LINKED, because Apple's sentence is explicit that the declaration covers "any third-party
# libraries it links against". PrinterPilot has no dependencies at all today -- no Package.resolved, no
# package reference in the project, no CocoaPods, no Carthage, no bundled binary -- so this is a real
# invariant rather than a hopeful one.
#
# THE SEARCH IS `find`, NOT `git ls-files`, and a review changed it: `git ls-files` sees only TRACKED
# files, so a framework dropped into the project and not yet committed would pass while the output said
# "no bundled binary". It also made the check depend on being inside a git work tree -- an exported
# tarball would have reported, reassuringly, on a search of nothing. That is the identical fail-open this
# script's header describes being fixed once already for SRC_DIRS.
#
# AND IT IS SCOPED TO WHAT SHIPS IN THE APP -- the two source trees and the project file, whose existence
# is asserted above. Deliberately not the whole repo: `hub/` is Python that runs on the customer's Mac
# and contains compiled wheels with `.so` files, none of which are inside the iOS binary this declaration
# is about. A repo-wide scan would fire on those on day one, and a check that is always red is a check
# that has been switched off by its own output.
PROJ="PrinterPilot.xcodeproj/project.pbxproj"
[ -f "$PROJ" ] || { echo "FAIL: $PROJ is missing; cannot tell whether the app links a package." >&2; exit 1; }

# CHECKED_DEPENDENCIES is the escape hatch, and it is deliberately a LIST OF PATH PREFIXES rather than a
# switch: adding a dependency means adding one line saying it was looked at, which is cheap, whereas a
# blanket "ignore dependencies" flag would quietly restore the hole. A prefix rather than a filename so
# that one line covers a `.framework`, which is a directory of many files. Empty today.
CHECKED_DEPENDENCIES=()

found=$(find "${SRC_DIRS[@]}" "$PROJ" \
          \( -name 'Package.resolved' -o -name 'Package.swift' -o -name 'Podfile' -o -name 'Cartfile' \
             -o -name '*.framework' -o -name '*.xcframework' -o -name '*.a' -o -name '*.dylib' \
             -o -name '*.so' -o -name '*.bundle' \) -print 2>/dev/null | sort)
# Manifests Xcode reads from outside those trees: the repo root, and SwiftPM's own resolved file.
for f in Package.swift Package.resolved Podfile Cartfile \
         "PrinterPilot.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"; do
  [ -e "$f" ] && found+="$f"$'\n'
done

deps=""
while IFS= read -r f; do
  [ -n "$f" ] || continue
  skip=0
  for ok in ${CHECKED_DEPENDENCIES+"${CHECKED_DEPENDENCIES[@]}"}; do
    case "$f" in "$ok"*) skip=1 ;; esac
  done
  [ "$skip" -eq 0 ] && deps+="$f"$'\n'
done <<EOF
$found
EOF
deps=$(printf '%s' "$deps" | sed '/^$/d')

# A package reference inside the project file links a library without adding any of the files above.
pkgrefs=""
grep -qE 'XCRemoteSwiftPackageReference' "$PROJ" && pkgrefs+="a remote package (XCRemoteSwiftPackageReference) in $PROJ"$'\n'
while IFS= read -r rel; do
  [ -n "$rel" ] || continue
  own=0
  for pkg in "${OWN_PACKAGES[@]}"; do [ "$rel" = "$pkg" ] && own=1; done
  if [ "$own" -eq 0 ]; then
    pkgrefs+="a local package that is not one of ours: $rel"$'\n'
  elif [ ! -f "$rel/Package.swift" ]; then
    pkgrefs+="our package $rel has no Package.swift to check"$'\n'
  elif grep -qE '\.package\(' "$rel/Package.swift"; then
    pkgrefs+="our package $rel depends on another package (.package( in its Package.swift)"$'\n'
  fi
done < <(grep -E 'relativePath = ' "$PROJ" | sed -E 's/.*relativePath = "?([^";]+)"?;.*/\1/' | sort -u)
pkgrefs=$(printf '%s' "$pkgrefs" | sed '/^$/d')
# A workspace can attach a package that the project file never mentions, and this script does not read
# one. There is no .xcworkspace today, so rather than claim a check it does not do, it refuses if one
# appears and asks for a look.
workspaces=$(find . -maxdepth 1 -name '*.xcworkspace' -print 2>/dev/null | sort)

if [ -n "$foreign" ] || [ -n "$deps" ] || [ -n "$pkgrefs" ] || [ -n "$workspaces" ]; then
  {
    echo "FAIL: Info.plist declares ITSAppUsesNonExemptEncryption = false, which claims the app"
    echo "uses only the encryption built into iOS. That claim no longer holds on its face:"
    echo
    [ -n "$foreign" ] && { echo "  a crypto library that is not the operating system's is imported:"
                           echo "$foreign" | sed 's/^/      /'; echo; }
    [ -n "$deps" ]    && { echo "  a third-party dependency or bundled binary is present:"
                           echo "$deps" | sed 's/^/      /'
                           echo "      (if it carries no proprietary crypto, add its path to"
                           echo "       CHECKED_DEPENDENCIES in this script, with a comment saying who"
                           echo "       checked and what they found)"; echo; }
    [ -n "$pkgrefs" ] && { echo "  the Xcode project links a Swift package nobody here has checked:"
                           echo "$pkgrefs" | sed 's/^/      /'; echo; }
    [ -n "$workspaces" ] && { echo "  an Xcode workspace has appeared, and this check does not read one:"
                              echo "$workspaces" | sed 's/^/      /'
                              echo "      (a workspace can attach a package the project file never"
                              echo "       mentions, so this needs a human look rather than a pass)"; echo; }
    echo "Apple's rule is OS-provided encryption is exempt, proprietary encryption is not."
    echo "Settle which this is before building: a wrong answer here is a declaration to Apple"
    echo "under US export rules, and it is the user's to give, not a default to inherit."
  } >&2
  exit 1
fi

echo "export compliance: ITSAppUsesNonExemptEncryption = false"
if [ -n "$apple_hits" ]; then
  echo "  the app encrypts, entirely through iOS's own CryptoKit -- Apple's exempt case:"
  echo "$apple_hits" | sed 's/^/      /'
else
  echo "  the app performs no encryption of its own"
fi
echo "  no third-party crypto library imported, no Swift package linked but our own (${OWN_PACKAGES[*]}), and no framework,"
echo "  library or bundle inside ${SRC_DIRS[*]} or the project file."
echo "  (this checks what is IMPORTED and what is PRESENT as a dependency; it cannot see a"
echo "   cipher written by hand out of arithmetic, and it does not read an Xcode workspace)"
