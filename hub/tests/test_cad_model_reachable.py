"""The model verbs (read a multi-part 3MF, stretch a part, cut a hole) are REACHABLE: a caller who POSTs to the hub gets a new
Library model back.

Why this file exists. ``model_import`` / ``model_edit`` / ``model_hole`` were merged, tested and wired to nothing: the only files
that referenced them were each other. A unit test of a verb cannot notice that, so every test here goes in at the ROUTE a phone
would call, with the customer's real gardengnome-man file in the Library, through the real operating-system sandbox, and
asserts that a result ARRIVES (a new file in the Library, read back from disk).

THREAT MODEL (``cad/model_child.py``): ordinary mistakes and damaged downloads. The sandbox is there so a huge or damaged file
cannot hang or balloon the hub, not to stop a hostile file.

Interpreter: the hub's own (``hub/.venv/bin/python``). No numpy, trimesh or CAD kernel is needed or used.
"""
import hashlib
import os
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.cad import mesh_sandbox as MS
from printerpilot_hub.cad import sandbox as S
from printerpilot_hub.cad.meshwork import MeshWork, MeshWorkError, _check_steps, _model_support
from printerpilot_hub.cad.model_import import load_model

from platform_marks import skip_unless_windows_cad_job

skip_unless_windows_cad_job()
_ok, _why = S.available()
if not _ok:
    if os.environ.get("REQUIRE_CAD") == "1":
        pytest.fail(f"REQUIRE_CAD=1 but the sandbox is unavailable: {_why}", pytrace=False)
    pytest.skip(_why, allow_module_level=True)

FIX = Path(__file__).parent / "fixtures" / "cad_import"
GINGER, TOPPER = FIX / "gardengnome.3mf", FIX / "gardengnome_PENCIL_TOPPER_v4_FINAL_18mm.3mf"
BODY = "Lebkuchenmann v4-SOLID-1"
HAND_BROWN_PLATE_MM2 = 18439.75            # the hand-made topper's brown surface area (re-read from TOPPER below)
STEPS = [{"op": "scale", "part": BODY, "axis": "z", "to_size_mm": 18, "stretch_extruder": 2},
         {"op": "hole", "part": BODY, "axis": "y", "at": [128.0, 9.0], "shape": "hex", "size_mm": 7.8, "end_mm": 133.8709}]


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


async def make(isolated_dirs, monkeypatch, src=GINGER, name="gardengnome.3mf"):
    from test_cad_server import StubKernel, make_hub
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, StubKernel())
    lib = c.ctx.library
    staged = lib.staging_dir() / "a.part"
    staged.write_bytes(Path(src).read_bytes())
    view, _ = lib.add({"client_id": "g", "kind": "file", "filename": name, "title": "Gardengnome"}, staged, name)
    return c, rec, svc, view


async def close(c, rec, svc):
    await svc.close()
    await c.close()
    rec.close()


def brown_plate(report):
    return report["parts"][0]["colours_used"]["2"]["area_plate_mm2"]


