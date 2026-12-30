"""Safety routing of the parity command actions (docs/HUB-API-EXTENSIONS.md section 3).

Rules pinned here: jog / home / extrude / calibrate / exclude_object / temp / start are NEVER pre-approved
mid-print (a 428 card), are free when idle; M112 / FIRMWARE_RESTART / RESTART always card; speed and flow
outside the printer-safety range card in every state; and the verified pre-approved list was not widened.
"""
import json

import pytest

from printerpilot_hub import safety
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.executor import Executor, classify
from printerpilot_hub.safety import Profiles

from fakes import FakeDriver


class BambuFake(BambuDriver):
    """The real Bambu command builder with no network: only state and send() are replaced."""

    def __init__(self, state="printing"):
        super().__init__({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1", "name": "A1",
                          "shape": "bedslinger", "colour": "#111"}, "fake.local", {"serial": "X"})
        self.state, self.sent = state, []

    async def current_state(self):
        return self.state

    async def send(self, action, args):
        self.sent.append((action, dict(args)))
        return {"ok": True}


@pytest.fixture
def env():
    drivers = {"sv08-max": FakeDriver("sv08-max", "printing"), "u1": FakeDriver("u1", "printing"),
               "a1": BambuFake("printing")}
    return Executor(lambda pid: drivers.get(pid), AuditLog(), clock=lambda: 1000.0), drivers


async def run(ex, pid, action, args, expect, token=None):
    body = {"action": action, "args": args, "expect_state": expect}
    if token:
        body["confirm_token"] = token
    return await ex.execute(pid, body)


NEW_MOVES = [
    ("jog", {"axis": "X", "distance": 10}),
    ("jog", {"axis": "Z", "distance": -5}),
    ("home", {"axes": "XY"}), ("home", {"axes": "Z"}), ("home", {"axes": "ALL"}),
    ("extrude", {"length": 10, "speed": 5}), ("extrude", {"length": -5, "speed": 5}),
    ("exclude_object", {"names": ["CUBE_ID_0_COPY_0"]}),
    ("exclude_object", {"names": ["A_ID_0", "B_ID_1", "C_ID_2"]}),
]


@pytest.mark.parametrize("pid", ["sv08-max", "u1"])
@pytest.mark.parametrize("state", ["printing", "paused"])
@pytest.mark.parametrize("action,args", NEW_MOVES)
async def test_new_moves_card_mid_print_and_send_nothing(env, pid, state, action, args):
    ex, drivers = env
    drivers[pid].state = state
    r = await run(ex, pid, action, args, state)
    assert r.status == 428 and r.body["confirm_token"] and r.body["card"]["what_happens"]
    assert drivers[pid].sent == []


@pytest.mark.parametrize("pid", ["sv08-max", "u1"])
@pytest.mark.parametrize("action,args", NEW_MOVES)
async def test_new_moves_are_free_when_idle(env, pid, action, args):
    ex, drivers = env
    drivers[pid].state = "idle"
    r = await run(ex, pid, action, args, "idle")
    assert r.status == 200 and [a for a, _ in drivers[pid].sent] == [action]


async def test_a_confirm_token_releases_a_mid_print_move(env):
    ex, drivers = env
    args = {"axis": "Y", "distance": 5}
    tok = (await run(ex, "sv08-max", "jog", args, "printing")).body["confirm_token"]
    assert (await run(ex, "sv08-max", "jog", args, "printing", tok)).status == 200
    assert drivers["sv08-max"].sent == [("jog", args)]
    assert (await run(ex, "sv08-max", "jog", args, "printing", tok)).status == 428   # single use


async def test_exclude_object_is_one_card_for_the_whole_selection(env):
    ex, drivers = env
    names = ["A_ID_0", "B_ID_1", "C_ID_2"]
    r = await run(ex, "u1", "exclude_object", {"names": names}, "printing")
    assert r.status == 428
    for n in names:
        assert n in r.body["card"]["what_happens"]
    tok = r.body["confirm_token"]
    assert (await run(ex, "u1", "exclude_object", {"names": names}, "printing", tok)).status == 200
    assert drivers["u1"].sent == [("exclude_object", {"names": names})]       # one send, one card


async def test_the_forms_sent_are_the_ones_classified(env):
    _, drivers = env
    d = drivers["sv08-max"]
    assert d.commands_for("jog", {"axis": "X", "distance": 10}) == ["G91", "G1 X10 F6000", "G90"]
    assert d.commands_for("jog", {"axis": "z", "distance": -2.5}) == ["G91", "G1 Z-2.5 F600", "G90"]
    assert d.commands_for("home", {"axes": "XY"}) == ["G28 X Y"]
    assert d.commands_for("home", {"axes": "all"}) == ["G28"]
    assert d.commands_for("extrude", {"length": 10, "speed": 5}) == ["G92 E0", "G1 E10 F300"]
    assert d.commands_for("exclude_object", {"names": ["A_0", "B.STL_ID_1"]}) == [
        "EXCLUDE_OBJECT NAME=A_0", "EXCLUDE_OBJECT NAME=B.STL_ID_1"]


