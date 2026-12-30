"""Cutting into, and adding onto, a MESH: the child program, its sandbox, the service and the route.

THREAT MODEL (see ``cad/mesh_child.py``): the input is a file the customer downloaded, i.e. untrusted DATA fed to C++
parsers. The realistic failures are a damaged, gappy or enormous model hanging or killing the hub, and a refusal the
customer cannot act on. Nothing customer-written is executed. These tests run the real child inside the real operating-system
sandbox, on real STL bytes, and read the finished file back with code that shares nothing with the code under test.

NO WALL-CLOCK ASSERTIONS: the time and memory limits are tested by making them impossible (a limit smaller than the
interpreter itself) and asserting the MECHANISM, so a loaded box changes nothing.

Mutation notes (each run alone against a cleared __pycache__, file hashed before and after) are on the tests that pin a rule."""
import asyncio
import hashlib
import os
import sys
import time
from pathlib import Path

import pytest

np = pytest.importorskip("numpy", reason="the CAD kernel's Python packages are not installed (Windows: slice W7)")
from aiohttp.test_utils import TestClient, TestServer

import mesh_helpers as M
from printerpilot_hub.cad import mesh_sandbox as MS
from printerpilot_hub.cad import sandbox as S
from printerpilot_hub.cad.meshwork import MESH_WORDS, MeshWork, MeshWorkError
from printerpilot_hub.library import LibraryStore

from platform_marks import covered_on_windows_by, skip_unless_windows_cad_job

skip_unless_windows_cad_job()
_ok, _why = S.available()
if not _ok:
    if os.environ.get("REQUIRE_CAD") == "1":
        pytest.fail(f"REQUIRE_CAD=1 but the sandbox is unavailable: {_why}", pytrace=False)
    pytest.skip(_why, allow_module_level=True)

JARGON = ("manifold", "non-manifold", "tessell", "b-rep", "winding", "normals", "degenerate", "boolean", "watertight")


@pytest.fixture(scope="module")
def py():
    return M.require_mesh_tools()


@pytest.fixture
def work(tmp_path):
    return tmp_path / "work"


def run(py, work, job, **inputs):
    kw = {k: v for k, v in inputs.items() if k in ("wall_s", "mem_mb", "cpu_s")}
    files = {k: v for k, v in inputs.items() if k not in kw}
    return MS.run_mesh_job(job, files, work_root=work, python=py, **kw)


def leftovers(work):
    return sorted(p.name for p in work.iterdir()) if work.exists() else []


def plain(r):
    text = (r.reason + " " + r.fix).lower()
    assert not [j for j in JARGON if j in text], text
    assert r.reason.endswith(".") and r.fix != "" or r.kind in ("unavailable",), (r.kind, r.reason, r.fix)


@pytest.fixture
def cube_file(tmp_path):
    return M.write_stl(tmp_path / "cube.stl", *M.cube(20.0))


# ------------------------------------------------------------------------------------------------ it works
def test_a_through_hole_removes_the_volume_of_a_hole_and_leaves_a_closed_solid(py, work, cube_file):
    """MUTATION: build the cutter at the wrong size (diameter / 2) or skip the subtraction; the volume and the hole go."""
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 6, "through": True}}, base=cube_file)
    assert r.ok, (r.kind, r.reason)
    facts = M.solid_facts(Path(r.out_path))
    assert facts["closed"] and facts["volume"] > 0                  # a real solid, wound outward
    # 48 flat sides on a 6 mm hole through 20 mm: pi r^2 h with the polygon's area, within 1%
    area = 0.5 * 48 * 3 ** 2 * np.sin(2 * np.pi / 48)
    assert abs((8000.0 - facts["volume"]) - area * 20) < 0.01 * area * 20
    assert r.info["volume_change_mm3"] < 0 and r.info["pieces"] == 1
    r.cleanup()
    assert leftovers(work) == []


def test_a_cut_that_misses_changes_nothing_and_says_so(py, work, cube_file):
    """MUTATION: drop the 'nothing changed' refusal; a copy identical to the original would be saved as if it were work."""
    r = run(py, work, {"op": "cut", "tool": {"shape": "sphere", "diameter_mm": 4}, "at": {"x": 200}}, base=cube_file)
    assert not r.ok and r.kind == "nothing_changed"
    assert "does not touch" in r.reason
    plain(r)
    assert leftovers(work) == []


