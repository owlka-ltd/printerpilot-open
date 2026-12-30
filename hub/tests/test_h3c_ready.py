"""Ready for a Bambu Lab H3C before one has been plugged in.

Nothing here has met a real H3C. The `device` report below is BUILT from Bambu Studio's own parser
(`DevExtruderSystem.cpp` / `DevNozzleSystem.cpp`, `ParseV2_0`), which is the format Studio reads from an H2D, H2C and
H3C; the first real report replaces it as a fixture (the driver keeps it under `<data dir>/first_contact/`).
"""
import json
import os
import ssl

import pytest

from printerpilot_hub import bed_floor, catalogue, discovery, limits
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers import bambu, bambu_models
from printerpilot_hub.drivers.base import Unsupported, BadArgs
from printerpilot_hub.executor import Executor
from printerpilot_hub.rtsp import RtspSession

from fakes import FakeDriver

A1_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "bambu_a1.json")


def packed(current, target):
    return (int(target) << 16) | int(current)


def snow(unit, tray):
    return (unit << 8) | tray


def h3c_state(*, all_temps=True, printing=False):
    """An H3C-shaped report: tool 2 in the head (addr_id 2), the other eight parked at 0x10 + n."""
    infos = []
    for i in range(9):
        n = {"id": 0 if i == 2 else 0x10 + i, "addr_id": i, "diameter": 0.4, "type": "HS01",
             "color_m": f"{i:02X}{i:02X}{i:02X}FF", "fila_id": "GFA00", "snow": snow(0, i)}
        if all_temps or i == 2:
            n["temp"] = packed(220 if i == 2 else 150, 220 if i == 2 else 150)
        infos.append(n)
    infos[7]["diameter"] = 0.4
    infos[7]["type"] = "TPU285"
    trays = [{"id": str(i), "tray_type": "PLA" if i != 7 else "TPU", "tray_color": f"{i:02X}0000FF", "remain": 50}
             for i in range(9)]
    return {
        "gcode_state": "RUNNING" if printing else "IDLE", "subtask_name": "x.3mf" if printing else "",
        "bed_temper": 65.0, "bed_target_temper": 65.0,
        "ams": {"tray_now": "255", "ams": [{"id": "0", "tray": trays},
                                           {"id": "1", "tray": [{"id": "0", "tray_type": "PETG", "tray_color": "00FF00FF"}]}]},
        "device": {
            "extruder": {"state": 0x21, "info": [{"id": 0, "info": 0, "temp": packed(220, 220), "hnow": 2,
                                                  "snow": snow(0, 2), "spre": 0xFFFF, "star": 0xFFFF, "stat": 0}]},
            "nozzle": {"exist": 0x1FF0001 | (1 << 0), "info": infos},
            "ctc": {"info": {"temp": packed(45, 55)}},
        },
    }


# ---------------------------------------------------------------- recognising one
def test_the_h3c_code_and_serial_prefix_name_it():
    assert bambu_models.model_from_code("N10") == "h3c"
    assert bambu_models.model_from_serial("32X00A123456789") == "h3c"
    # The rule the H3C rows rest on, checked against a printer we HAVE seen: a Bambu A1 (serial 03900A000000042).
    assert bambu_models.model_from_serial("03900A000000042") == "a1" == bambu_models.model_from_code("N2S")
    assert bambu_models.model_from_code("O1C2") == "h2c"           # the H2C's second code, missing before today


def test_discovery_finds_an_h3c_by_code_and_by_serial_when_the_code_is_new():
    by_code = discovery.bambu_from_ssdp({"nt": "urn:bambulab-com:device:3dprinter:1", "location": "192.168.50.50",
                                         "devmodel.bambu.com": "N10", "usn": "32X00A123456789"})
    assert by_code["model"] == "H3C" and by_code["shape"] == "toolchanger"
    by_serial = discovery.bambu_from_ssdp({"nt": "urn:bambulab-com:device:3dprinter:1", "location": "192.168.50.50",
                                           "devmodel.bambu.com": "N10-V2", "usn": "32X00A123456789"})
    assert by_serial["model"] == "H3C"
    unknown = discovery.bambu_from_ssdp({"nt": "urn:bambulab-com:device:3dprinter:1", "location": "192.168.50.50",
                                         "devmodel.bambu.com": "ZZ9", "usn": "ZZZ0"})
    assert unknown["model"] == ""                                   # never rounded to a neighbour


