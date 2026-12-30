"""Turn, mirror, lay flat, split, measure and open-a-STEP are REACHABLE: a caller who POSTs to the hub gets the answer, or a new
Library model, back, through the real operating-system sandbox, and the original is untouched.

Same pattern as ``test_cad_model_reachable.py`` (the stretch and the hole): real files in an isolated Library, the real routes,
every new file read back from disk. The STEP tests need the CAD kernel (build123d); they skip without one (FAIL with
REQUIRE_CAD=1), like the mesh tests.

THREAT MODEL: ordinary mistakes and damaged downloads (``cad/model_child.py``, ``cad/step_child.py``).
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy", reason="the CAD kernel's Python packages are not installed (Windows: slice W7)")

import mesh_helpers as M
from printerpilot_hub.cad import sandbox as S
from printerpilot_hub.cad.model_import import load_model

from platform_marks import skip_unless_windows_cad_job

skip_unless_windows_cad_job()
_ok, _why = S.available()
if not _ok:
    if os.environ.get("REQUIRE_CAD") == "1":
        pytest.fail(f"REQUIRE_CAD=1 but the sandbox is unavailable: {_why}", pytrace=False)
    pytest.skip(_why, allow_module_level=True)

FIX = Path(__file__).parent / "fixtures" / "cad_import"
GINGER = FIX / "gardengnome.3mf"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


async def make(isolated_dirs, monkeypatch, src, name, title="Model"):
    from test_cad_server import StubKernel, make_hub
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, StubKernel())
    lib = c.ctx.library
    staged = lib.staging_dir() / "a.part"
    staged.write_bytes(Path(src).read_bytes())
    view, _ = lib.add({"client_id": "g" + name, "kind": "file", "filename": name, "title": title}, staged, name)
    return c, rec, svc, view


async def close(c, rec, svc):
    await svc.close()
    await c.close()
    rec.close()


def no_work_left(isolated_dirs):
    return not list((isolated_dirs / "data" / "cad" / "mesh-work").glob("mesh-*"))


def two_cubes(tmp_path):
    import numpy as np
    v1, t1 = M.cube(10.0)
    v2, t2 = M.cube(5.0, at=(20.0, 0.0, 0.0))
    return M.write_stl(tmp_path / "two.stl", np.concatenate([v1, v2]), np.concatenate([t1, t2 + len(v1)]))


# ------------------------------------------------------------------------------------------------ edit: the new steps
async def test_turning_the_real_3mf_through_the_route_saves_a_new_3mf_and_leaves_the_original(isolated_dirs, monkeypatch):
    """MUTATION: drop "rotate" from the child's verbs -> 500; drop it from the route's step check -> 422 before anything runs."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, GINGER, "gardengnome.3mf", "Gardengnome")
    try:
        before = sha(view["path"])
        n = len(c.ctx.library.list_models())
        body = {"base": {"model": view["id"]}, "steps": [{"op": "rotate", "axis": "x", "degrees": 90}]}
        assert (await c.post("/v1/cad/model/edit", json=body)).status == 401
        r = await c.post("/v1/cad/model/edit", json=body, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert Path(j["model"]["path"]).suffix == ".3mf" and len(c.ctx.library.list_models()) == n + 1
        assert sha(view["path"]) == before
        saved = load_model(j["model"]["path"]).report()
        assert saved["part_count"] == 15 and saved["all_watertight"]
        assert saved["bbox_plate_mm"]["size"][2] == pytest.approx(162.648, abs=1e-3)       # it was 162.6 mm long, lying down
        assert j["steps"][0]["op"] == "rotate" and j["steps"][0]["settle_plate_mm"]
        assert no_work_left(isolated_dirs)
    finally:
        await close(c, rec, svc)


async def test_an_stl_can_be_laid_flat_and_stays_an_stl(isolated_dirs, monkeypatch, tmp_path):
    """MUTATION: keep the old "only a 3MF" refusal for every step -> 422; save an STL through ``save_3mf`` -> refused."""
    stl = M.write_stl(tmp_path / "cube.stl", *M.cube(20.0))
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, stl, "cube.stl", "Cube")
    try:
        body = {"base": {"model": view["id"]}, "steps": [{"op": "lay_flat", "point": [10, 0, 10], "normal": [0, -1, 0]},
                                                        {"op": "mirror", "axis": "x"}]}
        r = await c.post("/v1/cad/model/edit", json=body, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert Path(j["model"]["path"]).suffix == ".stl"
        f = M.solid_facts(Path(j["model"]["path"]))
        assert f["closed"] and f["volume"] == pytest.approx(8000.0, abs=1e-2) and f["min"][2] == pytest.approx(0.0, abs=1e-5)
        assert [s["op"] for s in j["steps"]] == ["lay_flat", "mirror"]
        # a stretch on an STL is still refused, and says what DOES work on one
        r = await c.post("/v1/cad/model/edit", headers=c.h, json={"base": {"model": view["id"]},
                                                                   "steps": [{"op": "scale", "part": 1, "axis": "z", "factor": 2}]})
        k = await r.json()
        assert r.status == 422 and "3MF" in k["reason"] and "Turning" in k["fix"], k
    finally:
        await close(c, rec, svc)


async def test_split_through_the_route_gives_one_3mf_of_separate_objects(isolated_dirs, monkeypatch, tmp_path):
    """MUTATION: drop the split branch in the child -> 500; let split come before another step -> the 422 below is a 201."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, two_cubes(tmp_path), "two.stl", "Two")
    try:
        base = {"base": {"model": view["id"]}}
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": [{"op": "split"}]}, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert Path(j["model"]["path"]).suffix == ".3mf" and j["steps"][0]["pieces"] == 2
        saved = load_model(j["model"]["path"]).report()
        assert saved["part_count"] == 2 and saved["all_watertight"]
        r = await c.post("/v1/cad/model/edit", headers=c.h,
                         json={**base, "steps": [{"op": "split"}, {"op": "rotate", "axis": "z", "degrees": 90}]})
        k = await r.json()
        assert r.status == 422 and "last" in k["reason"], k
    finally:
        await close(c, rec, svc)


async def test_new_step_shape_mistakes_are_refused_before_anything_runs(isolated_dirs, monkeypatch, tmp_path):
    started = []
    real = S.sandboxed_argv
    monkeypatch.setattr(S, "sandboxed_argv", lambda *a, **k: (started.append(1), real(*a, **k))[1])
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, two_cubes(tmp_path), "two.stl", "Two")
    try:
        for bad in ([{"op": "rotate", "axis": "x"}], [{"op": "rotate", "degrees": 90}], [{"op": "mirror"}],
                    [{"op": "lay_flat", "point": [1, 2], "normal": [0, 0, 1]}], [{"op": "lay_flat", "point": [1, 2, 3]}],
                    [{"op": "rotate", "axis": "x", "degrees": "ninety"}], [{"op": "split", "part": 1}],
                    [{"op": "rotate", "axis": "x", "degrees": 90, "frame": "object"}]):
            r = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": bad}, headers=c.h)
            j = await r.json()
            assert r.status == 422 and j["reason"].endswith("."), (bad, j)
        assert started == []
        # a value the verb itself refuses is a plain sentence, and nothing is added
        n = len(c.ctx.library.list_models())
        r = await c.post("/v1/cad/model/edit", headers=c.h, json={"base": {"model": view["id"]},
                                                                   "steps": [{"op": "rotate", "axis": "w", "degrees": 90}]})
        j = await r.json()
        assert r.status == 422 and j["kind"] == "refused" and "x, y or z" in j["reason"] and "untouched" in j["fix"], j
        assert len(c.ctx.library.list_models()) == n
    finally:
        await close(c, rec, svc)


# ------------------------------------------------------------------------------------------------ measure
async def test_measure_answers_and_snaps_and_writes_nothing(isolated_dirs, monkeypatch, tmp_path):
    """MUTATION: route measure to edit -> 201 and a new model; ignore ``snap`` -> the corners are not whole millimetres."""
    stl = M.write_stl(tmp_path / "cube.stl", *M.cube(20.0))
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, stl, "cube.stl", "Cube")
    try:
        n = len(c.ctx.library.list_models())
        body = {"base": {"model": view["id"]}, "a": [0, 0, 0], "b": [3, 4, 12]}
        assert (await c.post("/v1/cad/model/measure", json=body)).status == 401
        r = await c.post("/v1/cad/model/measure", json=body, headers=c.h)
        j = await r.json()
        assert r.status == 200 and j["distance_mm"] == 13.0 and j["snapped"] is None and "13.00 mm apart" in j["summary"], j
        r = await c.post("/v1/cad/model/measure", headers=c.h,
                         json={**body, "a": [0.4, 0.1, -0.2], "b": [19.7, 0.2, 0.1], "snap": True})
        j = await r.json()
        assert r.status == 200, j
        assert j["a"] == [0, 0, 0] and j["b"] == [20, 0, 0] and j["distance_mm"] == 20.0 and j["snapped"]["b"]["part"] == 1
        assert len(c.ctx.library.list_models()) == n and no_work_left(isolated_dirs)
        for bad in ({"a": [1, 2]}, {"snap": "yes"}):
            r = await c.post("/v1/cad/model/measure", json={**body, **bad}, headers=c.h)
            assert r.status == 422
        r = await c.post("/v1/cad/model/measure", json={**body, "base": {"model": "m-nope"}}, headers=c.h)
        assert r.status == 404
    finally:
        await close(c, rec, svc)


# ------------------------------------------------------------------------------------------------ STEP
def _kernel_python() -> str | None:
    cands = [os.environ.get("PRINTERPILOT_CAD_PYTHON"), str(Path.home() / ".local/share/printerpilot/cad-venv/bin/python"),
             sys.executable]
    for c in cands:
        if c and Path(c).is_file():
            try:
                if subprocess.run([c, "-I", "-c", "import build123d"], capture_output=True, timeout=300).returncode == 0:
                    return c
            except (OSError, subprocess.SubprocessError):
                continue
    return None


@pytest.fixture(scope="module")
def kernel():
    py = _kernel_python()
    if py is None:
        if os.environ.get("REQUIRE_CAD") == "1":
            pytest.fail("REQUIRE_CAD=1 but no interpreter has build123d", pytrace=False)
        pytest.skip("no interpreter with build123d (set PRINTERPILOT_CAD_PYTHON)")
    return py


def make_step(py: str, dest: Path) -> Path:
    """A 10 x 20 x 30 box and, apart from it, a 5 mm-radius, 10 mm-tall cylinder, written by the kernel itself."""
    code = ("import sys, build123d as bd\n"
            "s = bd.Box(10, 20, 30) + bd.Pos(40, 0, 0) * bd.Cylinder(5, 10)\n"
            "bd.export_step(s, sys.argv[1])\n")
    subprocess.run([py, "-I", "-c", code, str(dest)], check=True, capture_output=True, timeout=600)
    return dest


async def test_a_step_file_becomes_a_printable_stl_in_the_library(isolated_dirs, monkeypatch, tmp_path, kernel):
    """MUTATION: export only the first solid -> one piece and the box's volume alone; drop the route -> 404."""
    step = make_step(kernel, tmp_path / "bracket.step")
    monkeypatch.setenv("PRINTERPILOT_CAD_PYTHON", kernel)
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, step, "bracket.step", "Bracket")
    try:
        before = sha(view["path"])
        body = {"base": {"model": view["id"]}}
        assert (await c.post("/v1/cad/model/from-step", json=body)).status == 401
        r = await c.post("/v1/cad/model/from-step", json=body, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert Path(j["model"]["path"]).suffix == ".stl" and sha(view["path"]) == before
        f = M.solid_facts(Path(j["model"]["path"]))
        assert f["closed"] and f["volume"] == pytest.approx(6000 + 785.398, rel=0.01)
        assert j["measured"]["solids"] == 2 and any("Split" in n for n in j["notes"])
        assert j["measured"]["size_mm"][2] == pytest.approx(30.0, abs=0.05)
        assert "STEP file is untouched" in j["summary"] and no_work_left(isolated_dirs)
        # and it can be split straight away into its two objects
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": j["model"]["id"]}, "steps": [{"op": "split"}]}, headers=c.h)
        assert r.status == 201 and (await r.json())["steps"][0]["pieces"] == 2
    finally:
        await close(c, rec, svc)


async def test_a_damaged_step_file_and_a_non_step_model_are_refused_in_words(isolated_dirs, monkeypatch, tmp_path, kernel):
    junk = tmp_path / "broken.step"
    junk.write_text("ISO-10303-21;\nthis is not really a STEP file\n")
    monkeypatch.setenv("PRINTERPILOT_CAD_PYTHON", kernel)
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, junk, "broken.step", "Broken")
    try:
        n = len(c.ctx.library.list_models())
        r = await c.post("/v1/cad/model/from-step", json={"base": {"model": view["id"]}}, headers=c.h)
        j = await r.json()
        assert r.status == 422 and j["kind"] in ("unreadable", "no_solid") and j["reason"].endswith(".") and j["fix"], j
        assert len(c.ctx.library.list_models()) == n and no_work_left(isolated_dirs)
        stl = M.write_stl(tmp_path / "c.stl", *M.cube(5.0))
        staged = c.ctx.library.staging_dir() / "b.part"
        staged.write_bytes(stl.read_bytes())
        v2, _ = c.ctx.library.add({"client_id": "c", "kind": "file", "filename": "c.stl", "title": "C"}, staged, "c.stl")
        r = await c.post("/v1/cad/model/from-step", json={"base": {"model": v2["id"]}}, headers=c.h)
        j = await r.json()
        assert r.status == 422 and "not a STEP file" in j["reason"], j
    finally:
        await close(c, rec, svc)


async def test_without_the_kernel_opening_a_step_file_is_a_plain_not_set_up(isolated_dirs, monkeypatch, tmp_path):
    """MUTATION: pass ``needs_kernel=False`` for the STEP job -> the job starts in the hub's own Python instead of a 503."""
    from printerpilot_hub.cad import kernel_pack
    monkeypatch.delenv("PRINTERPILOT_CAD_PYTHON", raising=False)
    monkeypatch.setattr(kernel_pack, "hub_env_kernel_version", lambda: None)
    junk = tmp_path / "x.step"
    junk.write_text("ISO-10303-21;\n")
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, junk, "x.step", "X")
    try:
        assert kernel_pack.unavailable() is not None
        r = await c.post("/v1/cad/model/from-step", json={"base": {"model": view["id"]}}, headers=c.h)
        j = await r.json()
        assert r.status == 503 and j["kind"] == "unavailable" and j["reason"] == kernel_pack.unavailable().reason, j
        assert "Library is untouched" in j["fix"]
    finally:
        await close(c, rec, svc)