def test_a_shape_added_on_top_joins_into_one_piece_and_one_set_apart_says_it_is_separate(py, work, cube_file):
    """MUTATION: remove the overlap when resting on top; the box then only touches, and prints as two pieces."""
    tool = {"shape": "box", "width_mm": 8, "depth_mm": 8, "height_mm": 5}
    joined = run(py, work, {"op": "add", "tool": tool, "rest_on": "top"}, base=cube_file)
    assert joined.ok and joined.info["pieces"] == 1 and joined.notes == []
    assert abs(joined.info["size_mm"][2] - (20 + 5 - 0.4)) < 0.01
    apart = run(py, work, {"op": "add", "tool": tool, "at": {"x": 40}}, base=cube_file)
    assert apart.ok and apart.info["pieces"] == 2
    assert any("separate piece" in n for n in apart.notes)
    joined.cleanup(); apart.cleanup()


def test_a_second_mesh_can_be_joined_and_scaled_against_the_first(py, work, cube_file, tmp_path):
    other = M.write_stl(tmp_path / "other.stl", *M.cube(10.0))
    r = run(py, work, {"op": "add", "tool": {"file": "x"}, "rest_on": "top", "tool_scale": 0.5}, base=cube_file, tool=other)
    assert r.ok
    assert abs(r.info["size_mm"][2] - (20 + 5 - 0.4)) < 0.01            # a 10 mm cube at half size is 5 mm tall
    assert r.info["pieces"] == 1
    r.cleanup()


def test_scaling_the_base_keeps_it_standing_where_it_stood(py, work, tmp_path):
    """A 20 mm cube standing 10 mm up and off to one side, doubled: it must grow about the middle of its own footprint (so
    it stays where it was) and not about the origin (which would fling it away).
    MUTATION: scale about the origin in _scale_about_foot."""
    lifted = M.write_stl(tmp_path / "lifted.stl", *M.cube(20.0, at=(100.0, 50.0, 10.0)))
    r = run(py, work, {"op": "add", "tool": {"shape": "sphere", "diameter_mm": 2}, "base_scale": 2.0, "at": {"x": 20}},
            base=lifted)
    assert r.ok
    lo, hi = r.info["bounds_min"], r.info["bounds_max"]
    # the 20 mm cube doubled is 40 mm; the 2 mm ball on its +x face sticks out 1 mm; footprint middle stays at (110, 60), floor at 10
    assert abs(lo[2] - 10) < 0.01 and abs(lo[0] - 90) < 0.01 and abs(hi[0] - 131) < 0.01 and abs(lo[1] - 40) < 0.01
    assert abs(r.info["size_mm"][0] - 41) < 0.01
    r.cleanup()


def test_an_organic_model_of_hundreds_of_thousands_of_triangles_is_cut_and_stays_a_closed_solid(py, work, tmp_path):
    """The case a cube cannot stand in for. 327,680 irregular triangles through the real sandbox.
    MUTATION: make the child close gaps by default or drop triangles before trying; a real model starts failing."""
    v, t = M.organic(7)
    assert len(t) == 327_680
    big = M.write_stl(tmp_path / "organic.stl", v, t)
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 5, "through": True}}, base=big)
    assert r.ok, (r.kind, r.reason)
    facts = M.solid_facts(Path(r.out_path))
    assert facts["closed"] and facts["volume"] > 0 and facts["triangles"] == r.info["triangles"] > 300_000
    assert r.info["volume_change_mm3"] < -100
    r.cleanup()


# ------------------------------------------------------------------------------------------------ unusable models
def test_a_simple_hole_in_the_surface_is_closed_and_the_customer_is_told(py, work, tmp_path):
    """MUTATION: drop the fill_holes fallback; this common, harmless defect then becomes a refusal."""
    v, t = M.cube(20.0)
    torn = M.write_stl(tmp_path / "torn.stl", v, t[2:])             # the two triangles of the bottom face are gone
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 4, "through": True}}, base=torn)
    assert r.ok and any("small gaps" in n and "closed them" in n for n in r.notes)
    assert M.solid_facts(Path(r.out_path))["closed"]
    r.cleanup()


