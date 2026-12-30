"""Builds the maximal ledger wire fixture from the hub's REAL `Ledger`.

WHY: `PrinterPilotTests/LedgerWireContractTests.swift` decodes this file with the phone's real decoder and asserts that
every key the hub sends either lands on a property or sits on an explicit ignore list. For that to mean anything the
file must (a) come from the hub's own code, not from what an author believes the hub sends, and (b) carry a REAL value
under every key, because a key that is null in the fixture proves nothing about whether the decoder reads it.

So: one print folded from two pieces (fragments), observed from the start, paused, unreachable for a spell, with a
command, an ETA prediction, an intervention, a captured mesh and settings, every identity column set, every fact
field set, then corrected once (`supersedes` / `superseded_by`). Both rows are returned.

The clock and the ids are pinned so the output is byte-for-byte reproducible.
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from printerpilot_hub import ledger as ledger_mod

T0 = datetime(2026, 10, 14, 8, 0, 0, tzinfo=timezone.utc)


def build() -> list[dict]:
    clock = {"now": T0}
    counter = {"n": 0}

    def at(m: float) -> datetime:
        return T0 + timedelta(minutes=m)

    saved = (ledger_mod.now_iso, ledger_mod.new_ulid)
    ledger_mod.now_iso = lambda: clock["now"].strftime("%Y-%m-%dT%H:%M:%SZ")

    def ulid(ms=None):
        counter["n"] += 1
        return f"01WIREFIXTURE{counter['n']:013d}"
    ledger_mod.new_ulid = ulid
    try:
        with tempfile.TemporaryDirectory(prefix="pp-ledger-wire-") as d:
            led = ledger_mod.Ledger(db_path=Path(d) / "ledger.db")
            try:
                P = "sv08"
                # the earlier piece of the same print (the hub restarted mid-print)
                f1 = led.start_attempt(P, source="printer_sdcard", family="moonraker", started_at=at(0))
                led.note_print(f1, printer_job_id="job-1", printer_file="Dragon_Wing.gcode", observed_from="start",
                               printer_start_epoch=at(0).timestamp())
                led.touch(f1, file="Dragon_Wing.gcode", layer=10, at_epoch=at(20).timestamp(), print_s=1200)
                # The hub restarts here: a NEW Ledger object is a new run, so the piece above was left behind by a
                # previous run and the fold below is a real `hub_restart`. Without this the whole fold happens inside
                # one run and the ledger (correctly) writes `record_split` instead.
                led.close()
                led = ledger_mod.Ledger(db_path=Path(d) / "ledger.db")
                clock["now"] = at(30)
                a = led.start_attempt(
                    P, source="project", project_revision="rev-7", model_ref="model-abc", gcode_sha256="g" * 64,
                    cad_engine="build123d-0.9", family="moonraker", brand="Sovol", model="SV08 Max", variant="0.4 hardened",
                    firmware_version="v0.12.0", nozzle_diameter=0.4, nozzle_type="hardened_steel",
                    chamber_temp_at_start=34.5, ambient_if_known=21.0, started_at=at(30),
                    settings={"layer_height": "0.2", "sparse_infill_density": "15%"},
                    blessed_tuple={"orca_version": "2.3.1", "profiles_version": "p-12", "schema_version": "s-3",
                                   "intent_map_version": "i-5"},
                    bed_mesh={"mesh": [[0.01, 0.02], [0.0, -0.01]], "min": -0.01, "max": 0.02},
                    materials=[{"slot": "0", "type": "PETG", "brand": "Sunlu", "colour": "#E8E8EC", "spool_id": "spool-7"}])
                led.note_print(a, printer_job_id="job-1", printer_file="Dragon_Wing.gcode", observed_from="start",
                               printer_start_epoch=at(0).timestamp())
                led.continue_print(a, {"key": "job-1", "started_epoch": at(0).timestamp()}, file="Dragon_Wing.gcode",
                                   layer=11, now_epoch=at(30).timestamp())
                clock["now"] = at(40)
                led.record_eta(a, at(300), "blend")
                led.record_command(a, "speed", {"pct": 90}, "card-1", "printing", "sent")
                led.note_intervention(a, "filament_swap")
                led.sync_pause(a, True, at_epoch=at(60).timestamp(), layer=40, print_s=1500, total_s=1500,
                               printer_said="extruder[1]: state: preload_fail, error: residual_filament!")
                led.sync_pause(a, False, at_epoch=at(65).timestamp(), layer=40, print_s=1500, total_s=1800)
                led.note_unreachable(a, at(70).timestamp(), at(72).timestamp())
                led.note_time(a, print_s=7000.0, total_s=7500.0)
                led.note_end_state(a, "error", source="printer")
                clock["now"] = at(200)
                led.finish_attempt(a, "failed", ended_at=at(200), failure_class="clog", failure_detail="Extruder clicking",
                                   failed_at_layer=156, failed_at_height_mm=31.2, failed_at_elapsed_s=7200,
                                   recording_id="sv08-20261014T080000")
                led.supersede(a, usable_objects=1, attempted_objects=2)
                return led.attempts(P, 50, include_superseded=True)
            finally:
                led.close()
    finally:
        ledger_mod.now_iso, ledger_mod.new_ulid = saved


def dumps(rows: list[dict]) -> str:
    return json.dumps(rows, indent=1, sort_keys=True) + "\n"
