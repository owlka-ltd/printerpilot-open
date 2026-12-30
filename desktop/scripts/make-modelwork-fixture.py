#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/modelwork_wire.json from the hub's REAL code.

Same discipline as make-slicing-fixture.py: the Rust tests must not check a decoder against the author's picture of
the wire. So nothing the hub SAYS is typed here. Every answer is read off the hub's own routes, served by
`server.build_app` on a test client, with a Library the hub's own `LibraryStore` filled:

  * `GET /v1/library` lists real Library entries, one of which has had its file deleted behind the hub's back;
  * `POST /v1/cad/model/inspect` and `POST /v1/cad/model/edit` run the hub's own `MeshWork`, through the hub's own
    operating-system sandbox and `cad/model_child.py`, on the customer's real garden gnome (the hub's own test
    fixture, `hub/tests/fixtures/cad_import/`), the hub's Hello-Kitty-like 3MF, a plain STL and a 3MF with a hole in it;
  * every refusal is the hub's own sentence for a request that really is refused.

What is typed here, and is therefore a choice and not a measurement: the model file names, the number of the part the
steps address (part 1 of the hub's own test file), and the numbers in the steps (the pencil topper the hub's own tests
reproduce). Not reproducible byte for byte: Library ids and timestamps. No test reads either as a value.