def test_the_catalogue_carries_the_h3c_and_still_validates():
    assert catalogue.validate(catalogue.load()) == []
    m = catalogue.find_model("bambu", None, "h3c")
    assert m["name"] == "H3C" and m["shape"] == "toolchanger" and m["awaiting_first_connection"] is True
    assert m["validated"] is False and m["tier_hint"] == "watch"
    assert catalogue.bed_mm("bambu", "bambu", "h3c") == (330.0, 320.0)
    assert bambu.bed_for("H3C") == (330.0, 320.0)


def test_the_limits_table_gives_the_h3c_its_published_ceilings():
    assert limits.validate(limits.load_table()) == []
    m = limits.model_for({"family": "bambu", "brand": "Bambu Lab", "model": "H3C"})
    assert limits._val(m, "bed_temp_max_c") == 120 and limits._val(m, "nozzle_temp_max_c") == 350
    assert limits._val(m, "chamber_heater") is True and limits._val(m, "chamber_temp_max_c") == 65
    assert limits._val(m, "default_bed_plate") == "Textured PEI Plate"


def test_the_tool_layout_is_nine_with_the_tpu_tool_at_index_seven():
    layout = bambu_models.tool_layout("H3C")
    assert [t["index"] for t in layout] == list(range(9))
    assert [t["label"] for t in layout][0] == "PrintTool 1" and layout[8]["label"] == "PrintTool 9"
    assert [t["filament_mm"] for t in layout] == [1.75] * 7 + [2.85, 1.75]
    assert layout[7]["purpose"] == "TPU"
    assert bambu_models.tool_layout("A1") is None and bambu_models.tool_layout("A1 mini") is None


# ---------------------------------------------------------------- reading one
def test_per_tool_rows_decode_bambu_studios_packed_fields():
    tools = bambu.tools_from_state(h3c_state(), bambu_models.tool_layout("H3C"))
    assert len(tools) == 9
    head = tools[2]
    assert head["mounted"] is True and head["current"] == 220.0 and head["target"] == 220.0
    assert all(t["mounted"] is False for i, t in enumerate(tools) if i != 2)
    assert tools[5]["current"] == 150.0 and tools[5]["colour_hex"] == "#050505"
    assert tools[7]["filament_mm"] == 2.85 and tools[7]["nozzle_type"] == "TPU285"
    assert tools[4]["ams_slot"] == {"unit": 0, "tray": 4} and tools[4]["nozzle_mm"] == 0.4
    assert tools[3]["present"] is True


def test_what_the_printer_did_not_send_is_none_never_zero():
    st = h3c_state()
    del st["device"]["nozzle"]["info"][4]               # tool 4 not in the report at all
    tools = bambu.tools_from_state(st, bambu_models.tool_layout("H3C"))
    assert tools[4]["reported"] is False
    assert tools[4]["current"] is None and tools[4]["colour_hex"] is None and tools[4]["mounted"] is None
    # No report and no layout: no `tools` at all.
    assert bambu.tools_from_state({"gcode_state": "IDLE"}, None) is None
    # A layout but no report yet (connected a moment ago): nine rows, all unreported.
    rows = bambu.tools_from_state({"gcode_state": "IDLE"}, bambu_models.tool_layout("H3C"))
    assert len(rows) == 9 and not any(r["reported"] for r in rows)


