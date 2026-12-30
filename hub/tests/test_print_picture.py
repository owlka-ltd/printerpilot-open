"""Every print gets a picture of what it made. Each docstring names the MUTATION that must turn it red.

Run against a real hub app over a real RecordingStore, real 3MF zips and real JPEG frames; the only fake is a printer
driver that answers `file_thumbnail`, standing in for Moonraker."""
import asyncio
import io
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from printerpilot_hub import print_picture as pp
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.base import NotOnPrinter
from printerpilot_hub.executor import Executor
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

PNG = b"\x89PNG\r\n\x1a\n"


def jpeg(colour) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (640, 480), colour).save(b, "JPEG")
    return b.getvalue()


def a_3mf(path: Path, small: bytes, large: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
        z.writestr("Metadata/plate_1_small.png", small)
        z.writestr("Metadata/plate_1.png", large)
    return path


SMALL, LARGE = PNG + b"SMALL", PNG + b"LARGE-LARGE"
T0 = datetime(2025, 7, 20, 12, 0, tzinfo=timezone.utc)


class FakeMoonraker:
    family = "moonraker"

    def __init__(self, data):
        self.data, self.asked = data, []

    async def file_thumbnail(self, path):
        self.asked.append(path)
        return self.data


@pytest.fixture
async def hub(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    home = root / "home"
    folder = home / "Documents" / "PrinterPilot"
    folder.mkdir(parents=True)
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(folder))
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    mgr.entries["a1"] = {"id": "a1", "brand": "Bambu Lab", "model": "A1", "family": "bambu", "host": "x"}
    mgr.entries["u1"] = {"id": "u1", "brand": "Snapmaker", "model": "U1", "family": "moonraker", "host": "x"}
    mgr.entries["sv08"] = {"id": "sv08", "brand": "Sovol", "model": "SV08 MAX", "family": "moonraker", "host": "x"}
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), library=LibraryStore(),
                  files=FileBrowser(home=home, volumes=root / "Volumes", extra=[]))
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx, c.folder, c.store, c.mgr = ctx, folder, store, mgr
    yield c
    pending = list(ctx.previews._running.values()) if ctx.previews else []
    for t in pending:
        t.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    await ctx.cameras.close()
    await c.close()
    store.close()


def a_print(hub, printer, file, colour=(200, 30, 30), frames=2, finished=True, start=T0):
    jid = hub.store.start_job(printer, f"{printer}-cam", file, start)
    for i in range(frames):
        assert hub.store.write_frame(jid, printer, start + timedelta(minutes=i), i, "printing", jpeg(colour))
    if finished:
        hub.store.end_job(jid, "complete", start + timedelta(hours=1))
    return jid


async def ask(hub, jid, size="small"):
    return await hub.get(f"/v1/prints/{jid}/picture?size={size}", headers=hub.h)


async def test_the_slicers_own_picture_is_used_when_there_is_no_photo(hub):
    """The folder 3MF named like the print is the answer when the hub took no photos (the render stands in).
    MUTANT: delete the `local()` lookup in `_resolve_print_picture`."""
    a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    jid = a_print(hub, "a1", "Dragon", frames=0)       # the A1 reports a name with no extension
    r = await ask(hub, jid)
    assert r.status == 200 and r.headers["X-Picture-Source"] == "embedded"
    assert await r.read() == SMALL
    assert await (await ask(hub, jid, "large")).read() == LARGE


async def test_a_name_two_files_answer_to_draws_nothing_from_files(hub):
    """Two candidates is 'cannot tell': the answer is none, never a guess between the models and never the camera.
    MUTANT: make `match_local` return the first hit when there are several."""
    a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    a_3mf(hub.folder / "Dragon.gcode.3mf", PNG + b"OTHER", LARGE)
    r = await ask(hub, a_print(hub, "a1", "Dragon"))
    assert r.status == 404 and r.headers["X-Picture-Source"] == "none"


async def test_a_file_that_lives_only_on_the_printer_is_read_from_the_printer(hub):
    """The SV08 case: nothing local, so the printer's own copy of the G-code supplies its thumbnail.
    MUTANT: delete the `d.file_thumbnail` block."""
    drv = FakeMoonraker(PNG + b"FROM-PRINTER")
    hub.mgr.drivers["sv08"] = drv
    hub.mgr.connected.add("sv08")
    r = await ask(hub, a_print(hub, "sv08", "16x_Wyverns_60pct_SV08Max.gcode", frames=0))
    assert r.headers["X-Picture-Source"] == "printer" and await r.read() == PNG + b"FROM-PRINTER"
    assert drv.asked == ["16x_Wyverns_60pct_SV08Max.gcode"]


