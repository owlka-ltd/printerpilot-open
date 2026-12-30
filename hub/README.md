# PrinterPilot Hub

API contract: `docs/HUB-API-CONTRACT.md`.

```
python3.11 -m venv hub/.venv && hub/.venv/bin/pip install -r hub/requirements.txt   # suite green on 3.11.14 and 3.14.6
cd hub
.venv/bin/python -m pytest                       # unit tests, no printer needed
# The whole suite, one file per process (one pytest over every file grows past 2 GB):
.venv/bin/python scripts/run_tests_chunked.py --hub-only    # -j 4 files at a time; -k cad for a subset
# The mesh and design-engine tests SKIP unless PRINTERPILOT_CAD_PYTHON names an interpreter that has them (a separate
# environment: see the top of requirements-cad.txt). A plain run is green with those files skipped unless you add -rs.
# REQUIRE_CAD=1 makes a missing tool a failure instead of a skip.
# A customer's Mac gets that environment from the Mac installer, which bundles it (docs/KERNEL-PACK.md), built by
# installer/build_cad_kernel.sh and placed at <data dir>/cad-venv by installer/app/install.sh. Nothing is fetched at run time.
.venv/bin/python -m printerpilot_hub pair-app    # prints an app token ONCE, stores only its hash
.venv/bin/python -m printerpilot_hub add --family moonraker --host <host> --name "SV08 Max"
.venv/bin/python -m printerpilot_hub add --family bambu --host <ip> --serial <serial> --access-code-prompt
.venv/bin/python -m printerpilot_hub run         # port 8095
.venv/bin/python -m printerpilot_hub crashes     # crash/hang reports the phone sent; --id <id> for one in full
PP_SV08_HOST=<host> PP_U1_HOST=<host> .venv/bin/python scripts/smoke_readonly.py   # live, read-only
```

## Windows: CAD (slice W7)

The design kernel for x86_64 Windows is built by `installer/build_cad_kernel_windows.ps1` from `requirements-cad-windows.lock` and installed
to `<data dir>\cad-venv` by `python -m printerpilot_hub.cad.kernel_pack install`. Designs the AI writes (and mesh work) run in an AppContainer
with no capabilities inside a Job Object (`cad/winsandbox.py`); if that cannot be set up, nothing runs. The Windows CI job `cad`
(`which = cad`) proves it with `scripts/windows_cad_smoke.py`. See `docs/KERNEL-PACK.md`.

## Windows: the network, staying awake, the Recycle Bin (slice W4)

On Windows the hub announces `_printerpilot._tcp` under the PC's name on the real LAN adapter, asks Windows not to sleep while a
printer is printing or paused or the relay has a paired phone (`awake.py`), reconnects the relay when the PC wakes (`awake.watch_for_resume`
-> `RelayClient.nudge`), and says in `GET /v1/health` under `lan` whether Windows Firewall keeps phones out (`firewall.py`; it never
changes a rule). A delete goes to the Recycle Bin or is refused (`winshell.py`). Switches for a test hub on a PC you use:
`PRINTERPILOT_NO_STAY_AWAKE=1`, `PRINTERPILOT_NO_FIREWALL_CHECK=1`, `PRINTERPILOT_NO_BONJOUR=1`. On a Mac none of this runs.

## The full-power chat and its safety check (`hub/gate`)

