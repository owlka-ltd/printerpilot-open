"""Orca's calibration prints from the hub (slicer/calibration.py, GET /v1/slicer/calibrations,
POST /v1/slicer/calibrations/{test}).

The unit tests pin the planning, the mesh cut and the checks on the finished file without Orca. The REAL tests at the
end drive the installed OrcaSlicer 2.4.2 on its own bundled calibration models and read the stepping back out of the
G-code it wrote; they skip where there is no Orca. Nothing here contacts a printer."""
import asyncio
import os
import re
import zipfile
from collections import Counter
from pathlib import Path

import pytest

from printerpilot_hub.slicer import calibration as C
from printerpilot_hub.slicer import object_settings as O
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor
from printerpilot_hub.slicer.schema import load_schema
from printerpilot_hub.slicer.service import SlicerService, bundled_schema_path

from test_slicer_server import BODY, hub, wait_job  # noqa: F401  (hub is a fixture)

U1_SETTINGS = {"nozzle_diameter": ["0.4"] * 4, "printable_height": "270.05", "gcode_flavor": "klipper",
               "printable_area": ["0.5x1", "270.5x1", "270.5x271", "0.5x271"], "layer_height": "0.2",
               "initial_layer_print_height": "0.25", "filament_flow_ratio": ["0.98"],
               "filament_max_volumetric_speed": ["14"], "filament_type": ["PLA"], "outer_wall_speed": "200",
               "max_layer_height": ["0.32"] * 4}


def target(**kw) -> C.Target:
    vendor = kw.pop("vendor", "Snapmaker")
    return C.Target({**U1_SETTINGS, **kw}, vendor=vendor)


def plan(test: str, t: C.Target | None = None, **params) -> C.Plan:
    t = t or target()
    T = C.TESTS[test]
    return T.plan(t, T.check_params(t, params))


# ------------------------------------------------------------------------------------------ meshes
def box(x0, y0, z0, x1, y1, z1, offset=0, inward=False):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    if inward:
        f = [(a, c, b) for a, b, c in f]
    return v, [(a + offset, b + offset, c + offset) for a, b, c in f]


def tube():
    """A 20 x 20 x 10 block with a 10 x 10 square hole straight through it, as one closed, consistently wound mesh."""
    v, t = [], []
    outer = [(0, 0), (20, 0), (20, 20), (0, 20)]
    inner = [(5, 5), (15, 5), (15, 15), (5, 15)]
    for x, y in outer + inner:
        v.append((x, y, 0.0))
    for x, y in outer + inner:
        v.append((x, y, 10.0))
    B, T = 0, 8                                         # bottom ring starts at 0, top ring at 8
    for i in range(4):
        j = (i + 1) % 4
        o, oj, n, nj = i, j, 4 + i, 4 + j
        t += [(B + o, B + oj, T + oj), (B + o, T + oj, T + o)]          # outer wall, facing out
        t += [(B + n, T + nj, B + nj), (B + n, T + n, T + nj)]          # inner wall, facing into the hole
        t += [(B + o, B + n, B + nj), (B + o, B + nj, B + oj)]          # bottom ring, facing down
        t += [(T + o, T + oj, T + nj), (T + o, T + nj, T + n)]          # top ring, facing up
    return v, t


def closed(t) -> bool:
    e = Counter()
    for a, b, c in t:
        for x, y in ((a, b), (b, c), (c, a)):
            e[(x, y)] += 1
    return all(n == 1 and e.get((y, x)) == 1 for (x, y), n in e.items())


def volume(v, t) -> float:
    s = 0.0
    for a, b, c in t:
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = v[a], v[b], v[c]
        s += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
    return s / 6.0


def test_the_fixtures_are_closed_solids():
    assert closed(box(0, 0, 0, 1, 1, 1)[1]) and volume(*box(0, 0, 0, 2, 3, 4)) == pytest.approx(24)
    assert closed(tube()[1]) and volume(*tube()) == pytest.approx(3000)


