"""COLOUR MIXING (slicer/mixing.py): OrcaSlicer 2.5's mixed colours (an ordinary slice on 2.5.1; refused when the hub is set back to 2.4.2).

What is pinned, each against a value measured or derived from the slicer's own source (
FilamentMixer.cpp / ToolOrdering.cpp at v2.5.0-beta):
* the mixed slot's own filament file, and the "not mixed" values every physical file carries;
* the 3MF: the mixed object/part points at the slot, and every per-filament list (and the flush matrix) grows to the new
  count, which is what stops Orca crashing on a project with fewer filaments than are loaded;
* the 10-90% clamp, the gradient rules, the whole-layer ratio snap;
* the colour maths (linear-light average, CIEDE2000 closeness) on known colours;
* the tool-change estimate (Orca's own deficit round-robin) and its plain-English sentence;
* the refusal when the hub is set back to 2.4.2, and the whole slice path with a stand-in Orca.
"""
import json
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.slicer import mixing, runner
from printerpilot_hub.slicer.profiles import ResolvedPreset

from printerpilot_hub import paths
from printerpilot_hub.slicer import orca_choice
from test_slicer_server import BODY, hub, wait_job  # noqa: F401  (hub is the fixture these tests reuse)


# ------------------------------------------------------------------------------------------------ helpers
def preset(name: str, **settings) -> ResolvedPreset:
    return ResolvedPreset(name=name, kind="filament", vendor="T", settings=dict(settings), chain=[name])


MESH = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
        '<object id="2" type="model"><mesh><vertices>'
        '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/><vertex x="0" y="0" z="10"/>'
        '</vertices><triangles><triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/>'
        '<triangle v1="0" v2="3" v3="2"/><triangle v1="1" v2="2" v3="3"/></triangles></mesh></object>'
        '</resources><build><item objectid="2"/></build></model>')

SETTINGS = """<?xml version="1.0" encoding="UTF-8"?>
<config>
  <object id="2">
    <metadata key="name" value="sign"/>
    <metadata key="extruder" value="1"/>
    <part id="1" subtype="normal_part">
      <metadata key="name" value="body"/>
    </part>
    <part id="3" subtype="normal_part">
      <metadata key="name" value="letters"/>
      <metadata key="extruder" value="2"/>
    </part>
  </object>
  <object id="4">
    <metadata key="name" value="base"/>
    <part id="5" subtype="normal_part">
      <metadata key="name" value="base"/>
    </part>
  </object>
  <plate>
    <metadata key="plater_id" value="1"/>
  </plate>
</config>
"""


def project(path: Path, n: int = 2) -> Path:
    cfg = {"filament_colour": ["#000000", "#FFFFFF", "#FF0000"][:n], "filament_settings_id": ["PLA A", "PLA B", "PLA C"][:n],
           "filament_type": ["PLA"] * n, "nozzle_temperature": ["210", "220", "230"][:n],
           "flush_volumes_matrix": [str(0 if i == j else 100 * (i + 1) + 10 * (j + 1)) for i in range(n) for j in range(n)],
           "flush_volumes_vector": [str(140 + i) for i in range(2 * n)],
           "extruder_colour": ["#AAAAAA"] * n, "layer_height": "0.2"}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr("3D/3dmodel.model", MESH)
        z.writestr("Metadata/project_settings.config", json.dumps(cfg))
        z.writestr("Metadata/model_settings.config", SETTINGS)
    return path


def read(path: Path, name: str) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(name).decode()


def mix(components=(1, 2), ratio=(50, 50), **kw) -> mixing.Mix:
    m, _ = mixing.check_request([{"components": list(components), "ratio": list(ratio), **kw}], 4)
    return m[0]


# ------------------------------------------------------------------------------------------------ the request
def test_ratios_are_clamped_to_10_90_with_a_note():
    mixes, notes = mixing.check_request([{"components": [1, 2], "ratio": [95, 5]}], 2)
    assert mixes[0].ratio == [90, 10] and mixes[0].asked_ratio == [95, 5]
    assert notes and "between 10% and 90%" in notes[0] and "95:5" in notes[0] and "90:10" in notes[0]
    three, _ = mixing.check_request([{"components": [1, 2, 3], "ratio": [80, 15, 5]}], 3)
    assert all(10 <= r <= 90 for r in three[0].ratio) and abs(sum(three[0].ratio) - 100) < 1e-6
    assert three[0].ratio[2] == 10
    ok, notes = mixing.check_request([{"components": [1, 2], "ratio": [3, 2]}], 2)      # shares, not percentages
    assert ok[0].ratio == [60, 40] and notes == []