def test_a_model_that_cannot_be_mended_is_refused_in_words_a_person_can_act_on(py, work, tmp_path):
    """A cube with a stray fin glued to one edge puts three triangles on that edge; no gap-filling fixes that.
    MUTATION: let the unmended model through; Manifold then returns an empty solid and the cut 'succeeds' on nothing."""
    v, t = M.cube(20.0)
    v = np.concatenate([v, [[40.0, 10.0, 0.0]]])
    finned = M.write_stl(tmp_path / "finned.stl", v, np.concatenate([t, [[1, 2, 8]]]))
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 4, "through": True}}, base=finned)
    assert not r.ok and r.kind == "not_solid"
    assert "gaps or pinched places" in r.reason and "Try another copy" in r.fix
    plain(r)
    assert leftovers(work) == []


def test_a_flat_sheet_is_not_a_solid(py, work, tmp_path):
    sheet = M.write_stl(tmp_path / "sheet.stl", np.array([[0, 0, 0], [20, 0, 0], [20, 20, 0], [0, 20, 0]], float),
                        np.array([[0, 1, 2], [0, 2, 3]]))
    r = run(py, work, {"op": "cut", "tool": {"shape": "sphere", "diameter_mm": 4}}, base=sheet)
    assert not r.ok and r.kind in ("not_solid", "overlapping")
    plain(r)


def test_an_inside_out_model_is_turned_round_and_the_customer_is_told(py, work, tmp_path):
    v, t = M.cube(20.0)
    inside_out = M.write_stl(tmp_path / "inside_out.stl", v, t[:, ::-1])
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 4, "through": True}}, base=inside_out)
    assert r.ok and any("inside out" in n for n in r.notes)
    assert M.solid_facts(Path(r.out_path))["volume"] > 0
    r.cleanup()


def test_copies_stacked_on_one_spot_are_refused_not_silently_cut(py, work, tmp_path):
    """A real customer file does this (Owl_lanterns_set.3mf). MUTATION: drop the 'bigger than its own box' check."""
    v, t = M.cube(20.0)
    twice = M.write_stl(tmp_path / "twice.stl", np.concatenate([v, v]), np.concatenate([t, t + 8]))
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 4, "through": True}}, base=twice)
    assert not r.ok and r.kind == "overlapping" and "overlap" in r.reason
    plain(r)


@pytest.mark.parametrize("job, word", [({"at": {"x": "left"}}, "position x"), ({"at": {"y": float("inf")}}, "position y"),
                                      ({"at": [1, 2, 3]}, "x, y and z"), ({"rest_on": "side"}, "top of the model")])
def test_a_position_that_makes_no_sense_is_refused_not_quietly_zeroed(py, work, cube_file, job, word):
    """MUTATION: go back to treating a non-number as 0; the shape lands in the middle and the customer is never told."""
    r = run(py, work, {"op": "add", "tool": {"shape": "sphere", "diameter_mm": 3}, **job}, base=cube_file)
    assert not r.ok and r.kind == "bad_request" and word in r.reason
    plain(r)


def test_a_file_that_is_not_a_model_is_refused_plainly(py, work, tmp_path):
    junk = tmp_path / "junk.stl"
    junk.write_bytes(b"this is not a model " * 40)
    r = run(py, work, {"op": "cut", "tool": {"shape": "box", "width_mm": 1, "depth_mm": 1, "height_mm": 1}}, base=junk)
    assert not r.ok and r.kind in ("unreadable", "empty", "damaged")
    plain(r)
    assert leftovers(work) == []


def test_a_model_over_the_triangle_ceiling_is_refused_before_any_work(py, work, tmp_path):
    """MUTATION: remove the ceiling check; a model past it would be handed to the boolean."""
    big = M.write_stl(tmp_path / "ball.stl", *M.organic(5))                # 20,480 triangles
    r = run(py, work, {"op": "cut", "tool": {"shape": "sphere", "diameter_mm": 5}, "max_triangles": 1000}, base=big)
    assert not r.ok and r.kind == "too_detailed" and "20,480" in r.reason and "1,000" in r.reason
    plain(r)