@pytest.mark.parametrize("z,keep,want", [(4.0, "below", 1600.0), (4.0, "above", 2400.0), (7.25, "below", 2900.0)])
def test_a_cut_is_closed_flat_and_exactly_the_volume_asked_for(z, keep, want):
    v, t = C.cut_mesh(*box(0, 0, 0, 20, 20, 10), z, keep)
    assert closed(t) and volume(v, t) == pytest.approx(want)
    assert {round(p[2], 6) for p in v} <= {0.0, 10.0, z}


def test_a_hole_in_the_cut_stays_a_hole():
    """Orca's VFA vase is hollow: a cap that filled the hole (or covered it twice) would print a solid lid."""
    v, t = C.cut_mesh(*tube(), 6.0, "below")
    assert closed(t) and volume(v, t) == pytest.approx(300 * 6)
    v, t = C.cut_mesh(*tube(), 6.0, "above")
    assert closed(t) and volume(v, t) == pytest.approx(300 * 4)


def test_two_separate_outlines_are_each_closed():
    a = box(0, 0, 0, 5, 5, 10)
    b = box(10, 0, 0, 15, 5, 10, offset=8)
    v, t = C.cut_mesh(a[0] + b[0], a[1] + b[1], 3.0, "below")
    assert closed(t) and volume(v, t) == pytest.approx(2 * 75)


def test_a_tower_is_cut_at_both_ends_stood_on_the_bed_and_centred():
    p = C.Plan("x", "m", "tower", cut=(2.0, 7.0), scale=(1.5, 1.5, 1.5))
    v, t = C.shape_tower(*box(-10, -10, 100, 10, 10, 110), p, (135, 140))
    lo, hi = C.bounds(v)
    assert closed(t) and lo[2] == pytest.approx(0) and hi[2] == pytest.approx(7.5)
    assert ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2) == (pytest.approx(135), pytest.approx(140))
    assert volume(v, t) == pytest.approx(20 * 20 * 5 * 1.5 ** 3)


def test_the_stl_written_is_what_was_cut(tmp_path):
    from printerpilot_hub.preview3mf import read_stl_triangles
    v, t = C.cut_mesh(*box(0, 0, 0, 20, 20, 10), 4.0, "below")
    C.write_stl(tmp_path / "c.stl", v, t)
    tris = read_stl_triangles(tmp_path / "c.stl")
    assert len(tris.xyz) == 9 * len(t) and max(tris.xyz[2::3]) == pytest.approx(4.0)


# ------------------------------------------------------------------------------------------ planning
def test_the_temperature_tower_is_the_labelled_blocks_one_command_each_at_the_first_layer_of_each():
    p = plan("temperature_tower", start=230, end=190)
    # Orca's model counts 500 C down in 10 mm blocks; the GUI keeps the blocks from (500-start)/5 to (500-end)/5.
    assert p.cut == (pytest.approx(540.0001), pytest.approx(629.9999)) and p.height_mm == 90
    assert [(b.first_layer_z, b.gcode) for b in p.bands] == [(round(10 * k + 0.2, 6), f"M104 S{230 - 5 * k}")
                                                             for k in range(9)]
    assert p.overrides["nozzle_temperature"] == 230 and p.layer_height == 0.2 and p.first_layer == 0.2
    assert p.object_overrides["brim_type"] == "no_brim"             # No brim unless asked for


def test_a_bigger_nozzle_scales_the_tower_and_its_blocks_as_orca_does():
    p = plan("temperature_tower", target(nozzle_diameter=["0.6"]), start=230, end=220)
    assert p.scale == (1.5, 1.5, 1.5) and p.height_mm == 45 and p.layer_height == 0.3
    assert [b.first_layer_z for b in p.bands] == [0.3, 15.3, 30.3]


@pytest.mark.parametrize("params,words", [
    ({"start": 190, "end": 190}, "at least 5"), ({"start": 232, "end": 190}, "multiple of 5"),
    ({"start": 500, "end": 155}, "taller than this printer"), ({"start": 230, "end": 150}, "between"),
    ({"start": "hot"}, "must be a number"), ({"colour": 1}, "no setting called colour")])