def test_gradient_is_clamped_needs_two_and_switches_fine_layers_on():
    mixes, notes = mixing.check_request([{"components": [1, 2], "gradient": {"from": [95, 5], "to": [10, 90]}}], 2)
    assert mixes[0].gradient == (90, 10) and mixes[0].fine_layers is True
    assert any("fine layers" in n for n in notes) and any("from 90:10 to 10:90" in n for n in notes)
    with pytest.raises(mixing.MixError, match="exactly two"):
        mixing.check_request([{"components": [1, 2, 3], "gradient": {"from": [90, 10], "to": [10, 90]}}], 3)


@pytest.mark.parametrize("raw,match", [
    ([{"components": [1]}], "needs 2 or 3"), ([{"components": [1, 1]}], "same filament twice"),
    ([{"components": [1, 5]}], "names filament 5"), ([{"components": [1, 2], "ratio": [100]}], "one ratio share"),
    ([{"components": [1, 2], "ratio": [100, 0]}], "above zero"),
    ([{"components": [1, 2]}, {"components": [1, 3]}], "Only one mixed colour can cover the whole model"),
    ([{"components": [1, 2], "apply_to": [{"object": 2}]}, {"components": [1, 3], "apply_to": [{"object": 2}]}],
     "two mixed colours")])
def test_a_bad_mix_is_refused_by_name(raw, match):
    with pytest.raises(mixing.MixError, match=match):
        mixing.check_request(raw, 4)


def test_different_materials_are_refused_and_mixing_keys_are_not_overrides():
    m = mix()
    with pytest.raises(mixing.MixError, match="different materials"):
        mixing.check_types([m], ["PLA", "PETG", "PLA", "PLA"])
    mixing.check_types([m], ["PLA", "pla", "PETG", "PETG"])
    with pytest.raises(mixing.MixError, match="set by a mixed colour") as e:
        mixing.refuse_override_keys({"filament_is_mixed": ["1"]})
    assert '"mix"' in e.value.fix


def test_fine_layers_are_whole_plate():
    mixes, notes = mixing.check_request([{"components": [1, 2], "fine_layers": True, "apply_to": [{"object": 2}]},
                                         {"components": [1, 3], "apply_to": [{"object": 4}]}], 3)
    assert all(m.fine_layers for m in mixes) and any("whole plate" in n for n in notes)


# ------------------------------------------------------------------------------------------------ the presets
def test_the_virtual_slot_file_is_a_copy_of_its_first_component_with_the_mix(tmp_path):
    from printerpilot_hub.slicer.profiles import ProfileStore
    a = preset("PLA Red", filament_type=["PLA"], nozzle_temperature=["215"], filament_colour=["#FF0000"])
    b = preset("PLA Blue", filament_type=["PLA"], nozzle_temperature=["225"], filament_colour=["#0000FF"])
    m = mix((2, 1), (60, 40))
    fils = mixing.with_slots([a, b], [m], ["#FF0000", "#0000FF"])
    assert m.slot == 3 and len(fils) == 3 and a.settings.get("filament_is_mixed") is None      # inputs untouched
    machine = {"name": "M", "nozzle_diameter": ["0.4", "0.4"]}
    process = {"name": "P", "layer_height": "0.2"}
    _s, _p, files, _r = runner.build_preset_files(machine, process, fils, {}, ProfileStore(tmp_path / "none"),
                                                  tmp_path / "presets")
    got = [json.loads(f.read_text()) for f in files]
    assert [g["filament_is_mixed"] for g in got] == [["0"], ["0"], ["1"]]
    assert [g["filament_mixed_components"] for g in got] == [[""], [""], ["2,1"]]
    assert [g["filament_mixed_sublayer_ratios"] for g in got] == [[""], [""], ["0.6000,0.4000"]]
    assert got[2]["nozzle_temperature"] == ["225"]                     # the FIRST component's preset (filament 2)
    assert got[2]["filament_colour"] == [mixing.predict(["#0000FF", "#FF0000"], [60, 40])]
    assert "filament_mixed_gradient" not in got[2]                     # only when some slot has a gradient


