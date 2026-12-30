"""The H3C path: Bambu Studio slicing, filament sync (tray -> filament -> PrintTool), the mapped start, skip-object.

TWO KINDS OF EVIDENCE, kept apart on purpose:
* REAL: `fixtures/bambu_studio_h3c/` is what Bambu Studio 02.09.01.70's command line actually wrote (see its README),
  and the `real_cli` tests run that command line when it is installed (skipped otherwise).
* FROM BAMBU SOURCE, UNVERIFIED ON DEVICE: every MQTT report below is BUILT from Bambu Studio's parser and mapping code
  (tag v02.09.01.70, commit 56a57d00: DevFilaSystem.cpp, DevMapping.cpp, SelectMachine.cpp). No H3C has been seen.
"""
import asyncio
import json
import shutil
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.drivers import bambu, bambu_3mf, bambu_mapping
from printerpilot_hub.drivers.base import BadArgs
from printerpilot_hub.slicer import bambu_cli, bambu_projects, runner

GOLD = Path(__file__).parent / "fixtures" / "bambu_studio_h3c"

try:
    INSTALL = bambu_cli.find_install()
except bambu_cli.BambuStudioMissing:
    INSTALL = None
real_cli = pytest.mark.skipif(INSTALL is None, reason="Bambu Studio 2.09 is not installed on this machine")


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


def golden_project(dest: Path) -> Path:
    """A .gcode.3mf made of the real members (reduced plate G-code), MD5 recomputed for the reduced plate."""
    g = (GOLD / "plate_1_reduced.gcode").read_bytes()
    import hashlib
    with zipfile.ZipFile(dest, "w") as z:
        for m in ("slice_info.config", "model_settings.config", "plate_1.json"):
            z.writestr(f"Metadata/{m}", (GOLD / m).read_bytes())
        z.writestr("Metadata/plate_1.gcode", g)
        z.writestr("Metadata/plate_1.gcode.md5", hashlib.md5(g).hexdigest().upper())
    return dest


# ---- FROM BAMBU SOURCE, UNVERIFIED ON DEVICE: an H3C report with an AMS 3H (info low nibble 6 = ZMULTI_A) ---------
def h3c_state(trays=None, info="10006"):
    trays = trays if trays is not None else [
        # Bambu reels the printer read by their RFID tag (`tag_uid`), so their colours are evidence.
        {"id": "2", "tray_type": "PLA", "tray_color": "00FF00FF", "tray_info_idx": "GFA00", "tray_sub_brands": "PLA Basic",
         "tag_uid": "A1B2C3D4E5F60702"},
        {"id": "5", "tray_type": "PLA", "tray_color": "FFFFFFFF", "tray_info_idx": "GFA00", "tray_sub_brands": "PLA Basic",
         "tag_uid": "A1B2C3D4E5F60705"},
        {"id": "6", "tray_type": "PETG", "tray_color": "0000FFFF", "tray_info_idx": "GFG00", "tag_uid": "A1B2C3D4E5F60706"},
        {"id": "3"},                                                  # empty
    ]
    return {"_note": "FROM BAMBU SOURCE, UNVERIFIED ON DEVICE", "gcode_state": "IDLE",
            "ams": {"ams": [{"id": "0", "info": info, "tray": trays}], "tray_now": "255"}}


def h3c_driver(state=None):
    d = bambu.BambuDriver({"id": "h3c", "family": "bambu", "brand": "Bambu Lab", "model": "H3C"}, "192.168.50.50",
                          {"serial": "32X00A123456789"})
    d._state = state if state is not None else h3c_state()
    return d


SLICED = [{"id": 1, "type": "PLA", "colour_hex": "#00FF00", "tool": 2, "used_g": 14.6, "used_m": 4.8},
          {"id": 2, "type": "PLA", "colour_hex": "#FFFFFF", "tool": 5, "used_g": 14.5, "used_m": 4.8}]


# ---------------------------------------------------------------- which engine
def test_only_the_printers_the_catalogue_marks_are_sliced_by_bambu_studio():
    eng = bambu_cli.engine_for({"family": "bambu", "model": "H3C"})
    assert eng["engine"] == "bambu_studio" and eng["model_id"] == "N10" and eng["default_plate"] == "Textured PEI Plate"
    assert bambu_cli.engine_for({"family": "bambu", "model": "h3c"})["machine_model"] == "Bambu Lab H3C"
    for other in ({"family": "bambu", "model": "A1"}, {"family": "moonraker", "model": "SV08 Max"}, None, {}):
        assert bambu_cli.engine_for(other) is None


