"""A PLATE OF COPIES previews, and its small parts survive (``Xmas_Slippers_94pc_x12_A1_14h18m.gcode.3mf``: one 3.76-million-triangle
slipper plus a 520-triangle hanging loop, placed 12 times.).

The synthetic file here has the same shape at a size a test can afford: object 3 = a dense red body (object 1, filament 1) plus a
tiny white loop (object 2, filament 2) standing above it, placed 12 times as build items. ``MAX_TRIANGLES`` is patched down so the
12 placements cross it while the file's own count does not, exactly as the user's did at 8 million.

Each test names the MUTATION that must turn it red."""
import asyncio
import io
import json
import math
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from printerpilot_hub import model_preview as mp
from printerpilot_hub import preview3mf as p3
from printerpilot_hub.preview3mf import PreviewError, build_preview, read_scene, read_triangles

from test_preview3mf import NS, make_3mf, mesh_xml
from test_print_files import hub  # noqa: F401

BODY = 20.0                 # the body is a BODY mm cube, its faces gridded N x N
N = 40                      # 6 faces x 2 x 40 x 40 = 19,200 triangles
LOOP_SEG, LOOP_SIDES = 24, 12  # the loop: a 24 x 12 torus = 576 triangles
LOOP_TRIS = 2 * LOOP_SEG * LOOP_SIDES
BODY_TRIS = 6 * 2 * N * N
COPIES = 12
LOOP_Z = BODY + 2.0         # the loop's centre stands 2 mm above the body's top
RED, WHITE = "#C12E1F", "#FFFFFF"


def body_mesh():
    verts, tris = [], []
    s = BODY / N
    for axis in range(3):
        for side in (0.0, BODY):
            base = len(verts)
            for i in range(N + 1):
                for j in range(N + 1):
                    p = [0.0, 0.0, 0.0]
                    p[axis] = side
                    p[(axis + 1) % 3] = i * s
                    p[(axis + 2) % 3] = j * s
                    verts.append(tuple(p))
            for i in range(N):
                for j in range(N):
                    a = base + i * (N + 1) + j
                    b, c, d = a + 1, a + N + 1, a + N + 2
                    tris += [(a, c, b), (b, c, d)]
    return verts, tris


def loop_mesh(cx=BODY / 2, cy=BODY / 2, cz=LOOP_Z, R=1.2, r=0.35):
    """A vertical ring (in the x-z plane), the shape of a hanging loop."""
    verts, tris = [], []
    for i in range(LOOP_SEG):
        u = 2 * math.pi * i / LOOP_SEG
        for j in range(LOOP_SIDES):
            v = 2 * math.pi * j / LOOP_SIDES
            rr = R + r * math.cos(v)
            verts.append((cx + rr * math.cos(u), cy + r * math.sin(v), cz + rr * math.sin(u)))
    for i in range(LOOP_SEG):
        for j in range(LOOP_SIDES):
            a = i * LOOP_SIDES + j
            b = i * LOOP_SIDES + (j + 1) % LOOP_SIDES
            c = ((i + 1) % LOOP_SEG) * LOOP_SIDES + j
            d = ((i + 1) % LOOP_SEG) * LOOP_SIDES + (j + 1) % LOOP_SIDES
            tris += [(a, c, b), (b, c, d)]
    return verts, tris


def obj_xml(oid, verts, tris):
    v = "".join(f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in verts)
    t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in tris)
    return f'<object id="{oid}" type="model"><mesh><vertices>{v}</vertices><triangles>{t}</triangles></mesh></object>'


def tiny_png(colour=(200, 40, 30, 255)):
    buf = io.BytesIO()
    Image.new("RGBA", (64, 64), colour).save(buf, "PNG")
    return buf.getvalue()


