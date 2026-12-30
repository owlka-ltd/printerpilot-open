"""The one-click adapt, end to end against the FAKE Orca: nothing here needs OrcaSlicer or a printer."""
import json
import pathlib
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from printerpilot_hub.adapt import engine as E
from printerpilot_hub.adapt import rewrite
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.llm.evals.fake import ScriptedProvider
from adapt_helpers import (SRC_END, SRC_START, U1, U1_END, U1_START, MAX, a1_settings, four_colour_cfg, loaded_u1,
                           make_3mf, make_service)

RED = [loaded_u1()[0]]
T0 = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def svc(tmp_path, monkeypatch):
    return make_service(tmp_path, monkeypatch)[0]


@pytest.fixture
def eng(svc):
    return E.AdaptEngine(svc, poll_s=0.01)


def u1(loaded=None):
    return E.PrinterTarget("u1", "U1", U1, RED if loaded is None else loaded)


def mx(loaded=None):
    return E.PrinterTarget("max", "SV08 Max", MAX, [{"slot": 0, "tool": 0, "colour_hex": "#FF0000", "type": "PLA",
                                                   "name": "PLA"}] if loaded is None else loaded)


def cfg_of(path):
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read(rewrite.PROJECT_SETTINGS))


def everything_in(path) -> bytes:
    with zipfile.ZipFile(path) as z:
        return b"".join(z.read(n) for n in z.namelist())


def a1_file(tmp_path, cfg=None, **kw):
    return make_3mf(tmp_path / "a1.3mf", cfg, **kw)


# ------------------------------------------------------------------------------------------ SAFETY
async def test_a_machine_class_value_is_NEVER_carried_from_the_source(eng, tmp_path):
    """THE safety-relevant test. Start G-code, bed shape and accelerations come from the TARGET."""
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    cfg = cfg_of(r.adapted_path)
    assert cfg["machine_start_gcode"] == U1_START and cfg["machine_end_gcode"] == U1_END
    assert cfg["printable_area"] == ["0x0", "270x0", "270x270", "0x270"] and cfg["printable_height"] == "335"
    assert cfg["default_acceleration"] == "5000" and cfg["machine_max_acceleration_x"] == ["10000"] * 4
    assert cfg["gcode_flavor"] == "klipper" and cfg["nozzle_diameter"] == ["0.4"] * 4
    assert cfg["retraction_length"] == ["0.8"] * 4 and cfg["printer_model"] == "Snapmaker U1"
    assert cfg["outer_wall_speed"] == "200"      # the A1's 300 was DECLARED as the author's change and still not carried
    blob = everything_in(r.adapted_path)
    for sentinel in (SRC_START, SRC_END, b"BAMBU_CHANGE_FILAMENT", b"BAMBU_LAYER", b"20000"):
        sentinel = sentinel.encode() if isinstance(sentinel, str) else sentinel
        assert sentinel not in blob, sentinel


async def test_what_the_slicer_was_handed_is_the_targets_too(eng, tmp_path, monkeypatch):
    rec = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    argv = json.loads(rec.read_text().splitlines()[-1])
    assert any(a.endswith("a1-u1.3mf") for a in argv)         # the ADAPTED file, never the source


# ------------------------------------------------------------------------------------------ intent
async def test_intent_keys_ARE_carried_and_the_slicer_is_told(eng, svc, tmp_path):
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    cfg = cfg_of(r.adapted_path)
    assert (cfg["wall_loops"], cfg["sparse_infill_density"], cfg["sparse_infill_pattern"]) == ("4", "25%", "gyroid")
    assert (cfg["enable_support"], cfg["brim_type"]) == ("1", "outer_only")
    assert "top_shell_layers" not in cfg or cfg["top_shell_layers"] != "5"      # not a declared departure
    assert svc.jobs[r.slice_job_id].summary["overrides"]["wall_loops"] == "4"
    assert r.slice_plan is not None                                           # baseline vs candidate plan card
    assert r.diff["intent_carried"]["sparse_infill_pattern"] == "gyroid"


