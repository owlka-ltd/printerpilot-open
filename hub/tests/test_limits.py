"""What each printer will accept, checked when a file is SLICED (limits.py).

THE RULES THESE TESTS PIN:
  * a value the destination cannot take is REFUSED at slice time with a plain sentence and a fix, and the fix can
    be taken in one answer (`limits: "fix"` / the adapt option `use_nearest_legal`);
  * the refusal NEVER stands alone: every issue carries a non-empty `fix`, and offers his other printer that would
    take the value as it is;
  * a limit nobody recorded is UNKNOWN and is not checked: there are no invented defaults, and the report says
    what it could not check;
  * an `owner` observation can only WARN, never stop a slice; only a `machine` or `spec` limit can stop one;
  * the finished file is checked too, because that is what the printer is actually told.

Each docstring names the MUTATION that must turn its test red. Clear `__pycache__` and run ONE mutation at a time.
A build-starved run also exits non-zero, so look for the failure LINE, not the exit code.
"""
import copy
import json

import pytest

from printerpilot_hub import limits
from printerpilot_hub.adapt import engine as E
from printerpilot_hub.gcode_scan import Scan
from printerpilot_hub.slicer.service import RequestError
from adapt_helpers import MAX, U1, a1_settings, loaded_u1, make_3mf, make_service
from slicer_helpers import make_cube

SV08 = {"id": "sv08", "name": "Sovol SV08 Max", "brand": "Sovol", "model": "SV08 Max", "family": "moonraker"}
U1P = {"id": "u1", "name": "Snapmaker U1", "brand": "Snapmaker", "model": "U1", "family": "moonraker"}
A1 = {"id": "a1", "name": "Bambu A1", "brand": "Bambu Lab", "model": "A1", "family": "bambu"}
OWNED = [SV08, U1P, A1]


def check(settings, printer, **kw):
    return limits.check_settings(settings, printer, owned=kw.pop("owned", OWNED), **kw)


def one(rep, rule):
    got = [i for i in rep.issues if i.rule == rule]
    assert len(got) == 1, [i.sentence for i in rep.issues]
    return got[0]


# ---- the table -------------------------------------------------------------------------------------------------
def test_the_shipped_table_is_valid_and_every_number_has_a_source():
    """MUTATION: delete a `source` from printer_limits.json -- `load_table` raises and this goes red."""
    assert limits.validate(json.loads(limits.TABLE_PATH.read_text())) == []


def test_a_number_without_a_source_is_refused():
    doc = copy.deepcopy(limits.table())
    doc["models"]["snapmaker/u1"]["bed_temp_max_c"]["source"] = ""
    assert any("no source" in e for e in limits.validate(doc))
    doc = copy.deepcopy(limits.table())
    doc["models"]["snapmaker/u1"]["bed_temp_max_c"]["basis"] = "i guessed"
    assert any("basis" in e for e in limits.validate(doc))


def test_the_three_printers_are_found_by_their_paired_entries_and_a_neighbour_is_not():
    """`Bambu Lab A1 mini` must not be read as the A1. MUTATION: match on the bare model `a1` -- red."""
    assert limits.model_for(SV08)["name"] == "Sovol SV08 Max"
    assert limits.model_for(U1P)["name"] == "Snapmaker U1"
    assert limits.model_for(A1)["name"] == "Bambu A1"
    assert limits.model_for({"brand": "Bambu Lab", "model": "A1 mini", "family": "bambu"}) is None
    assert limits.model_for({"brand": "Anycubic", "model": "A1", "family": "x"}) is None
    assert limits.model_for(None, "Snapmaker U1")["name"] == "Snapmaker U1"          # named by the profile instead


