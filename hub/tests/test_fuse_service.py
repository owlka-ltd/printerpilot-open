"""The two questions the app asks, and the routes that carry them: `fuse/service.py`, `/v1/fuse/*`.

THE RULES THESE TESTS PIN (each names the MUTATION that must turn it red):
  * a fix with no slicer says it was NOT checked, and `verified` is false (mutation: drop the unverified note);
  * a fix whose slices show no improvement says so (mutation: drop the "did not improve" line);
  * a slice that fails is reported as unchecked, never as fixed (mutation: swallow SliceFailed into success);
  * the slicer is given a COPY stamped with the installed Orca's version and the customer's file is never stamped
    (mutation: slice the original);
  * Orca's random exit codes are retried and any other failure is not (mutation: retry everything / nothing);
  * every route needs the token, and a model that needs nothing is told so in words.
"""
import asyncio
import json
import time
import zipfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from adapt_helpers import make_service
from fuse_helpers import box, gcode, row_of_boxes, square_loop, write_bambu_3mf
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.fuse import apply, service
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake
from slicer_helpers import Gcode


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


def model(tmp_path, n=6):
    return write_bambu_3mf(tmp_path / "toy.3mf", [{"id": "10", "name": "Toy", "parts": [
        {"mesh": m, "extruder": 9} for m in row_of_boxes(n, gap=0.3)] + [{"mesh": box(0, 20, -3, 30, 30, 0), "extruder": 2}]}])


def gfile(tmp_path, name, loops_per_layer, layers=6):
    runs = [("Outer wall", sum((square_loop(i * 6, 0, 4) for i in range(loops_per_layer)), []))]
    p = tmp_path / name
    p.write_text(gcode([runs] * layers))
    return p


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    """The model, read and measured once; `service.fix` is handed these so no test pays for the measuring twice."""
    from printerpilot_hub.fuse import detect, pieces
    d = tmp_path_factory.mktemp("svc")
    src = model(d)
    lay = pieces.read_layout(src)
    return src, lay, detect.inspect(lay)


@pytest.fixture
def quick(monkeypatch, measured):
    """Hand `service` the cached measurement instead of re-measuring."""
    src, lay, rep = measured
    real = apply.fuse_file

    def fuse(path, dst, *, layout=None, report=None, kernel=None):
        return real(path, dst, layout=lay, report=rep, kernel=kernel)
    monkeypatch.setattr(apply, "fuse_file", fuse)
    monkeypatch.setattr(service, "read_layout", lambda p: lay)
    monkeypatch.setattr(service.detect, "inspect", lambda l, **k: rep)
    return src


async def test_without_a_slicer_the_fix_says_it_was_not_checked(tmp_path, quick):
    r = await service.fix(str(quick), tmp_path / "out", kernel=fake_kernel)
    assert r["ok"] and r["changed"] and r["verified"] is False
    assert any("did not slice it to check" in l for l in r["lines"])
    assert Path(r["file"]).is_file() and Path(r["file"]).name == "toy-fused.3mf"


async def test_a_slice_pair_that_shows_the_drop_reports_the_numbers(tmp_path, quick):
    before, after = gfile(tmp_path, "b.gcode", 10), gfile(tmp_path, "a.gcode", 1)

    async def sl(p):
        return before if p.name == quick.name else after
    r = await service.fix(str(quick), tmp_path / "out", slice_fn=sl, kernel=fake_kernel)
    assert r["verified"] is True and r["measured"] == {"before": 10, "after": 1, "layer": r["measured"]["layer"]}
    line = [l for l in r["lines"] if "I checked it" in l][0]
    assert "10 separate patches" in line and "1 patch" in line


async def test_no_improvement_is_said(tmp_path, quick):
    same = gfile(tmp_path, "s.gcode", 10)

    async def sl(p):
        return same
    r = await service.fix(str(quick), tmp_path / "out", slice_fn=sl, kernel=fake_kernel)
    assert any("did not improve" in l for l in r["lines"])