def test_a_job_cannot_raise_the_ceiling(tmp_path):
    """The knob only lowers: asking for ten million must leave the real ceiling in force. Loads the child as a module (it
    needs numpy, trimesh and manifold3d only to RUN, not to import).
    MUTATION: let a job set CEILING above MAX_TRIANGLES."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("mesh_child_probe", MS.CHILD_SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.CEILING[0] == mod.MAX_TRIANGLES == 1_500_000
    for ask in (10_000_000, 1_500_001, True, -5, 0, "9"):
        mod.CEILING[0] = mod.MAX_TRIANGLES
        try:
            mod.run({"op": "nonsense", "max_triangles": ask}, str(tmp_path))
        except mod.Refuse:
            pass
        assert mod.CEILING[0] == mod.MAX_TRIANGLES, ask
    try:
        mod.run({"op": "nonsense", "max_triangles": 1000}, str(tmp_path))
    except mod.Refuse:
        pass
    assert mod.CEILING[0] == 1000


# ------------------------------------------------------------------------------------------------ containment
def test_limits_are_enforced_by_killing_not_asking_and_leave_nothing_behind(py, work, cube_file):
    """The limits are made impossible (the interpreter alone outlasts 0.05 s and outweighs 20 MB), so this asserts the
    MECHANISM and not how fast this box is. MUTATION: remove the kill in the watch loop; the job then completes and fails
    these assertions."""
    job = {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 4, "through": True}}
    t = run(py, work, job, base=cube_file, wall_s=0.05)
    assert not t.ok and t.kind == "timeout" and "stopped" in t.reason
    m = run(py, work, job, base=cube_file, mem_mb=20)
    assert not m.ok and m.kind == "memory" and "memory" in m.reason
    for r in (t, m):
        plain(r)
    assert leftovers(work) == []


def test_it_refuses_to_run_without_the_operating_system_sandbox_and_does_not_fall_back(py, work, cube_file, monkeypatch):
    """MUTATION: delete the available() check in run_mesh_job; the program would then start with no containment at all."""
    started = []
    monkeypatch.setattr(S, "available", lambda: (False, "no sandbox here"))
    monkeypatch.setattr(MS.subprocess, "Popen", lambda *a, **k: started.append(a) or pytest.fail("started uncontained"))
    r = run(py, work, {"op": "cut", "tool": {"shape": "sphere", "diameter_mm": 3}}, base=cube_file)
    assert not r.ok and r.kind == "unavailable" and started == [] and leftovers(work) == []


@covered_on_windows_by("tests/test_cad_sandbox_windows.py::test_mesh_work_starts_inside_the_box_too (the mesh path starts through "
                       "the same Windows launcher as a design: same box, same scrubbed environment)")
def test_it_runs_under_the_very_profile_a_generated_design_runs_under(py, work, cube_file, monkeypatch):
    """No second sandbox: the argv it starts is the one ``sandbox.sandboxed_argv`` builds, with the same profile, started in
    its own process group. MUTATION: build the argv by hand without the profile."""
    seen = {}
    real_argv, real_popen = S.sandboxed_argv, MS.subprocess.Popen
    monkeypatch.setattr(S, "sandboxed_argv", lambda *a, **k: seen.setdefault("argv", real_argv(*a, **k)))
    monkeypatch.setattr(MS.subprocess, "Popen",
                        lambda argv, **k: (seen.update(k=k) if "start_new_session" in k else None) or real_popen(argv, **k))
    r = run(py, work, {"op": "cut", "tool": {"shape": "sphere", "diameter_mm": 8}, "at": {"z": 10}}, base=cube_file)
    assert r.ok
    argv = seen["argv"]
    assert argv[0] == S.SANDBOX_EXEC and S.PROFILE in argv and "-I" in argv
    assert seen["k"]["start_new_session"] is True and seen["k"]["env"]["HOME"] == seen["k"]["cwd"]
    assert "ANTHROPIC_API_KEY" not in seen["k"]["env"] and set(seen["k"]["env"]) <= {
        "PATH", "HOME", "TMPDIR", "XDG_CACHE_HOME", "PYTHONDONTWRITEBYTECODE", "PYTHONNOUSERSITE", "LANG"}
    r.cleanup()


def test_a_generated_design_still_cannot_import_the_mesh_tools():
    """Adding mesh work must not widen what a model-written script may import. MUTATION: add trimesh to ALLOWED_IMPORTS."""
    assert not {"trimesh", "manifold3d", "numpy"} & set(S.ALLOWED_IMPORTS)
    assert S.lint("import trimesh\nresult = None\n") is not None
    assert S.lint("from manifold3d import Manifold\nresult = None\n") is not None


@covered_on_windows_by("scripts/windows_cad_smoke.py sandbox: cannot-write-beside-its-own-work-folder and profile-folder-cannot-be-written "
                       "(real Windows, through the launcher the mesh path uses)")
def test_the_child_cannot_write_outside_its_work_directory(py, work, cube_file, tmp_path):
    """Drives the mesh path's own argv with a program that tries to write beside the work directory: the operating system,
    not the child's good manners, must refuse."""
    outside = tmp_path / "outside.txt"
    probe = work / "probe"
    probe.mkdir(parents=True)
    argv = S.sandboxed_argv(py, str(probe), ["-c", f"open({str(outside)!r}, 'w').write('x')"])
    import subprocess
    p = subprocess.run(argv, cwd=probe, capture_output=True, text=True, timeout=60)
    assert p.returncode != 0 and not outside.exists()