async def test_the_camera_is_never_a_rows_picture_at_either_size(hub):
    """Frames exist, no model exists anywhere: the answer is `none` plus a sentence, at BOTH sizes (old A1 jobs showed
    camera photos in the Jobs list). Replaces the old "camera is the last resort" test.
    MUTANT: put back the camera step at the end of `_resolve_print_picture` (or return source "camera" anywhere)."""
    jid = a_print(hub, "a1", "0.2mm layer, 2 walls, 15% infill", colour=(10, 200, 10))
    for size in ("small", "large"):
        r = await ask(hub, jid, size)
        body = await r.json()
        assert r.status == 404 and r.headers["X-Picture-Source"] == "none" and body["source"] == "none", size
        assert r.headers["X-Picture-Why"] == body["reason"] and "no longer on the printer" in body["reason"]
        assert "camera" not in body["reason"].lower() and "photo" not in body["reason"].lower()
    r = await hub.get("/v1/printers/a1/job/picture?size=large", headers=hub.h)     # the Printers screen's route
    assert r.status == 404 and r.headers["X-Picture-Source"] == "none"


async def test_a_camera_printer_with_no_model_gets_the_same_answer_as_the_u1(hub):
    """The U1's camera never mattered to the answer any more: no model means none, whatever the printer.
    MUTANT: make the resolver return a frame for any printer whose camera can see the bed."""
    r = await ask(hub, a_print(hub, "u1", "Macaroon_fidget-U1.gcode"))
    assert r.status == 404 and r.headers["X-Picture-Source"] == "none"
    body = await r.json()
    assert r.headers["X-Picture-Why"] == body["reason"] and "no longer on the printer" in body["reason"]


async def test_a_print_with_no_photos_and_no_file_says_so(hub):
    """MUTANT: return an empty 200 instead of the 404 sentence."""
    r = await ask(hub, a_print(hub, "a1", "Mystery", frames=0))
    assert r.status == 404 and "no picture of this model" in (await r.json())["reason"]


async def test_a_finished_prints_picture_outlives_its_file(hub):
    """Kept on disk once the print ended. MUTANT: drop the `kept.put` call."""
    f = a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    jid = a_print(hub, "a1", "Dragon", frames=0)
    assert await (await ask(hub, jid)).read() == SMALL
    f.unlink()
    r = await ask(hub, jid)
    assert r.status == 200 and await r.read() == SMALL and r.headers["X-Picture-Source"] == "embedded"


async def test_a_running_print_is_not_kept(hub):
    """Its best picture changes (the file may be added to the folder mid-print). MUTANT: keep when `finished` is False."""
    jid = a_print(hub, "a1", "Dragon", finished=False, frames=0)
    assert (await ask(hub, jid)).status == 404
    a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    r = await ask(hub, jid)
    assert r.headers["X-Picture-Source"] == "embedded"
    assert not list(hub.ctx.print_pics.root.glob("*.img"))


async def test_every_print_row_carries_its_picture_url(hub):
    """MUTANT: remove `picture_url` from `group_prints`."""
    jid = a_print(hub, "a1", "Dragon")
    rows = hub.store.list_prints("a1")
    assert rows[0]["picture_url"] == f"/v1/prints/{jid}/picture"


async def test_an_unknown_print_is_a_404(hub):
    assert (await ask(hub, "nope-20250720T000000")).status == 404


def test_the_kept_pictures_are_capped_and_the_oldest_go_first(tmp_path):
    """48 MiB in production; here 3 KB. MUTANT: delete the `self.prune()` call in `put`."""
    k = pp.Kept(tmp_path / "k", max_bytes=3000)
    for i in range(5):
        k.put(f"p{i}", "small", pp.Picture(PNG + bytes([i]) * 1200, "embedded"))
        time.sleep(0.02)
    left = sorted(p.name for p in (tmp_path / "k").glob("*.img"))
    assert len(left) == 2 and left == ["p3.small.img", "p4.small.img"], left
    assert k.get("p0", "small") is None and k.get("p4", "small").source == "embedded"


def test_a_name_matches_with_or_without_an_extension_and_ambiguity_stops_the_search():
    rows = [{"name": "Dragon.gcode.3mf", "path": "/a/Dragon.gcode.3mf"}, {"name": "Other.3mf", "path": "/a/Other.3mf"}]
    assert pp.match_local("Dragon", rows) == Path("/a/Dragon.gcode.3mf")
    assert pp.match_local("0.2mm layer, 2 walls, 15% infill", rows) is None
    both = rows + [{"name": "Dragon.3mf", "path": "/b/Dragon.3mf"}]
    assert pp.match_local("Dragon", both) is None


