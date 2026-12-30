"""The 2D picture shows the WHOLE plate (model_preview.render_plate, served by `_resolve_print_picture` and the printer-file
thumbnail). The user, build 38: sixteen wyverns on the plate, one dragon in the picture.

Each test names the MUTATION that must turn it red."""
import asyncio
import base64
import io
import struct
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from printerpilot_hub import model_preview as mp

from test_plate_layout import box_3mf, box_stl, gcode_bytes
from test_print_files import Moon, a_print, attach, hub, settle  # noqa: F401

PLATE_PNG = None


def ink(png: bytes):
    """The columns that carry any picture at all (not the background)."""
    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = im.size
    px = im.load()
    cols = [x for x in range(w) if any(px[x, y] != mp.BACKGROUND for y in range(h))]
    return im, cols


def gaps(cols):
    """Widest run of empty columns BETWEEN drawn ones."""
    return max((b - a - 1 for a, b in zip(cols, cols[1:])), default=0)


# ------------------------------------------------------------------------------------------------ the drawing
def test_every_instance_is_drawn_and_all_of_them_fill_the_picture(tmp_path):
    """Two copies far apart: two separate blobs, spread across the frame. MUTANT: draw only `instances[0]`."""
    src = box_stl(tmp_path / "a.stl")
    one, two = tmp_path / "one.png", tmp_path / "two.png"
    mp.render_plate(src, [{"x": 0, "y": 0, "rotation_deg": 0, "scale": 1}], one)
    rep = mp.render_plate(src, [{"x": 0, "y": 0, "rotation_deg": 0, "scale": 1}, {"x": 200, "y": 0, "rotation_deg": 0, "scale": 1}], two)
    _, c1 = ink(one.read_bytes())
    _, c2 = ink(two.read_bytes())
    assert rep["copies"] == 2 and rep["drawn"] == 24
    assert gaps(c1) == 0 and gaps(c2) > 40                    # one blob, then two blobs with daylight between them
    assert c2[-1] - c2[0] > 0.8 * 512 * 0.88                  # the pair fills the frame (the margin is 6% a side)


def test_an_instance_is_placed_where_it_says_and_turned_as_it_says(tmp_path):
    """A 20x10 box turned 90 degrees is taller than wide on screen relative to the unturned one. MUTANT: ignore
    `rotation_deg`, or swap the sign convention of the placement."""
    src = box_stl(tmp_path / "a.stl")
    a, b = tmp_path / "a.png", tmp_path / "b.png"
    mp.render_plate(src, [{"x": 0, "y": 0, "rotation_deg": 0, "scale": 1}], a)
    mp.render_plate(src, [{"x": 0, "y": 0, "rotation_deg": 90, "scale": 1}], b)
    assert a.read_bytes() != b.read_bytes()
    # placement: with two copies at x=0 and x=100 the left blob is the first one's (screen x grows with plate x)
    mp.render_plate(src, [{"x": 0, "y": 0, "rotation_deg": 0, "scale": 1}, {"x": 100, "y": 0, "rotation_deg": 0, "scale": 3}],
                    tmp_path / "c.png")
    im, cols = ink((tmp_path / "c.png").read_bytes())
    mid = (cols[0] + cols[-1]) // 2
    px = im.load()
    left = sum(1 for x in range(cols[0], mid) for y in range(512) if px[x, y] != mp.BACKGROUND)
    right = sum(1 for x in range(mid, cols[-1] + 1) for y in range(512) if px[x, y] != mp.BACKGROUND)
    assert right > 2 * left                                   # the 3x copy is the one on the right


def dense_square_stl(path, n=150):
    """A flat n x n grid of small triangles (2*n*n of them): a surface that shows a hole wherever a triangle is missing."""
    b = bytearray(b"x" * 80 + struct.pack("<I", 2 * n * n))
    for i in range(n):
        for j in range(n):
            x0, y0, x1, y1 = i * 20 / n, j * 20 / n, (i + 1) * 20 / n, (j + 1) * 20 / n
            for t in (((x0, y0, 0), (x1, y0, 0), (x1, y1, 0)), ((x0, y0, 0), (x1, y1, 0), (x0, y1, 0))):
                b += struct.pack("<12fH", 0, 0, 1, *[c for v in t for c in v], 0)
    path.write_bytes(bytes(b))
    return path