# ------------------------------------------------------------------------------------------------ the service
def library_with(tmp_path, *files):
    lib = LibraryStore(root=tmp_path / "lib", folder=tmp_path / "folder")
    ids = []
    for i, f in enumerate(files):
        staged = lib.staging_dir() / f"{i}.part"
        staged.write_bytes(Path(f).read_bytes())
        view, _ = lib.add({"client_id": f"c{i}", "kind": "file", "filename": Path(f).name, "title": Path(f).stem}, staged,
                          Path(f).name)
        ids.append(view["id"])
    return lib, ids


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


async def test_the_original_is_never_touched_and_the_result_is_a_new_library_file(py, tmp_path, cube_file):
    """MUTATION: write the result over the base's path; the original's hash changes and the library gains no second entry."""
    lib, (mid,) = library_with(tmp_path, cube_file)
    original = lib.list_models()[0]["path"]
    before, mtime = sha(original), os.stat(original).st_mtime_ns
    svc = MeshWork(lib, tmp_path / "w", python=py)
    out = await svc.combine({"op": "cut", "base": {"model": mid},
                             "tool": {"shape": "cylinder", "diameter_mm": 5, "through": True}})
    assert sha(original) == before and os.stat(original).st_mtime_ns == mtime
    models = lib.list_models()
    assert len(models) == 2 and out["model"]["id"] != mid
    new_path = Path(out["model"]["path"])
    assert new_path != Path(original) and new_path.suffix == ".stl" and M.solid_facts(new_path)["closed"]
    assert out["editable"] is False and out["kind"] == "mesh" and out["mesh_note"] == MESH_WORDS
    assert "cannot change its sizes" in MESH_WORDS and "mesh" in MESH_WORDS
    assert "original is untouched" in out["summary"]
    assert out["measured"]["volume_change_mm3"] < 0
    assert leftovers(tmp_path / "w") == []


async def test_a_second_run_with_the_same_name_never_replaces_the_first(py, tmp_path, cube_file):
    lib, (mid,) = library_with(tmp_path, cube_file)
    svc = MeshWork(lib, tmp_path / "w", python=py)
    req = {"op": "cut", "base": {"model": mid}, "tool": {"shape": "sphere", "diameter_mm": 6}, "at": {"z": 10}, "name": "same"}
    a, b = await svc.combine(req), await svc.combine(req)
    assert a["model"]["path"] != b["model"]["path"] and Path(a["model"]["path"]).is_file() and Path(b["model"]["path"]).is_file()


async def test_a_design_from_the_cad_engine_can_be_the_second_shape(py, tmp_path, cube_file):
    small = M.write_stl(tmp_path / "design.stl", *M.cube(6.0))
    lib, (mid,) = library_with(tmp_path, cube_file)
    svc = MeshWork(lib, tmp_path / "w", python=py, design_stl=lambda d, r: small if d == "D1" else pytest.fail(d))
    out = await svc.combine({"op": "add", "base": {"model": mid}, "tool": {"design": "D1"}, "rest_on": "top"})
    assert out["measured"]["pieces"] == 1 and abs(out["measured"]["size_mm"][2] - (20 + 6 - 0.4)) < 0.01


@pytest.mark.parametrize("body, status, words", [
    ({"op": "melt", "tool": {"shape": "box"}}, 422, "cut into the model or add"),
    ({"op": "cut"}, 422, "what to cut with"),
    ({"op": "add", "tool": {"shape": "sphere", "diameter_mm": 4}}, 422, "which model"),
    ({"op": "cut", "base": {"model": "m-nope"}, "tool": {"shape": "sphere", "diameter_mm": 4}}, 404, "cannot find"),
])
async def test_a_bad_request_is_a_plain_sentence_with_a_way_forward(py, tmp_path, cube_file, body, status, words):
    lib, _ = library_with(tmp_path, cube_file)
    svc = MeshWork(lib, tmp_path / "w", python=py)
    with pytest.raises(MeshWorkError) as e:
        await svc.combine(body)
    assert e.value.status == status and words in e.value.reason
    assert e.value.extra["kind"] in ("bad_request", "not_found")
    assert not [j for j in JARGON if j in (e.value.reason + e.value.fix).lower()]