async def test_a_printers_current_print_is_found_without_knowing_its_id(hub):
    """The Printers screen has only a printer id. MUTANT: delete the `job_picture_route` registration."""
    a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    a_print(hub, "a1", "Dragon", finished=False, frames=0)
    r = await hub.get("/v1/printers/a1/job/picture", headers=hub.h)
    assert r.status == 200 and r.headers["X-Picture-Source"] == "embedded"
    idle = await hub.get("/v1/printers/sv08/job/picture", headers=hub.h)
    assert idle.status == 404 and (await idle.json())["source"] == "none"
    # a print that has just STOPPED is still the printer's job on screen
    jid = a_print(hub, "sv08", "Dragon", finished=False, frames=0, start=T0 + timedelta(days=1))
    hub.store.end_job(jid, "error", T0 + timedelta(days=1, hours=1))
    stopped = await hub.get("/v1/printers/sv08/job/picture", headers=hub.h)
    assert stopped.status == 200 and stopped.headers["X-Picture-Source"] == "embedded"


async def test_the_file_printing_now_shows_the_prints_picture_in_the_printers_file_list(hub):
    """A Bambu H3C: the file on the bed showed a blank tile in the printer's file list, because a Bambu gives the hub no copy
    of a file mid-print, while the hub already held the print's own picture. The file list now borrows it for any spelling of
    the job's name, and only for that file.
    MUTANT: delete the `_current_job_picture` fallback in `get_file_thumbnail`."""
    a_3mf(hub.folder / "A_DUCT_MOUNT.3mf", SMALL, LARGE)
    hub.mgr.drivers["a1"] = FakeMoonraker(None)            # the printer itself gives no picture mid-print
    hub.mgr.connected.add("a1")
    a_print(hub, "a1", "A_DUCT_MOUNT", finished=False, frames=0)
    r = await hub.get("/v1/printers/a1/files/thumbnail?path=%2FA_DUCT_MOUNT.gcode.3mf", headers=hub.h)
    assert r.status == 200 and await r.read() == SMALL
    big = await hub.get("/v1/printers/a1/files/thumbnail?path=%2FA_DUCT_MOUNT.gcode.3mf&size=large", headers=hub.h)
    assert big.status == 200 and await big.read() == LARGE
    other = await hub.get("/v1/printers/a1/files/thumbnail?path=%2FSomething_else.gcode.3mf", headers=hub.h)
    assert other.status == 404, "another file on the printer never borrows the print's picture"


async def test_a_queued_file_shows_the_picture_inside_it(hub):
    """The queue keeps G-code only; a real Orca file carries four thumbnails.
    MUTANT: make `queue_picture_route` always answer the 'no picture' 404."""
    from printerpilot_hub import thumbnails
    src = Path(__file__).parent / "fixtures" / "orca_sv08max_first4layers.gcode"
    entry = hub.ctx.queue.add(src, name="Plate", target_printer=None, prepared_for=None)
    r = await hub.get(f"/v1/queue/{entry['id']}/picture", headers=hub.h)
    assert r.status == 200 and r.headers["X-Picture-Source"] == "embedded"
    assert await r.read() == thumbnails.from_gcode(src, thumbnails.PREFER_SMALL)
    assert (await hub.get("/v1/queue/nope/picture", headers=hub.h)).status == 404


async def test_the_queue_says_where_each_queued_gcode_is_so_its_layers_can_be_shown(hub):
    """A queued job's viewer had no layers (Mac UX sweep). MUTANT: delete the `gcode_path` loop in `_queue_doc`."""
    src = Path(__file__).parent / "fixtures" / "orca_sv08max_first4layers.gcode"
    entry = hub.ctx.queue.add(src, name="Plate", target_printer=None, prepared_for=None)
    doc = await (await hub.get("/v1/queue", headers=hub.h)).json()
    got = next(e for e in doc["entries"] if e["id"] == entry["id"])
    assert Path(got["gcode_path"]).is_file() and Path(got["gcode_path"]).read_bytes() == src.read_bytes()
    r = await hub.post("/v1/preview/toolpaths", headers=hub.h, json={"path": got["gcode_path"]})
    assert r.status == 200, await r.text()


def test_the_relay_envelope_says_which_kind_of_picture_it_carries():
    """MUTANT: delete the `picture_source` lines in `tunnel._body_of`."""
    from aiohttp import web
    from printerpilot_hub import tunnel
    resp = web.Response(body=PNG + b"x", content_type="image/png", headers={"X-Picture-Source": "camera"})
    status, body = tunnel._body_of(resp)
    assert status == 200 and body["picture_source"] == "camera" and body["data_b64"]


