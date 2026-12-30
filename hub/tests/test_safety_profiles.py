"""The mid-print allowlist is DATA (safety_profiles.json). These tests pin the file's schema and prove that
every command a driver can emit for a universal action is either pre-approved by the profile or produces a
card, and that unknown printers get a card for everything."""
import copy
import json

import pytest

from printerpilot_hub import safety
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.drivers.base import BadArgs, Unsupported
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.executor import PROFILED_ACTIONS, Executor
from printerpilot_hub.models import FAMILIES
from printerpilot_hub.safety import Profiles, match_form

from fakes import FakeDriver, SV08_OBJECTS, U1_OBJECTS


# ---------------- schema ----------------
def test_profile_file_passes_schema():
    assert safety.validate(safety.load()) == []


def test_universal_list_and_every_family_present():
    doc = safety.load()
    assert {"pause", "resume", "stop", "speed", "flow", "fan", "light", "z_offset", "message",
            "purifier"} <= set(doc["universal_actions"])
    assert doc["universal_actions"]["speed"]["min"] == 50 and doc["universal_actions"]["speed"]["max"] == 150
    assert doc["universal_actions"]["flow"]["min"] == 80 and doc["universal_actions"]["flow"]["max"] == 120
    assert set(doc["families"]) == set(FAMILIES)


def test_every_entry_carries_a_verified_note_or_false():
    doc = safety.load()
    entries = [e for f in doc["families"].values() for e in f["forms"]] + \
              [e for m in doc["models"].values() for e in m["forms"]]
    assert entries
    for e in entries:
        assert e["verified"] is False or (isinstance(e["verified"], str) and len(e["verified"]) >= 20)
        if e["verified"] is False:
            assert e.get("note")                      # an unverified entry must say why


def test_bambu_fan_is_verified_by_protocol_docs_and_cites_openbambuapi():
    fan = [e for e in safety.load()["families"]["bambu"]["forms"] if e["action"] == "fan"]
    assert len(fan) == 1 and "OpenBambuAPI" in fan[0]["verified"] and "protocol docs" in fan[0]["verified"]


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["families"]["moonraker"]["forms"][0].pop("verified"), "verified"),
    (lambda d: d["families"]["moonraker"]["forms"][0].update(action="teleport"), "universal"),
    (lambda d: d["families"]["moonraker"]["forms"][0].update(verified=""), "verified"),
    (lambda d: d["families"]["moonraker"]["forms"][0]["match"].pop("cmd"), "cmd"),
    (lambda d: d["families"]["moonraker"]["forms"][0].update(extra=1), "unexpected"),
    (lambda d: d["families"].pop("bambu"), "no profile entry"),
    (lambda d: d["families"].update(toaster={"note": "x", "forms": []}), "contract family"),
    (lambda d: d["models"].update({"nobody/nothing": {"forms": []}}), "catalogue"),
    (lambda d: d["families"]["moonraker"]["forms"][3]["match"]["params"]["S"].update(bogus=1), "constraint"),
])
def test_schema_rejects_bad_files(mutate, expect):
    doc = copy.deepcopy(safety.load())
    mutate(doc)
    errs = safety.validate(doc)
    assert errs and any(expect in e for e in errs), errs


# ---------------- matcher ----------------
@pytest.mark.parametrize("form,ok", [
    ("M220 S100", True), ("m220 s100", True), ("M220 S49", False), ("M220 S151", False), ("M220", False),
    ("M220 S100 P1", False), ("M220 S100 ; G28", False), ("M220 Sabc", False),
])
def test_matcher_numeric_ranges_and_extra_params(form, ok):
    m = {"cmd": "M220", "params": {"S": {"min": 50, "max": 150}}}
    assert match_form(m, form) is ok


def test_matcher_equals_is_numeric_aware():
    m = {"cmd": "X", "params": {"V": {"equals": "0.6"}}}
    assert match_form(m, "X V=0.60") and match_form(m, "X V=.6") and not match_form(m, "X V=0.61")