# ---- bed temperature --------------------------------------------------------------------------------------------
def test_a_bed_hotter_than_the_printer_reaches_is_refused_with_the_fix_and_the_printer_that_takes_it():
    """The measured difference: bed ceiling 110 on the SV08 Max, 100 on the U1 and the A1.

    MUTATION: change `v > max_bed` to `v > max_bed + 20` in `check_settings` -- red."""
    s = {"curr_bed_type": "Engineering Plate", "eng_plate_temp": ["110"], "eng_plate_temp_initial_layer": ["110"]}
    rep = check(s, U1P)
    first = [i for i in rep.issues if i.key == "eng_plate_temp"][0]
    assert first.severity == "stop" and first.value == 110.0
    assert first.sentence == ("The bed temperature for the engineering plate is 110 °C and your Snapmaker U1 cannot "
                              "heat its bed above 100 °C.")
    assert "Lower it to 100 °C" in first.fix and "Sovol SV08 Max" in first.fix
    assert first.elsewhere == ["Sovol SV08 Max"]
    assert first.set_to == {"eng_plate_temp": ["100"]}                      # a list stays a list, as a string
    assert {i.key for i in rep.issues} == {"eng_plate_temp", "eng_plate_temp_initial_layer"}
    assert check(s, SV08).issues == []                                    # the SV08 takes 110 as it is


def test_a_bed_exactly_at_the_limit_is_fine():
    """MUTATION: `>` to `>=` -- red."""
    assert check({"curr_bed_type": "Engineering Plate", "eng_plate_temp": ["100"]}, U1P).issues == []


def test_only_the_plate_in_use_is_checked():
    """An engineering plate left at 110 in a file that prints on the textured plate is not a problem.

    MUTATION: check every plate's keys -- red."""
    s = {"curr_bed_type": "Textured PEI Plate", "eng_plate_temp": ["110"], "textured_plate_temp": ["60"]}
    assert check(s, U1P).issues == []


def test_the_machines_default_plate_is_used_when_the_file_names_none():
    """The U1 profile carries `default_bed_type: Textured PEI Plate` and no process preset sets `curr_bed_type`
    (measured: 0 of 38 U1 processes, 0 of 29 A1, 0 of 3 SV08), so without this fallback the bed check would almost
    never run on the one printer whose profile states the plate.

    MUTATION: drop `or settings.get("default_bed_type")` -- red."""
    s = {"default_bed_type": "Textured PEI Plate", "textured_plate_temp": ["105"]}
    assert one(check(s, U1P), "bed_temp").set_to == {"textured_plate_temp": ["100"]}
    assert check({**s, "curr_bed_type": "Cool Plate", "cool_plate_temp": ["60"]}, U1P).issues == []   # the file wins


def test_an_unnamed_plate_is_said_not_guessed():
    rep = check({"eng_plate_temp": ["110"]}, U1P)
    assert rep.issues == [] and any("which build plate" in u for u in rep.unchecked)


# ---- nozzle -------------------------------------------------------------------------------------------------------
def test_a_nozzle_hotter_than_the_printer_reaches_is_refused():
    s = {"nozzle_temperature": ["310"], "nozzle_temperature_initial_layer": ["315"]}
    rep = check(s, A1)
    assert {i.key for i in rep.issues} == {"nozzle_temperature", "nozzle_temperature_initial_layer"}
    assert all(i.severity == "stop" for i in rep.issues)
    first = [i for i in rep.issues if i.key == "nozzle_temperature"][0]
    assert first.set_to == {"nozzle_temperature": ["300"]} and "Sovol SV08 Max" in first.fix
    assert check({"nozzle_temperature": ["310"]}, SV08).issues == []         # the SV08 reaches 310


def test_a_two_extruder_list_only_changes_the_entry_that_is_too_hot():
    rep = check({"nozzle_temperature": ["250", "320"]}, U1P)
    assert one(rep, "nozzle_temp").set_to == {"nozzle_temperature": ["250", "300"]}


# ---- chamber ------------------------------------------------------------------------------------------------------
def test_a_chamber_temperature_on_a_printer_without_a_chamber_heater_is_a_warning_that_offers_a_way_out():
    """Warns, never stops: Klipper ignores an unknown M141 and prints on. MUTATION: make it STOP -- red."""
    s = {"chamber_temperature": ["45"]}
    for p in (U1P, A1):
        i = one(check(s, p), "chamber")
        assert i.severity == "look" and i.set_to == {"chamber_temperature": ["0"]}
        assert "no chamber heater" in i.sentence and "Sovol SV08 Max" in i.fix
    assert check(s, SV08).issues == []
    assert check({"chamber_temperature": ["0"]}, U1P).issues == []


