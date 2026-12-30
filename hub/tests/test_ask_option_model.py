"""The picture of each AI-offered design BEFORE one is chosen: `GET /v1/ask/design/options/{id}/{n}/model`.

The phone's "Ask for a few designs" screen shows every option as a model the customer can turn. What it shows must be the
part that was checked and that "choose" will store -- the staged STL, never a rebuild. Real kernel, real sandbox, scripted
model, through the real app."""
import pytest

import cad_helpers as H
from ask_helpers import SeqProvider
from printerpilot_hub.ask import variants as V
from printerpilot_hub.cad import sandbox
from test_cad_server import make_hub

H.require_kernel(module_level=True)
H.require_inprocess_kernel(module_level=True)
_ok, _why = sandbox.available()
if not _ok:
    pytest.skip(_why, allow_module_level=True)

ENTRY = {"id": "a1", "name": "A1", "family": "bambu", "brand": "bambu", "model": "a1", "shape": "bedslinger"}
PLATE = "from build123d import *\nresult = Box(60, 40, 6)\n"
TOWER = "from build123d import *\nresult = Box(20, 20, 70)\n"
RING = ("from build123d import *\nwith BuildPart() as p:\n    Cylinder(30, 8)\n"
        "    Hole(20, 8)\nresult = p.part\n")


@pytest.fixture
async def hub(isolated_dirs, monkeypatch):
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, H.kernel())
    c.ctx.cad._bed_lookup = lambda e: (H.A1_BED, None)          # the A1's bed, as in test_ask_variants
    yield c
    await c.ctx.cad.close()
    await svc.close()
    await c.close()
    rec.close()


async def held_set(cad):
    p = SeqProvider({"questions": [], "approaches": [
        {"title": t, "approach": "One way.", "pieces": 1, "script": s} for t, s in
        (("Flat plate", PLATE), ("Tall tower", TOWER), ("Ring", RING))]})
    o = await V.generate_options(p, cad, "a desk tidy", entry=ENTRY, count=3, cpu_s=40)
    assert o.ok and len(o.options) == 3, o.message
    return await cad.save_generated_options([x.for_commit() for x in o.options], request="a desk tidy", entry=ENTRY,
                                            info=o.info(), notes=o.notes)


def stl_size(data: bytes) -> list[float]:
    """Width, depth, height of a binary STL, measured from its corners."""
    import struct
    n = struct.unpack_from("<I", data, 80)[0]
    assert len(data) == 84 + 50 * n
    pts = [struct.unpack_from("<3f", data, 84 + 50 * i + 12 + 12 * k) for i in range(n) for k in range(3)]
    return [round(max(p[a] for p in pts) - min(p[a] for p in pts), 1) for a in range(3)]


async def test_each_offered_design_is_served_as_the_stl_that_was_checked(hub):
    """MUTATION: serve option 1's file for every n (drop `row["n"]`) and the tower measures as the plate."""
    sets = await held_set(hub.ctx.cad)
    sid = sets["option_set"]
    sizes = {}
    for o in sets["options"]:
        r = await hub.get(f"/v1/ask/design/options/{sid}/{o['n']}/model", headers=hub.h)
        assert r.status == 200 and r.headers["Content-Type"] == "model/stl"
        body = await r.read()
        staged = hub.ctx.cad._generated_option_dir(sid, o["n"]) / "geometry.stl"
        assert body == staged.read_bytes(), "the very bytes that were checked, not a rebuild"
        sizes[o["n"]] = sorted(stl_size(body))
        assert sizes[o["n"]] == sorted(round(x, 1) for x in o["dimensions_mm"])
    assert len({tuple(v) for v in sizes.values()}) == 3, "three different parts, each its own file"
    assert hub.ctx.cad.store.count() == 0, "looking at an option stores nothing"


async def test_an_option_that_is_not_there_says_so_and_a_spent_set_has_no_pictures(hub):
    sets = await held_set(hub.ctx.cad)
    sid = sets["option_set"]
    for bad in ("9", "x", "0"):
        r = await hub.get(f"/v1/ask/design/options/{sid}/{bad}/model", headers=hub.h)
        assert r.status == 404 and (await r.json())["reason"]
    r = await hub.get("/v1/ask/design/options/os-0000000000/1/model", headers=hub.h)
    assert r.status == 404
    r = await hub.post(f"/v1/ask/design/options/{sid}/discard", headers=hub.h, json={})
    assert r.status == 200
    r = await hub.get(f"/v1/ask/design/options/{sid}/1/model", headers=hub.h)
    j = await r.json()
    assert r.status == 409 and "no longer have" in j["reason"], j


async def test_the_picture_needs_the_bearer_token(hub):
    sets = await held_set(hub.ctx.cad)
    r = await hub.get(f"/v1/ask/design/options/{sets['option_set']}/1/model")
    assert r.status == 401


async def test_the_picture_reaches_the_phone_over_the_relay_too(hub):
    """Away from home every request goes through `tunnel.call_route`, which can only carry a body it can read whole.
    MUTATION: answer with `web.FileResponse(path)` and the relay says it cannot send the response (502)."""
    import base64
    from printerpilot_hub.tunnel import call_route
    sets = await held_set(hub.ctx.cad)
    sid = sets["option_set"]
    status, out = await call_route(hub.server.app, "phone-1", "GET", f"/v1/ask/design/options/{sid}/2/model", None, None)
    assert status == 200, out
    staged = hub.ctx.cad._generated_option_dir(sid, 2) / "geometry.stl"
    assert out["content_type"] == "model/stl" and base64.b64decode(out["data_b64"]) == staged.read_bytes()
