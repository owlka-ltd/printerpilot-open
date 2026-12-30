"""Snapmaker's per-filament tool-change retract, honoured through the machine's per-extruder list.

Honest scope, repeated from vendor_tuning.py: these pin that the VENDOR'S OWN number reaches the slicer. They do not,
and nothing here can, show that 10 mm instead of 5 mm hurts a print."""
import glob
import json
import os
from pathlib import Path

import pytest

from printerpilot_hub.slicer import orca_choice, runner, vendor_tuning as vt
from printerpilot_hub.slicer.profiles import ProfileStore, has_vendor

U1 = {"printer_model": "Snapmaker U1", "retract_length_toolchange": ["10", "10", "10", "10"]}
FORK_FILAMENTS = Path("/Applications/Snapmaker Orca.app/Contents/Resources/profiles/Snapmaker/filament")


def test_a_listed_filament_writes_the_vendors_value_into_its_own_extruder_slot():
    m = dict(U1)
    changed = vt.apply_toolchange_retract(m, ["Snapmaker PLA Silk @U1", "Snapmaker PLA @U1", "Snapmaker ABS @U1"])
    assert m["retract_length_toolchange"] == ["5", "10", "5", "10"]
    assert changed == {0: 5.0, 2: 5.0}


def test_an_unlisted_filament_is_left_at_the_machine_default():
    m = dict(U1)
    assert vt.apply_toolchange_retract(m, ["Snapmaker PLA @U1", "Some Brand PLA"]) == {}
    assert m["retract_length_toolchange"] == ["10"] * 4


def test_only_a_snapmaker_u1_is_touched():
    m = {"printer_model": "Sovol SV08 MAX", "retract_length_toolchange": ["10"]}
    assert vt.apply_toolchange_retract(m, ["Snapmaker PLA Silk @U1"]) == {} and m["retract_length_toolchange"] == ["10"]


def test_a_filament_slot_beyond_the_machines_extruders_is_ignored():
    m = {"printer_model": "Snapmaker U1", "retract_length_toolchange": ["10", "10"]}
    vt.apply_toolchange_retract(m, ["x", "x", "Snapmaker PLA Silk @U1"])
    assert m["retract_length_toolchange"] == ["10", "10"]


def test_the_machines_shared_list_is_not_mutated_in_place():
    shared = ["10"] * 4
    m = {"printer_model": "Snapmaker U1", "retract_length_toolchange": shared}
    vt.apply_toolchange_retract(m, ["Snapmaker PLA Silk @U1"])
    assert shared == ["10"] * 4


def _files(tmp_path, machine, names, overrides=None):
    store = ProfileStore(tmp_path / "none")
    fil = [{"name": n, "filament_type": ["PLA"]} for n in names]
    files, _p, _f, _r = runner.build_preset_files(machine, {"name": "p"}, fil, overrides or {}, store, tmp_path / "d")
    return json.loads(files[0].read_text())


def test_the_slice_writes_the_tuned_value_into_the_machine_file(tmp_path):
    """MUTATION: delete the `vendor_tuning.apply_toolchange_retract` call in `build_preset_files`; this fails."""
    m = _files(tmp_path, {"name": "m", **U1}, ["Snapmaker PLA Silk @U1", "Snapmaker PLA @U1"])
    assert m["retract_length_toolchange"] == ["5", "10", "10", "10"]


def test_an_explicit_override_still_wins(tmp_path):
    m = _files(tmp_path, {"name": "m", **U1}, ["Snapmaker PLA Silk @U1"],
               overrides={"retract_length_toolchange": ["7", "7", "7", "7"]})
    assert m["retract_length_toolchange"] == ["7", "7", "7", "7"]


@pytest.mark.skipif(not FORK_FILAMENTS.is_dir(), reason="needs the Snapmaker Orca app's own profiles")
def test_every_number_in_the_table_is_what_snapmakers_own_profile_says():
    """The provenance claim, checked: no entry is invented or has drifted."""
    seen = {}
    for f in glob.glob(str(FORK_FILAMENTS / "*.json")):
        j = json.load(open(f))
        if "filament_retract_length_toolchange" in j:
            seen[j["name"]] = float(j["filament_retract_length_toolchange"][0])
    assert seen == vt.FILAMENT_RETRACT_LENGTH_TOOLCHANGE


# ------------------------------------------------------------------------------------------ the top-cover purifier
from printerpilot_hub.slicer.profiles import default_root

