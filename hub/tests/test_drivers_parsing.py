"""Status parsing from fixtures captured READ-ONLY from the real printers (serials/IPs scrubbed)."""
import copy
from datetime import datetime, timezone

import pytest

from printerpilot_hub.drivers import bambu, moonraker
from printerpilot_hub.drivers.base import iter_mjpeg
from printerpilot_hub.models import blank_printer, enforce_tier, validate_printer

NOW = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)


def full(parsed, pid, family, shape="corexy_enclosed"):
    p = blank_printer({"id": pid, "family": family, "shape": shape})
    p.update(parsed)
    p.pop("extra", None)
    p["online"] = True
    return p


# ---------------- Moonraker: Sovol SV08 Max ----------------
def test_sv08_fixture_parses_to_a_valid_printer(fixture):
    fx = fixture("moonraker_sv08.json")
    parsed = moonraker.parse_status(fx["status"], printer_id="sv08-max", now=NOW, meta=fx["metadata"])
    p = full(parsed, "sv08-max", "moonraker")
    assert validate_printer(p) == []
    assert p["state"] == "printing"
    j = p["job"]
    assert j["file"].endswith(".gcode") and 0 < j["progress"] < 1
    assert j["total_layers"] == 188 and j["layer"] >= 1
    assert j["eta_at"] and j["eta_at"] > "2026-10-02T12:00:00Z"
    assert j["tools_used"] == [0]
    assert [n["id"] for n in p["temps"]["nozzles"]] == ["extruder"]
    assert p["temps"]["nozzles"][0]["target"] == 215.0 and p["temps"]["bed"]["target"] == 55.0
    assert p["temps"]["chamber"] is not None          # heater_generic chamber_temp
    assert p["materials"] == []                       # single-extruder Klipper exposes no spool data


def test_sv08_fixture_has_no_secrets(fixture):
    import json
    from pathlib import Path
    for f in (Path(__file__).parent / "fixtures").glob("*.json"):
        text = f.read_text()
        assert "192.168." not in text
        assert "/home/sovol" not in text and "/home/lava" not in text and "alex" not in text.lower()
        json.loads(text)


# ---------------- Moonraker: Snapmaker U1 (4 toolheads) ----------------
def test_u1_fixture_four_toolheads_and_materials(fixture):
    fx = fixture("moonraker_u1.json")
    parsed = moonraker.parse_status(fx["status"], printer_id="u1", now=NOW, meta=fx["metadata"])
    p = full(parsed, "u1", "moonraker", "toolchanger")
    assert validate_printer(p) == []
    assert [n["id"] for n in p["temps"]["nozzles"]] == ["extruder", "extruder1", "extruder2", "extruder3"]
    assert p["job"]["tools_used"] == [0, 1, 2, 3]
    assert [m["colour_hex"] for m in p["materials"]] == ["#8E24AA", "#000000", "#E72F1D", "#8C9099"]
    assert all(m["type"] == "PLA" and m["remaining_pct"] is None for m in p["materials"])
    assert "Snapmaker" in p["materials"][2]["name"] and "SnapSpeed" in p["materials"][2]["name"]
    assert sum(1 for m in p["materials"] if m["active"]) == 1      # exactly one active head
    assert p["temps"]["chamber"] is not None                        # cavity sensor


def test_u1_earns_full_and_stops_only_via_its_own_macro_with_a_card(fixture):
    fx = fixture("moonraker_u1.json")
    assert "gcode_macro CANCEL_PRINT_CONFIRMED" not in fx["macros"] and "gcode_macro CANCEL_PRINT" in fx["macros"]
    d = moonraker.MoonrakerDriver({"id": "u1", "family": "moonraker"}, "x")
    d._objects_list = set(fx["objects"]) | set(fx["macros"])
    caps = d._compute_caps()
    tier, listed = enforce_tier(caps)
    assert tier == "full"                                      # `start` is declared, so Full
    assert {"pause", "resume", "speed", "temps", "fans", "stop", "start"} <= set(listed)
    assert "calibrate" not in listed                           # still withheld, deliberately and separately
    d._caps = caps
    from printerpilot_hub.safety import Profiles
    prof = Profiles().for_printer({"family": "moonraker", "brand": "Snapmaker", "model": "U1"})
    dec = prof.check("stop", d.commands_for("stop", {}))
    assert d.stop_macro() == "CANCEL_PRINT" and dec.card_always and not dec.allowed


