"""The print queue, and the file upload under it. No test here talks to a real printer: the Moonraker driver is
pointed at a fake HTTP server on localhost and the service at fake drivers.

THE RULES THESE TESTS PIN (each one has a MUTATION line saying what to break to see it fail):
  * free space is checked before any G-code is sent, and a file that will not fit is refused in plain English
    with nothing sent and nothing deleted;
  * the queue never starts a print by itself;
  * an entry survives a restart, and a damaged queue file is never treated as an empty queue;
  * every failure is visible on the entry, not only in a log.
"""
import asyncio
import json
import time
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import paths
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.base import (ROOM_RESERVE_BYTES, Driver, DriverError, NoRoom, PrinterOffline,
                                           Unsupported, human_bytes)
from printerpilot_hub.drivers.bambu import BambuDriver
from printerpilot_hub.drivers.moonraker import MoonrakerDriver, free_bytes_from_directory, unused_name
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.print_queue import (QueueError, QueueStore, compatible, display_name, ready_prompts,
                                          safe_remote_name)
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import FakeDriver

MB = 1 << 20


# ---------------------------------------------------------------------------------------------------- helpers
def gcode(tmp_path: Path, name="Owl_Nightlight.gcode", size=3 * MB) -> Path:
    p = tmp_path / name
    p.write_bytes(b"G1 X1 Y1\n" * (size // 9) + b"M84\n")
    return p


class QueueFake(FakeDriver):
    """A printer that can be sent a file. `free` is what it says it has; `uploads` records every real send."""

    def __init__(self, pid="sv08-max", state="idle", free=10 * 1024 * MB, caps=None):
        super().__init__(pid, state, caps=caps)
        self.free = free
        self.uploads: list[tuple[str, int]] = []
        self.upload_error: Exception | None = None
        self.gate: asyncio.Event | None = None

    async def free_space_bytes(self) -> int:
        return self.free

    async def _upload_gcode(self, local, remote_name, size, progress):
        if self.gate is not None:
            await self.gate.wait()
        if self.upload_error:
            raise self.upload_error
        if progress:
            progress(size // 2, size)
            progress(size, size)
        self.uploads.append((remote_name, size))
        return remote_name


def printer_entry(pid, name, brand, model):
    return {"id": pid, "name": name, "colour": "#fff", "family": "moonraker", "host": "fake.local", "brand": brand,
            "model": model, "shape": "corexy_enclosed"}


@pytest.fixture
async def hub(isolated_dirs):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    drivers = {"sv08-max": QueueFake("sv08-max"), "sv08-two": QueueFake("sv08-two"), "u1": QueueFake("u1")}
    meta = {"sv08-max": ("SV08 Max", "Sovol", "SV08 Max"), "sv08-two": ("SV08 Two", "Sovol", "SV08 Max"),
            "u1": ("U1", "Snapmaker", "U1")}
    for pid, drv in drivers.items():
        n, b, m = meta[pid]
        mgr.entries[pid] = printer_entry(pid, n, b, m)
        drv.identity.update({"name": n, "brand": b, "model": m})
        mgr.drivers[pid] = drv
        mgr.connected.add(pid)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx, c.drv = ctx, drivers
    yield c
    if ctx.queue_service:
        await ctx.queue_service.close()
    await ctx.cameras.close()
    await c.close()
    store.close()


async def add(hub, tmp_path, **body):
    path = body.pop("path", None) or str(gcode(tmp_path))
    body.setdefault("prepared_for", "sv08-max")
    r = await hub.post("/v1/queue", json={"path": path, **body}, headers=hub.h)
    return r, await r.json()


async def settle(hub):
    await hub.ctx.queue_service.wait_idle()


# ---------------------------------------------------------------------------------------------------- the store
def test_entries_survive_a_restart(tmp_path):
    """MUTATION: keep the list in memory only (skip `_save`)."""
    a = QueueStore(tmp_path / "q.json", tmp_path / "files")
    e = a.add(gcode(tmp_path), name=None, target_printer="u1", prepared_for={"printer_id": "u1"})
    b = QueueStore(tmp_path / "q.json", tmp_path / "files")        # "the hub restarted"
    assert [x["id"] for x in b.entries()] == [e["id"]]
    assert b.file_path(b.entries()[0]).is_file(), "the file must survive too, or the entry cannot be printed"


def test_a_damaged_queue_file_is_an_error_not_an_empty_queue(tmp_path):
    """MUTATION: make `_load` return [] on a JSON error (what state.py does). The next add would then overwrite
    the customer's whole queue."""
    s = QueueStore(tmp_path / "q.json", tmp_path / "files")
    s.add(gcode(tmp_path), name=None, target_printer=None, prepared_for=None)
    (tmp_path / "q.json").write_text("{ not json")
    with pytest.raises(QueueError) as e:
        s.entries()
    assert e.value.status == 503 and e.value.fix
    with pytest.raises(QueueError):
        s.add(gcode(tmp_path, "b.gcode"), name=None, target_printer=None, prepared_for=None)
    assert (tmp_path / "q.json").read_text() == "{ not json", "a damaged queue must be left exactly as found"


def test_reorder_needs_every_id_exactly_once(tmp_path):
    """MUTATION: drop the permutation check; a stale phone could silently delete entries by omission."""
    s = QueueStore(tmp_path / "q.json", tmp_path / "files")
    ids = [s.add(gcode(tmp_path, f"{i}.gcode"), name=None, target_printer=None, prepared_for=None)["id"]
           for i in range(3)]
    assert [e["id"] for e in s.reorder(ids[::-1])] == ids[::-1]
    assert [e["id"] for e in s.entries()] == ids[::-1]
    for bad in (ids[:2], ids + ["nope"], [ids[0], ids[0], ids[1]]):
        with pytest.raises(QueueError) as e:
            s.reorder(bad)
        assert e.value.status == 409
    assert [e["id"] for e in s.entries()] == ids[::-1], "a refused reorder changes nothing"


def test_remove_deletes_the_hubs_copy_and_only_that(tmp_path):
    s = QueueStore(tmp_path / "q.json", tmp_path / "files")
    src = gcode(tmp_path)
    e = s.add(src, name="Owl", target_printer=None, prepared_for=None)
    copy = s.file_path(e)
    assert copy.is_file() and copy != src
    assert s.remove(e["id"]) and not copy.exists() and src.exists()
    assert s.remove(e["id"]) is False


def test_names_are_plain_english():
    assert display_name("Owl_Nightlight.gcode") == "Owl Nightlight"
    assert safe_remote_name("../../etc/pass wd?.gcode") == "pass wd_.gcode"
    assert safe_remote_name("x.exe") == "x.gcode"


# ---------------------------------------------------------------------------------------------------- who is next
SV = {"id": "sv08-max", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max", "online": True, "state": "complete",
      "capabilities": ["status", "start"]}
SV2 = {**SV, "id": "sv08-two", "name": "SV08 Two", "state": "idle"}
U1 = {"id": "u1", "name": "U1", "brand": "Snapmaker", "model": "U1", "online": True, "state": "idle",
      "capabilities": ["status", "start"]}


def entry(eid, name, target=None, brand="Sovol", model="SV08 Max"):
    return {"id": eid, "name": name, "target_printer": target,
            "prepared_for": {"printer_id": "sv08-max", "brand": brand, "model": model}}


def test_a_free_printer_with_a_next_job_gets_a_plain_prompt():
    """MUTATION: change the message, or drop the `state in FREE_STATES` filter."""
    out = ready_prompts([entry("a", "Owl Nightlight")], [SV])
    assert out == [{"printer_id": "sv08-max", "printer_name": "SV08 Max", "entry_id": "a",
                    "entry_name": "Owl Nightlight", "queue_id": "all", "queue_name": "All printers",
                    "message": "SV08 Max is free. Start Owl Nightlight?"}]


def test_a_printing_offline_or_errored_printer_is_never_prompted():
    for bad in ({"state": "printing"}, {"state": "paused"}, {"state": "error"}, {"state": "offline"},
                {"online": False}):
        assert ready_prompts([entry("a", "Owl")], [{**SV, **bad}]) == [], bad


def test_a_printer_that_cannot_be_started_from_the_hub_is_never_prompted():
    """MUTATION: drop the `"start" in capabilities` filter in `ready_prompts`. The app would say "Start X?" on a
    Snapmaker U1 or a Bambu and only refuse after the tap."""
    for caps in ([], ["status", "camera"], None):
        assert ready_prompts([entry("a", "Owl")], [{**SV, "capabilities": caps}]) == [], caps
    assert len(ready_prompts([entry("a", "Owl")], [SV])) == 1


async def test_the_list_offers_no_start_on_a_printer_without_start(hub, tmp_path):
    hub.drv["sv08-max"]._caps = ["status"]
    hub.drv["sv08-two"]._caps = ["status"]
    await add(hub, tmp_path)
    assert (await (await hub.get("/v1/queue", headers=hub.h)).json())["ready"] == []


def test_any_means_same_brand_and_model_and_a_named_target_means_exactly_that_printer():
    """MUTATION: make `compatible` always True; G-code for one machine would be offered to another."""
    assert compatible(entry("a", "x"), SV2) is True          # "any": same model, a different unit
    assert compatible(entry("a", "x"), U1) is False          # "any" never means a different machine
    assert compatible(entry("a", "x", target="sv08-max"), SV2) is False
    assert compatible(entry("a", "x", target="sv08-max"), SV) is True


def test_each_job_and_each_printer_is_offered_once_in_queue_order():
    jobs = [entry("a", "First"), entry("b", "Second"), entry("c", "Third", target="u1", brand="Snapmaker", model="U1")]
    out = ready_prompts(jobs, [SV, SV2, U1])
    assert [(p["entry_id"], p["printer_id"]) for p in out] == [("a", "sv08-max"), ("b", "sv08-two"), ("c", "u1")]
    assert [p["entry_id"] for p in ready_prompts(jobs, [SV])] == ["a"], "one printer, one prompt"
    assert [p["entry_id"] for p in ready_prompts(jobs, [SV], busy={"a"})] == ["b"], "a job already being sent is skipped"


# ---------------------------------------------------------------------------------------------------- the driver: free space
class SpaceOnly(Driver):
    """The smallest real Driver: it can report free space and send. `sent` counts real sends."""
    family = "moonraker"

    def __init__(self, free):
        super().__init__({"id": "p", "name": "Test printer", "family": "moonraker"}, "h")
        self.free, self.sent = free, 0

    async def connect(self, creds=None): ...
    async def close(self): ...
    capabilities = ["status"]

    async def status(self): return {"state": "idle"}

    async def free_space_bytes(self): return self.free

    async def _upload_gcode(self, local, remote_name, size, progress):
        self.sent += 1
        return remote_name


async def test_upload_checks_free_space_first_and_refuses_what_will_not_fit(tmp_path):
    """THE HARD RULE. MUTATION: delete the `require_room` call from `Driver.upload_gcode`. The file would be sent
    anyway (`sent == 1`) and this test fails."""
    f = gcode(tmp_path, "Owl_Nightlight.gcode", 5 * MB)
    d = SpaceOnly(free=2 * MB)
    with pytest.raises(NoRoom) as e:
        await d.upload_gcode(f, "Owl_Nightlight.gcode")
    assert d.sent == 0, "nothing may be sent to a printer that has no room"
    assert e.value.file_bytes == f.stat().st_size and e.value.free_bytes == 2 * MB
    assert "5 MB" in e.value.reason and "2 MB" in e.value.reason and "Test printer" in e.value.reason
    assert "nothing was deleted" in e.value.fix.lower()


async def test_upload_goes_ahead_when_there_is_room(tmp_path):
    """The other half, so the check above cannot pass by refusing everything. Also pins the reserve: a file that
    fits only by eating the safety margin is refused."""
    f = gcode(tmp_path, size=5 * MB)
    size = f.stat().st_size
    assert ROOM_RESERVE_BYTES == 64 * MB, "the margin is part of the promise made in HUB-API-CONTRACT.md"
    ok = SpaceOnly(free=size + 64 * MB)
    assert await ok.upload_gcode(f, "x.gcode") == "x.gcode" and ok.sent == 1
    tight = SpaceOnly(free=size + 64 * MB - 1)
    with pytest.raises(NoRoom):
        await tight.upload_gcode(f, "x.gcode")
    assert tight.sent == 0


async def test_a_printer_that_cannot_report_its_space_is_let_through(tmp_path):
    """The user's amendment: unknown free space is ATTEMPTED, not refused. MUTATION: make `require_room` raise on
    Unsupported again (the old rule); `sent` stays 0 and this fails."""
    class Blind(SpaceOnly):
        async def free_space_bytes(self):
            return await Driver.free_space_bytes(self)
    d = Blind(0)
    assert await d.upload_gcode(gcode(tmp_path), "x.gcode") == "x.gcode"
    assert d.sent == 1


async def test_a_printer_that_errors_when_asked_about_space_counts_as_unable_to_say(tmp_path):
    """The user's rule is about a printer that CANNOT CONFIRM its free space, and an HTTP error from the one
    endpoint that reports it is exactly that: the printer answered, and its answer was not a number. Before
    this, a 500 from `/server/files/directory` came back as a plain `DriverError`, the queue refused the
    job with a 502, and a printer that would have taken the file was denied.

    Being UNREACHABLE is a different thing and stays a refusal: nothing can be uploaded to a
    printer that is not answering, and calling that "unknown space" would hide the real reason.

    MUTATION: remove the `except DriverError -> Unsupported` arm in `MoonrakerDriver`.
    `free_space_bytes` then raises `DriverError`, which is not `Unsupported`, so `require_room`
    does not swallow it and the first assertion fails.
    """
    d = MoonrakerDriver({"id": "u1", "name": "U1", "family": "moonraker"}, "x.local")

    async def http_error(path, **kw):
        raise DriverError("HTTP 500 from /server/files/directory")

    d._get = http_error                                   # type: ignore[method-assign]
    with pytest.raises(Unsupported):
        await d.free_space_bytes()
    assert await d.require_room(10 * MB, "x.gcode") is None, "unknown space must let the job through"

    async def offline(path, **kw):
        raise PrinterOffline("cannot reach printer: ClientConnectorError")

    d._get = offline                                       # type: ignore[method-assign]
    with pytest.raises(PrinterOffline):
        await d.free_space_bytes()
    with pytest.raises(PrinterOffline):
        await d.require_room(10 * MB, "x.gcode")


async def test_a_known_shortfall_is_still_refused_whatever_the_amendment(tmp_path):
    """The rule the user actually asked for. MUTATION: delete the `free < size + ROOM_RESERVE_BYTES` branch."""
    d = SpaceOnly(free=1)
    with pytest.raises(NoRoom):
        await d.upload_gcode(gcode(tmp_path), "x.gcode")
    assert d.sent == 0


async def test_bambu_can_take_a_file_and_still_does_not_offer_to_start_it(tmp_path):
    """REWRITTEN, and the rewrite is the news. This test used to assert `Unsupported` -- that a Bambu could not
    be sent a file at all -- which was true and was the defect: nothing the hub sliced could reach the user's
    A1. The driver now wraps the plate as a `.gcode.3mf` and sends it over FTPS, proven against the real
    machine, so the refusal is gone.

    Two things it still pins. Bambu LAN gives the hub no way to read free space, so `require_room` returns
    None and the send is ATTEMPTED rather than refused -- the user's own amendment: a printer that cannot say
    how much room it has is not refused, and `QueueService._run` explains a failure in words. And `start` is
    still not declared, so the queue will not offer a Start it cannot honour; see `test_bambu_send.py` for
    why, and for the single constant that changes it.
    """
    d = BambuDriver({"id": "a1", "name": "A1", "family": "bambu"}, "h")
    assert "start" not in d.capabilities
    assert await d.require_room(1 << 30, "x.gcode") is None, "Bambu cannot report free space"
    with pytest.raises(PrinterOffline):
        # Host "h" does not resolve, so this reaches the transport and fails there. The point is
        # which exception arrives: `Unsupported` would mean the driver still refuses by design.
        await d.upload_gcode(gcode(tmp_path), "x.gcode")


def test_free_space_is_read_from_moonrakers_disk_usage():
    assert free_bytes_from_directory({"disk_usage": {"total": 10, "used": 4, "free": 6}}) == 6
    for junk in ({}, {"disk_usage": {}}, {"disk_usage": {"free": "lots"}}, {"disk_usage": {"free": -1}},
                 {"disk_usage": {"free": True}}):
        assert free_bytes_from_directory(junk) is None, junk


def test_an_upload_never_takes_the_name_of_a_file_already_on_the_printer():
    """MUTATION: return `wanted` unconditionally; Moonraker would overwrite the customer's file."""
    assert unused_name("a.gcode", {"b.gcode"}) == "a.gcode"
    assert unused_name("a.gcode", {"a.gcode"}) == "a (2).gcode"
    assert unused_name("a.gcode", {"a.gcode", "a (2).gcode"}) == "a (3).gcode"


def test_sizes_read_as_a_sentence():
    assert human_bytes(412 * MB) == "412 MB" and human_bytes(int(1.3 * 1024 * MB)) == "1.3 GB"


# ---------------------------------------------------------------------------------------------------- Moonraker, against a fake on localhost
class FakeMoonraker:
    def __init__(self, free=10 * 1024 * MB, existing=()):
        self.free, self.existing = free, list(existing)
        self.uploads: list[tuple[str, bytes]] = []
        self.upload_status = 201
        self.report_size: int | None = None
        self.hide_disk_usage = False

    def app(self):
        a = web.Application(client_max_size=64 * MB)
        a.router.add_get("/server/files/directory", self.directory)
        a.router.add_get("/server/files/list", self.list)
        a.router.add_post("/server/files/upload", self.upload)
        return a

    async def directory(self, request):
        res = {"dirs": [], "files": []}
        if not self.hide_disk_usage:
            res["disk_usage"] = {"total": 20 * 1024 * MB, "used": 1, "free": self.free}
        return web.json_response({"result": res})

    async def list(self, request):
        return web.json_response({"result": [{"path": n, "size": 1, "modified": 1.0} for n in self.existing]})

    async def upload(self, request):
        if self.upload_status >= 400:
            return web.Response(status=self.upload_status, text="disk is on fire")
        form = await request.post()
        f = form["file"]
        data = f.file.read()
        self.uploads.append((f.filename, data))
        return web.json_response({"item": {"path": f.filename, "size": self.report_size or len(data)}},
                                 status=self.upload_status)


@pytest.fixture
async def moon():
    fake = FakeMoonraker()
    server = TestServer(fake.app())
    await server.start_server()
    drv = MoonrakerDriver({"id": "sv08-max", "name": "SV08 Max", "family": "moonraker"}, "x")
    drv.base = f"http://{server.host}:{server.port}"
    drv._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12))
    yield fake, drv
    await drv._session.close()
    await server.close()


async def test_moonraker_refuses_a_file_that_will_not_fit_and_sends_nothing(moon, tmp_path):
    """THE HARD RULE against the real Moonraker driver. MUTATION: remove the `require_room` call in
    `Driver.upload_gcode` or make `MoonrakerDriver.free_space_bytes` return a constant: the fake receives the file."""
    fake, drv = moon
    fake.free = 1 * MB
    f = gcode(tmp_path, size=5 * MB)
    with pytest.raises(NoRoom) as e:
        await drv.upload_gcode(f, "Owl.gcode")
    assert fake.uploads == [] and "SV08 Max" in e.value.reason and "1 MB" in e.value.reason


async def test_moonraker_uploads_with_progress_and_verifies_the_size(moon, tmp_path):
    fake, drv = moon
    f = gcode(tmp_path, size=3 * MB)
    seen: list[tuple[int, int]] = []
    name = await drv.upload_gcode(f, "Owl.gcode", lambda s, t: seen.append((s, t)))
    assert name == "Owl.gcode" and fake.uploads == [("Owl.gcode", f.read_bytes())]
    assert seen and seen[-1] == (f.stat().st_size, f.stat().st_size), "progress must reach the full size"
    assert [s for s, _ in seen] == sorted(s for s, _ in seen)


async def test_a_big_upload_does_not_freeze_the_event_loop(moon, tmp_path, monkeypatch):
    """Other printers' status polling shares this loop. Each disk read is slowed to 50 ms; the loop must keep
    ticking at ~10 ms while the file goes. (aiohttp reads file payloads in an executor thread; this pins that,
    so a change to a synchronous read shows up here.)"""
    import time
    from printerpilot_hub.drivers import moonraker as m
    real = m._CountingReader.readinto
    reads = 0

    def slow(self, b):
        nonlocal reads
        reads += 1
        time.sleep(0.05)
        return real(self, b)
    monkeypatch.setattr(m._CountingReader, "readinto", slow)
    fake, drv = moon
    ticks = 0
    stop = False

    async def ticker():
        nonlocal ticks
        while not stop:
            await asyncio.sleep(0.01)
            ticks += 1
    t = asyncio.create_task(ticker())
    t0 = time.monotonic()
    # How much aiohttp reads at a time varies by version (64 KB in 3.10, 256 KB in 3.14): the file must be big enough to
    # take many slowed reads at either, or this measures nothing.
    await drv.upload_gcode(gcode(tmp_path, size=4 * MB), "Big.gcode")
    elapsed = time.monotonic() - t0
    stop = True
    await t
    assert reads >= 8 and elapsed > 0.3, f"the slowed reads must actually have happened ({reads} in {elapsed:.2f}s)"
    assert ticks > elapsed / 0.01 * 0.5, f"the loop ticked {ticks} times in {elapsed:.2f}s: it was blocked"


async def test_moonraker_does_not_overwrite_a_file_with_the_same_name(moon, tmp_path):
    fake, drv = moon
    fake.existing = ["Owl.gcode"]
    assert await drv.upload_gcode(gcode(tmp_path), "Owl.gcode") == "Owl (2).gcode"
    assert [n for n, _ in fake.uploads] == ["Owl (2).gcode"]


async def test_moonraker_that_does_not_report_its_disk_is_let_through(moon, tmp_path):
    fake, drv = moon
    fake.hide_disk_usage = True
    assert await drv.upload_gcode(gcode(tmp_path), "Owl.gcode") == "Owl.gcode"
    assert len(fake.uploads) == 1


async def test_moonraker_upload_failures_are_raised_with_words_not_swallowed(moon, tmp_path):
    from printerpilot_hub.drivers.base import DriverError
    fake, drv = moon
    fake.upload_status = 500
    with pytest.raises(DriverError) as e:
        await drv.upload_gcode(gcode(tmp_path), "Owl.gcode")
    assert "refused" in e.value.reason and e.value.fix
    fake.upload_status = 201
    fake.report_size = 7      # the printer says it stored a different number of bytes
    with pytest.raises(DriverError) as e:
        await drv.upload_gcode(gcode(tmp_path), "Owl.gcode")
    assert "incomplete" in e.value.fix


# ---------------------------------------------------------------------------------------------------- the routes
async def test_add_list_reorder_remove(hub, tmp_path):
    r, a = await add(hub, tmp_path, name="First")
    assert r.status == 201 and a["name"] == "First" and "file_name" not in a
    _, b = await add(hub, tmp_path, path=str(gcode(tmp_path, "Second_One.gcode")), printer="u1")
    assert b["name"] == "Second One" and b["target_printer"] == "u1"
    body = await (await hub.get("/v1/queue", headers=hub.h)).json()
    assert [e["name"] for e in body["entries"]] == ["First", "Second One"]
    r = await hub.put("/v1/queue/order", json={"order": [b["id"], a["id"]]}, headers=hub.h)
    assert r.status == 200 and [e["id"] for e in (await r.json())["entries"]] == [b["id"], a["id"]]
    r = await hub.put("/v1/queue/order", json={"order": [a["id"]]}, headers=hub.h)
    assert r.status == 409 and (await r.json())["fix"]
    assert (await hub.delete(f"/v1/queue/{a['id']}", headers=hub.h)).status == 200
    assert (await hub.delete(f"/v1/queue/{a['id']}", headers=hub.h)).status == 404
    body = await (await hub.get("/v1/queue", headers=hub.h)).json()
    assert [e["id"] for e in body["entries"]] == [b["id"]]


async def test_queue_needs_the_token(hub):
    for method, path in (("get", "/v1/queue"), ("post", "/v1/queue"), ("put", "/v1/queue/order"),
                         ("delete", "/v1/queue/x"), ("post", "/v1/queue/x/start"), ("get", "/v1/queue/x/transfer")):
        assert (await getattr(hub, method)(path)).status == 401, path


async def test_add_refuses_what_it_cannot_use_in_plain_english(hub, tmp_path):
    r, b = await add(hub, tmp_path, path=str(tmp_path / "nope.gcode"))
    assert r.status == 422 and b["reason"] and b["fix"]
    r, b = await add(hub, tmp_path, prepared_for="ghost")
    assert r.status == 422 and "prepared for" in b["fix"]
    r, b = await add(hub, tmp_path, printer="ghost")
    assert r.status == 404
    txt = tmp_path / "a.txt"
    txt.write_text("x")
    r, b = await add(hub, tmp_path, path=str(txt))
    assert r.status == 422


async def test_an_empty_hub_queue_lists_as_empty_not_as_an_error(hub):
    body = await (await hub.get("/v1/queue", headers=hub.h)).json()
    assert body["entries"] == [] and body["ready"] == []
    assert len(body["queues"]) == 4 and all(q["entry_ids"] == [] for q in body["queues"])


async def test_the_list_says_which_printer_is_free_and_what_to_start(hub, tmp_path):
    _, a = await add(hub, tmp_path, name="Owl Nightlight")
    body = await (await hub.get("/v1/queue", headers=hub.h)).json()
    assert body["ready"][0]["message"] in ("SV08 Max is free. Start Owl Nightlight?",
                                            "SV08 Two is free. Start Owl Nightlight?")
    assert all(p["printer_id"] != "u1" for p in body["ready"]), "a Snapmaker is not offered a Sovol file"
    hub.drv["sv08-max"].state = hub.drv["sv08-two"].state = "printing"
    body = await (await hub.get("/v1/queue", headers=hub.h)).json()
    assert body["ready"] == [], "nothing is offered while every capable printer is busy"


async def test_the_queue_never_starts_a_print_by_itself(hub, tmp_path):
    """MUTATION: call `start` from `view_with_ready` or from `queue_add`. A free, ready printer and a queued job
    must produce a prompt and NOTHING sent until someone taps Start."""
    await add(hub, tmp_path)
    await hub.get("/v1/queue", headers=hub.h)
    await asyncio.sleep(0.05)
    for d in hub.drv.values():
        assert d.uploads == [] and d.sent == []


async def test_start_uploads_then_starts_then_takes_it_off_the_queue(hub, tmp_path):
    _, a = await add(hub, tmp_path, printer="sv08-max")
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    assert r.status == 202
    t = await r.json()
    assert t["printer_id"] == "sv08-max" and t["state"] in ("uploading", "starting", "started")
    await settle(hub)
    drv = hub.drv["sv08-max"]
    assert drv.uploads == [("Owl_Nightlight.gcode", t["total_bytes"])]
    assert drv.sent == [("start", {"file": "Owl_Nightlight.gcode"})]
    t = await (await hub.get(f"/v1/queue/{a['id']}/transfer", headers=hub.h)).json()
    assert t["state"] == "started" and t["sent_bytes"] == t["total_bytes"]
    assert (await (await hub.get("/v1/queue", headers=hub.h)).json())["entries"] == []


async def test_a_shape_check_that_was_skipped_is_said_and_does_not_hold_up_the_send(hub, tmp_path):
    """This file has no part labels, so its shape cannot be checked. MUTATION: call that a STOP and the start is a 412; call it
    fine, as it was, and the customer is told nothing looks risky about a shape nobody looked at."""
    _, a = await add(hub, tmp_path, printer="sv08-max")
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    assert r.status == 202
    await settle(hub)
    assert hub.drv["sv08-max"].sent == [("start", {"file": "Owl_Nightlight.gcode"})]
    t = await (await hub.get(f"/v1/queue/{a['id']}/transfer", headers=hub.h)).json()
    assert t["state"] == "started"
    assert "did not check this print for overhangs or thin parts" in json.dumps(t["preflight"])
    assert "Nothing about this shape looks risky" not in json.dumps(t["preflight"])


async def test_a_start_says_it_is_checking_while_the_file_is_read_and_a_second_tap_is_refused(hub, tmp_path, monkeypatch):
    """MUTATION: list the transfer only after the check, as it was, and the queue shows nothing and takes the second tap."""
    from printerpilot_hub import preflight
    go, real = asyncio.Event(), preflight.run

    async def slow(*a, **kw):
        await go.wait()
        return await real(*a, **kw)
    monkeypatch.setattr(preflight, "run", slow)
    _, a = await add(hub, tmp_path, printer="sv08-max")
    url = f"/v1/queue/{a['id']}"
    first = asyncio.create_task(hub.post(f"{url}/start", headers=hub.h))
    for _ in range(200):
        if a["id"] in hub.ctx.queue_service.transfers:
            break
        await asyncio.sleep(0.01)
    assert (await (await hub.get(f"{url}/transfer", headers=hub.h)).json())["state"] == "checking"
    assert (await hub.post(f"{url}/start", headers=hub.h)).status == 409
    go.set()
    assert (await first).status == 202
    await settle(hub)
    assert hub.drv["sv08-max"].sent == [("start", {"file": "Owl_Nightlight.gcode"})]


async def test_start_refuses_a_cold_bed_copy_even_with_send_anyway(hub, tmp_path):
    """bed_floor.py: nothing prints with the bed under 50 C. The hub's copy is read again at start (an entry queued before the
    rule, or replaced since), and `send_anyway` does not reach it. MUTATION: remove the `cold_bed` check in
    `QueueService.start` (the response becomes 202 and the file is sent)."""
    _, a = await add(hub, tmp_path, printer="sv08-max")
    copy = hub.ctx.queue.file_path(hub.ctx.queue.get(a["id"]))
    copy.write_text("M140 S35\nM190 S35\n" + "G1 X1 Y1\n" * 100)
    for body_in in ({}, {"send_anyway": True}):
        r = await hub.post(f"/v1/queue/{a['id']}/start", json=body_in, headers=hub.h)
        body = await r.json()
        assert r.status == 422 and "35°C" in body["reason"] and "under 50°C" in body["reason"], body
    await settle(hub)
    drv = hub.drv["sv08-max"]
    assert drv.uploads == [] and drv.sent == [], "nothing sent, nothing started"


async def test_start_with_any_printer_picks_a_free_one_that_can_print_it(hub, tmp_path):
    hub.drv["sv08-max"].state = "printing"
    _, a = await add(hub, tmp_path)
    t = await (await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)).json()
    assert t["printer_id"] == "sv08-two"
    await settle(hub)