def plate_of_copies(path, copies=COPIES, picture=True):
    """Object 3 = body (1) + loop (2) as Bambu parts, placed ``copies`` times in a grid."""
    res = (obj_xml(1, *body_mesh()) + obj_xml(2, *loop_mesh()) +
           '<object id="3" type="model"><components><component objectid="1"/><component objectid="2"/></components></object>')
    build = "".join(f'<item objectid="3" transform="1 0 0 0 1 0 0 0 1 {30 * (k % 4)} {30 * (k // 4)} 0"/>'
                    for k in range(copies))
    cfg = ('<config><object id="3"><metadata key="extruder" value="1"/>'
           '<part id="1" subtype="normal_part"><metadata key="extruder" value="1"/></part>'
           '<part id="2" subtype="normal_part"><metadata key="extruder" value="2"/></part></object></config>')
    extra = {"Metadata/model_settings.config": cfg,
             "Metadata/project_settings.config": json.dumps({"filament_colour": [RED, WHITE]})}
    make_3mf(path, res, build, extra=extra)
    if picture:
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("Metadata/plate_1.png", tiny_png())
            z.writestr("Metadata/plate_1_small.png", tiny_png())
    return path


@pytest.fixture
def capped(monkeypatch):
    """The cap sits between the file's own count (19,776) and what its 12 placements hold (237,312)."""
    monkeypatch.setattr(p3, "MAX_TRIANGLES", 100_000)


def part(reply, colour):
    return next(x for x in reply["parts"] if x["colour"] == colour)