async def test_a_prepared_file_waiting_to_be_queued_shows_its_picture(hub, tmp_path):
    """The Add-to-queue sheet. MUTANT: delete the `queue_candidate_picture_route` registration."""
    from printerpilot_hub import thumbnails
    src = Path(__file__).parent / "fixtures" / "orca_sv08max_first4layers.gcode"
    result = SimpleNamespace(ok=True, status="ready", gcode_path=str(src))
    hub.ctx.adapt = SimpleNamespace(jobs={"j1": SimpleNamespace(state="done", result=result)})
    r = await hub.get("/v1/queue/candidates/j1/picture", headers=hub.h)
    assert r.status == 200 and await r.read() == thumbnails.from_gcode(src, thumbnails.PREFER_SMALL)
    gone = await hub.get("/v1/queue/candidates/zz/picture", headers=hub.h)
    assert gone.status == 404 and "not available" in (await gone.json())["reason"]


async def test_a_fresh_slice_with_no_picture_inside_shows_the_model_it_was_sliced_from(hub, tmp_path):
    """Orca's command line often writes G-code with no thumbnail. Straight after a slice the plate preview must show the
    model (the prepared 3MF it was sliced from), never "This prepared file has no picture inside it. Slicing it adds one."
    (found by the Mac UX sweep). MUTANT: pass `project=None` in `queue_candidate_picture_route`."""
    gcode = tmp_path / "plate_1.gcode"
    gcode.write_text("; generated by OrcaSlicer 2.5.1\nG1 X10 Y10 E1\n")
    made = tmp_path / "Dragon-u1.3mf"
    a_3mf(made, SMALL, LARGE)
    result = SimpleNamespace(ok=True, status="ready", gcode_path=str(gcode), adapted_path=str(made))
    hub.ctx.adapt = SimpleNamespace(jobs={"j2": SimpleNamespace(state="done", result=result)})
    r = await hub.get("/v1/queue/candidates/j2/picture", headers=hub.h)
    assert r.status == 200 and r.headers["X-Picture-Source"] == "project"
    assert await r.read() == SMALL
    assert await (await hub.get("/v1/queue/candidates/j2/picture?size=large", headers=hub.h)).read() == LARGE


async def test_a_later_segment_of_a_print_resolves_to_that_print(hub):
    """A recording that resumed after a drop is a segment, not the print's first id (the playback picker uses these).
    MUTANT: delete the `print_for_job` fallback in `print_picture_route`."""
    a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    first = hub.store.start_job("a1", "a1-cam", "Dragon", T0, printer_job_id="p:1")
    hub.store.end_job(first, "unknown", T0 + timedelta(minutes=5))
    second = hub.store.start_job("a1", "a1-cam", "Dragon", T0 + timedelta(minutes=6), printer_job_id="p:1")
    assert first != second
    r = await ask(hub, second)
    assert r.status == 200 and await r.read() == SMALL


# ---------------------------------------------------------------------------------------- the one rule
class FlakyMoonraker(FakeMoonraker):
    """Answers once, then fails the way a slow printer does."""

    def __init__(self, data, fail_after=1, hang=False):
        super().__init__(data)
        self.fail_after, self.hang = fail_after, hang

    async def file_thumbnail(self, path):
        self.asked.append(path)
        if len(self.asked) > self.fail_after:
            if self.hang:
                await asyncio.sleep(60)
            raise RuntimeError("printer busy")
        return self.data


async def test_a_running_print_shows_the_render_not_the_camera(hub):
    """MUTANT: in `_resolve_print_picture` try the camera block first (the rule-1 order); this answers `camera`."""
    a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    r = await ask(hub, a_print(hub, "a1", "Dragon", colour=(10, 200, 10), finished=False))
    assert r.headers["X-Picture-Source"] == "embedded" and await r.read() == SMALL


async def test_an_ended_print_shows_the_render_not_the_camera(hub):
    """MUTANT: as above."""
    a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    r = await ask(hub, a_print(hub, "a1", "Dragon"))
    assert r.headers["X-Picture-Source"] == "embedded"


async def test_a_running_print_with_a_printer_thumbnail_shows_it_over_the_camera(hub):
    """The SV08 case, frames and all. MUTANT: skip the `_printer_copy` step."""
    hub.mgr.drivers["sv08"] = FakeMoonraker(PNG + b"FROM-PRINTER")
    hub.mgr.connected.add("sv08")
    r = await ask(hub, a_print(hub, "sv08", "Wyverns.gcode", finished=False))
    assert r.headers["X-Picture-Source"] == "printer"


