"""The shape catalogue over HTTP: the list, the live preview, the thumbnails, and starting a real design from a shape."""
import asyncio
import base64
import struct
import time

import pytest

import cad_helpers as H
from printerpilot_hub.cad import service as cad_service
from printerpilot_hub.cad.shapes.catalogue import CATALOGUE, CATEGORIES
from printerpilot_hub.cad.shapes.model import Catalogue, N, Shape
from test_cad_server import StubKernel, jpost, make_hub


@pytest.fixture
async def hub(isolated_dirs, monkeypatch):
    H.require_kernel()
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, H.kernel())
    yield c
    await c.ctx.cad.close()
    await svc.close()
    await c.close()
    rec.close()


@pytest.fixture
async def nokernel(isolated_dirs, monkeypatch):
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, StubKernel())
    yield c
    await svc.close()
    await c.close()
    rec.close()


def thumbs_by_id(answer: dict) -> dict:
    return {t["id"]: t["stl"] for t in answer["thumbs"]}


def stl_triangles(data: bytes) -> int:
    n = struct.unpack("<I", data[80:84])[0]
    assert len(data) == 84 + 50 * n, "a binary STL whose length matches its own triangle count"
    return n


async def test_the_catalogue_is_served_without_the_kernel_and_is_the_whole_contract(nokernel):
    r = await nokernel.get("/v1/cad/shapes", headers=nokernel.h)
    j = await r.json()
    assert r.status == 200 and len(j["shapes"]) == len(CATALOGUE.shapes) >= 80
    assert j["version"] == CATALOGUE.describe()["version"] and j["units"] == "millimetres and degrees"
    gear = next(s for s in j["shapes"] if s["id"] == "spur_gear")
    teeth = next(p for p in gear["params"] if p["name"] == "teeth")
    assert (teeth["min"], teeth["max"], teeth["default"], teeth["kind"]) == (8, 80, 20, "int")


async def test_a_bad_preview_is_refused_in_plain_english_without_the_kernel(nokernel):
    r = await jpost(nokernel, "/v1/cad/preview", {"kind": "spur_gear", "params": {"teeth": 3}})
    j = await r.json()
    assert r.status == 422 and "between 8 and 80" in j["reason"] and j["problems"][0]["path"] == "ops[0].params"
    r = await jpost(nokernel, "/v1/cad/preview", {"kind": "flux_capacitor", "params": {}})
    assert r.status == 404
    r = await jpost(nokernel, "/v1/cad/preview", {"kind": "box", "params": {}})
    assert r.status == 503 and "not installed" in (await r.json())["reason"]            # a good one needs the engine


async def test_a_preview_is_a_light_binary_mesh_with_its_size_in_the_headers(hub):
    r = await jpost(hub, "/v1/cad/preview", {"kind": "box", "params": {"width": 50, "depth": 20, "height": 10}})
    body = await r.read()
    assert r.status == 200 and r.headers["Content-Type"] == "model/stl" and r.headers["X-Size-Mm"] == "50,20,10"
    assert r.headers["Cache-Control"] == "no-store" and stl_triangles(body) == 12 and float(r.headers["X-Volume-Cm3"]) == 10
    r = await jpost(hub, "/v1/cad/preview", {"kind": "sphere", "params": {"diameter": 30}})
    assert stl_triangles(await r.read()) > 100
    assert not list((hub.tmp / "cad" / "previews").glob("*"))                          # nothing is kept


async def test_previews_are_not_designs(hub):
    await jpost(hub, "/v1/cad/preview", {"kind": "box", "params": {}})
    assert (await (await hub.get("/v1/cad/designs", headers=hub.h)).json()) == []


async def test_a_design_starts_from_a_shape_is_checked_and_a_number_can_be_changed_afterwards(hub):
    part = {"schema": 1, "name": "My gear", "ops": [{"id": "body", "op": "shape", "kind": "spur_gear",
                                                      "params": {"module": 2, "teeth": 20, "thickness": 8, "bore": 5}}]}
    r = await jpost(hub, "/v1/cad/designs", {"part": part, "intent": "Started from the spur gear shape."})
    d = await r.json()
    assert r.status == 201 and d["name"] == "My gear" and abs(d["dimensions_mm"][0] - 44) < 0.3
    assert {c["check"]: c["status"] for c in d["checks"]}["one_piece"] == "pass" and set(d["files"]) == {"step", "stl", "3mf", "glb"}
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions", {"change": {"type": "set", "values": {"body.params.teeth": 30}}})
    d2 = await r.json()
    assert r.status == 201 and d2["seq"] == 2 and abs(d2["dimensions_mm"][0] - 64) < 0.3 and d2["part"]["ops"][0]["params"]["teeth"] == 30
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions", {"change": {"type": "set", "values": {"body.params.teeth": 3}}})
    assert r.status == 422 and "between 8 and 80" in (await r.json())["reason"]            # the range holds on edit as well
    assert len((await (await hub.get(f"/v1/cad/designs/{d['design']}", headers=hub.h)).json())["revisions"]) == 2