def test_an_old_or_missing_bambu_studio_is_refused_not_tried(tmp_path):
    with pytest.raises(bambu_cli.BambuStudioMissing):
        bambu_cli.find_install(tmp_path / "Nope.app")
    app = tmp_path / "Old.app" / "Contents"
    (app / "MacOS").mkdir(parents=True)
    (app / "MacOS" / "BambuStudio").write_text("#!/bin/sh\n")
    (app / "MacOS" / "BambuStudio").chmod(0o755)
    import plistlib
    (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "02.05.00.66"}))
    with pytest.raises(bambu_cli.BambuStudioMissing) as e:
        bambu_cli.find_install(tmp_path / "Old.app")
    assert "02.05.00.66" in e.value.reason


# ---------------------------------------------------------------- the CLI's own arguments
def test_the_nozzle_map_arguments_follow_the_chosen_tools():
    machine = {"extruder_max_nozzle_count": ["9"],
               "default_nozzle_volume_type": ["Standard"] * 7 + ["TPU285", "Standard"]}
    a = bambu_cli.nozzle_map_args(machine, [2, 7])
    assert a[a.index("--filament-map-mode") + 1] == "Nozzle Manual"
    assert a[a.index("--filament-map") + 1] == "1,1"
    assert a[a.index("--filament-nozzle-map") + 1] == "2,7"
    assert a[a.index("--filament-volume-map") + 1] == "0,4"           # tool 8 is the TPU285 tool
    assert a[a.index("--extruder-nozzle-count") + 1] == "9"
    with pytest.raises(bambu_cli.ProfileError):
        bambu_cli.nozzle_map_args(machine, [9])


def test_an_override_goes_to_the_preset_that_holds_it_and_an_unknown_one_is_refused():
    m, p, f = {"nozzle_diameter": ["0.4"]}, {"wall_loops": "2"}, [{"nozzle_temperature": ["220"]}, {"nozzle_temperature": ["230"]}]
    routes = bambu_cli.route_overrides({"wall_loops": 3, "nozzle_temperature": 215, "brim_type": "no_brim"}, m, p, f)
    assert p["wall_loops"] == "3" and p["brim_type"] == "no_brim"
    assert [x["nozzle_temperature"] for x in f] == [["215"], ["215"]]
    assert routes == {"wall_loops": "process", "nozzle_temperature": "filament", "brim_type": "process"}
    with pytest.raises(bambu_cli.ProfileError):
        bambu_cli.route_overrides({"made_up_setting": 1}, m, p, f)


# ---------------------------------------------------------------- golden: what the real CLI wrote
def test_the_real_slice_info_names_each_filaments_tool_and_the_skippable_objects(tmp_path):
    info = bambu_cli.read_slice_info(golden_project(tmp_path / "x.gcode.3mf"))
    assert info["meta"]["printer_model_id"] == "N10"
    assert info["meta"]["label_object_enabled"] == "true"
    assert [(f["id"], f["type"], f["tool"], f["tray_info_idx"]) for f in info["filaments"]] == \
        [(1, "PLA", 2, "GFA00"), (2, "PLA", 5, "GFA00")]
    assert info["objects"] == [{"id": 47, "name": "combA.stl"}, {"id": 58, "name": "combB.stl"}]


def test_the_model_id_patch_changes_that_one_value_and_nothing_else(tmp_path):
    src = golden_project(tmp_path / "a.gcode.3mf")
    with zipfile.ZipFile(src) as z:
        before = {n: z.read(n) for n in z.namelist()}
    blank = before["Metadata/slice_info.config"].replace(b'value="N10"', b'value=""')
    with zipfile.ZipFile(src, "w") as z:
        for n, d in before.items():
            z.writestr(n, blank if n == "Metadata/slice_info.config" else d)
    assert bambu_cli.patch_model_id(src, "N10") is True
    with zipfile.ZipFile(src) as z:
        after = {n: z.read(n) for n in z.namelist()}
    assert after == before


def test_the_real_plate_heats_the_bed_to_55_and_passes_the_floor(tmp_path):
    from printerpilot_hub import bed_floor
    reading = bed_floor.read_file(golden_project(tmp_path / "x.gcode.3mf"))
    assert reading.print_bed_c == 55 and bed_floor.refusal(reading) is None