async def test_a_running_prints_picture_is_stable_when_the_printer_stops_answering(hub, monkeypatch):
    """The user saw one tile flip between a picture and a placeholder seconds apart. A found render is remembered for a
    running print too. MUTANT: delete the `st.found` lookup / `found_pic` remembering in `_resolve_print_picture`."""
    drv = FlakyMoonraker(PNG + b"FROM-PRINTER", fail_after=1)
    hub.mgr.drivers["sv08"] = drv
    hub.mgr.connected.add("sv08")
    jid = a_print(hub, "sv08", "Wyverns.gcode", finished=False)
    first = await ask(hub, jid)
    second = await ask(hub, jid)
    assert first.status == second.status == 200
    assert first.headers["X-Picture-Source"] == second.headers["X-Picture-Source"] == "printer"
    assert await first.read() == await second.read()
    assert len(drv.asked) == 1                                  # the second answer never asked the printer


async def test_a_slow_printer_gives_a_202_not_a_camera_frame_and_the_render_arrives_on_retry(hub, monkeypatch):
    """Nothing cached and the printer's thumbnail fails once: answer 202 (the app retries 202), do not fall to the camera.
    MUTANT: return `coming = False` on an error in `_printer_copy` (this then answers `camera`)."""
    from printerpilot_hub import server
    monkeypatch.setattr(server, "PRINTER_THUMB_RETRY_S", 0)
    drv = FlakyMoonraker(PNG + b"FROM-PRINTER", fail_after=0)
    hub.mgr.drivers["sv08"] = drv
    hub.mgr.connected.add("sv08")
    jid = a_print(hub, "sv08", "Wyverns.gcode", finished=False)
    r = await ask(hub, jid)
    assert r.status == 202 and (await r.json())["source"] == "none"
    drv.fail_after = 99                                          # the printer recovers
    r = await ask(hub, jid)
    assert r.status == 200 and r.headers["X-Picture-Source"] == "printer"


async def test_a_printer_that_keeps_failing_is_eventually_given_up_on(hub, monkeypatch):
    """After PRINTER_THUMB_MAX_ERRORS errors the answer is the honest none (never a camera frame); a tile must not say
    "coming" for ever.
    MUTANT: remove the `n_err >= PRINTER_THUMB_MAX_ERRORS` check."""
    from printerpilot_hub import server
    monkeypatch.setattr(server, "PRINTER_THUMB_RETRY_S", 0)
    drv = hub.mgr.drivers["sv08"] = FlakyMoonraker(PNG, fail_after=0)
    hub.mgr.connected.add("sv08")
    jid = a_print(hub, "sv08", "Wyverns.gcode", finished=False)
    codes = [(await ask(hub, jid)).status for _ in range(server.PRINTER_THUMB_MAX_ERRORS + 1)]
    assert codes[0] == 202 and codes[-1] == 404
    assert (await ask(hub, jid)).headers["X-Picture-Source"] == "none"
    assert len(drv.asked) == server.PRINTER_THUMB_MAX_ERRORS         # and the printer is not asked again


class GoneMoonraker(FakeMoonraker):
    async def file_thumbnail(self, path):
        self.asked.append(path)
        raise NotOnPrinter("HTTP 404 from /server/files/metadata")


async def test_a_file_the_printer_does_not_have_is_a_404_at_once_not_a_202_for_a_minute(hub):
    """Moonraker answers 404 for a file it does not hold; that is an answer, not a fault to retry every 30 s (the
    iPhone tile stayed "being fetched" for ever). MUTANT: delete the `except NotOnPrinter` branch in `_printer_copy`."""
    drv = hub.mgr.drivers["sv08"] = GoneMoonraker(PNG)
    hub.mgr.connected.add("sv08")
    jid = a_print(hub, "sv08", "Castle_keep.gcode")
    r = await ask(hub, jid)
    if r.status == 202:                       # the fetch runs in the background; one more look sees it finished
        r = await ask(hub, jid)
    assert r.status == 404 and r.headers["X-Picture-Source"] == "none"
    assert len(drv.asked) == 1


async def test_the_plate_picture_read_from_a_bambus_job_file_is_its_render(hub):
    """The A1's own copy. MUTANT: delete the `plate_picture` step."""
    jid = a_print(hub, "a1", "0.2mm layer, 2 walls, 15% infill", finished=False)
    hub.store.save_plate(jid, PNG + b"PLATE-S", PNG + b"PLATE-L")
    r = await ask(hub, jid)
    assert r.headers["X-Picture-Source"] == "printer" and await r.read() == PNG + b"PLATE-S"