def white_triangles(reply):
    import base64
    from array import array
    q = part(reply, WHITE)
    v, i = array("f"), array("I")
    v.frombytes(base64.b64decode(q["vertices"]))
    i.frombytes(base64.b64decode(q["indices"]))
    return [[(v[3 * i[3 * t + k]], v[3 * i[3 * t + k] + 1], v[3 * i[3 * t + k] + 2]) for k in range(3)]
            for t in range(len(i) // 3)]


# ------------------------------------------------------------------------------------------------ the 3D preview
def test_a_plate_of_copies_past_the_cap_is_previewed_not_refused(tmp_path, capped):
    """Mutation: expand every copy before simplifying (the old read_triangles path) -> 'too large for the hub to read'."""
    p = plate_of_copies(tmp_path / "x12.3mf")
    with pytest.raises(PreviewError):
        read_triangles(p)                     # the full placement still IS past the cap: the guard is not removed
    r = build_preview(p, 30_000)
    assert r["decimated_from"] == COPIES * (BODY_TRIS + LOOP_TRIS)
    assert r["triangle_count"] <= 30_000
    assert r["coloured"] and set(r["colours"]) == {RED, WHITE}


def test_the_small_part_survives_whole_in_its_own_colour_on_every_copy(tmp_path, capped):
    """Mutation: simplify the loop with the body (drop SMALL_PART_TRIANGLES), or re-simplify the whole placed model in
    _preview_from -> the white part loses triangles or vanishes."""
    p = plate_of_copies(tmp_path / "x12.3mf")
    r = build_preview(p, 15_000)                # the body is cut to ~670 triangles a copy; the loop keeps all 576
    assert part(r, RED)["triangle_count"] < BODY_TRIS
    assert part(r, WHITE)["triangle_count"] == COPIES * LOOP_TRIS
    # ...and one loop sits above each copy's body, at that copy's place
    tops = {}
    for tri in white_triangles(r):
        cx = sum(c[0] for c in tri) / 3
        cy = sum(c[1] for c in tri) / 3
        tops.setdefault((round((cx - BODY / 2) / 30), round((cy - BODY / 2) / 30)), []).append(min(c[2] for c in tri))
    assert len(tops) == COPIES
    assert all(min(zs) > BODY for zs in tops.values())


def test_the_bounds_are_the_full_models_not_the_simplified_ones(tmp_path):
    """Mutation: take the bounds from the simplified triangles -> the box shrinks (cluster means sit inside the hull)."""
    p = plate_of_copies(tmp_path / "x12.3mf")
    lo, hi = read_triangles(p).bounds()        # the cap is not patched here: the full expansion fits
    r = build_preview(p, 12_000)
    assert r["bounds"]["min"] == pytest.approx(lo, abs=1e-6)
    assert r["bounds"]["max"] == pytest.approx(hi, abs=1e-6)


def test_a_relay_sized_ask_for_a_plate_of_copies_fits_the_relay_frame(tmp_path, capped):
    """Mutation: drop the scene-aware relay loop in _build_preview_for -> the reply can outgrow RELAY_REPLY_BYTES."""
    p = plate_of_copies(tmp_path / "x12.3mf")
    r = p3._build_preview_for(p, p3.RELAY_TARGET_TRIANGLES)
    assert len(json.dumps(r, separators=(",", ":"))) <= p3.RELAY_REPLY_BYTES
    assert part(r, WHITE)["triangle_count"] == COPIES * LOOP_TRIS


def test_a_file_with_one_copy_keeps_its_small_part_whole_too(tmp_path):
    """One copy is simplified by the same rule as twelve: the hanging loop keeps every triangle. Mutation: simplify a
    one-copy model as a single mesh (``_decimate`` of ``read_triangles``) -> the loop is thinned with the body."""
    p = plate_of_copies(tmp_path / "x1.3mf", copies=1)
    r = build_preview(p, 5_000)
    assert r["decimated_from"] == BODY_TRIS + LOOP_TRIS
    assert part(r, WHITE)["triangle_count"] == LOOP_TRIS
    assert not read_scene(p).instanced


def test_a_plate_of_copies_within_the_target_is_sent_whole(tmp_path):
    p = plate_of_copies(tmp_path / "x2.3mf", copies=2)
    r = build_preview(p, 150_000)
    assert r["triangle_count"] == 2 * (BODY_TRIS + LOOP_TRIS) and "decimated_from" not in r


def test_a_plate_of_copies_already_holds_every_copy_for_the_plate_layout(tmp_path):
    """Mutation: count only model_settings objects -> a print of 12 linked to this model would draw 144 slippers."""
    from printerpilot_hub import plate_layout
    assert plate_layout.source_object_count(plate_of_copies(tmp_path / "x12.3mf")) == COPIES
    assert plate_layout.source_object_count(plate_of_copies(tmp_path / "x1.3mf", copies=1)) == 1


# ------------------------------------------------------------------------------------------------ the picture
def test_copies_of_one_counts_a_plate_of_one_object_only(tmp_path):
    """Mutation: count items regardless of object -> a plate of two different things gets a close-up of one of them."""
    assert p3.copies_of_one(plate_of_copies(tmp_path / "x12.3mf")) == COPIES
    assert p3.copies_of_one(plate_of_copies(tmp_path / "x1.3mf", copies=1)) == 0
    two = make_3mf(tmp_path / "two.3mf", mesh_xml(2) + mesh_xml(3), '<item objectid="2"/><item objectid="3"/>')
    assert p3.copies_of_one(two) == 0
    assert p3.copies_of_one(tmp_path / "missing.3mf") == 0


def opaque_pixels(png: Path, box=None):
    import numpy as np
    im = Image.open(png).convert("RGBA")
    if box:
        im = im.crop(box)
    a = np.asarray(im).reshape(-1, 4)
    return [tuple(int(v) for v in px) for px in a[a[:, 3] > 200]]


def test_the_closeup_draws_one_copy_large_with_its_small_white_part_and_the_plate_inset(tmp_path):
    """Mutation: drop the loop (or its colour) when one copy is read -> no white loop pixels in the copy's area."""
    p = plate_of_copies(tmp_path / "x12.3mf")
    out = tmp_path / "c.png"
    rep = mp.render_closeup(p, out)
    assert rep["copies"] == COPIES and rep["inset"] and rep["drawn"] == BODY_TRIS + LOOP_TRIS
    im = Image.open(out)
    assert im.size == (mp.SIZE, mp.SIZE) and im.mode == "RGBA"
    copy_area = (0, 0, round(mp.SIZE * mp.CLOSEUP_COPY), round(mp.SIZE * (1 - mp.CLOSEUP_INSET) - 12))
    px = opaque_pixels(out, copy_area)
    whiteish = [q for q in px if min(q[:3]) > 150 and max(q[:3]) - min(q[:3]) < 30]
    reddish = [q for q in px if q[0] > 2 * q[1] and q[0] > 60]
    assert reddish and len(whiteish) > 40
    # the inset holds the slicer's plate picture (the synthetic one is flat red), on its card
    corner = opaque_pixels(out, (mp.SIZE - 60, mp.SIZE - 60, mp.SIZE - 20, mp.SIZE - 20))
    assert corner


def test_the_closeup_without_a_slicer_picture_is_the_copy_alone(tmp_path):
    p = plate_of_copies(tmp_path / "x12.3mf", picture=False)
    rep = mp.render_closeup(p, tmp_path / "c.png")
    assert not rep["inset"]


# ------------------------------------------------------------------------------------------------ the route
async def settle(hub, url, params):
    for _ in range(300):
        r = await hub.get(url, params=params, headers=hub.h)
        if r.status != 202:
            return r
        await asyncio.sleep(0.1)
    raise AssertionError("the drawing never finished")


async def test_the_large_picture_of_a_plate_of_copies_is_the_closeup_and_the_list_icon_is_the_slicers(hub):
    """Mutation: skip the close-up in _file_picture -> the large picture is the slicer's plate bytes."""
    p = plate_of_copies(hub.folder / "x12.3mf")
    slicer = tiny_png()
    first = await hub.get("/v1/files/thumbnail", params={"path": str(p), "size": "large"}, headers=hub.h)
    assert first.status == 202
    r = await settle(hub, "/v1/files/thumbnail", {"path": str(p), "size": "large"})
    assert r.status == 200 and r.headers["X-Preview-Source"] == "drawn"
    body = await r.read()
    assert body != slicer and Image.open(io.BytesIO(body)).size == (mp.SIZE, mp.SIZE)
    small = await hub.get("/v1/files/thumbnail", params={"path": str(p), "size": "small"}, headers=hub.h)
    assert small.status == 200 and await small.read() == slicer and small.headers["X-Preview-Source"] == "embedded"


async def test_the_large_picture_of_a_single_object_is_still_the_slicers(hub):
    """Mutation: draw a close-up for every 3MF -> a one-object file loses the slicer's picture."""
    p = plate_of_copies(hub.folder / "x1.3mf", copies=1)
    r = await hub.get("/v1/files/thumbnail", params={"path": str(p), "size": "large"}, headers=hub.h)
    assert r.status == 200 and await r.read() == tiny_png() and r.headers["X-Preview-Source"] == "embedded"


async def test_a_closeup_that_cannot_be_drawn_falls_back_to_the_slicers_picture(hub, monkeypatch):
    """Mutation: answer 202 or 404 for a failed close-up -> the sheet loses the picture it had before."""
    from printerpilot_hub import server
    p = plate_of_copies(hub.folder / "x12.3mf")
    svc = server._previews(hub.ctx)
    monkeypatch.setattr(svc, "ensure_closeup", lambda model, k: "failed")
    r = await hub.get("/v1/files/thumbnail", params={"path": str(p), "size": "large"}, headers=hub.h)
    assert r.status == 200 and await r.read() == tiny_png()


# ------------------------------------------------------------------------------------------------ transform order
def turned_plate(path):
    """Two items of object 2 (one turned about two axes and moved, one scaled x2 in x), each placing mesh 1 twice: once turned
    90 degrees about Z and moved, once only moved. An asymmetric tetrahedron-plus-point, so any swapped or transposed matrix
    lands somewhere else. (The reviewer's /tmp/rvchk/chk.py, as a standing test.)"""
    vs = [(0, 0, 0), (10, 0, 0), (0, 20, 0), (0, 0, 30), (5, 5, 5)]
    ts = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3), (0, 1, 4), (1, 2, 4)]
    res = (obj_xml(1, vs, ts) +
           '<object id="2" type="model"><components>'
           '<component objectid="1" transform="0 1 0 -1 0 0 0 0 1 3 4 5"/>'
           '<component objectid="1" transform="1 0 0 0 1 0 0 0 1 50 0 0"/></components></object>')
    build = ('<item objectid="2" transform="0 0 1 1 0 0 0 1 0 100 7 9"/>'
             '<item objectid="2" transform="2 0 0 0 1 0 0 0 1 -30 5 0"/>')
    return make_3mf(path, res, build)