def test_skip_object_reads_the_real_projects_ids_and_names(tmp_path):
    objs = bambu_3mf.objects_from_project(golden_project(tmp_path / "x.gcode.3mf"))
    assert [(o.id, o.name) for o in objs] == [(47, "combA.stl"), (58, "combB.stl")]
    assert all(o.bbox for o in objs)        # plate_1.json's ids differ in Bambu's own output; footprints come from G-code
    m = bambu.objects_map(objs, {"s_obj": [58]}, "H3C")
    assert m["skippable"] is True and m["excluded"] == ["58"] and m["bed"] == {"width": 330.0, "height": 320.0}
    assert bambu.skip_objects_payload(["47"]) == {"print": {"sequence_id": "0", "command": "skip_objects", "obj_list": [47]}}


# ---------------------------------------------------------------- trays (FROM BAMBU SOURCE, UNVERIFIED ON DEVICE)
def test_an_ams_3h_tray_is_addressed_ams_id_times_4_plus_slot_and_feeds_the_tool_of_its_slot():
    trays = bambu_mapping.loaded_trays(h3c_state())       # this fixture's rack is ams_id 0, so the number is the slot
    assert [(t["slot"], t["mapping_id"], t["tool"], t["ams_kind"]) for t in trays] == \
        [(2, 2, 2, "AMS 3H"), (5, 5, 5, "AMS 3H"), (6, 6, 6, "AMS 3H")]
    assert trays[0]["filament_id"] == "GFA00" and trays[0]["colour_hex"] == "#00FF00"


def test_other_ams_kinds_follow_bambu_studios_numbering_and_an_unknown_kind_is_not_addressable():
    assert bambu_mapping.flat_index(1, 1, 2) == 6        # AMS: ams_id*4+slot
    assert bambu_mapping.flat_index(4, 128, 0) == 128    # AMS HT
    assert bambu_mapping.flat_index(7, 1, 3) is None     # second rack: never measured, so never guessed
    t = bambu_mapping.loaded_trays(h3c_state(info=None))
    assert all(x["mapping_id"] is None and x["tool"] is None for x in t)


def test_the_status_materials_carry_the_reel_code_and_the_rack_tool():
    st = bambu.parse_status({**h3c_state(), "device": {}}, printer_id="h3c", tool_layout=bambu_models_layout())
    rows = {m["slot"]: m for m in st["materials"]}
    assert rows[2]["tool"] == 2 and rows[2]["filament_id"] == "GFA00" and rows[6]["tool"] == 6


def bambu_models_layout():
    from printerpilot_hub.drivers import bambu_models
    return bambu_models.tool_layout("H3C")


def test_a_complete_matching_choice_maps_and_unused_filaments_stay_unused():
    live = bambu_mapping.loaded_trays(h3c_state())
    out = bambu_mapping.check_and_map(SLICED + [{"id": 3, "type": "PLA", "used_g": 0, "used_m": 0}], {1: 2, 2: 5}, live)
    assert out["ams_mapping"] == [2, 5, -1]
    assert out["ams_mapping2"] == [{"ams_id": 0, "slot_id": 2}, {"ams_id": 0, "slot_id": 5}, {"ams_id": 255, "slot_id": 255}]


@pytest.mark.parametrize("chosen,allow,why", [
    ({1: 2}, False, "has no tray chosen"),                         # incomplete
    ({1: 2, 2: 3}, False, "empty now"),                            # tray 3 is empty
    ({1: 6, 2: 5}, False, "holds PETG"),                           # wrong material: never overridable
    ({1: 6, 2: 5}, True, "holds PETG"),
    ({1: 5, 2: 2}, False, "feeds PrintTool"),                      # tray feeds a different tool from the slice
])
def test_a_wrong_or_missing_choice_is_refused_in_words(chosen, allow, why, monkeypatch):
    if why == "feeds PrintTool":
        # Only while a tray is held to be its tool. The real H3C took filaments from other slots, so the rule is OFF
        # by default and this pins that the switch still refuses when turned back on.
        monkeypatch.setattr(bambu_mapping, "TRAY_IS_TOOL", True)
    with pytest.raises(bambu_mapping.MappingProblem) as e:
        bambu_mapping.check_and_map(SLICED, chosen, bambu_mapping.loaded_trays(h3c_state()), allow_colour_mismatch=allow)
    assert why in e.value.reason


