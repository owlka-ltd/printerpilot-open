"""The /v1/cad/* routes through the real app: auth, error shape, the whole desk-tidy conversation over HTTP, and print
time through the real slicer service against the repo's fake Orca."""
import asyncio
import re
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

import cad_helpers as H
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.cad.service import CadService
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from adapt_helpers import U1, make_service
from cad_helpers import SVG, TRAY, png_bytes, part
from fakes import FakeDriver, ManagedFake


class StubKernel:
    """A kernel that is not there."""
    async def run(self, req):
        return {"ok": False, "unavailable": True, "error": {"reason": "The design engine is not installed on this hub.",
                                                           "fix": "Install it with: pip install build123d==0.13.0"}}


async def make_hub(isolated_dirs, monkeypatch, kernel):
    tmp = isolated_dirs
    svc, _gc = make_service(tmp, monkeypatch)
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    mgr.entries["u1"] = {**U1, "colour": "#fff", "host": "fake.local"}
    mgr.drivers["u1"] = FakeDriver("u1", "printing")                 # mid-print: nothing here may touch it
    mgr.connected.add("u1")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time(), slicer=svc)
    ctx.cad = CadService(tmp / "cad", kernel, slicer=lambda: svc, poll_s=0.02)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx, c.tmp, c.drv = ctx, tmp, mgr.drivers["u1"]
    return c, rec, svc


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


async def jpost(c, path, body, **kw):
    return await c.post(path, json=body, headers=c.h, **kw)


async def wait_job(c, job_id, secs=20):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        j = await (await c.get(f"/v1/cad/jobs/{job_id}", headers=c.h)).json()
        if j["state"] in ("done", "failed"):
            return j
        await asyncio.sleep(0.05)
    raise AssertionError(f"job stuck: {j}")


ROUTES = [("GET", "/v1/cad/vocabulary"), ("GET", "/v1/cad/designs"), ("POST", "/v1/cad/designs"),
          ("GET", "/v1/cad/designs/x"), ("POST", "/v1/cad/designs/x/revisions"),
          ("GET", "/v1/cad/designs/x/revisions/y"), ("GET", "/v1/cad/designs/x/revisions/y/export?format=stl"),
          ("GET", "/v1/cad/shapes"), ("GET", "/v1/cad/shapes/thumbnails"), ("POST", "/v1/cad/preview"),
          ("POST", "/v1/cad/designs/x/revisions/y/print-time"), ("POST", "/v1/cad/designs/x/assets"),
          ("GET", "/v1/cad/jobs/abc"), ("POST", "/v1/cad/mesh"), ("GET", "/v1/cad/designs/x/revisions/y/colours")]


async def test_every_cad_route_requires_the_bearer_token(nokernel):
    for method, path in ROUTES:
        assert (await nokernel.request(method, path)).status == 401, path
        assert (await nokernel.request(method, path, headers={"Authorization": "Bearer wrong"})).status == 401, path


async def test_the_vocabulary_route_serves_the_menu_in_plain_words(nokernel):
    j = await (await nokernel.get("/v1/cad/vocabulary", headers=nokernel.h)).json()
    assert j["steps"]["emboss_text"]["what"] == "raised or engraved lettering" and "Z is up" in j["conventions"]["axes"]


async def test_without_the_kernel_every_building_route_says_so_in_plain_english_with_the_fix(nokernel):
    r = await jpost(nokernel, "/v1/cad/designs", {"part": part(TRAY)})
    j = await r.json()
    assert r.status == 503 and j["reason"] == "The design engine is not installed on this hub." and "pip install" in j["fix"]
    assert not list((nokernel.tmp / "cad" / "designs").glob("*"))              # nothing half-made is left behind


async def test_health_names_the_cad_engine_without_loading_it(nokernel):
    j = await (await nokernel.get("/v1/health", headers=nokernel.h)).json()
    assert set(j["cad"]) == {"ok", "kernel", "pinned", "designs", "install"} and j["cad"]["pinned"] == "0.13.0" and j["cad"]["designs"] == 0
    assert {"ready", "state", "message"} <= set(j["cad"]["install"])         # what the app may tell a customer about getting the engine


