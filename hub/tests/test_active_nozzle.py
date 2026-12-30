"""Which nozzle is the printing one: the H3C home card said 36 C while it printed at 240 C, because
rack nozzle 1, parked, is first in the list. The fixture is that H3C's report mid-print, layer 4."""
from __future__ import annotations

import json
from pathlib import Path

from printerpilot_hub.drivers import bambu, bambu_models, moonraker
from printerpilot_hub.tune_history import TuneHistory

FIXTURES = Path(__file__).parent / "fixtures"


def h3c() -> dict:
    return json.loads((FIXTURES / "bambu_h3c_mid_print_nozzles.json").read_text())


def parsed(state: dict) -> list[dict]:
    return bambu.parse_status(state, printer_id="h3c", tool_layout=bambu_models.tool_layout("H3C"))["temps"]["nozzles"]


def active(rows: list[dict]) -> list[tuple]:
    assert all(isinstance(r["active"], bool) for r in rows)
    return [(r["id"], r["current"], r["target"]) for r in rows if r["active"]]


def test_the_mounted_nozzle_is_the_active_one_not_the_first():
    rows = parsed(h3c())
    assert len(rows) == 9 and rows[0]["current"] == 36.0
    assert active(rows) == [("tool7", 240.0, 240.0)]


def test_mid_swap_with_nothing_mounted_the_highest_target_wins():
    st = h3c()
    st["device"]["nozzle"]["info"][7]["id"] = 23          # parked too
    # tool 4 is still set to 164 C at 207 C; tool 7 to 240 C
    assert active(parsed(st)) == [("tool7", 240.0, 240.0)]
    st["device"]["nozzle"]["info"][7]["temp"] = 37         # now only tool 4 has a target
    assert active(parsed(st)) == [("tool4", 207.0, 164.0)]
    st["device"]["nozzle"]["info"][4]["temp"] = 36         # no target anywhere: the warmest
    assert active(parsed(st)) == [("tool6", 37.0, 0.0)]


def test_the_single_row_reads_the_head_not_the_parked_nozzle():
    st = h3c()
    del st["device"]["nozzle"]                              # no per-tool report: one row
    rows = bambu.parse_status(st, printer_id="h3c")["temps"]["nozzles"]
    assert rows == [{"id": "nozzle", "current": 240.0, "target": 240.0, "active": True}]


def test_the_single_row_follows_the_current_extruder_of_two():
    """`extruder.state`: count in bits 0-3, current id in bits 4-7. MUTATION: always read info[0]."""
    st = h3c()
    del st["device"]["nozzle"]
    left = {"id": 1, "temp": (250 << 16) | 249}
    st["device"]["extruder"] = {"info": [st["device"]["extruder"]["info"][0], left], "state": (1 << 4) | 2}
    read = lambda: bambu.parse_status(st, printer_id="h2d")["temps"]["nozzles"][0]["current"]
    assert read() == 249.0
    st["device"]["extruder"]["state"] = 2                  # extruder 0 is current
    assert read() == 240.0
    st["device"]["extruder"]["state"] = (7 << 4) | 2       # an id no row carries: the first
    assert read() == 240.0


def test_a_device_block_with_no_usable_temp_keeps_the_classic_fields():
    st = h3c()
    del st["device"]["nozzle"]
    del st["device"]["extruder"]["info"][0]["temp"]
    rows = bambu.parse_status(st, printer_id="h3c")["temps"]["nozzles"]
    assert rows == [{"id": "nozzle", "current": 207.0, "target": 164.0, "active": True}]


def test_the_a1_has_one_active_row_from_the_classic_fields():
    raw = json.loads((FIXTURES / "bambu_a1.json").read_text())
    st = raw.get("print", raw)
    rows = bambu.parse_status(st, printer_id="a1", tool_layout=bambu_models.tool_layout("A1"))["temps"]["nozzles"]
    assert rows == [{"id": "nozzle", "current": round(float(st["nozzle_temper"]), 1),
                     "target": round(float(st["nozzle_target_temper"]), 1), "active": True}]


def klipper(state: str, selected: str | None) -> list[dict]:
    objects = {"print_stats": {"state": state}, "extruder": {"temperature": 30, "target": 0},
               "extruder1": {"temperature": 215, "target": 215}}
    if selected is not None:
        objects["toolhead"] = {"extruder": selected}
    return moonraker.parse_status(objects, printer_id="u1")["temps"]["nozzles"]


def test_klipper_marks_the_selected_tool_in_every_state():
    for state in ("printing", "paused", "standby", "complete"):
        assert active(klipper(state, "extruder1")) == [("extruder1", 215.0, 215.0)]
    assert active(klipper("standby", None)) == [("extruder", 30.0, 0.0)]


def test_the_tune_history_samples_the_active_nozzle(tmp_path):
    history = TuneHistory(tmp_path / "tune.db")
    job = {"file": "a.gcode", "started_at": "2026-12-28T10:00:00Z"}
    history._write("h3c", job, {"temps": {"nozzles": parsed(h3c())}})
    row = history._db.execute("SELECT nozzle_c, nozzle_target_c FROM tune_samples").fetchone()
    assert (row["nozzle_c"], row["nozzle_target_c"]) == (240.0, 240.0)