def test_impossible_temperature_towers_are_refused_in_a_sentence(params, words):
    with pytest.raises(C.CalibrationError) as e:
        plan("temperature_tower", **params)
    assert words in e.value.reason


def test_the_default_temperatures_follow_the_filament_like_orcas_dialog():
    ps = {p.key: p.default for p in C.TESTS["temperature_tower"].params(target(filament_type=["PETG"]))}
    assert (ps["start"], ps["end"]) == (250, 230)
    ps = {p.key: p.default for p in C.TESTS["temperature_tower"].params(target())}
    assert (ps["start"], ps["end"], ps["brim"]) == (230, 190, False)


def test_the_pressure_advance_tower_steps_every_millimetre_in_the_printers_own_command():
    p = plan("pressure_advance_tower", start=0.0, end=0.1, step=0.002)
    assert p.cut == (None, 51.0)
    firsts = [(b.first_layer_z, b.gcode) for b in p.bands]
    assert firsts[:3] == [(0.25, "SET_PRESSURE_ADVANCE ADVANCE=0"), (1.05, "SET_PRESSURE_ADVANCE ADVANCE=0.002"),
                          (2.05, "SET_PRESSURE_ADVANCE ADVANCE=0.004")]
    # Orca's own value for a layer is start + step x floor(the layer's top): the bands are whole millimetres.
    assert all(b.value == pytest.approx(0.002 * k) for k, b in enumerate(p.bands))
    assert p.overrides["enable_pressure_advance"] == 0 and p.overrides["adaptive_pressure_advance"] == 0
    assert C.pressure_advance_gcode(target(gcode_flavor="marlin2"), 0.04) == "M900 K0.04"
    assert C.pressure_advance_gcode(target(gcode_flavor="reprapfirmware"), 0.04) == "M572 D0 S0.04"


def test_bambu_printers_are_not_offered_a_pressure_advance_tower_and_are_told_why():
    t = target(printer_model="Bambu Lab A1", vendor="BBL")
    why = C.TESTS["pressure_advance_tower"].available(t)
    assert why and "flow dynamics" in why
    d = C.TESTS["pressure_advance_tower"].describe(t, Path("/nowhere"))
    assert d["available"] is False and d["why_not"] == why


def test_the_speed_tests_change_the_wall_speed_by_height_range_at_orcas_rate():
    p = plan("max_volumetric_speed", start=5, end=20, step=0.5)
    mm3 = C.flow_mm3_per_mm(0.7, 0.32) * 0.98
    assert p.band_setting == "outer_wall_speed" and p.layer_height == 0.32 and p.height_mm == 32
    for b in p.bands:
        assert b.set_to == round((5 + b.to_mm * 0.5) / mm3) or b.from_mm < b.to_mm - 0.33
    assert p.overrides["spiral_mode"] == 0 and C.NOT_A_VASE in p.notes
    v = plan("vfa", start=40, end=200, step=10)
    assert v.height_mm == 85 and [b.value for b in v.bands] == [40 + 10 * k for k in range(17)]


@pytest.mark.parametrize("name,linear,cur,want", [("flowrate_m5", False, 0.98, 0.95), ("flowrate_20", False, 1, 1.2),
                                                   ("flowrate_0.01", True, 0.98, 0.99 / 0.98),
                                                   ("flowrate_m0.035", True, 1.0, 0.965), ("cube", False, 1, None)])
def test_each_flow_square_gets_the_ratio_its_name_says(name, linear, cur, want):
    got = C.flow_ratio_for(name, linear, cur)
    assert got == (None if want is None else pytest.approx(want))


