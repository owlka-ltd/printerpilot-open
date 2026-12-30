"""The picture inside a model file: the icon every screen showing a file draws.

THE RULES THESE TESTS PIN, most important first (each docstring names the MUTATION that must turn it red):
  * a file with NO picture is an ordinary answer, not an error: 2 of the user's 24 models carry none, and every STL
    carries none, so `None`/404 must be reachable and must say what to draw instead;
  * a damaged or lying file costs the ICON and never the screen -- nothing in here raises;
  * "small" really is the small one, so a list of 24 rows is ~211 KB and not ~1.1 MB over the relay;
  * a G-code thumbnail is chosen by PIXEL AREA across every block in the header, not by whichever came first;
  * the route confines its path exactly as the file browser does.

The G-code cases run against a REAL Orca fixture (`orca_sv08max_first4layers.gcode`, four blocks from 32x32 to
256x256), because a synthetic one would prove only that the regex matches what the regex was written for.

Clear `__pycache__` and run one mutation at a time: a same-second .pyc makes a revert-check lie.
"""
import base64
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import thumbnails as th
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

FIXTURES = Path(__file__).parent / "fixtures"
ORCA_GCODE = FIXTURES / "orca_sv08max_first4layers.gcode"

PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"


def png(tag: bytes, pad: int = 0) -> bytes:
    return PNG + tag + b"0" * pad


def a_3mf(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("3D/3dmodel.model", "<model/>")
        for name, data in members.items():
            z.writestr(name, data)
    return path


@pytest.fixture
def mac(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    home = root / "home"
    (home / "Desktop").mkdir(parents=True)
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(home / "Documents" / "PrinterPilot"))
    files = FileBrowser(home=home, volumes=root / "Volumes", extra=[])
    return SimpleNamespace(home=home, files=files, lib=LibraryStore(), root=root)


@pytest.fixture
async def hub(mac):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), library=mac.lib, files=mac.files)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx = ctx
    yield c
    pending = list(ctx.previews._running.values()) if ctx.previews else []
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    await ctx.cameras.close()
    await c.close()
    store.close()


# ---- 1. a file with no picture is an ordinary answer ----------------------------------------------------------
def test_a_file_with_no_picture_answers_none_rather_than_raising(mac):
    """Two of the user's own 24 models carry no image at all (`Three_Stands_Meadow_v3.3mf`,
    `Goblet_Original_190pct_SV08Max.3mf`: unsliced project files, measured), and no STL ever can. So this is the
    NORMAL path for a real folder, not an edge case.

    MUTATION: make `from_3mf` raise (or return b"") when it finds nothing. The listing then breaks on a file the
    customer legitimately has.
    """
    bare = a_3mf(mac.home / "Desktop" / "unsliced.3mf", {"Metadata/plate_1.json": b"{}"})
    assert th.extract(bare) is None
    stl = mac.home / "Desktop" / "part.stl"
    stl.write_bytes(b"solid x\nendsolid x\n")
    assert th.extract(stl) is None


@pytest.mark.parametrize("broken", [b"", b"not a zip at all", PNG + b"truncated zip"])
def test_a_damaged_file_costs_the_icon_and_never_the_screen(mac, broken):
    """MUTATION: remove the `except (OSError, zipfile.BadZipFile, ValueError)` around the zip. A single corrupt
    file in the folder then takes out the whole listing, which is the failure this feature was built to fix.
    """
    p = mac.home / "Desktop" / "damaged.3mf"
    p.write_bytes(broken)
    assert th.extract(p) is None


def test_a_member_that_is_not_an_image_is_not_served_as_one(mac):
    """A 3MF whose `plate_1.png` holds XML (a slicer bug, or a file written by something else) must not be sent
    to the phone as an image.

    MUTATION: delete the `_looks_like_an_image` check. The phone receives XML labelled `image/png` and draws a
    gap, which is indistinguishable from the bug the user reported.
    """
    p = a_3mf(mac.home / "Desktop" / "lying.3mf", {"Metadata/plate_1.png": b"<xml>not an image</xml>"})
    assert th.extract(p) is None


