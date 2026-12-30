"""Meshy: make a model on the customer's OWN Meshy subscription. `meshy.py` and the `/v1/meshy/*` routes.

No network and no Keychain: Meshy is a scripted fake, the key store is `MemoryStore`. NOTHING HERE HAS TALKED TO THE REAL
api.meshy.ai (no key was available); the request and response shapes are the ones in Meshy's published docs
(docs.meshy.ai/en/api/text-to-3d, /errors, /balance, read).

THE RULES THESE TESTS PIN (each docstring names the MUTATION that must turn it red):
  * the key is stored only after Meshy accepts it, and appears in NO response, job record, log line or error;
  * one preview task is created (no refine, STL and 3MF asked for), the key goes to Meshy's API and never to the download;
  * 402 is said as "Insufficient credits"; Meshy's own words are carried unchanged and never invented;
  * a finished model goes in through the Library's own `add`, with the printability findings attached;
  * a double tap does not pay twice, and a hub restart mid-job does not lose a task already paid for.
"""
import asyncio
import json
import logging
import time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import meshy as meshy_mod
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.cad.checks import Bed
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.meshy import KeyStore, MeshyError, MeshyService
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from test_meshcheck import cube, sphere, stl_bytes

KEY = "msy_SECRETKEY0123456789abcdef"
TID = "018a210d-8ba4-705c-b111-1f1776f7f578"
BED = Bed(220.0, 220.0, 250.0, "Test printer")


class FakeMeshy:
    """Scripted api.meshy.ai. Each entry is (status, body, headers) or an Exception to raise; the last one repeats."""

    def __init__(self):
        self.balance = [(200, {"balance": 1000}, {})]
        self.create = [(202, {"result": TID}, {})]
        self.tasks = [(200, task("SUCCEEDED"), {})]
        self.calls: list[tuple[str, str, dict, dict | None]] = []

    def next(self, q):
        v = q[0] if len(q) == 1 else q.pop(0)
        if isinstance(v, Exception):
            raise v
        return v

    async def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers), body))
        if url.endswith("/openapi/v1/balance"):
            return self.next(self.balance)
        if method == "POST" and url.endswith("/openapi/v2/text-to-3d"):
            return self.next(self.create)
        if method == "GET" and "/openapi/v2/text-to-3d/" in url:
            return self.next(self.tasks)
        raise AssertionError(f"unexpected Meshy call {method} {url}")

    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


def task(status, **kw):
    t = {"id": TID, "type": "text-to-3d-preview", "status": status, "progress": 100 if status == "SUCCEEDED" else 0,
         "model_urls": {"stl": "https://assets.meshy.ai/x/model.stl?Expires=1", "3mf": "https://assets.meshy.ai/x/model.3mf?Expires=1"},
         "task_error": {"message": ""}, "consumed_credits": 20}
    t.update(kw)
    return t


class Downloads:
    def __init__(self, data: bytes):
        self.data, self.urls = data, []

    async def __call__(self, url, dest, max_bytes):
        self.urls.append(url)
        dest.write_bytes(self.data)


def make(tmp_path, fake=None, data=None, bed=BED, key=KEY, **kw):
    fake = fake or FakeMeshy()
    keys = KeyStore(MemoryStore())
    if key:
        keys.put(key)
    dl = Downloads(data if data is not None else stl_bytes(cube(50, 50, 0, 40)))
    svc = MeshyService(keys, LibraryStore(tmp_path / "lib"), http=fake, download=dl, bed_lookup=lambda pid: (bed, None),
                       poll_s=0, root=tmp_path / "meshy", **kw)
    return svc, fake, dl


async def settle(svc):
    await asyncio.wait_for(asyncio.gather(*svc._tasks.values()), 10)