async def test_a_none_is_not_kept_and_a_render_that_turns_up_later_is_used(hub):
    """No render anywhere: none, nothing kept (a render may turn up); when the 3MF arrives the render is served.
    MUTANT: keep `none` answers, or serve a frame meanwhile."""
    jid = a_print(hub, "a1", "Mystery")
    assert (await ask(hub, jid)).headers["X-Picture-Source"] == "none"
    assert not list(hub.ctx.print_pics.root.glob("*.img"))
    a_3mf(hub.folder / "Mystery.3mf", SMALL, LARGE)
    assert (await ask(hub, jid)).headers["X-Picture-Source"] == "embedded"


async def test_a_kept_entry_whose_source_is_camera_is_a_miss(hub, tmp_path):
    """Even stamped with the CURRENT rule, a kept entry that says `camera` is not served, and `put` will not write one.
    MUTANT: put "camera" back into `SOURCES` (and drop the `put` guard)."""
    import json
    k = pp.Kept(tmp_path / "kept")
    img, meta = k._paths("p1", "small")
    img.parent.mkdir(parents=True)
    img.write_bytes(PNG + b"A-CAMERA-FRAME")
    meta.write_text(json.dumps({"source": "camera", "rule": pp.RULE_VERSION}))
    assert k.get("p1", "small") is None
    k.put("p2", "small", pp.Picture(PNG + b"FRAME", "camera"))
    assert k.get("p2", "small") is None and not [f for f in k.root.iterdir() if f.name.startswith("p2")]
    k.put("p3", "small", pp.Picture(PNG + b"RENDER", "embedded"))
    assert k.get("p3", "small").source == "embedded"


async def test_a_picture_kept_under_the_previous_rule_is_replaced_even_if_current_looking(hub, tmp_path):
    """Rule 2 entries (which could be camera frames) are a miss under rule 4. MUTANT: set RULE_VERSION back to 2."""
    import json
    k = pp.Kept(tmp_path / "kept2")
    img, meta = k._paths("p1", "small")
    img.parent.mkdir(parents=True)
    img.write_bytes(PNG + b"X")
    meta.write_text(json.dumps({"source": "embedded", "rule": 2}))
    assert pp.RULE_VERSION == 7 and k.get("p1", "small") is None


async def test_a_picture_kept_under_the_old_rule_is_replaced(hub):
    """Kept before the rule changed (no `rule` in its metadata). MUTANT: in `Kept.get` stop comparing `rule` with
    `RULE_VERSION`; the stale entry is then served."""
    a_3mf(hub.folder / "Dragon.3mf", SMALL, LARGE)
    jid = a_print(hub, "a1", "Dragon")
    k = hub.ctx.print_pics = pp.Kept(hub.folder.parent / "kept")
    img, meta = k._paths(jid, "small")
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(PNG + b"OLD-CAMERA-FRAME")
    meta.write_text('{"source": "camera"}')
    assert k.get(jid, "small") is None
    r = await ask(hub, jid)
    assert r.headers["X-Picture-Source"] == "embedded" and await r.read() == SMALL
    assert k.get(jid, "small").source == "embedded"          # re-kept under the current rule


# ------------------------------------------------------------------- the U1: a printer copy with NO thumbnail
# Measured on a Snapmaker U1: Moonraker lists no thumbnails for any of its 8 G-codes, so the printer cannot supply a picture, the
# Mac has no copy, and the camera cannot see the bed. The hub draws the model from the printer's copy instead.
def a_gcode(layers=6) -> bytes:
    lines = ["; generated by OrcaSlicer 2.4.2", "G90", "M83"]
    for z in range(1, layers + 1):
        lines.append(f"G1 Z{z * 0.2:.2f}")
        for x0, y0, x1, y1 in ((100, 100, 140, 100), (140, 100, 140, 140), (140, 140, 100, 140), (100, 140, 100, 100)):
            lines += [f"G0 X{x0} Y{y0}", f"G1 X{x1} Y{y1} E1.5"]
    return ("\n".join(lines) + "\n").encode()


class FakeU1:
    """Moonraker as the U1 answers: metadata with a size and time and NO thumbnails, and the job file by GET."""
    family = "moonraker"

    def __init__(self, name, gcode, *, printing=None, size=None):
        self.name, self.gcode = name, gcode
        self.printing = name if printing is None else printing
        self.size = len(gcode) if size is None else size
        self.meta_asks, self.downloads = 0, 0

    async def file_picture(self, path):
        self.meta_asks += 1
        return None, {"size": self.size, "modified": 1753081770.18}

    async def file_thumbnail(self, path):
        return (await self.file_picture(path))[0]

    async def fetch_job_file(self, dest_dir):
        self.downloads += 1
        dest_dir.mkdir(parents=True, exist_ok=True)
        p = dest_dir / self.printing
        p.write_bytes(self.gcode)
        return p