async def test_a_shape_added_to_a_design_is_just_another_step(hub):
    part = {"schema": 1, "name": "Base", "ops": [{"id": "body", "op": "shape", "kind": "box", "params": {"width": 60, "depth": 40, "height": 10}}]}
    d = await (await jpost(hub, "/v1/cad/designs", {"part": part})).json()
    add = {"type": "add", "ops": [{"id": "post", "op": "shape", "kind": "cylinder", "params": {"diameter": 10, "height": 30},
                                    "at": [0, 0, 10]}]}
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions", {"change": add})
    d2 = await r.json()
    assert r.status == 201 and d2["dimensions_mm"][2] == 40 and d2["intent"] == "Added the cylinder."


# ------------------------------------------------------------------------------------------------ thumbnails
async def _wait_ready(c, secs=90):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        j = await (await c.get("/v1/cad/shapes/thumbnails", headers=c.h)).json()
        if j["pending"] == 0:
            return j
        await asyncio.sleep(0.1)
    raise AssertionError("thumbnails never finished")


async def test_thumbnails_build_in_the_background_cache_and_report_what_cannot_be_built(hub, monkeypatch):
    bad = Shape("broken_demo", "Broken demo", "basic", "A shape whose own rule always refuses it.", (N("x", "x size", 1, 10, 5),),
                check=lambda p: "this shape can never be built.")
    small = Catalogue(CATEGORIES, [CATALOGUE.by_id["box"], CATALOGUE.by_id["spur_gear"], bad])
    monkeypatch.setattr(cad_service, "CATALOGUE", small)
    first = await (await hub.get("/v1/cad/shapes/thumbnails", headers=hub.h)).json()
    assert first["pending"] == 3 and first["thumbs"] == []                                # asked, not yet answered: it never blocks
    done = await _wait_ready(hub)
    got = thumbs_by_id(done)
    assert set(got) == {"box", "spur_gear"} and [f["id"] for f in done["failed"]] == ["broken_demo"]
    assert "must be one of" in done["failed"][0]["reason"]            # the engine's own sentence, kept, not swallowed
    assert stl_triangles(base64.b64decode(got["box"])) == 12
    assert 100 < stl_triangles(base64.b64decode(got["spur_gear"])) <= 160_000 // 50
    calls = len(hub.ctx.cad.kernel.calls)
    again = await (await hub.get("/v1/cad/shapes/thumbnails", headers=hub.h)).json()
    assert again["pending"] == 0 and again["thumbs"] == done["thumbs"] and len(hub.ctx.cad.kernel.calls) == calls   # cached, never rebuilt
    assert again["version"] == small.describe()["version"]


async def test_thumbnails_with_no_engine_are_empty_and_ask_again_later_rather_than_failing(nokernel):
    j = await (await nokernel.get("/v1/cad/shapes/thumbnails", headers=nokernel.h)).json()
    assert j["pending"] == len(CATALOGUE.shapes) and j["thumbs"] == []
    await asyncio.sleep(0.2)
    j = await (await nokernel.get("/v1/cad/shapes/thumbnails", headers=nokernel.h)).json()
    assert j["failed"] == [] and j["pending"] == len(CATALOGUE.shapes)                     # an absent engine is not "failed"


async def test_one_thumbnail_answer_always_fits_the_relay_and_the_rest_is_named_for_the_next_ask(hub, monkeypatch):
    """The relay closes the connection on a message over 1 MB, so an answer is capped and says what did not fit."""
    small = Catalogue(CATEGORIES, [CATALOGUE.by_id[i] for i in ("box", "cube", "cylinder", "sphere")])
    monkeypatch.setattr(cad_service, "CATALOGUE", small)
    await hub.get("/v1/cad/shapes/thumbnails", headers=hub.h)
    done = await _wait_ready(hub)
    assert set(thumbs_by_id(done)) == {"box", "cube", "cylinder", "sphere"} and done["more"] == []
    monkeypatch.setattr(cad_service, "THUMB_BUDGET_BYTES", 1500)
    j = await (await hub.get("/v1/cad/shapes/thumbnails?ids=box,sphere,cube", headers=hub.h)).json()
    assert 1 <= len(j["thumbs"]) < 3 and set(thumbs_by_id(j)) | set(j["more"]) == {"box", "sphere", "cube"}
    assert sum(len(t["stl"]) for t in j["thumbs"]) <= 1500 or len(j["thumbs"]) == 1       # the first is always sent
    nxt = await (await hub.get("/v1/cad/shapes/thumbnails?ids=" + ",".join(j["more"]), headers=hub.h)).json()
    assert set(thumbs_by_id(nxt)) | set(nxt["more"]) == set(j["more"])                            # so the app can walk the rest
    only = await (await hub.get("/v1/cad/shapes/thumbnails?ids=cylinder", headers=hub.h)).json()
    assert set(thumbs_by_id(only)) == {"cylinder"}