@pytest.mark.parametrize("action,args", [
    ("jog", {"axis": "W", "distance": 1}), ("jog", {"axis": "X", "distance": 0}), ("jog", {"axis": "X", "distance": 500}),
    ("jog", {"axis": "X"}), ("home", {"axes": "XYZ"}), ("home", {}), ("extrude", {"length": 0, "speed": 5}),
    ("extrude", {"length": 9999, "speed": 5}), ("extrude", {"speed": 5}),
    ("exclude_object", {"names": []}), ("exclude_object", {}), ("exclude_object", {"names": "A"}),
    ("exclude_object", {"names": ["A B"]}), ("exclude_object", {"names": ["A=1"]}), ("exclude_object", {"names": ["A\nM112"]}),
    ("light", {"on": True, "mode": "strobe"}), ("light", {"on": False, "mode": "flashing"}),
])
async def test_bad_new_requests_are_422_and_send_nothing(env, action, args):
    ex, drivers = env
    drivers["sv08-max"].state = "idle"
    r = await run(ex, "sv08-max", action, args, "idle")
    assert r.status == 422 and drivers["sv08-max"].sent == []


async def test_a_name_that_could_smuggle_a_second_command_is_refused(env):
    # the injection guard lives in the driver's builder, which classification calls first
    _, drivers = env
    from printerpilot_hub.drivers.base import BadArgs
    with pytest.raises(BadArgs):
        drivers["sv08-max"].commands_for("exclude_object", {"names": ["A\nM112"]})


# ---------------- console and the always-card words ----------------
@pytest.mark.parametrize("state", ["idle", "printing", "paused"])
@pytest.mark.parametrize("line", ["M112", "m112", "FIRMWARE_RESTART", "RESTART", "  restart", "M117 hi\nM112"])
async def test_emergency_and_restart_lines_always_card(env, state, line):
    ex, drivers = env
    drivers["sv08-max"].state = state
    r = await run(ex, "sv08-max", "gcode", {"line": line}, state)
    assert r.status == 428 and drivers["sv08-max"].sent == []
    assert "always needs your confirmation" in r.body["card"]["why_risky"]


async def test_console_lines_use_the_same_allowlist(env):
    ex, drivers = env
    ok = await run(ex, "sv08-max", "gcode", {"line": "M117 hello"}, "printing")
    assert ok.status == 200
    # A heater line typed in the console is held to the SAME band as the typed temperature control: a working
    # temperature passes, OFF mid-print cards.
    assert (await run(ex, "sv08-max", "gcode", {"line": "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=200"},
                      "printing")).status == 200
    for line in ("G28", "G1 X10", "EXCLUDE_OBJECT NAME=A", "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=0", "G91"):
        assert (await run(ex, "sv08-max", "gcode", {"line": line}, "printing")).status == 428, line
    assert len(drivers["sv08-max"].sent) == 2


async def test_console_reply_text_is_returned(env):
    ex, drivers = env

    async def send(action, args):
        return {"ok": True, "response": "// Klipper state: Ready"}
    drivers["sv08-max"].send = send
    drivers["sv08-max"].state = "idle"
    r = await run(ex, "sv08-max", "gcode", {"line": "STATUS"}, "idle")
    assert r.status == 200 and r.body["response"] == "// Klipper state: Ready"


# ---------------- speed / flow range ----------------
@pytest.mark.parametrize("state", ["idle", "printing", "paused"])
@pytest.mark.parametrize("action,pct", [("speed", 49), ("speed", 151), ("speed", 250), ("flow", 79), ("flow", 121)])
async def test_speed_and_flow_outside_the_safe_range_card_in_every_state(env, state, action, pct):
    ex, drivers = env
    drivers["sv08-max"].state = state
    r = await run(ex, "sv08-max", action, {"pct": pct}, state)
    assert r.status == 428 and "outside the range" in r.body["card"]["why_risky"]
    assert drivers["sv08-max"].sent == []


@pytest.mark.parametrize("action,pct", [("speed", 50), ("speed", 150), ("flow", 80), ("flow", 120)])
async def test_speed_and_flow_inside_the_range_pass_mid_print(env, action, pct):
    ex, drivers = env
    assert (await run(ex, "sv08-max", action, {"pct": pct}, "printing")).status == 200


