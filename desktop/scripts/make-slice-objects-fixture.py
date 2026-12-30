#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/slice_objects_wire.json from the hub's REAL code (slice 15c).

Records, from `printerpilot_hub.slicer.object_settings` (the code behind `POST /v1/slicer/objects` and the objects check of
`POST /v1/slicer/slice`), with no network, no Orca, no printer and no Claude:

  * `list`: what `POST /v1/slicer/objects` answers for a two-object Orca project whose second object already carries its own
    wall count and one height range (the route's exact body: `list_objects` plus `object_keys` and `range_keys`);
  * `list_stl`: the same for an STL (one object, with a size);
  * `accepted`: an `objects` array the hub's own `check_request` TOOK and `write_project` wrote into a copy (typed here as an
    input; it is the hub that accepts or refuses it, so the app's test compares what it sends with this);
  * `refusal`: the 422 body the slice route sends when a request asks one object for a setting it cannot carry (the
    `ObjectSettingsError` as `jerr` writes it: reason, fix and the per-setting `refused` list).

The project is the one the hub's own tests use (`hub/tests/test_slicer_object_settings.py`). Inputs typed here are file
names only. Run with the hub's interpreter:

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-slice-objects-fixture.py
"""
import json
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "hub" / "tests"))

from printerpilot_hub.ask.reach import Reach  # noqa: E402
from printerpilot_hub.slicer import object_settings as O  # noqa: E402
from printerpilot_hub.slicer.schema import load_schema  # noqa: E402
from printerpilot_hub.slicer.service import bundled_schema_path  # noqa: E402

from test_slicer_object_settings import orca_project  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="pp-objects-fixture-"))


def route_body(listing):
    obj_keys, range_keys = O.object_and_region_keys()
    return {**listing, "object_keys": sorted(obj_keys), "range_keys": sorted(range_keys)}


project = orca_project(tmp / "Two parts.3mf", ranges='<objects><object id="2"><range min_z="5" max_z="9">'
                       '<option opt_key="layer_height">0.12</option><option opt_key="sparse_infill_density">40%</option>'
                       "</range></object></objects>")
listing = O.list_objects(project)

# A 10 x 20 x 30 mm box as a binary STL (12 triangles), for the size the hub reports.
def box(path):
    pts = [(x, y, z) for z in (0, 30) for y in (0, 20) for x in (0, 10)]
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4),
             (1, 5, 7), (1, 7, 3)]
    with open(path, "wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(faces)))
        for a, b, c in faces:
            f.write(struct.pack("<12fH", 0, 0, 0, *pts[a], *pts[b], *pts[c], 0))
    return path


stl = O.list_objects(box(tmp / "Box.stl"))

reach = Reach(load_schema(bundled_schema_path()))
try:
    O.check_request([{"id": 4, "overrides": {"skirt_loops": 2, "sparse_infill_density": 150}}], listing, reach)
    raise SystemExit("the hub accepted a setting one object cannot carry")
except O.ObjectSettingsError as e:
    refusal = {"status": e.status, "body": {"reason": e.reason, "fix": e.fix, **e.extra}}

accepted_body = [{"id": 4, "overrides": {"wall_loops": "5", "sparse_infill_density": "100%", "extruder": None},
                  "ranges": [{"from_mm": 5.0, "to_mm": 9.0, "overrides": {"layer_height": "0.12", "sparse_infill_density": "40%"}},
                             {"from_mm": 12.0, "to_mm": 20.0, "overrides": {"layer_height": "0.12", "wall_loops": "4"}}]}]
reqs = O.check_request(accepted_body, listing, reach)
O.write_project(project, tmp / "written.3mf", reqs, layer_height="0.2")
written = O.list_objects(tmp / "written.3mf")["objects"][1]
assert written["overrides"].get("wall_loops") == "5" and len(written["ranges"]) == 2, written

out = {"model_path": "/Desktop/Two parts.3mf", "list": route_body(listing), "stl_path": "/Desktop/Box.stl",
       "list_stl": route_body(stl), "refusal": refusal, "accepted": accepted_body}
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "slice_objects_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest)