class DyingKernel:
    """A kernel whose worker times out or dies on every thumbnail batch."""
    def __init__(self):
        self.calls = 0

    async def run(self, req):
        self.calls += 1
        return {"ok": False, "internal": True, "error": {"reason": "The design engine stopped unexpectedly while building this."}}

    async def close(self):
        return None


async def test_a_batch_that_kills_the_engine_is_reported_once_and_never_requeued(isolated_dirs, monkeypatch):
    kernel = DyingKernel()
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, kernel)
    try:
        small = Catalogue(CATEGORIES, [CATALOGUE.by_id[i] for i in ("box", "cube", "cylinder")])
        monkeypatch.setattr(cad_service, "CATALOGUE", small)
        await c.get("/v1/cad/shapes/thumbnails", headers=c.h)
        done = await _wait_ready(c)
        assert sorted(f["id"] for f in done["failed"]) == ["box", "cube", "cylinder"] and done["thumbs"] == []
        assert "stopped unexpectedly" in done["failed"][0]["reason"]
        calls = kernel.calls
        for _ in range(3):                                      # three more polls: none may touch the engine again
            again = await (await c.get("/v1/cad/shapes/thumbnails", headers=c.h)).json()
            assert again["pending"] == 0
        await asyncio.sleep(0.2)
        assert kernel.calls == calls
    finally:
        await c.ctx.cad.close()
        await svc.close()
        await c.close()
        rec.close()


# ------------------------------------------------------------------ live preview of a whole step list (E1)
STEPS = {"schema": 1, "name": "Preview", "ops": [
    {"id": "base", "op": "box", "size": [40, 30, 10]},
    {"id": "hole", "op": "cylinder", "diameter": 8, "height": 20, "at": [0, 0, 0], "mode": "cut"},
]}


async def test_a_whole_step_list_previews_without_becoming_a_design(hub):
    from printerpilot_hub.cad import schema as CS
    doc = dict(STEPS, schema=CS.SCHEMA_VERSION)
    r = await jpost(hub, "/v1/cad/preview", {"part": doc})
    assert r.status == 200, await r.text()
    data = await r.read()
    assert stl_triangles(data) > 12                               # more than a plain box: the hole was cut
    size = [float(x) for x in r.headers["X-Size-Mm"].split(",")]
    assert sorted(round(x) for x in size) == [10, 30, 40]
    assert (await (await hub.get("/v1/cad/designs", headers=hub.h)).json()) == []
    assert not list((hub.tmp / "cad" / "previews").glob("*"))


async def test_a_step_that_cannot_be_built_names_its_step(hub):
    from printerpilot_hub.cad import schema as CS
    doc = {"schema": CS.SCHEMA_VERSION, "name": "x", "ops": [
        {"id": "base", "op": "box", "size": [20, 20, 5]},
        {"id": "round", "op": "fillet", "edges": "all", "radius": 15}]}      # in range, but far bigger than a 5 mm part
    r = await jpost(hub, "/v1/cad/preview", {"part": doc})
    if r.status == 200:
        pytest.skip("this kernel builds an oversized fillet; nothing to name")
    j = await r.json()
    assert r.status == 422 and j["reason"] and j.get("step") == "round", j


async def test_a_bad_step_list_is_refused_in_words_naming_the_problem(nokernel):
    r = await jpost(nokernel, "/v1/cad/preview", {"part": {"schema": 1, "name": "x", "ops": [{"id": "a", "op": "warp"}]}})
    assert r.status == 422 and (await r.json())["reason"]
    r = await jpost(nokernel, "/v1/cad/preview", {"part": "a box"})
    assert r.status == 422


async def test_a_preview_for_an_unknown_design_is_404(nokernel):
    from printerpilot_hub.cad import schema as CS
    r = await jpost(nokernel, "/v1/cad/preview", {"part": dict(STEPS, schema=CS.SCHEMA_VERSION), "design": "no-such"})
    assert r.status == 404
