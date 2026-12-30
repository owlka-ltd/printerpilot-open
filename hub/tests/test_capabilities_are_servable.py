"""EVERY CAPABILITY A DRIVER DECLARES IS ONE IT CAN ACTUALLY SERVE -- walked for every driver and
every capability, in both directions.

WHY THIS FILE EXISTS. On a Bambu A1, menus opened and then said they could not do the thing.

Four rows on the printer's screen -- Files and recent prints, Bed mesh, Macros and settings, Skip
objects -- opened and then refused. The app must never answer "computer says no"
about the user's own machine, and this was the THIRD time it had, which is why the fix is not a politer refusal: a
row is either something the printer can do, or it is not offered at all.

THE CAUSE WAS NOT A WRONG CONDITION. It was that nothing related the menu to reality. Bed mesh,
macros and skip-objects had no capability NAME in the contract, so the screen had nothing to ask and
asked nothing. The app's own convention was already right one section lower -- every control card
gates on `can(...)` -- and the tools card was the lone outlier.

So this test does not check the three capabilities that were just added. Checking those would pin
the symptom. It walks EVERY driver against EVERY name in `CAPABILITIES`, so the next capability
added to the contract is covered the day it appears, whoever adds it and whatever it is named.

THE TWO DIRECTIONS, and both matter:

  * Declared but unservable -> the dead row the user tapped. A screen offers it and the driver refuses.
  * Servable but undeclared -> the OPPOSITE fault, and the app has shipped it too: the mock hub gave
    `files` only at Full tier, so a Bambu was modelled as having no file list while the real A1
    answers `/files` with its actual contents. A feature the customer owns and cannot reach.

HOW "CAN SERVE" IS DECIDED, WITHOUT GUESSING AT ARGUMENTS. Read capabilities map to a method, and
the test asks whether the driver OVERRIDES it rather than inheriting the base class's refusal.
Action capabilities go through `commands_for`, which is pure and sends nothing, and the test reads
only the EXCEPTION TYPE: `Unsupported` means "this driver does not do that action" and is a failure,
while `BadArgs` means "it does, and your arguments were wrong" and is a pass. That distinction is
what lets one table cover every driver without this file having to know each action's real
arguments -- which it would get wrong, and which would make it a test about itself.

NOTHING HERE TOUCHES A PRINTER. `commands_for` is documented pure in `base.Driver`, the drivers are
built unconnected, and no `send()` is reached.
"""
from __future__ import annotations

import inspect

import pytest

from printerpilot_hub.drivers import bambu, moonraker, stubs
from printerpilot_hub.drivers.base import BadArgs, Driver, Unsupported
from printerpilot_hub.models import CAPABILITIES, CONTROL_CAPS

# A capability served by a METHOD: declaring it promises the driver overrides this.
CAPABILITY_METHOD = {
    "status": "status",
    "files": "list_files",
    "bed_mesh": "bed_mesh",
    "macros": "macros",
}

# A capability served by an ACTION through `commands_for`. The arguments are a plausible shape only;
# see the module docstring on why only the exception TYPE is read.
CAPABILITY_ACTION = {
    "pause": ("pause", {}),
    "resume": ("resume", {}),
    "stop": ("stop", {}),
    "speed": ("speed", {"pct": 100}),
    "fans": ("fan", {"name": "part", "pct": 50}),
    "temps": ("temp", {"heater": "bed", "target": 60}),
    "light": ("light", {"on": True}),
    "start": ("start", {"file": "a.gcode"}),
    "jog": ("jog", {"axis": "X", "distance": 10}),
    "extrude": ("extrude", {"length": 5}),
    "calibrate": ("calibrate", {}),
    "gcode_console": ("gcode", {"line": "M115"}),
    "skip_objects": ("exclude_object", {"names": ["OBJ_1"]}),
    "z_offset": ("gcode", {"line": "SET_GCODE_OFFSET Z_ADJUST=0.01 MOVE=1"}),
    "delete_files": ("delete_file", {"path": "a.gcode"}),
    "set_slot_colour": ("slot_colour", {"slot": 0, "colour_hex": "#1E90FF"}),
}

