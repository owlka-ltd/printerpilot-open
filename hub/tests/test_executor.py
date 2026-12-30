import pytest

from printerpilot_hub import paths
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers.base import BadArgs, DriverError, Unsupported
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.executor import Executor, classify
from printerpilot_hub.safety import Profiles

from fakes import FakeDriver, OfflineDriver


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def env():
    drivers = {"sv08-max": FakeDriver("sv08-max", "printing"), "u1": FakeDriver("u1", "printing")}
    clock = Clock()
    audit = AuditLog()
    ex = Executor(lambda pid: drivers.get(pid), audit, clock=clock)
    return ex, drivers, clock, audit


async def run(ex, pid="sv08-max", action="pause", args=None, expect="printing", token=None):
    body = {"action": action, "args": args or {}, "expect_state": expect}
    if token:
        body["confirm_token"] = token
    return await ex.execute(pid, body)


# ---------------- verified profile entries pass mid-print ----------------
COMMON_ALLOWED = [
    ("pause", {}), ("resume", {}), ("stop", {}) ,
    ("speed", {"pct": 50}), ("speed", {"pct": 150}), ("flow", {"pct": 80}), ("flow", {"pct": 120}),
    ("fan", {"name": "fan0", "pct": 40}),
    ("gcode", {"line": "M117 hello"}), ("gcode", {"line": "SET_GCODE_OFFSET Z_ADJUST=0.02 MOVE=0"}),
    ("gcode", {"line": "M220 S100"}), ("gcode", {"line": "M221 S95"}),
    ("gcode", {"line": "SET_FAN_SPEED FAN=fan0 SPEED=0.5"}),
    ("gcode", {"line": "PAUSE"}), ("gcode", {"line": "resume"}), ("gcode", {"line": "CANCEL_PRINT_CONFIRMED"}),
]
SV08_ONLY_ALLOWED = [
    ("light", {"on": True}), ("light", {"on": False}),
    ("gcode", {"line": "mainled_on"}), ("gcode", {"line": "mainled_off"}), ("gcode", {"line": "MAINLED_ON"}),
    ("gcode", {"line": "SET_PIN PIN=main_led VALUE=0"}), ("gcode", {"line": "SET_PIN PIN=main_led VALUE=1"}),
]
U1_ONLY_ALLOWED = [
    ("light", {"on": True}), ("light", {"on": False}),
    ("gcode", {"line": "SET_LED LED=cavity_led WHITE=1"}), ("gcode", {"line": "SET_LED LED=cavity_led WHITE=0"}),
    ("gcode", {"line": "SET_LED LED=cavity_led RED=0.5 GREEN=0 BLUE=1"}),
    ("gcode", {"line": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=0 FAN_SPEED=0.6"}),
]
CASES = ([("sv08-max", a, g) for a, g in COMMON_ALLOWED + SV08_ONLY_ALLOWED]
         + [("u1", a, g) for a, g in COMMON_ALLOWED if a != "stop"] + [("u1", a, g) for a, g in U1_ONLY_ALLOWED])


@pytest.mark.parametrize("state", ["printing", "paused"])
@pytest.mark.parametrize("pid,action,args", CASES)
async def test_verified_forms_pass_mid_print_unconfirmed(env, state, pid, action, args):
    ex, drivers, *_ = env
    drivers[pid].state = state
    r = await run(ex, pid, action=action, args=args, expect=state)
    assert r.status == 200, r.body
    assert drivers[pid].sent == [(action, args)]


NEEDS_CARD_EVERYWHERE = [
    ("temp", {"heater": "extruder", "target": 1}),
    ("gcode", {"line": "SET_PIN PIN=red_led VALUE=1"}),    # any other pin
    ("gcode", {"line": "SET_PIN PIN=main_led VALUE=0.5"}), ("gcode", {"line": "SET_PIN PIN=main_led VALUE=1 CYCLE_TIME=1"}),
    ("gcode", {"line": "SET_PIN PIN=main_led"}), ("gcode", {"line": "SET_PIN PIN=main_led VALUE=1 PIN2=x"}),
    ("gcode", {"line": "SET_LED LED=other_led WHITE=1"}), ("gcode", {"line": "SET_LED LED=cavity_led WHITE=2"}),
    ("gcode", {"line": "SET_LED LED=cavity_led WHITE=1 TRANSMIT=0"}), ("gcode", {"line": "SET_LED LED=cavity_led"}),
    ("gcode", {"line": "SET_LED LED=cavity_led WHITE=1 INDEX=2"}),
    ("gcode", {"line": "mainled_on now"}), ("gcode", {"line": "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=0"}),
    ("start", {"file": "x.gcode"}),
    ("calibrate", {"kind": "bed_mesh"}),
    ("gcode", {"line": "G28"}),
    ("gcode", {"line": "SAVE_CONFIG"}),
    ("gcode", {"line": "CANCEL_PRINT"}),                       # NOT the confirmed form
    ("gcode", {"line": "M104 S0"}),
    ("gcode", {"line": "M117 ok\nG28"}),                      # one bad line poisons the lot
    ("gcode", {"line": "M117 ok ; G28"}),
    ("gcode", {"line": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=30 FAN_SPEED=0.6"}),   # arms the alarm
    ("gcode", {"line": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=0 FAN_SPEED=0.6 DELAY_OFF=1"}),  # writes config
    ("gcode", {"line": "SET_PURIFIER_MODE MODE=2 DESIRE_TEMP=0 FAN_SPEED=0.6"}),
    ("gcode", {"line": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=0 FAN_SPEED=0.5"}),   # pinned: 0.6 only
    ("gcode", {"line": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=0 FAN_SPEED=1"}),
    ("gcode", {"line": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=0"}),
    ("gcode", {"line": "M220 S300"}), ("gcode", {"line": "M221 S50"}),
    ("gcode", {"line": "PAUSE EXTRA=1"}),
    ("gcode", {"line": "SET_GCODE_OFFSET Z_ADJUST=5"}), ("gcode", {"line": "SET_GCODE_OFFSET X_ADJUST=1"}),
    ("gcode", {"line": "SET_FAN_SPEED FAN=fan0 SPEED=2"}), ("gcode", {"line": "SET_FAN_SPEED FAN=fan0"}),
]


@pytest.mark.parametrize("pid", ["sv08-max", "u1"])
@pytest.mark.parametrize("action,args", NEEDS_CARD_EVERYWHERE)
async def test_everything_else_mid_print_needs_a_card(env, pid, action, args):
    ex, drivers, *_ = env
    r = await run(ex, pid, action=action, args=args)
    assert r.status == 428
    assert r.body["confirm_token"]
    assert {"title", "what_happens", "why_risky"} <= set(r.body["card"])
    assert drivers[pid].sent == []


@pytest.mark.parametrize("pid,action,args", [
    ("sv08-max", "gcode", {"line": "SET_LED LED=cavity_led WHITE=1"}),     # U1's light is not SV08's
    ("sv08-max", "gcode", {"line": "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=0 FAN_SPEED=0.6"}),
    ("u1", "gcode", {"line": "mainled_on"}), ("u1", "gcode", {"line": "SET_PIN PIN=main_led VALUE=1"}),
])
async def test_model_entries_do_not_leak_across_models(env, pid, action, args):
    ex, drivers, *_ = env
    r = await run(ex, pid, action=action, args=args)
    assert r.status == 428 and drivers[pid].sent == []


async def test_a_printer_with_no_model_profile_gets_cards_for_model_specific_commands():
    d = FakeDriver("other", "printing")                      # brand Fake / F1: family entries only
    ex = Executor(lambda pid: d, AuditLog(), kill_switch=lambda: False)
    for action, args in [("light", {"on": True}), ("gcode", {"line": "mainled_on"})]:
        r = await ex.execute("other", {"action": action, "args": args, "expect_state": "printing"})
        assert r.status == 428
    r = await ex.execute("other", {"action": "pause", "args": {}, "expect_state": "printing"})
    assert r.status == 200                                    # family-level verified entry still applies


async def test_bambu_entries_are_in_the_profile():
    from printerpilot_hub.drivers.bambu import BambuDriver
    p = Profiles().for_printer({"family": "bambu", "brand": "Bambu Lab", "model": "A1"})
    assert p.known and p.model is None
    d = BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "S"})
    assert p.check("light", d.commands_for("light", {"on": True})).allowed


async def test_idle_allows_ordinary_commands(env):
    ex, drivers, *_ = env
    drivers["sv08-max"].state = "idle"
    for action, args in [("temp", {"heater": "extruder", "target": 200}), ("gcode", {"line": "G28"}),
                         ("calibrate", {"kind": "bed_mesh"}), ("start", {"file": "a.gcode"})]:
        assert (await run(ex, action=action, args=args, expect="idle")).status == 200
    assert len(drivers["sv08-max"].sent) == 4


@pytest.mark.parametrize("state", ["idle", "printing", "paused", "complete", "error"])
@pytest.mark.parametrize("line", ["FIRMWARE_RESTART", "RESTART", "M112", "m112", "  firmware_restart  "])
async def test_restart_and_m112_always_need_a_token(env, state, line):
    ex, drivers, *_ = env
    drivers["sv08-max"].state = state
    r = await run(ex, action="gcode", args={"line": line}, expect=state)
    assert r.status == 428
    assert drivers["sv08-max"].sent == []
    assert "always" in r.body["card"]["why_risky"].lower() or "restart" in r.body["card"]["why_risky"].lower()


def test_classify_is_pure():
    prof = Profiles().for_printer({"family": "moonraker", "brand": "Sovol", "model": "SV08 Max"})
    c = lambda action, args, forms, state: classify(prof, action, args, forms, state)
    assert (c("pause", {}, ["PAUSE"], "printing").needs_token, c("pause", {}, ["PAUSE"], "printing").reason) == (False, "allowlisted")
    assert c("temp", {}, ["SET_HEATER_TEMPERATURE HEATER=extruder TARGET=1"], "printing").needs_token
    assert not c("temp", {}, ["SET_HEATER_TEMPERATURE HEATER=extruder TARGET=1"], "idle").needs_token
    m = c("gcode", {"line": "M112"}, ["M112"], "idle")
    assert (m.needs_token, m.reason) == (True, "always_confirm")
    assert c("gcode", {}, ["G1 X10"], "printing").needs_token


# ---------------- 409 ----------------
async def test_409_when_state_differs_and_nothing_sent(env):
    ex, drivers, *_ = env
    drivers["sv08-max"].state = "paused"
    r = await run(ex, action="pause", expect="printing")
    assert r.status == 409
    assert r.body["expected"] == "printing" and r.body["actual"] == "paused"
    assert drivers["sv08-max"].sent == []


async def test_409_even_with_valid_token_if_state_moved(env):
    ex, drivers, *_ = env
    r = await run(ex, action="temp", args={"heater": "extruder", "target": 1})
    tok = r.body["confirm_token"]
    drivers["sv08-max"].state = "paused"
    r2 = await run(ex, action="temp", args={"heater": "extruder", "target": 1}, expect="printing", token=tok)
    assert r2.status == 409
    assert drivers["sv08-max"].sent == []


async def test_missing_expect_state_is_refused(env):
    ex, drivers, *_ = env
    r = await ex.execute("sv08-max", {"action": "pause", "args": {}})
    assert r.status == 422 and drivers["sv08-max"].sent == []


# ---------------- 428 token binding / expiry ----------------
async def test_token_sends_once_then_is_spent(env):
    ex, drivers, *_ = env
    args = {"heater": "extruder", "target": 1}
    tok = (await run(ex, action="temp", args=args)).body["confirm_token"]
    assert (await run(ex, action="temp", args=args, token=tok)).status == 200
    assert drivers["sv08-max"].sent == [("temp", args)]
    r = await run(ex, action="temp", args=args, token=tok)   # replay
    assert r.status == 428 and r.body["token_problem"] == "unknown_token"
    assert len(drivers["sv08-max"].sent) == 1


async def test_token_expires_after_60s(env):
    ex, drivers, clock, _ = env
    args = {"heater": "extruder", "target": 1}
    tok = (await run(ex, action="temp", args=args)).body["confirm_token"]
    clock.t += 59.9
    # still valid at 59.9 s: prove it by issuing a second token and letting THAT one lapse
    tok2 = (await run(ex, action="temp", args=args)).body["confirm_token"]
    clock.t += 0.2
    r = await run(ex, action="temp", args=args, token=tok)
    assert r.status == 428 and r.body["token_problem"] == "token_expired"
    assert drivers["sv08-max"].sent == []
    assert (await run(ex, action="temp", args=args, token=tok2)).status == 200


async def test_token_is_valid_inside_the_window(env):
    ex, drivers, clock, _ = env
    args = {"file": "a.gcode"}
    tok = (await run(ex, action="start", args=args)).body["confirm_token"]
    clock.t += 59
    assert (await run(ex, action="start", args=args, token=tok)).status == 200


async def test_token_bound_to_args(env):
    ex, drivers, *_ = env
    tok = (await run(ex, action="temp", args={"heater": "extruder", "target": 1})).body["confirm_token"]
    r = await run(ex, action="temp", args={"heater": "extruder", "target": 2}, token=tok)
    assert r.status == 428 and r.body["token_problem"] == "token_mismatch"
    assert drivers["sv08-max"].sent == []


async def test_token_bound_to_action(env):
    ex, drivers, *_ = env
    tok = (await run(ex, action="start", args={"file": "a.gcode"})).body["confirm_token"]
    r = await run(ex, action="calibrate", args={"kind": "bed_mesh"}, token=tok)
    assert r.status == 428 and r.body["token_problem"] == "token_mismatch"


async def test_token_bound_to_printer(env):
    ex, drivers, *_ = env
    args = {"heater": "extruder", "target": 1}
    tok = (await run(ex, "sv08-max", "temp", args)).body["confirm_token"]
    r = await run(ex, "u1", "temp", args, token=tok)
    assert r.status == 428 and r.body["token_problem"] == "token_mismatch"
    assert drivers["u1"].sent == []


async def test_token_bound_to_state(env):
    ex, drivers, *_ = env
    args = {"line": "RESTART"}
    drivers["sv08-max"].state = "idle"
    tok = (await run(ex, action="gcode", args=args, expect="idle")).body["confirm_token"]
    drivers["sv08-max"].state = "printing"
    r = await run(ex, action="gcode", args=args, expect="printing", token=tok)
    assert r.status == 428 and r.body["token_problem"] == "token_mismatch"
    assert drivers["sv08-max"].sent == []


async def test_wrong_binding_attempt_does_not_burn_the_real_token(env):
    ex, drivers, *_ = env
    args = {"heater": "extruder", "target": 1}
    tok = (await run(ex, action="temp", args=args)).body["confirm_token"]
    await run(ex, action="temp", args={"heater": "extruder", "target": 2}, token=tok)
    assert (await run(ex, action="temp", args=args, token=tok)).status == 200


async def test_made_up_token_is_refused(env):
    ex, drivers, *_ = env
    r = await run(ex, action="gcode", args={"line": "M112"}, token="not-a-real-token")
    assert r.status == 428 and drivers["sv08-max"].sent == []


# ---------------- kill switch ----------------
@pytest.mark.parametrize("name", ["kill_switch_printerpilot", "kill_switch"])
async def test_kill_switch_blocks_every_command_with_503(env, name):
    ex, drivers, *_ = env
    (paths.claude_dir() / name).touch()
    for action, args in [("pause", {}), ("stop", {}), ("light", {"on": True})]:
        r = await run(ex, action=action, args=args)
        assert r.status == 503
    assert drivers["sv08-max"].sent == []
    (paths.claude_dir() / name).unlink()
    assert (await run(ex)).status == 200


async def test_kill_switch_beats_a_valid_token(env):
    ex, drivers, *_ = env
    args = {"heater": "extruder", "target": 1}
    tok = (await run(ex, action="temp", args=args)).body["confirm_token"]
    (paths.claude_dir() / "kill_switch_printerpilot").touch()
    assert (await run(ex, action="temp", args=args, token=tok)).status == 503
    assert drivers["sv08-max"].sent == []


# ---------------- validation / errors ----------------
@pytest.mark.parametrize("action,args", [
    # A 422 means "this cannot be expressed", never "we would rather not". Zero and below is the only
    # speed/flow a printer has no setting for: Klipper's M220/M221 declare `above=0.`.
    ("speed", {"pct": 0}), ("speed", {"pct": -5}), ("flow", {"pct": 0}), ("flow", {"pct": "nope"}),
    ("speed", {}), ("fan", {"pct": 10}), ("light", {"on": "yes"}), ("nonsense", {}), ("gcode", {"line": ""}),
])
async def test_bad_requests_are_422_and_send_nothing(env, action, args):
    ex, drivers, *_ = env
    r = await run(ex, action=action, args=args)
    assert r.status == 422 and drivers["sv08-max"].sent == []


@pytest.mark.parametrize("action,pct", [("speed", 5), ("speed", 301), ("flow", 5), ("flow", 301)])
async def test_a_percentage_outside_the_safe_range_is_a_CARD_not_a_refusal(env, action, pct):
    """These four were a 422 until that day, under a hub-side window (`HARD_PCT = 10-300`) that claimed
    to be "beyond what any driver can send" and was not: Klipper takes any M220 S above zero and
    clamps it to the printer's own max velocity. Refusing them was the hub's opinion. The answer to
    an opinion is a card.
    """
    ex, drivers, *_ = env
    r = await run(ex, action=action, args={"pct": pct})
    assert r.status == 428 and drivers["sv08-max"].sent == []
    assert r.body["card"]["why_risky"]
    assert str(pct) in r.body["card"]["why_risky"]


@pytest.mark.parametrize("action,pct", [("speed", 5), ("flow", 301)])
async def test_that_card_once_confirmed_actually_sends_it(env, action, pct):
    """A card that cannot be approved is a ban with extra steps."""
    ex, drivers, *_ = env
    args = {"pct": pct}
    tok = (await run(ex, action=action, args=args)).body["confirm_token"]
    r = await run(ex, action=action, args=args, token=tok)
    assert r.status == 200, r.body
    assert drivers["sv08-max"].sent == [(action, args)]


async def test_unknown_printer_404(env):
    ex, *_ = env
    assert (await run(ex, "nope")).status == 404


async def test_offline_printer_refuses_without_sending():
    d = OfflineDriver("a1", "printing")
    ex = Executor(lambda pid: d, AuditLog(), kill_switch=lambda: False)
    r = await ex.execute("a1", {"action": "pause", "args": {}, "expect_state": "printing"})
    assert r.status == 502 and d.sent == []
    d2 = FakeDriver("a1", "offline")
    ex2 = Executor(lambda pid: d2, AuditLog(), kill_switch=lambda: False)
    r2 = await ex2.execute("a1", {"action": "pause", "args": {}, "expect_state": "offline"})
    assert r2.status == 502 and d2.sent == []


async def test_driver_failures_map_to_status_codes(env):
    ex, drivers, *_ = env
    drivers["sv08-max"].fail_send = Unsupported("x", "can't")
    assert (await run(ex)).status == 422
    drivers["sv08-max"].fail_send = DriverError("boom")
    assert (await run(ex)).status == 502


# ---------------- audit ----------------
async def test_every_attempt_is_audited_and_tokens_never_logged(env):
    ex, drivers, clock, audit = env
    await run(ex, action="pause")                                              # sent
    await run(ex, action="pause", expect="paused")                             # 409
    r = await run(ex, action="temp", args={"heater": "extruder", "target": 1})   # 428
    tok = r.body["confirm_token"]
    await run(ex, action="temp", args={"heater": "extruder", "target": 1}, token=tok)  # sent w/ token
    (paths.claude_dir() / "kill_switch").touch()
    await run(ex)                                                              # 503
    entries = audit.read()
    assert [e["decision"] for e in entries] == ["sent", "blocked_state_mismatch", "confirm_required",
                                                "sent", "blocked_kill_switch"]
    assert [e["http_status"] for e in entries] == [200, 409, 428, 200, 503]
    assert entries[3]["token_used"] is True
    assert tok not in audit.path.read_text() and r.body["confirm_token"] not in audit.path.read_text()
    assert audit.path == paths.data_dir() / "audit.jsonl"
    assert all("ts" in e and e["printer"] == "sv08-max" for e in entries)


# ---------------- Klipper stop = CANCEL_PRINT_CONFIRMED ----------------
async def test_klipper_stop_translates_to_cancel_print_confirmed():
    d = MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, "x.local")
    d._objects_list = {"gcode_macro CANCEL_PRINT", "gcode_macro CANCEL_PRINT_CONFIRMED"}
    assert d.build_gcode("stop", {}) == "CANCEL_PRINT_CONFIRMED"
    assert d.build_gcode("pause", {}) == "PAUSE" and d.build_gcode("resume", {}) == "RESUME"
    assert d.build_gcode("speed", {"pct": 120}) == "M220 S120"
    assert d.build_gcode("flow", {"pct": 95}) == "M221 S95"
    assert d.build_gcode("fan", {"name": "fan0", "pct": 50}) == "SET_FAN_SPEED FAN=fan0 SPEED=0.50"


async def test_klipper_speed_and_flow_can_say_anything_above_zero():
    """The driver carried its own copy of the hub's 10-300 window, so 400% was refused twice over.

    Klipper takes `S` on both commands as `above=0.` (upstream `klippy/extras/gcode_move.py`, which is
    not on this Mac to check), and a factor is not a velocity: the toolhead still enforces the printer's
    own limits, and a printer that refuses the line answers in its own words through `_post`. Zero and
    below is the only value it has no meaning for, and that is the only thing left here: nothing banned,
    just protected. What protects 400% is the card.
    """
    d = MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, "x.local")
    assert d.build_gcode("speed", {"pct": 400}) == "M220 S400"
    assert d.build_gcode("flow", {"pct": 400}) == "M221 S400"
    assert d.build_gcode("speed", {"pct": 5}) == "M220 S5"
    # Not truncated to an int: `int(0.5)` is 0, the one value M220 has no meaning for, so rounding
    # would have manufactured exactly what the loop below refuses.
    assert d.build_gcode("speed", {"pct": 0.5}) == "M220 S0.5"
    for pct in (0, -10, float("inf"), float("nan")):
        with pytest.raises(BadArgs):
            d.build_gcode("speed", {"pct": pct})


async def test_klipper_stop_refused_when_no_cancel_macro_at_all():
    d = MoonrakerDriver({"id": "x", "family": "moonraker"}, "x.local")
    d._objects_list = {"gcode_macro PAUSE"}
    assert d.stop_macro() is None and "stop" not in d._compute_caps()
    with pytest.raises(Unsupported):
        d.build_gcode("stop", {})


async def test_stop_path_a_confirmed_macro_is_preferred_and_unconfirmed():
    d = MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, "x.local")
    d._objects_list = {"gcode_macro CANCEL_PRINT", "gcode_macro CANCEL_PRINT_CONFIRMED"}
    assert d.stop_macro() == "CANCEL_PRINT_CONFIRMED"


async def test_stop_path_b_own_macro_when_confirmed_is_absent_and_always_needs_a_card():
    d = MoonrakerDriver({"id": "u1", "family": "moonraker"}, "x.local")
    d._objects_list = {"gcode_macro CANCEL_PRINT"}                       # Snapmaker U1
    assert d.stop_macro() == "CANCEL_PRINT"
    assert d.build_gcode("stop", {}) == "CANCEL_PRINT" and "stop" in d._compute_caps()


@pytest.mark.parametrize("state", ["printing", "paused", "idle", "complete", "error"])
async def test_stop_via_own_macro_is_428_in_every_state_then_sends_with_token(state):
    d = FakeDriver("u1", state)
    ex = Executor(lambda pid: d, AuditLog(), kill_switch=lambda: False)
    r = await ex.execute("u1", {"action": "stop", "args": {}, "expect_state": state})
    assert r.status == 428 and d.sent == []
    assert "cancel" in r.body["card"]["why_risky"].lower()
    r2 = await ex.execute("u1", {"action": "stop", "args": {}, "expect_state": state,
                                 "confirm_token": r.body["confirm_token"]})
    assert r2.status == 200 and d.sent == [("stop", {})]
    r3 = await ex.execute("u1", {"action": "stop", "args": {}, "expect_state": state,
                                 "confirm_token": r.body["confirm_token"]})   # token is single-use
    assert r3.status == 428 and len(d.sent) == 1


async def test_stop_with_confirmed_macro_stays_unconfirmed_mid_print(env):
    ex, drivers, *_ = env
    assert (await run(ex, action="stop")).status == 200


async def test_driver_rejects_injection_in_names():
    d = MoonrakerDriver({"id": "x", "family": "moonraker"}, "x.local")
    d._objects_list = {"extruder", "heater_bed"}
    with pytest.raises(BadArgs):
        d.build_gcode("fan", {"name": "fan0\nM112", "pct": 10})
    with pytest.raises(BadArgs):
        d.build_gcode("temp", {"heater": "extruder\nM112", "target": 10})
    with pytest.raises(BadArgs):
        d.build_gcode("gcode", {"line": "G28\nM112"})


# ---------------- plain words on the card (review C20, C2, C38) ----------------
async def test_card_titles_use_plain_words_and_the_printers_real_name(env):
    """MUTATION: put `"Confirm: " + action` back as the title, or drop `name=` at the describe_card call -- red."""
    ex, drivers, _, _ = env
    drivers["u1"].identity["name"] = "Snapmaker U1"
    r = await run(ex, pid="u1", action="temp", args={"heater": "heater_bed", "target": 0})
    card = r.body["card"]
    assert card["title"] == "Turn the bed heater off on Snapmaker U1?"
    assert "heater_bed" not in card["what_happens"] and "u1" not in card["what_happens"].lower().replace("snapmaker u1", "")
    g = await run(ex, pid="u1", action="gcode", args={"line": "FIRMWARE_RESTART"})
    assert g.body["card"]["title"] == "Restart Snapmaker U1's controller?"
    assert "gcode" not in g.body["card"]["title"].lower()


async def test_an_expired_ok_says_why_in_the_field_the_clients_show(env):
    """The apps display title / what_happens / why_risky only, so the reason has to lead `why_risky`.
    MUTATION: drop `token_problem=bad` from the describe_card call -- red."""
    ex, _, clock, _ = env
    args = {"heater": "extruder", "target": 1}
    tok = (await run(ex, action="temp", args=args)).body["confirm_token"]
    clock.t += 61
    r = await run(ex, action="temp", args=args, token=tok)
    assert r.status == 428
    assert r.body["card"]["why_risky"].startswith("That OK expired after a minute, so nothing was sent.")
    assert "token" not in r.body["card"]["why_risky"].lower()


# ---------------- the app's confirmed Emergency stop is never held for a card ----------------
# Emergency stop asks "are you sure" at once, always takes two taps, and never waits for a card. The app asks; the hub sends at once. MUTATION: remove the `app_confirmed_estop` lift in
# `Executor.execute` and the first test fails; widen `app_confirmed_estop` to ignore the marker or the line and the
# second fails.
@pytest.mark.parametrize("state", ["idle", "printing", "paused", "error"])
@pytest.mark.parametrize("line", ["M112", "m112", "  M112  "])
async def test_the_apps_confirmed_emergency_stop_is_sent_at_once_with_no_card(env, state, line):
    ex, drivers, _clock, audit = env
    drivers["sv08-max"].state = state
    body = {"action": "gcode", "args": {"line": line}, "expect_state": state, "confirmed_in_app": "emergency_stop"}
    r = await ex.execute("sv08-max", body)
    assert r.status == 200, r.body
    assert "card" not in r.body and "confirm_token" not in r.body
    assert drivers["sv08-max"].sent == [("gcode", {"line": line})]


@pytest.mark.parametrize("body", [
    {"action": "gcode", "args": {"line": "M112"}},                                          # no marker: console, chat
    {"action": "gcode", "args": {"line": "M112"}, "confirmed_in_app": "yes"},               # wrong marker
    {"action": "gcode", "args": {"line": "G28\nM112"}, "confirmed_in_app": "emergency_stop"},   # bundled
    {"action": "gcode", "args": {"line": "M112 ; now"}, "confirmed_in_app": "emergency_stop"},  # not a lone M112
    {"action": "gcode", "args": {"line": "FIRMWARE_RESTART"}, "confirmed_in_app": "emergency_stop"},
    {"action": "gcode", "args": {"line": "CANCEL_PRINT"}, "confirmed_in_app": "emergency_stop"},
    {"action": "delete_file", "args": {"path": "a.gcode"}, "confirmed_in_app": "emergency_stop"},
])
async def test_every_other_irreversible_action_still_cards(env, body):
    ex, drivers, *_ = env
    r = await ex.execute("sv08-max", {**body, "expect_state": "printing"})
    assert r.status == 428 and r.body.get("card"), r.body
    assert drivers["sv08-max"].sent == []