async def test_a_failed_slice_is_unchecked_not_fixed(tmp_path, quick):
    async def sl(p):
        raise service.SliceFailed("the slicer refused the file")
    r = await service.fix(str(quick), tmp_path / "out", slice_fn=sl, kernel=fake_kernel)
    assert r["verified"] is False and any("could not slice it to check (the slicer refused the file)" in l for l in r["lines"])
    assert r["changed"] is True                              # the fix itself stands; only the check failed


async def test_a_model_that_needs_nothing_says_so_and_writes_nothing(tmp_path):
    f = write_bambu_3mf(tmp_path / "small.3mf", [{"id": "10", "parts": [{"mesh": m, "extruder": 9} for m in row_of_boxes(3, gap=0.3)]}])
    r = await service.fix(str(f), tmp_path / "out", kernel=fake_kernel)
    assert r["ok"] and not r["changed"] and r["file"] is None and "nothing to fuse" in r["lines"][0]
    assert not list((tmp_path / "out").glob("*.3mf"))


async def test_a_file_that_is_not_a_3mf_is_a_sentence(tmp_path):
    p = tmp_path / "x.3mf"
    p.write_bytes(b"nope")
    r = await service.fix(str(p), tmp_path / "out")
    assert r["ok"] is False and "3MF" in r["reason"]


# ------------------------------------------------------------------------------------------------ the slicer adapter
class FakeJob:
    def __init__(self, state, gcode_path=None, exit_code=None, message=""):
        self.state, self.message = state, message
        self.result = type("R", (), {"gcode_path": gcode_path, "error": type("E", (), {"exit_code": exit_code})() if exit_code is not None else None})()


async def test_the_slicer_is_given_a_stamped_copy_and_the_original_is_untouched(tmp_path, measured):
    src = measured[0]
    seen = []

    async def submit(body):
        seen.append(body)
        return FakeJob("done", "/tmp/x.gcode")
    fn = service.slicer_slice_fn(submit, {"machine": "m"}, "2.4.2", tmp_path, poll_s=0)
    assert str(await fn(src)) == str(Path("/tmp/x.gcode"))
    sent = Path(seen[0]["model_path"])
    assert sent != src and seen[0]["machine"] == "m"
    with zipfile.ZipFile(sent) as z:
        assert '<metadata name="OrcaSlicer">2.4.2</metadata>' in z.read("3D/3dmodel.model").decode()
    with zipfile.ZipFile(src) as z:
        assert "OrcaSlicer" not in z.read("3D/3dmodel.model").decode()


async def test_orcas_random_exit_codes_are_retried_and_others_are_not(tmp_path, measured):
    src = measured[0]
    calls = []

    async def flaky(body):
        calls.append(1)
        return FakeJob("done", "/tmp/ok.gcode") if len(calls) == 3 else FakeJob("failed", exit_code=-5, message="exit -5")
    assert str(await service.slicer_slice_fn(flaky, {}, None, tmp_path, poll_s=0)(src)) == str(Path("/tmp/ok.gcode")) and len(calls) == 3

    calls.clear()

    async def hard(body):
        calls.append(1)
        return FakeJob("failed", exit_code=238, message="invalid layer_height")
    with pytest.raises(service.SliceFailed) as e:
        await service.slicer_slice_fn(hard, {}, None, tmp_path, poll_s=0)(src)
    assert len(calls) == 1 and "layer_height" in e.value.reason


async def test_a_job_still_running_is_waited_for(tmp_path, measured):
    job = FakeJob("running")

    async def submit(body):
        asyncio.get_running_loop().call_later(0.05, lambda: (setattr(job, "state", "done"), setattr(job.result, "gcode_path", "/tmp/w.gcode")))
        return job
    assert str(await service.slicer_slice_fn(submit, {}, None, tmp_path, poll_s=0.01)(measured[0])) == str(Path("/tmp/w.gcode"))


# ------------------------------------------------------------------------------------------------ the routes
@pytest.fixture
async def hub(isolated_dirs, monkeypatch):
    tmp = isolated_dirs
    svc, _gc = make_service(tmp, monkeypatch)
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time(), slicer=svc)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.tmp = tmp
    yield c
    await c.close()
    rec.close()


@pytest.mark.parametrize("path", ["/v1/fuse/inspect", "/v1/fuse/apply"])
async def test_every_fuse_route_needs_the_token(hub, path):
    assert (await hub.post(path, json={"path": "x"})).status == 401
    assert (await hub.post(path, json={"path": "x"}, headers={"Authorization": "Bearer no"})).status == 401