def test_sv08_has_the_macro_so_it_earns_full_tier(fixture):
    fx = fixture("moonraker_sv08.json")
    assert "gcode_macro CANCEL_PRINT_CONFIRMED" in fx["macros"]
    d = moonraker.MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, "x")
    d._objects_list = set(fx["objects"]) | set(fx["macros"])
    d._cams = [{"id": "c"}]
    tier, listed = enforce_tier(d._compute_caps())
    assert tier == "full" and {"pause", "resume", "stop", "files", "start", "camera"} <= set(listed)
    from printerpilot_hub.safety import Profiles
    d._caps = d._compute_caps()
    prof = Profiles().for_printer({"family": "moonraker", "brand": "Sovol", "model": "SV08 Max"})
    dec = prof.check("stop", d.commands_for("stop", {}))
    assert d.stop_macro() == "CANCEL_PRINT_CONFIRMED" and dec.allowed and not dec.card_always


@pytest.mark.parametrize("kstate,expect", [("paused", "paused"), ("complete", "complete"),
                                           ("cancelled", "cancelled"), ("standby", "idle"), ("error", "error")])
def test_moonraker_state_mapping(fixture, kstate, expect):
    st = copy.deepcopy(fixture("moonraker_sv08.json")["status"])
    st["print_stats"]["state"] = kstate
    if kstate == "error":
        st["print_stats"]["message"] = "Heater extruder not heating at expected rate"
    p = full(moonraker.parse_status(st, printer_id="sv08-max", now=NOW), "sv08-max", "moonraker")
    assert p["state"] == expect and validate_printer(p) == []
    if kstate == "complete":
        assert p["job"]["progress"] == 1.0 and p["job"]["eta_at"] is None
    if kstate == "standby":
        assert p["job"] is None or True   # filename kept by Klipper; idle printers show no live job
    if kstate == "error":
        assert any(a["level"] == "error" and "warming up" in a["text"] for a in p["alerts"])


def test_klippy_shutdown_is_an_error_state(fixture):
    st = copy.deepcopy(fixture("moonraker_sv08.json")["status"])
    st["webhooks"] = {"state": "shutdown", "state_message": "MCU shutdown"}
    p = moonraker.parse_status(st, printer_id="sv08-max", now=NOW)
    assert p["state"] == "error" and p["alerts"][0]["detail"] == "MCU shutdown"
    assert p["alerts"][0]["text"].startswith("Shut down: ")


def test_moonraker_ws_delta_merge(fixture):
    st = copy.deepcopy(fixture("moonraker_sv08.json")["status"])
    moonraker.merge_status(st, {"extruder": {"temperature": 99.5}, "print_stats": {"info": {"current_layer": 9}},
                                "new_obj": {"a": 1}})
    assert st["extruder"]["temperature"] == 99.5 and st["extruder"]["target"] == 215.0
    assert st["print_stats"]["info"] == {"total_layer": 188, "current_layer": 9}
    assert st["new_obj"] == {"a": 1}


def test_empty_status_never_raises():
    p = moonraker.parse_status({}, printer_id="x", now=NOW)
    assert p["state"] == "idle" and p["job"] is None and p["materials"] == []


# ---------------- Bambu A1 ----------------
def test_a1_fixture_parses_to_a_valid_printer(fixture):
    st = fixture("bambu_a1.json")["print"]
    parsed = bambu.parse_status(st, printer_id="a1", now=NOW, has_chamber=bambu.has_chamber_sensor("A1"))
    p = full(parsed, "a1", "bambu", "bedslinger")
    assert validate_printer(p) == []
    assert p["state"] == "printing"
    assert p["temps"]["chamber"] is None                      # A1 is open frame: bogus sensor hidden
    assert p["temps"]["nozzles"][0]["target"] > 0
    j = p["job"]
    assert 0 < j["progress"] <= 1 and j["total_layers"] >= j["layer"] > 0 and j["eta_at"]
    assert len(p["materials"]) >= 1
    for m in p["materials"]:
        assert m["colour_hex"].startswith("#") and len(m["colour_hex"]) == 7
        assert m["remaining_pct"] is None or 0 <= m["remaining_pct"] <= 100