Nothing under ~/.local/share/printerpilot is touched: every directory the hub uses is a throwaway one, set BEFORE the
hub is imported. No printer is contacted (the hub's one printer is the hub's own test fake, mid-print on purpose, and
this script asserts nothing was sent to it). The LIVE hub is never contacted: the routes are served in this process.
Run with the hub's interpreter:

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-modelwork-fixture.py
"""
import asyncio
import json
import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="pp-modelwork-fixture-"))
for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"),
                  ("PRINTERPILOT_CLAUDE_DIR", "claude")):
    (tmp / name).mkdir()
    os.environ[var] = str(tmp / name)
os.environ["PRINTERPILOT_FOLDER_DIR"] = str(tmp / "PrinterPilot")
os.environ["PRINTERPILOT_TRASH_DIR"] = str(tmp / "Trash")
os.environ["PRINTERPILOT_NO_AI_AUTOSETUP"] = "1"

sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "hub" / "tests"))

import pytest  # noqa: E402

from printerpilot_hub.cad import mesh_sandbox as MS  # noqa: E402
from printerpilot_hub.cad import sandbox as S  # noqa: E402

ok, why = S.available()
assert ok, f"the hub's sandbox is not available here, so there is nothing real to record: {why}"

from test_cad_model_import import _cube_mesh_xml, _write_3mf  # noqa: E402
from test_cad_server import StubKernel, make_hub  # noqa: E402

FIX = ROOT / "hub" / "tests" / "fixtures" / "cad_import"
BODY = "Lebkuchenmann v4-SOLID-1"
# The pencil topper the hub's own reachable tests make by hand: stretch the body to 18 mm (brown = extruder 2), cut a hex hole.
# The part is addressed by its NUMBER, which is how the Mac app addresses it (the hub takes a name or a 1-based number).
STRETCH = {"op": "scale", "part": 1, "axis": "z", "to_size_mm": 18.0, "stretch_extruder": 2}
HEX = {"op": "hole", "part": 1, "axis": "y", "at": [128.0, 9.0], "shape": "hex", "size_mm": 7.8, "end_mm": 133.8709}


def add(lib, src, name, title):
    staged = lib.staging_dir() / f"{name}.part"
    staged.write_bytes(Path(src).read_bytes())
    view, _ = lib.add({"client_id": f"fx-{name}", "kind": "file", "filename": name, "title": title}, staged, name)
    return view


async def main() -> dict:
    mp = pytest.MonkeyPatch()
    c, rec, svc = await make_hub(tmp, mp, StubKernel())
    lib = c.ctx.library
    h = c.h
    out: dict = {}

    async def post(path, body, headers=True):
        r = await c.post(path, json=body, headers=h if headers else None)
        try:
            b = await r.json()
        except Exception:
            b = None
        return {"status": r.status, "body": b, "request": body}

    # ---- the Library: real entries of every kind this screen has to tell apart
    stl = tmp / "cube.stl"
    tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 10, 0, 0, 0, 10, 0, 0)
    stl.write_bytes(b"\0" * 80 + struct.pack("<I", 1) + tri)
    gcode = tmp / "plate.gcode"
    gcode.write_text("; a file the printer can take\nG28\n")
    gone = tmp / "gone.3mf"
    gone.write_bytes((FIX / "cat_like.3mf").read_bytes())
    open_top = _write_3mf(tmp / "open-top.3mf", mesh=_cube_mesh_xml(open_top=True))
    ginger = add(lib, FIX / "gardengnome.3mf", "gardengnome.3mf", "Garden gnome")
    kitty = add(lib, FIX / "cat_like.3mf", "cat_like.3mf", "Kitty key ring")
    cube = add(lib, stl, "cube.stl", "Little cube")
    opened = add(lib, open_top, "open-top.3mf", "Cube with a hole in its lid")
    code = add(lib, gcode, "plate.gcode", "Sliced plate")
    vanished = add(lib, gone, "gone.3mf", "Model whose file is gone")
    os.unlink(vanished["path"])
    ids = {"ginger": ginger["id"], "kitty": kitty["id"], "stl": cube["id"], "open": opened["id"], "gcode": code["id"],
           "gone": vanished["id"]}
    out["ids"] = ids
    r = await c.get("/v1/library", headers=h)
    out["library"] = {"status": r.status, "body": await r.json()}
    assert r.status == 200 and len(out["library"]["body"]["items"]) == 6

    # ---- inspect: what is in each model
    out["inspect"] = {}
    for name in ("ginger", "kitty", "stl", "open"):
        out["inspect"][name] = await post("/v1/cad/model/inspect", {"base": {"model": ids[name]}})
        assert out["inspect"][name]["status"] == 200, (name, out["inspect"][name])
    assert out["inspect"]["open"]["body"]["report"]["all_watertight"] is False
    out["inspect_object_frame"] = await post("/v1/cad/model/inspect", {"base": {"model": ids["kitty"]}, "frame": "object"})
    assert out["inspect_object_frame"]["status"] == 200

    # ---- inspect refusals, in the hub's own words
    out["inspect_refused"] = {
        "unknown_model": await post("/v1/cad/model/inspect", {"base": {"model": "m-nope"}}),
        "not_a_mesh": await post("/v1/cad/model/inspect", {"base": {"model": ids["gcode"]}}),
        "file_gone": await post("/v1/cad/model/inspect", {"base": {"model": ids["gone"]}}),
        "no_model_named": await post("/v1/cad/model/inspect", {"base": {}}),
        "no_token": await post("/v1/cad/model/inspect", {"base": {"model": ids["kitty"]}}, headers=False),
    }
    for k, v in out["inspect_refused"].items():
        assert v["status"] in (401, 404, 422), (k, v)

    # a job that overruns its limit, and a machine with no operating-system sandbox: the hub's own typed answers
    real = MS.run_mesh_job
    mp.setattr(MS, "run_mesh_job", lambda job, inputs, **kw: real(job, inputs, **{**kw, "wall_s": 0.05}))
    out["inspect_refused"]["timeout"] = await post("/v1/cad/model/inspect", {"base": {"model": ids["ginger"]}})
    assert out["inspect_refused"]["timeout"]["body"]["kind"] == "timeout"
    mp.setattr(MS, "run_mesh_job", real)
    real_available = S.available
    mp.setattr(S, "available", lambda: (False, "no sandbox on this machine"))        # the hub's own typed 503
    out["inspect_refused"]["unavailable"] = await post("/v1/cad/model/inspect", {"base": {"model": ids["kitty"]}})
    assert out["inspect_refused"]["unavailable"]["status"] == 503, out["inspect_refused"]["unavailable"]
    mp.setattr(S, "available", real_available)

    # ---- edit: the pencil topper, stage by stage, and what the hub refuses
    base = {"base": {"model": ids["ginger"]}}
    before = len(lib.list_models())
    out["edit"] = {
        "topper": await post("/v1/cad/model/edit", {**base, "steps": [STRETCH, HEX], "name": "Pencil topper"}),
        "stretch_only": await post("/v1/cad/model/edit", {**base, "steps": [STRETCH]}),
        "second_stretch_zone": await post("/v1/cad/model/edit", {**base, "steps": [{"op": "scale", "part": 2, "axis": "z", "factor": 1.5, "zone": "uniform"}]}),
    }
    for k, v in out["edit"].items():
        assert v["status"] == 201, (k, v)
    assert len(lib.list_models()) == before + 3
    hole_low = {**HEX, "at": [128.0, 1.7], "size_mm": 3.0, "end_mm": 120.0, "wall_extruder": 2}
    out["edit_refused"] = {
        "hole_wider_than_part": await post("/v1/cad/model/edit", {**base, "steps": [HEX]}),
        "band_through_hole": await post("/v1/cad/model/edit", {**base, "steps": [{**hole_low, "at": [128.0, 4.0]}, STRETCH]}),
        "centre_off_part": await post("/v1/cad/model/edit", {**base, "steps": [{"op": "hole", "part": 1, "axis": "y", "at": [900.0, 900.0], "size_mm": 7.8, "depth_mm": 5}]}),
        "no_such_part": await post("/v1/cad/model/edit", {**base, "steps": [{**STRETCH, "part": "nope"}]}),
        "stl": await post("/v1/cad/model/edit", {"base": {"model": ids["stl"]}, "steps": [STRETCH]}),
        "unknown_model": await post("/v1/cad/model/edit", {"base": {"model": "m-nope"}, "steps": [STRETCH]}),
        "empty_steps": await post("/v1/cad/model/edit", {**base, "steps": []}),
        "too_many_steps": await post("/v1/cad/model/edit", {**base, "steps": [STRETCH] * 9}),
        "both_depth_and_end": await post("/v1/cad/model/edit", {**base, "steps": [{**HEX, "depth_mm": 3}]}),
    }
    for k, v in out["edit_refused"].items():
        assert v["status"] in (404, 422), (k, v)
    assert out["edit_refused"]["band_through_hole"]["body"]["kind"] == "refused"
    assert len(lib.list_models()) == before + 3, "a refusal must add nothing to the Library"
    # the Library as it stands after the edits, so the screen can be shown refreshing
    r = await c.get("/v1/library", headers=h)
    out["library_after"] = {"status": r.status, "body": await r.json()}

    assert not c.drv.__dict__.get("calls"), "something addressed the printer"
    await svc.close()
    await c.close()
    rec.close()
    mp.undo()
    return out


out = asyncio.run(main())
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "modelwork_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print("wrote", dest, dest.stat().st_size, "bytes | inspected:", ", ".join(out["inspect"]), "| edits:", ", ".join(out["edit"]),
      "| refusals:", len(out["inspect_refused"]) + len(out["edit_refused"]))