def tri_set(soup):
    import numpy as np
    a = np.frombuffer(soup.xyz, dtype=np.float64).reshape(-1, 9)
    return a[np.lexsort(a.T[::-1])]


def test_each_copy_is_placed_exactly_where_the_old_full_expansion_put_it(tmp_path):
    """Mutation: apply the item before the component (_then(m, cm)), or transpose the 3x3 in _linear -> different corners."""
    import numpy as np
    scene = read_scene(turned_plate(tmp_path / "turned.3mf"))
    assert scene.instanced and len(scene.visits) == 4      # one mesh, four placements
    full = scene.expand()
    soup, total, _b = scene.preview_soup(10 ** 6)           # nothing to simplify: every triangle, placed by numpy
    assert total == len(full) == 24
    assert np.allclose(tri_set(soup), tri_set(full))
    # ...and both are where the 3MF spec puts them, worked out here from the raw matrices (row vectors: p' = p M + t;
    # the component's transform first, then the item's), so a shared mistake in composing the two cannot pass.
    def aff(s):
        v = [float(x) for x in s.split()]
        return np.array(v[:9]).reshape(3, 3), np.array(v[9:])
    comps = [aff("0 1 0 -1 0 0 0 0 1 3 4 5"), aff("1 0 0 0 1 0 0 0 1 50 0 0")]
    items = [aff("0 0 1 1 0 0 0 1 0 100 7 9"), aff("2 0 0 0 1 0 0 0 1 -30 5 0")]
    V = np.array([(0, 0, 0), (10, 0, 0), (0, 20, 0), (0, 0, 30), (5, 5, 5)], dtype=float)
    T = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3), (0, 1, 4), (1, 2, 4)]
    want = []
    for Mi, ti in items:
        for Mc, tc in comps:
            W = (V @ Mc + tc) @ Mi + ti
            want += [W[list(t)].reshape(-1) for t in T]
    want = np.array(want)
    assert np.allclose(tri_set(soup), want[np.lexsort(want.T[::-1])])