async def test_a_file_that_will_not_fit_is_refused_visibly_and_the_entry_stays(hub, tmp_path):
    """THE HARD RULE end to end. MUTATION: remove the `require_room` pre-check in `QueueService.start` (the
    response becomes 202 instead of 507) AND/OR the one in `Driver.upload_gcode`."""
    _, a = await add(hub, tmp_path, printer="sv08-max")
    drv = hub.drv["sv08-max"]
    drv.free = 1 * MB
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    body = await r.json()
    assert r.status == 507
    assert "Owl_Nightlight.gcode is 3 MB, but SV08 Max has only 1 MB free." == body["reason"]
    assert body["fix"] and body["file_bytes"] == a["size_bytes"] and body["free_bytes"] == 1 * MB
    await settle(hub)
    assert drv.uploads == [] and drv.sent == [], "nothing sent, nothing started"
    listed = (await (await hub.get("/v1/queue", headers=hub.h)).json())["entries"]
    assert [e["id"] for e in listed] == [a["id"]], "the entry stays where it was"
    assert listed[0]["problem"]["reason"] == body["reason"], "the refusal is on the entry, so the phone shows it"
    assert listed[0]["transfer"]["state"] == "refused"
    # and once there is room, the same entry goes through
    drv.free = 10 * 1024 * MB
    assert (await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)).status == 202
    await settle(hub)
    assert drv.uploads and (await (await hub.get("/v1/queue", headers=hub.h)).json())["entries"] == []