async def settle(hub):
    st = hub.ctx.render_state
    await asyncio.gather(*[t for t in st.drawings.values()], *[t for t in st.tasks.values()], return_exceptions=True)


U1_FILE = "Macaroon_fidget-U1-9up.gcode"


def a_u1(hub, **kw) -> FakeU1:
    drv = FakeU1(U1_FILE, a_gcode(), **kw)
    hub.mgr.drivers["u1"] = drv
    hub.mgr.connected.add("u1")
    return drv


async def test_a_running_print_whose_printer_copy_has_no_thumbnail_is_drawn_from_that_copy(hub):
    """The U1 case: 202 while the hub fetches and draws, then a picture of the MODEL with source `drawn`, from one
    download, and the download is deleted. MUTANT: delete step 5 (`_printer_drawing`) in `_resolve_print_picture`."""
    drv = a_u1(hub)
    jid = a_print(hub, "u1", U1_FILE, finished=False, frames=2)
    first = await ask(hub, jid)
    assert first.status == 202
    await settle(hub)
    r = await ask(hub, jid)
    assert r.status == 200 and r.headers["X-Picture-Source"] == "drawn", await r.text()
    img = Image.open(io.BytesIO(await r.read()))
    assert img.format == "PNG" and img.size[0] >= 256
    assert drv.downloads == 1
    assert not list(hub.ctx.previews.root.glob("printer-copy-*")), "the downloaded G-code must be deleted"
    assert (await ask(hub, jid)).headers["X-Picture-Source"] == "drawn" and drv.downloads == 1


async def test_the_drawing_outlives_the_hub_process_and_needs_no_second_download(hub):
    """Keyed to the printer's copy (name, size, time) on disk. MUTANT: key the drawing by a random value."""
    drv = a_u1(hub)
    jid = a_print(hub, "u1", U1_FILE, finished=False, frames=0)
    await ask(hub, jid)
    await settle(hub)
    hub.ctx.render_state = None                         # a restarted hub: nothing in memory
    r = await ask(hub, jid)
    assert r.status == 200 and r.headers["X-Picture-Source"] == "drawn" and drv.downloads == 1


async def test_a_copy_with_no_thumbnail_is_not_asked_about_on_every_request(hub):
    """The phone asks every few seconds; the printer is asked once. MUTANT: delete the `no_thumb` check in
    `_printer_copy`."""
    drv = a_u1(hub)
    jid = a_print(hub, "u1", U1_FILE, finished=False, frames=0)
    for _ in range(4):
        await ask(hub, jid)
        await settle(hub)
    assert drv.meta_asks == 1


async def test_a_finished_print_never_starts_a_download(hub):
    """Only the file being printed is fetched; a history row does not pull 300 MB from a printer. MUTANT: pass
    `running=True` to `_printer_drawing` whatever the print's state."""
    drv = a_u1(hub)
    r = await ask(hub, a_print(hub, "u1", U1_FILE, finished=True, frames=2))
    await settle(hub)
    assert r.status == 404 and drv.downloads == 0 and "no longer on the printer" in (await r.json())["reason"]


async def test_a_download_that_is_not_this_copy_is_not_drawn(hub):
    """The driver fetches whatever is printing NOW: a different file, or one whose size is not the copy's, is never
    drawn as this print. MUTANT: delete the name/size check after `fetch_job_file`."""
    drv = a_u1(hub, printing="Someone_else.gcode")
    jid = a_print(hub, "u1", U1_FILE, finished=False, frames=0)
    await ask(hub, jid)
    await settle(hub)
    assert drv.downloads == 1
    assert not hub.ctx.previews.root.exists() or not list(hub.ctx.previews.root.glob("printer-*.png"))
    hub.ctx.render_state.draw_errors.clear()
    drv.printing, drv.size = U1_FILE, len(drv.gcode) + 1
    hub.ctx.render_state.ident.clear()
    hub.ctx.render_state.no_thumb.clear()
    await ask(hub, jid)
    await settle(hub)
    await ask(hub, jid)
    await settle(hub)
    assert not list(hub.ctx.previews.root.glob("printer-*.png"))


