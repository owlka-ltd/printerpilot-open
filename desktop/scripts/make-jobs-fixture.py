#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/jobs_wire.json from the hub's REAL code.

WHY THIS EXISTS. The first thing the Jobs tests could have done is hand-write JSON in the shape
the author believed the hub sends, and then check the Rust decoder against that belief. A test
that checks a decoder against the author's own picture of the wire proves only that the author is
consistent with himself. So the fixture is made by the hub: a real `RecordingStore` and a real
`Ledger` (in a throwaway directory, never the live stores), driven through the calls the recorder
makes, and read back through the same `list_prints` / `attempts` the HTTP routes return.

The clock is pinned so the output is byte-for-byte reproducible.

  hub/.venv/bin/python desktop/scripts/make-jobs-fixture.py    # (any python with the hub's requirements)
"""
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub"))

from printerpilot_hub import ledger as ledger_mod  # noqa: E402
from printerpilot_hub import recorder as recorder_mod  # noqa: E402

T0 = datetime(2025, 7, 23, 8, 0, 0, tzinfo=timezone.utc)
_clock = {"now": T0}


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def set_clock(minutes):
    _clock["now"] = at(minutes)


ledger_mod.now_iso = lambda: _clock["now"].strftime("%Y-%m-%dT%H:%M:%SZ")

tmp = Path(tempfile.mkdtemp(prefix="pp-jobs-fixture-"))
store = recorder_mod.RecordingStore(root=tmp / "rec", db_path=tmp / "rec.db")
led = ledger_mod.Ledger(db_path=tmp / "ledger.db")

P = "sv08"
now = at(60 * 30)

# --- print A: a clean 3 hour print on a Klipper printer, with a speed change and two ETAs -----
a_rec = store.start_job(P, None, "Dragon_Wing_SV08Max.gcode", at(0), printer_job_id="job-A", observed_from="idle")
store.add_flag(a_rec, at(0), 0, "state", "idle -> printing")
set_clock(0)
a_att = led.start_attempt(P, source="imported_gcode", family="moonraker", brand="Sovol", model="SV08 Max",
                          firmware_version="v0.12.0", nozzle_diameter=0.4, nozzle_type="hardened_steel",
                          nozzle_status="captured", chamber_temp_at_start=34.5, ambient_if_known=21.0,
                          started_at=at(0), blessed_tuple={"orca_version": "2.3.1"},
                          materials=[{"slot": "0", "type": "PLA", "brand": "Sunlu", "colour": "#1E90FF", "spool_id": "spool-7"}])
set_clock(2)
led.record_eta(a_att, at(170), "blend")
set_clock(60)
led.record_command(a_att, "speed", {"pct": 90}, None, "printing", "sent")
set_clock(120)
led.record_eta(a_att, at(185), "blend")
set_clock(184)
store.add_flag(a_rec, at(184), None, "state", "print ended: complete")
store.end_job(a_rec, "complete", at(184))
led.finish_attempt(a_att, "success", recording_id=a_rec, ended_at=at(184))
set_clock(190)
led.set_usable_objects(a_att, 4, 4)   # the customer answered "how many came out usable?"

# --- print B: a failure. A pause, then the printer's own sentence, then it ends in error --------
b_rec = store.start_job(P, None, "Owl_Beacon_U1_5h48m.gcode", at(240), printer_job_id="job-B", observed_from="idle")
store.add_flag(b_rec, at(240), 0, "state", "idle -> printing")
set_clock(240)
b_att = led.start_attempt(P, source="printer_sdcard", family="moonraker", brand="Sovol", model="SV08 Max",
                          nozzle_status="ambiguous", started_at=at(240))
store.add_flag(b_rec, at(300), 41, "pause", "printing -> paused")
store.add_flag(b_rec, at(301), 41, "error", "filament ran out on head 3")
set_clock(302)
led.note_intervention(b_att, "approval")
led.note_intervention(b_att, "filament_swap")
led.record_command(b_att, "resume", None, None, "paused", "blocked_state_mismatch")
# Three pictures: the start, the pause, and the last thing the camera saw. Real JPEGs, written
# through the recorder's own `write_frame`, so `index()` below is the hub's real answer.
import io  # noqa: E402
from PIL import Image  # noqa: E402

def jpeg(colour):
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), colour).save(buf, "JPEG")
    return buf.getvalue()

for minute, layer, state, colour in ((240, 0, "printing", (30, 144, 255)), (300, 41, "paused", (255, 200, 0)),
                                     (329, 58, "error", (200, 30, 30))):
    store.write_frame(b_rec, P, at(minute), layer, state, jpeg(colour))
store.add_flag(b_rec, at(330), 58, "state", "print ended: error")
store.end_job(b_rec, "error", at(330))
led.finish_attempt(b_att, "failed", failure_class="runout", failure_detail="ran out on head 3",
                   failed_at_layer=58, failed_at_height_mm=11.6, recording_id=b_rec, ended_at=at(330))

# --- print C: ONE print the hub recorded in TWO segments (it restarted mid-print) ------------
c1 = store.start_job(P, None, "Calibration_Cube.gcode", at(400), printer_job_id="job-C", observed_from="idle")
store.add_flag(c1, at(400), 0, "state", "idle -> printing")
store.end_job(c1, "unknown", at(430))
c2 = store.start_job(P, None, "Calibration_Cube.gcode", at(431), printer_job_id="job-C")
store.add_flag(c2, at(431), None, "state", "recording resumed after a hub restart")
store.add_flag(c2, at(470), None, "state", "print ended: complete")
store.end_job(c2, "complete", at(470))

# --- print D: still running, no ledger record at all (a print from before the ledger) --------
d_rec = store.start_job(P, None, "Boat.gcode", at(60 * 29), printer_job_id="job-D", observed_from="idle")
store.add_flag(d_rec, at(60 * 29), 0, "state", "idle -> printing")

out = {
    "printer_id": P,
    "now": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "recording_ids": {"A": a_rec, "B": b_rec, "C1": c1, "C2": c2, "D": d_rec},
    "prints": store.list_prints(P, now=now),
    "attempts": led.attempts(P, 200),
    # What `GET /v1/recordings/{job}/index?max=400` returns, per recording that has pictures.
    "indexes": {b_rec: store.index(b_rec, max_frames=400)},
    "jpeg_b64": __import__("base64").b64encode(jpeg((200, 30, 30))).decode(),
}
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "jobs_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest, len(out["prints"]), "prints,", len(out["attempts"]), "attempts")