def test_every_setting_a_test_writes_is_one_orca_knows_where_it_writes_it():
    """A misspelt key would make the runner refuse the slice, or worse be ignored by Orca; pin them against Orca's own
    lists (the schema for presets, PrintConfig's object/region split for one object and for a height range)."""
    schema = load_schema(bundled_schema_path())
    obj_keys, range_keys = O.object_and_region_keys()
    for tid, T in C.TESTS.items():
        t = target()
        p = T.plan(t, T.check_params(t, {"brim": True} if "brim" in {x.key for x in T.params(t)} else {}))
        for k in p.overrides:
            assert k in schema.keys and (schema.keys[k].scope or k in U1_SETTINGS), (tid, k)
        for k, v in p.object_overrides.items():
            assert k in obj_keys, (tid, k)
            d = schema.keys[k]
            if d.type == "coEnum":
                assert v in d.enum_values, (tid, k, v)
        if p.band_setting:
            assert p.band_setting in range_keys
        if p.flow:
            assert "print_flow_ratio" in obj_keys


def test_the_catalogue_names_every_test_its_parameters_and_what_is_not_offered(tmp_path):
    for rel in {T.model for T in C.TESTS.values()}:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"x")
    cat = C.catalogue(target(), tmp_path)
    ids = [t["id"] for t in cat["tests"]]
    assert ids == ["temperature_tower", "flow_pass1", "flow_pass2", "flow_yolo", "flow_yolo_fine",
                   "pressure_advance_tower", "max_volumetric_speed", "vfa"]
    assert all(t["available"] and t["what_it_tells_you"] and t["how_to_read"] for t in cat["tests"])
    assert {x["id"] for x in cat["not_offered"]} == {"pressure_advance_line", "pressure_advance_pattern",
                                                      "retraction_tower", "input_shaping", "cornering"}
    temp = cat["tests"][0]["params"]
    assert temp[0] == {"key": "start", "label": "Hottest (bottom block)", "unit": "°C", "kind": "integer",
                       "default": 230, "min": 160, "max": 500, "step": 5, "multiple_of": 5}
    (tmp_path / "vfa" / "vfa.drc").unlink()
    gone = [t for t in C.catalogue(target(), tmp_path)["tests"] if t["id"] == "vfa"][0]
    assert not gone["available"] and "Install or update OrcaSlicer" in gone["why_not"]


# ------------------------------------------------------------------------------------------ files
def test_the_per_layer_gcode_file_is_orcas_own_format():
    xml = C.custom_gcode_xml([C.Band(0, 10, 230, "M104 S230", 0.2), C.Band(10, 20, 225, "M104 S225", 10.2)])
    assert '<layer top_z="10.2" type="4" extruder="1" color="" extra="M104 S225" gcode="M104 S225"/>' in xml
    assert xml.startswith('<?xml version="1.0" encoding="utf-8"?>\n<custom_gcodes_per_layer>\n<plate>\n<plate_info id="1"/>')
    assert '<mode value="SingleExtruder"/>' in xml