# ---- the key -----------------------------------------------------------------------------------------------------
async def test_key_is_stored_only_after_meshy_accepts_it_and_nothing_is_spent(tmp_path):
    """MUTATION: store before the balance call, or skip it: a mistyped key would be saved and fail later, mid-job."""
    svc, fake, _ = make(tmp_path, key=None)
    assert svc.keys.stored() is False
    fake.balance = [(401, {"message": "Unauthorized"}, {})]
    with pytest.raises(MeshyError) as e:
        await svc.set_key(KEY)
    assert e.value.status == 422 and "did not accept your API key" in e.value.reason
    assert e.value.meshy_said == "Unauthorized"
    assert svc.keys.stored() is False
    fake.balance = [(200, {"balance": 1000}, {})]
    assert await svc.set_key(f"  {KEY}\n") == {"stored": True, "credits": 1000}
    assert svc.keys.get() == KEY
    assert fake.posts() == []                       # checking a key must never start a (paid) task
    assert fake.calls[-1][2] == {"Authorization": f"Bearer {KEY}"}
    for bad in (None, "", "   ", "two words", "k" * 300, 12):
        with pytest.raises(MeshyError) as e:
            await svc.set_key(bad)
        assert e.value.status == 422


async def test_key_never_reaches_a_response_a_record_a_log_or_an_error(tmp_path, caplog):
    """MUTATION: echo the key in `refusal`/`_said` or put it on a Job: it would appear in the record, response or log."""
    caplog.set_level(logging.DEBUG)
    svc, fake, _ = make(tmp_path)
    fake.tasks = [(200, task("FAILED", task_error={"type": "server_error", "message": f"bad key {KEY} for you"}), {})]
    job, _ = svc.start("a dragon")
    await settle(svc)
    assert job.state == "failed" and "[key]" in job.error["meshy_said"]
    fake.create = [(401, {"message": f"Invalid key {KEY}"}, {})]
    job2, _ = svc.start("a different thing")
    await settle(svc)
    seen = [json.dumps(job.to_dict()), json.dumps(job2.to_dict()), caplog.text,
            (tmp_path / "meshy" / "jobs.json").read_text()]
    for p in (tmp_path / "meshy").rglob("*"):
        if p.is_file():
            seen.append(p.read_text(errors="ignore"))
    assert all(KEY not in s for s in seen), [i for i, s in enumerate(seen) if KEY in s]
    assert job2.error["reason"] == "Meshy did not accept your API key."


async def test_the_key_goes_to_the_api_and_never_to_the_download_link(tmp_path):
    """MUTATION: add the Authorization header in `aiohttp_download`: Meshy's signed asset link would receive the key."""
    seen = {}

    async def asset(request):
        seen["auth"] = request.headers.get("Authorization")
        return web.Response(body=b"abc")
    app = web.Application()
    app.router.add_get("/model.stl", asset)
    async with TestClient(TestServer(app)) as c:
        dest = tmp_path / "f.part"
        await meshy_mod.aiohttp_download(str(c.make_url("/model.stl")), dest, 1000)
        assert dest.read_bytes() == b"abc" and seen["auth"] is None
        with pytest.raises(meshy_mod.MeshyDownloadError, match="larger than the hub will take"):
            await meshy_mod.aiohttp_download(str(c.make_url("/model.stl")), tmp_path / "g.part", 2)
        with pytest.raises(meshy_mod.MeshyDownloadError, match="HTTP 404"):
            await meshy_mod.aiohttp_download(str(c.make_url("/nope")), tmp_path / "h.part", 1000)


# ---- generating --------------------------------------------------------------------------------------------------
async def test_a_preview_task_is_made_polled_downloaded_checked_and_added_to_the_library(tmp_path):
    """MUTATION: send mode "refine", drop target_formats, or skip `library.add`: the request, the formats or the Library
    entry assertions below fail."""
    svc, fake, dl = make(tmp_path)
    fake.tasks = [(200, task("PENDING", progress=0, preceding_tasks=2), {}),
                  (200, task("IN_PROGRESS", progress=40), {}), (200, task("SUCCEEDED"), {})]
    job, created = svc.start("  a small dragon holding a coin  ")
    assert created is True and job.state == "running"
    await settle(svc)
    (_m, url, hdr, body), = fake.posts()
    assert url == "https://api.meshy.ai/openapi/v2/text-to-3d" and hdr == {"Authorization": f"Bearer {KEY}"}
    assert body == {"mode": "preview", "prompt": "a small dragon holding a coin", "target_formats": ["stl", "3mf"], "auto_size": True}
    assert dl.urls == ["https://assets.meshy.ai/x/model.stl?Expires=1"]          # the STL, not the 3MF
    d = job.to_dict()
    assert d["state"] == "done" and d["stage"] == "done" and d["credits"] == 20 and d["meshy_task_id"] == TID
    assert d["library_id"].startswith("m-") and d["error"] is None
    p = d["printability"]
    assert p["ready"] is True and p["measured"]["size_mm"] == [40.0, 40.0, 40.0]
    assert p["bed"]["printer"] == "Test printer"
    assert {c["check"]: c["status"] for c in p["checks"]}["walls"] == "unknown"
    items = svc.library.list_models()
    assert [i["id"] for i in items] == [d["library_id"]]
    assert items[0]["source_site"] == "Meshy" and items[0]["name"] == "a small dragon holding a coin"
    assert items[0]["detail"].startswith("STL file") and items[0]["path"].endswith(".stl")
    assert svc.library._load()[0]["client_id"] == f"meshy-{TID}"