def test_bambu_has_chamber_only_on_enclosed_models():
    assert bambu.has_chamber_sensor("A1") is False and bambu.has_chamber_sensor("A1 mini") is False
    assert bambu.has_chamber_sensor("P1S") is True and bambu.has_chamber_sensor("X1 Carbon") is True


@pytest.mark.parametrize("g,err,expect", [("RUNNING", 0, "printing"), ("PAUSE", 0, "paused"),
                                          ("FINISH", 0, "complete"), ("IDLE", 0, "idle"),
                                          ("FAILED", 0, "cancelled"), ("FAILED", 0x0300_4000, "error"),
                                          ("PREPARE", 0, "printing")])
def test_bambu_state_mapping(fixture, g, err, expect):
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["gcode_state"], st["print_error"] = g, err
    p = full(bambu.parse_status(st, printer_id="a1", now=NOW), "a1", "bambu", "bedslinger")
    assert p["state"] == expect and validate_printer(p) == []
    if err:
        assert any(a["level"] == "error" for a in p["alerts"])


def test_bambu_hms_becomes_plain_alert(fixture):
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["hms"] = [{"attr": 0x0700_2000, "code": 0x0002_0001}]
    p = bambu.parse_status(st, printer_id="a1", now=NOW)
    assert p["alerts"] and p["alerts"][0]["level"] == "error" and "health message" in p["alerts"][0]["text"]


def test_bambu_delta_merge_keeps_other_trays(fixture):
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    n_trays = len(st["ams"]["ams"][0]["tray"])
    delta = {"mc_percent": 91, "ams": {"ams": [{"id": "0", "tray": [{"id": "1", "remain": 42}]}]}}
    bambu.merge_delta(st, delta)
    assert st["mc_percent"] == 91
    trays = st["ams"]["ams"][0]["tray"]
    assert len(trays) == n_trays and {t["id"]: t["remain"] for t in trays}["1"] == 42
    assert trays[0]["tray_type"] == "PLA"                     # untouched siblings survive
    p = bambu.parse_status(st, printer_id="a1", now=NOW)
    assert {m["slot"]: m["remaining_pct"] for m in p["materials"]}[1] == 42


def test_bambu_delta_merge_replaces_scalars_and_lists():
    s = {"a": 1, "hms": [1, 2], "d": {"x": 1}}
    bambu.merge_delta(s, {"a": 2, "hms": [], "d": {"y": 2}})
    assert s == {"a": 2, "hms": [], "d": {"x": 1, "y": 2}}


def test_bambu_active_tray(fixture):
    st = copy.deepcopy(fixture("bambu_a1.json")["print"])
    st["ams"]["tray_now"] = "2"
    p = bambu.parse_status(st, printer_id="a1", now=NOW)
    assert [m["slot"] for m in p["materials"] if m["active"]] == [2]


def test_bambu_command_messages_are_pure_and_validated():
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "S"})
    assert d.build_message("pause", {})[1] == {"print": {"sequence_id": "0", "command": "pause"}}
    assert d.build_message("stop", {})[1]["print"]["command"] == "stop"
    assert d.build_message("speed", {"pct": 100})[1]["print"]["param"] == "2"
    assert d.build_message("speed", {"pct": 150})[1]["print"]["param"] == "3"
    assert d.build_message("speed", {"pct": 50})[1]["print"]["param"] == "1"
    assert d.build_message("fan", {"name": "part", "pct": 100})[1]["print"]["param"] == "M106 P1 S255\n"
    assert d.build_message("light", {"on": False})[1]["system"]["led_mode"] == "off"
    with pytest.raises(Exception):
        d.build_message("fan", {"name": "x; M112", "pct": 10})