The full-power chat engine runs only using the local Claude CLI (the Claude Code already signed in on this Mac; the hub never asks for an API key). The agent engine (`chat/agent_engine.py`) runs only behind `printerpilot-gate`, a PreToolUse hook built from Owlka's approval crates, included in `gate/vendor` (`cd hub/gate && CARGO_TARGET_DIR=target cargo build
--release --locked`, which leaves it at `hub/gate/target/release/printerpilot-gate`). The hub looks for it at `$PRINTERPILOT_GATE_BIN`, then `<install>/bin/` (the app bundle, `installer/build_app.sh` builds and signs it), then `~/.local/share/printerpilot/bin/` (a Mac running from source: copy the built binary there). With none, or one failing
`printerpilot-gate self-test`, the chat uses the step-by-step assistant and the log says why. `CUSTOMER_AGENT_CHAT` in `agent_engine.py` is the customer switch; it is ON, so every hub with a working gate gets the full-power chat. The full-power engine runs only using the local Claude CLI (the `claude` program signed in on that computer); any other AI provider
gets the step-by-step assistant.

## Installing on a customer's Mac (no terminal, no password)

`hub/installer/build_app.sh` builds `PrinterPilot-<version>.dmg`: a **Developer ID-signed, notarised, stapled** DMG holding
`PrinterPilot Hub.app` (signed with the Owlka Ltd identity chosen by the desktop app's `devid-identity.sh`, notarised with its
ASC key). Double-click the app: it copies a bundled Python 3.11, the hub's pinned libraries and the hub into
`~/Library/Application Support/PrinterPilot`, writes a per-user LaunchAgent `com.owlkaltd.printerpilot.hub`, and starts it.
Open the app again (same version) to be offered "Remove it"; a different version replaces the program. Customer data is never
touched. The iPhone then finds the Mac over Bonjour and the first signed-in phone claims it.
`hub/installer/verify_app.sh <dmg>` mounts a built DMG and runs the real app against a throwaway home (no real `~/Library`,
no `launchctl`, no Keychain, no port 8095). Apple silicon only. `--no-sign` builds an unsigned DMG. Never touches
`com.example.printerpilot-hub`: on a Mac that has that hand-made agent the installed hub stays idle rather than fight it
for port 8095. (An earlier `.pkg` route, which needs a Developer ID *Installer* certificate, is in git history at af13d1c.)

Crash reporting: the app collects its own crashes and hangs from **MetricKit** (part of iOS; no Sentry,
no Crashlytics, no SDK) and posts them to `POST /v1/crashes`. They are stored in
`crashes.sqlite` beside the print records and **never leave this Mac**. `crashes` above reads them with no
token and no running hub, which matters because "the hub was down" is a normal thing to be explaining.
See `crashes.py` and the API contract.

Safety model, in one paragraph: drivers expose read-only status/camera/file methods plus a single
`send()`; only `executor.py` calls `send()`. The executor refuses on kill switch (503), re-reads the
printer's live state and refuses on mismatch (409), lets only the printer-safety allowlist through
mid-print, and otherwise demands a single-use 60 s confirm token bound to printer + action + args +
state (428). `FIRMWARE_RESTART`, `RESTART` and `M112` always need a token. Every attempt is appended
to `~/.local/share/printerpilot/audit.jsonl`. Kill switch files: `~/.claude/kill_switch_printerpilot`
and `~/.claude/kill_switch`.

Config: `~/.config/printerpilot/printers.json` (no secrets). Credentials: macOS Keychain, service
`printerpilot-hub`, account = printer id. Override dirs for tests with `PRINTERPILOT_DATA_DIR`,
`PRINTERPILOT_CONFIG_DIR`, `PRINTERPILOT_CLAUDE_DIR`; recorder floor with `PRINTERPILOT_MIN_FREE_GB`.

Credits: Bambu protocol facts from OpenBambuAPI docs; AMS tray handling ideas from ha-bambulab (MIT).
No AGPL code is used.

Bambu Lab H3C: sliced by Bambu Studio 02.09+ (`slicer/bambu_cli.py`, at `~/Applications/BambuStudio-2.09.app`, `PRINTERPILOT_BAMBU_STUDIO_APP` overrides), with tray-matched filaments, a confirmed tray mapping on start and skip-object: `docs/HUB-API-EXTENSIONS.md` §8b.

Parity endpoints (`docs/HUB-API-EXTENSIONS.md`): analytics, objects, files, files/metadata, files/thumbnail, jobs,
alert clear, notification prefs, `/register-device`. ETA analytics are read from the Mac mini printer daemon, not
recomputed: `PRINTERPILOT_DAEMON_URL` (default `http://localhost:8081/printer-status`),
`PRINTERPILOT_DAEMON_TOKEN` (optional bearer), `PRINTERPILOT_DAEMON_FILE` (fallback, default
`/tmp/printer_status/status.json`). With no daemon the hub keeps its own pace ETA and `analytics` is empty.
Alerts, notification prefs and APNs tokens persist in `~/.local/share/printerpilot/hub_state.json` (0600);
actually sending pushes is not built, `HubState.push_allowed(event)` is where a sender must ask first.
`jog`, `home`, `extrude`, `exclude_object` are never pre-approved mid-print (428 card); speed/flow outside 50-150 /
80-120 are a card in every state.

Relay transport (`docs/SPEC-TRANSPORT.md`, `docs/TRANSPORT-HUB-WIRE.md`): set `PRINTERPILOT_RELAY_URL` and the hub also answers
its paired phone through the relay, from the same route table as HTTP (`tunnel.py`). `python -m printerpilot_hub pair-relay`
prints the one-time pairing payload; `unpair-relay --list|--phone K|--all` revokes. The hub's relay keys live in the macOS
**Keychain** (service `printerpilot-hub`, account `relay-identity`): never delete that item, a new identity unpairs every phone.
They used to sit in `~/.config/printerpilot/relay_identity.json` (0600); a hub upgrading from that moves them into the Keychain on
its next start and removes the file, and if the Keychain write fails it keeps the file and carries on. Because a Keychain item is
only readable from a GUI login session, the hub must run in the user's own login session (it does, as a LaunchAgent) -- started
over SSH with no file to fall back on it refuses and says so, rather than minting a new identity. End-to-end check against a
locally run relay: `scripts/relay_e2e.py <relay url>` (run it from the desktop session, not over SSH).

The customer's PrinterPilot folder (`docs/HUB-API-CONTRACT.md`, "The PrinterPilot folder") is `~/Documents/PrinterPilot`
(`PRINTERPILOT_FOLDER_DIR` overrides it). Documents is a macOS-protected folder: when the hub runs under launchd, the
first use can be refused until the customer allows the hub under System Settings, Privacy & Security, Files and
Folders (or Full Disk Access). Not yet checked on a real Mac. Until it is allowed, downloads are kept in the hub's own
hidden copy and the Library entry says so, and `GET /v1/folder` answers `500` with where to grant access.