# ---- Z offset: the case the user named ---------------------------------------------------------------------------------
@pytest.mark.parametrize("printer", [SV08, U1P])
def test_a_negative_z_offset_warns_on_the_printers_that_have_been_seen_to_stop_and_offers_the_bambu(printer):
    """THE case. -1 mm: Bambu accepts it, the others warn, and the warning names the printer that takes it.

    MUTATION: change `ok_neg is False` to `ok_neg is True` in the z branch -- the warning vanishes, red."""
    i = one(check({"z_offset": "-1"}, printer), "z_offset")
    assert i.severity == "look"                                   # the printer's own limit allows -1: not a stop
    assert "1 mm below the bed" in i.sentence and "Bambu printers accept that" in i.sentence
    assert i.set_to == {"z_offset": "0"} and "Bambu A1" in i.fix and i.elsewhere == ["Bambu A1"]


def test_a_negative_z_offset_is_fine_on_the_bambu_and_a_positive_one_everywhere():
    assert check({"z_offset": "-1"}, A1).issues == []
    for p in OWNED:
        assert check({"z_offset": "0.1"}, p).issues == []
        assert check({"z_offset": "0"}, p).issues == []


@pytest.mark.parametrize("printer,z,floor", [(U1P, "-7", "-6"), (SV08, "-11", "-10")])
def test_a_z_offset_below_what_the_machine_reports_is_a_stop_with_a_safe_fix(printer, z, floor):
    """The machine's own configuration is the evidence (stepper_z.position_min): STOP, fix to 0.

    MUTATION: delete the `z < floor` branch -- these degrade to a warning and go red."""
    i = one(check({"z_offset": z}, printer), "z_offset")
    assert i.severity == "stop" and f"cannot move lower than {floor} mm" in i.sentence
    assert i.set_to == {"z_offset": "0"} and "Bambu A1" in i.fix


def test_a_z_offset_exactly_at_the_floor_is_only_the_warning():
    assert one(check({"z_offset": "-6"}, U1P), "z_offset").severity == "look"


def test_an_unlisted_printer_is_not_judged_on_z():
    rep = check({"z_offset": "-3"}, {"id": "q", "name": "Qidi Plus4", "brand": "Qidi", "model": "Plus4",
                                     "family": "moonraker"})
    assert rep.issues == [] and any("do not know how low your Qidi Plus4 can go" in u for u in rep.unchecked)


# ---- layer height, from the destination's own profile -------------------------------------------------------------
def test_a_layer_height_the_destination_profile_forbids_is_a_stop_with_the_nearest_value():
    """The profile (not the table) is the source: A1 max 0.28, SV08 max 0.32.

    MUTATION: swap the `hi` and `lo` reads -- red."""
    a1 = {"min_layer_height": ["0.08"], "max_layer_height": ["0.28"], "printer_model": "Bambu Lab A1"}
    i = one(check({"layer_height": "0.32"}, A1, machine=a1), "layer_height")
    assert i.severity == "stop" and i.set_to == {"layer_height": "0.28"} and "no more than 0.28 mm" in i.sentence
    j = one(check({"initial_layer_print_height": "0.04"}, A1, machine=a1), "layer_height")
    assert j.set_to == {"initial_layer_print_height": "0.08"} and "no less than 0.08 mm" in j.sentence
    assert check({"layer_height": "0.28"}, A1, machine=a1).issues == []


def test_layer_height_is_checked_even_for_a_printer_not_in_the_table():
    odd = {"id": "q", "name": "Qidi Plus4", "brand": "Qidi", "model": "Plus4", "family": "moonraker"}
    rep = check({"layer_height": "0.5"}, odd, machine={"max_layer_height": ["0.3"]})
    assert one(rep, "layer_height").set_to == {"layer_height": "0.3"}