async def test_a_space_refusal_in_the_driver_alone_is_still_visible(hub, tmp_path):
    """Defence in depth: if the printer fills up between the pre-check and the send, the driver's own check refuses
    and the entry shows it. MUTATION: drop the `except NoRoom` in `_run`; the transfer would read `failed` with a
    generic message."""
    _, a = await add(hub, tmp_path, printer="sv08-max")
    drv = hub.drv["sv08-max"]
    drv.upload_error = NoRoom("Owl is 3 MB, but SV08 Max has only 1 MB free.", "Free some space.",
                              file_bytes=3 * MB, free_bytes=MB)
    assert (await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)).status == 202
    await settle(hub)
    t = await (await hub.get(f"/v1/queue/{a['id']}/transfer", headers=hub.h)).json()
    assert t["state"] == "refused" and "only 1 MB free" in t["reason"] and drv.sent == []
    assert (await (await hub.get("/v1/queue", headers=hub.h)).json())["entries"][0]["problem"]["reason"] == t["reason"]


async def test_printer_that_cannot_report_space_is_sent_the_file(hub, tmp_path):
    _, a = await add(hub, tmp_path, printer="sv08-max")
    drv = hub.drv["sv08-max"]

    async def blind():
        raise Unsupported("The hub cannot tell how much room this printer has.", "")
    drv.free_space_bytes = blind
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    assert r.status == 202 and (await r.json())["free_bytes"] is None
    await settle(hub)
    assert len(drv.uploads) == 1 and drv.sent == [("start", {"file": "Owl_Nightlight.gcode"})]


