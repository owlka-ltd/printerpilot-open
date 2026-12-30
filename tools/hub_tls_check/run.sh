#!/bin/bash
# The app's own certificate check against the hub's own encrypted door, over real TLS, on this Mac. No simulator, no Xcode
# build, no live hub: a throwaway hub on 127.0.0.1 with its own data folder. A unit test cannot do this (its requests are
# stubbed, so no certificate is ever shown). The little app carries the same App Transport Security exception as PrinterPilot.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${PY:-hub/.venv/bin/python}"
W="$(mktemp -d)"; trap 'kill "${HUB:-}" 2>/dev/null || true; rm -rf "$W"' EXIT
A="$W/Check.app/Contents"; mkdir -p "$A/MacOS" "$W/config"
cat > "$A/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>com.owlkaltd.printerpilot.tls-check</string>
<key>CFBundleExecutable</key><string>Check</string><key>CFBundlePackageType</key><string>APPL</string>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
xcrun swiftc -swift-version 5 -o "$A/MacOS/Check" PrinterPilot/Shared/HubTLS.swift PrinterPilot/Shared/SharedKeychain.swift \
  PrinterPilot/Hub/HubIdentityCheck.swift tools/hub_tls_check/main.swift
PRINTERPILOT_CONFIG_DIR="$W/config" "$PY" tools/hub_tls_check/serve.py > "$W/where" 2> "$W/hub.log" & HUB=$!
for _ in $(seq 100); do [ -s "$W/where" ] && break; sleep 0.1; done
[ -s "$W/where" ] || { cat "$W/hub.log"; exit 1; }
"$A/MacOS/Check" $(cat "$W/where")