# ---- shape, honesty, no dead ends ---------------------------------------------------------------------------------
def test_every_issue_has_a_fix_and_a_plain_sentence():
    """Standing rule: never 'computer says no'. A messy setting set that trips every rule.

    MUTATION: blank the `fix` of the chamber issue -- red."""
    s = {"curr_bed_type": "Engineering Plate", "eng_plate_temp": ["110"], "nozzle_temperature": ["320"],
         "chamber_temperature": ["50"], "z_offset": "-7", "layer_height": "0.5"}
    rep = check(s, U1P, machine={"max_layer_height": ["0.28"]})
    assert {i.rule for i in rep.issues} == {"bed_temp", "nozzle_temp", "chamber", "z_offset", "layer_height"}
    for i in rep.issues:
        assert i.fix.strip() and i.sentence.strip()
        assert i.severity in ("stop", "look")
        assert "None" not in i.sentence + i.fix and "{" not in i.sentence + i.fix


def test_unreadable_values_are_skipped_not_fatal():
    rep = check({"curr_bed_type": "Engineering Plate", "eng_plate_temp": ["abc", None, "90"],
                 "nozzle_temperature": "hot", "z_offset": "n/a"}, U1P)
    assert rep.issues == []


def test_fixes_merge_into_one_overrides_dict():
    rep = check({"curr_bed_type": "Engineering Plate", "eng_plate_temp": ["110"], "z_offset": "-7"}, U1P)
    assert rep.fixes() == {"eng_plate_temp": ["100"], "z_offset": "0"}


def test_a_printer_that_is_fine_gets_an_empty_report():
    rep = check({"curr_bed_type": "Textured PEI Plate", "textured_plate_temp": ["60"], "nozzle_temperature": ["215"],
                 "z_offset": "0", "layer_height": "0.2"}, U1P)
    assert rep.issues == [] and rep.headline() == ""


# ---- the finished file ---------------------------------------------------------------------------------------------
def test_the_finished_file_is_checked_against_the_hard_limits():
    """What the printer is told, not what the settings said. MUTATION: drop the `moves_trustworthy` guard and the
    untrustworthy case goes red; drop the `mz < floor` branch and the first goes red."""
    scan = Scan(min_z=-7.0, bed_target_c=105.0, nozzle_target_c=250.0)
    got = limits.check_gcode(scan, U1P, owned=OWNED)
    assert {i.rule for i in got} == {"gcode_z", "gcode_bed"} and all(i.severity == "stop" for i in got)
    assert all(i.fix for i in got)
    assert limits.check_gcode(Scan(min_z=-7.0, moves_trustworthy=False), U1P, owned=OWNED) == []
    assert limits.check_gcode(Scan(min_z=-1.0, bed_target_c=100.0), U1P, owned=OWNED) == []
    assert limits.check_gcode(Scan(min_z=-30.0), {"brand": "Qidi", "model": "Plus4", "family": "x"}) == []


# ---- through the slicer -------------------------------------------------------------------------------------------
@pytest.fixture
def svc(tmp_path, monkeypatch):
    return make_service(tmp_path, monkeypatch)[0]