def test_a_member_too_large_to_be_an_icon_is_skipped_for_one_that_fits(mac):
    """MUTATION: drop the `MAX_BYTES` check. A 527 KB render (Orca writes one: `thumbnail_middle.png`) is then a
    candidate for a LIST ROW, and 24 of them is the 2.8 MB this feature deliberately avoids.
    """
    p = a_3mf(mac.home / "Desktop" / "big.3mf", {
        "Metadata/plate_1_small.png": png(b"HUGE", th.MAX_BYTES + 10),
        "Metadata/plate_1.png": png(b"FITS"),
    })
    assert th.extract(p) == png(b"FITS")


# ---- 2. small really is small --------------------------------------------------------------------------------
def test_small_prefers_the_small_variant_and_large_prefers_the_full_one(mac):
    """The bandwidth decision, pinned. The user's folder: 211 KiB of small pictures against 1,110 KiB of full ones,
    fetched over the relay from his phone.

    MUTATION: make `PREFER_SMALL` use `_LARGE_FIRST`. Both assertions collapse onto the same bytes and a list of
    24 rows costs five times what it should.
    """
    p = a_3mf(mac.home / "Desktop" / "both.3mf", {
        "Metadata/plate_1.png": png(b"FULL"),
        "Metadata/plate_1_small.png": png(b"SMALL"),
    })
    assert th.extract(p, th.PREFER_SMALL) == png(b"SMALL")
    assert th.extract(p, th.PREFER_LARGE) == png(b"FULL")


def test_a_plate_that_is_not_numbered_one_is_still_found(mac):
    """A multi-plate project whose first plate was deleted has `plate_2.png` and no `plate_1.png`. Falling back
    to "any plate" is what stops that file showing a gap.

    MUTATION: delete the `_PLATE_RE` pass. This file then has no icon despite carrying a perfectly good render.
    """
    p = a_3mf(mac.home / "Desktop" / "multi.3mf", {"Metadata/plate_2.png": png(b"P2"),
                                                   "Metadata/plate_3.png": png(b"P3")})
    assert th.extract(p, th.PREFER_SMALL) == png(b"P2")      # lowest-numbered, so the answer is stable


def test_any_embedded_image_is_better_than_no_icon(mac):
    """A 3MF from a writer nobody has heard of, with its picture somewhere unexpected.

    MUTATION: delete the final "any image" pass. The file shows a gap even though its picture is right there.
    """
    p = a_3mf(mac.home / "Desktop" / "odd.3mf", {"preview/render.jpg": JPEG + b"body"})
    assert th.extract(p) == JPEG + b"body"
    assert th.content_type(th.extract(p)) == "image/jpeg"


# ---- 3. G-code, against the real Orca fixture ----------------------------------------------------------------
def test_gcode_thumbnails_are_chosen_by_pixel_area_not_by_order():
    """The real fixture carries FOUR blocks in ascending order -- 32x32, 64x64, 160x160, 256x256 -- so "first
    wins" and "smallest wins" agree, and only `PREFER_LARGE` can tell them apart. Both ends are asserted.

    MUTATION: return `found[0]` for both preferences, or sort by payload length instead of area. The large case
    goes red: a detail screen gets the 32x32 and shows a blurred square.
    """
    small = th.extract(ORCA_GCODE, th.PREFER_SMALL)
    large = th.extract(ORCA_GCODE, th.PREFER_LARGE)
    assert small and large
    assert th.content_type(small) == "image/png" and th.content_type(large) == "image/png"
    assert len(small) < len(large)
    assert (len(small), len(large)) == (1005, 6582)          # the 32x32 and the 256x256 of this file


def test_a_gcode_with_no_thumbnail_block_answers_none():
    """`orca_sv08max_midfile.gcode` is a slice of the MIDDLE of a sliced file, so it has no header and no
    thumbnail: the honest answer is `None`.

    MUTATION: have `from_gcode` return the first base64-looking run it sees anywhere. A mid-file G-code then
    yields garbage that is not a picture.
    """
    assert th.extract(FIXTURES / "orca_sv08max_midfile.gcode") is None