async def test_progress_is_honest_while_it_runs(tmp_path):
    """MUTATION: stop updating the job from the poll: the stage/message/progress below would never change."""
    svc, fake, _ = make(tmp_path)
    seen = []
    fake.tasks = [(200, task("PENDING", progress=0, preceding_tasks=2), {}), (200, task("IN_PROGRESS", progress=40), {}),
                  (200, task("SUCCEEDED"), {})]
    orig = svc._call

    async def spy(method, path, key, body=None):
        out = await orig(method, path, key, body)
        j = next(iter(svc.jobs.values()))
        seen.append((j.stage, j.message, j.progress))
        return out
    svc._call = spy
    svc.start("a vase")
    await settle(svc)
    stages = [s for s in seen]
    assert ("queued", "Waiting in Meshy's queue (2 ahead of yours).", 0) in stages
    assert any(s == "generating" and "40% done" in m and p == 40 for s, m, p in stages)


async def test_402_is_said_as_insufficient_credits_with_meshys_own_words(tmp_path):
    """MUTATION: map 402 to the generic branch: the reason would no longer say Insufficient credits."""
    svc, fake, _ = make(tmp_path)
    fake.create = [(402, {"message": "Insufficient credits to perform this task."}, {})]
    job, _ = svc.start("a vase")
    await settle(svc)
    assert job.state == "failed" and job.error["reason"] == "Insufficient credits on your Meshy account."
    assert job.error["meshy_said"] == "Insufficient credits to perform this task."
    assert "your own Meshy subscription" in job.error["fix"] and svc.library.list_models() == []


async def test_a_failed_task_carries_meshys_words_unchanged(tmp_path):
    """MUTATION: build the sentence from `task_error.type` instead of its message: Meshy's own words would be lost."""
    svc, fake, _ = make(tmp_path)
    fake.tasks = [(200, task("FAILED", task_error={"type": "invalid_input", "code": "image_too_complex",
                                                   "message": "The uploaded image is too complex for 3D generation."}), {})]
    job, _ = svc.start("a crate full of fruit")
    await settle(svc)
    assert job.error["meshy_said"] == "The uploaded image is too complex for 3D generation."
    assert job.error["reason"] == "Meshy could not make this model."


async def test_an_error_the_hub_does_not_recognise_is_not_paraphrased(tmp_path):
    """MUTATION: fall back to an invented message for an unknown status: `meshy_said` would not be empty / the sentence changes."""
    svc, fake, _ = make(tmp_path)
    fake.create = [(418, {"_raw": "<html>teapot</html>"}, {})]
    job, _ = svc.start("a teapot")
    await settle(svc)
    assert job.error["reason"] == "Meshy answered with something the hub did not expect (HTTP 418)."
    assert job.error["meshy_said"] == ""
    r = meshy_mod.refusal(429, {"message": "slow down"}, {"Retry-After": "7"}, KEY)
    assert r.fix == "Wait 7 seconds and try again." and r.meshy_said == "slow down"
    assert meshy_mod.refusal(500, {}, {}, KEY).status == 502


async def test_a_double_tap_does_not_pay_twice(tmp_path):
    """MUTATION: remove the running-job lookup in `start`: two tasks would be created and two lots of credits spent."""
    svc, fake, _ = make(tmp_path)
    a, created_a = svc.start("a vase")
    b, created_b = svc.start("a vase")
    assert (created_a, created_b) == (True, False) and a is b
    await settle(svc)
    assert len(fake.posts()) == 1
    c, created_c = svc.start("a vase")            # finished: asking again is a deliberate second request
    assert created_c is True and c is not a
    await settle(svc)
    assert len(fake.posts()) == 2


