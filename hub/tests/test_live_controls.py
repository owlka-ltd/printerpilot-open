"""The live print controls.

What the hub had to change for the screen to be honest:

* the printer's REAL flow and light state, so the controls start from the machine's value, never a guess;
* the app's heater words (`nozzle` + `tool`, `bed`) reaching a Klipper printer, which refused every one as
  "unknown heater";
* a temperature change inside a working band passing mid-print without a card, like speed and flow, while OFF or
  a cold target mid-print still cards.

Fake drivers only: nothing here talks to a printer."""
import pytest

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers import bambu, moonraker
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.executor import Executor
from printerpilot_hub.safety import Profiles

from fakes import FakeDriver, SV08_OBJECTS, U1_OBJECTS

U1_FOUR_HEADS = U1_OBJECTS | {"extruder1", "extruder2", "extruder3"}


# ---------------- the printer's own values ----------------
def test_flow_factor_is_the_printers_extrude_factor():
    assert moonraker.parse_extras({"gcode_move": {"extrude_factor": 0.95}})["flow_factor"] == 0.95
    assert "flow_factor" not in moonraker.parse_extras({"gcode_move": {"speed_factor": 1.0}})   # absent, never 1.0
    assert "flow_factor" not in moonraker.parse_extras({"gcode_move": {"extrude_factor": True}})


@pytest.mark.parametrize("objects,expect", [
    ({"output_pin main_led": {"value": 1.0}}, True),                   # SV08 Max, read
    ({"output_pin main_led": {"value": 0.0}}, False),
    ({"led cavity_led": {"color_data": [[0.0, 0.0, 0.0, 1.0]]}}, True),  # Snapmaker U1, read
    ({"led cavity_led": {"color_data": [[0.0, 0.0, 0.0, 0.0]]}}, False),
    ({"led cavity_led": {"color_data": []}}, None),
    ({}, None),
])
def test_light_on_reads_the_light_the_light_action_drives(objects, expect):
    assert moonraker.light_on(objects) is expect
    ex = moonraker.parse_extras(objects)
    assert ex.get("light_on") is expect if expect is not None else "light_on" not in ex


@pytest.mark.parametrize("mode,expect", [("on", True), ("off", False), ("flashing", True)])
def test_bambu_light_on_from_lights_report(mode, expect):
    st = {"lights_report": [{"node": "work_light", "mode": "off"}, {"node": "chamber_light", "mode": mode}]}
    assert bambu.parse_extras(st)["light_on"] is expect
    assert "light_on" not in bambu.parse_extras({})


# ---------------- the app's heater words reach Klipper ----------------
def _moon(model, objs):
    d = MoonrakerDriver({"id": "p", "family": "moonraker", "brand": "x", "model": model}, "x.local")
    d._objects_list = set(objs)
    d._caps = d._compute_caps()
    return d


@pytest.mark.parametrize("args,line", [
    ({"heater": "nozzle", "target": 215}, "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=215"),
    ({"heater": "nozzle", "tool": "extruder2", "target": 220}, "SET_HEATER_TEMPERATURE HEATER=extruder2 TARGET=220"),
    ({"heater": "bed", "target": 60}, "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60"),
    ({"heater": "extruder3", "target": 200}, "SET_HEATER_TEMPERATURE HEATER=extruder3 TARGET=200"),   # Klipper words still pass
    ({"heater": "heater_bed", "target": 0}, "SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0"),
])
def test_app_heater_words_become_klipper_heaters(args, line):
    assert _moon("U1", U1_FOUR_HEADS).commands_for("temp", args) == [line]


def test_bare_nozzle_means_the_head_in_use_now():
    d = _moon("U1", U1_FOUR_HEADS)
    d._state = {"toolhead": {"extruder": "extruder1"}}
    assert d.commands_for("temp", {"heater": "nozzle", "target": 210}) == \
        ["SET_HEATER_TEMPERATURE HEATER=extruder1 TARGET=210"]


def test_a_head_the_printer_does_not_have_is_still_refused():
    from printerpilot_hub.drivers.base import BadArgs
    with pytest.raises(BadArgs):
        _moon("SV08 Max", SV08_OBJECTS).commands_for("temp", {"heater": "nozzle", "tool": "extruder2", "target": 200})


# ---------------- temperature mid-print: a tune inside the band, a card outside it ----------------
class Wrap(FakeDriver):
    def __init__(self, real, state):
        super().__init__("wrap", state)
        self.real = real
        self.identity = dict(real.identity)

    def commands_for(self, action, args):
        return self.real.commands_for(action, args)


def _drivers():
    return {
        "sv08": _moon("SV08 Max", SV08_OBJECTS),
        "u1": _moon("U1", U1_FOUR_HEADS),
        "a1": BambuDriver({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"}, "h", {"serial": "S"}),
    }


async def _run(real, state, args):
    w = Wrap(real, state)
    ex = Executor(lambda pid: w, AuditLog(), kill_switch=lambda: False, profiles=Profiles())
    r = await ex.execute("wrap", {"action": "temp", "args": args, "expect_state": state})
    return r, w


@pytest.mark.parametrize("name", ["sv08", "u1", "a1"])
@pytest.mark.parametrize("state", ["printing", "paused"])
@pytest.mark.parametrize("args,passes", [
    ({"heater": "nozzle", "target": 215}, True),
    ({"heater": "nozzle", "target": 170}, True),
    ({"heater": "nozzle", "target": 300}, True),
    ({"heater": "bed", "target": 60}, True),
    ({"heater": "bed", "target": 110}, True),
    ({"heater": "nozzle", "target": 0}, False),        # OFF mid-print: the print-killer, always a card
    ({"heater": "nozzle", "target": 150}, False),
    ({"heater": "bed", "target": 0}, False),
    # A cold bed mid-print used to be a card here; it is refused outright (the 50 C floor has no approval route), which
    # `test_h3c_ready.test_a_bed_under_50_mid_print_is_refused_not_carded` pins. 45 is NOT in this table.
])
async def test_temp_mid_print_passes_in_band_and_cards_outside(name, state, args, passes):
    r, w = await _run(_drivers()[name], state, args)
    if passes:
        assert r.status == 200, r.body
        assert len(w.sent) == 1
    else:
        assert r.status == 428 and w.sent == []
        assert "freeze the nozzle" in r.body["card"]["why_risky"]


@pytest.mark.parametrize("name", ["sv08", "u1", "a1"])
@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_a_cold_bed_mid_print_is_refused_on_every_real_driver(name, state):
    r, w = await _run(_drivers()[name], state, {"heater": "bed", "target": 30})
    assert r.status == 422 and r.body["error"] == "bed_floor" and w.sent == []


async def test_every_u1_head_is_in_the_band():
    for tool in ("extruder", "extruder1", "extruder2", "extruder3"):
        r, w = await _run(_drivers()["u1"], "printing", {"heater": "nozzle", "tool": tool, "target": 220})
        assert r.status == 200 and len(w.sent) == 1, (tool, r.body)


async def test_idle_temp_is_unchanged_free_including_off():
    r, w = await _run(_drivers()["sv08"], "idle", {"heater": "nozzle", "target": 0})
    assert r.status == 200 and len(w.sent) == 1