# ------------------------------------------------------------------------------------------------ reachable, end to end
async def test_the_edit_route_stretches_and_cuts_the_real_file_and_a_new_model_arrives(isolated_dirs, monkeypatch):
    """The whole point. MUTATION: remove the route registration, or the call to ``edit`` -> 404/500; make ``edit`` skip the
    Library add -> no new model; make the child skip ``cut_hole`` -> the brown area is not the hand-made number."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        before_hash, before_models = sha(view["path"]), len(c.ctx.library.list_models())
        assert (await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": STEPS})).status == 401
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": STEPS, "name": "Pencil topper"},
                         headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        new = j["model"]
        assert new["id"] != view["id"] and Path(new["path"]).is_file() and Path(new["path"]).suffix == ".3mf"
        assert len(c.ctx.library.list_models()) == before_models + 1
        assert sha(view["path"]) == before_hash                                   # the original was not touched
        # what the route SAID is what the FILE IT SAVED holds: read the saved file back with the loader, from disk
        saved = load_model(new["path"]).report()
        assert saved["part_count"] == 15 and saved["all_watertight"]
        assert brown_plate(saved) == pytest.approx(HAND_BROWN_PLATE_MM2, abs=0.01)           # the hand-made file's number
        assert brown_plate(j["report"]) == pytest.approx(brown_plate(saved), abs=1e-9)
        assert brown_plate(load_model(TOPPER).report()) == HAND_BROWN_PLATE_MM2                # and that IS the hand-made number
        assert [s["op"] for s in j["steps"]] == ["scale", "hole"]
        assert j["steps"][1]["volume_removed_plate_mm3"] > 0 and j["steps"][0]["moved"]       # decorations rode up
        assert j["frame"] == "plate" and "untouched" in j["summary"]
        # the saved file is a valid zip whose 15 meshes are all still there
        with zipfile.ZipFile(new["path"]) as z:
            assert z.testzip() is None
        # no printer was addressed and no work directory was left behind
        assert c.drv.calls == [] if hasattr(c.drv, "calls") else True
        assert not list((isolated_dirs / "data" / "cad" / "mesh-work").glob("mesh-*"))
    finally:
        await close(c, rec, svc)


async def test_the_inspect_route_reads_the_real_file(isolated_dirs, monkeypatch):
    """MUTATION: route ``inspect`` to ``edit``'s handler, or return an empty report."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        assert (await c.post("/v1/cad/model/inspect", json={"base": {"model": view["id"]}})).status == 401
        r = await c.post("/v1/cad/model/inspect", json={"base": {"model": view["id"]}}, headers=c.h)
        j = await r.json()
        assert r.status == 200, j
        assert j["report"]["part_count"] == 15 and j["report"]["all_watertight"] is True
        assert j["report"]["file"] == view["name"] and "15 parts" in j["summary"]
        assert j["report"]["parts"][0]["name"] == BODY
        assert len(c.ctx.library.list_models()) == 1                              # reading adds nothing
    finally:
        await close(c, rec, svc)


async def test_a_second_step_sees_the_first(isolated_dirs, monkeypatch):
    """Measured: the hole alone is REFUSED on the unstretched body (it is wider than the body is there), and the same hole after
    the stretch is cut. So the hole only succeeds if it is cut into what the stretch left. MUTATION: run every step against the
    original model (``current = model`` in the child's loop) -> the two-step request is refused."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        alone = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": STEPS[1:]}, headers=c.h)
        j = await alone.json()
        assert alone.status == 422 and j["kind"] == "refused" and "wider" in j["reason"], j
        both = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": STEPS}, headers=c.h)
        assert both.status == 201
        assert brown_plate((await both.json())["report"]) == pytest.approx(HAND_BROWN_PLATE_MM2, abs=0.01)
    finally:
        await close(c, rec, svc)


# ------------------------------------------------------------------------------------------------ the sandbox
async def test_the_model_job_runs_inside_the_operating_system_sandbox(isolated_dirs, monkeypatch):
    """The input is an untrusted file parsed in Python in memory. MUTATION: run the child with a bare Popen instead of
    ``sandboxed_argv`` -> the spy sees nothing."""
    seen = []
    real = S.sandboxed_argv

    def spy(python, work, inner):
        seen.append([os.path.basename(x) for x in inner])
        return real(python, work, inner)

    monkeypatch.setattr(S, "sandboxed_argv", spy)
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        r = await c.post("/v1/cad/model/inspect", json={"base": {"model": view["id"]}}, headers=c.h)
        assert r.status == 200
        assert seen and seen[0][0] == "model_child.py"
    finally:
        await close(c, rec, svc)


async def test_a_model_job_that_overruns_its_limit_is_stopped_and_says_so(isolated_dirs, monkeypatch):
    """The sandbox's watch applies to model jobs. MUTATION: do not pass wall_s through / ignore the watch -> the job succeeds."""
    real = MS.run_mesh_job
    monkeypatch.setattr(MS, "run_mesh_job", lambda job, inputs, **kw: real(job, inputs, **{**kw, "wall_s": 0.05}))
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        r = await c.post("/v1/cad/model/inspect", json={"base": {"model": view["id"]}}, headers=c.h)
        j = await r.json()
        assert r.status == 422 and j["kind"] == "timeout" and j["reason"] and j["fix"], j
        assert not list((isolated_dirs / "data" / "cad" / "mesh-work").glob("mesh-*"))
    finally:
        await close(c, rec, svc)


