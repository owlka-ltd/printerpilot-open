"""A picture for EVERY file in the list.

WHAT WAS WRONG, measured on the live hub that day: the drawing machinery worked (a 464 MB G-code drew in 36 s, 64 MB resident)
but it only started when somebody ASKED for that file's picture, and the screen the user was on never asked. Nine G-code files
with no embedded picture sat undrawn for four days; the cache held three drawings. An STL or an unsliced 3MF could never get one
at all.

THE RULES PINNED HERE (each docstring names the MUTATION that turns it red):
  * an STL and an unsliced 3MF are drawn by the hub and then served as a picture;
  * the drawing really shows the part (not a blank tile, and a tall part differs from a flat one);
  * a file with a picture of its own is never redrawn;
  * the hub looks for files with no picture ITSELF, in sub-folders too, and draws a bounded number per sweep;
  * it does nothing while the machine is busy, and one failed sweep does not end the loop.

Nothing here talks to a printer. Clear `__pycache__` and run one mutation at a time.
"""
import asyncio
import inspect
import struct
import time
from pathlib import Path

import pytest
from PIL import Image

from printerpilot_hub import gcode_preview as gp
from printerpilot_hub import hub as hub_module
from printerpilot_hub import model_preview as mp
from printerpilot_hub import thumbnails as th

# The route fixture and its helpers are the ones the G-code tests already use.
from test_gcode_first_class import hub, square_layers, thumb, wait_drawn  # noqa: F401
from test_gcode_first_class import png_of, a_3mf as a_3mf_with_picture      # noqa: F401
from test_preview3mf import CUBE_T, CUBE_V, make_3mf, mesh_xml

PNG = b"\x89PNG\r\n\x1a\n"


def stl_box(path: Path, sx: float, sy: float, sz: float) -> Path:
    """A binary STL of a box. Same 12 triangles as the cube; only the proportions differ."""
    tris = []
    for a, b, c in CUBE_T:
        tris.append(tuple(CUBE_V[i] for i in (a, b, c)))
    out = bytearray(80) + struct.pack("<I", len(tris))
    for t in tris:
        out += struct.pack("<12f", 0, 0, 0, *[v * s for p in t for v, s in zip(p, (sx, sy, sz))])
        out += b"\0\0"
    path.write_bytes(bytes(out))
    return path


def bare_3mf(path: Path) -> Path:
    make_3mf(path, mesh_xml(1), '<item objectid="1"/>')
    return path


def ink(path: Path) -> list[tuple[int, int]]:
    img = Image.open(path).convert("RGB")
    w, h = img.size
    px = img.load()
    return [(x, y) for y in range(h) for x in range(w) if px[x, y] != mp.BACKGROUND]


# ------------------------------------------------------------------------------------------------ the drawing
def test_an_stl_is_drawn_as_a_shape_not_a_blank_tile(tmp_path):
    """MUTATION: in `model_preview.render`, delete the `draw.polygon(...)` call. The tile is all background."""
    stl = stl_box(tmp_path / "box.stl", 40, 40, 40)
    mp.render(stl, tmp_path / "o.png")
    pts = ink(tmp_path / "o.png")
    assert len(pts) > 5000                                       # a real fill, not a stray pixel
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert min(xs) > 10 and max(xs) < mp.SIZE - 10 and min(ys) > 10 and max(ys) < mp.SIZE - 10   # framed, not clipped


def test_a_tall_part_and_a_flat_part_do_not_draw_the_same(tmp_path):
    """The picture must be OF the file. MUTATION: ignore z in the projection (`up = [sa*se, ca*se, 0]`); a tall
    pillar and a flat plate then have the same silhouette and this fails."""
    mp.render(stl_box(tmp_path / "tall.stl", 10, 10, 60), tmp_path / "tall.png")
    mp.render(stl_box(tmp_path / "flat.stl", 60, 60, 4), tmp_path / "flat.png")

    def aspect(p):
        pts = ink(p)
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        return (max(ys) - min(ys)) / max(1, (max(xs) - min(xs)))

    assert aspect(tmp_path / "tall.png") > 1.5 * aspect(tmp_path / "flat.png")