def test_a_colour_only_mismatch_needs_the_customers_explicit_yes():
    sliced = [dict(SLICED[0], colour_hex="#FF0000"), SLICED[1]]
    live = bambu_mapping.loaded_trays(h3c_state())
    with pytest.raises(bambu_mapping.MappingProblem) as e:
        bambu_mapping.check_and_map(sliced, {1: 2, 2: 5}, live)
    assert e.value.extra.get("colour_mismatch") is True
    out = bambu_mapping.check_and_map(sliced, {1: 2, 2: 5}, live, allow_colour_mismatch=True)
    assert out["ams_mapping"] == [2, 5] and "Used anyway" in out["notes"][0]


# ---------------------------------------------------------------- the mapped start
def _sent(d, name="two.gcode.3mf", trays=None, tmp=None):
    d._sent_projects[name] = {"project": "x", "meta": {"trays": trays if trays is not None else {"1": 2, "2": 5}},
                              "filaments": SLICED, "objects": [], "md5": "ABCDEF"}


def test_the_start_is_refused_until_the_trays_are_confirmed():
    d = h3c_driver()
    _sent(d)
    with pytest.raises(BadArgs) as e:
        d.build_message("start", {"file": "two.gcode.3mf"})
    assert "confirmed" in e.value.reason


def test_a_start_of_a_file_the_hub_did_not_slice_is_refused():
    with pytest.raises(BadArgs) as e:
        h3c_driver().build_message("start", {"file": "other.gcode.3mf", "mapping_confirmed": True})
    assert "did not slice" in e.value.reason


def test_a_confirmed_start_carries_both_mappings_and_names_the_trays_on_the_record():
    d = h3c_driver()
    _sent(d)
    kind, payload = d.build_message("start", {"file": "two.gcode.3mf", "mapping_confirmed": True})
    p = payload["print"]
    assert kind == "print" and p["command"] == "project_file" and p["param"] == "Metadata/plate_1.gcode"
    assert p["ams_mapping"] == [2, 5] and p["ams_mapping2"][1] == {"ams_id": 0, "slot_id": 5}
    assert p["use_ams"] is True and p["file"] == "two.gcode.3mf" and p["md5"] == "ABCDEF" and p["bed_type"] == "auto"
    assert d.form_of(payload) == "BAMBU_PROJECT_FILE FILE=two AMS=2,5"


def test_the_apps_existing_colour_picker_answer_is_a_confirmed_tray_choice(monkeypatch):
    d = h3c_driver()
    _sent(d, trays={})
    _k, payload = d.build_message("start", {"file": "two.gcode.3mf", "mapping": [2, 5], "tools": [0, 1]})
    assert payload["print"]["ams_mapping"] == [2, 5]
    monkeypatch.setattr(bambu_mapping, "TRAY_IS_TOOL", True)
    with pytest.raises(BadArgs):
        d.build_message("start", {"file": "two.gcode.3mf", "mapping": [5, 2], "tools": [0, 1]})   # trays feed other tools


def test_a_reel_swapped_since_slicing_stops_the_start():
    st = h3c_state()
    st["ams"]["ams"][0]["tray"][1]["tray_type"] = "PETG"         # slot 5 now holds PETG
    d = h3c_driver(st)
    _sent(d)
    with pytest.raises(BadArgs) as e:
        d.build_message("start", {"file": "two.gcode.3mf", "mapping_confirmed": True})
    assert "PETG" in e.value.reason


def test_the_h3c_offers_start_by_owners_decision_while_no_hub_start_has_run_on_any_bambu():
    """Starting a print on the H3C is essential. START_FIRED_ON_HARDWARE stays the honest False."""
    assert bambu.START_FIRED_ON_HARDWARE is False and "h3c" in bambu.START_ENABLED_MODELS
    assert "start" in h3c_driver().capabilities and "skip_objects" in h3c_driver().capabilities
    assert h3c_driver().start_withheld() is None


def test_files_tools_shows_the_trays_and_the_choice_made_when_slicing():
    d = h3c_driver()
    _sent(d)
    out = asyncio.run(d.file_tools("/cache/two.gcode.3mf"))
    assert out["needs_mapping"] is True and out["mapping_kind"] == "bambu_trays"
    assert [h["head"] for h in out["heads"]] == [2, 5, 6]
    assert [(r["filament"], r["suggested_head"]) for r in out["tools"]] == [(1, 2), (2, 5)]
    row = {h["head"]: h for h in out["tools"][0]["heads"]}
    # `tool_ok` on slot 5 for filament 1: the H3C remaps any slot (bambu_mapping.TRAY_IS_TOOL, measured).
    assert row[2]["type_ok"] and row[2]["tool_ok"] and not row[6]["type_ok"] and row[5]["tool_ok"]