def two_tile_project(path: Path) -> Path:
    mesh = ('<model><resources><object id="1" type="model"><mesh><vertices>'
            '<vertex x="-20" y="-15" z="-1"/><vertex x="20" y="15" z="1"/></vertices></mesh></object></resources></model>')
    main = ('<model><resources>'
            '<object id="2"><components><component p:path="/3D/Objects/a.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/></components></object>'
            '<object id="4"><components><component p:path="/3D/Objects/b.model" objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/></components></object>'
            '</resources><build>'
            '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 20 15 1" printable="1"/>'
            '<item objectid="4" transform="1 0 0 0 1 0 0 0 1 62 15 1" printable="1"/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", main)
        z.writestr("3D/Objects/a.model", mesh)
        z.writestr("3D/Objects/b.model", mesh)
    return path


def test_orcas_flow_squares_keep_their_layout_centred_on_the_bed_and_scaled_to_ten_layers(tmp_path):
    src = two_tile_project(tmp_path / "in.3mf")
    C.place_objects(src, tmp_path / "out.3mf", (1.0, 1.0, 1.025), (135.5, 136))
    items = re.findall(r'transform="([^"]+)" printable', zipfile.ZipFile(tmp_path / "out.3mf").read("3D/3dmodel.model").decode())
    m = [[float(x) for x in tr.split()] for tr in items]
    assert [(r[9], r[10]) for r in m] == [(114.5, 136), (156.5, 136)]       # 42 mm apart, as Orca's file has them
    assert all(r[8] == 1.025 and r[11] == pytest.approx(1.025) for r in m)  # bottom on the bed, 2.05 mm tall


def gcode(tmp_path, body: str) -> Path:
    p = tmp_path / "g.gcode"
    p.write_text(body)
    return p


def test_the_check_on_the_finished_file_needs_every_step_at_its_own_height(tmp_path):
    p = plan("temperature_tower", start=200, end=190)
    good = "M109 S200\n;Z:0.2\nM104 S200\n" + "".join(f";Z:{z:.1f}\nG1 X1 E1\n" for z in (0.4, 9.8, 10.0)) + \
        ";Z:10.2\nM104 S195\n;Z:20.2\nM104 S190 ; Override\n"
    ok, why, ev = C.verify(p, gcode(tmp_path, good))
    assert ok and "All 3 steps" in why and len(ev["found"]) == 3
    late = good.replace(";Z:10.2\nM104 S195\n", ";Z:10.2\n;Z:10.4\nM104 S195\n")
    ok, why, _ = C.verify(p, gcode(tmp_path, late))
    assert not ok and "M104 S195 at 10.2 mm" in why and "not kept" in why


def test_the_wall_speed_check_reads_klipper_and_bambu_files_and_ignores_the_unretract(tmp_path):
    p = plan("vfa", start=40, end=50, step=10)            # 10 mm: 40 mm/s to 4.85, 50 mm/s above
    lines = [";TYPE:Outer wall"]
    for z in [0.25 + 0.2 * k for k in range(49)]:
        lines += [f";Z:{z:.2f}", "G1 E.8 F2100", f"G1 F{(40 if z < 5 else 50) * 60}", "G1 X1 Y1 E.1"]
    ok, why, _ = C.verify(p, gcode(tmp_path, "\n".join(lines)))
    assert ok, why
    bambu = "\n".join(lines).replace(";TYPE:Outer wall", "; FEATURE: Outer wall").replace(";Z:", "; Z_HEIGHT: ")
    assert C.verify(p, gcode(tmp_path, bambu))[0]
    slow = "\n".join(lines).replace("G1 F3000", "G1 F2400")
    ok, why, _ = C.verify(p, gcode(tmp_path, slow))
    assert not ok and "should run at 50 mm/s and runs at 40" in why


# ------------------------------------------------------------------------------------------ the routes (fake Orca)
async def test_the_catalogue_route_lists_tests_for_a_printer_and_needs_one(hub):
    r = await hub.get("/v1/slicer/calibrations?printer=sv08-max", headers=hub.h)
    j = await r.json()
    assert r.status == 200 and len(j["tests"]) == len(C.TESTS) and j["not_offered"]
    assert (await hub.get("/v1/slicer/calibrations", headers=hub.h)).status == 422
    assert (await hub.get("/v1/slicer/calibrations?printer=nope", headers=hub.h)).status == 404
    assert (await hub.get("/v1/slicer/calibrations?printer=sv08-max")).status == 401


@pytest.mark.parametrize("test,params,status,words", [
    ("nope", {}, 404, "no calibration called nope"),
    ("retraction_tower", {}, 422, "retraction length"),
    ("temperature_tower", {"start": 191}, 422, "multiple of 5"),
    ("pressure_advance_tower", {"start": 0.1, "end": 0.0}, 422, "above the starting value")])
async def test_a_calibration_that_cannot_be_made_is_refused_and_starts_nothing(hub, test, params, status, words, tmp_path,
                                                                             monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_ORCA_CALIB", str(fake_calib(tmp_path)))
    r = await hub.post(f"/v1/slicer/calibrations/{test}", headers=hub.h, json={**BODY, "params": params})
    j = await r.json()
    assert r.status == status and words in j["reason"] and not hub.svc.jobs


def fake_calib(root: Path) -> Path:
    for T in C.TESTS.values():
        (root / T.model).parent.mkdir(parents=True, exist_ok=True)
        (root / T.model).write_bytes(b"not a real model")
    return root


async def test_a_calibration_job_that_cannot_be_prepared_fails_with_a_sentence_and_prints_nothing(hub, tmp_path,
                                                                                                  monkeypatch):
    """The fake Orca saves no mesh, so there is nothing to cut: the job must fail, say why, and never report done."""
    monkeypatch.setenv("PRINTERPILOT_ORCA_CALIB", str(fake_calib(tmp_path)))
    r = await hub.post("/v1/slicer/calibrations/temperature_tower", headers=hub.h, json={**BODY, "params": {"end": 200}})
    assert r.status == 202, await r.text()
    j = await wait_job(hub, (await r.json())["job_id"])
    assert j["state"] == "failed" and "Nothing was sliced" in j["progress"]["message"]
    assert j["request"]["calibration"]["test"] == "temperature_tower"
    assert [b["gcode"] for b in j["request"]["calibration"]["bands"]] == ["M104 S230", "M104 S225", "M104 S220",
                                                                          "M104 S215", "M104 S210", "M104 S205", "M104 S200"]


# ------------------------------------------------------------------------------------------ the REAL Orca
ORCA = runner.orca_binary()
REAL = (os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Snapmaker")
        and (C.calib_root() / "temperature_tower" / "temperature_tower.drc").is_file())
real = pytest.mark.skipif(not REAL, reason="needs the real OrcaSlicer app, its profiles and its calib models (2.4.2)")
U1 = {"vendor": "Snapmaker", "machine": "Snapmaker U1 (0.4 nozzle)",
      "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "filament": "Snapmaker PLA @U1"}


async def run_real(test: str, params: dict | None = None, body: dict | None = None):
    svc = SlicerService(profiles=ProfileStore())
    try:
        job = await svc.submit_calibration(test, {**(body or U1), "params": params or {}})
        while job.state in ("queued", "running"):
            await asyncio.sleep(0.2)
        cal = job.summary["calibration"]
        assert job.state == "done", (job.message, job.result and job.result.error, cal.get("verified"))
        assert cal["verified"]["ok"]
        return job, Path(job.result.gcode_path).read_text(errors="replace")
    finally:
        await svc.close()


def at_z(text: str, pattern: str) -> list[tuple[float, str]]:
    z, out = 0.0, []
    for ln in text.splitlines():
        m = re.match(r"^(?:;Z:|; Z_HEIGHT: )(\S+)$", ln)
        if m:
            z = float(m.group(1))
        elif re.match(pattern, ln):
            out.append((z, ln.split(";")[0].strip()))
    return out


@real
async def test_real_orca_temperature_tower_changes_temperature_at_each_block(isolated_dirs):
    job, g = await run_real("temperature_tower", {"start": 230, "end": 190})
    steps = [(z, c) for z, c in at_z(g, r"^M104 S\d+$") if z > 0]
    assert steps == [(round(10 * k + 0.2, 1), f"M104 S{230 - 5 * k}") for k in range(9)]
    assert ";TYPE:Brim" not in g and re.search(r"^;Z:90$", g, re.M)        # nine 10 mm blocks, no brim


@real
async def test_real_orca_temperature_tower_on_a_bambu_printer_uses_its_layer_markers(isolated_dirs):
    a1 = {"vendor": "BBL", "machine": "Bambu Lab A1 0.4 nozzle", "process": "0.20mm Standard @BBL A1",
          "filament": "Bambu PLA Basic @BBL A1"}
    _job, g = await run_real("temperature_tower", {"start": 220, "end": 210}, a1)
    assert [(z, c) for z, c in at_z(g, r"^M104 S2[12]\d$") if z > 0] == [(0.2, "M104 S220"), (10.2, "M104 S215"),
                                                                        (20.2, "M104 S210")]


@real
@pytest.mark.parametrize("test", ["flow_pass1", "flow_pass2", "flow_yolo", "flow_yolo_fine"])
async def test_real_orca_flow_squares_each_print_at_their_own_flow_ratio(isolated_dirs, test):
    job, g = await run_real(test)
    want = {n: float(v["print_flow_ratio"]) for n, v in job.summary["calibration"]["per_object"].items()}
    e = C.extrusion_by_object(job.result.gcode_path, "Bottom surface")
    base = e["flowrate_0"]
    got = {n: e[n] / base for n in want}
    # Same bottom layer on every square, so plastic laid there tracks the ratio (Orca narrows the spacing slightly as
    # the flow rises: +20% measured as +19.5%). The ORDER must match exactly and each within a quarter of its step.
    assert sorted(want, key=want.get) == sorted(got, key=got.get)
    assert all(abs(got[n] - want[n]) <= 0.25 * abs(want[n] - 1) + 0.002 for n in want), got
    assert len(re.findall(r"^;Z:", g, re.M)) == 10 and ";TYPE:Brim" not in g


@real
async def test_real_orca_pressure_advance_tower_sets_each_value_once_per_millimetre_and_nothing_else(isolated_dirs):
    _job, g = await run_real("pressure_advance_tower", {"start": 0.0, "end": 0.02, "step": 0.002})
    got = at_z(g, r"^SET_PRESSURE_ADVANCE")
    assert got[:3] == [(0.25, "SET_PRESSURE_ADVANCE ADVANCE=0"), (1.05, "SET_PRESSURE_ADVANCE ADVANCE=0.002"),
                       (2.05, "SET_PRESSURE_ADVANCE ADVANCE=0.004")]
    assert [c for _z, c in got] == [f"SET_PRESSURE_ADVANCE ADVANCE={x:g}" for x in [0.002 * k for k in range(11)]]


@real
async def test_real_orca_pressure_advance_tower_on_marlin_uses_m900(isolated_dirs):
    e3 = {"vendor": "Creality", "machine": "Creality Ender-3 V3 SE 0.4 nozzle",
          "process": "0.20mm Standard @Creality Ender3V3SE 0.4", "filament": "Creality Generic PLA @Ender-3V3-all"}
    _job, g = await run_real("pressure_advance_tower", {"start": 0.0, "end": 0.01, "step": 0.002}, e3)
    assert at_z(g, r"^M900")[:3] == [(0.2, "M900 K0"), (1.0, "M900 K0.002"), (2.0, "M900 K0.004")]


@real
async def test_real_orca_max_volumetric_speed_raises_the_wall_speed_with_height(isolated_dirs):
    job, g = await run_real("max_volumetric_speed", {"start": 5, "end": 20, "step": 0.5})
    speeds = C.outer_wall_speeds(C.gcode_layers(job.result.gcode_path))
    mm3 = C.flow_mm3_per_mm(0.7, 0.32) * 0.98
    checked = [z for z in speeds if z > 0.3]
    assert len(checked) > 90
    assert all(speeds[z] == pytest.approx(round(min(20, 5 + z * 0.5) / mm3), abs=1.0) for z in checked)
    assert speeds[max(checked)] > 3 * speeds[min(checked)]


@real
async def test_real_orca_vfa_steps_the_wall_speed_every_five_millimetres(isolated_dirs):
    job, _g = await run_real("vfa", {"start": 40, "end": 200, "step": 10})
    speeds = C.outer_wall_speeds(C.gcode_layers(job.result.gcode_path))
    assert {round(s) for z, s in speeds.items() if z > 0.3} == {40 + 10 * k for k in range(17)}
    assert all(speeds[z] == pytest.approx(min(200, 40 + 10 * int(z // 5))) for z in speeds if z > 0.3)