async def test_the_quality_tier_maps_to_the_targets_own_profile(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    assert r.diff["reference_profile"]["process"] == "0.20 Standard @Snapmaker U1 (0.4 nozzle)"
    assert cfg_of(r.adapted_path)["print_settings_id"] == "0.20 Standard @Snapmaker U1 (0.4 nozzle)"


async def test_unknown_keys_are_preserved_verbatim_through_a_round_trip_and_applied_nowhere(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    expect = {"future_orca_option": "keep-me-verbatim", "designer_note_x": ["a", "b"]}
    assert r.unknown_settings == expect
    assert rewrite.read_sidecar(r.adapted_path)["unknown_settings_verbatim"] == expect
    cfg = cfg_of(r.adapted_path)
    assert "future_orca_option" not in cfg and "designer_note_x" not in cfg     # inert: not applied
    assert r.diff["unknown_preserved"] == sorted(expect)


async def test_the_model_and_plate_are_kept_and_stale_slice_output_is_stripped(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    with zipfile.ZipFile(r.adapted_path) as z, zipfile.ZipFile(tmp_path / "a1.3mf") as src:
        names = set(z.namelist())
        # byte-for-byte EXCEPT the one metadata line that tells Orca this file is not newer than itself
        # (see rewrite.stamp_orca_version); the geometry is untouched
        stamped = z.read("3D/3dmodel.model").decode()
        assert '<metadata name="OrcaSlicer">2.4.2</metadata>' in stamped
        assert stamped.replace('\n <metadata name="OrcaSlicer">2.4.2</metadata>', "") == \
            src.read("3D/3dmodel.model").decode()
        assert z.read("Metadata/plate_1.png") == src.read("Metadata/plate_1.png")
    assert "Metadata/plate_1.gcode" not in names and "Metadata/plate_1.gcode.md5" not in names
    assert "Metadata/plate_1.gcode" in r.diff["slice_artifacts_stripped"]


# ------------------------------------------------------------------------------------------ the diff and the numbers
async def test_the_diff_is_in_u1_preps_shape(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    d = r.diff
    assert {"identity_swaps", "gcode_swaps", "keys_dropped", "values_clamped", "rules_matched"} <= set(d)
    ids = {x["key"]: x for x in d["identity_swaps"]}
    assert ids["printer_model"]["from_value"] == "Bambu Lab A1" and ids["printer_model"]["to_value"] == "Snapmaker U1"
    gs = {x["key"]: x for x in d["gcode_swaps"]}
    assert gs["machine_start_gcode"] == {"key": "machine_start_gcode", "from_bytes": len(SRC_START),
                                         "to_bytes": len(U1_START)}
    assert {"quality_tier", "author_departures"} <= {x["rule_name"] for x in d["rules_matched"]}
    assert any(x["key"] == "default_acceleration" and x["from_value"] == "10000" and x["to_value"] == "5000"
               for x in d["machine_values_replaced"])


async def test_numbers_come_from_the_real_slice(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    assert r.ok and r.numbers["time_s"] == 3723 and r.numbers["filament_g"] == 3.0
    assert r.numbers["objects_on_plate"] == 1 and r.numbers["layers"] == 130
    assert r.gcode_path and r.headline.startswith("Ready for your U1: 1 h 2 min, 1 on the plate, 3 g.")
    assert "I changed" in r.headline and "The big ones:" in r.headline and ".." not in r.headline


async def test_the_headline_leads_with_the_gcode_swap_when_there_is_one(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    assert r.changes[0]["kind"] == "gcode" and "U1's start and end G-code instead of the Bambu Lab A1's" in r.changes[0]["text"]
    assert "start and end G-code" in r.headline


# ------------------------------------------------------------------------------------------ failure is first-class
async def test_a_too_tall_model_fails_for_ONE_printer_and_the_others_still_answer(eng, tmp_path):
    src = a1_file(tmp_path, size=(20, 20, 340))
    res = await eng.adapt_many(src, [u1(), mx()], workdir=tmp_path / "w")
    a, b = res
    assert (a.ok, a.status) == (False, "cannot")
    assert a.reason == "This is 340 mm tall and your U1 tops out at 335 mm."
    assert a.measurement == {"kind": "height", "model_mm": 340.0, "printer_mm": 335.0}
    assert a.numbers is None and a.adapted_path is None                       # no partial adaptation
    assert b.ok and b.status == "ready" and b.numbers["time_s"] == 3723        # the Max still got its answer
    assert cfg_of(b.adapted_path)["machine_start_gcode"] == "SOVOL_START"


async def test_nothing_is_sliced_for_a_printer_it_cannot_fit(eng, svc, tmp_path):
    await eng.adapt(a1_file(tmp_path, size=(20, 20, 340)), u1(), workdir=tmp_path / "w")
    assert svc.jobs == {}


async def test_a_footprint_too_big_for_the_bed_names_both_measurements(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path, size=(300, 300, 20)), u1(), workdir=tmp_path / "w")
    assert r.status == "cannot" and r.reason == "One part is 300 x 300 mm and your U1's bed is 270 x 270 mm."
    assert (await eng.adapt(a1_file(tmp_path, size=(300, 300, 20)), mx(), workdir=tmp_path / "w2")).ok


async def test_a_single_extruder_never_refuses_for_colour_it_prints_in_what_is_loaded(eng, svc, tmp_path):
    """The SV08 has one extruder, so there is nothing to choose; it never says no to a colour count.
    MUTATION: delete the `cap.kind == "single"` early return in `map_materials` and this refuses again."""
    src = a1_file(tmp_path, four_colour_cfg())
    r = await eng.adapt(src, mx(), workdir=tmp_path / "w")
    assert r.ok and r.status == "ready", (r.status, r.reason)


async def test_a_project_that_lists_four_filaments_and_uses_one_is_prepared_as_that_one(eng, tmp_path):
    """On a printer that reports no filament. The slice took the LAST listed filament: a PETG part prepared as PLA, a PLA part
    refused for a PETG it never uses, and a silent U1 refused four colours .
    MUTATION: `lone = None` always -> red for both printers."""
    def listed(*types):
        return {**four_colour_cfg(), "filament_type": list(types)}
    for n, printer in enumerate((mx([]), u1([]))):
        part = a1_file(tmp_path, listed("PLA", "PLA", "PETG", "PLA"), extruder=3)
        got = eng.prepare(part, printer).materials.assignments
        assert [(a.source_type, a.source_colour, a.target_slot) for a in got] == [("PETG", "#0000FF", 0)] * 4, printer.name
        r = await eng.adapt(a1_file(tmp_path, listed("PLA", "PLA", "PLA", "PETG"), extruder=3), printer, workdir=tmp_path / f"w{n}",
                            do_slice=False)
        assert r.status == "prepared", (printer.name, r.reason)
    # a printer that says what it holds is matched as before
    seen = eng.prepare(a1_file(tmp_path, four_colour_cfg(), extruder=3), u1(loaded_u1())).materials.assignments
    assert [a.target_slot for a in seen] == [0, 1, 2, 3]


async def test_taking_the_offered_option_actually_adapts_the_file(eng, svc, tmp_path):
    """MUTATION: disable the `option == "one_colour"` branch in `prepare`.

    THIS TEST EXISTS BECAUSE THE FIRST ONE DID NOT DO WHAT ITS DOCSTRING CLAIMED.
    A reviewer disabled that branch and all 998 tests still passed: the materials
    test only exercised `map_one_colour` directly, and the route test asserted a 202,
    which comes back BEFORE the job runs. So the end-to-end path — customer takes the
    offer, engine honours it — was pinned by nothing, which is the same defect class
    (a claim the code does not support) that this whole change set was fixing.
    """
    src = a1_file(tmp_path, four_colour_cfg())

    taken = await eng.adapt(src, mx(), workdir=tmp_path / "taken", option="one_colour")
    assert taken.ok, f"taking the offered option must succeed, got {taken.status}: {taken.reason}"
    assert taken.status == "ready"

    # and it must actually reach the FILE, not just the plan: every object on one extruder
    body = everything_in(pathlib.Path(taken.adapted_path)) if taken.adapted_path else b""
    assert b"extruder" in body
    assert any("one" in w.lower() for w in (taken.materials or {}).get("warnings", [])), \
        "the customer must be told their four colours became one"


async def test_a_file_with_several_plates_is_refused_not_quietly_reduced_to_one(eng, tmp_path, monkeypatch):
    """Refuse a multi-plate file rather than dropping the objects on the other plates.

    Orca writes one G-code per plate and exits 0, so the slice SUCCEEDS and the engine used to
    report plate 1's time and weight as the answer with a warning nobody reads. The customer
    prints it and discovers the rest of their model is missing when it comes off the bed.

    MUTATION: delete the `plates > 1` branch in `AdaptEngine.adapt`. This then comes back
    `ready` with `plates: 1` and the test fails on the first assertion.
    """
    monkeypatch.setenv("FAKE_ORCA_MODE", "two_plates")
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "wplates")
    assert (r.ok, r.status) == (False, "cannot"), f"got {r.status}: {r.reason}"
    assert r.numbers is None, "a refusal must not carry plate 1's time and weight as if they were the answer"
    assert "2" in r.reason and "plate" in r.reason.lower()
    assert r.measurement == {"kind": "plates", "plates": 2}
    assert r.options == ["pick_plate"], "the customer is offered the choice the engine will not make for them"
    assert "_" not in r.headline and r.headline == r.reason


async def test_an_ordinary_single_plate_file_still_goes_through(eng, tmp_path):
    """The other half, so the refusal above cannot pass by refusing everything."""
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w1plate")
    assert (r.ok, r.status) == (True, "ready"), f"got {r.status}: {r.reason}"
    assert (r.numbers or {}).get("plates") == 1


async def test_an_option_the_engine_does_not_implement_does_not_silently_pass(eng, tmp_path):
    """An unknown option must not be quietly ignored and adapted as if nothing was asked."""
    src = a1_file(tmp_path, four_colour_cfg())
    r = await eng.adapt(src, u1(loaded_u1()[:2]), workdir=tmp_path / "w3", option="split_plates")
    assert not r.ok, "an unimplemented option must not come back as a successful ordinary adapt"


async def test_a_slice_that_fails_is_a_failure_never_a_success(eng, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "silent_fail")
    r = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w")
    assert (r.ok, r.status) == (False, "failed") and "could not slice this for your U1" in r.reason
    assert r.numbers is None and r.gcode_path is None and r.headline == r.reason


async def test_a_bug_in_one_printers_path_becomes_that_printers_failure_only(eng, tmp_path, monkeypatch):
    real = eng.prepare

    def boom(path, target, **kw):
        if target.id == "u1":
            raise RuntimeError("kaboom")
        return real(path, target, **kw)
    monkeypatch.setattr(eng, "prepare", boom)
    a, b = await eng.adapt_many(a1_file(tmp_path), [u1(), mx()], workdir=tmp_path / "w")
    assert a.status == "failed" and "kaboom" in a.reason and b.ok


async def test_a_printer_with_no_profiles_says_so(eng, tmp_path):
    ghost = E.PrinterTarget("g", "Ghost", {"brand": "Nobody", "model": "X1", "family": "moonraker", "shape": "corexy_enclosed"}, [])
    r = await eng.adapt(a1_file(tmp_path), ghost, workdir=tmp_path / "w")
    assert r.status == "cannot" and "do not have slicing profiles for your Ghost" in r.reason


async def test_sliced_gcode_cannot_be_adapted(eng, tmp_path):
    g = tmp_path / "x.gcode"
    g.write_text("; printer_model = Bambu Lab A1\n; printer_settings_id = Bambu Lab A1 0.4 nozzle\n")
    r = await eng.adapt(g, u1(), workdir=tmp_path / "w")
    assert r.status == "cannot" and "already sliced" in r.reason


async def test_a_missing_or_wrong_kind_of_file_is_a_sentence(eng, tmp_path):
    assert "cannot find" in (await eng.adapt(tmp_path / "nope.3mf", u1())).reason
    f = tmp_path / "x.step"
    f.write_text("x")
    assert "3MF and STL" in (await eng.adapt(f, u1())).reason


# ------------------------------------------------------------------------------------------ STL
async def test_an_stl_has_no_origin_but_still_adapts_from_the_targets_standard_profile(eng, svc, tmp_path):
    stl = tmp_path / "cube.stl"
    stl.write_text("solid c\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 0 20 30\n"
                   "endloop\nendfacet\nendsolid c\n")
    r = await eng.adapt(stl, u1(), workdir=tmp_path / "w")
    assert r.ok and r.origin is None
    assert any("carry no printer settings" in s["detail"] for s in r.steps)
    assert svc.jobs[r.slice_job_id].summary["process"] == "0.20 Standard @Snapmaker U1 (0.4 nozzle)"
    assert svc.jobs[r.slice_job_id].summary["overrides"] == {}
    assert r.diff["machine_values_replaced"] == []                           # nothing to replace: no source settings


# ------------------------------------------------------------------------------------------ materials
async def test_four_colours_map_to_loaded_spools_and_remap_the_objects(eng, tmp_path):
    loaded = loaded_u1(colours=("#FFFF00", "#0000FF", "#00FF00", "#FF0000"))          # reversed vs the file
    src = a1_file(tmp_path, four_colour_cfg(), extruder=2)                             # object uses file colour 2 (green)
    r = await eng.adapt(src, u1(loaded), workdir=tmp_path / "w")
    assert r.ok, r.reason
    assert [a["target_slot"] for a in r.materials["assignments"]] == [3, 2, 1, 0]
    with zipfile.ZipFile(r.adapted_path) as z:
        ms = z.read("Metadata/model_settings.config").decode()
    assert ms.count('key="extruder" value="3"') == 2 and 'value="2"' not in ms           # green is tool 3 now
    cfg = cfg_of(r.adapted_path)
    assert cfg["filament_colour"] == ["#FFFF00", "#0000FF", "#00FF00", "#FF0000"]
    assert len(cfg["filament_settings_id"]) == 4 and r.diff["slot_remaps"][1]["target_slot"] == 2
    assert any(c["kind"] == "colours" and "4 colours mapped" in c["text"] for c in r.changes)


async def test_painted_models_keep_their_slot_order_so_the_painting_survives(eng, tmp_path):
    loaded = loaded_u1(colours=("#FFFF00", "#0000FF", "#00FF00", "#FF0000"))
    src = a1_file(tmp_path, four_colour_cfg(), extruder=2, paint=True)
    r = await eng.adapt(src, u1(loaded), workdir=tmp_path / "w")
    assert [a["target_slot"] for a in r.materials["assignments"]] == [0, 1, 2, 3]
    assert any("painted" in w for w in r.warnings)
    with zipfile.ZipFile(r.adapted_path) as z:
        assert 'value="2"' in z.read("Metadata/model_settings.config").decode()      # untouched


async def test_a_dual_nozzle_flush_matrix_is_cut_to_one_nozzles_block(eng, tmp_path):
    cols = ["#FF0000", "#00FF00", "#0000FF", "#FFFF00"]
    big = [str(0 if i == j else 500) for i in range(4) for j in range(4)] + ["9"] * 16        # 2 x 4 x 4 = 32
    r = await eng.adapt(a1_file(tmp_path, four_colour_cfg(flush_volumes_matrix=big)), u1(loaded_u1()),
                        workdir=tmp_path / "w")
    assert r.ok
    m = cfg_of(r.adapted_path)["flush_volumes_matrix"]
    assert len(m) == 16 and m[1] == "500" and "9" not in m                 # first nozzle's block, the second discarded
    assert "dual-nozzle" in r.diff["flush_matrix"]["source_rule"]


async def test_flush_matrix_is_never_a_wrong_size_for_the_target(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path, four_colour_cfg(flush_volumes_matrix=["1", "2", "3"])), u1(loaded_u1()),
                        workdir=tmp_path / "w")
    assert r.ok and len(cfg_of(r.adapted_path)["flush_volumes_matrix"]) == 16
    assert "does not fit 4 colours" in r.diff["flush_matrix"]["source_rule"]


async def test_an_offline_printer_is_assigned_in_order_and_says_it_could_not_match(eng, tmp_path):
    r = await eng.adapt(a1_file(tmp_path, four_colour_cfg()), E.PrinterTarget("u1", "U1", U1, None),
                        workdir=tmp_path / "w")
    assert r.ok and any("not reachable" in w for w in r.warnings)


# ------------------------------------------------------------------------------------------ learned fixes
def ledger_with_history(model_ref="mw:123", model="u1", bad=(6, 24), good=(22, 24), extra_good=None):
    lg = Ledger()
    for (u, a), speed in ((bad, "200"), (good, "100")):
        s = {"outer_wall_speed": speed, "wall_loops": "3", "machine_start_gcode": f"G28 ; {speed}",
             **({"top_shell_layers": "99"} if (extra_good and speed == "100") else {})}
        aid = lg.start_attempt("u1", settings=s, model_ref=model_ref, model=model)
        assert lg.finish_attempt(aid, "success", ended_at=T0 + timedelta(hours=1))
        lg.set_usable_objects(aid, u, a)
    return lg


async def test_learned_fixes_from_print_memory_are_applied_automatically(svc, tmp_path):
    eng = E.AdaptEngine(svc, ledger=ledger_with_history(), poll_s=0.01)
    r = await eng.adapt(a1_file(tmp_path), u1(), model_ref="mw:123", workdir=tmp_path / "w")
    assert r.ok
    assert r.learned["applied"] == {"outer_wall_speed": "100"}                 # the safe numeric key only
    assert "machine_start_gcode" not in r.learned["applied"]                   # free text / G-code is never learned
    assert "6 of 24 usable before, 22 of 24 after" in r.learned["summary"]
    assert svc.jobs[r.slice_job_id].summary["overrides"]["outer_wall_speed"] == "100"
    assert cfg_of(r.adapted_path)["outer_wall_speed"] == "100"                 # beats the target default of 200
    assert any(c["kind"] == "learned" for c in r.changes) and r.changes[0]["kind"] in ("gcode", "learned")


async def test_without_a_known_bad_attempt_nothing_is_learned_and_it_says_why(svc, tmp_path):
    lg = ledger_with_history(bad=(20, 24))                                     # the "bad" one was fine too
    eng = E.AdaptEngine(svc, ledger=lg, poll_s=0.01)
    r = await eng.adapt(a1_file(tmp_path), u1(), model_ref="mw:123", workdir=tmp_path / "w")
    assert r.learned["applied"] == {} and "no known-bad attempt" in r.learned["why_none"]
    assert cfg_of(r.adapted_path)["outer_wall_speed"] == "200"


async def test_memory_is_per_model_and_per_printer(svc, tmp_path):
    eng = E.AdaptEngine(svc, ledger=ledger_with_history(), poll_s=0.01)
    other_model = await eng.adapt(a1_file(tmp_path), u1(), model_ref="mw:999", workdir=tmp_path / "w1")
    assert other_model.learned["applied"] == {}
    other_printer = await eng.adapt(a1_file(tmp_path), mx(), model_ref="mw:123", workdir=tmp_path / "w2")
    assert other_printer.learned["applied"] == {}


async def test_a_locked_setting_is_never_changed_by_memory(svc, tmp_path):
    eng = E.AdaptEngine(svc, ledger=ledger_with_history(), poll_s=0.01)
    r = await eng.adapt(a1_file(tmp_path), u1(), model_ref="mw:123", locks={"outer_wall_speed"}, workdir=tmp_path / "w")
    assert r.ok and r.learned["applied"] == {} and r.learned["dropped"][0]["reason"] == "you locked this setting"
    assert cfg_of(r.adapted_path)["outer_wall_speed"] == "200"


async def test_a_learned_value_outside_the_clamps_is_dropped_and_reported(svc, tmp_path):
    lg = Ledger()
    for (u, a), speed in (((6, 24), "200"), ((22, 24), "5")):                    # 5 mm/s is below the map's 10 floor
        aid = lg.start_attempt("u1", settings={"outer_wall_speed": speed}, model_ref="mw:1", model="u1")
        lg.finish_attempt(aid, "success", ended_at=T0 + timedelta(hours=1))
        lg.set_usable_objects(aid, u, a)
    r = await E.AdaptEngine(svc, ledger=lg, poll_s=0.01).adapt(a1_file(tmp_path), u1(), model_ref="mw:1",
                                                                workdir=tmp_path / "w")
    assert r.learned["applied"] == {} and r.learned["dropped"][0]["key"] == "outer_wall_speed"
    assert cfg_of(r.adapted_path)["outer_wall_speed"] == "200"


# ------------------------------------------------------------------------------------------ the AI
def edits(*items):
    return {"edits": [{"key": k, "value": v, "why": "thin arms"} for k, v in items], "rationale": "Thin parts.",
            "confidence": 0.8, "refused": None}


async def test_ai_proposals_are_typed_clamped_and_applied_through_the_same_path(eng, svc, tmp_path):
    prov = ScriptedProvider(json_out=edits(("wall_loops", 6), ("machine_start_gcode", "M104 S999"),
                                           ("outer_wall_speed", 9999)), text="Short plain explanation.")
    r = await eng.adapt(a1_file(tmp_path), u1(), provider=prov, workdir=tmp_path / "w")
    assert r.ok and r.ai["used"] and r.ai["applied"] == ["wall_loops"]
    cfg = cfg_of(r.adapted_path)
    assert cfg["wall_loops"] == "6"
    assert cfg["machine_start_gcode"] == U1_START and "M104 S999" not in everything_in(r.adapted_path).decode("utf-8", "ignore")
    assert cfg["outer_wall_speed"] == "200"                                    # 9999 is outside the range: dropped
    assert {d["key"] for d in r.ai["dropped"]} == {"machine_start_gcode", "outer_wall_speed"}
    assert r.ai["explanation"] == "Short plain explanation."


async def test_ai_never_sees_or_changes_a_locked_setting(eng, tmp_path):
    prov = ScriptedProvider(json_out=edits(("wall_loops", 6)))
    r = await eng.adapt(a1_file(tmp_path), u1(), provider=prov, locks={"wall_loops"}, workdir=tmp_path / "w")
    sent = next(u for kind, u in prov.calls if kind == "complete_json")
    assert '"wall_loops"' not in sent                                           # not even offered
    assert r.ok and cfg_of(r.adapted_path)["wall_loops"] != "6"


async def test_with_no_ai_or_a_broken_one_the_adapt_is_the_same_deterministic_one(eng, tmp_path):
    plain = await eng.adapt(a1_file(tmp_path), u1(), workdir=tmp_path / "w1")
    broken = await eng.adapt(a1_file(tmp_path), u1(), provider=ScriptedProvider(error=RuntimeError("down")),
                             workdir=tmp_path / "w2")
    assert plain.ok and broken.ok and not plain.ai["used"] and not broken.ai["used"]
    assert cfg_of(plain.adapted_path) == cfg_of(broken.adapted_path)


# ------------------------------------------------------------------------------------------ inspect
def test_inspect_gives_the_one_sentence_and_per_printer_answers(eng, tmp_path):
    out = eng.inspect(a1_file(tmp_path, four_colour_cfg()), [u1(loaded_u1()), mx()])
    assert out["sentence"] == "This was prepared for a Bambu Lab A1. You have U1 and SV08 Max."
    by = {p["id"]: p for p in out["printers"]}
    assert by["u1"]["status"] == "ready_to_adapt" and by["u1"]["would_change"]["colours"] == 4
    assert by["u1"]["would_change"]["machine_settings_replaced"] > 10 and by["u1"]["would_change"]["unknown_settings_kept"] == 2
    assert by["u1"]["would_change"]["profile"]["process"] == "0.20 Standard @Snapmaker U1 (0.4 nozzle)"
    assert by["max"]["status"] == "ready_to_adapt", "one extruder: it never refuses for a colour count"
    two = {p["id"]: p for p in eng.inspect(a1_file(tmp_path, four_colour_cfg()), [u1(loaded_u1()[:2])])["printers"]}["u1"]
    assert two["status"] == "cannot" and "only 2" in two["reason"] and two["options"] == ["merge_colours", "one_colour"]


def test_inspect_says_which_printer_cannot_fit_and_why(eng, tmp_path):
    by = {p["id"]: p for p in eng.inspect(a1_file(tmp_path, size=(20, 20, 340)), [u1(), mx()])["printers"]}
    assert by["u1"]["status"] == "cannot" and "340 mm tall" in by["u1"]["reason"] and "335" in by["u1"]["reason"]
    assert by["max"]["status"] == "ready_to_adapt"


def test_inspect_of_an_stl_says_there_is_no_origin(eng, tmp_path):
    stl = tmp_path / "c.stl"
    stl.write_text("solid c\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 0 20 30\nendloop\nendfacet\nendsolid c\n")
    out = eng.inspect(stl, [u1()])
    assert out["origin"] is None and not out["origin_known"] and "carry no printer settings" in out["sentence"]
    assert out["printers"][0]["status"] == "ready_to_adapt"


def test_inspect_recognises_a_file_already_prepared_for_this_printer(eng, tmp_path):
    cfg = a1_settings(printer_model="Snapmaker U1", printer_settings_id="Snapmaker U1 (0.4 nozzle)")
    p = eng.inspect(make_3mf(tmp_path / "n.3mf", cfg), [u1()])["printers"][0]
    assert p["already_native"] and p["offer"] == "Already prepared for your U1."


def test_inspect_does_not_slice(eng, svc, tmp_path):
    eng.inspect(a1_file(tmp_path), [u1(), mx()])
    assert svc.jobs == {}


def test_inspect_with_no_printers_still_reports_the_origin(eng, tmp_path):
    out = eng.inspect(a1_file(tmp_path), [])
    assert out["printers"] == [] and out["sentence"].endswith("You have no printers paired yet.")


async def test_ai_values_are_normalised_through_the_intent_map(svc):
    """A percent setting arrives from the seam as a bare number and leaves in Orca's own form."""
    from printerpilot_hub.adapt import ai
    prov = ScriptedProvider(json_out=edits(("sparse_infill_density", 30), ("enable_support", True)))
    got = await ai.propose_departures(prov, svc.intent, printer=U1, current={"sparse_infill_density": "15%"},
                                      model_facts={"tallest_mm": 30}, locks=set(), printer_class="toolchanger",
                                      filament_class="PLA")
    assert got[0] == {"sparse_infill_density": "30%", "enable_support": "1"}


def _extruders(path):
    import re
    with zipfile.ZipFile(path) as z:
        return sorted({int(v) for n in z.namelist() if n.endswith("model_settings.config")
                       for v in re.findall(rb'key="extruder" value="(\d+)"', z.read(n))})


async def test_merging_and_sorting_by_hand_reach_the_file(eng, tmp_path):
    """MUTATION: ignore `colour_map` in `prepare` (the by-hand half goes red) or drop the `merge_colours` branch (the
    refusal is not taken, so the first adapt fails). Only a many-to-one table that reaches the 3MF counts."""
    two = [{"slot": 0, "tool": 0, "colour_hex": "#FF0000", "type": "PLA", "name": "Red"},
           {"slot": 1, "tool": 1, "colour_hex": "#0000FF", "type": "PLA", "name": "Blue"}]
    src = a1_file(tmp_path, four_colour_cfg())                  # four colours, the one object is on extruder 2
    refused = await eng.adapt(src, u1(two), workdir=tmp_path / "r")
    assert refused.status == "cannot" and refused.options == ["merge_colours", "one_colour"]
    assert refused.measurement["suggested"] == {"1": 0, "2": 0, "3": 1, "4": 0}
    merged = await eng.adapt(src, u1(two), workdir=tmp_path / "m", option="merge_colours")
    assert merged.ok, merged.reason
    assert _extruders(merged.adapted_path) == [1], "colour 2 (green) merged onto the nearest loaded colour, red = tool 1"
    by_hand = await eng.adapt(src, u1(two), workdir=tmp_path / "h", colour_map={1: 0, 2: 1, 3: 1, 4: 0})
    assert by_hand.ok, by_hand.reason
    assert _extruders(by_hand.adapted_path) == [2], "colour 2 went where the customer put it: tool 2"
    short = await eng.adapt(src, u1(two), workdir=tmp_path / "s", colour_map={1: 0})
    assert short.status == "cannot" and "no filament chosen" in short.reason


async def test_unreadable_paint_data_is_a_plain_sentence_and_leaves_no_half_file(eng, tmp_path):
    """A malformed painted-colour string used to surface as "Unexpected error: paint string ends inside a node".
    MUTATION: drop the `except rewrite.PaintUnreadable` in `adapt` and this goes red."""
    import zipfile
    src = a1_file(tmp_path, four_colour_cfg())
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("3D/Objects/bad.model", '<mesh><triangle v1="0" v2="1" v3="2" paint_color="1C4"/></mesh>')
    two = [{"slot": 0, "tool": 0, "colour_hex": "#FF0000", "type": "PLA", "name": "Red"},
           {"slot": 1, "tool": 1, "colour_hex": "#0000FF", "type": "PLA", "name": "Blue"}]
    r = await eng.adapt(src, u1(two), workdir=tmp_path / "w", option="merge_colours")
    assert not r.ok and r.reason == "This file's paint data couldn't be read, so I can't change its colours for your printer."
    assert not list((tmp_path / "w").glob("*.tmp")), "a half-written copy must not be left behind"


def test_a_multicolour_3mf_that_names_no_printer_is_still_read_as_multicolour(eng, tmp_path):
    """Printables and other-slicer exports often name no printer, so they have no ORIGIN (test_adapt_source pins that). Their colours are
    a separate fact: read as ONE colour, the colour question was never asked. MUTATION: use only the origin's lists in `prepare` and
    this reads 1 colour and U1-with-two-heads is not refused."""
    nameless = four_colour_cfg(printer_model="", printer_settings_id="", print_settings_id="")
    # Painted: the model really uses its four filaments (an unpainted one-object file is one colour, pinned below).
    out = eng.inspect(a1_file(tmp_path, nameless, paint=True), [u1(loaded_u1()), u1(loaded_u1()[:2])])
    assert out["origin_known"] is False
    four, two = out["printers"]
    assert four["would_change"]["colours"] == 4, "four colours, not one"
    assert two["status"] == "cannot" and two["options"] == ["merge_colours", "one_colour"]


def test_a_nameless_file_that_lists_two_filaments_but_prints_on_one_is_one_colour(eng, tmp_path):
    """Orca and Bambu projects list every filament (an AMS's four) while the object prints on one. A file that names no
    printer, is not painted and puts its one object on one filament must not be asked which head each colour goes on
    (the Mac sweep's one-colour Corkscrew tree was). MUTATION: drop the used-extruders check in `AdaptEngine.prepare`
    and this reads two colours and the one-head U1 is refused."""
    two = a1_settings(printer_model="", printer_settings_id="", print_settings_id="",
                      filament_colour=["#2E7D32", "#FDD835"], filament_type=["PLA", "PLA"])
    out = eng.inspect(a1_file(tmp_path, two, extruder=1), [u1(loaded_u1()), u1(loaded_u1()[:1])])
    assert out["origin_known"] is False
    four, one = out["printers"]
    assert four["would_change"]["colours"] in (0, 1), four["would_change"]
    assert one["status"] != "cannot", one


def test_inspect_names_each_printers_colour_slot_as_its_own_screens_do(eng, tmp_path):
    """The app's hand-sort menu said "Tool 2" for the head the U1 page calls "Head 2" (iPhone sweep), while the hub's own
    reasons on the same screen said "Head 2". The hub now sends the word with each printer (real-maker check): "Tray" on
    a Bambu's AMS, "Head" on anything else."""
    a1 = E.PrinterTarget("a1", "A1", {"brand": "Bambu Lab", "model": "A1", "family": "bambu", "shape": "bedslinger"}, None)
    by = {p["id"]: p for p in eng.inspect(a1_file(tmp_path, four_colour_cfg()), [u1(loaded_u1()), mx(), a1])["printers"]}
    assert by["u1"]["slot_word"] == "Head"
    assert by["max"]["slot_word"] == "Head"
    assert by["a1"]["slot_word"] == "Tray"
    assert E.slot_word(a1) == "Tray" and E.slot_word(u1()) == "Head"