# `camera` is the one capability with no single serving entry point: a driver may offer a snapshot, a
# stream, or both, and which it has is a property of the printer's hardware rather than of the
# driver. It is covered by the camera tests instead, and named here so this exclusion is a decision
# on the record rather than an omission.
NOT_COVERED = {"camera"}


def test_the_tables_cover_every_capability_in_the_contract():
    """THE GUARD ON THE GUARD. A capability added to the contract with no entry here would otherwise
    be silently unchecked -- which is precisely the hole that produced the dead rows: a thing the
    menu offered that no test related to reality. Adding a capability now fails this until it is
    given a way to be served, and `NOT_COVERED` makes any deliberate gap explicit."""
    covered = set(CAPABILITY_METHOD) | set(CAPABILITY_ACTION) | NOT_COVERED
    missing = set(CAPABILITIES) - covered
    assert not missing, (
        f"{sorted(missing)} are in CAPABILITIES but no test knows how to serve them. Add them to "
        "CAPABILITY_METHOD or CAPABILITY_ACTION, or to NOT_COVERED with a reason."
    )
    assert not covered - set(CAPABILITIES) - NOT_COVERED, "a table names a capability that no longer exists"


async def _serves_method(drv: Driver, method: str) -> bool:
    """Whether the driver SERVES this read, asked by calling it. `Unsupported` is the only "no".

    ASKING "DOES IT OVERRIDE THE METHOD" WAS WRONG, and this test caught it on its first run against
    the Bambu driver. Bambu overrides `macros()` -- to raise `Unsupported` with a far better sentence
    than the base class's ("A Bambu printer has no macros. Its firmware is closed..."). Overriding a
    method in order to refuse WELL is good practice, and an introspection check reads it as the exact
    opposite: a driver that can serve something and forgot to declare it.

    So the question is what the method DOES, which makes this rule identical in shape to the action
    rule below: `Unsupported` means "this printer does not do that", and everything else -- a network
    error, an assertion, a real answer -- means the capability is real and only the test's unconnected
    driver is in the way. Every driver here points at a closed local port, so nothing reaches a
    printer and the failures are immediate.
    """
    try:
        await getattr(drv, method)()
    except Unsupported:
        return False
    except Exception:
        return True          # reached real logic; not a refusal
    return True


def _serves_action(drv: Driver, action: str, args: dict) -> bool:
    """Whether the driver RECOGNISES the action. `Unsupported` is the only "no"."""
    try:
        drv.commands_for(action, args)
    except Unsupported:
        return False
    except BadArgs:
        return True          # recognised, and our stand-in arguments were not good enough
    except Exception:
        return True          # reached real logic; not a refusal
    return True


def _drivers():
    """One instance of every driver family, unconnected. The Moonraker driver is given the object list of
    an SV08 Max so its conditional capabilities are exercised against a real machine's
    shape rather than an invented one."""
    mr = moonraker.MoonrakerDriver({"id": "sv08", "family": "moonraker", "brand": "Sovol",
                                    "model": "SV08 Max"}, "127.0.0.1:1")
    mr._objects_list = ["bed_mesh", "exclude_object", "gcode_macro CANCEL_PRINT_CONFIRMED",
                        "fan_generic fan0", "output_pin main_led", "toolhead", "extruder",
                        "gcode_move"]
    mr._caps = mr._compute_caps()

    bb = bambu.BambuDriver({"id": "a1", "family": "bambu", "brand": "Bambu Lab", "model": "A1"},
                           "127.0.0.1", {"serial": "X", "access_code": "00000000"})

    out = [("moonraker", mr), ("bambu", bb)]
    # Every stub family, FOUND rather than listed, so a family added later is walked without anyone
    # remembering to come back here. A stub declares only `status` today; the point of including them
    # is that the day one grows a real method, both directions above start holding it to the rule.
    for name in dir(stubs):
        cls = getattr(stubs, name)
        if (inspect.isclass(cls) and issubclass(cls, stubs.StubDriver)
                and cls is not stubs.StubDriver and cls.family):
            out.append((cls.family, cls({"id": "s", "family": cls.family}, "127.0.0.1")))
    return out