# ---------------------------------------------------------------- the send uses Bambu's own project
def test_the_upload_sends_the_filed_bambu_project_not_the_one_filament_wrapper(tmp_path, monkeypatch):
    proj = golden_project(tmp_path / "two.gcode.3mf")
    bambu_projects.remember(proj, {"trays": {"1": 2, "2": 5}})
    plain = tmp_path / "queued-copy.gcode"
    with zipfile.ZipFile(proj) as z:
        plain.write_bytes(z.read("Metadata/plate_1.gcode"))
    d = h3c_driver()
    sent = {}

    def fake_store(local, name, size, progress):
        sent["bytes"], sent["name"] = Path(local).read_bytes(), name
        return name
    monkeypatch.setattr(d, "_store_sync", fake_store)
    stored = asyncio.run(d._upload_gcode(plain, "Comb.gcode", plain.stat().st_size, None))
    assert stored == "Comb.gcode.3mf" and sent["bytes"] == bambu_projects.find_for(plain)[0].read_bytes()
    assert d._sent_projects[stored]["meta"]["trays"] == {"1": 2, "2": 5}
    kind, payload = d.build_message("start", {"file": stored, "mapping_confirmed": True})
    assert payload["print"]["ams_mapping"] == [2, 5]


def test_the_check_before_upload_uses_the_same_rules(tmp_path):
    proj = golden_project(tmp_path / "two.gcode.3mf")
    bambu_projects.remember(proj, {"trays": {"1": 2, "2": 5}})
    plain = tmp_path / "q.gcode"
    with zipfile.ZipFile(proj) as z:
        plain.write_bytes(z.read("Metadata/plate_1.gcode"))
    d = h3c_driver()
    assert d.check_local_start(plain)["ams_mapping"] == [2, 5]
    with pytest.raises(bambu_mapping.MappingProblem):
        d.check_local_start(plain, trays={"1": 6, "2": 5})
    other = tmp_path / "nothing.gcode"
    other.write_text("G1 X1\n")
    with pytest.raises(bambu_mapping.MappingProblem):
        d.check_local_start(other)


def test_print_objects_reads_the_filed_project_for_the_kept_plain_gcode(tmp_path):
    proj = golden_project(tmp_path / "two.gcode.3mf")
    bambu_projects.remember(proj, {})
    kept = tmp_path / "kept.gcode"
    with zipfile.ZipFile(proj) as z:
        kept.write_bytes(z.read("Metadata/plate_1.gcode"))
    d = h3c_driver({**h3c_state(), "gcode_state": "RUNNING", "subtask_name": "two", "gcode_file": "Metadata/plate_1.gcode"})
    m = asyncio.run(d.print_objects(job_file=kept))
    assert [r["object_name"] for r in m["objects"]] == ["combA.stl", "combB.stl"] and m["skippable"]


# ---------------------------------------------------------------- the service picks the engine
class _FakeInstall:
    profiles_root = Path("/nonexistent")


def test_the_service_matches_presets_colours_and_tools_to_the_chosen_trays(monkeypatch, tmp_path):
    from printerpilot_hub.slicer import service as svc_mod
    store = object()
    monkeypatch.setattr(bambu_cli, "store_for", lambda inst: store)
    monkeypatch.setattr(bambu_cli, "choose_filament",
                        lambda st, m, ftype, tray_info_idx=None, printer_label="": (f"{ftype} {tray_info_idx}", "bambu_preset"))
    svc = svc_mod.SlicerService(bambu_install=_FakeInstall())
    printer = {"id": "h3c", "family": "bambu", "model": "H3C", "name": "H3C"}
    mats = bambu.parse_status(h3c_state(), printer_id="h3c", tool_layout=bambu_models_layout())["materials"]
    body = {"machine": "Bambu Lab H3C 0.4 nozzle", "trays": [2, 5]}
    out = svc._bambu_trays(body, printer, store, bambu_cli.engine_for(printer), mats)
    assert out["tools"] == [2, 5] and out["trays"] == {1: 2, 2: 5} and out["colours"] == ["#00FF00", "#FFFFFF"]
    assert body["filament"] == ["PLA GFA00", "PLA GFA00"]
    with pytest.raises(svc_mod.RequestError):
        svc._bambu_trays({"machine": "x", "trays": [3]}, printer, store, bambu_cli.engine_for(printer), mats)