BODY = {"vendor": "Snapmaker", "machine": "Snapmaker U1 (0.4 nozzle)",
        "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "filament": "Snapmaker PLA @U1"}


def u1_owned():
    return [U1, MAX, A1]


async def settle(svc, job):
    import asyncio
    for _ in range(400):
        if job.state not in ("queued", "running"):
            return job
        await asyncio.sleep(0.02)
    raise AssertionError(job.state)


async def test_the_slicer_refuses_a_value_the_destination_cannot_take_and_says_how_to_fix_it(svc, tmp_path):
    """MUTATION: remove the `raise RequestError(... limit_issues=...)` in `SlicerService.submit` -- the slice goes
    ahead with a 330 °C nozzle on a 300 °C printer and this goes red."""
    model = make_cube(tmp_path / "c.stl")
    body = {**BODY, "model_path": str(model), "overrides": {"nozzle_temperature": ["330"]}}
    with pytest.raises(RequestError) as e:
        await svc.submit(body, U1, owned=u1_owned())
    assert e.value.status == 422
    assert "330 °C" in e.value.reason and "300 °C" in e.value.reason
    assert "Lower it to 300 °C" in e.value.fix
    assert e.value.extra["options"] == ["use_nearest_legal"]
    assert e.value.extra["limit_issues"][0]["set_to"] == {"nozzle_temperature": ["300"]}


async def test_saying_yes_to_the_fix_slices_with_the_legal_value_and_records_what_changed(svc, tmp_path):
    """MUTATION: ignore `limits: "fix"` (always raise) -- red. Or apply the fix but forget `fixes.append` -- the
    `limit_fixes` assertion goes red."""
    model = make_cube(tmp_path / "c.stl")
    body = {**BODY, "model_path": str(model), "overrides": {"nozzle_temperature": ["330"]}, "limits": "fix"}
    job = await settle(svc, await svc.submit(body, U1, owned=u1_owned()))
    assert job.state == "done", job.message
    assert job.summary["overrides"]["nozzle_temperature"] == ["300"]
    assert job.limit_fixes[0]["key"] == "nozzle_temperature" and job.limit_fixes[0]["was"] == 330.0
    assert "limit_fixes" in job.to_dict()


async def test_a_wrong_limits_value_is_refused_plainly(svc, tmp_path):
    model = make_cube(tmp_path / "c.stl")
    with pytest.raises(RequestError) as e:
        await svc.submit({**BODY, "model_path": str(model), "limits": "ignore"}, U1)
    assert e.value.status == 422 and e.value.fix


async def test_a_warning_does_not_stop_the_slice_but_reaches_the_job(svc, tmp_path):
    """A chamber temperature on the U1 is ignored by the printer, not fatal: the slice goes ahead, and the job says
    so. MUTATION: raise on `look` issues too -- red."""
    model = make_cube(tmp_path / "c.stl")
    body = {**BODY, "model_path": str(model), "overrides": {"chamber_temperature": ["45"]}}
    job = await settle(svc, await svc.submit(body, U1, owned=u1_owned()))
    assert job.state == "done"
    assert job.limit_issues and job.limit_issues[0]["rule"] == "chamber"
    assert any("no chamber heater" in w for w in job.warnings)


async def test_nothing_is_said_when_nothing_is_wrong(svc, tmp_path):
    model = make_cube(tmp_path / "c.stl")
    job = await settle(svc, await svc.submit({**BODY, "model_path": str(model)}, U1, owned=u1_owned()))
    assert job.state == "done" and job.limit_issues == [] and "limit_issues" not in job.to_dict()


async def test_with_no_printer_named_the_machine_profile_names_the_destination(svc, tmp_path):
    """No `printer`: the profile's own `printer_model` says where this is going. MUTATION: pass `None` for the
    profile model in `check_settings` -- the refusal disappears and this goes red."""
    model = make_cube(tmp_path / "c.stl")
    body = {**BODY, "model_path": str(model), "overrides": {"nozzle_temperature": ["330"]}}
    with pytest.raises(RequestError) as e:
        await svc.submit(body, None)
    assert "300 °C" in e.value.reason


async def test_the_finished_file_that_breaks_a_limit_is_reported_on_the_job(svc, tmp_path, monkeypatch):
    """The settings were fine; the G-code was not (a move to Z -7 on a printer whose floor is -6).

    MUTATION: delete the `check_gcode` block in `SlicerService._run` -- red."""
    gc = tmp_path / "bad.gcode"
    gc.write_text("; HEADER_BLOCK_START\n; total layer number: 1\n; max_z_height: 0.2\nM190 S105\nG90\n"
                  "G1 X10 Y10 Z-7\nG1 X20 Y20 Z0.2 E1\n; filament used [mm] = 100.0\n; total filament used [g] = 1.0\n"
                  "; estimated printing time (normal mode) = 1m 0s\n")
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(gc))
    model = make_cube(tmp_path / "c.stl")
    job = await settle(svc, await svc.submit({**BODY, "model_path": str(model)}, U1, owned=u1_owned()))
    assert job.state == "done"
    rules = {i["rule"] for i in job.limit_issues}
    assert {"gcode_z", "gcode_bed"} <= rules
    assert any("Slice it again" in w for w in job.warnings)


