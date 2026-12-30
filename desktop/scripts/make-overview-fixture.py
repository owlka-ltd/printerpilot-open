#!/usr/bin/env python3
# Regenerates desktop/src-tauri/src/overview/hub-fixture.json from the HUB's own overview.build. Run from hub/:
#   cd hub && python3 ../desktop/scripts/make-overview-fixture.py ../desktop/src-tauri/src/overview/hub-fixture.json
import json, sys
sys.path.insert(0, '.')
from printerpilot_hub import overview
now = 1761522127.0  # 2025-10-26T21:42:07Z
iso = overview._iso
printers = [
 {"id":"h3c","name":"Bambu H3C","online":True,"state":"paused","heard_at":iso(now-3),"cameras":[{"id":"c1"}],
  "capabilities":["resume","start"],"temps":{"bed":{"target":60}},"job":{"elapsed_s":9000},
  "pause_reason":{"kind":"runout","text":"Tray 2 ran out.","at":iso(now-660)},"alerts":[]},
 {"id":"sv08","name":"Sovol SV08 Max","online":True,"state":"printing","heard_at":iso(now-48),"cameras":[{"id":"c2"}],
  "capabilities":["gcode_console","resume","start"],"temps":{"bed":{"target":60}},"job":{"elapsed_s":12000},
  "alerts":[{"id":"plate-empty","level":"error","text":"The build plate looks empty on the camera.","at":iso(now-12)}]},
 {"id":"u1","name":"Snapmaker U1","online":True,"state":"idle","heard_at":iso(now-2),"alerts":[]},
]
out = overview.build(printers, now=now)
json.dump(out, open(sys.argv[1],'w'), indent=1)
