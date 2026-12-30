"""Nothing starts on a Bambu with the bed under 50 C: the hub reads the file on the printer before every start.

NOTHING HERE TOUCHES A PRINTER. The FTP service is a fake holding bytes, and `_send_and_hear` (the MQTT publish) records
what it was handed. Everything between is the hub's own code.

NOT measured: that a real H3C or A1 answers `MDTM`, or how long reading a large file back from one takes.
"""
from __future__ import annotations

import asyncio
import io
import threading
import time
import zipfile
from ftplib import error_perm

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import bed_floor, bed_verdicts, paths
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers import bambu
from printerpilot_hub.drivers.base import BadArgs, DriverError
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app
from test_h3c_queue_start import DEV_MODE_FUN, h3c_state
from test_tower_shape import tower

HOT = "M140 S65\nM190 S65\nG1 X10 Y10 E1\nG1 X20 Y10 E1\n"
COLD = "M140 S35\nM190 S35\nG1 X10 Y10 E1\n"
SILENT = "; textured_plate_temp = 65\n; first_layer_bed_temperature = 65\nG28\nG1 X10 Y10 E1\n"
END_OFF = "G1 E-0.8 F1800\nM140 S0\n"


def project(*plates: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for i, g in enumerate(plates, 1):
            z.writestr(f"Metadata/plate_{i}.gcode", g)
    return out.getvalue()


class Ftp:
    """The calls the check makes: `SIZE`, `MDTM`, `LIST`, `RETR`."""

    def __init__(self, files: dict[str, bytes], *, mdtm: bool = True):
        self.files, self.when, self.mdtm = dict(files), {p: "20261226100000" for p in files}, mdtm
        self.reads: list[str] = []
        self.during_read = None
        self.fail_reads = 0

    def voidcmd(self, cmd):
        if not cmd.startswith("MDTM "):
            return "200 ok"
        if not self.mdtm:
            raise error_perm("502 Command not implemented")
        path = cmd[5:]
        if path not in self.files:
            raise error_perm("550 no such file")
        return "213 " + self.when[path]

    def size(self, path):
        if path not in self.files:
            raise error_perm("550 no such file")
        return len(self.files[path])

    def retrlines(self, cmd, callback):
        folder = cmd[len("LIST "):].rstrip("/")
        for path, data in self.files.items():
            if path.rsplit("/", 1)[0] == folder:
                callback(f"-rw-rw-rw-   1 root  root  {len(data)} Dec 26 10:00 {path.rsplit('/', 1)[1]}")

    def retrbinary(self, cmd, callback):
        path = cmd[len("RETR "):]
        self.reads.append(path)
        if self.fail_reads:
            self.fail_reads -= 1
            raise OSError("the printer dropped the transfer")
        callback(self.files[path])
        if self.during_read:
            self.during_read()

    def quit(self):
        pass


class Printer(bambu.BambuDriver):
    def __init__(self, ftp: Ftp, model: str = "H3C"):
        pid = "bambu-" + model.lower()
        super().__init__({"id": pid, "name": "Bambu " + model, "family": "bambu", "brand": "Bambu Lab", "model": model},
                         "192.0.2.10", {"serial": "31B8BP000000000"})
        self._state = h3c_state(DEV_MODE_FUN) if model == "H3C" else {"gcode_state": "IDLE"}
        self._client, self._connected, self._last_msg = object(), True, time.monotonic()
        self.ftp, self.published = ftp, []

    def _ftp(self):
        return self.ftp

    async def _send_and_hear(self, payload):
        self.published.append(payload)
        return {"ok": True}


@pytest.fixture(autouse=True)
def a1_start_on(monkeypatch):
    """The A1's start is off today; it is held to the same floor for the day it is switched on."""
    monkeypatch.setattr(bambu, "START_ENABLED_MODELS", frozenset({"h3c", "a1"}))


def args_for(d: Printer, name: str) -> dict:
    """A start as the app sends it: the file list's PATH (``/x.gcode.3mf`` on an H3C, ``/cache/x.gcode.3mf`` on an A1). The
    H3C has several tools, so it needs the hub's record of the file and its trays."""
    path = f"{d._upload_dir()}/{name}"
    if not d._multi_tool():
        return {"file": path}
    d._sent_projects[name] = {"project": "", "meta": {"trays": {"1": 512}}, "md5": None, "objects": [], "slice_meta": {},
                              "filaments": [{"id": 1, "type": "PETG", "colour_hex": "#757575", "tool": 1}]}
    return {"file": path, "trays": {"1": 512}, "mapping_confirmed": True}


def one(content: bytes, model: str = "H3C", name: str = "part.gcode.3mf", **ftp_kw):
    d = Printer(Ftp({}, **ftp_kw), model)
    folder = d._upload_dir()
    d.ftp.files[f"{folder}/{name}"] = content
    d.ftp.when[f"{folder}/{name}"] = "20261226100000"
    return d, f"{folder}/{name}"


async def refused(d: Printer, args: dict) -> str:
    with pytest.raises(BadArgs) as e:
        await d.send("start", args)
    assert d.published == [], "nothing may reach the printer"
    assert "Nothing was started" in e.value.reason
    return e.value.reason


@pytest.mark.parametrize("model", ["H3C", "A1"])
async def test_a_cold_file_on_the_printer_is_refused_and_a_hot_one_starts(model):
    d, _ = one(project(COLD + END_OFF), model)
    assert "heats the bed to only 35°C" in await refused(d, args_for(d, "part.gcode.3mf"))
    d, path = one(project(HOT + END_OFF), model)
    assert await d.send("start", args_for(d, "part.gcode.3mf")) == {"ok": True}
    assert d.ftp.reads == [path] and d.published[0]["print"]["command"] == "project_file"


@pytest.mark.parametrize("content,words", [
    (project(HOT, COLD), "plate_2.gcode) heats the bed to only 35°C"),
    (project(HOT, SILENT), "plate_2.gcode) never sets the bed"),
    (project(SILENT), "never sets the bed"),
    (project("M140 S0\nM190 S0\n"), "never heats the bed"),
    (project(HOT + "M140 S40\nG1 X5 Y5 E2\n" + END_OFF), "lowers the bed to 40°C"),
    (project(), "holds no sliced G-code"),
])
async def test_every_plate_and_every_layer_is_read(content, words):
    d, _ = one(content)
    assert words in await refused(d, args_for(d, "part.gcode.3mf"))


async def test_a_cool_down_after_the_last_plastic_does_not_count():
    d, _ = one(project(HOT + "G1 E-0.8 F1800\nG1 X0 Y200 F9000\nM190 R35\nG1 E-2\nM140 S0\n"))
    assert await d.send("start", args_for(d, "part.gcode.3mf")) == {"ok": True}


@pytest.mark.parametrize("model", ["H3C", "A1"])
async def test_a_tower_too_thin_is_asked_about_once_then_starts(model, monkeypatch):
    monkeypatch.setattr(bed_verdicts, "_told", {})
    d, path = one(project(HOT + tower(12, 36, 218, kind="TPU").decode() + END_OFF), model)
    assert "218 mm tall but only 12 mm thick" in await refused(d, args_for(d, "part.gcode.3mf"))
    assert await d.send("start", args_for(d, "part.gcode.3mf")) == {"ok": True}
    assert d.ftp.reads == [path], "the second start answers from the kept verdict"


def test_cooling_is_found_across_read_chunks(tmp_path, monkeypatch):
    monkeypatch.setattr(bed_floor, "CHUNK", 7)
    cold_then_prints = tmp_path / "a.gcode"
    cold_then_prints.write_text(HOT + "M140 S40\nG1 X5 Y5 E.4\n")
    cool_at_end = tmp_path / "b.gcode"
    cool_at_end.write_text(HOT + "M140 S40\nG1 E-2\n")
    assert bed_floor.check_every_plate(cold_then_prints, "a") is not None
    assert bed_floor.check_every_plate(cool_at_end, "b") is None


async def test_a_plain_gcode_file_is_read_too():
    d, _ = one(COLD.encode(), "A1", "part.gcode")
    assert "35°C" in await refused(d, {"file": "part.gcode"})


@pytest.mark.parametrize("content", [b"PK\x03\x04 not really a zip", None])
async def test_a_file_that_cannot_be_read_is_refused_after_two_tries(content):
    d, path = one(content or project(HOT))
    if content is None:
        d.ftp.fail_reads = 2
    assert "could not read part.gcode.3mf" in await refused(d, args_for(d, "part.gcode.3mf"))


async def test_one_dropped_transfer_is_tried_again():
    d, path = one(project(HOT))
    d.ftp.fail_reads = 1
    assert await d.send("start", args_for(d, "part.gcode.3mf")) == {"ok": True}
    assert d.ftp.reads == [path, path]


async def test_a_file_that_is_not_there_is_refused():
    d, _ = one(project(HOT))
    assert "could not read" in await refused(d, args_for(d, "gone.gcode.3mf"))


async def test_the_verdict_is_kept_until_the_name_size_or_time_changes():
    d, path = one(project(HOT))
    a = args_for(d, "part.gcode.3mf")
    await d.send("start", a)
    await d.send("start", a)
    assert d.ftp.reads == [path], "the same file is not read twice"
    d.ftp.files[path], d.ftp.when[path] = project(COLD), "20261226100001"
    d.published.clear()
    await refused(d, a)
    assert d.ftp.reads == [path, path]


async def test_without_mdtm_the_file_is_read_at_every_start():
    d, path = one(project(HOT), mdtm=False)
    a = args_for(d, "part.gcode.3mf")
    await d.send("start", a)
    await d.send("start", a)
    assert d.ftp.reads == [path, path]


async def test_a_file_replaced_while_it_was_checked_is_checked_again():
    d, path = one(project(HOT))

    def swap():
        d.ftp.during_read = None
        d.ftp.files[path], d.ftp.when[path] = project(COLD), "20261226100009"
    d.ftp.during_read = swap
    assert "35°C" in await refused(d, args_for(d, "part.gcode.3mf"))


async def test_a_second_tap_while_checking_does_not_start_twice():
    d, _ = one(project(HOT))
    a = args_for(d, "part.gcode.3mf")
    go = threading.Event()
    d.ftp.during_read = lambda: go.wait(5)
    first = asyncio.create_task(d.send("start", a))
    await asyncio.sleep(0.05)
    with pytest.raises(DriverError) as e:
        await d.send("start", a)
    assert "already being checked" in e.value.reason
    go.set()
    assert await first == {"ok": True}
    assert len(d.published) == 1


async def test_a_printer_that_became_busy_during_the_check_is_not_started():
    d, _ = one(project(HOT))
    a = args_for(d, "part.gcode.3mf")
    d.ftp.during_read = lambda: d._state.update(gcode_state="RUNNING")
    with pytest.raises(DriverError) as e:
        await d.send("start", a)
    assert "became busy" in e.value.reason and d.published == []


async def test_the_kill_switch_switched_on_during_the_check_stops_the_start(monkeypatch):
    d, _ = one(project(HOT))
    on = []
    d.ftp.during_read = lambda: on.append(1)
    monkeypatch.setattr(paths, "kill_switch_active", lambda: bool(on))
    with pytest.raises(DriverError):
        await d.send("start", args_for(d, "part.gcode.3mf"))
    assert d.published == []


# ------------------------------------------------------------------------------------------------ every route
# The app's three (Files "Print this file", a chat print proposal, the desktop app) are one request: POST /commands.
# The queue has two ways of its own (a file already on the printer, below; a file it sends and then starts, in
# test_h3c_queue_start.py). "Print again", a retry and "ready means loaded" are one of these. The hub has no scheduled start.
@pytest.fixture
async def hub(isolated_dirs):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h, c.ctx, c.mgr = {"Authorization": f"Bearer {token}"}, ctx, mgr
    yield c
    if ctx.queue_service:
        await ctx.queue_service.close()
    await ctx.cameras.close()
    await c.close()
    store.close()


def put(hub, d: Printer):
    pid = d.identity["id"]
    hub.mgr.entries[pid] = {**d.identity, "colour": "#3D9BFF", "host": "192.0.2.10", "shape": "single"}
    hub.mgr.drivers[pid] = d
    hub.mgr.connected.add(pid)
    return pid


@pytest.mark.parametrize("model", ["H3C", "A1"])
async def test_the_command_route_refuses_a_cold_file_in_words(hub, model):
    d, _ = one(project(COLD), model)
    pid = put(hub, d)
    body = {"action": "start", "args": args_for(d, "part.gcode.3mf"), "expect_state": await d.current_state()}
    r = await hub.post(f"/v1/printers/{pid}/commands", json=body, headers=hub.h)
    if r.status == 428:
        body["confirm_token"] = (await r.json())["confirm_token"]
        r = await hub.post(f"/v1/printers/{pid}/commands", json=body, headers=hub.h)
    got = await r.json()
    assert r.status == 422 and "35°C" in got["reason"], got
    assert d.published == []


async def test_a_file_the_hub_sends_is_checked_from_its_own_bytes_and_not_read_back(tmp_path):
    """The queue's upload: what was just sent is known, so the start does not download it again."""
    d = Printer(Ftp({}), "A1")
    local = tmp_path / "plate.gcode.3mf"
    local.write_bytes(project(HOT))
    path = f"{d._upload_dir()}/plate.gcode.3mf"
    d.ftp.files[path], d.ftp.when[path] = local.read_bytes(), "20261226100000"
    await asyncio.to_thread(d._remember_sent_verdict, "plate.gcode.3mf", local)
    assert await d.send("start", {"file": "plate.gcode.3mf"}) == {"ok": True}
    assert d.ftp.reads == []


# ------------------------------------------------------------------------------------- the path the phone really sends
async def command(hub, pid: str, d: Printer, args: dict):
    """The phone's request, confirmed if a card is asked for, as far as the published command."""
    body = {"action": "start", "args": args, "expect_state": await d.current_state()}
    r = await hub.post(f"/v1/printers/{pid}/commands", json=body, headers=hub.h)
    if r.status == 428:
        body["confirm_token"] = (await r.json())["confirm_token"]
        r = await hub.post(f"/v1/printers/{pid}/commands", json=body, headers=hub.h)
    return r.status, await r.json()


@pytest.mark.parametrize("model", ["H3C", "A1"])
@pytest.mark.parametrize("key", ["file", "filename"])          # "filename" is the reprint sheet's spelling
async def test_a_warm_file_named_by_its_path_starts(hub, model, key):
    d, path = one(project(HOT), model)
    args = args_for(d, "part.gcode.3mf")
    args[key] = args.pop("file")
    assert args[key] == path
    status, got = await command(hub, put(hub, d), d, args)
    assert status == 200, got
    assert [p["print"]["subtask_name"] for p in d.published] == ["part"], d.published
    assert d.ftp.reads == [path]


@pytest.mark.parametrize("model", ["H3C", "A1"])
@pytest.mark.parametrize("key", ["file", "filename"])
async def test_a_cold_or_missing_file_named_by_its_path_does_not_start(hub, model, key):
    d, _ = one(project(COLD), model)
    pid = put(hub, d)
    for name, words in (("part.gcode.3mf", "35°C"), ("gone.gcode.3mf", "could not read")):
        args = args_for(d, name)
        args[key] = args.pop("file")
        status, got = await command(hub, pid, d, args)
        assert status == 422 and words in got["reason"], got
    assert d.published == []


@pytest.mark.parametrize("model,other", [("H3C", "/cache/part.gcode.3mf"), ("A1", "/part.gcode.3mf")])
async def test_the_same_name_in_another_folder_is_never_swapped_in(hub, model, other):
    """The hot file is where a start runs from; the one tapped is a cold one elsewhere. Neither may print."""
    d, _ = one(project(HOT), model)
    d.ftp.files[other], d.ftp.when[other] = project(COLD), "20261226100000"
    status, got = await command(hub, put(hub, d), d, {**args_for(d, "part.gcode.3mf"), "file": other})
    assert status == 422 and "folder" in got["reason"], got
    assert d.published == [] and d.ftp.reads == []


@pytest.mark.parametrize("bad", ["/usr/part.gcode.3mf", "/cache/../part.gcode.3mf", "cache/x/part.gcode.3mf"])
async def test_a_path_that_is_not_a_job_folder_is_refused(bad):
    d, _ = one(project(HOT), "A1")
    with pytest.raises(BadArgs):
        await d.send("start", {"file": bad})
    assert d.published == []


async def queued(hub, d: Printer, path: str) -> dict:
    """A file already on the printer, queued and then started from the queue."""
    pid = put(hub, d)
    r = await hub.post("/v1/queue", json={"printer_file": {"printer": pid, "path": path}}, headers=hub.h)
    assert r.status == 201, await r.text()
    eid = (await r.json())["id"]
    r = await hub.post(f"/v1/queue/{eid}/start", headers=hub.h, json={"printer": pid})
    assert r.status == 202, await r.text()
    await hub.ctx.queue_service.wait_idle()
    return await (await hub.get(f"/v1/queue/{eid}/transfer", headers=hub.h)).json()


async def test_a_queued_printer_file_on_an_a1_starts_when_it_is_warm(hub):
    d, path = one(project(HOT), "A1")
    t = await queued(hub, d, path)
    assert [p["print"]["subtask_name"] for p in d.published] == ["part"], t


async def test_a_queued_printer_file_on_an_a1_does_not_start_when_it_is_cold(hub):
    d, path = one(project(COLD), "A1")
    t = await queued(hub, d, path)
    assert t["state"] == "failed" and "35°C" in t["reason"] and d.published == [], t




async def test_a_busy_printer_is_asked_for_no_file():
    d, _ = one(project(HOT))
    args = args_for(d, "part.gcode.3mf")
    d._state["gcode_state"] = "RUNNING"
    with pytest.raises(DriverError):
        await d.send("start", args)
    assert d.ftp.reads == [] and d.published == []


class SlowFtp(Ftp):
    """A transfer that trickles: many small pieces, each a moment apart."""
    taken = 0

    def retrbinary(self, cmd, callback):
        self.reads.append(cmd[len("RETR "):])
        data = self.files[cmd[len("RETR "):]]
        for i in range(0, len(data), max(1, len(data) // 50)):
            time.sleep(0.01)
            callback(data[i:i + max(1, len(data) // 50)])
            self.taken += 1


class StuckFtp(Ftp):
    """A transfer that never gets anywhere until it is let go."""
    release = threading.Event()

    def retrbinary(self, cmd, callback):
        self.reads.append(cmd[len("RETR "):])
        self.release.wait(10)
        raise OSError("gave up")


@pytest.mark.parametrize("ftp", [SlowFtp, StuckFtp])
async def test_a_read_past_the_time_limit_is_refused_and_nothing_starts_afterwards(ftp, monkeypatch):
    d = Printer(ftp({}), "A1")
    path = f"{d._upload_dir()}/part.gcode.3mf"
    d.ftp.files[path], d.ftp.when[path] = project(HOT), "20261226100000"
    monkeypatch.setattr(d, "BED_CHECK_LIMIT_S", 0.1)
    began = time.monotonic()
    words = await refused(d, args_for(d, "part.gcode.3mf"))
    assert time.monotonic() - began < 5 and "could not read" in words, words
    if ftp is StuckFtp:
        StuckFtp.release.set()
    await asyncio.sleep(0.8)                      # long enough for the whole slow transfer: still nothing is published
    assert d.published == [] and d.ftp.reads == [path], "no second try past the limit"
    if ftp is SlowFtp:
        assert d.ftp.taken < 25, "the download itself is dropped at the limit, not read to the end behind the refusal"


@pytest.mark.parametrize("after", ["G1 X20 Y10 E1\n", "g1 x20 y10 e1\n", "G01 X5. Y1 E.5\n", "  N7 G1 X.5 E.4\n"])
async def test_a_bed_switched_off_with_printing_still_to_come_is_refused(after):
    d, _ = one(project(HOT + "M140 S0\n" + after), "A1")
    assert "switches the bed off" in await refused(d, args_for(d, "part.gcode.3mf"))


@pytest.mark.parametrize("after", ["g1 x20 y10 e1\n", "G1 X.5 E.4\n"])
async def test_a_bed_cooled_below_the_floor_with_printing_still_to_come_is_refused(after):
    d, _ = one(project(HOT + "M140 S40\n" + after), "A1")
    assert "lowers the bed to 40°C" in await refused(d, args_for(d, "part.gcode.3mf"))


@pytest.mark.parametrize("model", ["H3C", "A1"])
async def test_a_path_start_checks_the_very_file_it_prints(model, monkeypatch):
    """The check is given the bare name (a path would put its temporary copy outside its own folder), and the file it
    reads is the one the print's URL names."""
    d, path = one(project(HOT), model)
    asked, real = [], d._bed_check_once
    monkeypatch.setattr(d, "_bed_check_once", lambda p, n, deadline: asked.append((p, n)) or real(p, n, deadline))
    assert await d.send("start", args_for(d, "part.gcode.3mf")) == {"ok": True}
    assert asked == [(path, "part.gcode.3mf")] and d.published[0]["print"]["url"] == "ftp://" + path


async def test_each_plate_switching_its_bed_off_at_its_own_end_is_fine():
    d, _ = one(project(HOT + END_OFF, HOT + END_OFF), "A1")
    assert await d.send("start", args_for(d, "part.gcode.3mf")) == {"ok": True}


async def test_after_a_restart_the_hub_still_knows_what_it_sent(tmp_path):
    """A mapped start needs the hub's record of the file; without it the H3C says it did not slice it."""
    d, path = one(project(HOT), "H3C")
    args = args_for(d, "part.gcode.3mf")
    kept = tmp_path / "filed.gcode.3mf"
    kept.write_bytes(project(HOT))
    rec = d._sent_projects.pop("part.gcode.3mf")
    from printerpilot_hub.slicer import bambu_cli
    real = bambu_cli.read_slice_info                      # what an upload records, from the project's own slice facts
    bambu_cli.read_slice_info = lambda _p: {**rec, "gcode_md5": None, "meta": {}}
    try:
        d._remember_project("part.gcode.3mf", kept, rec["meta"])
    finally:
        bambu_cli.read_slice_info = real
    assert "part.gcode.3mf" in d._kept_projects()
    d._sent_projects["part.gcode.3mf"]["size"] = len(d.ftp.files[path])      # as the upload records it
    d._keep_project("part.gcode.3mf")
    again = Printer(d.ftp, "H3C")
    assert await again.send("start", args) == {"ok": True}
    assert again.published[0]["print"]["url"] == "ftp:///part.gcode.3mf"

    other = Printer(d.ftp, "H3C")                        # another file has since been put there under the same name
    d.ftp.files[path], d.ftp.when[path] = project(HOT, HOT), "20261227100000"
    assert "not the file PrinterPilot sent" in await refused(other, args)


def test_one_plate_switching_its_bed_off_says_nothing_about_the_next(tmp_path):
    """``read_file`` runs the plates together (the queue reads this way): the next one is its own print."""
    p = tmp_path / "two.gcode.3mf"
    p.write_bytes(project(HOT + END_OFF, "G1 X1 Y1 E1\n"))
    assert bed_floor.refusal(bed_floor.read_file(p)) is None


def test_the_wait_for_a_whole_file_is_thirteen_minutes_under_the_phones_fifteen():
    from printerpilot_hub.drivers import moonraker
    assert bambu.BambuDriver.BED_CHECK_LIMIT_S == moonraker.MoonrakerDriver.BED_CHECK_LIMIT_S == 780


def packed(current: int, target: int) -> dict:
    """``device`` as an H2-class printer reports its bed: one number, the target in the high 16 bits."""
    return {"bed": {"info": {"temp": target << 16 | current}, "state": 0}, "bed_temp": target << 16 | current}


def flat(current, target) -> dict:
    return {"bed_temper": current, "bed_target_temper": target}


# Invented reports in the shape of the H3C's recorded ones. ``None``: the resume is not refused.
@pytest.mark.parametrize("state,refused_for", [
    # the packed target is 50 or more
    ({"device": packed(65, 65)}, None),
    ({"device": {"bed_temp": 65 << 16 | 65}}, None),                           # only the field Bambu Studio reads
    # both fields present and both 0: off, however hot the bed still is
    ({**flat(25.0, 0), "device": packed(25, 0)}, "bed is off"),
    ({**flat(62.0, 0), "device": packed(62, 0)}, "bed is off"),
    # the two disagree and one is 50 or more
    ({**flat(65.0, 0), "device": packed(65, 65)}, None),
    ({**flat(25.0, 65), "device": packed(25, 0)}, None),
    # only the flat field, reading 0, on a hot bed: nothing confirms it
    (flat(62.0, 0), None),
    (flat(40.0, 0), None),
    # only the flat field, reading 0, on a cold bed
    (flat(39.0, 0), "bed is off"),
    (flat(25.0, 0), "bed is off"),
    # no target reported at all
    ({}, None),
    ({"bed_temper": 25.0}, None),
    # a target above 0 and under 50
    (flat(25.0, 45), "set to 45"),
    ({"device": packed(44, 45)}, "set to 45"),
    ({**flat(64.0, 0), "device": packed(64, 45)}, "set to 45"),
    ({**flat(25.0, 45), "device": packed(25, 0)}, "set to 45"),
    # only the packed field, reading 0: it is the printer's own figure, hot or not
    ({"device": packed(62, 0)}, "bed is off"),
    ({"device": {"bed_temp": 25}}, "bed is off"),
])
async def test_a_resume_is_refused_only_on_a_bed_target_the_printer_reports(state, refused_for):
    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.executor import Executor
    d = Printer(Ftp({}), "H3C")
    d._state = {"gcode_state": "PAUSE", **state}
    why = await Executor(lambda pid: d, AuditLog())._cold_resume(d)
    if refused_for is None:
        assert why is None, why
    else:
        assert refused_for in why[0] and "screen shows the bed heated to 50°C or more, resume there" in why[1], why


def test_a_cut_short_write_of_the_sent_record_loses_nothing(monkeypatch):
    from pathlib import Path
    d = Printer(Ftp({}), "H3C")
    d._sent_projects["a.gcode.3mf"] = {"meta": {"trays": {"1": 1}}}
    d._keep_project("a.gcode.3mf")
    real = Path.write_text

    def half(self, data, *a, **k):
        real(self, data[:len(data) // 2], *a, **k)
        raise OSError("disk full")
    monkeypatch.setattr(Path, "write_text", half)
    d._sent_projects["b.gcode.3mf"] = {"meta": {"trays": {"1": 2}}}
    d._keep_project("b.gcode.3mf")
    assert d._kept_projects() == {"a.gcode.3mf": {"meta": {"trays": {"1": 1}}}}