# ---------------- driver x profile: every emitted form is approved or carded ----------------
SAMPLE_ARGS = {
    "pause": {}, "resume": {}, "stop": {}, "speed": {"pct": 100}, "flow": {"pct": 100},
    "fan": {"name": "fan0", "pct": 50}, "light": {"on": True}, "temp": {"heater": "nozzle", "target": 215},
}


def _moon(pid, brand, model, objs):
    d = MoonrakerDriver({"id": pid, "family": "moonraker", "brand": brand, "model": model}, "x.local")
    d._objects_list = set(objs)
    d._caps = d._compute_caps()
    return d


def _bambu():
    return BambuDriver({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"}, "h", {"serial": "S"})


REAL_DRIVERS = [
    ("sv08", lambda: _moon("sv08-max", "Sovol", "SV08 Max", SV08_OBJECTS)),
    ("u1", lambda: _moon("u1", "Snapmaker", "U1", U1_OBJECTS)),
    ("generic-klipper", lambda: _moon("klip", "", "", SV08_OBJECTS)),
    ("a1", _bambu),
]


class Wrap(FakeDriver):
    """Executor-facing driver that reports the REAL driver's identity and forms."""

    def __init__(self, real, state):
        super().__init__("wrap", state)
        self.real = real
        self.identity = dict(real.identity)

    def commands_for(self, action, args):
        return self.real.commands_for(action, args)


@pytest.mark.parametrize("name,make", REAL_DRIVERS)
async def test_every_form_a_driver_emits_is_in_the_profile_or_gets_a_card(name, make):
    real = make()
    profile = Profiles().for_printer(real.identity)
    allowed = carded = 0
    for action in PROFILED_ACTIONS:
        args = SAMPLE_ARGS[action]
        try:
            forms = real.commands_for(action, args)
        except (Unsupported, BadArgs):
            continue                                            # driver cannot emit it: nothing to approve
        decision = profile.check(action, forms)
        w = Wrap(real, "printing")
        ex = Executor(lambda pid: w, AuditLog(), kill_switch=lambda: False)
        r = await ex.execute("wrap", {"action": action, "args": args, "expect_state": "printing"})
        if decision.allowed and not decision.card_always:
            assert r.status == 200, (name, action, forms, r.body)
            entry = next(e for e in profile.entries if e["action"] == action and match_form(e["match"], forms[0]))
            assert entry["verified"], (name, action, forms)     # pre-approved means verified
            allowed += 1
        else:
            assert r.status == 428 and r.body["card"]["why_risky"], (name, action, forms, r.body)
            assert w.sent == []
            carded += 1
    assert allowed + carded >= 5
    if name in ("sv08", "u1", "a1"):
        assert allowed >= 5                                     # pause/resume/speed/fan/light(+stop on SV08/A1)


async def test_u1_stop_and_generic_light_are_carded_not_refused():
    for name, action in (("u1", "stop"), ("generic-klipper", "light")):
        real = dict(REAL_DRIVERS)[name]()
        w = Wrap(real, "printing")
        ex = Executor(lambda pid: w, AuditLog(), kill_switch=lambda: False)
        r = await ex.execute("wrap", {"action": action, "args": SAMPLE_ARGS[action], "expect_state": "printing"})
        assert r.status == 428 and w.sent == []


# ---------------- Bambu fan: M106 P1/P2/P3 verified, every other M106 form carded ----------------
@pytest.mark.parametrize("line,ok", [
    ("M106 P1 S128", True), ("M106 P2 S0", True), ("M106 P3 S255", True),
    ("M106 P4 S128", False), ("M106 S255", False), ("M106 P1", False), ("M106 P1 S256", False),
    ("M106 P0 S10", False), ("M106 P1 S10 X1", False), ("M107", False),
])
def test_bambu_m106_forms(line, ok):
    p = Profiles().for_printer({"family": "bambu", "brand": "Bambu Lab", "model": "A1"})
    assert p.check(None, [line]).allowed is ok
    assert p.check(None, [line]).reason in (("ok",) if ok else ("not_in_profile",))


def test_bambu_driver_fan_forms_land_on_p1_p2_p3():
    d = _bambu()
    assert d.commands_for("fan", {"name": "part", "pct": 100}) == ["M106 P1 S255"]
    assert d.commands_for("fan", {"name": "aux", "pct": 0}) == ["M106 P2 S0"]
    assert d.commands_for("fan", {"name": "exhaust", "pct": 50}) == ["M106 P3 S128"]
    assert d.commands_for("fan", {"name": "chamber", "pct": 50}) == ["M106 P3 S128"]


# ---------------- unknown printers: a card for everything ----------------
@pytest.mark.parametrize("family", ["mystery", "creality", "elegoo", "prusalink", "flashforge", "anycubic",
                                    "octoprint", "snapmaker2"])
@pytest.mark.parametrize("action,args", [
    ("pause", {}), ("resume", {}), ("stop", {}), ("speed", {"pct": 100}), ("flow", {"pct": 100}),
    ("fan", {"name": "fan0", "pct": 10}), ("light", {"on": True}), ("temp", {"heater": "extruder", "target": 200}),
    ("gcode", {"line": "M117 hi"}), ("gcode", {"line": "PAUSE"}),
])
async def test_unknown_or_stub_printers_get_a_card_for_everything_mid_print(family, action, args):
    d = FakeDriver("sv08-max", "printing", family=family)     # forms from the Klipper builder, profile of `family`
    ex = Executor(lambda pid: d, AuditLog(), kill_switch=lambda: False)
    r = await ex.execute("sv08-max", {"action": action, "args": args, "expect_state": "printing"})
    assert r.status == 428 and d.sent == [] and r.body["card"]["why_risky"]
    entry = AuditLog().read()[-1]
    assert entry["http_status"] == 428 and entry["classification"] in ("unknown_printer", "not_in_profile")
    # ...and approving the card sends it (never a hard refusal)
    r2 = await ex.execute("sv08-max", {"action": action, "args": args, "expect_state": "printing",
                                       "confirm_token": r.body["confirm_token"]})
    assert r2.status == 200 and len(d.sent) == 1


async def test_unknown_printer_is_unrestricted_when_idle_and_always_blocked_forms_still_carded():
    d = FakeDriver("sv08-max", "idle", family="mystery")
    ex = Executor(lambda pid: d, AuditLog(), kill_switch=lambda: False)
    assert (await ex.execute("sv08-max", {"action": "pause", "args": {}, "expect_state": "idle"})).status == 200
    r = await ex.execute("sv08-max", {"action": "gcode", "args": {"line": "M112"}, "expect_state": "idle"})
    assert r.status == 428


async def test_unverified_entry_is_carded_even_though_it_is_in_the_profile():
    doc = copy.deepcopy(safety.load())
    for e in doc["families"]["moonraker"]["forms"]:
        if e["action"] == "pause":
            e["verified"] = False
            e["note"] = "pretend this failed verification"
    assert safety.validate(doc) == []
    d = FakeDriver("sv08-max", "printing")
    ex = Executor(lambda pid: d, AuditLog(), kill_switch=lambda: False, profiles=Profiles(doc))
    r = await ex.execute("sv08-max", {"action": "pause", "args": {}, "expect_state": "printing"})
    assert r.status == 428 and "not verified" in r.body["card"]["why_risky"]
    r2 = await ex.execute("sv08-max", {"action": "resume", "args": {}, "expect_state": "printing"})
    assert r2.status == 200                                   # siblings unaffected


def test_model_key_resolution_uses_the_catalogue():
    assert safety.model_key({"brand": "Sovol", "model": "SV08 Max"}) == "sovol/sv08-max"
    assert safety.model_key({"brand": "Snapmaker", "model": "U1"}) == "snapmaker/u1"
    assert safety.model_key({"brand": "Bambu Lab", "model": "A1 mini"}) == "bambu/a1-mini"
    assert safety.model_key({"brand": "", "model": ""}) is None