async def test_model_work_does_not_need_the_cad_kernel_but_mesh_work_still_does(isolated_dirs, monkeypatch):
    """The verbs are standard-library only, so a Mac with no design engine installed can still use them. NO interpreter override
    and NO kernel anywhere (the data dir is empty and the hub's own environment is made to carry none), so the 503 on the mesh
    route can only come from the kernel check in ``run_mesh_job``. MUTATION: replace that check with ``if False:`` -> the mesh
    call is no longer refused as unavailable; pass ``needs_kernel=True`` for model jobs -> the inspect call is refused."""
    from printerpilot_hub.cad import kernel_pack
    monkeypatch.delenv("PRINTERPILOT_CAD_PYTHON", raising=False)
    monkeypatch.setattr(kernel_pack, "hub_env_kernel_version", lambda: None)
    started = []
    real_argv = S.sandboxed_argv
    monkeypatch.setattr(S, "sandboxed_argv", lambda *a, **k: (started.append(1), real_argv(*a, **k))[1])
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        assert kernel_pack.unavailable() is not None                       # precondition: there really is no kernel here
        r = await c.post("/v1/cad/model/inspect", json={"base": {"model": view["id"]}}, headers=c.h)
        assert r.status == 200, await r.json()
        r = await c.post("/v1/cad/mesh", headers=c.h, json={"op": "cut", "base": {"model": view["id"]},
                                                            "tool": {"shape": "sphere", "diameter_mm": 3}})
        j = await r.json()
        assert r.status == 503 and j["kind"] == "unavailable", j
        # Without the kernel check the job would still START (in the hub's own interpreter) and fail later with the child's
        # own "unavailable" -- the same status and kind. So pin WHO refused: the kernel check's sentence, and no sandbox started.
        assert j["reason"] == kernel_pack.unavailable().reason
        assert len(started) == 1                                           # the inspect above started one; the mesh call none
    finally:
        await close(c, rec, svc)