def test_a_gradient_writes_gradient_values_for_every_slot():
    m, _ = mixing.check_request([{"components": [1, 2], "gradient": {"from": [90, 10], "to": [10, 90]}}], 2)
    vals = mixing.slot_values(m, 2)
    assert [v["filament_mixed_gradient"] for v in vals] == [["0"], ["0"], ["1"]]
    assert [v["filament_mixed_gradient_range"] for v in vals] == [[""], [""], ["0.90,0.10"]]


# ------------------------------------------------------------------------------------------------ the 3MF
def test_the_project_grows_one_filament_per_mix_and_the_object_points_at_it(tmp_path):
    src = project(tmp_path / "p.3mf")
    m, _ = mixing.check_request([{"components": [2, 1], "apply_to": [{"object": 2}]}], 2)
    m[0].slot = 3
    got = mixing.write_project(src, tmp_path / "out.3mf", m, 2, ["nozzle_temperature"])
    cfg = json.loads(read(tmp_path / "out.3mf", mixing.PROJECT))
    assert cfg["filament_colour"] == ["#000000", "#FFFFFF", "#FFFFFF"]      # the new slot copies its FIRST component
    assert cfg["nozzle_temperature"] == ["210", "220", "220"]
    assert cfg["filament_type"] == ["PLA", "PLA", "PLA"]
    assert cfg["extruder_colour"] == ["#AAAAAA"] * 2                         # per-EXTRUDER, not per-filament: unchanged
    # 3 x 3 flush matrix: the new slot flushes like filament 2; nothing flushes into itself
    old = [[0, 120], [210, 0]]
    want = [[0, old[0][1], old[0][1]], [old[1][0], 0, 0], [old[1][0], 0, 0]]
    assert cfg["flush_volumes_matrix"] == [str(x) for row in want for x in row]
    assert cfg["flush_volumes_vector"] == ["140", "141", "142", "143", "142", "143"]
    xml = read(tmp_path / "out.3mf", mixing.SETTINGS)
    sign = xml.split('<object id="2">')[1].split("</object>")[0]
    head = sign.split("<part")[0]
    assert '<metadata key="extruder" value="3"/>' in head and 'value="1"' not in head
    assert '<metadata key="extruder" value="2"/>' in sign.split('<part id="3"')[1]   # the lettering keeps its own
    assert 'key="extruder"' not in xml.split('<object id="4">')[1].split("</object>")[0]
    assert got["kept_parts"] == [{"object": "2", "part": "3"}] and got["filaments"] == 3


def test_whole_model_and_a_single_part(tmp_path):
    src = project(tmp_path / "p.3mf")
    m, _ = mixing.check_request([{"components": [1, 2]}], 2)
    m[0].slot = 3
    mixing.write_project(src, tmp_path / "all.3mf", m, 2, [])
    xml = read(tmp_path / "all.3mf", mixing.SETTINGS)
    assert xml.count('<metadata key="extruder" value="3"/>') == 5 and 'value="2"/>' not in xml.replace('value="2"/>\n', "")
    m, _ = mixing.check_request([{"components": [1, 2], "apply_to": [{"object": 2, "part": 1}]}], 2)
    m[0].slot = 3
    mixing.write_project(src, tmp_path / "part.3mf", m, 2, [])
    xml = read(tmp_path / "part.3mf", mixing.SETTINGS)
    assert xml.count('value="3"/>') == 1 and '<metadata key="extruder" value="3"/>' in xml.split('<part id="1"')[1].split("</part>")[0]


