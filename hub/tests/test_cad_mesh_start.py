"""A design that STARTS FROM A MODEL the customer already has ("Change this model" opens the step list with the file as its
first step): the ``mesh`` step, through the real service and the real kernel worker.

What is proved, each on numbers read back from the EXPORTED files with code that shares nothing with the code under test
(``mesh_helpers.solid_facts``: an edge-pairing count and a signed volume):
  * the first version is the model itself, its bottom centre on the origin, and closed;
  * a hole step (a cylinder that cuts) really removes material: the volume drops by the hole's own volume;
  * lettering raised on the top adds material that sits ON that face (its top is the face plus the depth), engraved
    lettering removes it;
  * the Library file is only ever read, and the design keeps its own copy;
  * what cannot be done to a mesh (rounding, bevelling, hollowing; a STEP export) is refused in plain words.

Real files come from the user's Library (``~/Documents/PrinterPilot``), read only; every result is written under pytest's tmp_path.
"""
import hashlib
import math
from pathlib import Path

import numpy as np
import pytest

import cad_helpers as H
import mesh_helpers as MH
from cad_helpers import A1_BED
from printerpilot_hub.cad.model_import import load_model
from printerpilot_hub.cad.service import CadError, CadService

H.require_kernel(module_level=True)
# The mesh step needs the mesh tools (manifold3d) beside the kernel, as the installed CAD environment has them; the hub's own
# interpreter may have the kernel without them, so these tests talk to a real worker of an interpreter that has both.
_WORKER = H.SyncWorkerKernel(MH.require_mesh_tools())

HOLE = {"id": "hole", "op": "cylinder", "diameter": 6, "height": 40, "at": [0, 0, -5], "mode": "cut"}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class Library:
    """Stands in for the Library lookup the server wires in (``server._cad``): id -> (file, name)."""

    def __init__(self, **files: Path):
        self.files = files

    def __call__(self, mid: str):
        if mid not in self.files:
            raise CadError(404, "I cannot find the model to start from in your Library.", "Choose it again.")
        return self.files[mid], self.files[mid].name


@pytest.fixture
def cube(tmp_path):
    return MH.write_stl(tmp_path / "Cube.stl", *MH.cube(20.0, at=(40.0, 50.0, 3.0)))


async def service(tmp_path, **files):
    return CadService(tmp_path / "cad", _WORKER, bed_lookup=lambda e: (A1_BED, None), model_file=Library(**files))


def exported(svc: CadService, rev: dict, fmt: str, tmp_path: Path) -> Path:
    p, _ = svc.export_file(rev["design"], rev["revision"], fmt)
    out = tmp_path / f"{rev['revision']}.{fmt}"
    out.write_bytes(p.read_bytes())
    return out


def add(svc, rev, *ops):
    return svc.revise(rev["design"], {"change": {"type": "add", "ops": list(ops)}}, None)


# ------------------------------------------------------------------------------------------------ the first version
async def test_starting_from_a_model_makes_a_design_whose_first_step_is_that_model(tmp_path, cube):
    """MUTATION: drop the ``from_model`` branch -> 422; place the model by its corner instead of its bottom centre -> the bounds
    move; write the design from the Library file instead of its own copy -> the asset check fails."""
    before = sha(cube)
    svc = await service(tmp_path, c1=cube)
    try:
        rev = await svc.create_design({"from_model": "c1"}, None)
        step = rev["part"]["ops"][0]
        assert step["op"] == "mesh" and step["name"] == "Cube" and step["scale"] == 1.0 and rev["name"] == "Cube"
        assert (svc.store.assets_dir(rev["design"]) / step["model"]).read_bytes() == cube.read_bytes()   # its own copy
        assert sorted(rev["files"]) == ["3mf", "glb", "stl"]                                            # no STEP of a mesh
        facts = MH.solid_facts(exported(svc, rev, "stl", tmp_path))
        assert facts["closed"] and facts["volume"] == pytest.approx(8000.0, abs=0.01)
        v, _t = MH.read_stl(exported(svc, rev, "stl", tmp_path))
        assert np.allclose(v.min(axis=0), [-10, -10, 0], atol=1e-4) and np.allclose(v.max(axis=0), [10, 10, 20], atol=1e-4)
        three = load_model(exported(svc, rev, "3mf", tmp_path)).report()
        assert three["all_watertight"] and three["volume_plate_mm3"] == pytest.approx(8000.0, abs=0.01)
        assert sha(cube) == before                                                                     # only ever read
        with pytest.raises(CadError) as e:
            svc.export_file(rev["design"], rev["revision"], "step")
        assert e.value.status == 404 and "triangles" in e.value.reason and "STL or 3MF" in e.value.fix
    finally:
        await svc.close()