async def test_a_hole_then_a_stretch_of_another_part_keeps_the_hole(isolated_dirs, monkeypatch):
    """Order the other way round: a stretch must be applied to what the hole left. (Stretching the SAME part after a hole is covered by
    ``test_stretching_a_part_after_cutting_a_hole_in_it_saves_a_file_that_reloads``.) MUTATION: ``scale_part(model, ...)`` instead of the model the hole
    left, in the child's loop -> the stretch is applied to the original, the hole is silently lost, and the body keeps its
    pre-hole triangle count."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        small = {"op": "hole", "part": BODY, "axis": "y", "at": [128.0, 5.0], "shape": "hex", "size_mm": 3.0, "depth_mm": 4}
        other = {"op": "scale", "part": 2, "axis": "z", "factor": 1.5, "zone": "uniform"}
        base = {"base": {"model": view["id"]}}
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": [small, other]}, headers=c.h)
        both = await r.json()
        assert r.status == 201, both
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": [other]}, headers=c.h)
        stretch_only = await r.json()
        assert r.status == 201, stretch_only
        assert [s["op"] for s in both["steps"]] == ["hole", "scale"]
        assert both["report"]["parts"][0]["triangles"] > stretch_only["report"]["parts"][0]["triangles"]   # the hole is still there
        assert both["report"]["parts"][1]["bbox_plate_mm"] == stretch_only["report"]["parts"][1]["bbox_plate_mm"]   # and the stretch happened
        assert both["report"]["all_watertight"] is True
    finally:
        await close(c, rec, svc)


async def test_two_stretches_in_a_row_both_apply(isolated_dirs, monkeypatch):
    """Measured: ``scale_part`` takes a model, not a previous result, so a second stretch (or a stretch after a hole) used to
    crash the child with an AttributeError -> 500 "something unexpected". MUTATION: pass the previous result straight in ->
    the first assertion is a 500. (The second half of this test used to pin that stretching a holed part is REFUSED. That case
    now succeeds and has moved to the next test.)"""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        base = {"base": {"model": view["id"]}}
        one = {"op": "scale", "part": 2, "axis": "z", "factor": 1.5, "zone": "uniform"}
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": [one]}, headers=c.h)
        once = await r.json()
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": [one, {**one, "axis": "x", "factor": 1.1}]}, headers=c.h)
        twice = await r.json()
        assert r.status == 201, twice
        assert twice["report"]["parts"][1]["bbox_plate_mm"]["size"][2] == once["report"]["parts"][1]["bbox_plate_mm"]["size"][2]
        assert twice["report"]["parts"][1]["bbox_plate_mm"]["size"][0] > once["report"]["parts"][1]["bbox_plate_mm"]["size"][0]
    finally:
        await close(c, rec, svc)


async def test_stretching_a_part_after_cutting_a_hole_in_it_saves_a_file_that_reloads(isolated_dirs, monkeypatch):
    """The case the child used to refuse ("put the stretch before the hole"). Hole first, then the SAME part stretched, through the
    real route and sandbox; the answer is read back from the file on disk. The hole (3 mm hex, 1.7 mm up, walls brown) lies below
    the stretched band, so the result must equal the measured stretch-then-hole file: brown 17,478.36 mm2 on the plate, against
    17,068.08 for the stretch alone. MUTATION: restore the child's same-part guard -> 422 "already has a hole"; drop ``origin``
    in ``scale_part`` -> the child cannot write the file."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        base = {"base": {"model": view["id"]}}
        hole = {"op": "hole", "part": BODY, "axis": "y", "at": [128.0, 1.7], "shape": "hex", "size_mm": 3.0, "end_mm": 120.0, "wall_extruder": 2}
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": [hole, STEPS[0]]}, headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert [s["op"] for s in j["steps"]] == ["hole", "scale"]
        w = load_model(j["model"]["path"]).report()
        assert w["all_watertight"] and w["part_count"] == 15
        assert brown_plate(w) == pytest.approx(17478.36, abs=0.01) and brown_plate(j["report"]) == pytest.approx(brown_plate(w), abs=1e-9)
        assert w["parts"][0]["bbox_plate_mm"]["size"][2] == pytest.approx(18.0, abs=1e-6)
        # and a stretch band that runs through the hole is refused for the auto choice in plain words, nothing saved
        before = len(c.ctx.library.list_models())
        through = {**hole, "at": [128.0, 4.0]}
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": [through, STEPS[0]]}, headers=c.h)
        k = await r.json()
        assert r.status == 422 and k["kind"] == "refused" and "A hole cut into it counts as detail" in k["reason"] and "zone=(low, high)" in k["reason"], k
        assert len(c.ctx.library.list_models()) == before
    finally:
        await close(c, rec, svc)