def test_an_unknown_object_or_a_count_mismatch_is_refused(tmp_path):
    src = project(tmp_path / "p.3mf")
    m, _ = mixing.check_request([{"components": [1, 2], "apply_to": [{"object": 9}]}], 2)
    m[0].slot = 3
    with pytest.raises(mixing.MixError, match="no object 9"):
        mixing.write_project(src, tmp_path / "x.3mf", m, 2, [])
    m, _ = mixing.check_request([{"components": [1, 2]}], 3)
    m[0].slot = 4
    with pytest.raises(mixing.MixError, match="holds 2 filaments but the slice loads 3"):
        mixing.write_project(src, tmp_path / "y.3mf", m, 3, [])
    assert not (tmp_path / "x.3mf").exists() and not (tmp_path / "y.3mf").exists()


# ------------------------------------------------------------------------------------------------ colour maths
def test_black_and_white_half_and_half_is_mid_grey_in_linear_light():
    assert mixing.predict(["#000000", "#FFFFFF"], [50, 50]) == "#BCBCBC"     # NOT #808080: light adds linearly
    assert mixing.predict(["#FF0000", "#0000FF"], [50, 50]) == "#BC00BC"
    assert mixing.predict(["#FF0000", "#0000FF"], [75, 25]) == "#E10089"
    assert mixing.predict(["#000000", "#FFFFFF"], [100, 0]) == "#000000"
    assert mixing.predict(["#000000", "nope"], [50, 50]) is None
    # a MID colour separates linear light from a plain sRGB average (which would give #404040)
    assert mixing.predict(["#808080", "#000000"], [50, 50]) == "#5C5C5C"


def test_suggest_finds_the_mix_and_says_how_close():
    out = mixing.suggest("#BCBCBC", [{"slot": 1, "colour": "#000000"}, {"slot": 2, "colour": "#FFFFFF"},
                                     {"slot": 3, "colour": "#FF0000"}])
    best = out["suggestions"][0]
    assert best["components"] == [1, 2] and best["ratio"] == [50, 50] and best["predicted"] == "#BCBCBC"
    assert best["delta_e"] == 0 and best["closeness"]["band"] == "identical"
    assert any(len(s["components"]) == 3 for s in out["suggestions"])      # the best three-filament mix is always shown
    assert "linear light" in out["assumption"]
    # purple from red + blue: the nearest WHOLE-LAYER ratio, which is a simple fraction
    out = mixing.suggest("#BC00BC", [{"slot": 1, "colour": "#FF0000"}, {"slot": 2, "colour": "#0000FF"}])
    assert out["suggestions"][0]["ratio"] == [50, 50] and out["suggestions"][0]["closeness"]["band"] == "identical"
    out = mixing.suggest("#0000FF", [{"slot": 1, "colour": "#FF0000"}, {"slot": 2, "colour": "#0000FF"}])
    assert out["suggestions"][0]["ratio"] == [10, 90]                     # the band stops at 90%, never pure blue
    assert out["suggestions"][0]["delta_e"] > 2


def test_whole_layers_print_the_nearest_simple_fraction():
    assert mixing.printed_ratio([65, 35], fine_layers=True) == [65, 35]
    assert mixing.printed_ratio([65, 35], fine_layers=False) == [66.67, 33.33]    # 2/3, as ToolOrdering snaps it
    p = mixing.preview_colour(["#000000", "#FFFFFF"], [65, 35])
    assert p["printed_ratio"] == [66.67, 33.33] and "note_printed" in p


# ------------------------------------------------------------------------------------------------ the estimate
def test_whole_layer_pattern_matches_orcas_measured_alternation():
    h = mixing.layer_heights(4.45, 0.2, 0.25)                           # the owl sign: 22 layers, first 0.25 mm
    assert len(h) == 22
    # READINESS §5.2: 50/50 alternates every layer; the thicker first layer holds T1 for layers 2-3 once
    assert "".join(map(str, mixing.whole_layer_sequence([50, 50], h))) == "0110101010101010101010"
    assert "".join(map(str, mixing.whole_layer_sequence([66.67, 33.33], h)))[1:10] == "100100100"   # T0,T0,T1
    assert mixing.tool_changes(mix(ratio=(50, 50)), h) == 20
    # 35:65 is snapped to 1/3 before the round-robin (ToolOrdering.cpp), so 99 layers carry exactly 33 of filament 1
    seq = mixing.whole_layer_sequence([35, 65], mixing.layer_heights(19.8, 0.2, 0.2))
    assert len(seq) == 99 and seq.count(0) == 33
    assert mixing.tool_changes(mix(ratio=(50, 50), fine_layers=True), h) == 43       # both tools in every layer