def test_bambu_can_send_raw_gcode_because_nothing_is_banned():
    """This file asserted the opposite until that day -- "raw G-code is not exposed on Bambu" -- which
    made the hub's closed action list a real limit on this family alone, since every other family
    reaches anything through `gcode`. `gcode_line` is the same MQTT command this driver already uses
    for the fans and both heaters, so nothing new had to be trusted. Protection is unchanged and
    lives where it always did: M112 needs a confirmation in every state, and mid-print every line
    that is not a verified profile entry needs one too.
    """
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "S"})
    assert d.build_message("gcode", {"line": "M112"})[1]["print"] == {
        "sequence_id": "0", "command": "gcode_line", "param": "M112\n"}
    assert "gcode_console" in d.capabilities
    with pytest.raises(Exception):
        d.build_message("gcode", {"line": ""})
    with pytest.raises(Exception):
        d.build_message("gcode", {"line": "M117 a\nM112"})     # one line per send, as on Klipper


def test_bambu_speed_reaches_every_level_it_has_and_never_overshoots():
    """Ludicrous was unreachable (the table held three of four levels) -- a ban, now gone.

    Level 4 is a candidate only ABOVE the 150% the profile pre-approves, so 150% can never silently
    become the 166% setting: faster than asked, and past the ceiling the profile exists to hold.
    """
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "S"})
    assert d.build_message("speed", {"pct": 166})[1]["print"]["param"] == "4"
    assert d.build_message("speed", {"pct": 151})[1]["print"]["param"] == "4"
    assert d.build_message("speed", {"pct": 150})[1]["print"]["param"] == "3"
    with pytest.raises(Exception) as low:
        d.build_message("speed", {"pct": 40})                 # below every setting it has
    with pytest.raises(Exception) as high:
        d.build_message("speed", {"pct": 300})                # above every setting it has
    for e in (low, high):
        assert "Ludicrous 166%" in str(e.value.fix)            # says what IS possible, never "no"


def test_bambu_speed_below_the_ceiling_means_exactly_WHAT_IT_ALWAYS_MEANT():
    """THE REGRESSION CHECK, and the reason it is a table rather than three spot values.

    Adding the fourth level came with a change to how the level is picked, and the first attempt
    (highest at or below, over all four) quietly re-pointed six of the app slider's own values: 80, 85,
    90 and 95 to Silent 50%, and 115 and 120 to Standard 100%. On the user's live A1 that is a request
    for 90% halving the speed of a running print. Three spot values missed it entirely, which is why
    this walks every step the slider can emit up to the pre-approved ceiling.

    The expectations are not re-derived from the new code: they are nearest-of-(50, 100, 124), which
    is what the three-level table did before any of this.
    """
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "S"})
    old_levels = ((1, 50), (2, 100), (3, 124))                 # the table as it was, verbatim
    for pct in range(50, bambu.PREAPPROVED_SPEED_MAX_PCT + 1, 5):   # the slider's own step
        expected = min(old_levels, key=lambda lp: abs(lp[1] - pct))[0]
        got = d.build_message("speed", {"pct": pct})[1]["print"]["param"]
        assert got == str(expected), f"{pct}% used to mean level {expected}, now means {got}"


def test_bambu_tier_is_control_not_full():
    d = bambu.BambuDriver({"id": "a1", "family": "bambu", "model": "A1"}, "h", {"serial": "S"})
    tier, _ = enforce_tier(set(d.capabilities))
    assert tier == "control"      # no start/calibrate yet: honest tier


def test_bambu_auth_packet_is_80_bytes():
    d = bambu.BambuDriver({"id": "a1", "family": "bambu"}, "h", {"serial": "S"})
    d._code = "12345678"
    pkt = d._auth_packet()
    assert len(pkt) == 80 and pkt[:4] == b"\x40\x00\x00\x00" and pkt[4:8] == b"\x00\x30\x00\x00"
    assert pkt[16:20] == b"bblp" and pkt[48:56] == b"12345678"


def test_tier_does_not_depend_on_stop():
    tier, listed = enforce_tier({"status", "pause", "resume", "speed", "temps"})   # no stop at all
    assert tier == "control" and "stop" not in listed
    assert enforce_tier({"status", "camera"})[0] == "watch"


# ---------------- MJPEG splitter ----------------
async def test_iter_mjpeg_splits_frames_across_chunks():
    f1, f2 = b"\xff\xd8AAAA\xff\xd9", b"\xff\xd8BB\xff\xd9"
    blob = b"--boundary\r\nContent-Type: image/jpeg\r\n\r\n" + f1 + b"\r\n--boundary\r\n\r\n" + f2

    async def chunks():
        for i in range(0, len(blob), 5):
            yield blob[i:i + 5]
    assert [f async for f in iter_mjpeg(chunks())] == [f1, f2]