def test_status_shows_one_temperature_row_per_tool_only_when_every_tool_reported():
    full = bambu.parse_status(h3c_state(), printer_id="h3c", has_chamber=True,
                              tool_layout=bambu_models.tool_layout("H3C"))
    assert [n["id"] for n in full["temps"]["nozzles"]] == [f"tool{i}" for i in range(9)]
    assert full["temps"]["chamber"] == {"current": 45.0, "target": 55.0}
    assert len(full["tools"]) == 9
    gappy = bambu.parse_status(h3c_state(all_temps=False), printer_id="h3c", has_chamber=True,
                               tool_layout=bambu_models.tool_layout("H3C"))
    # The app titles rows by position, so a gap would mislabel them: the head's own nozzle instead.
    assert gappy["temps"]["nozzles"] == [{"id": "nozzle", "current": 220.0, "target": 220.0, "active": True}]
    assert gappy["tools"][5]["current"] is None


def test_a_nine_spool_ams_does_not_collide_with_the_next_unit():
    p = bambu.parse_status(h3c_state(printing=True), printer_id="h3c", tool_layout=bambu_models.tool_layout("H3C"))
    slots = [m["slot"] for m in p["materials"]]
    assert len(slots) == len(set(slots)) == 10                      # nine in unit 0, one in unit 1
    by = {(m["ams_unit"], m["ams_tray"]): m for m in p["materials"]}
    assert by[(0, 5)]["tool"] == 5 and by[(1, 0)]["tool"] is None   # unit 1 feeds no tool in this report
    assert [m for m in p["materials"] if m["active"]] == [by[(0, 2)]]   # the head's extruder is fed from tray 2


def test_the_a1_reads_exactly_as_before():
    """The A1 sends no `device` key; nothing new may show on it. Slot numbers, tool 0 and the single nozzle row are
    what the app, the filament store and the recorder already rely on."""
    with open(A1_FIXTURE) as f:
        raw = json.load(f)
    st = raw.get("print", raw)
    p = bambu.parse_status(st, printer_id="a1", tool_layout=bambu_models.tool_layout("A1"))
    assert "tools" not in p
    assert [n["id"] for n in p["temps"]["nozzles"]] == ["nozzle"]
    assert p["temps"]["nozzles"][0]["current"] == round(float(st["nozzle_temper"]), 1)
    for m in p["materials"]:
        if m["slot"] != 254:
            assert m["tool"] == 0 and m["slot"] == m["ams_unit"] * 4 + m["ams_tray"]


# ---------------------------------------------------------------- the driver
def h3c_driver(serial="32X00A123456789", model="H3C"):
    return bambu.BambuDriver({"id": "h3c", "family": "bambu", "brand": "Bambu Lab", "model": model},
                             "192.168.50.50", {"serial": serial})


def test_the_h3c_gets_its_own_temperature_ceilings():
    d = h3c_driver()
    assert d.build_message("temp", {"heater": "nozzle", "target": 350})[1]["print"]["param"] == "M104 S350\n"
    assert d.build_message("temp", {"heater": "bed", "target": 120})[1]["print"]["param"] == "M140 S120\n"
    with pytest.raises(BadArgs):
        d.build_message("temp", {"heater": "nozzle", "target": 351})
    a1 = bambu.BambuDriver({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"}, "h", {"serial": "039A"})
    with pytest.raises(BadArgs):
        a1.build_message("temp", {"heater": "nozzle", "target": 301})
    # Never LOWERED by the table: the A1's bed control keeps the 110 it had.
    assert a1.build_message("temp", {"heater": "bed", "target": 110})[1]["print"]["param"] == "M140 S110\n"


def test_one_named_tool_is_refused_rather_than_sent_to_whichever_is_mounted():
    d = h3c_driver()
    with pytest.raises(Unsupported):
        d.build_message("temp", {"heater": "nozzle", "target": 220, "tool": "tool5"})


def test_a_start_on_a_multi_tool_bambu_is_refused_not_guessed():
    # Superseded by the mapped start (test_h3c_bambu_studio.py): still refused without a confirmed mapping.
    with pytest.raises(BadArgs) as e:
        h3c_driver().build_message("start", {"file": "plate.gcode.3mf"})
    assert "confirmed" in e.value.reason


def test_the_h3c_camera_is_the_rtsps_liveview():
    d = h3c_driver()
    assert d._camera_kind() == "rtsps" and len(d.cameras()) == 1
    assert bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "039A"})._camera_kind() \
        == "port6000"
    assert bambu.BambuDriver({"id": "h2d", "family": "bambu", "model": "H2D"}, "h", {"serial": "094A"}).cameras() == []