def test_a_thumbnail_block_cut_off_by_the_read_budget_is_not_used(mac):
    """Only the first `GCODE_SCAN_BYTES` are read. A block whose `end` marker falls outside that window is half a
    picture, and half a picture must not be sent.

    MUTATION: drop the `if end is None: break`. The decode then runs on a truncated payload; with `validate=True`
    it usually raises, and the one that does not gives the phone a corrupt image.
    """
    p = mac.home / "Desktop" / "huge.gcode"
    body = b"; thumbnail begin 32x32 100\n" + b"; " + base64.b64encode(png(b"X")) + b"\n"
    p.write_bytes(b";HEADER\n" + b"; filler\n" * 200_000 + body + b"; thumbnail end\n")
    assert p.stat().st_size > th.GCODE_SCAN_BYTES
    assert th.extract(p) is None


def test_a_block_whose_base64_is_rubbish_is_skipped_not_served(mac):
    """MUTATION: remove `validate=True`, or the `except binascii.Error`. A stray non-base64 character then either
    raises out of a listing or decodes to bytes that are not an image.
    """
    p = mac.home / "Desktop" / "bad.gcode"
    p.write_bytes(b"; thumbnail begin 32x32 10\n; !!!!not base64!!!!\n; thumbnail end\n")
    assert th.extract(p) is None


# ---- 4. which rows are worth asking about ---------------------------------------------------------------------
def test_the_listing_says_which_files_could_have_a_picture(mac):
    """So 24 rows do not each fire a request that comes back 404. It is a question about the FORMAT: an unsliced
    3MF still answers true and its one request 404s, which is cheaper than opening 24 archives per listing.

    MUTATION: have `could_have_one` return True for everything. Every STL row then fires a request that 404s.
    """
    assert th.could_have_one("Owl_Beacon.3mf")
    assert th.could_have_one("plate.gcode") and th.could_have_one("plate.gco")
    # an STL embeds no picture, but the hub now DRAWS one (`model_preview`), so the phone must ask.
    assert th.could_have_one("part.stl")
    assert not th.could_have_one("notes.txt")


# ---- 5. the route ---------------------------------------------------------------------------------------------
async def test_the_route_serves_the_picture_with_its_real_content_type(hub, mac):
    """MUTATION: hard-code `content_type="image/png"`. A JPEG is then labelled PNG."""
    a_3mf(mac.home / "Desktop" / "ok.3mf", {"Metadata/plate_1.png": png(b"BODY")})
    r = await hub.get("/v1/files/thumbnail", params={"path": str(mac.home / "Desktop" / "ok.3mf")}, headers=hub.h)
    assert r.status == 200
    assert r.headers["Content-Type"].startswith("image/png")
    assert await r.read() == png(b"BODY")


async def test_the_route_says_in_words_that_a_file_has_no_picture(hub, mac):
    """404 must carry a reason and a fix, like every other refusal on this hub, because the phone shows them.

    MUTATION: return a bare `web.Response(status=404)`. The phone has nothing to say and shows a gap.
    """
    bare = a_3mf(mac.home / "Desktop" / "bare.3mf", {"Metadata/plate_1.json": b"{}"})
    r = await hub.get("/v1/files/thumbnail", params={"path": str(bare)}, headers=hub.h)
    # a 3MF with no picture is now DRAWN, so the first answer is "being drawn". This one has no model in it, the
    # drawing fails, and THEN the answer is the 404 this test is about.
    assert r.status == 202
    for _ in range(100):
        if hub.ctx.previews.failure(bare):
            break
        await asyncio.sleep(0.2)
    r = await hub.get("/v1/files/thumbnail", params={"path": str(bare)}, headers=hub.h)
    assert r.status == 404
    body = await r.json()
    assert body["reason"] and body["fix"]


async def test_the_route_is_confined_exactly_as_the_file_browser_is(hub, mac):
    """MUTATION: open the path directly instead of through `ctx.files.model_file`. The route then reads any file
    on the Mac, which is the confinement `/v1/files/content` exists to keep.
    """
    outside = mac.root / "not-shared.3mf"
    a_3mf(outside, {"Metadata/plate_1.png": png(b"SECRET")})
    r = await hub.get("/v1/files/thumbnail", params={"path": str(outside)}, headers=hub.h)
    assert r.status in (400, 403, 404)
    assert (await r.json())["reason"]


async def test_the_route_refuses_an_unsigned_caller(hub, mac):
    """MUTATION: add it to `server.PUBLIC_PATHS`. It reads the customer's files."""
    assert (await hub.get("/v1/files/thumbnail", params={"path": "/x.3mf"})).status == 401