def make_petg_too_hot(tmp_path, temp="320"):
    f = tmp_path / "profiles" / "Snapmaker" / "filament" / "Snapmaker PETG @U1.json"
    d = json.loads(f.read_text())
    d["nozzle_temperature"] = [temp]
    f.write_text(json.dumps(d))


async def test_with_several_filaments_a_fix_never_rewrites_the_others(svc, tmp_path):
    """A filament override applies to EVERY filament in the slice (runner.build_preset_files), so curing one
    filament's 320 °C by an override would also set the 215 °C PLA beside it to 300 °C. No fix is offered then, the
    sentence says which filament to change, and saying yes to the fix does not pretend.

    MUTATION: delete the `len(fils) > 1 ...` block in `SlicerService._check_limits` -- the fix is offered and this
    goes red. The last assertion also pins the `again.stops` path (a fix that does not clear the problem is
    reported honestly): replace `if again.stops:` with `if False:` and it goes red."""
    make_petg_too_hot(tmp_path)
    model = make_cube(tmp_path / "c.stl")
    body = {**BODY, "model_path": str(model), "filament": ["Snapmaker PLA @U1", "Snapmaker PETG @U1"]}
    with pytest.raises(RequestError) as e:
        await svc.submit(body, U1, owned=u1_owned())
    assert "320 °C" in e.value.reason and "Snapmaker PETG @U1" in e.value.fix
    assert "every filament" in e.value.fix
    assert e.value.extra["options"] == []                        # nothing to say yes to
    assert e.value.extra["limit_issues"][0]["set_to"] == {}
    with pytest.raises(RequestError) as e2:                      # saying yes anyway: honest, and nothing is rewritten
        await svc.submit({**body, "limits": "fix"}, U1, owned=u1_owned())
    assert "320 °C" in e2.value.reason and not e2.value.extra.get("options")


async def test_one_filament_with_the_same_problem_is_still_fixable(svc, tmp_path):
    """The multi-filament rule must not take the fix away from the ordinary case."""
    make_petg_too_hot(tmp_path)
    model = make_cube(tmp_path / "c.stl")
    body = {**BODY, "model_path": str(model), "filament": "Snapmaker PETG @U1", "limits": "fix"}
    job = await settle(svc, await svc.submit(body, U1, owned=u1_owned()))
    assert job.state == "done" and job.limit_fixes[0]["now"] == {"nozzle_temperature": ["300"]}


def test_a_scalar_setting_gets_a_scalar_fix_and_a_list_gets_a_list():
    """Orca stores z_offset as a scalar string and temperatures as lists; an override of the wrong shape is
    silently not applied. MUTATION: return `vals` instead of `vals[0]` for a scalar in `_shaped` -- red."""
    assert limits._shaped("-7", [0.0]) == "0"
    assert limits._shaped(["110"], [100.0]) == ["100"]
    assert limits._shaped(["110", "x"], [100.0, None]) == ["100", "x"]


async def test_the_engine_offers_exactly_what_the_hub_offered(tmp_path, monkeypatch):
    """A refusal that comes back with no options must not have the button painted on by the engine.

    MUTATION: put `options=["use_nearest_legal"]` back in the engine's refusal -- red."""
    svc = make_service(tmp_path, monkeypatch)[0]

    async def refuse(*a, **k):
        raise RequestError(422, "The nozzle temperature is 320 °C and your U1 cannot heat its nozzle above 300 °C.",
                           "Change it on that filament.", limit_issues=[{"rule": "nozzle_temp", "set_to": {}}],
                           options=[])
    monkeypatch.setattr(svc, "submit", refuse)
    eng = E.AdaptEngine(svc, poll_s=0.01, owned=lambda: [U1])
    r = await eng.adapt(make_3mf(tmp_path / "a1.3mf"), E.PrinterTarget("u1", "U1", U1, [loaded_u1()[0]]),
                        workdir=tmp_path / "w")
    assert r.status == "cannot" and r.options == [] and "Change it on that filament." in r.headline


