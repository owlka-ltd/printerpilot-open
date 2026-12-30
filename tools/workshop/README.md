# The made-up workshop

The REAL PrinterPilot hub on a throwaway directory, with invented printers that are fakes on 127.0.0.1, so the iPhone app (and
later the Mac app) can be tested end to end with no real printer. Same idea as another app's made-up family.

## Run it

```
tools/madeup_workshop.py                 # prints "WORKSHOP READY hub=127.0.0.1:18195 ..." and stays up until killed
tools/madeup_workshop.py --reset         # reseed a running workshop (also: kill -HUP <pid>, or POST /__reset)
```

It re-runs itself under the hub's interpreter (`hub/.venv/bin/python`, as the live LaunchAgent;
`PP_WORKSHOP_PYTHON` overrides). The hub gets the design and mesh kernel (build123d, manifold3d, trimesh) through
`PRINTERPILOT_CAD_PYTHON`: `PP_WORKSHOP_CAD_PYTHON` if set (`""` = none, to see the "not set up" refusal), else the developer
kernel at `~/.local/share/printerpilot/cad-venv` when this Mac has one. Startup measured at under 10 s, seeding included (the hub itself is up in about 1 s). `--out` / `PP_WORKSHOP_OUT`
(default `/tmp/pp-workshop`) holds everything:

| File | What |
| --- | --- |
| `hub_address`, `hub_token` | for the UI tests: launch args `--uitesting --seed-live-hub --reset-ui-state`, env `PP_SEED_HUB_ADDRESS` / `PP_SEED_HUB_TOKEN` |
| `commands.jsonl` | every command a fake printer received: `{ts, printer, kind: gcode/http/rpc/mqtt/ftps, path, line or body, effect}` |
| `llm_calls.jsonl`, `site_searches.tsv` | every request to the stand-in AI and the made-up model sites |
| `blocked_network.jsonl` | anything that tried to leave loopback (should stay empty) |
| `hub.log`, `seed.log`, `hub/` | the hub's log and its data, config, folder and home directories |

## Ports (`PP_PORT_OFFSET`, default 100)

Hub `18095+off` (18195). Fake printers `18100+off+1..5`, the offline printer's empty port `+6`, the Bambu A1's MQTT `+20`,
FTPS `+21`, camera `+22`, passive FTP `+30..39`, made-up site pictures `+40`, control `+41`
(`POST /__reset`, `GET /__state/<printer id>`, `GET /__ready`, `POST /__relay/mute {on}`, `POST /__owlka/task`, `GET /__owlka/tasks`), the spare printer `+7`, an
address where nothing listens `+8` (`world.NO_PRINTER_PORT`), the stand-in relay `+42`, the stand-in Owlka card server
`+43` (`fake_owlka.py`).

**Opt-in scenes** (`workshop/scenarios.py`): `POST /__reset?scenario=<kind>:<printer id>[,...]` reseeds WITH one, a plain
reset never has one (`s.resetWith(...)` in the Mac sweep). `recording:<pid>`: the hub has recorded the running print for 50
minutes (with a pause), and the printer lists a second "Nozzle camera" (`POST /__camera/<pid> {"second": "off"|"on"}`
kills it and brings it back). `plate-empty:<pid>`: the same, and the camera now shows a bare plate, so the hub's own plate
watch raises "the plate looks empty" after about 40 s (a real Check needed card). `orca-file:library`: a Library G-code
with no picture, Orca's stock #F2754E colour and a skirt, brim, support and purge line, which the hub draws itself.

## Staging what the fakes cannot reach on their own (control port; every one undone by the next reset)

| Call | What happens |
| --- | --- |
| `POST` / `DELETE /__stage/<printer>/offline` | a Klipper fake stops answering (every connection cut), and comes back |
| `POST /__hub/freeze`, `POST /__hub/thaw` | the hub falls silent (SIGSTOP: sockets open, nothing answers, as a sleeping Mac) and comes back |