async def test_rtsps_wraps_the_connection_in_tls(monkeypatch):
    seen = {}

    async def fake_open(host, port, ssl=None):
        seen.update(host=host, port=port, ssl=ssl)
        raise OSError("no printer in a test")

    monkeypatch.setattr("asyncio.open_connection", fake_open)
    s = RtspSession("192.168.50.50", 322, "/streaming/live/1", "bblp", "code", tls=True)
    assert s._base == "rtsps://192.168.50.50:322/streaming/live/1"
    with pytest.raises(Exception):
        await s.open()
    assert isinstance(seen["ssl"], ssl.SSLContext) and seen["port"] == 322
    plain = RtspSession("cam", 554, "/x")
    with pytest.raises(Exception):
        await plain.open()
    assert seen["ssl"] is None


def test_awaiting_first_connection_until_a_real_report_is_kept():
    d = h3c_driver()
    first = [a for a in d._model_notes() if a["id"] == "awaiting-first-connection"]
    assert first and first[0]["text"].startswith("Awaiting first connection")
    d._firmware = "01.00.00.00"
    d._record_first_contact(h3c_state())
    path = d._first_contact_path("first")
    assert path.exists() and oct(path.stat().st_mode & 0o777) == "0o600"
    kept = json.loads(path.read_text())
    assert kept["print"]["device"]["nozzle"]["info"] and kept["firmware"] == "01.00.00.00"
    after = [a for a in d._model_notes() if a["id"] == "awaiting-first-connection"]
    assert after[0]["text"].startswith("First connection with this H3C recorded")
    d._record_first_contact(h3c_state(printing=True))
    assert d._first_contact_path("printing").exists()
    # The A1 is a model we know: nothing kept, nothing said.
    a1 = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "039A"})
    assert a1._first_contact_path("first") is None and a1._model_alerts() == [] and a1._model_notes() == []


def test_a_serial_that_contradicts_the_chosen_model_is_said():
    d = h3c_driver(serial="03900A000000042")
    texts = [a["text"] for a in d._model_alerts() if a["id"] == "bambu-model-mismatch"]
    assert texts and "serial number says it is a A1" in texts[0]


# ---------------------------------------------------------------- the 50 C floor
@pytest.mark.parametrize("line,cold", [("M140 S45", 45.0), ("M190 S49", 49.0), ("M140 S50", None), ("M140 S0", None),
                                       ("SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=40", 40.0),
                                       ("SET_HEATER_TEMPERATURE HEATER=extruder TARGET=40", None),
                                       ("M104 S45", None), ("; M140 S45", None)])
def test_cold_bed_lines(line, cold):
    assert bed_floor.cold_bed_in([line]) == cold


@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_a_bed_under_50_mid_print_is_refused_not_carded(state):
    d = FakeDriver("sv08-max", state)
    ex = Executor(lambda pid: d, AuditLog(), kill_switch=lambda: False)
    r = await ex.execute("sv08-max", {"action": "gcode", "args": {"line": "M140 S45"}, "expect_state": state})
    assert r.status == 422 and r.body["error"] == "bed_floor" and d.sent == []
    ok = await ex.execute("sv08-max", {"action": "gcode", "args": {"line": "M140 S60"}, "expect_state": state})
    assert ok.status in (200, 428)                                   # 60 is a normal temperature change


async def test_a_bed_under_50_when_idle_is_still_allowed():
    d = FakeDriver("sv08-max", "idle")
    ex = Executor(lambda pid: d, AuditLog(), kill_switch=lambda: False)
    r = await ex.execute("sv08-max", {"action": "gcode", "args": {"line": "M140 S45"}, "expect_state": "idle"})
    assert r.status == 200