async def test_a_failed_send_to_a_printer_with_unknown_space_says_so(hub, tmp_path):
    """MUTATION: drop `_unknown_space_note`; the phone would not hear that the printer could not say beforehand."""
    from printerpilot_hub.drivers.base import DriverError
    _, a = await add(hub, tmp_path, printer="sv08-max")
    drv = hub.drv["sv08-max"]

    async def blind():
        raise Unsupported("x", "y")
    drv.free_space_bytes = blind
    drv.upload_error = DriverError("The printer refused the file (HTTP 500).", "Check the printer.")
    assert (await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)).status == 202
    await settle(hub)
    e = (await (await hub.get("/v1/queue", headers=hub.h)).json())["entries"][0]
    assert e["id"] == a["id"], "the entry stays"
    p = e["problem"]
    assert p["reason"].startswith("The printer refused") and "could not tell the hub how much room" in p["fix"]
    assert "Nothing was deleted" in p["fix"] and drv.sent == []


@pytest.mark.parametrize("state", ["printing", "paused", "error"])
async def test_start_is_refused_while_the_printer_is_busy(hub, tmp_path, state):
    """MUTATION: drop the FREE_STATES check in `start`. This is the printer-safety rule for the queue."""
    _, a = await add(hub, tmp_path, printer="sv08-max")
    hub.drv["sv08-max"].state = state
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    assert r.status == 409 and state in (await r.json())["reason"]
    assert hub.drv["sv08-max"].uploads == []