@pytest.mark.parametrize("name,drv", _drivers(), ids=lambda v: v if isinstance(v, str) else "")
async def test_every_declared_capability_can_be_served(name, drv):
    """THE DEAD-ROW DIRECTION. This is the one the user met: the screen offered it, the driver refused."""
    unservable = []
    for cap in drv.capabilities:
        if cap in NOT_COVERED:
            continue
        if cap in CAPABILITY_METHOD:
            if not await _serves_method(drv, CAPABILITY_METHOD[cap]):
                unservable.append(f"{cap} ({CAPABILITY_METHOD[cap]}() raises Unsupported)")
        elif cap in CAPABILITY_ACTION:
            action, args = CAPABILITY_ACTION[cap]
            if not _serves_action(drv, action, args):
                unservable.append(f"{cap} (commands_for({action!r}) raises Unsupported)")
        else:
            unservable.append(f"{cap} (no known way to serve it)")
    assert not unservable, (
        f"{name} declares capabilities it cannot serve: {unservable}. Every one of these is a row "
        "the app will offer and the printer will refuse after the tap."
    )


@pytest.mark.parametrize("name,drv", _drivers(), ids=lambda v: v if isinstance(v, str) else "")
async def test_a_method_a_driver_implements_is_declared(name, drv):
    """THE OPPOSITE DIRECTION: a feature the customer owns and the app never offers, because the
    driver can do it and never said so. The mock hub shipped exactly this for Bambu files."""
    undeclared = [cap for cap, method in CAPABILITY_METHOD.items()
                  if await _serves_method(drv, method) and cap not in drv.capabilities]
    assert not undeclared, (
        f"{name} implements {undeclared} but does not declare it, so the app will hide those rows "
        "on a printer that can serve them."
    )


def test_moonraker_declares_the_conditional_rows_only_when_the_printer_has_them():
    """THE CONDITIONAL DECLARATIONS, TESTED DIRECTLY -- raised by the independent reviewer, who was
    right that the two walks above cannot reach them.

    The walks build an unconnected driver, so `bed_mesh()` and `macros()` trip their own
    `assert self._session is not None` before any refusal, and `_serves_method` scores that as
    "serves". So for Moonraker those walks prove the Bambu case and little else.

    This asks the question that actually matters and needs no session: does `_compute_caps` declare
    these only for a machine that HAS them? A Klipper printer with no probe and no `[exclude_object]`
    must not be offered those rows -- that is the A1's fault wearing a different brand, and it is the
    reason these two are conditional rather than unconditional like `macros`."""
    def caps_for(objects: list[str]) -> set[str]:
        drv = moonraker.MoonrakerDriver({"id": "m", "family": "moonraker", "brand": "B", "model": "M"},
                                        "127.0.0.1:1")
        drv._objects_list = objects
        return set(drv._compute_caps())

    bare = caps_for(["toolhead", "extruder"])
    assert "z_offset" not in bare, "no gcode_move object, no babystep to offer"
    assert "z_offset" in caps_for(["gcode_move"]), "gcode_move serves SET_GCODE_OFFSET"
    assert "bed_mesh" not in bare, "a printer with no probe must not be offered a bed mesh row"
    assert "skip_objects" not in bare, "a printer without [exclude_object] cannot skip objects"
    assert "macros" in bare, "every Klipper printer can be asked for its config, even an empty one"

    both = caps_for(["toolhead", "bed_mesh", "exclude_object"])
    assert {"bed_mesh", "skip_objects", "macros"} <= both

    # One at a time, so neither condition is quietly standing in for the other.
    assert "bed_mesh" in caps_for(["bed_mesh"]) and "skip_objects" not in caps_for(["bed_mesh"])
    assert "skip_objects" in caps_for(["exclude_object"]) and "bed_mesh" not in caps_for(["exclude_object"])

    # THE REPAIR CHECK. An earlier draft of this change truncated `_compute_caps` while editing a
    # comment and silently dropped fans, light and stop -- a far worse regression than the bug being
    # fixed, and invisible to every other test here. These are the capabilities that share the
    # function, so they belong in its test.
    rich = caps_for(["bed_mesh", "exclude_object", "fan_generic fan0", "output_pin main_led",
                     "gcode_macro CANCEL_PRINT_CONFIRMED"])
    assert {"fans", "light", "stop", "start", "calibrate"} <= rich
    u1 = caps_for(["bed_mesh", "exclude_object", "print_task_config", "gcode_macro CANCEL_PRINT"])
    # The U1 DECLARES `start` (multicolour was unreachable on the one printer it was written for) and
    # still WITHHOLDS `calibrate`, whose vendor macros nobody has vetted. Both halves are pinned.
    assert "start" in u1, "the U1 must declare `start`: it is the only route to the multicolour feature"
    assert "calibrate" not in u1, "the U1 still withholds `calibrate`, deliberately and separately"
    assert {"bed_mesh", "skip_objects"} <= u1, "which costs it neither of the rows it can serve"