START = "\n".join(["SET_PRINT_AUTO_BED_LEVELING ENABLE=1", "PRINT_START", "TIMELAPSE_START", "M204 S10000", "",
                   "G28 X Y", "M106 S255", "M190 S{bed_temperature_initial_layer_single}", "M107 P2", "G90",
                   "G0 Z5 F10000", "G28 Z"])
COMPACT = "PRINT_START  TOOL_TEMP={first_layer_temperature[initial_tool]} BED_TEMP=[first_layer_bed_temperature] TOOL=[initial_tool]"
HOT, COLD = "Generic ABS", "Snapmaker PLA @U1"
REAL_BUNDLE = pytest.mark.skipif(not has_vendor(default_root(), "Snapmaker"), reason="needs the installed OrcaSlicer bundle")


def F(*names):
    return [(n, None) for n in names]


def on_242():
    return orca_choice.active().version == "2.4.2"


#: OrcaSlicer 2.5.1's own U1 start G-code (every nozzle profile, measured) chooses the purifier itself from the plate's
#: lowest `temperature_vitrification`: <=50 strong cooling, <=70 weak cooling, else keep warm.
SNAPMAKER_PURIFIER = ("{if min_vitrification_temperature <= 50}", "{elsif min_vitrification_temperature <= 70}",
                      "SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45 FAN_SPEED=0.6 DELAY_OFF=600 ; keep warm")


def snapmaker_mode(settings):
    """The mode 2.5.1's U1 template picks for one filament: "cool" (strong or weak cooling, MODE=1) or "warm" (MODE=3)."""
    return "cool" if float(settings["temperature_vitrification"][0]) <= 70 else "warm"


def u1_machine(start=START):
    return {"printer_model": "Snapmaker U1", "retract_length_toolchange": ["10"] * 4, "machine_start_gcode": start}


def test_every_filament_hot_runs_a_warm_chamber():
    plan = vt.plan_chamber(F(HOT, "Generic ASA"))
    assert plan.mode == "warm" and plan.warning is None and plan.line == vt.PURIFIER_WARM


def test_a_cold_or_unlisted_filament_cools_and_petg_is_cold():
    for names in ([COLD], ["Some Brand PLA"], ["Generic PETG"], ["Snapmaker PETG HF @U1 0.2 nozzle"]):
        plan = vt.plan_chamber(F(*names))
        assert plan.mode == "cool" and plan.warning is None, names
    assert vt.FILAMENT_IS_HIGH_TEMPERATURE["Generic PETG"] == 0         # Snapmaker's own data, not ours


def test_the_system_suffix_the_bundle_puts_on_its_generics_is_looked_through():
    assert vt.plan_chamber(F("Generic ABS @System")).mode == "warm"
    assert vt.plan_chamber(F("Generic PETG @System")).mode == "cool"
    assert vt.plan_chamber(F("Generic PLA @System")).mode == "cool"


def test_a_flag_in_the_filaments_own_settings_outranks_the_table():
    assert vt.plan_chamber([("My Filament", {"filament_is_high_temperature": ["1"]})]).mode == "warm"
    assert vt.plan_chamber([("Generic ABS", {"filament_is_high_temperature": ["0"]})]).mode == "cool"
    assert vt.plan_chamber([("Generic ABS", {"filament_is_high_temperature": []})]).mode == "warm"   # nothing said: table


def test_a_mixed_plate_proceeds_cooling_and_names_the_conflict():
    """The coordinator's rule: never refuse. Say which filaments conflict, which way we went and why."""
    plan = vt.plan_chamber(F(HOT, COLD))
    assert plan.mode == "cool" and plan.line == vt.PURIFIER_COOL
    w = plan.warning
    assert HOT in w and COLD in w and "cooling" in w and "pauses" in w and "no warning" in w


def test_the_block_goes_after_m204_and_the_wait_after_the_bed_heats():
    m = u1_machine()
    plan = vt.apply_chamber_gcode(m, F(COLD))
    assert plan.mode == "cool" and plan.placement == "full"
    lines = m["machine_start_gcode"].split("\n")
    assert lines[lines.index("M204 S10000") + 2] == vt.PURIFIER_COOL
    assert lines[lines.index("G0 Z5 F10000") + 1] == vt.WAIT_CHAMBER
    assert lines.index(vt.PURIFIER_COOL) < lines.index("G28 X Y") < lines.index("M190 S{bed_temperature_initial_layer_single}") \
        < lines.index(vt.WAIT_CHAMBER) < lines.index("G28 Z")