async def test_bad_input_has_the_standard_error_shape(hub):
    r = await hub.post("/v1/cad/designs", data="not json", headers=hub.h)
    assert r.status == 400
    r = await jpost(hub, "/v1/cad/designs", {"part": part(TRAY), "printer": "nope"})
    assert r.status == 404 and (await r.json())["reason"] == "No such printer."
    assert (await hub.get("/v1/cad/designs/nothing", headers=hub.h)).status == 404
    r = await jpost(hub, "/v1/cad/designs", {})
    assert r.status == 422 and "option" in (await r.json())["reason"]
    r = await jpost(hub, "/v1/cad/designs", {"part": {"schema": 1, "name": "x", "ops": [{"id": "a", "op": "warp"}]}})
    j = await r.json()
    assert r.status == 422 and "which I do not know how to build" in j["reason"] and j["problems"][0]["path"] == "ops[0].op"


async def test_the_whole_conversation_over_http(hub):
    r = await jpost(hub, "/v1/cad/designs", {"part": part(TRAY), "printer": "u1"})
    d1 = await r.json()
    assert r.status == 201 and r.headers["Location"] == f"/v1/cad/designs/{d1['design']}" and d1["seq"] == 1
    did, rev1 = d1["design"], d1["revision"]

    r = await jpost(hub, f"/v1/cad/designs/{did}/revisions", {
        "change": {"type": "add", "ops": [{"id": "school", "op": "emboss_text", "text": "Meadow", "size": 6, "face": "back"}]},
        "intent": "School name on the back"})
    d2 = await r.json()
    assert r.status == 201 and d2["seq"] == 2 and d2["parent"] == rev1 and d2["changed"]

    j = await (await hub.get(f"/v1/cad/designs/{did}", headers=hub.h)).json()
    assert [x["seq"] for x in j["revisions"]] == [1, 2] and j["head"] == d2["revision"]
    old = await (await hub.get(f"/v1/cad/designs/{did}/revisions/{rev1}", headers=hub.h)).json()
    assert old["part"] == d1["part"] and old["is_head"] is False and old["volume_cm3"] == d1["volume_cm3"]
    assert (await (await hub.get("/v1/cad/designs", headers=hub.h)).json())[0]["revisions"] == 2

    r = await hub.get(f"/v1/cad/designs/{did}/revisions/{d2['revision']}/export?format=stl", headers=hub.h)
    body = await r.read()
    assert r.status == 200 and r.headers["Content-Type"] == "model/stl" and len(body) > 1000
    assert re.fullmatch(r'attachment; filename="[A-Za-z0-9-]+-r2\.stl"', r.headers["Content-Disposition"])
    r1 = await hub.get(f"/v1/cad/designs/{did}/revisions/{rev1}/export?format=3mf", headers=hub.h)
    assert r1.status == 200 and (await r1.read())[:2] == b"PK"
    bad = await hub.get(f"/v1/cad/designs/{did}/revisions/{rev1}/export?format=exe", headers=hub.h)
    assert bad.status == 422 and "cannot export" in (await bad.json())["reason"]

    r = await jpost(hub, f"/v1/cad/designs/{did}/revisions", {"change": {"type": "set", "values": {"base.wall": 99}}})
    assert r.status == 422 and "wall thickness must be between" in (await r.json())["reason"]
    assert len((await (await hub.get(f"/v1/cad/designs/{did}", headers=hub.h)).json())["revisions"]) == 2

    r = await jpost(hub, f"/v1/cad/designs/{did}/revisions", {"instruction": "make the pot taller"})
    assert r.status == 422 and "No AI is set up" in (await r.json())["reason"]
    assert hub.drv.sent == []                                                # no printer was touched, ever