async def test_bambu_speed_beyond_its_levels_is_refused_not_faked(env):
    ex, drivers = env
    r = await run(ex, "a1", "speed", {"pct": 200}, "printing")
    assert r.status in (422, 428)           # a card first; the driver can only do 50-150 (levels 1-3)
    assert drivers["a1"].sent == []


# ---------------- light flash ----------------
async def test_bambu_light_flashing_uses_the_real_ledctrl_message_and_always_cards_mid_print(env):
    ex, drivers = env
    a1 = drivers["a1"]
    kind, payload = a1.build_message("light", {"on": True, "mode": "flashing"})
    assert kind == "system" and payload["system"] == {
        "sequence_id": "0", "command": "ledctrl", "led_node": "chamber_light", "led_mode": "flashing",
        "led_on_time": 500, "led_off_time": 500, "loop_times": 0, "interval_time": 0}
    r = await run(ex, "a1", "light", {"on": True, "mode": "flashing"}, "printing")
    assert r.status == 428 and a1.sent == []                    # flashing is not a verified form
    assert (await run(ex, "a1", "light", {"on": True}, "printing")).status == 200    # plain on still is
    a1.state = "idle"
    assert (await run(ex, "a1", "light", {"on": True, "mode": "flashing"}, "idle")).status == 200


async def test_klipper_light_flashing_is_unsupported(env):
    ex, drivers = env
    drivers["sv08-max"].state = "idle"
    r = await run(ex, "sv08-max", "light", {"on": True, "mode": "flashing"}, "idle")
    assert r.status == 422 and "Bambu" in r.body["fix"] + r.body["reason"]


@pytest.mark.parametrize("action,args", [("jog", {"axis": "X", "distance": 1}), ("home", {"axes": "ALL"}),
                                         ("extrude", {"length": 5, "speed": 5}),
                                         ("exclude_object", {"names": ["A"]})])
async def test_bambu_has_no_such_actions(env, action, args):
    ex, drivers = env
    drivers["a1"].state = "idle"
    r = await run(ex, "a1", action, args, "idle")
    assert r.status == 422 and drivers["a1"].sent == []


# ---------------- the pre-approved list did not grow ----------------
# `temp` was added DELIBERATELY (the live controls: the user asked for temperature beside speed and flow, and a nudge inside a
# working band is as reversible as either). It is the one addition; anything else is still a failure here, and
# `test_live_controls.py` pins that OFF or a cold target mid-print still cards.
ORIGINAL_ACTIONS = {"pause", "resume", "stop", "speed", "flow", "fan", "light", "z_offset", "message", "purifier",
                    "temp"}


def test_the_verified_list_has_no_new_actions():
    doc = safety.load()
    assert set(doc["universal_actions"]) == ORIGINAL_ACTIONS
    entries = [e for f in doc["families"].values() for e in f["forms"]]
    entries += [e for m in doc["models"].values() for e in m["forms"]]
    assert {e["action"] for e in entries} <= ORIGINAL_ACTIONS
    text = json.dumps(doc)
    for word in ("G91", "G28", "EXCLUDE_OBJECT", "G92", "flashing"):
        assert word not in text


@pytest.mark.parametrize("pid,model", [("sv08-max", ("Sovol", "SV08 Max")), ("u1", ("Snapmaker", "U1")),
                                       ("a1", ("Bambu Lab", "A1"))])
@pytest.mark.parametrize("action,args", NEW_MOVES + [("calibrate", {"kind": "qgl"}), ("temp", {"heater": "nozzle", "target": 200})])
def test_classify_cards_every_new_action_for_every_known_printer(pid, model, action, args):
    fam = "bambu" if pid == "a1" else "moonraker"
    prof = Profiles().for_printer({"id": pid, "family": fam, "brand": model[0], "model": model[1]})
    forms = [f"{action.upper()} {args}"]
    for state in ("printing", "paused"):
        assert classify(prof, action, args, forms, state).needs_token
    assert not classify(prof, action, args, forms, "idle").needs_token


def test_the_bambu_ceiling_constant_is_the_profiles_own_ceiling():
    """`bambu.PREAPPROVED_SPEED_MAX_PCT` decides when the 166% setting becomes a candidate, and it
    is the same fact as the profile's `universal_actions.speed.max`. A driver has no Profiles
    object, so the number is written twice; this is what stops the two copies drifting into two
    different facts. Move the profile's ceiling and this fails rather than the driver quietly
    rounding a request past the new one."""
    from printerpilot_hub.drivers import bambu

    assert bambu.PREAPPROVED_SPEED_MAX_PCT == Profiles().universal["speed"]["max"]
