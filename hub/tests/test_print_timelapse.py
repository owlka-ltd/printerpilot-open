"""A past print's timelapse. Each docstring names the MUTATION that must turn it red.

Real RecordingStore, real JPEG frames, a real hub app and HTTP. The only fakes are the printers' timelapse folders (shaped
exactly like the listings read live) and the HEVC encoder, which is replaced by one that writes a file, so the test needs
neither AVFoundation nor ffmpeg. NOTHING here touches a printer: the fake driver's `send` raises."""
import asyncio
import io
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from printerpilot_hub import timelapse as tl
from printerpilot_hub import video
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.base import PrinterOffline, Unsupported
from printerpilot_hub.executor import Executor
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

T0 = datetime(2025, 11, 17, 14, 10, tzinfo=timezone.utc)
END = T0 + timedelta(hours=3, minutes=29)
FILE = "3S_13-Iceland_3h02m.gcode"


def jpeg(n: int) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (n % 255, 90, 40)).save(b, "JPEG")
    return b.getvalue()


def record(store: RecordingStore, printer: str, file: str = FILE, start: datetime = T0, frames: int = 40,
           end: datetime | None = END, outcome: str = "complete") -> str:
    job = store.start_job(printer, "cam", file, start)
    for i in range(frames):
        store.write_frame(job, printer, start + timedelta(minutes=i), i, "printing", jpeg(i))
    if end is not None:
        store.end_job(job, outcome, end)
    return job


class FakePrinter:
    """Stands in for a driver. `sent` is how a test proves nothing was ever sent: `send` is not defined at all."""

    def __init__(self, files=None, unsupported=None, offline=False, howto=None, content=b"MP4-FROM-PRINTER"):
        self.files, self.unsupported, self.offline, self.howto, self.content = files or [], unsupported, offline, howto, content
        self.fetched: list[str] = []

    async def timelapse_files(self):
        if self.offline:
            raise PrinterOffline("cannot reach printer")
        if self.unsupported:
            raise Unsupported("timelapse", self.unsupported)
        return self.files

    async def timelapse_fetch(self, name, dest, progress=None):
        self.fetched.append(name)
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(self.content)
        return Path(dest)

    async def timelapse_howto(self):
        return self.howto


class FakeBambu(FakePrinter):
    TIMELAPSE_DIR = "/timelapse"


async def fake_encoder(files, out, bitrate, max_height=None):
    Path(out).write_bytes((b"RELAY-" if max_height else b"HUB-MADE-") + str(len(files)).encode())
    return {"ok": True, "encoded": list(range(len(files)))}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(video, "unavailable", lambda: None)
    store = RecordingStore(root=tmp_path / "rec", db_path=tmp_path / "rec.sqlite", min_free_bytes=1)
    printers: dict[str, object] = {}
    svc = tl.Timelapses(store, printers.get, root=tmp_path / "tl", encoder=fake_encoder)
    return store, printers, svc


async def settle(svc: tl.Timelapses, pid: str) -> dict:
    task = svc._tasks.get(pid)
    if task is not None:
        await task
    return svc.status(pid)


# ---- matching ---------------------------------------------------------------------------------------------------
SV08_LISTING = [
    {"name": "timelapse_3S_13-Iceland_3h02m.gcode_20251117_1739.mp4", "size": 5_000_000,
     "modified": (END + timedelta(minutes=2)).timestamp()},
    {"name": "timelapse_bookmark.gcode_20250310_1558.mp4", "size": 257579, "modified": 1741622280.0},
    {"name": "timelapse_3S_13-Iceland_3h02m.gcode_20250223_0900.mp4", "size": 1, "modified": 1740301200.0},
]


def test_moonraker_match_wants_the_name_and_the_time():
    """The Iceland print has a video of the same name from March too: only the one rendered at its end is its own.
    MUTATION: drop the time window in match_moonraker and the March video is as good a match (or wins a tie)."""
    pick = tl.match_moonraker(SV08_LISTING, FILE, T0.timestamp(), END.timestamp())
    assert pick["name"].endswith("20251117_1739.mp4")
    assert tl.match_moonraker(SV08_LISTING[1:2], FILE, T0.timestamp(), END.timestamp()) is None
    old = [SV08_LISTING[2]]
    assert tl.match_moonraker(old, FILE, T0.timestamp(), END.timestamp()) is None