def test_the_compact_print_start_profiles_are_left_alone_and_reported():
    """The live U1's PRINT_START only initialises (read from its Moonraker configfile): it heats and homes nothing. Lines
    placed after it would sit before any heating in a sequence that is not Snapmaker's, so none are added."""
    start = "\n".join(["; header", COMPACT, "G92 E0"])
    m = u1_machine(start)
    plan = vt.apply_chamber_gcode(m, F(COLD))
    assert plan.placement == "none" and m["machine_start_gcode"] == start


def test_a_start_gcode_that_already_has_a_purifier_command_is_left_alone():
    m = u1_machine(START + "\nSET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45")
    assert vt.apply_chamber_gcode(m, F(COLD)) is None and m["machine_start_gcode"].count("SET_PURIFIER_MODE") == 1


def test_only_a_snapmaker_u1_gets_a_purifier_command():
    m = {"printer_model": "Sovol SV08 MAX", "machine_start_gcode": START}
    assert vt.apply_chamber_gcode(m, F(COLD)) is None and "PURIFIER" not in m["machine_start_gcode"]


def test_a_u1_start_gcode_with_no_anchor_is_reported_not_passed_over(tmp_path, caplog):
    """A U1 slice that cannot carry the purifier lines must say so in the slice result and in the log."""
    m = u1_machine("G28\nM109 S200")
    plan = vt.apply_chamber_gcode(m, F(COLD))
    assert plan is not None and plan.placement == "none" and m["machine_start_gcode"] == "G28\nM109 S200"
    notes = []
    with caplog.at_level("WARNING"):
        runner.build_preset_files({"name": "m", **u1_machine("G28\nM109 S200")}, {"name": "p"}, [{"name": COLD}], {},
                                  ProfileStore(tmp_path / "none"), tmp_path / "d", notes)
    assert notes == [vt.UNPLACED_WARNING]
    assert any("no place found" in r.message for r in caplog.records)


def test_the_slice_carries_the_block_and_a_mixed_plate_warning(tmp_path):
    """MUTATION: delete the `apply_chamber_gcode` call in `build_preset_files`; this fails."""
    store = ProfileStore(tmp_path / "none")
    notes = []
    files, *_ = runner.build_preset_files({"name": "m", **u1_machine()}, {"name": "p"},
                                          [{"name": HOT}, {"name": COLD}], {}, store, tmp_path / "d", notes)
    gc = json.loads(files[0].read_text())["machine_start_gcode"]
    assert vt.PURIFIER_COOL in gc and vt.WAIT_CHAMBER in gc
    assert len(notes) == 1 and HOT in notes[0]


def test_a_plate_that_should_run_warm_never_gets_the_cooling_alarm():
    """The wrong mode that matters: MODE=1 arms the alarm that pauses a print, so an all-hot plate must not carry it."""
    m = u1_machine()
    vt.apply_chamber_gcode(m, F(HOT, "Generic ASA", "Snapmaker ABS @U1 0.6 nozzle"))
    gc = m["machine_start_gcode"]
    assert "MODE=3" in gc and "MODE=1" not in gc and "ALARM_TEMP" not in gc


@REAL_BUNDLE
def test_every_snapmaker_u1_machine_profile_gets_the_lines(tmp_path):
    """THE ANCHOR TEST, against the real flattened profiles. Upstream's 0.2/0.6/0.8/0.4+0.6 profiles used to open with
    `PRINT_START TOOL_TEMP=...` and a different sequence, so the purifier lines had nowhere to go. The store now completes
    them with the 0.4's G-code (see complete_u1_machine), so all five carry the full sequence and the lines.

    Re-measured on 2.5.1: every U1 profile's own start G-code now carries Snapmaker's purifier block (the vitrification
    if/elsif/else) and WAIT_CHAMBER_TEMP, so the hub adds NOTHING (its literal line would be a second, contradicting
    SET_PURIFIER_MODE); and only the 0.4+0.6, which still has no G-code of its own, is completed and says so."""
    st = ProfileStore()
    seen = []
    for n in st.vendor_index("Snapmaker").lists["machine"]:
        if not n.startswith("Snapmaker U1 ("):
            continue
        r = st.resolve("Snapmaker", "machine", n)
        notes = []
        files, *_ = runner.build_preset_files(r, {"name": "p"}, [{"name": COLD}], {}, st, tmp_path / n.replace(" ", "_"), notes)
        gc = json.loads(files[0].read_text())["machine_start_gcode"].split("\n")
        if on_242():
            assert vt.PURIFIER_COOL in gc and vt.WAIT_CHAMBER in gc, n
        else:
            assert all(l in gc for l in SNAPMAKER_PURIFIER) and gc.count(vt.WAIT_CHAMBER) == 1, n
            assert vt.PURIFIER_COOL not in gc, n                       # the hub's own line: never a second one
        # `all(...)` over an EMPTY list is True, so the first version of this line passed when the sentence was missing.
        # The 0.4 is the one profile that needs no completion; every other must carry exactly the completion sentence.
        completion = [w for w in notes if "start sequence" in w]      # other notes (the mixed-nozzle bridge limit) may exist
        if n == vt.U1_BASE_PROFILE or (not on_242() and n != "Snapmaker U1 (0.4+0.6 nozzle)"):
            assert completion == [], (n, notes)
        else:
            assert len(completion) == 1, (n, notes)
        assert not any("could not find where" in w or "not Snapmaker's full" in w for w in notes), (n, notes)
        seen.append(n)
    assert len(seen) >= 5, seen