async def test_a_step_file_is_refused_with_the_kinds_that_work(py, tmp_path):
    step = tmp_path / "part.step"
    step.write_text("ISO-10303-21;")
    lib, (mid,) = library_with(tmp_path, step)
    svc = MeshWork(lib, tmp_path / "w", python=py)
    with pytest.raises(MeshWorkError) as e:
        await svc.combine({"op": "cut", "base": {"model": mid}, "tool": {"shape": "sphere", "diameter_mm": 4}})
    assert e.value.status == 422 and "STL and 3MF" in e.value.reason


async def test_only_one_mesh_job_runs_at_a_time(tmp_path, cube_file):
    """MUTATION: remove the lock; two requests then overlap and a big model's 3 GB is doubled."""
    lib, (mid,) = library_with(tmp_path, cube_file)
    state = {"now": 0, "peak": 0}

    async def slow(job, inputs, **kw):
        state["now"] += 1
        state["peak"] = max(state["peak"], state["now"])
        await asyncio.sleep(0.05)
        state["now"] -= 1
        return MS.MeshJobResult(False, "timeout", "Stopped.", "Try less.")

    svc = MeshWork(lib, tmp_path / "w", runner=slow)
    req = {"op": "cut", "base": {"model": mid}, "tool": {"shape": "sphere", "diameter_mm": 4}}
    res = await asyncio.gather(*[svc.combine(req) for _ in range(4)], return_exceptions=True)
    assert all(isinstance(r, MeshWorkError) for r in res) and state["peak"] == 1


async def test_a_missing_design_is_a_plain_not_found(py, tmp_path, cube_file):
    class Gone(Exception):
        status, reason, fix = 404, "No such design.", "Choose another."

    def nope(d, r):
        raise Gone()

    lib, (mid,) = library_with(tmp_path, cube_file)
    svc = MeshWork(lib, tmp_path / "w", python=py, design_stl=nope)
    with pytest.raises(MeshWorkError) as e:
        await svc.combine({"op": "add", "base": {"model": mid}, "tool": {"design": "D9"}})
    assert (e.value.status, e.value.reason, e.value.fix) == (404, "No such design.", "Choose another.")


async def test_a_dropped_request_keeps_the_lock_until_the_job_ends_and_cleans_up_after_it(tmp_path, cube_file):
    """The worker thread cannot be stopped when the phone drops the request. MUTATION: go back to `async with self._lock`
    around the await; the lock is then released at once, a second job starts on top of the first, and the orphaned work
    directory is never removed."""
    lib, (mid,) = library_with(tmp_path, cube_file)
    release, started, cleaned = asyncio.Event(), [], []

    class Done:
        ok, kind, reason, fix, notes, info, out_path = False, "timeout", "Stopped.", "Try less.", [], {}, ""

        def cleanup(self):
            cleaned.append(1)

    async def slow(job, inputs, **kw):
        started.append(1)
        await release.wait()
        return Done()

    svc = MeshWork(lib, tmp_path / "w", runner=slow)
    req = {"op": "cut", "base": {"model": mid}, "tool": {"shape": "sphere", "diameter_mm": 4}}
    first = asyncio.ensure_future(svc.combine(req))
    while not started:
        await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert svc._lock.locked()                                   # the dropped request did NOT free the lock
    second = asyncio.ensure_future(svc.combine(req))
    for _ in range(20):
        await asyncio.sleep(0)
    assert started == [1]                                       # and the second job has not started on top of it
    release.set()
    with pytest.raises(MeshWorkError):
        await second
    assert started == [1, 1] and cleaned == [1] and not svc._lock.locked()


def test_old_work_directories_are_swept_and_fresh_ones_are_not(tmp_path):
    """MUTATION: sweep everything, or nothing."""
    lib = LibraryStore(root=tmp_path / "lib", folder=tmp_path / "f")
    root = tmp_path / "w"
    old, fresh, other = root / "mesh-old", root / "mesh-fresh", root / "keep-me"
    for d in (old, fresh, other):
        d.mkdir(parents=True)
        (d / "x").write_text("x")
    long_ago = time.time() - 7200
    os.utime(old, (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))
    assert MeshWork(lib, root).sweep() == 1
    assert not old.exists() and fresh.exists() and other.exists()