async def test_start_refused_when_the_printer_cannot_be_started_from_the_hub(hub, tmp_path):
    """The Snapmaker U1 has no `start` capability. The file must not be sent to a printer that then cannot run it."""
    hub.drv["u1"]._caps = [c for c in hub.drv["u1"]._caps if c != "start"]
    _, a = await add(hub, tmp_path, printer="u1", prepared_for="u1")
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    assert r.status == 422 and "cannot start prints on U1" in (await r.json())["reason"]
    assert hub.drv["u1"].uploads == []


async def test_start_refused_for_the_wrong_machine(hub, tmp_path):
    _, a = await add(hub, tmp_path)                      # prepared for a Sovol SV08 Max, any printer
    r = await hub.post(f"/v1/queue/{a['id']}/start", json={"printer": "u1"}, headers=hub.h)
    assert r.status == 422 and "not for U1" in (await r.json())["reason"]
    assert hub.drv["u1"].uploads == []


async def test_start_refused_when_the_kill_switch_is_on(hub, tmp_path):
    _, a = await add(hub, tmp_path, printer="sv08-max")
    (paths.claude_dir() / "kill_switch").write_text("")
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    assert r.status == 503 and hub.drv["sv08-max"].uploads == []


async def test_a_failed_upload_leaves_the_entry_and_says_why(hub, tmp_path):
    from printerpilot_hub.drivers.base import PrinterOffline
    _, a = await add(hub, tmp_path, printer="sv08-max")
    drv = hub.drv["sv08-max"]
    drv.upload_error = PrinterOffline("Lost contact with the printer while sending the file.", "Check the printer.")
    assert (await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)).status == 202
    await settle(hub)
    e = (await (await hub.get("/v1/queue", headers=hub.h)).json())["entries"][0]
    assert e["id"] == a["id"] and e["transfer"]["state"] == "failed"
    assert e["problem"]["reason"].startswith("Lost contact") and e["problem"]["fix"] == "Check the printer."
    assert drv.sent == []