def test_any_driver_that_can_send_at_all_can_send_an_ARBITRARY_command():
    """`executor.ACTIONS` is a closed list of fifteen typed actions, and that is only not a ban because
    `gcode` is one of them: anything a printer's own command language can say goes through it, and is
    profile-checked line by line exactly like a typed action. A family that can be commanded but has
    no `gcode` route has a closed list that IS its limit -- which is what Bambu had, where raw G-code
    raised `Unsupported` while the same `gcode_line` MQTT command was already carrying the fans and
    both heaters. The two walks above could not see it: not servable and not declared is consistent,
    and consistently a ban.

    A watch-only family is exempt and must be: there is no implementation of its protocol here to
    send anything with, which is a limit rather than a refusal, and its driver says so.
    """
    for name, drv in _drivers():
        caps = set(drv.capabilities)
        if not (caps & set(CONTROL_CAPS)):
            continue                      # watch-only: cannot send anything, so nothing is banned
        assert "gcode_console" in caps, (
            f"{name} can be commanded but has no route for a command the typed list does not name. "
            f"That makes `ACTIONS` a ban by omission on this family."
        )
        try:
            forms = drv.commands_for("gcode", {"line": "M117 hello"})
        except Unsupported as e:
            raise AssertionError(f"{name} declares gcode_console and then refuses it: {e}") from None
        assert forms, f"{name} built no command form for a raw G-code line"


def test_bambu_declares_none_of_the_rows_it_cannot_serve():
    """The specific regression, stated in the customer's terms and checked against the real A1's own
    answers: /bed-mesh, /config/macros and /objects all 404, /files answers with its real contents.

    Deliberately NOT the general rule -- the two walks above are that. This exists so a change that
    quietly re-declares one of these on Bambu names the user's printer when it fails."""
    _, bb = _drivers()[1]
    caps = set(bb.capabilities)
    assert "files" in caps, "the real A1 lists its files over FTPS; hiding that row loses a working feature"
    assert "skip_objects" in caps, "the user switched the A1's skip objects on 2026-10-21 (bambu.SKIP_ENABLED)"
    for cap in ("bed_mesh", "macros"):
        assert cap not in caps, (
            f"Bambu must not declare {cap!r}: it is unimplemented or unprovable against the real "
            "printer, and declaring it puts a row back on the screen that opens and refuses."
        )


def test_bambu_start_is_declared_only_once_it_has_been_fired_at_a_real_printer():
    """`start` LEFT THE LIST ABOVE ON, and that is a change of reason rather than of behaviour. It used to
    be listed as "unimplemented", which stopped being true when the Bambu driver grew `_upload_gcode` and
    a `project_file` request; the file upload is now proven against a Bambu A1, byte-identical on
    a round trip. What has never happened is the start itself.

    So the condition is no longer "never" but "not until the machine has said yes", and the fact
    lives in ONE place -- `bambu.START_FIRED_ON_HARDWARE` -- which the driver reads and this test
    reads. Hardcoding the absence here would mean the day someone proves the start, this test fails
    for the wrong reason and the obvious fix is to delete it.

    `test_bambu_send.py` holds the same coupling from the driver's side; this end exists so the
    guard that watches every capability also watches this one."""
    from printerpilot_hub.drivers.bambu import START_FIRED_ON_HARDWARE

    _, bb = _drivers()[1]
    declared = "start" in set(bb.capabilities)
    assert declared == START_FIRED_ON_HARDWARE, (
        "`start` on Bambu is declared exactly when it has been fired at a real printer. It is "
        f"declared={declared} and START_FIRED_ON_HARDWARE={START_FIRED_ON_HARDWARE}. Declaring it "
        "without that proof sends the user's file and then fails to start it, which is a row on his "
        "printer's screen that opens and refuses."
    )