# ------------------------------------------------------------------------------------------------ the route
async def test_the_route_cuts_through_the_real_app_and_needs_a_sign_in(py, isolated_dirs, monkeypatch, cube_file):
    from test_cad_server import StubKernel, make_hub
    monkeypatch.setenv("PRINTERPILOT_CAD_PYTHON", py)
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, StubKernel())
    try:
        lib = c.ctx.library
        staged = lib.staging_dir() / "a.part"
        staged.write_bytes(cube_file.read_bytes())
        view, _ = lib.add({"client_id": "k", "kind": "file", "filename": "cube.stl", "title": "Cube"}, staged, "cube.stl")
        body = {"op": "cut", "base": {"model": view["id"]}, "tool": {"shape": "cylinder", "diameter_mm": 5, "through": True}}
        r = await c.post("/v1/cad/mesh", json=body)
        assert r.status == 401
        r = await c.post("/v1/cad/mesh", json=body, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert j["editable"] is False and Path(j["model"]["path"]).is_file() and j["model"]["id"] != view["id"]
        r = await c.post("/v1/cad/mesh", json={**body, "op": "melt"}, headers=c.h)
        j = await r.json()
        assert r.status == 422 and j["reason"] and j["fix"]
        r = await c.post("/v1/cad/mesh", json={**body, "tool": {"shape": "sphere", "diameter_mm": 3}, "at": {"x": 900}},
                         headers=c.h)
        j = await r.json()
        assert r.status == 422 and j["kind"] == "nothing_changed" and "does not touch" in j["reason"]
        assert c.drv.calls == [] if hasattr(c.drv, "calls") else True            # no printer was addressed
    finally:
        await svc.close()
        await c.close()
        rec.close()


# ------------------------------------------------------------------------------------------------ the customer's own files
REAL = [("Goblet_Base_Meadow_v3.stl", 78_714), ("postandpeg.3mf", 5_294), ("Robin_SUPPORTS_v3.3mf", 999_850),
        ("Three_Stands_Meadow_v3.3mf", 236_142)]


@pytest.mark.parametrize("name, tris", REAL)
def test_real_models_cut_and_join_and_come_back_closed(py, work, name, tris):
    """Real files, not a cube: a 3,9 MB STL, a two-object 3MF, a 99 MB-of-XML 3MF holding a million triangles, a plate of
    three bases. Each must cut, come back a CLOSED solid, and weigh less. MUTATION: make the cutter miss (at x=1e6)."""
    src = M.real_file(name)
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 4, "through": True}}, base=src)
    assert r.ok, (name, r.kind, r.reason)
    facts = M.solid_facts(Path(r.out_path))
    assert facts["closed"] and facts["triangles"] >= tris - 5 and r.info["volume_change_mm3"] < 0
    a = run(py, work, {"op": "add", "tool": {"shape": "box", "width_mm": 6, "depth_mm": 6, "height_mm": 3}, "rest_on": "top"},
            base=src)
    assert a.ok and a.info["volume_change_mm3"] > 0
    r.cleanup(); a.cleanup()


def test_a_real_plate_of_overlapping_copies_is_refused_in_words(py, work):
    """Owl_lanterns_set.3mf: 44 instances whose own mesh is heavier than its bounding box. MUTATION: drop the check."""
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 4, "through": True}},
            base=M.real_file("Owl_lanterns_set.3mf"))
    assert not r.ok and r.kind == "overlapping"
    plain(r)
    assert leftovers(work) == []


@pytest.mark.skipif(os.environ.get("PRINTERPILOT_REAL_ORCA") != "1",
                    reason="set PRINTERPILOT_REAL_ORCA=1 to slice one cut model with the real OrcaSlicer (local CPU only)")
async def test_a_cut_model_survives_a_real_slice(py, work, cube_file):
    from printerpilot_hub.slicer import runner
    from printerpilot_hub.slicer.profiles import ProfileStore
    r = run(py, work, {"op": "cut", "tool": {"shape": "cylinder", "diameter_mm": 6, "through": True}}, base=cube_file)
    assert r.ok
    st = ProfileStore(Path("/Applications/OrcaSlicer.app/Contents/Resources/profiles"))
    sl = await runner.slice(r.out_path, st.resolve("Snapmaker", "machine", "Snapmaker U1 (0.4 nozzle)"),
                            st.resolve("Snapmaker", "process", "0.20 Standard @Snapmaker U1 (0.4 nozzle)"),
                            st.resolve("Snapmaker", "filament", "Snapmaker PLA"), {}, {}, store=st, timeout_s=120)
    assert sl.ok, sl.error
    r.cleanup()