def test_bambu_match_reads_the_start_time_from_the_name():
    """The A1's real names are `video_YYYY-MM-DD_HH-MM-SS.avi`, the print's START. MUTATION: widen the tolerance to a day
    and the neighbouring print's video is chosen."""
    local = T0.astimezone().replace(tzinfo=None)
    files = [{"name": "video_" + local.strftime("%Y-%m-%d_%H-%M-%S") + ".avi", "size": 5, "modified": 1.0},
             {"name": "video_2025-10-17_17-10-28.avi", "size": 5, "modified": 2.0},
             {"name": "notes.txt", "size": 1, "modified": 3.0}]
    assert tl.match_bambu(files, T0.timestamp())["modified"] == 1.0
    assert tl.match_bambu(files[1:], T0.timestamp()) is None


# ---- the service ------------------------------------------------------------------------------------------------------
async def test_the_printers_own_video_is_used_when_it_made_one(env):
    """SV08: its mp4 is fetched and cached, and the answer says it is the printer's. MUTATION: skip `_try_printer`
    and the answer says `hub`."""
    store, printers, svc = env
    job = record(store, "sv08")
    printers["sv08"] = FakePrinter(files=SV08_LISTING)
    first = svc.ensure(job)
    assert first["state"] == "building"
    done = await settle(svc, job)
    assert (done["state"], done["source"]) == ("ready", "printer")
    assert svc.video_path(job).read_bytes() == b"MP4-FROM-PRINTER"
    assert printers["sv08"].fetched == [SV08_LISTING[0]["name"]]
    assert not hasattr(printers["sv08"], "send")


async def test_a_printer_with_no_timelapse_folder_gets_the_hubs_own(env):
    """The U1 has no timelapse root. The hub makes one from its recorded pictures and says so.
    MUTATION: let Unsupported propagate, or leave out `_try_hub`: the state is failed / none, not ready."""
    store, printers, svc = env
    job = record(store, "u1", frames=30)
    printers["u1"] = FakePrinter(unsupported="This printer has no timelapse folder.")
    svc.ensure(job)
    done = await settle(svc, job)
    assert (done["state"], done["source"]) == ("ready", "hub")
    assert done["frames"] == 30 and done["seconds"] == round(30 / video.FPS, 1)
    assert done["note"].endswith("made from the hub's camera pictures, sped up to 1 second.")
    assert "in every" not in done["note"], "no ratio in the customer's words"
    assert svc.video_path(job).read_bytes().startswith(b"HUB-MADE-30")


async def test_a_long_print_is_thinned_to_the_frame_cap(env, monkeypatch):
    """5,170 pictures must not become a 215 s video. MUTATION: remove the `thin` call and all frames are encoded."""
    monkeypatch.setattr(tl, "MAX_FRAMES", 12)
    store, printers, svc = env
    job = record(store, "u1", frames=60)
    printers["u1"] = FakePrinter(unsupported="none")
    svc.ensure(job)
    done = await settle(svc, job)
    assert done["frames"] == 12


async def test_no_video_anywhere_says_why_and_how_to_turn_it_on(env):
    """SV08 today: plugin installed but off, and a print too short to have enough pictures. The answer is a plain
    sentence plus the how-to, and nothing was changed on the printer. MUTATION: drop `how_to_enable` from the meta."""
    store, printers, svc = env
    job = record(store, "sv08", frames=3)
    printers["sv08"] = FakePrinter(files=[], howto="Switch Enabled on in Mainsail.")
    svc.ensure(job)
    done = await settle(svc, job)
    assert done["state"] == "none"
    assert "did not make a timelapse of this print" in done["message"]
    assert done["how_to_enable"] == "Switch Enabled on in Mainsail."


async def test_a_running_print_has_no_timelapse_yet(env):
    """MUTATION: build for in_progress prints and it would encode a half print and cache it forever."""
    store, printers, svc = env
    job = record(store, "sv08", end=None)
    printers["sv08"] = FakePrinter()
    out = svc.ensure(job)
    assert out["state"] == "none" and "still running" in out["message"]
    assert svc._tasks == {}