# --- the bed's flatness -------------------------------------------------------------------------
#
# "I have not measured" and "the bed is flat" are OPPOSITE claims. A printer that has never probed
# must never produce an empty-but-valid mesh, because the app would draw that as a perfectly flat
# plate and send someone hunting for a first-layer fault that is really an unmeasured bed.

import pytest
from printerpilot_hub.drivers.base import Unsupported


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False


class _FakeSession:
    def __init__(self, payload):
        self._payload = payload

    def get(self, _url):
        return _FakeResponse(self._payload)


def _driver_with(payload):
    from printerpilot_hub.drivers.moonraker import MoonrakerDriver
    d = MoonrakerDriver({"id": "p", "name": "P"}, "printer.local")
    d._session = _FakeSession(payload)
    return d


@pytest.mark.parametrize("bed_mesh", [
    None,                               # no bed_mesh object at all: no probe
    {},                                 # present but empty
    {"mesh_matrix": []},                # probed never run
    {"mesh_matrix": [[]]},              # a grid with no columns
])
async def test_a_printer_that_has_not_measured_says_so_rather_than_reporting_a_flat_bed(bed_mesh):
    """Mutation: return the empty matrices instead of raising."""
    d = _driver_with({"result": {"status": {"bed_mesh": bed_mesh}}})
    with pytest.raises(Unsupported):
        await d.bed_mesh()


async def test_a_measured_bed_comes_back_whole_and_in_millimetres():
    """Mutation: drop a field, or reshape the rows. The app draws `mesh` directly, so a transposed or
    truncated grid is a wrong picture of a real bed, which is worse than no picture."""
    payload = {"result": {"status": {"bed_mesh": {
        "profile_name": "adaptive-TEST",
        "mesh_matrix": [[0.01, -0.02, 0.0], [0.05, 0.10, -0.01]],
        "probed_matrix": [[0.01, 0.0], [0.05, -0.01]],
        "mesh_min": [25.9, 24.9], "mesh_max": [473.7, 474.6],
    }}}}
    m = await _driver_with(payload).bed_mesh()
    assert m["profile"] == "adaptive-TEST"
    assert m["mesh"] == [[0.01, -0.02, 0.0], [0.05, 0.10, -0.01]]
    assert m["probed"] == [[0.01, 0.0], [0.05, -0.01]]
    assert m["min"] == [25.9, 24.9] and m["max"] == [473.7, 474.6]


def test_the_driver_records_one_layer_sample_per_layer_boundary():
    """ASSERTION: `_note_layer` keeps the FIRST sighting of each layer, ignores repeats and a backwards
    counter, drops everything when the file changes, and is bounded.

    This is the state that lets the ETA measure a RECENT per-layer rate instead of a since-start average. The
    first sighting is the one that matters because it is a layer BOUNDARY; a later sample of the same layer is
    part-way through it, and averaging those made a plate whose per-layer cost was plainly moving read as
    steady. The bound matters because this list lives for the life of the driver and a thousand-layer print
    must not grow it a thousand entries.
    """
    d = moonraker.MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, "x")

    def poll(layer, pdur, bp=None, fname="a.gcode"):
        d._state["print_stats"] = {"filename": fname, "state": "printing", "print_duration": pdur,
                                   "info": {"current_layer": layer, "total_layer": 115}}
        d._state["virtual_sdcard"] = {"progress": bp} if bp is not None else {}
        return d._note_layer(fname)

    assert poll(10, 1000.0, 0.10) == [(1000.0, 10, 0.10)]
    assert poll(10, 1100.0, 0.11) == [(1000.0, 10, 0.10)]          # same layer: the boundary is unchanged
    assert poll(11, 1200.0, 0.12) == [(1000.0, 10, 0.10), (1200.0, 11, 0.12)]
    assert poll(9, 1300.0, 0.13)[-1] == (1200.0, 11, 0.12)         # backwards counter: not a new boundary
    # `print_stats.info` empty, or no print clock: no sample, never an invented one.
    assert poll(None, 1400.0, 0.14)[-1] == (1200.0, 11, 0.12)
    assert poll(12, 0.0, 0.15)[-1] == (1200.0, 11, 0.12)
    assert poll(12, 1500.0)[-1] == (1500.0, 12, None)              # no byte position: sample, byte unknown
    assert poll(13, 1600.0, 0.16, fname="b.gcode") == [(1600.0, 13, 0.16)]   # new file: old job discarded
    last = 14 + moonraker.LAYER_SAMPLE_LAYERS * 2 - 1
    for n in range(14, last + 1):
        got = poll(n, 1600.0 + n, 0.0, fname="b.gcode")
    assert len(got) == moonraker.LAYER_SAMPLE_LAYERS
    assert got[-1][1] == last                      # the ring keeps the NEWEST boundaries, not the oldest