## What is in it

| Printer (id) | Fake | State |
| --- | --- | --- |
| SV08 Max (`sv08-max`) | Moonraker, from the SV08 fixtures; two cameras (the second "side camera") | printing the Borealis dragon, 42 %, layer 130 of 310 |
| Snapmaker U1 (`snapmaker-u1`) | Moonraker, U1 fixtures, 4 heads (green, white, black, orange) | printing the four-colour newt, 63 % |
| SV08 (garage) (`sv08-garage`) | Moonraker | paused: filament run-out (sensor empty; `LOAD_FILAMENT` then Resume) |
| Voron 2.4 (bench) (`voron-bench`) | Moonraker | ready, last print complete (its plate is marked clear at start-up, as are the Bambu A1's and any printer seeded idle: the hub keeps the plate state itself, `plate.py`, so a printer that reports "complete" would otherwise start as "done, take the part off" and the queue would wait for a Plate cleared tap this workshop never makes) |
| Ender 3 V3 (loft) (`ender-loft`) | Moonraker | needs you: Klipper shut down, heater fault |
| Prusa MK4 (shed) (`prusa-shed`) | nothing listens | offline |
| Bambu A1 (`bambu-a1`) | MQTT/TLS + implicit FTPS + port-6000 camera | finished the dragon egg; AMS with four reels |
| Bambu H3C (`bambu-h3c`), **opt-in** `PP_WORKSHOP_H3C=1` | the same fake on 127.0.0.2 (netguard sends that address's ports to it) | idle; CMYKW PLA on its AMS 3H rack (`ams_id` 32, as the real H3C reports it), for colour mixing with Bambu Studio. The hub READS the installed Bambu Studio 02.09 (version, profiles, colour recipes; `PP_WORKSHOP_BAMBU_STUDIO_APP` to choose another) and is REFUSED running it, so a slice for the H3C always fails in the workshop and never runs Bambu Studio (hub tests/test_workshop_h3c.py). Off by default, so every sweep still sees seven printers |

Files on each printer (with pictures), the Library (dragon and tree 3MFs, the spring newt G-code printed a week ago, the
U1 newt, the slipper, a dragon egg), print history with outcomes (the newt complete a week ago, the dragon cancelled
three days ago, a heater-fault print; a printing or paused Klipper printer lists its running print as `in_progress` with its
real start time, as real Moonraker does), a queue of three, two lists, three AI searches with finds, four chat conversations (two
ordinary; one with tool work, an Owlka "approved but not run" note with Retry and a hand-over to Owlka sent 40 minutes ago
and not picked up; one with devd's picture and its release question).
Every bed temperature is 60 C or more (65 on the U1, 100 for the Voron's ABS).

Buttons change the fakes: pause, resume, cancel, start, temperatures, speed, flow, Z offset, fans, lights, filament
load/unload, file upload and delete. Printing jobs creep forward; heaters follow their targets. The SV08 Max has a plate of 24 objects;
`EXCLUDE_OBJECT NAME=` marks an object skipped, as Klipper does. The Klipper SV08-shaped printers report a measured bed mesh with two saved profiles (`BED_MESH_PROFILE LOAD=` loads one), their macros' bodies in `configfile`, and Klipper's own `Z_OFFSET_APPLY_PROBE` / `BED_MESH_*` / `EXCLUDE_OBJECT` in `help`.

Chat controls: `POST /__hub/down` stops the hub (its port refuses, its data stays) and `POST /__hub/up` starts it again;
`POST /__owlka/task {"task", "state", "report": {"id", "outcome", "text"}}` is what Owlka reports about a hand-over (the
hub's own Owlka watch reads it every 15 s). The stand-in AI asks to stop the SV08 Max's print when told "stop the dragon"
(the hub turns that into a Do it proposal), and holds an answer `PP_WORKSHOP_LLM_SLOW_S` (45) seconds when told "take your
time".

World controls (they change a fake PRINTER, never the hub): `POST /__runout/<printer id>` runs a printing Klipper fake out
of filament (sensor empty, paused, as a real run-out); `POST /__refill/<printer id>` puts filament back at its sensor; `POST /__bambu/refuse-unsigned {"on": true|false}` makes the A1
refuse every command with the firmware's unsigned-command code (84033543), as it does outside Developer Mode. `POST /__bambu/printing` has someone start the dragon egg on the A1's own screen (RUNNING at 30%). `POST /__deaf/<printer id> {"on": true|false}` makes a Klipper fake take every line and do nothing with it, as a printer
with a hung macro does (the lines are still recorded). `POST /__shutdown/<printer id> {"message": ...}` shuts Klipper
down on a Klipper fake by itself, as an MCU fault does (a running print ends in `error`; FIRMWARE_RESTART brings it back, with every heater off as on a real Klipper). `M112` shuts a Klipper fake down the same way.

## What is faked, and why

* **No printer, LAN, cloud, relay, push, email or model is reachable.** Every workshop process installs `netguard.py`
  (connect, sendto and name lookups refused unless loopback). In the hub (`hub_runner.py`): the Keychain is an in-memory
  store, Bonjour, discovery and the owner email are off or stubbed, the relay is the loopback stand-in below, `claude`, `security`, `curl`, `ssh`,
  `osascript`, `open` and `launchctl` cannot be started, and `HOME` is a temp folder. `hub/tests/test_madeup_workshop.py`
  proves it from outside with psutil.
* **The hub's code is not modified.** The seams are the ones its tests monkeypatch; Bambu's fixed ports (8883, 990, 6000)
  are redirected to the fake by netguard inside the hub's process.
* **The relay** is `fake_relay.py` on loopback (`+42`, address in `relay_address`): the hub connects to it as the owner's
  hub (`PRINTERPILOT_RELAY_OWNER=1`, its relay keys in the in-memory store), so "Show a code for another phone" and pairing
  a computer by that code work with nothing on the internet. `POST /__relay/mute` makes it drop envelopes to the hub from
  any other key: a hub that has removed that computer.
* **Discovery** finds no network: the stub in `hub_runner.py` lists the workshop's spare printer (`world.spare_printers`,
  a fake Moonraker the hub has not been given, so "Add a printer" can add it) and the Voron it already has.
* **The assistant's memory** holds three seeded notes, so they can be deleted one by one and forgotten.
* **A maker's firmware on GitHub** ("Download this file" under Macros and settings) is made up in `hub_runner.py` through
  the `SourceStore(fetch=)` seam the hub's own `test_vendor_source.py` uses: any ref resolves to one pinned revision and any
  path is a short made-up Python file. Every URL asked for is in `vendor_fetches.jsonl`.
* **AI** is `fake_llm.py`: canned, sensibly shaped answers by schema. The full-power Claude chat engine and the Claude
  tab are not available (they need the `claude` program, which is refused).
* **Online models** (MakerWorld and Printables browse, models, model pages) answer from the same catalogue through the five
  transports `SitesService` takes as arguments (`made_up_sites.py`); pictures are rewritten to the loopback picture server.
* **AI search** uses a made-up catalogue (`fake_sites.py`); opening a find's real site page or downloading from
  MakerWorld/Printables cannot work (downloads answer 404).

## Not faithful

* The fakes are built from recorded fixtures plus a small state machine, not Klipper: macros do not really run, a print
  never finishes on its own (it stops at 99.5 %), a run-out is staged rather than detected.
* The U1's camera is served as an ordinary webcam as well as `monitor.jpg`; the real one needs `camera.start_monitor`.
* The A1 speaks TLS 1.2 with a self-signed certificate, which the driver accepts, as with real printers. The H3C's RTSPS
  camera is not faked (the workshop's Bambu is an A1).
* Slicing runs the real slicer on this Mac if one is installed; it is local and offline, but slow.