async def test_an_unexpected_error_is_still_reported_not_swallowed(hub, tmp_path):
    """MUTATION: delete the final `except Exception` in `_run`; the transfer would sit at `uploading` forever."""
    _, a = await add(hub, tmp_path, printer="sv08-max")
    hub.drv["sv08-max"].upload_error = RuntimeError("boom")
    await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    await settle(hub)
    t = await (await hub.get(f"/v1/queue/{a['id']}/transfer", headers=hub.h)).json()
    assert t["state"] == "failed" and t["reason"] and t["fix"]
    assert "boom" not in t["reason"], "no internal text on the phone"
    assert any("boom" in str(x) for x in AuditLog().read()), "but the cause is in the audit log"


async def test_the_start_is_refused_if_the_printer_got_busy_during_the_upload(hub, tmp_path):
    _, a = await add(hub, tmp_path, printer="sv08-max")
    drv = hub.drv["sv08-max"]
    drv.gate = asyncio.Event()
    assert (await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)).status == 202
    await asyncio.sleep(0.02)
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    assert r.status == 409, "a second tap while it is sending is refused"
    assert (await hub.delete(f"/v1/queue/{a['id']}", headers=hub.h)).status == 409, "and it cannot be removed mid-send"
    drv.state = "printing"       # someone started something from the printer's own screen
    drv.gate.set()
    await settle(hub)
    t = await (await hub.get(f"/v1/queue/{a['id']}/transfer", headers=hub.h)).json()
    assert t["state"] == "failed" and "printing" in t["reason"] and drv.sent == []


