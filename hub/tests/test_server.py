"""HTTP contract tests against fake drivers (no real printer, no network)."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import paths
from printerpilot_hub.__main__ import main as cli_main
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import FakeDriver, ManagedFake
from test_recorder import jpeg


@pytest.fixture
async def hub(isolated_dirs):
    creds = MemoryStore()
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=store, driver_factory=lambda fam: ManagedFake)
    drv = FakeDriver("sv08-max", "printing")
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker",
                               "host": "fake.local", "brand": "", "model": "", "shape": "corexy_enclosed"}
    mgr.drivers["sv08-max"] = drv
    mgr.connected.add("sv08-max")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    client.ctx, client.drv, client.token = ctx, drv, token
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()


async def test_auth_required_everywhere(hub):
    for path in ("/v1/printers", "/v1/health", "/v1/catalogue", "/v1/discover", "/v1/printers/sv08-max"):
        r = await hub.get(path)
        assert r.status == 401, path
    r = await hub.get("/v1/printers", headers={"Authorization": "Bearer wrong"})
    assert r.status == 401
    r = await hub.get("/v1/printers", headers=hub.h)
    assert r.status == 200


async def test_token_is_stored_only_as_a_hash(hub):
    raw = paths.tokens_path().read_text()
    assert hub.token not in raw and "sha256" in raw and json.loads(raw)["tokens"][0]["label"] == "test"


def test_pair_app_cli_prints_token_once(capsys):
    assert cli_main(["pair-app", "--label", "phone"]) == 0
    out = capsys.readouterr().out
    token = [l for l in out.splitlines() if l.startswith("pp_")][0]
    store = TokenStore()
    assert store.verify(token) and not store.verify(token + "x")
    assert token not in paths.tokens_path().read_text()


async def test_printers_list_and_get(hub):
    r = await hub.get("/v1/printers", headers=hub.h)
    body = await r.json()
    assert [p["id"] for p in body] == ["sv08-max"] and body[0]["state"] == "printing"
    assert body[0]["tier"] == "full"
    r = await hub.get("/v1/printers/nope", headers=hub.h)
    assert r.status == 404


async def test_catalogue_endpoint(hub):
    r = await hub.get("/v1/catalogue", headers=hub.h)
    cat = await r.json()
    assert any(b["id"] == "bambu" for b in cat["brands"])


async def test_commands_over_http_follow_the_contract(hub):
    url = "/v1/printers/sv08-max/commands"
    r = await hub.post(url, headers=hub.h, json={"action": "pause", "args": {}, "expect_state": "printing"})
    assert r.status == 200 and hub.drv.sent == [("pause", {})]
    r = await hub.post(url, headers=hub.h, json={"action": "pause", "args": {}, "expect_state": "idle"})
    assert r.status == 409
    body = {"action": "temp", "args": {"heater": "extruder", "target": 320}, "expect_state": "printing"}
    r = await hub.post(url, headers=hub.h, json=body)
    assert r.status == 428
    j = await r.json()
    assert j["confirm_token"] and j["card"]["what_happens"]
    r = await hub.post(url, headers=hub.h, json={**body, "confirm_token": j["confirm_token"]})
    assert r.status == 200 and hub.drv.sent[-1][0] == "temp"
    (paths.claude_dir() / "kill_switch_printerpilot").touch()
    r = await hub.post(url, headers=hub.h, json={"action": "pause", "args": {}, "expect_state": "printing"})
    assert r.status == 503
    h = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert h["kill_switch"] is True
    assert len(AuditLog().read()) == 5


async def test_health_shape(hub):
    h = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert {"version", "uptime_s", "drivers", "recorder", "kill_switch"} <= set(h)
    assert h["drivers"] == {"moonraker": "ok"} and {"writing", "free_gb", "used_gb"} <= set(h["recorder"])


async def test_recordings_endpoints(hub):
    store = hub.ctx.store
    t0 = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)
    job = store.start_job("sv08-max", "sv08-max-cam", "x.gcode", t0)
    store.write_frame(job, "sv08-max", t0, 3, "printing", jpeg())
    store.end_job(job, "cancelled", t0)
    recs = await (await hub.get("/v1/printers/sv08-max/recordings", headers=hub.h)).json()
    assert recs[0]["job_id"] == job and recs[0]["outcome"] == "cancelled"
    idx = await (await hub.get(f"/v1/recordings/{job}/index", headers=hub.h)).json()
    assert idx[0]["layer"] == 3
    r = await hub.get(idx[0]["frame_url"], headers=hub.h)
    assert r.status == 200 and r.content_type == "image/jpeg" and (await r.read())[:2] == b"\xff\xd8"
    r = await hub.get(idx[0]["thumb_url"], headers=hub.h)
    assert r.status == 200
    r = await hub.get(f"/v1/recordings/{job}/index?from=2030-01-01T00:00:00Z", headers=hub.h)
    assert await r.json() == []
    assert (await hub.get("/v1/recordings/nope/index", headers=hub.h)).status == 404
    # `max` thins the answer; junk is a 400 the app can show, not a 500.
    assert (await hub.get(f"/v1/recordings/{job}/index?max=lots", headers=hub.h)).status == 400


async def test_recording_index_max_reaches_the_store(hub):
    store = hub.ctx.store
    t0 = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)
    job = store.start_job("sv08-max", "sv08-max-cam", "x.gcode", t0)
    for i in range(30):
        store.write_frame(job, "sv08-max", t0 + timedelta(seconds=5 * i), i, "printing", jpeg())
    full = await (await hub.get(f"/v1/recordings/{job}/index", headers=hub.h)).json()
    thin = await (await hub.get(f"/v1/recordings/{job}/index?max=5", headers=hub.h)).json()
    assert len(full) == 30 and len(thin) == 5
    assert thin[0] == full[0] and thin[-1] == full[-1]


async def test_recording_index_limit_reaches_the_store(hub):
    store = hub.ctx.store
    t0 = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)
    job = store.start_job("sv08-max", "sv08-max-cam", "x.gcode", t0)
    for i in range(30):
        store.write_frame(job, "sv08-max", t0 + timedelta(seconds=5 * i), i, "printing", jpeg())
    full = await (await hub.get(f"/v1/recordings/{job}/index", headers=hub.h)).json()
    page = await (await hub.get(f"/v1/recordings/{job}/index?limit=7", headers=hub.h)).json()
    assert page == full[:7]
    assert (await hub.get(f"/v1/recordings/{job}/index?limit=many", headers=hub.h)).status == 400


async def test_camera_snapshot_and_live(hub):
    r = await hub.get("/v1/cameras/sv08-max-cam/snapshot", headers=hub.h)
    assert r.status == 200 and r.content_type == "image/jpeg"
    r = await hub.get("/v1/cameras/sv08-max-cam/live", headers=hub.h)
    assert r.status == 200 and "multipart/x-mixed-replace" in r.headers["Content-Type"]
    chunk = await r.content.read(200)
    assert b"--ppframe" in chunk and b"image/jpeg" in chunk
    r.close()
    hub.drv.camera_ok = False
    r = await hub.get("/v1/cameras/sv08-max-cam/snapshot", headers=hub.h)
    assert r.status == 503 and "reason" in await r.json()      # camera down is handled, not a 500
    assert (await hub.get("/v1/cameras/nope/snapshot", headers=hub.h)).status == 404


async def test_the_last_saved_picture_answers_when_the_camera_does_not(hub):
    """A camera that is not streaming must still show the desktop's last saved picture, with its time.
    MUTATION: drop `kept` from CameraHub.snapshot, or the recorder half of `cam_saved` -> red."""
    import base64
    import os
    import time
    url = "/v1/cameras/sv08-max-cam/saved"
    hub.drv.camera_ok = False
    assert (await hub.get("/v1/cameras/nope/saved", headers=hub.h)).status == 404
    # Nothing seen since the hub started: the recorder's newest frame on disk.
    at = datetime.now(timezone.utc) - timedelta(minutes=10)
    store = hub.ctx.store
    job = store.start_job("sv08-max", "sv08-max-cam", "x.gcode", at)
    old = jpeg()
    store.write_frame(job, "sv08-max", at, 3, "printing", old)
    os.utime(store.last_frame_file([job], thumb=False), (at.timestamp(), at.timestamp()))
    r = await hub.get(url, headers=hub.h)
    j = await r.json()
    assert r.status == 200 and base64.b64decode(j["data_b64"]) == old
    assert abs((datetime.fromisoformat(j["at"]) - at).total_seconds()) < 2, "it says when it was taken"
    # A viewer then gets a newer one, and the camera goes away again: the newer one is the saved one.
    hub.drv.camera_ok = True
    fresh = await (await hub.get("/v1/cameras/sv08-max-cam/snapshot", headers=hub.h)).read()
    hub.drv.camera_ok = False
    j = await (await hub.get(url, headers=hub.h)).json()
    assert base64.b64decode(j["data_b64"]) == fresh and fresh != old
    assert abs(datetime.fromisoformat(j["at"]).timestamp() - time.time()) < 5
    # And with the printer switched off (after the app has listed it once), its camera still has its last picture.
    assert (await hub.get("/v1/printers", headers=hub.h)).status == 200
    hub.ctx.manager.connected.discard("sv08-max")
    r = await hub.get(url, headers=hub.h)
    assert r.status == 200 and base64.b64decode((await r.json())["data_b64"]) == fresh
    # Also after the hub restarted, when only the disk has one.
    hub.ctx.cameras._ups.clear()
    r = await hub.get(url, headers=hub.h)
    assert r.status == 200 and base64.b64decode((await r.json())["data_b64"]) == old


async def test_sse_stream_sends_full_then_partial(hub):
    r = await hub.get("/v1/printers/sv08-max/stream", headers=hub.h)
    assert r.status == 200 and r.headers["Content-Type"].startswith("text/event-stream")
    line = (await r.content.readuntil(b"\n\n")).decode()
    first = json.loads(line.removeprefix("data: "))
    assert first["id"] == "sv08-max" and first["state"] == "printing" and "temps" in first
    hub.drv.state = "paused"
    line = (await r.content.readuntil(b"\n\n")).decode()
    delta = json.loads(line.removeprefix("data: "))
    assert delta["state"] == "paused" and "temps" not in delta   # partial update
    r.close()


async def test_the_sse_stream_records_that_it_showed_the_client_the_alerts(hub):
    """A THIRD ALERT-DELIVERY CHANNEL. This stream carries `alerts` to a real client without touching `GET
    /v1/printers` or the relay's push, so without recording it nothing a stream-only client was shown would
    ever auto-retire -- the stale-alert bug that got the user out of bed surviving on a live route.
    `alert_state.advance` will not retire anything it has no evidence was served.

    IT MUST RECORD ONLY WHAT WENT DOWN THE SOCKET. Most iterations of that loop send no delta at all,
    and those show nobody anything.
    """
    from printerpilot_hub.state import HubState
    hub.drv.live_alerts = [{"id": "print-error", "at": "2026-10-02T03:00:00Z", "level": "error",
                            "text": "Heater fault"}]
    r = await hub.get("/v1/printers/sv08-max/stream", headers=hub.h)
    first = json.loads((await r.content.readuntil(b"\n\n")).decode().removeprefix("data: "))
    assert [a["id"] for a in first["alerts"]] == ["print-error"]
    r.close()
    rows = ((HubState()._load().get("alerts") or {}).get("sv08-max") or {}).get("items") or []
    assert isinstance(rows[0].get("delivered_at"), float), \
        "the stream showed him an alert and recorded nothing, so it could never retire"


async def test_pair_patch_unpair_lifecycle(hub):
    mgr = hub.ctx.manager
    r = await hub.post("/v1/printers", headers=hub.h, json={
        "family": "moonraker", "host": "new.local", "credentials": {"api_key": "SECRET-KEY-123"}, "name": "Bench", "colour": "#00ff00"})
    assert r.status == 201
    p = await r.json()
    assert p["id"] == "bench" and p["tier"] == "full"
    assert mgr.creds.get("bench") == {"api_key": "SECRET-KEY-123"}
    assert "new.local" in [e["host"] for e in json.loads(paths.printers_config_path().read_text())["printers"]]
    assert "SECRET-KEY-123" not in paths.printers_config_path().read_text()    # secrets never in the config file
    r = await hub.patch("/v1/printers/bench", headers=hub.h, json={"name": "Bench 2", "colour": "#123456"})
    assert (await r.json())["name"] == "Bench 2"
    # a recording for it, then unpair keeping then dropping history
    t0 = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)
    job = hub.ctx.store.start_job("bench", None, "f", t0)
    hub.ctx.store.write_frame(job, "bench", t0, 1, "printing", jpeg())
    r = await hub.delete("/v1/printers/bench?keep_history=true", headers=hub.h)
    body = await r.json()
    assert body["credentials"] is True and body["recordings"] is None and mgr.creds.get("bench") is None
    assert hub.ctx.store.list_recordings("bench")                  # history kept
    mgr.entries["bench2"] = {"id": "bench2", "name": "b", "colour": "#1", "family": "moonraker", "host": "z",
                             "brand": "", "model": "", "shape": "corexy_enclosed"}
    mgr.drivers["bench2"] = FakeDriver("bench2")
    mgr.connected.add("bench2")
    hub.ctx.store.start_job("bench2", None, "f", t0)
    r = await hub.delete("/v1/printers/bench2?keep_history=false", headers=hub.h)
    assert (await r.json())["recordings"] == {"recordings": 1, "frames": 0}
    assert (await hub.delete("/v1/printers/nope", headers=hub.h)).status == 404


async def test_pairing_failure_is_422_in_plain_english(hub):
    r = await hub.post("/v1/printers", headers=hub.h, json={"family": "moonraker", "host": ""})
    assert r.status == 422
    j = await r.json()
    assert j["reason"] and j["fix"]
    r = await hub.post("/v1/printers", headers=hub.h, json={"family": "moonraker", "host": "fake.local"})
    assert r.status == 422 and "already" in (await r.json())["reason"]


async def test_live_shows_a_first_frame_fast_when_the_stream_is_slow_to_open(hub):
    """A cold live stream (a fresh mjpg-streamer / RTSP connect under print load) takes seconds to open its first frame;
    the phone gives up first, which showed as a live request preparing a 200 and writing ZERO bytes, or timing out at
    503. `cam_live` now shows the snapshot as frame one. MUTATION: drop the snapshot-first block in `cam_live` --
    this times out / 503s and goes red.

    The stream here never opens in time (30 s); only the snapshot can answer, so a fast 200 + frame proves the
    snapshot path carried frame one."""
    import asyncio as _asyncio

    async def slow_stream(camera_id):
        await _asyncio.sleep(30)                 # longer than any first-frame wait: the stream cannot answer in time
        yield b"\xff\xd8late\xff\xd9"
    hub.drv.camera_stream = slow_stream          # snapshot (FakeDriver.camera_snapshot) stays fast

    r = await _asyncio.wait_for(hub.get("/v1/cameras/sv08-max-cam/live", headers=hub.h), 8)
    assert r.status == 200 and "multipart/x-mixed-replace" in r.headers["Content-Type"]
    chunk = await _asyncio.wait_for(r.content.read(200), 5)
    assert b"--ppframe" in chunk and b"image/jpeg" in chunk   # a real first frame arrived fast, from the snapshot
    r.close()


# ---- the shared printer order ---------------------------------------------------------------------
def _add_fake(hub, pid):
    hub.ctx.manager.entries[pid] = {"id": pid, "name": pid, "colour": "#fff", "family": "moonraker", "host": pid + ".local",
                                    "brand": "", "model": "", "shape": "corexy_enclosed"}
    hub.ctx.manager.drivers[pid] = FakeDriver(pid, "idle")
    hub.ctx.manager.connected.add(pid)


async def test_printer_order_put_get_and_list_follow_it(hub):
    """Mutation: make reorder a no-op, or stop listing in entries order."""
    for pid in ("u1", "a1"):
        _add_fake(hub, pid)
    r = await hub.put("/v1/printers/order", json={"order": ["a1", "sv08-max", "u1"]}, headers=hub.h)
    assert r.status == 200 and (await r.json())["order"] == ["a1", "sv08-max", "u1"]
    assert (await (await hub.get("/v1/printers/order", headers=hub.h)).json())["order"] == ["a1", "sv08-max", "u1"]
    assert [p["id"] for p in await (await hub.get("/v1/printers", headers=hub.h)).json()] == ["a1", "sv08-max", "u1"]
    saved = json.loads(hub.ctx.manager.config_path.read_text())["printers"]
    assert [p["id"] for p in saved] == ["a1", "sv08-max", "u1"]          # survives a hub restart


async def test_printer_order_drops_unknown_appends_missing_and_new_goes_last(hub):
    """Mutation: keep unknown ids, or drop the printers the client left out."""
    for pid in ("u1", "a1"):
        _add_fake(hub, pid)
    r = await hub.put("/v1/printers/order", json={"order": ["u1", "ghost", "u1"]}, headers=hub.h)
    assert (await r.json())["order"] == ["u1", "sv08-max", "a1"]
    _add_fake(hub, "h3c")
    assert (await (await hub.get("/v1/printers/order", headers=hub.h)).json())["order"] == ["u1", "sv08-max", "a1", "h3c"]


async def test_printer_order_rejects_bad_bodies_and_needs_a_token(hub):
    assert (await hub.put("/v1/printers/order", json={"order": "u1"}, headers=hub.h)).status == 400
    assert (await hub.put("/v1/printers/order", json=[1], headers=hub.h)).status == 400
    assert (await hub.put("/v1/printers/order", json={"order": []})).status == 401
    assert (await hub.get("/v1/printers/order")).status == 401