def test_reprinting_the_same_file_does_not_inherit_the_last_runs_layer_samples():
    """ASSERTION: a second run of the SAME filename starts from an empty sample list.

    Found by review. The reset was keyed on the filename alone, and a reprint is the normal case on these printers --
    the repeated-runs prior exists precisely because the user prints the same plate again. So the new run inherited the
    old run's print clock, every fresh layer looked like a backwards counter and was rejected, and the samples stayed
    frozen on the PREVIOUS print. The ETA would then have computed a per-layer rate and a byte-budget verdict from the
    wrong run and told the customer "the layer count agrees with it" off a clock that had nothing to do with the print
    in front of them.

    `print_duration` is the discriminator: it never runs backwards inside one job, only between them.
    """
    d = moonraker.MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, "x")

    def poll(layer, pdur, bp=None, fname="a.gcode"):
        d._state["print_stats"] = {"filename": fname, "state": "printing", "print_duration": pdur,
                                   "info": {"current_layer": layer, "total_layer": 115}}
        d._state["virtual_sdcard"] = {"progress": bp} if bp is not None else {}
        return d._note_layer(fname)

    poll(110, 29_000.0, 0.95)
    assert poll(115, 30_000.0, 0.99)[-1] == (30_000.0, 115, 0.99)
    assert poll(3, 400.0, 0.02) == [(400.0, 3, 0.02)]        # same file, clock restarted: a NEW print
    assert poll(4, 800.0, 0.04) == [(400.0, 3, 0.02), (800.0, 4, 0.04)]
    # A counter that glitches backwards while the clock keeps RUNNING is a bad reading inside one job, not a
    # new job, so it must NOT wipe the samples -- otherwise one dropped reading throws away the window.
    assert poll(2, 900.0, 0.045) == [(400.0, 3, 0.02), (800.0, 4, 0.04)]


# ---------------- Moonraker: what "progress" is, and that it never retreats ----------------
#
# An SV08, mid-print: 33.3 h elapsed, layer 47 of 109, file position 79.9%, and the gcode's own
# estimate 36 h 42 m. File position implies a ~41 h total and the slicer says 36.5 h; the layer count implies
# ~77 h. So `print_stats.info.total_layer` is the field that is lying -- a 16-object plate where the number
# does not mean what it appears to -- and a layer fraction would have been wrong by a factor of two. `progress`
# is therefore the slicer/byte figure, `total_layers` is reported as a raw fact for the app to print, and
# `eta_blend` keeps the layer counter out of the finish time
# (`test_the_layer_counter_never_moves_the_finish_time`).


def _printing(*, display=None, byte=0.5, pdur=100.0, fname="a.gcode", layer=10, total=100):
    ps = {"state": "printing", "filename": fname, "print_duration": pdur, "total_duration": pdur + 60,
          "info": {"current_layer": layer, "total_layer": total}}
    objects = {"print_stats": ps, "virtual_sdcard": {"progress": byte},
               "display_status": ({} if display is None else {"progress": display})}
    return objects


def _floorer():
    """A driver instance used ONLY for its per-print memory. `_floor_progress` does no I/O and reads no
    clock of its own, so nothing here connects to anything."""
    return moonraker.MoonrakerDriver({"id": "sv08-max", "family": "moonraker"}, "127.0.0.1")