async def test_an_edit_that_names_no_printer_keeps_checking_against_the_designs_own_printer(hub):
    """MUTATION: drop the fallback in _printer_for. Revision 2 would silently lose the bed and report 'unknown'
    (it did, in the first end-to-end run of the desk-tidy brief)."""
    d1 = await (await jpost(hub, "/v1/cad/designs", {"part": part(TRAY), "printer": "u1"})).json()
    assert d1["bed"]["width_mm"] == 270 and d1["printer"] == "u1"
    d2 = await (await jpost(hub, f"/v1/cad/designs/{d1['design']}/revisions",
                            {"change": {"type": "set", "values": {"base.wall": 3.0}}})).json()
    assert d2["printer"] == "u1" and d2["bed"]["width_mm"] == 270 and d2["ready"]
    assert next(c for c in d2["checks"] if c["check"] == "bed")["status"] == "pass"
    j = await (await jpost(hub, f"/v1/cad/designs/{d1['design']}/revisions/{d2['revision']}/print-time", {})).json()
    assert (await wait_job(hub, j["job_id"]))["items"][0]["print_time"]["seconds"] == 3723     # no printer in the body


async def test_ids_of_the_wrong_type_are_a_422_not_a_crash(hub):
    """MUTATION: drop _revision_ids_ok. A list or number as `parent` reached re.fullmatch and gave a 500."""
    d = await (await jpost(hub, "/v1/cad/designs", {"part": part(TRAY)})).json()
    for bad in ({"parent": ["x"]}, {"parent": 7}, {"printer": {"a": 1}}):
        r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions", {"change": {"type": "set", "values": {"base.wall": 3}}, **bad})
        assert r.status == 422 and "must be text" in (await r.json())["reason"], bad
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions/{d['revision']}/print-time", {"printer": ["u1"]})
    assert r.status == 422
    r = await jpost(hub, "/v1/cad/designs", {"option_set": {"a": 1}, "option": 1})
    assert r.status == 404


async def test_assets_upload_validate_and_cap(hub):
    d = await (await jpost(hub, "/v1/cad/designs", {"part": part({"id": "plate", "op": "box", "size": [60, 8, 40]})})).json()
    up = f"/v1/cad/designs/{d['design']}/assets"
    r = await hub.post(up, data=png_bytes(), headers={**hub.h, "Content-Type": "image/png"})
    a = await r.json()
    assert r.status == 201 and a["kind"] == "png" and len(a["asset"]) == 64
    assert (await hub.post(up, data=SVG, headers=hub.h)).status == 201
    r = await hub.post(up, data=b"plain text", headers=hub.h)
    assert r.status == 422 and "none of those" in (await r.json())["reason"]
    r = await hub.post(up, data=b"x" * 1_100_000, headers=hub.h)
    j = await r.json()
    assert r.status == 413 and "over 1 MB" in j["reason"]
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions", {"change": {"type": "add", "ops": [
        {"id": "logo", "op": "emboss_image", "asset": a["asset"], "width": 24, "face": "back"}]}})
    assert r.status == 201


LOGO_SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="20" viewBox="0 0 40 20">'
            b'<rect width="40" height="20" fill="#ffffff"/><circle cx="10" cy="10" r="6" fill="#ff0000"/>'
            b'<rect x="24" y="4" width="12" height="12" fill="#0000ff"/></svg>')


async def test_a_logo_over_http_and_its_colour_list(hub):
    """The whole route for an app that knows only the generic step form: a design, the picture uploaded to it, the steps
    replaced by one logo step, then the colour -> head list. MUTATION: unregister the colours route -> 404."""
    d = await (await jpost(hub, "/v1/cad/designs", {"part": part({"id": "plate", "op": "box", "size": [60, 8, 40]})})).json()
    a = await (await hub.post(f"/v1/cad/designs/{d['design']}/assets", data=LOGO_SVG, headers=hub.h)).json()
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions", {"change": {"type": "replace", "ops": [
        {"id": "logo", "op": "logo", "asset": a["asset"], "width": 40}]}})
    rev = await r.json()
    assert r.status == 201, rev
    assert [c["hex"] for c in rev["logo"]["colours"]] == ["#FFFFFF", "#0000FF", "#FF0000"]   # most area first
    r = await hub.get(f"/v1/cad/designs/{d['design']}/revisions/{rev['revision']}/colours?printer=u1", headers=hub.h)
    j = await r.json()
    assert r.status == 200 and len(j["colours"]) == 3 and len(j["parts"]) == 3
    assert j["change_with"]["values"] == {"logo.heads": "1,2,3"}
    r = await hub.get(f"/v1/cad/designs/{d['design']}/revisions/{d['revision']}/colours", headers=hub.h)
    assert r.status == 422 and "not a multicolour logo" in (await r.json())["reason"]