# ---- through the adapt flow ---------------------------------------------------------------------------------------
def a1_with_thick_layers(tmp_path):
    cfg = a1_settings(layer_height="0.4", different_settings_to_system=["layer_height;outer_wall_speed", "", ""])
    return make_3mf(tmp_path / "a1.3mf", cfg)


def cap_layer_height(tmp_path, hi="0.28"):
    p = tmp_path / "profiles" / "Snapmaker" / "machine" / "Snapmaker U1 (0.4 nozzle).json"
    d = json.loads(p.read_text())
    d["min_layer_height"], d["max_layer_height"] = ["0.08"] * 4, [hi] * 4
    p.write_text(json.dumps(d))


async def test_adapt_refuses_with_an_option_and_the_option_finishes_the_job(tmp_path, monkeypatch):
    """The whole customer path: a 0.4 mm layer from a source file the U1's profile caps at 0.28. First answer: a
    plain refusal that OFFERS `use_nearest_legal`. Second: the same call with that option comes back ready, with
    the layer height brought into range.

    MUTATION: drop `options=["use_nearest_legal"]` from the refusal in `_adapt` -- the first assertion goes red.
    Drop the `body["limits"] = "fix"` line -- the second goes red (it is refused again)."""
    svc = make_service(tmp_path, monkeypatch)[0]
    cap_layer_height(tmp_path)
    eng = E.AdaptEngine(svc, poll_s=0.01, owned=lambda: [U1, MAX, A1])
    target = E.PrinterTarget("u1", "U1", U1, [loaded_u1()[0]])
    src = a1_with_thick_layers(tmp_path)

    r = await eng.adapt(src, target, workdir=tmp_path / "w1")
    assert r.status == "cannot" and r.options == ["use_nearest_legal"]
    assert r.measurement["kind"] == "limits" and r.measurement["issues"][0]["rule"] == "layer_height"
    assert "0.4 mm" in r.headline and "0.28 mm" in r.headline

    r2 = await eng.adapt(src, target, workdir=tmp_path / "w2", option="use_nearest_legal")
    assert r2.status == "ready", r2.reason
    assert r2.adapted_path
    # THE FIX IS SAID, NOT JUST MADE. MUTATION: delete the `limit_fixes` loop in `_adapt` -- the customer is never told
    # which value changed, and this goes red.
    assert any(w.startswith("I changed layer_height from") for w in r2.warnings), r2.warnings


async def test_adapt_refuses_a_finished_file_that_breaks_a_limit_and_says_how_to_slice_it_again(tmp_path, monkeypatch):
    """The settings were fine and the FINISHED file is not: a move to Z -7 on a printer whose floor is -6. There is
    nothing to patch on a finished file, so the way forward is in the sentence.

    MUTATION: set `broken = []` in `_adapt` -- the file comes back `ready` and this goes red."""
    svc = make_service(tmp_path, monkeypatch)[0]
    gc = tmp_path / "bad.gcode"
    gc.write_text("; HEADER_BLOCK_START\n; total layer number: 1\n; max_z_height: 0.2\nG90\nG1 X10 Y10 Z-7\n"
                  "G1 X20 Y20 Z0.2 E1\n; filament used [mm] = 100.0\n; total filament used [g] = 1.0\n"
                  "; estimated printing time (normal mode) = 1m 0s\n")
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(gc))
    eng = E.AdaptEngine(svc, poll_s=0.01, owned=lambda: [U1, MAX, A1])
    target = E.PrinterTarget("u1", "U1", U1, [loaded_u1()[0]])
    r = await eng.adapt(make_3mf(tmp_path / "a1.3mf"), target, workdir=tmp_path / "w")
    assert r.status == "cannot" and r.measurement["kind"] == "limits"
    assert "cannot go lower than -6 mm" in r.headline and "Slice it again" in r.headline