def test_estimate_gives_both_modes_in_plain_english():
    cube = mixing.estimate(mix(), 20.0, 0.2, 0.2, mixing.U1_SECONDS)
    assert cube["layers"] == 100
    assert cube["whole_layers"] == {"tool_changes": 99, "extra_time_s": 2772,
                                    "sentence": "About 99 extra tool changes, roughly 46 more minutes."}
    assert cube["fine_layers"]["tool_changes"] == 199 and cube["fine_layers"]["extra_time_s"] == 6965
    assert cube["fine_layers"]["sentence"] == "About 200 extra tool changes, roughly 1.9 more hours."
    unknown = mixing.estimate(mix(), 20.0, 0.2, 0.2, mixing.seconds_per_change({}, "Sovol SV08 MAX"))
    assert unknown["whole_layers"]["extra_time_s"] is None and "not been measured" in unknown["whole_layers"]["sentence"]
    assert mixing.seconds_per_change({"printer_model": "Snapmaker U1"}) == mixing.U1_SECONDS


def test_actual_reports_what_mixing_added_and_the_estimate_error():
    a = mixing.actual({"tool_changes": 25, "time_s": 1700, "layers": 22}, {"tool_changes": 8, "time_s": 1300},
                      {"tool_changes": 20, "extra_time_s": 560}, [[0], [1], [0, 1]])
    assert a["extra_tool_changes"] == 17 and a["extra_time_s"] == 400
    assert a["estimate_error"] == {"tool_changes": -3, "time_s": -160}
    assert a["layer_pattern"] == "T0 | T1 | T0,T1"
    assert "mixing added 17 tool changes" in " ".join(a["sentences"])


# ------------------------------------------------------------------------------------------------ through the hub
def mix_body(hub, model, **kw):
    return {**BODY, "filament": ["Sov PLA", "Sov PLA"], "model_path": str(model),
            "mix": [{"components": [1, 2], "ratio": [50, 50], "apply_to": [{"object": 2}]}], **kw}


def way_back_to_2_4_2():
    (paths.config_dir() / orca_choice.FLAG_FILE).write_text("")


async def test_mixing_is_refused_when_the_hub_is_set_back_to_2_4_2(hub, tmp_path):
    way_back_to_2_4_2()
    for kw in ({}, {"orca": "preview"}, {"orca": "normal"}):
        r = await hub.post("/v1/slicer/slice", json=mix_body(hub, project(tmp_path / "p.3mf"), **kw), headers=hub.h)
        assert r.status == 409, kw
        j = await r.json()
        assert j["reason"] == orca_choice.MIX_NEEDS_25 and j["fix"] == orca_choice.MIX_NEEDS_25_FIX
        assert hub.svc.jobs == {}
    r = await hub.post("/v1/slicer/slice", json=mix_body(hub, project(tmp_path / "p.3mf"), orca="bogus"), headers=hub.h)
    assert r.status == 422 and hub.svc.jobs == {}