async def test_print_time_through_the_real_slicer_service_and_the_fake_orca(hub):
    d = await (await jpost(hub, "/v1/cad/designs", {"part": part(TRAY)})).json()
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions/{d['revision']}/print-time",
                    {"printer": "u1", "max_print_hours": 24})
    j = await r.json()
    assert r.status == 202 and r.headers["Location"] == f"/v1/cad/jobs/{j['job_id']}"
    done = await wait_job(hub, j["job_id"])
    t = done["items"][0]["print_time"]
    assert done["state"] == "done" and t["seconds"] == 3723 and t["within_limit"] is True and "1 h 2 min" in t["sentence"]
    assert done["items"][0]["profile"]["machine"] == "Snapmaker U1 (0.4 nozzle)"
    # a tighter limit than the slicer's answer is reported as over, in words
    j = await (await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions/{d['revision']}/print-time",
                           {"printer": "u1", "max_print_hours": 0.5})).json()
    t = (await wait_job(hub, j["job_id"]))["items"][0]["print_time"]
    assert t["within_limit"] is False and "over your 0.5 hour limit" in t["sentence"]
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions/{d['revision']}/print-time", {})
    assert r.status == 422 and "Say which printer" in (await r.json())["reason"]
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions/{d['revision']}/print-time", {"printer": "u1", "max_print_hours": "soon"})
    assert r.status == 422
    assert (await hub.get("/v1/cad/jobs/nope", headers=hub.h)).status == 404


# ------------------------------------------------------------------ a whole new step list as a version (E2)
def test_replace_says_what_changed_in_one_sentence():
    from printerpilot_hub.cad.service import CadService
    from printerpilot_hub.cad import schema as CS
    p = CS.parse({"schema": CS.SCHEMA_VERSION, "name": "x", "ops": [
        {"id": "a", "op": "box", "size": [20, 20, 5]}, {"id": "b", "op": "box", "size": [5, 5, 10]}]})
    new = [{"id": "b", "op": "box", "size": [5, 5, 12]}, {"id": "c", "op": "cylinder", "diameter": 4, "height": 3},
           {"id": "a", "op": "box", "size": [20, 20, 5]}]
    doc, words = CadService.apply_change(p, {"type": "replace", "ops": new})
    assert [o["id"] for o in doc["ops"]] == ["b", "c", "a"]
    assert words == "Added c; put the steps in a new order; changed b."
    with pytest.raises(Exception):
        CadService.apply_change(p, {"type": "replace", "ops": []})


async def test_a_step_inserted_in_the_middle_is_a_new_version_of_the_same_design(hub):
    d1 = await (await jpost(hub, "/v1/cad/designs", {"part": part(TRAY), "printer": "u1"})).json()
    ops = d1["part"]["ops"]
    middle = {"id": "label", "op": "emboss_text", "text": "A", "size": 6, "face": "back"}
    new = ops[:1] + [middle] + ops[1:]
    r = await jpost(hub, f"/v1/cad/designs/{d1['design']}/revisions", {"change": {"type": "replace", "ops": new}})
    d2 = await r.json()
    assert r.status == 201, d2
    assert d2["design"] == d1["design"] and d2["seq"] == 2 and [o["id"] for o in d2["part"]["ops"]] == [o["id"] for o in new]