async def test_a_hole_step_through_the_model_really_removes_material(tmp_path, cube):
    """The hole is a cylinder with "cut", drawn by the kernel and cut from the triangles. MUTATION: add the tool instead of
    cutting it, or skip it -> the volume does not drop by the hole's volume."""
    svc = await service(tmp_path, c1=cube)
    try:
        rev = await svc.create_design({"from_model": "c1"}, None)
        holed = await add(svc, rev, HOLE)
        assert holed["previous"] == rev["revision"] and holed["part"]["ops"][1]["id"] == "hole"
        facts = MH.solid_facts(exported(svc, holed, "stl", tmp_path))
        removed = 8000.0 - facts["volume"]
        assert facts["closed"] and removed == pytest.approx(math.pi * 3 ** 2 * 20, rel=0.01)        # through all 20 mm
        assert holed["volume_cm3"] == pytest.approx(facts["volume"] / 1000, abs=0.01)
    finally:
        await svc.close()


async def test_moving_and_scaling_the_model_step(tmp_path, cube):
    """MUTATION: scale about the corner, or ignore ``at`` -> the bounds are wrong."""
    svc = await service(tmp_path, c1=cube)
    try:
        rev = await svc.create_design({"from_model": "c1"}, None)
        moved = await svc.revise(rev["design"], {"change": {"type": "set", "values": {
            "model.scale": 1.5, "model.at.0": 30.0, "model.at.2": 2.0}}}, None)
        v, _t = MH.read_stl(exported(svc, moved, "stl", tmp_path))
        assert np.allclose(v.min(axis=0), [15, -15, 2], atol=1e-4) and np.allclose(v.max(axis=0), [45, 15, 32], atol=1e-4)
    finally:
        await svc.close()


# ------------------------------------------------------------------------------------------------ what a mesh cannot do
async def test_rounding_after_a_model_is_refused_in_words_and_nothing_is_saved(tmp_path, cube):
    svc = await service(tmp_path, c1=cube)
    try:
        rev = await svc.create_design({"from_model": "c1"}, None)
        for op in ({"id": "r", "op": "fillet", "edges": "top", "radius": 1}, {"id": "h", "op": "hollow", "wall": 2, "open_side": "top"}):
            with pytest.raises(CadError) as e:
                await add(svc, rev, op)
            assert e.value.status == 422 and "no edges or faces to pick" in e.value.reason and "Holes" in e.value.reason
        assert len(svc.get_design(rev["design"])["revisions"]) == 1
        with pytest.raises(CadError) as e:
            await svc.create_design({"from_model": "nope"}, None)
        assert e.value.status == 404 and "Library" in e.value.reason
    finally:
        await svc.close()


async def test_the_live_preview_of_a_mesh_design_is_light(tmp_path, cube):
    """The workbench's picture: built, not saved, under the relay's budget."""
    svc = await service(tmp_path, c1=cube)
    try:
        rev = await svc.create_design({"from_model": "c1"}, None)
        doc = {**rev["part"], "ops": rev["part"]["ops"] + [HOLE]}
        stl, info = await svc.preview_part(doc, rev["design"])
        assert 0 < len(stl) <= 300_000 and info["volume_cm3"] == pytest.approx((8000 - math.pi * 9 * 20) / 1000, rel=0.01)
        assert len(svc.get_design(rev["design"])["revisions"]) == 1                                  # nothing saved
    finally:
        await svc.close()