async def test_a_mix_slices_with_the_normal_orca_with_the_slot_and_the_assignment(hub, tmp_path, monkeypatch):
    record = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(record))
    normal_bin = hub.svc.orca_path
    model = project(tmp_path / "p.3mf")
    before = model.read_bytes()
    r = await hub.post("/v1/slicer/slice", json=mix_body(hub, model, mix_compare=True), headers=hub.h)
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "done", (j["progress"], j.get("warnings"))
    job = hub.svc.jobs[j["job_id"]]
    cmd = job.result.command
    assert cmd[0] == normal_bin
    files = cmd[cmd.index("--load-filaments") + 1].split(";")
    assert len(files) == 3
    assert json.loads(Path(files[2]).read_text())["filament_mixed_components"] == ["1,2"]
    sliced = Path(cmd[-1])
    assert sliced != model and '<metadata key="extruder" value="3"/>' in read(sliced, mixing.SETTINGS)
    assert len(json.loads(read(sliced, mixing.PROJECT))["filament_colour"]) == 3
    proc = json.loads(Path(cmd[cmd.index("--load-settings") + 1].split(";")[1]).read_text())
    assert proc[mixing.SUBLAYER_KEY] in ("0", ["0"])
    m = j["mix"]
    assert m["slots"][0]["slot"] == 3 and "predicted_colour" in m["slots"][0]   # the stand-in presets carry no colour
    assert "tool_changes" in m["estimate"] and m["estimate"]["seconds_per_change"] is None   # the SV08 is not measured
    assert m["actual"]["unmixed"] is not None and "extra_tool_changes" in m["actual"]
    # the unmixed comparison slices the customer's own file with the TWO physical filaments
    unmixed = [json.loads(l) for l in record.read_text().splitlines()]
    plain = [a for a in unmixed if a[-1] == str(model)]
    assert plain and len(plain[0][plain[0].index("--load-filaments") + 1].split(";")) == 2
    assert model.read_bytes() == before                                   # the customer's file is only ever read


async def test_mixing_keys_as_overrides_and_compare_are_refused(hub, tmp_path):
    model = project(tmp_path / "p.3mf")
    r = await hub.post("/v1/slicer/slice", json={**mix_body(hub, model), "overrides": {"filament_is_mixed": "1"}},
                       headers=hub.h)
    assert r.status == 422 and '"mix"' in (await r.json())["fix"]
    r = await hub.post("/v1/slicer/compare", json=mix_body(hub, model), headers=hub.h)
    assert r.status == 422 and "cannot be compared" in (await r.json())["reason"]


async def test_suggest_and_estimate_routes(hub):
    r = await hub.post("/v1/slicer/mix/suggest", headers=hub.h, json={
        "target": "#BCBCBC", "filaments": [{"slot": 1, "colour": "#000000"}, {"slot": 2, "colour": "#FFFFFF"}],
        "preview": {"components": [1, 2], "ratio": [50, 50]}})
    assert r.status == 200, await r.text()
    j = await r.json()
    assert j["suggestions"][0]["predicted"] == "#BCBCBC" and j["preview"]["predicted"] == "#BCBCBC"
    r = await hub.post("/v1/slicer/mix/estimate", headers=hub.h, json={
        "mix": [{"components": [1, 2], "ratio": [50, 50]}], "height_mm": 20, "layer_height": 0.2,
        "machine": "Snapmaker U1 (0.4 nozzle)"})
    assert r.status == 200, await r.text()
    j = await r.json()
    assert j["per_mix"][0]["whole_layers"]["tool_changes"] == 99 and j["slicing_available"] is True
    assert "slicing_note" not in j
    way_back_to_2_4_2()
    j = await (await hub.post("/v1/slicer/mix/estimate", headers=hub.h, json={
        "mix": [{"components": [1, 2], "ratio": [50, 50]}], "height_mm": 20, "layer_height": 0.2,
        "machine": "Snapmaker U1 (0.4 nozzle)"})).json()
    assert j["slicing_available"] is False and "2.4.2" in j["slicing_note"]
    for path in ("/v1/slicer/mix/suggest", "/v1/slicer/mix/estimate"):
        assert (await hub.post(path, json={})).status == 401


async def test_the_version_route_says_whether_this_hub_can_mix_and_why_not(hub):
    """The apps offer "Mix a colour" on ``can_mix`` (not on the retired 2.5 preview), and show ``can_mix_reason`` when not."""
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["can_mix"] is True and v["can_mix_reason"] is None and v["can_mix_fix"] is None
    assert v["orca_preview"]["on"] is False                       # mixing no longer rides on the preview
    way_back_to_2_4_2()
    v = await (await hub.get("/v1/slicer/version", headers=hub.h)).json()
    assert v["can_mix"] is False
    assert v["can_mix_reason"] == ("Colour mixing needs OrcaSlicer 2.5, and this hub is set back to OrcaSlicer 2.4.2. "
                                   "Normal slicing is not affected.")
    assert v["can_mix_fix"] == orca_choice.MIX_NEEDS_25_FIX and orca_choice.FLAG_FILE in v["can_mix_fix"]