async def test_validation_is_in_plain_words_and_spends_nothing(tmp_path):
    """MUTATION: drop the length check: an 801-character prompt would reach Meshy and cost a 400."""
    svc, fake, _ = make(tmp_path)
    for bad in (None, "", "   ", 5):
        with pytest.raises(MeshyError) as e:
            svc.start(bad)
        assert e.value.status == 422 and "Describe what you want" in e.value.reason
    with pytest.raises(MeshyError) as e:
        svc.start("x" * 801)
    assert e.value.status == 422 and "801 characters" in e.value.reason and "800" in e.value.reason
    svc.start("x" * 800)
    nokey, *_ = make(tmp_path / "n", key=None)
    with pytest.raises(MeshyError) as e:
        nokey.start("a vase")
    assert e.value.status == 409 and "Settings" in e.value.fix
    await settle(svc)


async def test_a_dropped_connection_is_not_a_failed_job_but_six_minutes_of_them_is(tmp_path):
    """MUTATION: fail on the first poll error: a one-second blip would lose a model the customer already paid for."""
    svc, fake, _ = make(tmp_path)
    net = MeshyError(502, "The hub could not reach Meshy.")
    fake.tasks = [net, net, (500, {}, {}), (200, task("SUCCEEDED"), {})]
    job, _ = svc.start("a vase")
    await settle(svc)
    assert job.state == "done"
    svc2, fake2, _ = make(tmp_path / "b")
    fake2.tasks = [net]
    job2, _ = svc2.start("a vase")
    await settle(svc2)
    assert job2.state == "failed" and job2.error["reason"] == "The hub could not reach Meshy."
    svc3, fake3, _ = make(tmp_path / "c")
    fake3.tasks = [(404, {"message": "Task not found"}, {})]       # waiting would not change a 404
    job3, _ = svc3.start("a vase")
    await settle(svc3)
    assert len([c for c in fake3.calls if c[0] == "GET"]) == 1 and job3.error["meshy_said"] == "Task not found"


async def test_a_job_meshy_never_finishes_is_given_up_on_with_its_task_id(tmp_path):
    """MUTATION: remove the deadline: the job would stay "running" forever."""
    svc, fake, _ = make(tmp_path, give_up_s=0.05)
    fake.tasks = [(200, task("IN_PROGRESS", progress=10), {})]
    job, _ = svc.start("a vase")
    svc.poll_s = 0.01
    await settle(svc)
    assert job.state == "failed" and "30 minutes" in job.error["reason"] and TID in job.error["fix"]


async def test_a_model_that_cannot_be_checked_still_reaches_the_library_and_says_so(tmp_path):
    """MUTATION: let MeshError escape `_finish`: a paid-for model would be discarded because the check could not read it."""
    svc, fake, _ = make(tmp_path, data=b"this is not an stl")
    job, _ = svc.start("a vase")
    await settle(svc)
    assert job.state == "done" and job.library_id
    assert job.printability["ready"] is False and job.printability["measured"] is None
    assert job.printability["summary"].startswith("I could not check whether this will print.")


async def test_a_ball_is_reported_as_not_printable_as_it_is(tmp_path):
    """MUTATION: skip the check and mark `ready`: a generated ball with no flat base would be called fine."""
    svc, fake, _ = make(tmp_path, data=stl_bytes(sphere(20)))
    job, _ = svc.start("a ball")
    await settle(svc)
    p = job.printability
    assert p["ready"] is False and p["summary"].startswith("It will not print as it is:")
    assert {c["check"]: c["status"] for c in p["checks"]}["base"] == "fail"


async def test_without_a_printer_the_bed_is_unknown_not_guessed(tmp_path):
    """MUTATION: default the bed: `ready` would be claimed against a printer nobody named."""
    svc, fake, _ = make(tmp_path, bed=None)
    svc._bed = lambda pid: (None, "No printer was named, so I do not know the bed size.")
    job, _ = svc.start("a vase")
    await settle(svc)
    assert job.printability["ready"] is False and job.printability["bed"] is None
    assert job.printability["bed_note"].startswith("No printer was named")