# ------------------------------------------------------------------------------------------------ "not set up here"
# A customer is not a developer and never runs a command. When mesh work cannot run, the words must say what is unavailable and
# who can fix it, must contain no command, and must never say "try again" about something trying again cannot cure.
COMMANDISH = ("pip", "install ", "requirements", "python", "venv", "terminal", "command", "sudo", "`")


def assert_no_command(text):
    low = text.lower()
    assert not [w for w in COMMANDISH if w in low], text
    assert "try again" not in low, text
    assert not [j for j in JARGON if j in low], text


async def test_the_unavailable_message_has_no_command_and_says_who_can_fix_it(tmp_path, cube_file):
    """MUTATION: put the old text back (``pip install -r hub/requirements-cad.txt``); the no-command check names 'pip'."""
    lib, (mid,) = library_with(tmp_path, cube_file)

    async def none_here(job, inputs, **kw):
        return MS.MeshJobResult(False, "unavailable", "Not set up on this Mac yet.", "")

    svc = MeshWork(lib, tmp_path / "w", runner=none_here)
    with pytest.raises(MeshWorkError) as e:
        await svc.combine({"op": "cut", "base": {"model": mid}, "tool": {"shape": "sphere", "diameter_mm": 4}})
    assert e.value.status == 503 and e.value.extra["kind"] == "unavailable"
    assert_no_command(e.value.fix)
    assert "nothing to do in the app" in e.value.fix and "whoever set it up" in e.value.fix
    assert "nothing is wrong with your model" in e.value.fix


async def test_missing_mesh_tools_are_reported_in_plain_words_from_the_real_child(tmp_path, cube_file):
    """The real child, in the real sandbox, under an interpreter that exists but lacks the tools (the hub's own).
    MUTATION: restore 'The mesh tools are not installed on this hub.'; 'on this Mac' goes missing."""
    own = sys.executable
    if M._imports_tools(own):
        pytest.skip("the test interpreter itself has the mesh tools, so it cannot stand in for one that lacks them")
    lib, (mid,) = library_with(tmp_path, cube_file)
    svc = MeshWork(lib, tmp_path / "w", python=own)
    with pytest.raises(MeshWorkError) as e:
        await svc.combine({"op": "cut", "base": {"model": mid}, "tool": {"shape": "sphere", "diameter_mm": 4}})
    assert e.value.extra["kind"] == "unavailable" and "on this Mac" in e.value.reason
    assert_no_command(e.value.reason + " " + e.value.fix)
    assert leftovers(tmp_path / "w") == []


@pytest.mark.parametrize("bad", ["nope/does-not-exist/python", "no-such-interpreter-xyz"])
def test_an_interpreter_that_is_not_there_is_unavailable_not_try_again(bad, work, cube_file, monkeypatch):
    """PRINTERPILOT_CAD_PYTHON naming a missing path used to surface as 'failed before they could report a result. Try again.'
    MUTATION: delete the _runnable() check; the result becomes kind 'crash' with 'Try again.'"""
    monkeypatch.setattr(MS.subprocess, "Popen", lambda *a, **k: pytest.fail("started with no interpreter"))
    r = MS.run_mesh_job({"op": "cut", "tool": {"shape": "sphere", "diameter_mm": 3}}, {"base": cube_file}, work_root=work,
                        python=bad)
    assert not r.ok and r.kind == "unavailable", (r.kind, r.reason)
    assert_no_command(r.reason + " " + r.fix)
    assert leftovers(work) == []


async def test_a_missing_interpreter_reaches_the_customer_as_the_same_plain_message(tmp_path, cube_file):
    lib, (mid,) = library_with(tmp_path, cube_file)
    svc = MeshWork(lib, tmp_path / "w", python=str(tmp_path / "gone" / "python"))
    with pytest.raises(MeshWorkError) as e:
        await svc.combine({"op": "cut", "base": {"model": mid}, "tool": {"shape": "sphere", "diameter_mm": 4}})
    assert e.value.status == 503 and e.value.extra["kind"] == "unavailable"
    assert_no_command(e.value.reason + " " + e.value.fix)