async def test_candidates_are_ready_adapt_results_not_already_queued(hub, tmp_path):
    from printerpilot_hub.adapt.engine import AdaptResult, AdaptService, Job
    svc = AdaptService(lambda: None)
    ok = gcode(tmp_path, "Owl_Nightlight.gcode")
    svc.jobs["j1"] = Job("j1", time.time(), "sv08-max", state="done",
                         result=AdaptResult(True, "ready", "sv08-max", "SV08 Max", "owl_nightlight.3mf", "ok",
                                            gcode_path=str(ok)))
    svc.jobs["j2"] = Job("j2", time.time(), "sv08-max", state="done",
                         result=AdaptResult(False, "cannot", "sv08-max", "SV08 Max", "big.3mf", "no"))
    svc.jobs["j3"] = Job("j3", time.time(), "sv08-max", state="running")
    hub.ctx.adapt = svc
    c = await (await hub.get("/v1/queue/candidates", headers=hub.h)).json()
    assert [x["adapt_job"] for x in c] == ["j1"] and c[0]["name"] == "owl nightlight"
    r = await hub.post("/v1/queue", json={"adapt_job": "j1"}, headers=hub.h)
    added = await r.json()
    assert r.status == 201 and added["prepared_for"]["printer_id"] == "sv08-max"
    # Named after the MODEL, not the sliced file (Make queued "plate 1"; real-maker check).
    # MUTATION: drop the source_name fallback in /v1/queue -> "Owl Nightlight" from the G-code name, or "plate 1" -> red.
    assert added["name"] == "owl nightlight"
    assert await (await hub.get("/v1/queue/candidates", headers=hub.h)).json() == [], "already queued"
    assert (await hub.post("/v1/queue", json={"adapt_job": "j2"}, headers=hub.h)).status == 404
    ok.unlink()
    assert (await hub.post("/v1/queue", json={"adapt_job": "j1"}, headers=hub.h)).status == 404