def test_every_verb_the_child_imports_is_shipped_into_the_sandbox():
    """MUTATION: drop one of the seven modules from the support list -> the child cannot import it (also caught end to end above).
    ``model_paint`` was missing on the integration branch: ``model_hole`` imports it, so EVERY model edit crashed in the sandbox
    ("something unexpected") while the verbs' own tests, which import in-process, stayed green. So the check below follows the
    relative imports of every shipped module rather than trusting a list written by hand."""
    import re
    names = sorted(_model_support())
    assert names == ["ppcad/__init__.py", "ppcad/model_edit.py", "ppcad/model_emboss.py", "ppcad/model_hole.py",
                     "ppcad/model_import.py", "ppcad/model_paint.py", "ppcad/model_preview.py", "ppcad/model_split.py",
                     "ppcad/model_transform.py"]
    assert all(p.is_file() for p in _model_support().values())
    shipped = {Path(n).stem for n in names}
    for n, p in _model_support().items():
        for m in re.finditer(r"^\s*from \.(\w+) import|^\s*from \. import (\w+)", p.read_text(), re.M):
            dep = m.group(1) or m.group(2)
            assert dep in shipped, f"{n} imports {dep}, which the sandbox is not given"


# ------------------------------------------------------------------------------------------------ refusals
async def test_refusals_are_plain_sentences_and_add_nothing_to_the_library(isolated_dirs, monkeypatch):
    """MUTATION: add the model to the Library before the child answers -> the count goes up on a refusal."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        n = len(c.ctx.library.list_models())
        base = {"base": {"model": view["id"]}}
        # the verb itself refuses: a hole centred off the part
        off = [{"op": "hole", "part": BODY, "axis": "y", "at": [900.0, 900.0], "size_mm": 7.8, "depth_mm": 5}]
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": off}, headers=c.h)
        j = await r.json()
        assert r.status == 422 and j["kind"] == "refused" and j["reason"].endswith(".") and "untouched" in j["fix"], j
        # a part that does not exist
        r = await c.post("/v1/cad/model/edit", json={**base, "steps": [{**STEPS[0], "part": "nope"}]}, headers=c.h)
        assert r.status == 422 and (await r.json())["kind"] == "refused"
        # request shape mistakes never reach the sandbox
        for bad in ([], [{"op": "melt"}], [{**STEPS[0], "to_size_mm": float("nan")}], [{**STEPS[0], "part": True}],
                    [{**STEPS[0], "colour": "red"}], [{"op": "hole", "part": BODY, "axis": "y"}]):
            r = await c.post("/v1/cad/model/edit", json={**base, "steps": bad}, headers=c.h)
            assert r.status == 422, bad
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": "m-nope"}, "steps": STEPS}, headers=c.h)
        assert r.status == 404
        assert len(c.ctx.library.list_models()) == n
    finally:
        await close(c, rec, svc)


async def test_an_stl_can_be_read_but_not_edited(isolated_dirs, monkeypatch, tmp_path):
    """An STL has no parts or colours to keep. MUTATION: drop the suffix check -> the edit runs and fails late in the child."""
    import struct
    tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 10, 0, 0, 0, 10, 0, 0)
    stl = tmp_path / "t.stl"
    stl.write_bytes(b"\0" * 80 + struct.pack("<I", 1) + tri)
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, src=stl, name="t.stl")
    try:
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": STEPS}, headers=c.h)
        j = await r.json()
        assert r.status == 422 and "3MF" in j["reason"], j
        r = await c.post("/v1/cad/model/inspect", json={"base": {"model": view["id"]}}, headers=c.h)
        assert r.status == 200
    finally:
        await close(c, rec, svc)


def test_check_steps_accepts_the_documented_shapes_and_nothing_else():
    assert _check_steps(STEPS) == STEPS
    assert _check_steps([{"op": "scale", "part": 1, "axis": "z", "factor": 1.5, "zone": [1, 2]}])
    for bad in (None, "x", [], [1], [{"op": "scale", "part": "", "axis": "z"}], [{**STEPS[0], "zone": [1]}],
                [{**STEPS[1], "at": [1]}], [{**STEPS[1], "shape": 3}], [{**STEPS[0], "to_size_mm": float("nan")}],
                [{**STEPS[0], "factor": float("inf")}], [{**STEPS[0]}] * 9):
        with pytest.raises(MeshWorkError):
            _check_steps(bad)


# ------------------------------------------------------------------------------------------------ the hub's own voice
# The Mac screen quotes these sentences to the customer whole, so a sentence that names the sandbox's scratch files
# ("base.3mf", "out.3mf") or reads "Say which model the model to look at is." is a bad sentence in front of a person.
SCRATCH = ("base.3mf", "base.stl", "out.3mf")


def test_the_no_model_named_refusal_reads_as_a_sentence():
    """MUTATION: put ``what`` back inside "Say which model ___ is." -> 'Say which model the model to look at is.'"""
    say = MeshWork._say_which
    assert say("the model to look at") == "Say which model to look at."
    assert say("the model to change") == "Say which model to change."
    assert say("the second shape") == "Say which model to use as the second shape."


async def test_asking_for_no_model_on_each_route_gets_a_sentence_and_the_way_forward(isolated_dirs, monkeypatch):
    """MUTATION: as above, through the real routes."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        for route, body, said in (("inspect", {}, "Say which model to look at."),
                                  ("inspect", {"base": "gardengnome"}, "Say which model to look at."),
                                  ("edit", {"steps": STEPS}, "Say which model to change.")):
            r = await c.post(f"/v1/cad/model/{route}", json=body, headers=c.h)
            j = await r.json()
            assert r.status == 422 and j["reason"] == said, j
            assert "id from your Library" in j["fix"], j
    finally:
        await close(c, rec, svc)