async def test_a_queued_file_with_no_picture_inside_is_drawn_not_left_blank(hub, tmp_path):
    """Seen live: a kept U1 G-code with no thumbnail showed a blank tile in the queue, the one place a file did. It is
    now drawn like any file the browser shows: 202 while drawing, then the drawing.
    MUTANT: answer the old 'no picture inside it' 404 when `local_picture` finds nothing."""
    src = tmp_path / "Plain.gcode"
    src.write_text("; printer_model = SV08 Max\nG28\n" + "".join(f"G1 X{i % 50} Y{i % 40} Z{0.2 + i // 400 * 0.2:.1f} E1\n"
                                                                 for i in range(2000)))
    entry = hub.ctx.queue.add(src, name="Plain", target_printer=None, prepared_for=None)
    r = await hub.get(f"/v1/queue/{entry['id']}/picture", headers=hub.h)
    assert r.status in (200, 202), (r.status, await r.text())


async def test_a_picture_kept_under_rule_3_is_worked_out_again_so_a_plate_shows_every_copy(tmp_path):
    """The U1's nine macaroons were kept as ONE under rule 3. MUTANT: set RULE_VERSION back to 3."""
    import json
    k = pp.Kept(tmp_path / "kept3")
    img, meta = k._paths("p1", "small")
    img.parent.mkdir(parents=True)
    img.write_bytes(PNG + b"ONE-DUMPLING")
    meta.write_text(json.dumps({"source": "project", "rule": 3}))
    assert k.get("p1", "small") is None


async def test_a_picture_kept_under_rule_4_is_worked_out_again_so_a_speckled_plate_is_redrawn(tmp_path):
    """MUTANT: set RULE_VERSION back to 4."""
    import json
    k = pp.Kept(tmp_path / "kept4")
    img, meta = k._paths("p1", "small")
    img.parent.mkdir(parents=True)
    img.write_bytes(PNG + b"SPECKLED")
    meta.write_text(json.dumps({"source": "drawn", "rule": 4}))
    assert k.get("p1", "small") is None


async def test_a_running_print_whose_copy_failed_is_never_told_its_file_is_gone(hub):
    """H3C: the card said "the file is no longer on the printer or on this Mac" while the printer listed it. The hub's
    copy had FAILED (it could not tell two same-titled files apart), it was not GONE. Only a GONE record may make that
    claim. MUTANT: call `no_picture_sentence(name)` with no file state again."""
    from printerpilot_hub import server as srv
    jid = a_print(hub, "a1", "Twisty Narwhal Bun Buns (Viral Macaroons)", frames=0, finished=False)
    pf = srv._print_files(hub.ctx)
    rec = pf.want("a1", "Twisty Narwhal Bun Buns (Viral Macaroons)")
    pf._set(rec, "failed")
    r = await ask(hub, jid)
    reason = (await r.json())["reason"]
    assert "no longer on the printer" not in reason, reason
    assert "no picture of this model yet" in reason and "will try again" in reason
    pf._set(rec, "gone")
    srv._render_state(hub.ctx).found.clear()
    reason = (await (await ask(hub, jid)).json())["reason"]
    assert "no longer on the printer" in reason


def test_the_gone_sentence_needs_the_record_to_say_gone():
    assert "no longer on the printer" not in pp.no_picture_sentence("X.3mf", "failed", "It failed.", True)
    assert "no longer on the printer" not in pp.no_picture_sentence("X.3mf", None, None, True)
    assert "no longer on the printer" in pp.no_picture_sentence("X.3mf", "gone", None, True)
    assert "no longer on the printer" in pp.no_picture_sentence("X.3mf")


async def test_a_bambu_print_files_layers_are_the_plate_gcode_inside_it(hub, tmp_path):
    """Every A1/H3C print is a `.gcode.3mf`; its History row offered layers onto "nothing to show" (Mac UX
    sweep). MUTANT: drop the `.3mf` branch in `preview_toolpaths`."""
    import zipfile
    src = Path(__file__).parent / "fixtures" / "orca_sv08max_first4layers.gcode"
    pkg = tmp_path / "Dragon_egg_A1.gcode.3mf"
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("Metadata/plate_1.gcode", src.read_bytes())
        z.writestr("3D/3dmodel.model", "<model/>")
    r = await hub.post("/v1/preview/toolpaths", headers=hub.h, json={"path": str(pkg)})
    assert r.status == 200, await r.text()
    assert (await r.json())["layer_count"] >= 2
    model_only = tmp_path / "Model.3mf"
    with zipfile.ZipFile(model_only, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
    no = await hub.post("/v1/preview/toolpaths", headers=hub.h, json={"path": str(model_only)})
    assert no.status == 422 and "no layers" in (await no.json())["reason"]