async def test_a_damaged_queue_is_visible_in_health_and_on_the_list(hub, tmp_path):
    await add(hub, tmp_path)
    hub.ctx.queue.path.write_text("garbage")
    r = await hub.get("/v1/queue", headers=hub.h)
    assert r.status == 503 and (await r.json())["fix"]
    h = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert h["queue"]["ok"] is False and h["queue"]["error"]


async def test_a_file_the_hub_sends_is_kept_with_its_print(hub, tmp_path):
    """Every print keeps its files (print_files.py): the hub's own send hands its G-code over at once, exactly, rather
    than leaving it to be fetched back from the printer later. MUTATION: drop the `on_sent` call in `QueueService._run`."""
    src = gcode(tmp_path)
    _, a = await add(hub, tmp_path, printer="sv08-max", path=str(src))
    sent = Path(src).read_bytes()
    r = await hub.post(f"/v1/queue/{a['id']}/start", headers=hub.h)
    assert r.status == 202
    await settle(hub)
    pf = hub.ctx.print_files
    assert pf is not None
    v = pf.view(pf.find("sv08-max", "Owl_Nightlight.gcode"))
    assert v["gcode"]["state"] == "kept" and Path(v["gcode"]["path"]).read_bytes() == sent


def test_a_startable_job_with_no_start_offered_says_why():
    """Review C9. MUTATION: make `blocked_reasons` return {} -- red."""
    from printerpilot_hub.print_queue import blocked_reasons
    e = entry("a", "Owl")
    for printer, words in (({**SV, "state": "printing"}, "SV08 Max is printing"),
                           ({**SV, "state": "paused"}, "SV08 Max is paused"),
                           ({**SV, "online": False}, "SV08 Max is offline")):
        ready = ready_prompts([e], [printer])
        assert ready == []
        why = blocked_reasons([e], [printer], ready)
        assert why["a"] == f"Can't start yet: {words}."
    assert blocked_reasons([e], [SV], ready_prompts([e], [SV])) == {}, "an offered job has no blocked reason"
    assert "no printer" in blocked_reasons([e], [U1], [])["a"]


def test_a_job_made_for_a_busy_printer_says_why_the_free_ones_are_passed_over():
    """Real-maker check: an "Any printer" job made for the SV08 Max said only "Can't start yet: SV08 Max is printing."
    while the U1 sat free. It is right to wait (G-code is for one machine), and now says so.
    MUTATION: drop the `passed_over` wording -- red."""
    from printerpilot_hub.print_queue import blocked_reasons
    e = entry("a", "Spring newt")
    printers = [{**SV, "state": "printing"}, U1]
    why = blocked_reasons([e], printers, ready_prompts([e], printers))["a"]
    assert why == ("Can't start yet: SV08 Max is printing. This file was made for SV08 Max, so the other printers in this "
                   "queue can't print it. Prepare it again to print it on another printer now.")
    # Nothing else free in the queue: the plain sentence, unchanged.
    assert blocked_reasons([e], [{**SV, "state": "printing"}], [])["a"] == "Can't start yet: SV08 Max is printing."