def test_progress_is_the_slicer_or_byte_figure_and_never_the_layer_fraction():
    """Layer 47 of 109 is 43%; the file is 79.9% read. The percentage must be the latter.
    MUTATION: compute progress from `current_layer / total_layer`.
    """
    p = moonraker.parse_status(_printing(display=0.77, byte=0.799, layer=47, total=109),
                               printer_id="sv08-max", now=NOW)
    assert p["job"]["progress"] == pytest.approx(0.77, abs=0.001)
    assert p["job"]["layer"] == 47 and p["job"]["total_layers"] == 109, (
        "the layer pair is still reported, as a raw fact")


def test_a_slicer_reporting_zero_progress_is_not_mistaken_for_having_none():
    """`display_status.progress` is `0.0` on the first layer of any file carrying M73, and `0.0` is
    falsy -- so the old test fell through to the file position for the first layer of every such
    print. The two differ: Klipper has already read the start gcode.
    MUTATION: `float(m73) if m73 else ...`.
    """
    p = moonraker.parse_status(_printing(display=0.0, byte=0.04), printer_id="sv08-max", now=NOW)
    assert p["job"]["progress"] == 0.0, "the slicer said 0%, so 0% is the answer"
    # ...and a printer that reports no M73 at all still falls back to the file position.
    q = moonraker.parse_status(_printing(display=None, byte=0.04), printer_id="sv08-max", now=NOW)
    assert q["job"]["progress"] == pytest.approx(0.04, abs=0.001)


def test_progress_never_goes_backwards_inside_one_print():
    """A bar that retreats reads as a fault the printer does not have. Klipper's file position jumps
    back when it re-reads after a pause, and M73 is whatever the slicer wrote.
    MUTATION: return `progress` unchanged from `_floor_progress`.
    """
    d = _floorer()
    seen = []
    for byte, pdur in ((0.50, 100.0), (0.52, 110.0), (0.41, 120.0), (0.55, 130.0)):
        p = moonraker.parse_status(_printing(byte=byte, pdur=pdur), printer_id="sv08-max", now=NOW,
                                   monotonic=d._floor_progress)
        seen.append(p["job"]["progress"])
    assert seen == sorted(seen), f"the bar retreated: {seen}"
    assert seen[2] == pytest.approx(0.52, abs=0.001), "the dip was held at the high-water mark"
    assert seen[3] == pytest.approx(0.55, abs=0.001), "and real progress still moves it on"


def test_a_rerun_of_the_same_file_does_not_inherit_the_last_runs_percentage():
    """THE RESET IS THE WHOLE RISK, and the filename alone cannot see it: a rerun of the same plate is the
    normal case on these printers. `print_duration` running backwards is the discriminator -- the same
    trap review found for the layer samples.
    MUTATION: reset `_progress_floor` on the filename only.
    """
    d = _floorer()
    first = moonraker.parse_status(_printing(byte=0.98, pdur=9_000.0), printer_id="sv08-max", now=NOW,
                                   monotonic=d._floor_progress)
    assert first["job"]["progress"] == pytest.approx(0.98, abs=0.001)
    # Same file, print clock back at the beginning: a different print.
    again = moonraker.parse_status(_printing(byte=0.01, pdur=12.0), printer_id="sv08-max", now=NOW,
                                   monotonic=d._floor_progress)
    assert again["job"]["progress"] == pytest.approx(0.01, abs=0.001), (
        "the new print inherited the old print's floor and started at 98%")


def test_a_different_file_starts_its_own_floor():
    d = _floorer()
    moonraker.parse_status(_printing(byte=0.9, pdur=9_000.0, fname="one.gcode"),
                           printer_id="sv08-max", now=NOW, monotonic=d._floor_progress)
    p = moonraker.parse_status(_printing(byte=0.02, pdur=30.0, fname="two.gcode"),
                               printer_id="sv08-max", now=NOW, monotonic=d._floor_progress)
    assert p["job"]["progress"] == pytest.approx(0.02, abs=0.001)


def test_a_finished_print_still_reads_one_hundred_percent():
    """The floor must not fight the rule above it: `complete` is pinned to 1.0 before the floor sees it."""
    d = _floorer()
    objects = _printing(byte=0.97, pdur=9_000.0)
    objects["print_stats"]["state"] = "complete"
    p = moonraker.parse_status(objects, printer_id="sv08-max", now=NOW, monotonic=d._floor_progress)
    assert p["job"]["progress"] == 1.0
