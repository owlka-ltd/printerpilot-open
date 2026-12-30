#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/printer_detail_wire.json from the hub's REAL code.

Same discipline as make-jobs-fixture.py: the Rust tests must not check a decoder against the author's picture
of the wire. So the printer comes from `models.blank_printer` and is validated by `models.validate_printer`
(the hub's own contract check), the camera entry from `Driver.camera_entry`, the speed profile from
`drivers.moonraker.map_speed_profile`, and the ETA history from a real `EtaHistory` fed through `observe` and
read back through `series` -- the same function `GET /v1/printers/{id}/analytics` calls.

What is NOT from the hub's code: the alert texts and the temperatures, which are typed here (the hub copies
them from a printer). They are shaped by `validate_printer`, not invented in a new shape.

The clock and the time zone are pinned, so the output is byte-for-byte reproducible.

  hub/.venv/bin/python desktop/scripts/make-printer-detail-fixture.py
"""
import base64
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["TZ"] = "UTC"
time.tzset()

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub"))

from PIL import Image  # noqa: E402

from printerpilot_hub import eta_history as eta_mod  # noqa: E402
from printerpilot_hub import models  # noqa: E402
from printerpilot_hub.drivers.base import Driver  # noqa: E402
from printerpilot_hub.drivers.moonraker import map_speed_profile  # noqa: E402

NOW = 1753272000.0   # 2025-07-23T12:00:00Z
clock = {"t": NOW - 3 * 3600}

sv08 = models.blank_printer({"id": "sv08", "name": "SV08 Max", "family": "moonraker", "brand": "Sovol", "model": "SV08 Max",
                             "colour": "#1E90FF"})
sv08.update(
    online=True, state="printing", tier="full",
    capabilities=["status", "camera", "files", "pause", "resume", "stop", "speed", "fans", "temps", "start"],
    job={"file": "Dragon_Wing_SV08Max.gcode", "started_at": "2025-07-23T09:00:00Z", "progress": 0.42, "layer": 46,
         "total_layers": 109, "eta_at": "2025-07-23T16:30:00Z", "eta_confidence": "medium", "thumbnail_url": None,
         "plastic_g": None, "tools_used": None},
    temps={"nozzles": [{"id": "0", "current": 219.6, "target": 220.0}], "bed": {"current": 60.1, "target": 60.0},
           "chamber": {"current": 38.0, "target": None}},
    cameras=[{**Driver.camera_entry(object(), "sv08-cam", "Chamber"),
              "note": "About one picture every few seconds, not smooth video."}],
    alerts=[{"id": "a1", "at": "2025-07-23T11:20:00Z", "level": "warn", "text": "Nozzle temperature is unstable."},
            {"id": "a2", "at": "2025-07-23T10:05:00Z", "level": "info", "text": "Filament changed on head 0."}])
bare = models.blank_printer({"id": "u1", "name": "Snapmaker U1", "family": "moonraker", "brand": "Snapmaker", "model": "U1"})
for p in (sv08, bare):
    errs = models.validate_printer(p)
    assert not errs, errs

profile = {"filename": "Dragon_Wing_SV08Max.gcode",
           "layers": [{"layer": n, "alpha": 1.0 + (n % 7) * 0.3} for n in range(1, 110)]}
speed = map_speed_profile(profile, "Dragon_Wing_SV08Max.gcode", 46)

with tempfile.TemporaryDirectory(prefix="pp-pd-fixture-") as d:
    hist = eta_mod.EtaHistory(db_path=Path(d) / "eta.db", clock=lambda: clock["t"])
    finish = NOW + 5 * 3600
    for i, prog in enumerate((0.05, 0.12, 0.2, 0.3, 0.42)):
        clock["t"] = NOW - 3 * 3600 + i * 1200
        finish += (0, 600, -300, 900, 1200)[i]
        iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(finish))
        hist.observe({"id": "sv08", "state": "printing", "online": True,
                      "job": {"file": "Dragon_Wing_SV08Max.gcode", "progress": prog, "eta_at": iso,
                              "elapsed_s": i * 1200 + 60}})
    series = hist.series("sv08")
    hist.close()

buf = io.BytesIO()
Image.new("RGB", (64, 36), (30, 144, 255)).save(buf, "JPEG")

out = {
    "now": "2025-07-23T12:00:00Z",
    "printers": [sv08, bare],
    "analytics": {"sv08": {"speed_graph": speed, "eta_history": series}},
    "jpeg_b64": base64.b64encode(buf.getvalue()).decode(),
}
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "printer_detail_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest, len(speed), "speed points,", len(series), "eta points")