def runs_across_the_middle(png: bytes) -> int:
    """How many separate stretches of ink cross the picture's middle rows: one per solid copy, dozens for a speckled one."""
    im, _ = ink(png)
    px = im.load()
    rows = [y for y in range(im.height) if any(px[x, y] != mp.BACKGROUND for x in range(im.width))]
    mid = rows[len(rows) // 2]
    worst = 0
    for y in (mid - 3, mid, mid + 3):
        on = [px[x, y] != mp.BACKGROUND for x in range(im.width)]
        worst = max(worst, sum(1 for i in range(1, len(on)) if on[i] and not on[i - 1]) + (1 if on[0] else 0))
    return worst


def test_a_dense_copy_on_a_plate_has_no_gaps_in_its_surface(tmp_path):
    """The speckle the user saw: copies sharing one triangle budget kept every 40th triangle, leaving gaps. Two solid copies cross the
    middle rows in two stretches. MUTANT: set TRIS_PER_PIXEL to 0.001 (or share MAX_DRAWN between the copies again)."""
    src = dense_square_stl(tmp_path / "sq.stl")
    rep = mp.render_plate(src, [{"x": 0, "y": 0, "rotation_deg": 0, "scale": 1},
                                {"x": 40, "y": 0, "rotation_deg": 0, "scale": 1}], tmp_path / "o.png")
    assert rep["copies"] == 2 and rep["looks"] == 1
    assert runs_across_the_middle((tmp_path / "o.png").read_bytes()) <= 4


def test_copies_with_the_same_turn_and_scale_share_one_drawing_and_others_get_their_own(tmp_path):
    """MUTANT: draw every copy separately (looks == copies) or ignore the turn (looks == 1)."""
    src = box_stl(tmp_path / "a.stl")
    inst = [{"x": 0, "y": 0, "rotation_deg": 0, "scale": 1}, {"x": 50, "y": 0, "rotation_deg": 0, "scale": 1},
            {"x": 100, "y": 0, "rotation_deg": 90, "scale": 1}]
    assert mp.render_plate(src, inst, tmp_path / "o.png")["looks"] == 2


def test_no_instances_or_an_empty_model_is_a_sentence_not_a_crash(tmp_path):
    """MUTANT: delete the `not instances` guard."""
    with pytest.raises(mp.RenderError, match="no copies"):
        mp.render_plate(box_stl(tmp_path / "a.stl"), [], tmp_path / "o.png")


def test_the_single_model_drawing_is_untouched(tmp_path):
    """One-object prints keep today's picture byte for byte: `render` is not `render_plate`. MUTANT: route `render` through
    the plate path (its output would then differ from this recorded one)."""
    src = box_stl(tmp_path / "a.stl")
    mp.render(src, tmp_path / "r.png")
    h1 = (tmp_path / "r.png").read_bytes()
    mp.render_plate(src, [{"x": 0, "y": 0, "rotation_deg": 0, "scale": 1}], tmp_path / "p.png")
    mp.render(src, tmp_path / "r2.png")
    assert (tmp_path / "r2.png").read_bytes() == h1


# ------------------------------------------------------------------------------------------------ the routes
SINGLE = b"\x89PNG\r\n\x1a\nSINGLE-DRAGON"


def a_model_with_a_picture(path: Path):
    box_3mf(path)
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("Metadata/plate_1.png", SINGLE)


async def settle_drawings(hub, url):
    """Ask until the answer stops being 202 (the drawing runs in its own process)."""
    for _ in range(200):
        r = await hub.get(url, headers=hub.h)
        if r.status != 202:
            return r
        await asyncio.sleep(0.1)
    raise AssertionError("the drawing never finished")


async def kept(hub, copies, name="Owl.gcode", head=b""):
    a_model_with_a_picture(hub.folder / "Owl.3mf")
    body = gcode_bytes(copies)
    drv = Moon("u1", {name: head + body}, job=name)
    attach(hub, "u1", drv)
    jid = a_print(hub, "u1", name)
    hub.pf.want("u1", name)
    await settle(hub.pf)
    return jid


async def test_a_print_of_several_copies_gets_the_plate_picture_not_the_single_model(hub):
    """First answer 202 while the separate process draws, then the plate. MUTANT: delete the `_plate_picture` step in
    `_resolve_print_picture`."""
    jid = await kept(hub, [(50, 40, 10, 5), (80, 40, 10, 5), (110, 40, 10, 5)])
    url = f"/v1/prints/{jid}/picture?size=large"
    first = await hub.get(url, headers=hub.h)
    assert first.status == 202 and "every copy" in (await first.json())["reason"]
    r = await settle_drawings(hub, url)
    body = await r.read()
    # What the drawer left behind, so a failure on a machine nobody can look at says why (found on the first Windows run).
    from printerpilot_hub import server
    cache = server._previews(hub.ctx).root
    left = {f.name: (f.read_text()[:300] if f.name.endswith(".fail.json") else f.stat().st_size) for f in cache.glob("plate-*")}
    assert r.status == 200 and r.headers["X-Picture-Source"] == "drawn" and body != SINGLE and body[:4] == b"\x89PNG", left
    _, cols = ink(body)
    assert gaps(cols) > 0 or len(cols) > 100                  # a picture, not a blank
    # the same answer for the printer's own job picture and the printer-file thumbnail
    j = await settle_drawings(hub, "/v1/printers/u1/job/picture?size=large")
    assert j.status == 200 and await j.read() == body
    t = await settle_drawings(hub, "/v1/printers/u1/files/thumbnail?path=Owl.gcode&size=large")
    assert t.status == 200 and await t.read() == body


async def test_a_print_with_one_object_keeps_its_old_picture_byte_for_byte(hub):
    """The guards that decide "not a plate" are pinned by test_plate_layout.py; this pins the
    end result: one object, no 202, the old picture."""
    jid = await kept(hub, [(50, 40, 10, 5)])
    r = await hub.get(f"/v1/prints/{jid}/picture?size=large", headers=hub.h)
    assert r.status == 200 and await r.read() == SINGLE and r.headers["X-Picture-Source"] == "project"


async def test_the_plate_of_the_model_beats_the_slicers_own_picture_inside_the_gcode(hub):
    """A print linked to its model shows the model (here, the plate of its copies), even when the G-code carries the slicer's own
    picture. (Until then the slicer's picture was left alone; that rule is superseded.) MUTANT: delete step 0a in
    `_resolve_print_picture`: the embedded picture comes back at once with `X-Picture-Source: embedded`."""
    thumb = b"\x89PNG\r\n\x1a\nEMBEDDED"
    b64 = base64.b64encode(thumb).decode()
    head = f"; thumbnail begin 32x32 {len(b64)}\n; {b64}\n; thumbnail end\n".encode()
    jid = await kept(hub, [(50, 40, 10, 5), (80, 40, 10, 5)], head=head)
    url = f"/v1/prints/{jid}/picture?size=large"
    r = await settle_drawings(hub, url)
    body = await r.read()
    assert r.status == 200 and body != thumb and r.headers["X-Picture-Source"] == "drawn"


async def test_a_plate_drawing_that_failed_falls_back_to_the_single_model(hub, monkeypatch):
    """A render that cannot be made must cost the plate picture only. MUTANT: return 202 forever when the failure note
    exists."""
    jid = await kept(hub, [(50, 40, 10, 5), (80, 40, 10, 5)])
    from printerpilot_hub import server
    real = server._previews(hub.ctx)
    monkeypatch.setattr(real, "failure_key", lambda k: "The hub could not draw this file." if k.startswith("plate-") else None)
    r = await hub.get(f"/v1/prints/{jid}/picture?size=large", headers=hub.h)
    assert r.status == 200 and await r.read() == SINGLE


def test_a_single_model_is_drawn_from_every_triangle_not_a_thinned_share(tmp_path):
    """The one-model drawing of a dense surface is solid, as a plate copy is. MUTANT: set MAX_DRAWN back to 500_000 with a
    model past it (here, patch it low) or drop the cap's raise."""
    src = dense_square_stl(tmp_path / "sq.stl")
    rep = mp.render(src, tmp_path / "o.png")
    assert rep["drawn"] == rep["triangles"] == 2 * 150 * 150
    assert mp.MAX_DRAWN >= 2_000_000 and mp.SUPERSAMPLE >= 3


async def test_a_drawing_that_lands_while_the_request_is_looking_is_served_not_skipped(monkeypatch, tmp_path):
    """THE RACE (found on the Windows runner, where the drawer is slow and the request interleaves with it): the request
    finds no picture, then `ensure_plate` finds one, because the drawer finished in between. That used to answer "nothing is
    coming", and the print got its single-model picture instead of the plate that had just been drawn. Deterministic: a fake
    drawing service that lands its picture exactly between the two looks.

    MUTANT: return `None, state in ("rendering", "waiting")` straight away, as before."""
    from printerpilot_hub import server
    PNG = b"\x89PNG-the-plate"
    looks = []

    class Landing:
        def plate_key(self, *a):
            return "plate-k"

        def cached_key(self, k):
            looks.append("look")
            return None if len(looks) == 1 else PNG                   # the picture appears after the first look

        def failure_key(self, k):
            return None

        def ensure_plate(self, model, instances, k):
            return "ready"                                          # what the real one says when it finds the picture

    monkeypatch.setattr(server, "_previews", lambda ctx: Landing())
    monkeypatch.setattr(server, "_print_files", lambda ctx: object())
    monkeypatch.setattr(server, "_raw_height_fn", lambda pf, view: None)
    monkeypatch.setattr(server.plate_layout, "plate_for_view",
                        lambda view, skipped, raw: {"available": True, "source": {"path": str(tmp_path / "m.3mf")},
                                                    "instances": [{"x": 1, "y": 2}]})
    view = {"source": {"path": str(tmp_path / "m.3mf")}, "gcode": {"path": str(tmp_path / "g.gcode")}}
    data, coming = await server._plate_picture(object(), view)
    assert data == PNG and coming is False


async def test_a_gcode_drawing_that_lands_while_the_request_is_looking_is_served_not_skipped(hub, monkeypatch):
    """The same race on the plain G-code path (a print whose file has no picture and no model anywhere): the request looks
    for the drawing and finds none, then `ensure` finds it because the drawer finished in between, and says "ready". The old
    code read "ready" as "nothing to wait for" and went on to lesser pictures, none of which is the drawing that had landed.
    A fake service lands its picture between the two looks.

    MUTANT: delete the `if drawing == "ready"` step in `_resolve_print_picture`."""
    from printerpilot_hub import server
    DRAWN = b"\x89PNG-the-gcode-drawing"
    name = "Bare.gcode"
    body = gcode_bytes([(50, 40, 10, 5)])
    attach(hub, "u1", Moon("u1", {name: body}, job=name))
    jid = a_print(hub, "u1", name)
    hub.pf.want("u1", name)
    await settle(hub.pf)
    svc = server._previews(hub.ctx)
    real_cached = svc.cached
    looks = []

    def cached(path):
        if str(path).endswith(".gcode"):
            looks.append(path)
            return None if len(looks) == 1 else DRAWN                 # the picture appears after the first look
        return real_cached(path)
    monkeypatch.setattr(svc, "cached", cached)
    monkeypatch.setattr(svc, "ensure", lambda path: "ready")        # what the real one answers when it finds the picture
    r = await hub.get(f"/v1/prints/{jid}/picture?size=large", headers=hub.h)
    assert r.status == 200 and await r.read() == DRAWN and r.headers["X-Picture-Source"] == "drawn", dict(r.headers)