async def test_inspect_offers_the_fix_in_plain_words(hub):
    f = model(hub.tmp)
    r = await hub.post("/v1/fuse/inspect", json={"path": str(f)}, headers=hub.h)
    j = await r.json()
    assert r.status == 200 and j["needed"] is True
    assert "only touch at their edges" in j["headline"] and "prone to splitting" in j["headline"] and "why prints" not in j["headline"] and "fuse the pieces of each colour" in j["offer"]
    assert "mesh" not in json.dumps([j["headline"], j["offer"], j["details"]]).lower()
    assert "extruder" not in json.dumps([j["headline"], j["offer"], j["details"]]).lower()


async def test_inspect_says_when_nothing_is_needed(hub):
    f = write_bambu_3mf(hub.tmp / "s.3mf", [{"id": "10", "parts": [{"mesh": m, "extruder": 9} for m in row_of_boxes(2, gap=0.3)]}])
    j = await (await hub.post("/v1/fuse/inspect", json={"path": str(f)}, headers=hub.h)).json()
    assert j["needed"] is False and "nothing to fuse" in j["headline"]


@pytest.mark.parametrize("body", [{}, {"path": ""}, {"path": "/nonexistent/x.3mf"}, {"path": 5}])
async def test_a_bad_path_is_a_422(hub, body):
    assert (await hub.post("/v1/fuse/apply", json=body, headers=hub.h)).status == 422


async def test_apply_refuses_an_stl_in_words(hub):
    p = hub.tmp / "a.stl"
    p.write_text("solid a\nendsolid a\n")
    r = await hub.post("/v1/fuse/apply", json={"path": str(p)}, headers=hub.h)
    assert r.status == 422


async def test_apply_without_slice_writes_a_file_under_the_hubs_own_directory_and_says_unchecked(hub, monkeypatch):
    monkeypatch.setattr(apply, "run_kernel", fake_kernel)
    f = model(hub.tmp)
    r = await hub.post("/v1/fuse/apply", json={"path": str(f)}, headers=hub.h)
    j = await r.json()
    assert r.status == 200 and j["changed"] and j["verified"] is False
    assert Path(j["file"]).is_file() and str(hub.tmp / "data") in j["file"]
    assert any("did not slice it to check" in l for l in j["lines"])
    with zipfile.ZipFile(f) as z:                                           # the original is as it was
        assert "Fused pieces" not in z.read("Metadata/model_settings.config").decode()


async def test_apply_with_a_slice_body_slices_a_stamped_copy_of_each_file_and_compares(hub, monkeypatch):
    """Through the real route and the fake Orca: two slices, both of stamped copies, and an honest 'no improvement'
    (the fake returns the same G-code for any file, so the before and after cannot differ)."""
    monkeypatch.setattr(apply, "run_kernel", fake_kernel)
    f = model(hub.tmp)
    rec = hub.tmp / "orca-record.jsonl"
    gc = hub.tmp / "many.gcode"
    g = Gcode()                                          # Orca-shaped, WITH the footer the runner insists on
    for layer in range(1, 7):
        g.start_layer(layer * 0.2, 0.2)
        for i in range(8):
            g.square("Outer wall", 50 + i * 6, 50, 54 + i * 6, 54)
    gc.write_text(g.text())
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(gc))
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    body = {"path": str(f), "slice": {"vendor": "Snapmaker", "machine": "Snapmaker U1 (0.4 nozzle)",
                                      "process": "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "filament": "Snapmaker PLA @U1"}}
    r = await hub.post("/v1/fuse/apply", json=body, headers=hub.h)
    j = await r.json()
    assert r.status == 200, j
    assert j["verified"] is True and j["measured"]["before"] == j["measured"]["after"] == 8
    assert any("did not improve" in l for l in j["lines"])
    runs = [json.loads(l) for l in rec.read_text().splitlines() if '"--slice"' in l or "slice" in l]
    models = [a[-1] for a in runs if a and a[-1].endswith(".3mf")]
    assert len(models) >= 2 and all(Path(m).name.startswith("slice-") for m in models)
