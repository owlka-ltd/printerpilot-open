"""Lettering ON A MODEL where the customer tapped: the ``emboss`` step of ``POST /v1/cad/model/edit``, at the ROUTE, through the
real operating-system sandbox, on the real Library files (read only; copies are put in a test Library).

Why a model verb and not "start a design from the mesh, then add lettering": the verb keeps the file a MODEL, with every part and
colour (a design is one colour), and it puts the lettering at the exact point and on the exact face that was tapped, where a
design step can only name a side. Proved here: material is added (raised) or removed (engraved), the new surface sits ON the
tapped face (its top is the face plus the depth; an engraving's floor is the face minus it), the other parts are untouched, and
lettering that would hang off an edge is refused in words with nothing saved.
"""
import hashlib
import os
from pathlib import Path

import numpy as np
import pytest

import mesh_helpers as MH
from printerpilot_hub.cad import sandbox as S
from printerpilot_hub.cad.meshwork import MeshWorkError, _check_steps
from printerpilot_hub.cad.model_import import load_model

from platform_marks import skip_unless_windows_cad_job

skip_unless_windows_cad_job()
_ok, _why = S.available()
if not _ok:
    if os.environ.get("REQUIRE_CAD") == "1":
        pytest.fail(f"REQUIRE_CAD=1 but the sandbox is unavailable: {_why}", pytrace=False)
    pytest.skip(_why, allow_module_level=True)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


async def make(isolated_dirs, monkeypatch, src: Path):
    monkeypatch.setenv("PRINTERPILOT_CAD_PYTHON", MH.require_mesh_tools())    # lettering needs the kernel's fonts + mesh tools
    from test_cad_server import StubKernel, make_hub
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, StubKernel())
    lib = c.ctx.library
    staged = lib.staging_dir() / "a.part"
    staged.write_bytes(src.read_bytes())
    view, _ = lib.add({"client_id": "e", "kind": "file", "filename": src.name, "title": src.stem}, staged, src.name)
    return c, rec, svc, view


async def close(c, rec, svc):
    await svc.close()
    await c.close()
    rec.close()


def letter(point, text="OWL", mode="raised", size=8.0, depth=0.8):
    return {"op": "emboss", "point": point, "normal": [0, 0, 1], "text": text, "size_mm": size, "depth_mm": depth, "mode": mode}


def new_points(saved_part, orig_part):
    have = {tuple(round(c, 6) for c in p) for p in orig_part.world_points("plate")}
    return np.array([p for p in saved_part.world_points("plate") if tuple(round(c, 6) for c in p) not in have])


async def test_raised_and_engraved_lettering_on_the_real_owl_sign(isolated_dirs, monkeypatch):
    """MUTATION: skip the join (return the model unchanged) -> no new triangles and no volume change; put the plane at the tap
    plus the depth -> the new top is not 4.8 mm; rebuild every triangle instead of keeping untouched ones -> parts 2 and 3
    still match but part 1's colours do not."""
    src = MH.real_file("owl_sign.3mf")
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, src)
    try:
        orig = load_model(view["path"])
        before, n_models = sha(view["path"]), len(c.ctx.library.list_models())
        top = orig.report()["parts"][0]["bbox_plate_mm"]["max"][2]                    # the sign's face: 4 mm
        steps = [letter([128.0, 128.0, top]), letter([110.0, 150.0, top], text="HI", mode="engraved")]
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": steps}, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert sha(view["path"]) == before and len(c.ctx.library.list_models()) == n_models + 1     # the original untouched
        assert Path(j["model"]["path"]).suffix == ".3mf" and [s["op"] for s in j["steps"]] == ["emboss", "emboss"]
        up, down = j["steps"][0]["volume_change_plate_mm3"], j["steps"][1]["volume_change_plate_mm3"]
        assert up > 5 and down < -5
        saved = load_model(j["model"]["path"])
        rep, orep = saved.report(), orig.report()
        assert rep["part_count"] == 3 and rep["all_watertight"]
        for i in (1, 2):                                                              # the other parts are as they were
            assert rep["parts"][i]["triangles"] == orep["parts"][i]["triangles"]
            assert rep["parts"][i]["volume_plate_mm3"] == orep["parts"][i]["volume_plate_mm3"]
        grew = rep["parts"][0]["volume_plate_mm3"] - orep["parts"][0]["volume_plate_mm3"]
        assert grew == pytest.approx(up + down, abs=0.5)                              # what was said is what was saved
        assert set(rep["parts"][0]["colours_used"]) == set(orep["parts"][0]["colours_used"])
        pts = new_points(saved.parts[0], orig.parts[0])
        near_one = (np.abs(pts[:, 0] - 128) < 12) & (np.abs(pts[:, 1] - 128) < 6)
        near_two = (np.abs(pts[:, 0] - 110) < 9) & (np.abs(pts[:, 1] - 150) < 6)
        assert np.all(near_one | near_two)                                            # only where it was tapped
        assert pts[near_one, 2].max() == pytest.approx(top + 0.8, abs=0.01)           # raised: the face plus the depth
        assert pts[near_two, 2].min() == pytest.approx(top - 0.8, abs=0.01)           # engraved: the face minus it
    finally:
        await close(c, rec, svc)


