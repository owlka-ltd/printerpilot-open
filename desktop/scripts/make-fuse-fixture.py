#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/fuse_wire.json from the hub's REAL fuse code.

Same discipline as make-modelwork-fixture.py: nothing the hub SAYS is typed here. Every answer is what
`printerpilot_hub.fuse.service.inspect` / `.fix` return (the `/v1/fuse/*` routes do `web.json_response` of exactly these
dicts), run on 3MFs built by the hub's own test helper (`hub/tests/fuse_helpers.py`), and the refusals are the hub's own
`server._model_path` sentences. What is typed is a choice, not a measurement: the toy models, and a stand-in fusing kernel
(the hub's own test double) because the real one needs a CAD sandbox; the kernel only decides geometry, never wording.
G-code for the "verified" shapes is the hub's own test generator. No printer, no live hub, no slicer is contacted.
Run with the hub's interpreter:

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-fuse-fixture.py
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="pp-fuse-fixture-"))
for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"), ("PRINTERPILOT_CLAUDE_DIR", "claude")):
    (tmp / name).mkdir()
    os.environ[var] = str(tmp / name)
sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "hub" / "tests"))

from fuse_helpers import box, gcode, row_of_boxes, square_loop, write_bambu_3mf  # noqa: E402
from printerpilot_hub.fuse import service  # noqa: E402
from printerpilot_hub import server  # noqa: E402


def fake_kernel(request):
    out = []
    for b in request["bodies"]:
        vs = [v for m in b["meshes"] for v in m["v"]]
        lo = [min(v[i] for v in vs) for i in range(3)]
        hi = [max(v[i] for v in vs) for i in range(3)]
        v, t = box(*lo, *hi)
        out.append({"id": b["id"], "ok": True, "solids_in": len(b["meshes"]), "solids_out": 1, "volume_in": 1.0, "volume_out": 1.0,
                    "v": [list(x) for x in v], "f": [list(x) for x in t]})
    return {"ok": True, "bodies": out}


def gfile(name, loops, layers=6):
    runs = [("Outer wall", sum((square_loop(i * 6, 0, 4) for i in range(loops)), []))]
    p = tmp / name
    p.write_text(gcode([runs] * layers))
    return p


def toy(name, n=6):
    return write_bambu_3mf(tmp / name, [{"id": "10", "name": "Toy", "parts": [
        {"mesh": m, "extruder": 9} for m in row_of_boxes(n, gap=0.3)] + [{"mesh": box(0, 20, -3, 30, 30, 0), "extruder": 2}]}])


async def main():
    out = {}
    a = toy("toy.3mf")
    out["inspect_needed"] = await service.inspect(str(a))
    small = write_bambu_3mf(tmp / "small.3mf", [{"id": "10", "parts": [{"mesh": m, "extruder": 9} for m in row_of_boxes(3, gap=0.3)]}])
    out["inspect_not_needed"] = await service.inspect(str(small))
    bad = tmp / "bad.3mf"
    bad.write_bytes(b"nope")
    out["inspect_unreadable"] = await service.inspect(str(bad))

    out["apply_unchecked"] = await service.fix(str(a), tmp / "o1", kernel=fake_kernel)
    before, after, same = gfile("b.gcode", 10), gfile("a.gcode", 1), gfile("s.gcode", 10)

    async def drop(p):
        return before if p.name == a.name else after

    async def flat(p):
        return same

    async def broken(p):
        raise service.SliceFailed("the slicer refused the file")
    out["apply_verified"] = await service.fix(str(a), tmp / "o2", slice_fn=drop, kernel=fake_kernel)
    out["apply_no_improvement"] = await service.fix(str(a), tmp / "o3", slice_fn=flat, kernel=fake_kernel)
    out["apply_slice_failed"] = await service.fix(str(a), tmp / "o4", slice_fn=broken, kernel=fake_kernel)
    out["apply_nothing_needed"] = await service.fix(str(small), tmp / "o5", kernel=fake_kernel)
    out["apply_unreadable"] = await service.fix(str(bad), tmp / "o6")
    # The route-level refusals: the hub's own sentences and statuses.
    stl = tmp / "a.stl"
    stl.write_text("solid a\nendsolid a\n")
    _, r_stl = server._model_path({"path": str(stl)}, (".3mf",))
    _, r_gone = server._model_path({"path": str(tmp / "gone.3mf")}, (".3mf",))
    out["refused"] = {k: {"status": r.status, "body": json.loads(r.body)} for k, r in (("stl_apply", r_stl), ("gone", r_gone))}
    out["paths"] = {"toy": str(a)}
    Path(ROOT / "desktop/src-tauri/tests/fixtures/fuse_wire.json").write_text(json.dumps(out, indent=2, sort_keys=True) + "\n")
    for k, v in out.items():
        print(k, json.dumps(v)[:200])

asyncio.run(main())