# ------------------------------------------------------------------------------------------------ the customer's real files
async def test_real_stl_hole_and_lettering_on_its_top(tmp_path):
    """The user's goblet base (78,714 triangles). The hole drops the volume by its own; lettering raised on the top adds material whose
    top is the face plus the depth, and engraved lettering removes it. MUTATION: place the lettering at the bounding box top instead
    of on the surface -> its top is not 58.8 mm; drop the support slab -> nothing joins."""
    src = MH.real_file("Goblet_Base_Meadow_v3.stl")
    svc = await service(tmp_path, t=src)
    try:
        rev = await svc.create_design({"from_model": "t"}, None)
        base = MH.solid_facts(exported(svc, rev, "stl", tmp_path))
        holed = await add(svc, rev, {**HOLE, "diameter": 10, "height": 80})
        drop = base["volume"] - MH.solid_facts(exported(svc, holed, "stl", tmp_path))["volume"]
        assert drop == pytest.approx(math.pi * 5 ** 2 * 58.0, rel=0.01)                    # the base is 58 mm solid there
        word = {"id": "word", "op": "emboss_text", "text": "MODEL", "size": 6, "face": "top", "mode": "raised", "offset": [0, 30]}
        raised = await add(svc, holed, word)
        rv, _ = MH.read_stl(exported(svc, raised, "stl", tmp_path))
        hv, _ = MH.read_stl(exported(svc, holed, "stl", tmp_path))
        new = rv[~np.isin(rv.view([("", rv.dtype)] * 3), hv.view([("", hv.dtype)] * 3)).ravel()]
        assert len(new) and new[:, 2].max() == pytest.approx(58.0 + 0.8, abs=0.01)           # on the face, depth above it
        assert np.all(np.abs(new[:, 1] - 30) < 6) and np.all(np.abs(new[:, 0]) < 15)           # where the shift put it
        added = MH.solid_facts(exported(svc, raised, "stl", tmp_path))["volume"] - (base["volume"] - drop)
        assert added > 5
        engraved = await svc.revise(raised["design"], {"change": {"type": "set", "values": {"word.mode": "engraved"}}}, None)
        cut = (base["volume"] - drop) - MH.solid_facts(exported(svc, engraved, "stl", tmp_path))["volume"]
        assert cut > 5
    finally:
        await svc.close()


async def test_real_3mf_with_three_parts_and_two_colours_says_what_it_did(tmp_path):
    """The user's owl sign: three parts in two colours. The design joins them and SAYS the colours are not kept."""
    src = MH.real_file("owl_sign.3mf")
    before = sha(src)
    svc = await service(tmp_path, e=src)
    try:
        rev = await svc.create_design({"from_model": "e"}, None)
        assert any("3 parts" in n for n in rev["notes"]) and any("colours of owl_sign are not kept" in n for n in rev["notes"])
        three = load_model(exported(svc, rev, "3mf", tmp_path)).report()
        assert three["all_watertight"] and three["part_count"] == 1
        word = {"id": "w", "op": "emboss_text", "text": "OWL", "size": 8, "face": "top", "mode": "engraved", "offset": [0, -20]}
        out = await add(svc, rev, word)
        assert out["volume_cm3"] < rev["volume_cm3"]
        assert sha(src) == before
    finally:
        await svc.close()


# ------------------------------------------------------------------------------------------------ the route, wired as shipped
async def test_the_design_route_starts_from_a_library_model_through_the_hubs_own_wiring(isolated_dirs, monkeypatch, cube):
    """POST /v1/cad/designs {"from_model": <Library id>} with the CadService the SERVER builds (its Library lookup and its own
    kernel worker), not one made by the test. MUTATION: drop ``model_file=`` from ``server._cad`` -> 503; look the id up
    anywhere but the Library -> 404."""
    monkeypatch.setenv("PRINTERPILOT_CAD_PYTHON", MH.require_mesh_tools())
    from test_cad_server import StubKernel, make_hub
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, StubKernel())
    c.ctx.cad = None                                         # so the hub builds its own, exactly as it does when it runs
    try:
        lib = c.ctx.library
        staged = lib.staging_dir() / "a.part"
        staged.write_bytes(cube.read_bytes())
        view, _ = lib.add({"client_id": "c", "kind": "file", "filename": "Cube.stl", "title": "Cube"}, staged, "Cube.stl")
        before = sha(view["path"])
        r = await c.post("/v1/cad/designs", json={"from_model": view["id"]}, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert j["part"]["ops"][0]["op"] == "mesh" and j["from_model"] == view["id"] and j["volume_cm3"] == pytest.approx(8.0)
        assert sha(view["path"]) == before
        r = await c.post("/v1/cad/designs", json={"from_model": "not-there"}, headers=c.h)
        assert r.status == 404 and "Library" in (await r.json())["reason"]
    finally:
        if c.ctx.cad is not None:
            await c.ctx.cad.close()
        await svc.close()
        await c.close()
        rec.close()