async def test_lettering_on_a_real_stl_stays_an_stl(isolated_dirs, monkeypatch):
    src = MH.real_file("Goblet_Base_Meadow_v3.stl")
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, src)
    try:
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]},
                                                     "steps": [letter([0.0, 30.0, 58.0], text="MODEL", size=6)]}, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert Path(j["model"]["path"]).suffix == ".stl"
        a, b = MH.solid_facts(Path(view["path"])), MH.solid_facts(Path(j["model"]["path"]))
        assert b["closed"] and b["volume"] - a["volume"] == pytest.approx(j["steps"][0]["volume_change_plate_mm3"], rel=0.01)
    finally:
        await close(c, rec, svc)


async def test_lettering_that_would_hang_off_the_edge_is_refused_and_nothing_is_saved(isolated_dirs, monkeypatch):
    """The sign is 4 mm thick; 8 mm letters on its front edge would be half in the air. MUTATION: drop the coverage check ->
    the lettering is made, floating."""
    src = MH.real_file("owl_sign.3mf")
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, src)
    try:
        n = len(c.ctx.library.list_models())
        step = {**letter([128.0, 98.0, 2.0]), "normal": [0, -1, 0]}
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": [step]}, headers=c.h)
        j = await r.json()
        assert r.status == 422 and j["kind"] == "refused" and "hang off" in j["reason"] and "untouched" in j["fix"], j
        assert len(c.ctx.library.list_models()) == n
    finally:
        await close(c, rec, svc)


def test_an_emboss_step_is_shape_checked_before_anything_runs():
    ok = _check_steps([letter([1.0, 2.0, 3.0])])
    assert ok[0]["text"] == "OWL"
    for bad in ({**letter([1.0, 2.0, 3.0]), "text": 5}, {k: v for k, v in letter([1, 2, 3]).items() if k != "text"},
                {**letter([1.0, 2.0, 3.0]), "point": [1, 2]}, {**letter([1.0, 2.0, 3.0]), "extruder": "red"},
                {**letter([1.0, 2.0, 3.0]), "colour": 2}):
        with pytest.raises(MeshWorkError) as e:
            _check_steps([bad])
        assert e.value.status == 422 and e.value.reason.endswith(".")


# ------------------------------------------------------------------------------------------------ a plain 3MF, and a PrusaSlicer one
_V = [(0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0), (0, 0, 20), (20, 0, 20), (20, 20, 20), (0, 20, 20)]
_T = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]


def cube_3mf(path: Path, prusa: bool) -> Path:
    """A 20 mm cube written the way most CAD programs and PrusaSlicer write a 3MF: the mesh IS the build object (no components).
    ``prusa`` adds PrusaSlicer's part list, which names each part by its triangle numbers (firstid/lastid)."""
    import zipfile
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/'
             'core/2015/02"><resources><object id="1" type="model"><mesh><vertices>'
             + "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in _V) + "</vertices><triangles>"
             + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in _T)
             + '</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'content-types"><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/'
                   '3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
        if prusa:
            z.writestr("Metadata/Slic3r_PE_model.config", '<?xml version="1.0"?><config><object id="1" instances_count="1">'
                       '<volume firstid="0" lastid="11"><metadata type="volume" key="name" value="Cube"/></volume></object></config>')
    return path


def test_a_hole_in_a_plain_3mf_saves_and_in_a_prusaslicer_3mf_is_refused(tmp_path):
    """MUTATION: drop Slic3r_PE_model.config from the part-list check in ``save_3mf`` -> the PrusaSlicer file is written with a
    triangle count its part list no longer matches; refuse every top-level count change -> the plain file is refused."""
    from printerpilot_hub.cad import model_edit, model_hole
    from printerpilot_hub.cad.model_edit import ModelEditError
    for prusa in (False, True):
        src = cube_3mf(tmp_path / f"cube{int(prusa)}.3mf", prusa)
        before = sha(src)
        r = model_hole.cut_hole(load_model(src), 1, "z", at=(10.0, 10.0), size_mm=5, shape="round", depth_mm=5, direction="-")
        out = tmp_path / f"out{int(prusa)}.3mf"
        if prusa:
            with pytest.raises(ModelEditError) as e:
                model_edit.save_3mf(r, out)
            assert "PrusaSlicer" in e.value.reason and "untouched" in e.value.reason and not out.exists()
        else:
            model_edit.save_3mf(r, out)
            rep = load_model(out).report()
            assert rep["all_watertight"] and rep["volume_plate_mm3"] < 8000 - 50          # the hole took material out
        assert sha(src) == before


async def test_lettering_on_a_prusaslicer_3mf_is_refused_in_words_at_the_route(isolated_dirs, monkeypatch, tmp_path):
    src = cube_3mf(tmp_path / "Cube.3mf", prusa=True)
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, src)
    try:
        n = len(c.ctx.library.list_models())
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": [letter([10.0, 10.0, 20.0], size=4)]},
                         headers=c.h)
        j = await r.json()
        assert r.status == 422 and j["kind"] == "refused" and "PrusaSlicer" in j["reason"], j
        assert len(c.ctx.library.list_models()) == n
    finally:
        await close(c, rec, svc)
