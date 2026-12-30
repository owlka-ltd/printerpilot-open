"""WAVE 3a: SET A REEL'S COLOUR BY TAPPING ITS SLOT (Bambu `ams_filament_setting`, U1 edit-filament).

The ONE new printer command of the wave. Nothing here talks to a printer: a fake MQTT client plays the Bambu, and the U1 is a
driver with a fixture state that never sends. Fixtures: tests/fixtures/bambu_a1.json (captured A1: the four AMS lite trays are
untagged generic spools), h3c_real_mapping.json (a Bambu H3C rack) and u1_live_loaded.json.
"""
import copy
import json
from pathlib import Path

import pytest

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers import bambu, bambu_mapping, moonraker
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.drivers.base import BadArgs
from printerpilot_hub.executor import Executor, ACTIONS
from printerpilot_hub.models import CAPABILITIES

FIX = Path(__file__).parent / "fixtures"


def a1_state(gcode_state="IDLE"):
    st = copy.deepcopy(json.loads((FIX / "bambu_a1.json").read_text())["print"])
    st["gcode_state"] = gcode_state
    return st


class FakeMqtt:
    def __init__(self):
        self.published = []

    def publish(self, topic, payload, qos=0):
        self.published.append(json.loads(payload))
        info = type("Info", (), {})()
        info.wait_for_publish = lambda t=None: None
        info.is_published = lambda: True
        return info


class Printer(BambuDriver):
    """A driver whose state is whatever the test says; `current_state` is the contract state of that report."""
    async def current_state(self):
        return bambu.STATE_MAP.get(self._state.get("gcode_state", "IDLE"), "idle")