@REAL_BUNDLE
def test_abs_chosen_through_the_bundle_runs_warm_and_pla_cools():
    """Turns the coverage claim from prose into a check. `Generic ABS @System` is what the hub offers for a U1;
    `Generic ABS` is the Bambu Lab index's name for it, which the name lookup falls back to.

    Re-measured on 2.5.1: `Generic ABS @System` is still offered, but the choice is no longer the hub's name table:
    Snapmaker's own start G-code picks from `temperature_vitrification` (Generic ABS @System 110 and Snapmaker ABS @U1
    100: warm; Generic PETG @System 70: weak cooling; the PLAs 45: strong cooling). The 0.2-nozzle U1 PETGs are now
    offered under the very names in the table, so the "never offered under a table name" half holds on 2.4.2 only."""
    st = ProfileStore()
    offered = {x["name"] if isinstance(x, dict) else x for x in st.presets_for(
        {"id": "u1", "name": "Snapmaker U1", "family": "moonraker", "brand": "Snapmaker", "model": "U1",
         "shape": "toolchanger"})["filament"]}
    assert "Generic ABS @System" in offered
    if on_242():
        assert not offered & set(vt.FILAMENT_IS_HIGH_TEMPERATURE)
        for name, mode in (("Generic ABS @System", "warm"), ("Generic ABS", "warm"), ("Generic PETG @System", "cool"),
                           ("Generic PLA @System", "cool"), ("Snapmaker PLA @U1", "cool")):
            r = st.resolve("Snapmaker", "filament", name)
            assert vt.plan_chamber([(r.name, r.settings)]).mode == mode, name
    else:
        assert {"Generic PETG @System", "Generic PLA @System", "Snapmaker PLA @U1", "Snapmaker ABS @U1"} <= offered
        for name, mode in (("Generic ABS @System", "warm"), ("Snapmaker ABS @U1", "warm"), ("Generic PETG @System", "cool"),
                           ("Generic PLA @System", "cool"), ("Snapmaker PLA @U1", "cool")):
            assert snapmaker_mode(st.resolve("Snapmaker", "filament", name).settings) == mode, name


@pytest.mark.skipif(not FORK_FILAMENTS.is_dir(), reason="needs the Snapmaker Orca app's own profiles")
def test_every_hot_flag_in_the_table_is_what_snapmakers_own_profile_resolves_to():
    byname = {}
    for f in glob.glob(str(FORK_FILAMENTS / "*.json")):
        j = json.load(open(f))
        if j.get("name"):
            byname[j["name"]] = j

    def resolved(n, seen=()):
        j = byname.get(n)
        if j is None or n in seen:
            return {}
        return {**(resolved(j["inherits"], seen + (n,)) if j.get("inherits") else {}), **j}
    seen = {n: int(r["filament_is_high_temperature"][0]) for n in byname
            if (r := resolved(n)).get("filament_is_high_temperature")}
    assert seen == vt.FILAMENT_IS_HIGH_TEMPERATURE


def test_the_unplaced_warning_says_what_the_printer_actually_does():
    """Read from a Snapmaker U1 (Moonraker configfile): print_end and cancel_print both run SET_PURIFIER_MODE MODE=0, so with
    no mode set in the file the top-cover fans are OFF, not 'whatever mode it was last in'."""
    w = vt.UNPLACED_WARNING
    assert "fans will be off" in w and "last in" not in w