def test_the_bounds_of_turned_and_scaled_copies_match_the_full_expansion(tmp_path):
    """Mutation: bound each copy by its untransformed box, or skip the per-turn grouping -> a wrong box."""
    import numpy as np
    scene = read_scene(turned_plate(tmp_path / "turned.3mf"))
    lo, hi = scene.expand().bounds()
    soup, total, (blo, bhi) = scene.preview_soup(8)          # simplified: the bounds must still be the full model's
    assert total == 24
    assert np.allclose(blo, lo) and np.allclose(bhi, hi)
    r = build_preview(tmp_path / "turned.3mf", 5_000)
    assert np.allclose(r["bounds"]["min"], lo) and np.allclose(r["bounds"]["max"], hi)


# ------------------------------------------------------------------------------------------------ failure markers
def test_a_failure_marker_expires_so_a_refused_file_is_tried_again(tmp_path):
    """Mutation: drop the age test in failure_key -> the user's file, refused by the old reader, is replayed as failed for ever."""
    import time as _t
    from printerpilot_hub import gcode_preview as gp
    svc = gp.PreviewService(tmp_path / "cache")
    svc.root.mkdir(parents=True)
    (svc.root / "old.fail.json").write_text(json.dumps({"reason": "too large", "at": _t.time() - gp.FAILURE_TTL_S - 60}))
    (svc.root / "new.fail.json").write_text(json.dumps({"reason": "too large", "at": _t.time() - 60}))
    assert svc.failure_key("old") is None
    assert svc.failure_key("new") == "too large"


def test_a_new_render_version_does_not_see_an_old_versions_failure(tmp_path, monkeypatch):
    """Mutation: drop r{RENDER_VERSION} from the close-up key -> a marker from the old reader is found again."""
    from printerpilot_hub import gcode_preview as gp
    p = plate_of_copies(tmp_path / "x12.3mf")
    monkeypatch.setattr(gp, "RENDER_VERSION", 4)
    old_close, old_key = gp.PreviewService.closeup_key(p), gp._key(p)
    monkeypatch.setattr(gp, "RENDER_VERSION", 5)
    assert gp.PreviewService.closeup_key(p) != old_close and gp._key(p) != old_key