def driver(state, model="A1"):
    d = Printer({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": model, "name": "A1"}, "127.0.0.1",
                {"serial": "X", "access_code": "Y"})
    d._state, d._client, d._connected = state, FakeMqtt(), True
    return d


def executor(d, tmp_path):
    return Executor(lambda pid: d, AuditLog(tmp_path / "audit.jsonl"), kill_switch=lambda: False), AuditLog(tmp_path / "audit.jsonl")


def body(slot=0, colour="#1E90FF", expect="idle", token=None):
    b = {"action": "slot_colour", "args": {"slot": slot, "colour_hex": colour}, "expect_state": expect}
    if token:
        b["confirm_token"] = token
    return b


def set_tag(state, tray_index):
    state["ams"]["ams"][0]["tray"][tray_index]["tag_uid"] = "A1B2C3D4E5F60718"
    return state


# ---------------------------------------------------------------- the message
def test_the_payload_echoes_every_field_except_the_colour():
    st = a1_state()
    tray = st["ams"]["ams"][0]["tray"][2]            # PLA Matte, GFA01, 190-230
    tray["tray_type"] = "PETG"                       # a type that is not the fixture's PLA, so a constant would show
    msg = bambu_mapping.slot_colour_payload(st, 2, "#1e90ff", "a1")["print"]
    assert msg == {"sequence_id": "0", "command": "ams_filament_setting", "ams_id": 0, "tray_id": 2,
                   "tray_color": "1E90FFFF", "tray_info_idx": tray["tray_info_idx"], "tray_type": tray["tray_type"],
                   "nozzle_temp_min": 190, "nozzle_temp_max": 230}
    assert "extrusion_cali_sel" not in msg           # the filament profile is unchanged, so is the pressure advance


def test_setting_id_is_echoed_when_the_tray_reports_one_and_left_out_when_it_does_not():
    """Bambu Studio sends `setting_id` and reads it off the tray report; ha-bambulab omits it. Echo, never invent."""
    st = a1_state()
    assert "setting_id" not in bambu_mapping.slot_colour_payload(st, 2, "#112233", "a1")["print"]
    st["ams"]["ams"][0]["tray"][2]["setting_id"] = "GFSA01_07"
    assert bambu_mapping.slot_colour_payload(st, 2, "#112233", "a1")["print"]["setting_id"] == "GFSA01_07"
    st["ams"]["ams"][0]["tray"][2]["setting_id"] = ""
    assert "setting_id" not in bambu_mapping.slot_colour_payload(st, 2, "#112233", "a1")["print"]


def test_the_canonical_form_names_the_unit_tray_and_colour():
    d = driver(a1_state())
    assert d.commands_for("slot_colour", {"slot": 3, "colour_hex": "#00ff00"}) == [
        "BAMBU_AMS_FILAMENT_SETTING AMS=0 TRAY=3 COLOR=00FF00"]


@pytest.mark.parametrize("colour", ["", "red", "#12345", "#1234567", "12345G", None])
def test_a_bad_colour_is_a_422(colour, tmp_path):
    import asyncio
    ex, _ = executor(driver(a1_state()), tmp_path)
    r = asyncio.run(ex.execute("a1", body(colour=colour)))
    assert r.status == 422


# ---------------------------------------------------------------- the executor
async def test_idle_passes_and_publishes_exactly_one_message(tmp_path):
    d = driver(a1_state())
    ex, audit = executor(d, tmp_path)
    r = await ex.execute("a1", body(slot=1, colour="#FF0000"))
    assert r.status == 200, r.body
    sent = [m for m in d._client.published if m["print"]["command"] == "ams_filament_setting"]
    assert len(sent) == 1 and sent[0]["print"]["tray_color"] == "FF0000FF" and sent[0]["print"]["tray_id"] == 1
    row = [x for x in audit.read() if x["action"] == "slot_colour"][-1]
    assert row["form"] == "BAMBU_AMS_FILAMENT_SETTING AMS=0 TRAY=1 COLOR=FF0000"      # the audit line carries it


async def test_a_refusal_by_the_printer_is_not_shown_as_success(tmp_path):
    d = driver(a1_state())
    ex, _ = executor(d, tmp_path)
    orig = d._client.publish

    def refuse(topic, payload, qos=0):
        info = orig(topic, payload, qos)
        d._on_message(None, None, type("M", (), {"payload": json.dumps(
            {"print": {"command": "ams_filament_setting", "result": "fail", "reason": "nope",
                       "sequence_id": json.loads(payload)["print"]["sequence_id"]}}).encode()})())
        return info
    d._client.publish = refuse
    r = await ex.execute("a1", body())
    assert r.status == 502 and "refused" in r.body["reason"]


async def test_printing_an_unused_tray_needs_the_card_and_then_goes(tmp_path):
    st = a1_state("RUNNING")
    st["mapping"] = [1]                              # the job's one filament is on AMS 1, tray 2 (id 1)
    st["ams"]["tray_now"] = "1"
    d = driver(st)
    ex, _ = executor(d, tmp_path)
    r = await ex.execute("a1", body(slot=3, expect="printing"))
    assert r.status == 428 and d._client.published == []
    assert "reel's colour" in r.body["card"]["title"]
    r2 = await ex.execute("a1", body(slot=3, expect="printing", token=r.body["confirm_token"]))
    assert r2.status == 200


async def test_a_tray_the_job_uses_is_409_even_with_a_valid_confirm_token(tmp_path):
    st = a1_state("PAUSE")
    st["mapping"] = [2]                              # print.mapping: (ams_id << 8) | slot_id -> unit 0, tray 2
    d = driver(st)
    ex, _ = executor(d, tmp_path)
    r = await ex.execute("a1", body(slot=2, expect="paused"))
    assert r.status == 409 and "feeding the print" in r.body["reason"]
    assert "confirm_token" not in r.body             # no card is ever issued for it
    assert d._client.published == []
    # and a token issued for ANOTHER tray does not help
    other = await ex.execute("a1", body(slot=3, expect="paused"))
    r3 = await ex.execute("a1", body(slot=2, expect="paused", token=other.body["confirm_token"]))
    assert r3.status == 409 and d._client.published == []


async def test_the_feeding_tray_is_locked_too(tmp_path):
    st = a1_state("RUNNING")
    st["ams"]["tray_now"] = "3"
    d = driver(st)
    ex, _ = executor(d, tmp_path)
    assert (await ex.execute("a1", body(slot=3, expect="printing"))).status == 409


# ---------------------------------------------------------------- which reels are refused (422)
@pytest.mark.parametrize("make,slot,sentence", [
    (lambda: set_tag(a1_state(), 0), 0, "read from the reel's tag"),         # an RFID-read reel
    (lambda: a1_state(), 9, "empty"),                                        # a slot the report does not have
])
async def test_reels_that_may_not_be_changed_are_422_with_a_sentence(make, slot, sentence, tmp_path):
    d = driver(make())
    ex, _ = executor(d, tmp_path)
    r = await ex.execute("a1", body(slot=slot))
    assert r.status == 422 and sentence in r.body["reason"], r.body
    assert d._client.published == []


async def test_a_reel_with_no_material_is_refused_not_invented(tmp_path):
    st = a1_state()
    st["ams"]["ams"][0]["tray"][0]["tray_info_idx"] = ""
    d = driver(st)
    ex, _ = executor(d, tmp_path)
    r = await ex.execute("a1", body(slot=0))
    assert r.status == 422 and "material on the printer first" in r.body["reason"]


def h3c_state(vir=False):
    st = copy.deepcopy(json.loads((FIX / "h3c_real_mapping.json").read_text()))
    st["gcode_state"] = "IDLE"
    if vir:
        st["vir_slot"] = [{"id": "250", "tray_type": "PLA", "tray_info_idx": "GFA00", "tray_color": "FF0000FF", "state": 11}]
    return st


async def test_h3c_vir_slot_tray_is_refused_until_a_live_report_confirms_it(tmp_path):
    st = h3c_state(vir=True)
    d = driver(st, model="H3C")
    flags = bambu.parse_status(st, printer_id="h3c", model="H3C")["materials"]
    virt = [m for m in flags if m.get("source") == "vir_slot"][0]
    assert virt["colour_settable"] is False and "not been checked" in virt["colour_not_settable_why"]
    ex, _ = executor(d, tmp_path)
    r = await ex.execute("a1", body(slot=virt["slot"]))
    assert r.status == 422 and d._client.published == []


# ---------------------------------------------------------------- the external spool is A1 only
def with_external(st):
    st["vt_tray"] = {"id": "254", "tray_type": "PLA", "tray_color": "336699FF", "tray_info_idx": "GFL99",
                     "nozzle_temp_min": "190", "nozzle_temp_max": "230", "tag_uid": "0000000000000000",
                     "tray_uuid": "00000000000000000000000000000000"}
    return st


def test_the_external_spool_sends_ams_255_tray_254_on_the_a1_only():
    a1 = bambu_mapping.slot_colour_payload(with_external(a1_state()), 254, "#112233", "a1")["print"]
    assert (a1["ams_id"], a1["tray_id"], a1["tray_color"]) == (255, 254, "112233FF")
    st = with_external(h3c_state())
    ok, why = bambu_mapping.colour_settable(st, 254, "h3c")
    assert not ok and "external spool has not been checked" in why
    with pytest.raises(bambu_mapping.ColourProblem):
        bambu_mapping.slot_colour_payload(st, 254, "#112233", "h3c")


# ---------------------------------------------------------------- the flags, per row of the spec's table
def materials(st, model, **kw):
    return {m["slot"]: m for m in bambu.parse_status(st, printer_id="p", model=model)["materials"]}


def test_flags_a1_typed_in_trays_are_settable_and_rfid_ones_are_not():
    st = set_tag(a1_state("IDLE"), 1)
    m = materials(st, "A1")
    assert m[0]["colour_settable"] is True and m[0]["colour_not_settable_why"] is None
    assert m[1]["colour_settable"] is False and m[1]["colour_not_settable_why"] == "Colour read from the reel's tag."


def test_flags_h3c_rack_tray_typed_in_is_settable_with_the_measured_numbering():
    st = h3c_state()
    m = materials(st, "H3C")
    assert m[516]["colour_settable"] is True                       # AMS id 32, tray 4: 32 * 16 + 4
    msg = bambu_mapping.slot_colour_payload(st, 516, "#FF8800", "h3c")["print"]
    assert (msg["ams_id"], msg["tray_id"]) == (32, 4)


def test_flags_say_the_job_uses_it_while_printing_and_offer_the_others():
    st = a1_state("RUNNING")
    st["mapping"] = [1]
    st["ams"]["tray_now"] = "255"
    m = materials(st, "A1")
    assert m[1]["colour_settable"] is False and m[1]["colour_not_settable_why"] == "Change this colour after the print."
    assert m[0]["colour_settable"] is True


def test_an_unknown_model_gets_no_button():
    m = materials(a1_state(), "P1S")
    assert all(not x["colour_settable"] and "printer's screen" in x["colour_not_settable_why"] for x in m.values())


def test_the_capability_is_declared_for_the_a1_and_h3c_only_and_is_a_known_name():
    assert "set_slot_colour" in CAPABILITIES and "slot_colour" in ACTIONS
    assert "set_slot_colour" in driver(a1_state()).capabilities
    assert "set_slot_colour" in driver(h3c_state(), model="H3C").capabilities
    assert "set_slot_colour" not in driver(a1_state(), model="P1S").capabilities
    from printerpilot_hub.drivers.base import Unsupported
    with pytest.raises(Unsupported):
        driver(a1_state(), model="P1S").commands_for("slot_colour", {"slot": 0, "colour_hex": "#112233"})


def test_it_is_not_on_any_mid_print_allowlist():
    from printerpilot_hub.safety import Profiles
    prof = Profiles().for_printer({"family": "bambu", "brand": "Bambu Lab", "model": "A1"})
    from printerpilot_hub.executor import classify
    c = classify(prof, "slot_colour", {"slot": 0, "colour_hex": "#112233"},
                 ["BAMBU_AMS_FILAMENT_SETTING AMS=0 TRAY=0 COLOR=112233"], "printing")
    assert c.needs_token
    assert "slot_colour" not in json.dumps(json.loads((Path(bambu.__file__).parents[1] / "safety_profiles.json").read_text()))


# ================================================================ Snapmaker U1 (Decision 1 = yes)
U1 = json.loads((FIX / "u1_live_loaded.json").read_text())


def u1_driver(print_state="standby", official=None, multi_at=None):
    ptc = copy.deepcopy(U1["print_task_config"])
    if official is not None:
        ptc["filament_official"] = official
    if multi_at is not None:
        ptc["filament_color_multi"][multi_at] = {"nums": 2, "alpha": 255, "mode": 0, "colors": ["FF0000", "0000FF"]}
    d = moonraker.MoonrakerDriver({"id": "u1", "family": "moonraker", "brand": "Snapmaker", "model": "U1"}, "127.0.0.1:1")
    d._objects_list = ["print_task_config", "extruder", "extruder1", "extruder2", "extruder3", "toolhead", "gcode_move"]
    d._caps = d._compute_caps()
    d._state = {"print_task_config": ptc, "print_stats": {"state": print_state}}
    return d


def u1_materials(state="standby", **kw):
    d = u1_driver(state, **kw)
    return {m["slot"]: m for m in moonraker.parse_status(d._state, printer_id="u1")["materials"]}


def test_u1_command_changes_only_the_colour_and_keeps_the_alpha_and_never_forces():
    d = u1_driver()
    (line,) = d.commands_for("slot_colour", {"slot": 2, "colour_hex": "#1e90ff"})
    assert line == "SET_PRINT_FILAMENT_CONFIG CONFIG_EXTRUDER=2 FILAMENT_COLOR_RGBA=1E90FFFF"
    assert "FORCE" not in line and "FILAMENT_TYPE" not in line and "VENDOR" not in line
    d._state["print_task_config"]["filament_color_rgba"][2] = "F55A7C80"
    assert d.commands_for("slot_colour", {"slot": 2, "colour_hex": "#1E90FF"})[0].endswith("FILAMENT_COLOR_RGBA=1E90FF80")


def test_u1_flags_hand_entered_heads_are_settable_when_idle():
    m = u1_materials()
    assert all(x["colour_settable"] is True and x["colour_not_settable_why"] is None for x in m.values())
    assert "set_slot_colour" in u1_driver().capabilities


def test_u1_official_reel_is_not_settable_and_the_command_is_refused():
    off = [False, True, False, False]
    m = u1_materials(official=off)
    assert m[1]["colour_settable"] is False and "official Snapmaker reel" in m[1]["colour_not_settable_why"]
    assert m[0]["colour_settable"] is True
    with pytest.raises(BadArgs):
        u1_driver(official=off).commands_for("slot_colour", {"slot": 1, "colour_hex": "#112233"})


def test_u1_multi_colour_and_unreported_reels_say_to_use_the_screen():
    m = u1_materials(multi_at=3)
    assert m[3]["colour_settable"] is False and m[3]["colour_not_settable_why"] == "Set it on the U1's screen: Filament > Edit."
    d = u1_driver()
    del d._state["print_task_config"]["filament_official"]            # the report did not say: never guessed
    with pytest.raises(BadArgs):
        d.commands_for("slot_colour", {"slot": 0, "colour_hex": "#112233"})


@pytest.mark.parametrize("state", ["printing", "paused"])
def test_u1_has_no_button_while_printing_or_paused(state):
    m = u1_materials(state)
    assert all(x["colour_settable"] is False and x["colour_not_settable_why"] == "Change this colour after the print."
               for x in m.values())


@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_u1_colour_edit_is_409_while_printing_even_with_a_token(state, tmp_path):
    d = u1_driver(state)

    async def cur():
        return state
    d.current_state = cur
    sent = []

    async def send(action, args):
        sent.append(action)
        return {}
    d.send = send
    ex, _ = executor(d, tmp_path)
    r = await ex.execute("u1", body(slot=0, expect=state))
    assert r.status == 409 and sent == []


async def test_u1_idle_edit_passes_and_audit_carries_the_form(tmp_path):
    d = u1_driver()

    async def cur():
        return "idle"
    d.current_state = cur
    sent = []

    async def send(action, args):
        sent.append(d.script_for(action, args))
        return {}
    d.send = send
    ex, audit = executor(d, tmp_path)
    r = await ex.execute("u1", body(slot=3, colour="#00FF00"))
    assert r.status == 200 and sent == [["SET_PRINT_FILAMENT_CONFIG CONFIG_EXTRUDER=3 FILAMENT_COLOR_RGBA=00FF00FF"]]
    assert audit.read()[-1]["form"].startswith("SET_PRINT_FILAMENT_CONFIG CONFIG_EXTRUDER=3")