async def test_an_option_list_keeps_both_offers(tmp_path, monkeypatch):
    """A file can be refused for two reasons; taking one offer must not drop the other. A 4-colour file for the
    U1 with only two heads loaded is refused for colours; sent back with BOTH options it must be honoured, not refused again.

    MUTATION: compare `option == "one_colour"` in `prepare` instead of `"one_colour" in _options(option)` -- the
    joined option is not recognised, the file is refused again, and this goes red."""
    from adapt_helpers import four_colour_cfg, loaded_u1
    svc = make_service(tmp_path, monkeypatch)[0]
    eng = E.AdaptEngine(svc, poll_s=0.01, owned=lambda: [U1, MAX, A1])
    # (The one-extruder SV08 no longer refuses for a colour count, so it cannot carry this test.)
    target = E.PrinterTarget("u1", "U1", U1, loaded_u1()[:2])
    src = make_3mf(tmp_path / "four.3mf", four_colour_cfg())
    assert (await eng.adapt(src, target, workdir=tmp_path / "a")).options == ["merge_colours", "one_colour"]
    both = await eng.adapt(src, target, workdir=tmp_path / "b", option="one_colour,use_nearest_legal")
    assert both.status == "ready", both.reason
    assert E._options("one_colour,use_nearest_legal") == {"one_colour", "use_nearest_legal"}
    assert E._options(None) == set() and E._options("") == set()


# ---- over HTTP ----------------------------------------------------------------------------------------------------
@pytest.fixture
async def hub(tmp_path, monkeypatch):
    import time
    from aiohttp.test_utils import TestClient, TestServer
    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.camera import CameraHub
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.executor import Executor
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.recorder import RecordingStore
    from printerpilot_hub.server import Context, build_app
    svc = make_service(tmp_path, monkeypatch)[0]
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec)
    mgr.entries["u1"] = {**U1P, "host": "x", "shape": "toolchanger"}
    mgr.entries["sv08"] = {**SV08, "host": "y"}
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time(), slicer=svc)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.tmp = tmp_path
    yield c
    await svc.close()
    await ctx.cameras.close()
    await c.close()
    rec.close()


async def test_the_slice_route_answers_422_with_the_issue_the_fix_and_his_other_printer(hub):
    """The route hands the paired printers to the check, so the refusal can name the SV08 as the one that takes a
    110 °C bed. MUTATION: drop `owned=` from `slicer_slice` -- the SV08 is missing from the fix and this goes red."""
    model = make_cube(hub.tmp / "c.stl")
    body = {**BODY, "model_path": str(model), "printer": "u1",
            "overrides": {"curr_bed_type": "Engineering Plate", "eng_plate_temp": ["110"]}}
    r = await hub.post("/v1/slicer/slice", json=body, headers=hub.h)
    j = await r.json()
    assert r.status == 422, j
    assert "110 °C" in j["reason"] and "100 °C" in j["reason"]
    assert "Sovol SV08 Max" in j["fix"]
    assert j["options"] == ["use_nearest_legal"] and j["limit_issues"][0]["elsewhere"] == ["Sovol SV08 Max"]


async def test_the_adapt_route_accepts_the_new_option_alone_and_joined_and_refuses_a_typo(hub):
    """MUTATION: remove `use_nearest_legal` from ADAPT_OPTIONS -- the first goes red; make the parser compare the
    whole string to the set -- the joined one goes red."""
    src = a1_with_thick_layers(hub.tmp)
    base = {"path": str(src), "printer": "u1", "ai": False}
    for opt, status in (("use_nearest_legal", 202), ("one_colour,use_nearest_legal", 202), ("use_nearest", 422),
                        ("one_colour,", 202), ("nonsense,use_nearest_legal", 422)):
        r = await hub.post("/v1/adapt/apply", json={**base, "option": opt}, headers=hub.h)
        assert r.status == status, (opt, await r.text())