def test_a_part_is_drawn_in_its_own_colour_and_an_empty_file_is_refused_in_words(tmp_path, monkeypatch):
    """MUTATION: make `_hex_to_rgb` always return DEFAULT_COLOUR; the red part is then drawn blue."""
    tris = [(tuple(CUBE_V[i] for i in t)) + ("#FF0000",) for t in CUBE_T]
    monkeypatch.setattr(mp, "_triangles", lambda p: [(a, b, c, col) for a, b, c, col in tris])
    (tmp_path / "x.3mf").write_bytes(b"x")
    mp.render(tmp_path / "x.3mf", tmp_path / "red.png")
    img = Image.open(tmp_path / "red.png").convert("RGB")
    pts = ink(tmp_path / "red.png")
    r, g, b = img.getpixel(pts[len(pts) // 2])
    assert r > g + 40 and r > b + 40                             # red-dominant, shaded but not blue
    empty = tmp_path / "empty.stl"
    empty.write_bytes(b"solid x\nendsolid x\n")
    monkeypatch.undo()
    with pytest.raises(mp.RenderError):
        mp.render(empty, tmp_path / "e.png")


def test_a_huge_mesh_is_thinned_not_refused(tmp_path, monkeypatch):
    """MUTATION: delete the `tris[:: ...]` stride. `drawn` equals `triangles` and the cap means nothing."""
    monkeypatch.setattr(mp, "MAX_DRAWN", 6)
    stl = stl_box(tmp_path / "b.stl", 10, 10, 10)
    report = mp.render(stl, tmp_path / "o.png")
    assert report["triangles"] == 12 and report["drawn"] <= 6


# ------------------------------------------------------------------------------------------------ the route
async def test_an_stl_is_drawn_by_the_hub_and_then_served(hub):
    """MUTATION: in `file_thumbnail`, drop `+ (".3mf", ".stl")` from the suffix test. An STL answers 404 at once."""
    s = stl_box(hub.docs / "part.stl", 30, 30, 20)
    r = await thumb(hub, s)
    assert r.status == 202
    await wait_drawn(hub, s)
    r = await thumb(hub, s)
    assert r.status == 200 and r.headers["X-Preview-Source"] == "drawn"
    assert (await r.read()).startswith(PNG)


async def test_an_unsliced_3mf_is_drawn_but_one_with_its_own_picture_is_not(hub):
    """The slicer's picture still wins. MUTATION: skip `thumbnails.extract` for a 3MF; the second file is then drawn
    too and its `X-Preview-Source` stops being `embedded`."""
    bare = bare_3mf(hub.docs / "bare.3mf")
    own = a_3mf_with_picture(hub.docs / "own.3mf", png_of(b"MINE"))
    assert (await thumb(hub, bare)).status == 202
    await wait_drawn(hub, bare)
    r = await thumb(hub, bare)
    assert r.status == 200 and r.headers["X-Preview-Source"] == "drawn"
    r = await thumb(hub, own)
    assert r.status == 200 and r.headers["X-Preview-Source"] == "embedded"
    assert await r.read() == png_of(b"MINE")


def test_the_listing_tells_the_phone_to_ask_for_an_stl_picture():
    """MUTATION: remove ".stl" from `MODEL_SUFFIXES`. The phone never asks and every STL stays a grey cube."""
    assert th.could_have_one("part.STL")


# ------------------------------------------------------------------------------------------------ drawing ahead
def make_tree(root: Path) -> dict[str, Path]:
    (root / "_dragon").mkdir(parents=True)
    (root / ".hidden").mkdir()
    files = {
        "plain": root / "_dragon" / "plain.gcode",
        "stl": stl_box(root / "part.stl", 10, 10, 10),
        "own3mf": a_3mf_with_picture(root / "own.3mf", png_of(b"MINE")),
        "hidden": root / ".hidden" / "secret.gcode",
        "notes": root / "notes.txt",
    }
    files["plain"].write_bytes(square_layers(5))
    files["hidden"].write_bytes(square_layers(5))
    files["notes"].write_text("hi")
    return files


def test_the_sweep_finds_files_with_no_picture_in_subfolders_only(tmp_path):
    """MUTATION A: do not descend (`depth < 0`): `_dragon/plain.gcode` is missed, which is exactly the user's folder.
    MUTATION B: delete the `_has_own_picture` test: `own.3mf` is queued for a pointless drawing.
    MUTATION C: delete the leading-dot skip: the hidden folder is drawn."""
    root = tmp_path / "pp"
    f = make_tree(root)
    svc = gp.PreviewService(tmp_path / "cache")
    found = set(gp.wanting_a_drawing(root, svc))
    assert found == {f["plain"], f["stl"]}


def test_the_sweep_skips_what_is_already_drawn_or_has_failed(tmp_path):
    """MUTATION: delete the `svc.cached(p) is not None or svc.failure(p)` test. A drawn file is queued again every
    sweep, forever, and a failed one is retried every five minutes."""
    root = tmp_path / "pp"
    f = make_tree(root)
    svc = gp.PreviewService(tmp_path / "cache")
    svc.root.mkdir(parents=True)
    k = gp._key(f["plain"])
    (svc.root / f"{k}.png").write_bytes(PNG)
    k2 = gp._key(f["stl"])
    (svc.root / f"{k2}.fail.json").write_text('{"reason": "no"}')
    assert gp.wanting_a_drawing(root, svc) == []


def test_the_sweep_leaves_out_a_file_too_big_to_draw(tmp_path, monkeypatch):
    """MUTATION: delete the `st.st_size > MAX_RENDER_BYTES` test."""
    root = tmp_path / "pp"
    f = make_tree(root)
    monkeypatch.setattr(gp, "MAX_RENDER_BYTES", 100)
    svc = gp.PreviewService(tmp_path / "cache")
    assert f["plain"] not in gp.wanting_a_drawing(root, svc)


async def test_a_sweep_draws_a_bounded_number_one_after_another_and_the_next_sweep_the_rest(tmp_path, monkeypatch):
    """MUTATION A: delete the `if started >= limit` break: all four are drawn in the first sweep.
    MUTATION B: delete the `await asyncio.wait([task])`: the drawings overlap instead of running one at a time, so a
    big folder lands on the hub in one go."""
    monkeypatch.setattr(gp, "hub_is_busy", lambda: False)
    root = tmp_path / "pp"
    root.mkdir()
    gs = []
    for i in range(4):
        g = root / f"f{i}.gcode"
        g.write_bytes(square_layers(5 + i))
        gs.append(g)
    svc = gp.PreviewService(tmp_path / "cache", budget_s=60)
    assert await gp.prewarm_once(svc, root, limit=3) == 3
    assert not svc._running                                      # each was waited for, none left running behind
    assert sum(svc.cached(g) is not None for g in gs) == 3
    assert await gp.prewarm_once(svc, root, limit=3) == 1
    assert all(svc.cached(g) is not None for g in gs)
    assert await gp.prewarm_once(svc, root, limit=3) == 0        # nothing left: no work, not a loop of retries


async def test_a_busy_machine_gets_no_drawings(tmp_path, monkeypatch):
    """The hub is recording live prints. MUTATION: delete the `if hub_is_busy(): return 0` line."""
    monkeypatch.setattr(gp, "hub_is_busy", lambda: True)
    root = tmp_path / "pp"
    root.mkdir()
    (root / "a.gcode").write_bytes(square_layers(5))
    svc = gp.PreviewService(tmp_path / "cache", budget_s=60)
    assert await gp.prewarm_once(svc, root) == 0
    assert svc.cached(root / "a.gcode") is None and not svc._running


def test_busy_means_the_load_is_high(monkeypatch):
    """MUTATION: have `hub_is_busy` return False always."""
    import os
    monkeypatch.setattr(os, "getloadavg", lambda: (100.0, 0, 0), raising=False)
    assert gp.hub_is_busy()
    monkeypatch.setattr(os, "getloadavg", lambda: (0.1, 0, 0), raising=False)
    assert not gp.hub_is_busy()


async def test_the_loop_survives_a_failed_sweep_and_still_draws(tmp_path, monkeypatch):
    """MUTATION: remove the `except Exception` in `prewarm_loop`; the first sweep's error ends the task and nothing is
    ever drawn."""
    monkeypatch.setattr(gp, "hub_is_busy", lambda: False)
    root = tmp_path / "pp"
    root.mkdir()
    g = root / "a.gcode"
    g.write_bytes(square_layers(5))
    svc = gp.PreviewService(tmp_path / "cache", budget_s=60)
    real = gp.wanting_a_drawing
    calls = {"n": 0}

    def flaky(r, s):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("disk hiccup")
        return real(r, s)

    monkeypatch.setattr(gp, "wanting_a_drawing", flaky)
    task = asyncio.create_task(gp.prewarm_loop(svc, lambda: root, every_s=0.05, first_delay_s=0))
    try:
        end = time.monotonic() + 30
        while svc.cached(g) is None and time.monotonic() < end:
            await asyncio.sleep(0.1)
        assert svc.cached(g) is not None and calls["n"] >= 2
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_the_hub_actually_starts_the_sweep():
    """`serve` must start it, or all of the above is a library nobody calls. This reads the source, so it pins the
    call and not the effect; the effect is shown by the loop test above. MUTATION: delete `start_prewarm(ctx)` from
    `hub.serve`."""
    src = inspect.getsource(hub_module.serve)
    assert "start_prewarm(ctx)" in src and "prewarm_task.cancel()" in src