async def test_the_inspect_summary_names_the_model_not_the_scratch_file(isolated_dirs, monkeypatch):
    """MUTATION: drop ``label`` from the inspect job in ``MeshWork.inspect`` -> the summary opens with 'base.3mf'."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        r = await c.post("/v1/cad/model/inspect", json={"base": {"model": view["id"]}}, headers=c.h)
        j = await r.json()
        assert view["name"] == "Gardengnome"
        assert j["summary"].startswith("Gardengnome (as it sits on the plate): 15 parts"), j["summary"]
        assert not [s for s in SCRATCH if s in j["summary"]]
    finally:
        await close(c, rec, svc)


async def test_the_edit_summary_names_the_new_model_not_the_scratch_file(isolated_dirs, monkeypatch):
    """MUTATION: drop ``out_label`` from the edit job -> the second sentence opens with 'out.3mf'."""
    c, rec, svc, view = await make(isolated_dirs, monkeypatch)
    try:
        r = await c.post("/v1/cad/model/edit", json={"base": {"model": view["id"]}, "steps": STEPS[:1], "name": "Pencil topper"},
                         headers=c.h)
        j = await r.json()
        assert r.status == 201, j
        assert j["summary"].startswith("I changed Gardengnome and saved the result")
        assert "Pencil topper (as it sits on the plate): 15 parts" in j["summary"], j["summary"]
        assert not [s for s in SCRATCH if s in j["summary"]]
    finally:
        await close(c, rec, svc)


async def test_a_damaged_file_is_refused_by_its_own_name_not_the_scratch_name(isolated_dirs, monkeypatch, tmp_path):
    """MUTATION: drop ``_named`` from the refusal in ``model_child.run`` -> 'base.stl is not a readable STL file'."""
    junk = tmp_path / "broken.stl"
    junk.write_bytes(b"this is not a model at all, just words " * 4)
    c, rec, svc, view = await make(isolated_dirs, monkeypatch, src=junk, name="broken.stl")
    try:
        for route, body in (("inspect", {}), ("edit", {"steps": STEPS})):
            r = await c.post(f"/v1/cad/model/{route}", json={"base": {"model": view["id"]}, **body}, headers=c.h)
            j = await r.json()
            assert r.status == 422, j
            # inspect reads it and says why it cannot; edit is refused earlier (an STL has no parts to keep)
            if route == "inspect":
                assert j["reason"].startswith("Gardengnome is not a readable STL"), j["reason"]
            assert not [s for s in SCRATCH if s in j["reason"] + j["fix"]], j
    finally:
        await close(c, rec, svc)