# ------------------------------------------------------------------------------------------ the other nozzle profiles
def u1_profile(name, nozzle, start="PRINT_START TOOL_TEMP=1 BED_TEMP=0"):
    return {"printer_model": "Snapmaker U1", "name": name, "nozzle_diameter": [nozzle] * 4, "retraction_length": ["0.8"] * 4,
            "machine_start_gcode": start, "machine_end_gcode": "PRINT_END", "change_filament_gcode": "",
            "layer_change_gcode": ";AFTER_LAYER_CHANGE", "before_layer_change_gcode": ";B", "machine_pause_gcode": "M601",
            "thumbnails": None}


BASE_U1 = dict(u1_profile(vt.U1_BASE_PROFILE, "0.4", START), machine_end_gcode="END_FULL", change_filament_gcode="CHANGE_TOOL",
               layer_change_gcode="SET_PRINT_STATS_INFO", before_layer_change_gcode="TIMELAPSE", machine_pause_gcode="M600",
               thumbnails="48x48/PNG")


def test_a_non_04_u1_profile_gets_the_real_sequence_and_keeps_its_own_nozzle_numbers():
    p = u1_profile("Snapmaker U1 (0.6 nozzle)", "0.6")
    said = vt.complete_u1_machine(p, BASE_U1)
    for k in vt.U1_SHARED_SEQUENCE_KEYS:
        assert p[k] == BASE_U1[k], k
    assert p["nozzle_diameter"] == ["0.6"] * 4 and p["name"] == "Snapmaker U1 (0.6 nozzle)"
    assert len(said) == 1 and "0.6" in said[0] and "heating the bed or homing" in said[0]


def test_the_04_profile_and_other_printers_are_untouched():
    p = dict(BASE_U1)
    assert vt.complete_u1_machine(p, BASE_U1) == [] and p == BASE_U1
    q = {"printer_model": "Sovol SV08 MAX", "name": "x", "machine_start_gcode": "S"}
    assert vt.complete_u1_machine(q, BASE_U1) == [] and q["machine_start_gcode"] == "S"


def test_an_already_complete_profile_is_not_reported_as_changed():
    p = dict(BASE_U1, name="Snapmaker U1 (0.2 nozzle)", nozzle_diameter=["0.2"] * 4)
    assert vt.complete_u1_machine(p, BASE_U1) == []


def test_without_the_real_sequence_to_copy_the_profile_is_left_and_the_sentence_says_so():
    p = u1_profile("Snapmaker U1 (0.8 nozzle)", "0.8")
    before = dict(p)
    said = vt.complete_u1_machine(p, None)
    assert p == before and len(said) == 1 and "still starts without heating the bed or homing" in said[0]
    assert vt.complete_u1_machine(dict(before), {"machine_start_gcode": "PRINT_START"}) != []


@REAL_BUNDLE
def test_the_bundles_non_04_profiles_really_were_the_unfit_template_and_are_completed():
    """Pins the finding against the real bundle, so it fails if upstream fixes its profiles (then this can go).

    Re-measured on 2.5.1: upstream DID fix the 0.2, 0.6 and 0.8 (each raw preset carries Snapmaker's real U1 start
    G-code), so those are left exactly as shipped and say nothing; the 0.4+0.6 still has no start G-code of its own and
    is the one still completed. The raw preset is read through the store (2.5.1's presets are compiled .opc)."""
    st = ProfileStore()
    idx = st.vendor_index("Snapmaker").lists["machine"]
    raw = lambda n: st._read(st.root / "Snapmaker" / idx[n])
    if on_242():
        unfit, fixed = ["Snapmaker U1 (0.6 nozzle)"], []
    else:
        unfit = ["Snapmaker U1 (0.4+0.6 nozzle)"]
        fixed = ["Snapmaker U1 (0.2 nozzle)", "Snapmaker U1 (0.6 nozzle)", "Snapmaker U1 (0.8 nozzle)"]
    for n in unfit:
        r0 = raw(n)
        assert "inherits" in r0 and "M204 S10000" not in str(r0.get("machine_start_gcode", "")), n
        r = st.resolve("Snapmaker", "machine", n)
        assert "M204 S10000" in r.settings["machine_start_gcode"] and "M190" in r.settings["machine_start_gcode"], n
        assert any("start sequence" in w for w in r.warnings), n
        assert "BED_TEMP" not in r.settings["machine_start_gcode"].split("\n")[0], n
    if on_242():
        assert st.resolve("Snapmaker", "machine", unfit[0]).settings["nozzle_diameter"] == ["0.6"] * 4
    for n in fixed:
        r0, r = raw(n), st.resolve("Snapmaker", "machine", n)
        assert "M204 S10000" in r0["machine_start_gcode"] and "M190" in r0["machine_start_gcode"], n
        assert r.settings["machine_start_gcode"] == r0["machine_start_gcode"], n     # left exactly as shipped
        assert not any("start sequence" in w for w in r.warnings), n
        assert r.settings["nozzle_diameter"] == [n.split("(")[1].split(" ")[0]] * len(r.settings["nozzle_diameter"]), n