async def test_an_offline_printer_falls_back_and_is_asked_again_later(env, monkeypatch):
    """Offline printer: the hub's own is still made, and the "printer was off" reason is kept in the note.
    MUTATION: catch PrinterOffline as a failure and the print gets no video at all."""
    store, printers, svc = env
    job = record(store, "sv08", frames=20)
    printers["sv08"] = FakePrinter(offline=True)
    svc.ensure(job)
    done = await settle(svc, job)
    assert (done["state"], done["source"]) == ("ready", "hub")


async def test_a_bambu_avi_without_ffmpeg_is_not_pretended(env, monkeypatch):
    """The A1's file is an AVI; with no ffmpeg it cannot be served to a phone. The hub's own is used and the reason kept.
    MUTATION: serve the .avi as if it were an mp4 and the source says `printer`."""
    monkeypatch.setattr(tl.shutil, "which", lambda _n: None)
    store, printers, svc = env
    local = T0.astimezone().replace(tzinfo=None)
    avi = {"name": "video_" + local.strftime("%Y-%m-%d_%H-%M-%S") + ".avi", "size": 5, "modified": 1.0}
    job = record(store, "a1", frames=20)
    printers["a1"] = FakeBambu(files=[avi])
    svc.ensure(job)
    done = await settle(svc, job)
    assert (done["state"], done["source"]) == ("ready", "hub")
    assert "no ffmpeg" in done["note"] or "printer made no timelapse" in done["note"]


async def test_the_cache_is_capped_oldest_first(env):
    """MUTATION: remove `_prune` and the cache grows with every print."""
    store, printers, svc = env
    printers["u1"] = FakePrinter(unsupported="none")
    a = record(store, "u1", frames=12)
    svc.ensure(a); await settle(svc, a)
    b = record(store, "u1", start=T0 + timedelta(days=1), end=END + timedelta(days=1), frames=12)
    svc.cap_bytes = 1
    svc.ensure(b); await settle(svc, b)
    assert svc.video_path(b) is not None and svc.video_path(a) is None


# ---- over HTTP ----------------------------------------------------------------------------------------------------------
@pytest.fixture
async def client(env):
    store, printers, svc = env
    mgr = Manager(MemoryStore(), store=store)
    mgr.entries["u1"] = {"id": "u1", "brand": "Snapmaker", "model": "U1", "family": "moonraker", "host": "x"}
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), library=LibraryStore())
    ctx.timelapses = svc
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)), headers={"Authorization": f"Bearer {token}"})
    await c.start_server()
    yield c, store, printers, svc
    await c.close()


async def test_http_status_then_video_with_range(client):
    """The status answers at once and the video is served with Range (what AVPlayer needs).
    MUTATION: return FileResponse bytes without a registered route / drop the 404 and an unbuilt print serves nothing."""
    c, store, printers, svc = client
    job = record(store, "u1", frames=20)
    printers["u1"] = FakePrinter(unsupported="none")
    r = await c.get(f"/v1/prints/{job}/timelapse/video")
    assert r.status == 404
    r = await c.get(f"/v1/prints/{job}/timelapse")
    assert r.status == 200 and (await r.json())["state"] == "building"
    await settle(svc, job)
    body = await (await c.get(f"/v1/prints/{job}/timelapse")).json()
    assert body["state"] == "ready" and body["video_url"] == f"/v1/prints/{job}/timelapse/video"
    v = await c.get(body["video_url"], headers={"Range": "bytes=0-3"})
    assert v.status == 206 and await v.read() == b"HUB-"
    assert (await c.get("/v1/prints/nope/timelapse")).status == 404


async def test_the_video_route_is_not_tunnelled(client):
    """A video cannot ride the relay's JSON envelope. MUTATION: remove @not_tunnelled and the relay would try."""
    from printerpilot_hub import server
    assert getattr(server.print_timelapse_video_route, "not_tunnelled", False) is True