def test_orca_only_extras_are_refused_for_a_bambu_studio_printer(tmp_path):
    from printerpilot_hub.slicer import service as svc_mod
    model = tmp_path / "m.stl"
    model.write_bytes(b"x")
    svc = svc_mod.SlicerService(bambu_install=_FakeInstall())
    # Colour mixing is NOT one of them (test_h3c_colour_mixing.py); painting and the preview still are.
    for extra in ({"paint": [{}]}, {"orca": "preview"}, {"objects": [{}]}):
        with pytest.raises(svc_mod.RequestError) as e:
            asyncio.run(svc.submit({"model_path": str(model), **extra}, {"id": "h3c", "family": "bambu", "model": "H3C"}))
        assert "Bambu Studio" in e.value.reason, extra


# ---------------------------------------------------------------- REAL: the installed command line
def _presets():
    st = bambu_cli.store_for(INSTALL)
    m = st.resolve("BBL", "machine", "Bambu Lab H3C 0.4 nozzle")
    p = st.resolve("BBL", "process", "0.20mm Standard @BBL H3C")
    return st, m, p


@real_cli
def test_real_includes_are_merged_and_filaments_are_chosen_from_the_reel():
    st, m, _p = _presets()
    assert "machine_start_gcode" in m.settings and len(str(m.settings["machine_start_gcode"])) > 1000
    assert bambu_cli.choose_filament(st, m.name, ftype="PLA", tray_info_idx="GFA00") == ("Bambu PLA Basic @BBL H3C", "bambu_preset")
    assert bambu_cli.choose_filament(st, m.name, ftype="PETG")[1] == "generic"
    with pytest.raises(bambu_cli.FilamentChoiceError):
        bambu_cli.choose_filament(st, m.name, ftype="UNOBTAINIUM")


@real_cli
def test_real_two_colour_slice_honours_the_tools_labels_the_objects_and_patches_the_model(tmp_path):
    st, m, p = _presets()
    f = st.resolve("BBL", "filament", "Bambu PLA Basic @BBL H3C")
    src = tmp_path / "two.3mf"
    shutil.copy(GOLD / "two_objects_input.3mf", src)        # Bambu Studio's own export: combA on filament 1, combB on 2
    r = asyncio.run(bambu_cli.slice(src, m, p, [f, f], {}, workdir=tmp_path / "w", engine=bambu_cli.engine_for(
        {"family": "bambu", "model": "H3C"}), tools=[2, 5], colours=["#00FF00", "#FFFFFF"], install=INSTALL))
    assert r.ok, r.error
    assert [x["tool"] for x in r.filaments] == [2, 5]
    info = bambu_cli.read_slice_info(Path(r.project_path))
    assert info["meta"]["printer_model_id"] == "N10" and r.object_labels["skippable"] is True
    assert bambu_floor_c(r.project_path) >= 50
    assert r.override_effects["curr_bed_type"]["resolved"] == "Textured PEI Plate"
    assert r.override_effects["brim_type"]["resolved"] == "no_brim"


def bambu_floor_c(path):
    from printerpilot_hub import bed_floor
    return bed_floor.read_file(path).print_bed_c


@real_cli
def test_real_a_cold_bed_slice_is_refused_and_deleted(tmp_path):
    st, m, p = _presets()
    f = st.resolve("BBL", "filament", "Bambu PLA Basic @BBL H3C")
    stl = tmp_path / "cube.stl"
    shutil.copy(runner.probe_cube(), stl)
    r = asyncio.run(bambu_cli.slice(stl, m, p, [f], {"textured_plate_temp": 35, "textured_plate_temp_initial_layer": 35},
                                    workdir=tmp_path / "w", engine=bambu_cli.engine_for({"family": "bambu", "model": "H3C"}),
                                    install=INSTALL))
    assert not r.ok and r.error.kind == "bed_too_cold"
    assert not list((tmp_path / "w" / "out").glob("*.gcode*"))


@real_cli
def test_real_one_object_plate_says_label_off_which_is_bambus_rule_not_a_fault(tmp_path):
    st, m, p = _presets()
    f = st.resolve("BBL", "filament", "Bambu PLA Basic @BBL H3C")
    stl = tmp_path / "cube.stl"
    shutil.copy(runner.probe_cube(), stl)
    r = asyncio.run(bambu_cli.slice(stl, m, p, [f], {}, workdir=tmp_path / "w", tools=[4],
                                    engine=bambu_cli.engine_for({"family": "bambu", "model": "H3C"}), install=INSTALL))
    assert r.ok, r.error
    assert r.object_labels["label_object_enabled"] is False and len(r.object_labels["objects"]) == 1
    assert not any("did not label" in w for w in r.warnings)