@pytest.mark.skipif(not FORK_FILAMENTS.is_dir(), reason="needs the Snapmaker Orca app's own profiles")
def test_snapmakers_own_nozzle_variants_share_the_04s_gcode():
    """The evidence for the whole approach: in Snapmaker's own RAW profile files every sequence key the 0.2, 0.6 and 0.8
    carry equals the 0.4's (ignoring whitespace). Raw files, not the store, so our own completion cannot make it pass."""
    machine_dir = FORK_FILAMENTS.parent / "machine"
    load = lambda n: json.load(open(machine_dir / f"Snapmaker U1 ({n} nozzle).json"))
    base = load("0.4")
    norm = lambda v: "".join(str(v).split())
    seen = 0
    for n in ("0.2", "0.6", "0.8"):
        raw = load(n)
        for k in vt.U1_SHARED_SEQUENCE_KEYS:
            if k in raw:
                assert norm(raw[k]) == norm(base[k]), (n, k)
                seen += 1
    assert seen >= 15, seen


def test_the_04_plus_06_profile_is_flagged_as_inference_in_the_sentence_the_customer_sees():
    """It has no Snapmaker original; the others do. The two claims must not read the same."""
    both = u1_profile("Snapmaker U1 (0.4+0.6 nozzle)", "0.4")
    only06 = u1_profile("Snapmaker U1 (0.6 nozzle)", "0.6")
    a, b = vt.complete_u1_machine(both, BASE_U1)[0], vt.complete_u1_machine(only06, BASE_U1)[0]
    assert "our inference" in a and "not a copy of a vendor-matched one" in a
    assert "inference" not in b


@REAL_BUNDLE
def test_the_real_04_plus_06_profile_carries_the_inference_flag_in_its_warnings():
    r = ProfileStore().resolve("Snapmaker", "machine", "Snapmaker U1 (0.4+0.6 nozzle)")
    assert any("our inference" in w for w in r.warnings), r.warnings


@REAL_BUNDLE
def test_the_completion_sentence_reaches_the_slice_notes_and_the_04_plus_06_one_says_inference(tmp_path):
    """build_preset_files is where the slice result's warnings begin; a sentence that stops at the resolved preset never
    reaches the customer. (The 0.4+0.6 profile cannot be sliced through Orca at all today: upstream's combination fails
    with 'Bridge line width must not exceed nozzle diameter', with or without this change, so this is checked here.)
    MUTATION: drop the `preset.notes` loop in build_preset_files.

    Re-measured on 2.5.1: the 0.6 profile is no longer completed (it ships Snapmaker's real start G-code), so it has no
    sentence to carry; the 0.4+0.6 still is, and its inference sentence still reaches the notes."""
    st = ProfileStore()
    got = {}
    for n in ("Snapmaker U1 (0.6 nozzle)", "Snapmaker U1 (0.4+0.6 nozzle)", "Snapmaker U1 (0.4 nozzle)"):
        notes = []
        runner.build_preset_files(st.resolve("Snapmaker", "machine", n), {"name": "p"}, [{"name": COLD}], {}, st,
                                  tmp_path / n.replace(" ", "_"), notes)
        got[n] = notes
    comp = {n: [w for w in v if "start sequence" in w] for n, v in got.items()}
    assert comp["Snapmaker U1 (0.4 nozzle)"] == [] and got["Snapmaker U1 (0.4 nozzle)"] == []
    if on_242():
        assert len(comp["Snapmaker U1 (0.6 nozzle)"]) == 1 and "inference" not in comp["Snapmaker U1 (0.6 nozzle)"][0]
    else:
        assert comp["Snapmaker U1 (0.6 nozzle)"] == [], got["Snapmaker U1 (0.6 nozzle)"]
    assert len(comp["Snapmaker U1 (0.4+0.6 nozzle)"]) == 1 and "our inference" in comp["Snapmaker U1 (0.4+0.6 nozzle)"][0]