async def test_3mf_is_the_fallback_and_no_usable_file_is_a_clear_failure(tmp_path):
    """MUTATION: require "stl" only: a task that returned just a 3MF would be failed; or drop the check: it would be called done."""
    import io
    import zipfile
    tris = cube(50, 50, 0, 40)
    pts = sorted({v for t3 in tris for v in t3})
    ix = {v: i for i, v in enumerate(pts)}
    xml = ('<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources><object id="1"><mesh><vertices>'
           + "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in pts) + "</vertices><triangles>"
           + "".join(f'<triangle v1="{ix[a]}" v2="{ix[b]}" v3="{ix[c]}"/>' for a, b, c in tris) + "</triangles></mesh></object></resources></model>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("3D/3dmodel.model", xml)
    svc, fake, dl = make(tmp_path, data=buf.getvalue())
    t = task("SUCCEEDED")
    del t["model_urls"]["stl"]
    fake.tasks = [(200, t, {})]
    job, _ = svc.start("a vase")
    await settle(svc)
    assert dl.urls == ["https://assets.meshy.ai/x/model.3mf?Expires=1"] and job.state == "done"
    assert job.printability["measured"]["size_mm"] == [40.0, 40.0, 40.0]
    assert svc.library.list_models()[0]["detail"].startswith("3MF file")
    svc2, fake2, dl2 = make(tmp_path / "b")
    fake2.tasks = [(200, task("SUCCEEDED", model_urls={"glb": "https://assets.meshy.ai/x/model.glb"}), {})]
    job2, _ = svc2.start("a vase")
    await settle(svc2)
    assert job2.state == "failed" and dl2.urls == [] and TID in job2.error["fix"]
    assert "did not give an STL or 3MF" in job2.error["reason"]


# ---- the hub restarting mid-job ----------------------------------------------------------------------------------
async def test_a_hub_restart_picks_the_paid_for_task_up_again_without_paying_twice(tmp_path):
    """MUTATION: do not persist the job / task id: after the restart nothing would resume and the task would be lost; or
    resume by creating a new task: `posts` would be 2."""
    svc, fake, _ = make(tmp_path)
    fake.tasks = [(200, task("IN_PROGRESS", progress=10), {})]
    job, _ = svc.start("a vase")
    for _ in range(50):
        await asyncio.sleep(0)
        if job.meshy_task_id:
            break
    assert job.meshy_task_id == TID
    for t in list(svc._tasks.values()):
        t.cancel()                                  # the hub dies
    await asyncio.gather(*svc._tasks.values(), return_exceptions=True)
    svc2, fake2, _ = make(tmp_path)                 # a new process, same disk
    svc2.keys.put(KEY)
    again = svc2.get(job.id)
    assert again is not None and again.state == "running" and again.meshy_task_id == TID
    await settle(svc2)
    assert again.state == "done" and fake2.posts() == []
    assert svc2.library.list_models()[0]["id"] == again.library_id


async def test_a_job_that_died_before_meshy_confirmed_is_failed_with_where_to_look(tmp_path):
    """MUTATION: leave such a job "running": it would spin forever with nothing driving it."""
    svc, fake, _ = make(tmp_path)
    j = meshy_mod.Job(prompt="a vase")
    svc.jobs[j.id] = j
    svc._save()
    svc2, _, _ = make(tmp_path)
    got = svc2.get(j.id)
    assert got.state == "failed" and "meshy.ai" in got.error["fix"] and got.error["meshy_said"] == ""


# ---- the routes --------------------------------------------------------------------------------------------------
@pytest.fixture
async def hub(isolated_dirs, tmp_path):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    svc, fake, dl = make(tmp_path, key=None)
    svc.library = LibraryStore()                    # the hub's own Library (inside the isolated data dir)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), meshy=svc)
    ctx.library = svc.library
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.svc, c.fake, c.ctx = svc, fake, ctx
    yield c
    await svc.close()
    await ctx.cameras.close()
    await c.close()
    store.close()


async def test_every_meshy_route_requires_auth(hub):
    """MUTATION: add a path to PUBLIC_PATHS: a route would answer without a token."""
    for method, path in (("get", "/v1/meshy/key"), ("put", "/v1/meshy/key"), ("delete", "/v1/meshy/key"),
                         ("post", "/v1/meshy/generate"), ("get", "/v1/meshy/jobs"), ("get", "/v1/meshy/jobs/x")):
        r = await getattr(hub, method)(path)
        assert r.status == 401, path


async def test_key_routes_never_return_the_key(hub):
    """MUTATION: return the key from GET or PUT: it would appear in the body below."""
    assert await (await hub.get("/v1/meshy/key", headers=hub.h)).json() == {"stored": False}
    r = await hub.put("/v1/meshy/key", json={"key": KEY}, headers=hub.h)
    assert r.status == 200 and await r.json() == {"stored": True, "credits": 1000}
    assert await (await hub.get("/v1/meshy/key", headers=hub.h)).json() == {"stored": True}
    r = await hub.delete("/v1/meshy/key", headers=hub.h)
    assert await r.json() == {"stored": False} and not hub.svc.keys.stored()
    hub.fake.balance = [(401, {"message": "Unauthorized"}, {})]
    r = await hub.put("/v1/meshy/key", json={"key": KEY}, headers=hub.h)
    body = await r.json()
    assert r.status == 422 and body == {"reason": "Meshy did not accept your API key.", "fix": body["fix"], "meshy_said": "Unauthorized"}
    assert KEY not in json.dumps(body) and (await hub.put("/v1/meshy/key", data="[1]", headers=hub.h)).status == 400


async def test_the_jobs_list_says_whether_meshy_is_available_without_the_key(hub):
    """`available` is "a key is stored", both ways, and carries nothing of the key.
    MUTATION: hard-code True or False, drop the field, or put the key in it: one of the asserts below fails."""
    body = await (await hub.get("/v1/meshy/jobs", headers=hub.h)).json()
    assert body == {"jobs": [], "available": False}
    await hub.put("/v1/meshy/key", json={"key": KEY}, headers=hub.h)
    r = await hub.get("/v1/meshy/jobs", headers=hub.h)
    text = await r.text()
    assert json.loads(text) == {"jobs": [], "available": True} and KEY not in text
    await hub.delete("/v1/meshy/key", headers=hub.h)
    assert (await (await hub.get("/v1/meshy/jobs", headers=hub.h)).json())["available"] is False


async def test_generate_then_poll_over_http(hub):
    """MUTATION: return 200 for a new job, drop Location, or break the wire shape: the exact-key assertion fails."""
    r = await hub.post("/v1/meshy/generate", json={"prompt": "a vase"}, headers=hub.h)
    assert r.status == 409 and (await r.json())["reason"] == "No Meshy key is stored on this Mac."
    await hub.put("/v1/meshy/key", json={"key": KEY}, headers=hub.h)
    r = await hub.post("/v1/meshy/generate", json={"prompt": "a vase"}, headers=hub.h)
    job = await r.json()
    assert r.status == 202 and r.headers["Location"] == f"/v1/meshy/jobs/{job['id']}"
    assert set(job) == {"id", "state", "stage", "message", "prompt", "progress", "credits", "elapsed_s", "created_at",
                        "updated_at", "meshy_task_id", "library_id", "printability", "error"}
    await settle(hub.svc)
    done = await (await hub.get(f"/v1/meshy/jobs/{job['id']}", headers=hub.h)).json()
    assert done["state"] == "done" and done["library_id"]
    lib = await (await hub.get("/v1/library", headers=hub.h)).json()
    assert [i["id"] for i in lib["items"]] == [done["library_id"]]
    listing = await (await hub.get("/v1/meshy/jobs", headers=hub.h)).json()
    assert [j["id"] for j in listing["jobs"]] == [job["id"]]
    r = await hub.post("/v1/meshy/generate", json={"prompt": "a vase"}, headers=hub.h)
    assert r.status == 202                                          # finished, so a deliberate second request
    await settle(hub.svc)
    assert (await hub.get("/v1/meshy/jobs/nope", headers=hub.h)).status == 404


async def test_generate_rejects_bad_input_in_plain_words(hub):
    """MUTATION: accept an unknown printer id: the check would be run against nothing and say so too late."""
    await hub.put("/v1/meshy/key", json={"key": KEY}, headers=hub.h)
    r = await hub.post("/v1/meshy/generate", json={"prompt": ""}, headers=hub.h)
    assert r.status == 422 and "Describe what you want" in (await r.json())["reason"]
    r = await hub.post("/v1/meshy/generate", json={"prompt": "a vase", "printer": "nope"}, headers=hub.h)
    assert r.status == 404 and (await r.json())["reason"] == "No such printer."
    assert (await hub.post("/v1/meshy/generate", data="nope", headers=hub.h)).status == 400
    assert hub.fake.posts() == []