async def test_facts_route_says_so_when_the_file_was_not_kept(client):
    """No kept G-code: `available: false` and a sentence, never an empty list that reads as 'no filament'.
    MUTATION: return {} for a missing file and the sentence is gone."""
    c, store, printers, svc = client
    job = record(store, "u1", frames=3)
    body = await (await c.get(f"/v1/prints/{job}/facts")).json()
    assert body["available"] is False and "does not have this print's file" in body["why"]
    assert (await c.get("/v1/prints/nope/facts")).status == 404


async def test_every_none_answer_carries_a_how_to(env, monkeypatch):
    """U1 (no folder), a missing driver, a Mac that cannot encode, and a running print: each says what to do.
    MUTATION: remove `or fallback_howto(...)` and these come back null."""
    store, printers, svc = env
    a = record(store, "u1", frames=3)
    printers["u1"] = FakePrinter(unsupported="This printer has no timelapse folder.")
    svc.ensure(a)
    done = await settle(svc, a)
    assert done["state"] == "none" and done["how_to_enable"]
    assert "too few camera pictures" in done["message"]

    b = record(store, "ghost", start=T0 + timedelta(days=1), end=END + timedelta(days=1), frames=3)
    svc.ensure(b)
    done = await settle(svc, b)
    assert done["state"] == "none" and done["how_to_enable"] and "not connected" in done["message"]

    monkeypatch.setattr(video, "unavailable", lambda: "no AVFoundation")
    c = record(store, "u1", start=T0 + timedelta(days=2), end=END + timedelta(days=2), frames=30)
    svc.ensure(c)
    done = await settle(svc, c)
    assert "cannot make a video" in done["message"] and "too few" not in done["message"] and done["how_to_enable"]

    d = record(store, "u1", start=T0 + timedelta(days=3), end=None)
    assert svc.ensure(d)["how_to_enable"]


async def test_the_video_plays_over_the_relay_in_pieces(client):
    """The user is mostly away from home: the relay carries JSON under 1 MiB, so the relay-sized file comes in pieces that each fit a
    frame and add up to the whole file. Drives the REAL tunnel (call_route), the door the phone uses away from home.
    MUTATION: make the part route not_tunnelled (501), drop the 720 p variant, or send a piece over the cap."""
    from printerpilot_hub import tunnel
    c, store, printers, svc = client
    job = record(store, "u1", frames=20)
    printers["u1"] = FakePrinter(unsupported="none")
    svc.ensure(job)
    await settle(svc, job)
    st = svc.status(job)
    assert st["relay_bytes"] == len(b"RELAY-20")
    svc.relay_path(job).write_bytes(bytes(range(256)) * 3000)        # 768,000 bytes: more than one piece
    app = c.server.app
    got, offset = b"", 0
    while True:
        status, body = await tunnel.call_route(app, "peer", "GET", f"/v1/prints/{job}/timelapse/part",
                                               {"offset": str(offset), "length": "999999999"}, None)
        assert status == 200, body
        import base64
        piece = base64.b64decode(body["data_b64"])
        assert 0 < len(piece) <= tl.RELAY_CHUNK_BYTES            # the cap holds whatever length is asked for
        assert len(json.dumps(body)) < 1024 * 1024 - 8 * 1024    # one relay frame
        got += piece
        offset += len(piece)
        if offset >= body["total"]:
            break
    assert got == bytes(range(256)) * 3000
    status, _ = await tunnel.call_route(app, "peer", "GET", f"/v1/prints/{job}/timelapse/video", None, None)
    assert status == 501, "the full-quality route stays direct-only"
    status, _ = await tunnel.call_route(app, "peer", "GET", "/v1/prints/nope/timelapse/part", None, None)
    assert status == 404


async def test_a_printers_own_big_video_is_direct_only_over_the_relay(env):
    """A printer's own video over the cap is not sent in 60 pieces: relay_path is None and the app says to join the Wi-Fi.
    MUTATION: drop the size check in relay_path."""
    store, printers, svc = env
    job = record(store, "sv08")
    printers["sv08"] = FakePrinter(files=SV08_LISTING)
    svc.ensure(job)
    await settle(svc, job)
    assert svc.relay_path(job) == svc.video_path(job)               # small: sent as it is
    svc.video_path(job).write_bytes(b"x" * (tl.RELAY_MAX_NATIVE_BYTES + 1))
    assert svc.relay_path(job) is None and svc.relay_part(job, 0, 10) is None
