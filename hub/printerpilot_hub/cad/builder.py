"""Turn a validated ``schema.Part`` into geometry with the pinned build123d kernel, deterministically.

ONLY THIS MODULE (and ``worker.py``, which hosts it) imports the kernel. The hub process never does: importing it
costs seconds and a few hundred MB, and a kernel crash must not take the printer monitor with it.

DETERMINISM. The same part description gives the same solid, byte for byte, in the exported STEP, STL, 3MF and
glTF. That needs three things the kernel does not do on its own, each pinned by a test:
  * steps run in document order and nothing here iterates a set or hashes anything;
  * the lettering font is chosen EXPLICITLY (``find_font``), never left to the kernel, which silently substitutes
    whatever it finds and warns on stderr, and its name and hash go into the stamp;
  * the one thing OCCT stamps into a STEP file, the wall-clock time in its header, is replaced by a fixed value.

NOTHING FAILS SILENTLY. A step the kernel cannot do raises ``BuildError`` with a sentence naming the step.
A kernel result that is "valid" but wrong, which is the usual way a boolean fails, is caught by checking the volume
that changed, not just the status flag.
"""
from __future__ import annotations

import copy
import hashlib
import io
import itertools
import math
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import build123d as bd
import OCP

from . import holes, schema
from .schema import Part
from .shapes import builders as shape_builders
from .shapes.kit import ShapeError

FIXED_STEP_TIME = "1970-01-01T00:00:00"
MESH_TOL, MESH_ANGLE = 0.01, 0.1          # export tessellation (mm, radians): fine enough that curves print smooth
SUPPORT_MM = 0.6                          # lettering must sit on at least this much material
BACKED_FRACTION = 0.985                   # and this much of it must be over the part, not hanging off an edge
MAX_IMAGE_PX, MAX_IMAGE_RECTS = 120, 900
MAX_ASSET_BYTES = 1_000_000
#: Rays x triangles per batch in `thin_walls_of`: bounds its memory (see there).
MEASURE_BATCH_CELLS = 1_000_000
MAX_SAMPLES = 30000                       # triangles the thickness check will measure; MORE THAN THIS IS "UNKNOWN"
ORIGIN_OFFSET = 1e-3                      # mm: rays start this far inside the surface, and it is added back to the distance
THICK_CAP_MM = 5.0                       # thicker than this is just "thick enough"; the check only cares about thin
WELD_MM = 1e-5                           # vertices closer than this are one vertex
WALL_FACING = 0.97                        # a ray's exit face is "the other side of a wall" if its normal is within ~14 degrees of opposite
MIN_HIT = 0.02                            # mm: a "hit" closer than this is the starting surface itself

FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


class BuildError(Exception):
    """The kernel could not do what a step asked. ``reason`` is a plain sentence naming the step."""

    def __init__(self, reason: str, step: str | None = None):
        super().__init__(reason)
        self.reason, self.step = reason, step


def find_font() -> Path:
    env = os.environ.get("PRINTERPILOT_CAD_FONT")
    for c in ([env] if env else []) + list(FONT_CANDIDATES):
        if c and Path(c).is_file():
            return Path(c)
    raise BuildError("There is no font on this computer that I can use for lettering. "
                     "Set PRINTERPILOT_CAD_FONT to a .ttf file.")


def kernel_stamp() -> dict[str, Any]:
    """Everything that decides what geometry a description produces (SPEC-PROJECT-DOCUMENT 2.3)."""
    out: dict[str, Any] = {"kernel": "build123d", "kernel_version": bd.__version__,
                           "ocp_version": getattr(OCP, "__version__", None),
                           "schema_version": schema.SCHEMA_VERSION, "python": sys.version.split()[0]}
    try:
        f = find_font()
        out["font"] = {"file": f.name, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
    except BuildError:
        out["font"] = None
    return out


# ------------------------------------------------------------------------------------------------ small helpers
def _place(shape: Any, at: list[float], rotate_z: float = 0.0) -> Any:
    return bd.Pos(*at) * bd.Rot(0, 0, rotate_z) * shape


def _rect(w: float, d: float, r: float) -> Any:
    r = min(r, min(w, d) / 2 - 1e-3)
    return bd.RectangleRounded(w, d, r) if r > 1e-6 else bd.Rectangle(w, d)


def _up(sketch: Any, height: float) -> Any:
    return bd.extrude(sketch, height)


def _check_valid(shape: Any, who: str) -> None:
    if not shape.is_valid or shape.volume <= 0:
        raise BuildError(f"{who} produced a shape the geometry engine considers broken. Try different sizes.")


def _step_who(op: dict[str, Any]) -> str:
    return schema._who(op["op"], op["id"], op)


# ------------------------------------------------------------------------------------------------ the shapes
def _polygon_outer_inner(sides: int, outer_d: float, wall: float) -> tuple[Any, Any]:
    ro = outer_d / 2
    ri = ro - wall / math.cos(math.pi / sides)        # the wall is measured across the flats, not the corners
    return bd.RegularPolygon(ro, sides), (bd.RegularPolygon(ri, sides) if ri > 0 else None)


def _make_shape(o: dict[str, Any]) -> Any:
    k = o["op"]
    if k == "box":
        x, y, z = o["size"]
        s = _up(_rect(x, y, o["corner_radius"]), z)
    elif k == "cylinder":
        s = bd.Cylinder(o["diameter"] / 2, o["height"], align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    elif k == "prism":
        p = o["profile"]
        if p["kind"] == "polygon":
            sk = bd.Polygon(*[tuple(pt) for pt in p["points"]], align=None)
        elif p["kind"] == "regular_polygon":
            sk = bd.RegularPolygon(p["diameter"] / 2, p["sides"])
        else:
            sk = _rect(p["width"], p["depth"], p["radius"])
        s = _up(sk, o["height"])
    elif k == "tray":
        x, y, z = o["size"]
        w, fl, r = o["wall"], o["floor"], o["corner_radius"]
        outer = _up(_rect(x, y, r), z)
        inner = bd.Pos(0, 0, fl) * _up(_rect(x - 2 * w, y - 2 * w, max(r - w, 0.0)), z - fl + 1.0)
        s = outer - inner
    elif k == "pot":
        d, h, w, fl, n = o["outer_diameter"], o["height"], o["wall"], o["floor"], o["sides"]
        if n == 0:
            outer = bd.Cylinder(d / 2, h, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
            inner = bd.Cylinder(d / 2 - w, h + 2.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        else:
            so, si = _polygon_outer_inner(n, d, w)
            outer, inner = _up(so, h), (_up(si, h + 2.0) if si is not None else None)
        if inner is None:
            raise BuildError(f"{_step_who(o)}: the wall leaves no hole inside the pot.", o["id"])
        s = outer - bd.Pos(0, 0, fl if fl > 0 else -1.0) * inner
    elif k == "divider":
        s = bd.Box(o["length"], o["thickness"], o["height"], align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    elif k in ("extrude", "revolve"):
        s = _sketch_solid(o)
    elif k == "loft":
        s = _loft(o)
    elif k == "sweep":
        s = _sweep(o)
    elif k == "shape":
        try:
            s = shape_builders.build_shape(o["kind"], o["params"])
        except ShapeError as e:
            raise BuildError(f"{_step_who(o)}: {e.reason}", o["id"]) from None
    else:
        raise AssertionError(k)
    if "rotate_z" in o or "at" in o:
        s = _place(s, o.get("at", [0.0, 0.0, 0.0]), o.get("rotate_z", 0.0))
    return s


# ------------------------------------------------------------------------------------------------ sketches
def _v(p: Any) -> Any:
    return bd.Vector(p[0], p[1], 0.0)


def _sketch_wire(loop: list[tuple]) -> Any:
    """One outline from ``sketch.walk`` as true lines, arcs and circles (the flattened points are only for checking)."""
    if loop[0][0] == "circle":
        _, c, r = loop[0]
        return bd.Wire([bd.Edge.make_circle(r, bd.Plane.XY.move(bd.Location((c[0], c[1], 0.0))))])
    edges = []
    for seg in loop:
        if seg[0] == "line":
            edges.append(bd.Edge.make_line(_v(seg[1]), _v(seg[2])))
            continue
        _, c, a, b, rev = seg
        t0 = math.atan2(a[1] - c[1], a[0] - c[0])
        sweep = (math.atan2(b[1] - c[1], b[0] - c[0]) - t0) % (2 * math.pi) or 2 * math.pi
        r, tm = math.dist(c, a), t0 + sweep / 2
        mid = (c[0] + r * math.cos(tm), c[1] + r * math.sin(tm))
        start, end = (b, a) if rev else (a, b)
        edges.append(bd.Edge.make_three_point_arc(_v(start), _v(mid), _v(end)))
    return bd.Wire(edges)


def _sketch_faces(doc: dict[str, Any]) -> list[Any]:
    """The solid regions of a sketch the schema has already solved and checked, flat on XY: each outer outline with the
    outlines directly inside it as holes."""
    from . import sketch
    sk = sketch.parse_sketch(doc)
    loops = sketch.walk(sk)
    flat = [sketch.flatten(loop) for loop in loops]
    return [bd.Face(_sketch_wire(loops[outer]), [_sketch_wire(loops[h]) for h in inner])
            for outer, inner in sketch.regions(flat)]


def _sketch_solid(o: dict[str, Any]) -> Any:
    faces = _sketch_faces(o["sketch"])
    if o["op"] == "extrude":
        solids = [bd.extrude(f, o["height"]) for f in faces]
    else:            # across in the sketch is X (out from the axis), back is Z (up): Plane.XZ maps local (x, y) to (x, 0, y)
        solids = [bd.revolve(bd.Plane.XZ * f, axis=bd.Axis.Z, revolution_arc=o["angle"]) for f in faces]
    s = solids[0]
    for x in solids[1:]:
        s = s + x
    return s


def _whole(s: Any) -> bool:
    """One sound solid with something in it: what every attempt of a loft or a sweep is held to before it is used."""
    return s is not None and s.is_valid and len(s.solids()) == 1 and s.volume > 0


def _one_outline(doc: dict[str, Any]) -> list[tuple]:
    """The one outline a sketch the schema checked holds, from ``sketch.walk``. Drawn either way round is fine: a face made
    from it faces up whichever way its wire runs (measured: a clockwise bottom lofts to the same volume)."""
    from . import sketch
    return sketch.walk(sketch.parse_sketch(doc))[0]


LOFT_RESAMPLE = 96          # points each outline is cut into when the kernel will not join the true lines and arcs


def _resampled_face(loop: list[tuple], z: float) -> Any:
    """The outline as LOFT_RESAMPLE corners evenly spaced along it, starting at the one nearest straight right of its
    middle: a fallback for outlines the kernel cannot match piece to piece."""
    from . import sketch
    pts = sketch.flatten(loop)
    ring = pts + [pts[0]]
    seg = [math.dist(ring[i], ring[i + 1]) for i in range(len(pts))]
    total = sum(seg)
    cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    out, i, done = [], 0, 0.0
    for k in range(LOFT_RESAMPLE):
        want = total * k / LOFT_RESAMPLE
        while done + seg[i] < want:
            done, i = done + seg[i], i + 1
        f = (want - done) / seg[i] if seg[i] else 0.0
        out.append((ring[i][0] + (ring[i + 1][0] - ring[i][0]) * f, ring[i][1] + (ring[i + 1][1] - ring[i][1]) * f))
    first = min(range(len(out)), key=lambda j: (abs(math.atan2(out[j][1] - cy, out[j][0] - cx)), -out[j][0]))
    out = out[first:] + out[:first]
    return bd.Face(bd.Wire.make_polygon([bd.Vector(x, y, z) for x, y in out], close=True))


def _loft(o: dict[str, Any]) -> Any:
    """The bottom outline at z = 0 joined to the top one at z = height. The true lines and arcs first; if the kernel cannot
    join those (outlines made of very different pieces), both cut into the same number of evenly spaced corners."""
    bottom, top, h = _one_outline(o["bottom"]), _one_outline(o["top"]), o["height"]
    attempts = (lambda: (bd.Face(_sketch_wire(bottom)), bd.Pos(0, 0, h) * bd.Face(_sketch_wire(top))),
                lambda: (_resampled_face(bottom, 0.0), _resampled_face(top, h)))
    for faces in attempts:
        try:
            s = bd.loft(list(faces()))
        except Exception:
            continue
        if _whole(s):
            return s
    raise BuildError(f"{_step_who(o)}: the bottom outline could not be joined to the top one. Try outlines that are more "
                     "alike, or start them at matching corners.", o["id"])


SWEEP_TRANSITIONS = ("RIGHT", "ROUND", "TRANSFORMED")     # how a sharp corner of the path is turned: mitred first
SWEEP_SLACK = 0.02          # share of area x length a sweep's volume may differ by, beyond what its bends explain


def _sweep(o: dict[str, Any]) -> Any:
    """The profile carried along the path. The path is drawn seen from the front (Plane.XZ: across is X, back is Z); the
    profile goes on its start, square to it, its across along the path's right-hand side in that view and its back
    along +Y, so a path that starts straight up carries the profile exactly as drawn seen from above. Each way of turning
    a corner is tried in turn and held to two tests, because the kernel can hand back a sound-looking solid of the
    wrong size (a mitred L swept with the "transformed" corner came out at half its volume): one solid, and a volume
    within reach x total turn (Pappus, for a profile off its (0, 0)) plus 2% of area x length."""
    from . import sketch
    profile = _one_outline(o["profile"])
    segs = sketch.walk_path(sketch.parse_sketch(o["path"]))
    path = bd.Plane.XZ * _sketch_wire(segs)
    (sx, sy), (tx, ty) = sketch.piece_ends(segs[0])[:2]
    plane = bd.Plane(origin=(sx, 0.0, sy), x_dir=(ty, 0.0, -tx), z_dir=(tx, 0.0, ty))
    face = plane * bd.Face(_sketch_wire(profile))
    m = sketch.sweep_measures(o["profile"], o["path"])
    expect = m["area"] * m["length"]
    slack = m["area"] * m["reach"] * m["turn"] + SWEEP_SLACK * expect
    for how in SWEEP_TRANSITIONS:
        try:
            s = bd.sweep(face, path=path, is_frenet=False, transition=getattr(bd.Transition, how))
        except Exception:
            continue
        if _whole(s) and abs(s.volume - expect) <= slack:
            return s
    raise BuildError(f"{_step_who(o)}: the outline could not be carried along this path. Try a gentler bend, longer "
                     "pieces either side of a sharp corner, or a smaller outline.", o["id"])


# ------------------------------------------------------------------------------------------------ edges
def _select_edges(body: Any, which: str) -> Any:
    edges = body.edges()
    bb = body.bounding_box()
    tol = 1e-4

    def flat_at(e: Any, z: float) -> bool:
        b = e.bounding_box()
        return abs(b.min.Z - z) < tol and abs(b.max.Z - z) < tol
    if which == "vertical":
        return edges.filter_by(bd.Axis.Z)
    if which == "top":
        return edges.filter_by(lambda e: flat_at(e, bb.max.Z))
    if which == "bottom":
        return edges.filter_by(lambda e: flat_at(e, bb.min.Z))
    return edges


def _round_edges(body: Any, o: dict[str, Any]) -> Any:
    who, which = _step_who(o), o["edges"]
    edges = _select_edges(body, which)
    if len(edges) == 0:
        raise BuildError(f"{who}: there are no {schema.EDGE_WORDS[which]} on this part to work on.", o["id"])
    size = o.get("radius", o.get("length"))
    try:
        out = body.fillet(size, edges) if o["op"] == "fillet" else body.chamfer(size, None, edges)
    except Exception:
        out = None
    if out is None or not out.is_valid or out.volume <= 0:
        raise BuildError(f"{who}: {size:g} mm is too big for {schema.EDGE_WORDS[which]} on this part, "
                         "or they meet in a way I cannot round. Try a smaller size.", o["id"])
    return out


# ------------------------------------------------------------------------------------------------ lettering
_FACE_AXIS = {"front": (0, -1, 0), "back": (0, 1, 0), "left": (-1, 0, 0), "right": (1, 0, 0), "top": (0, 0, 1),
              "bottom": (0, 0, -1)}       # "bottom" is for ``hollow`` only: lettering has no "bottom" in the schema
FACING_MIN = 0.5            # a side counts as "the back" if its outward direction is within 60 degrees of straight back


def _target_face(body: Any, face: str, who: str, sid: str) -> Any:
    """The largest flat face that looks the named way. A side face may be turned up to 60 degrees from the axis, so
    "the back" of a part whose long wall runs corner to corner is that wall; "top" must be level."""
    axis = _FACE_AXIS[face]
    def facing(f: Any) -> float:
        n = f.normal_at()
        return n.X * axis[0] + n.Y * axis[1] + n.Z * axis[2]
    if face in ("top", "bottom"):
        cands = [f for f in body.faces() if f.geom_type == bd.GeomType.PLANE and facing(f) > 0.999]
    else:
        cands = [f for f in body.faces() if f.geom_type == bd.GeomType.PLANE and abs(f.normal_at().Z) < 1e-3
                 and facing(f) > FACING_MIN]
    if not cands:
        raise BuildError(f"{who}: there is no flat {face} on this part to put it on.", sid)
    return max(cands, key=lambda f: (round(f.area, 3), facing(f)))


def _frame(face: Any, side: str) -> Any:
    """The drawing plane on a face: its outward normal, with "right" being right as seen looking at it."""
    n = face.normal_at()
    x = (1, 0, 0) if side == "top" else (-n.Y, n.X, 0)
    return bd.Plane(origin=face.center(), x_dir=x, z_dir=(n.X, n.Y, n.Z))


def _flat_solid(o: dict[str, Any], assets: Callable[[str], bytes] | None) -> tuple[Any, float]:
    """The lettering or picture as a 2D shape lying on the XY plane, centred, plus its extrusion distance."""
    who = _step_who(o)
    if o["op"] == "emboss_text":
        with bd.BuildSketch() as sk:
            bd.Text(o["text"], o["size"], font_path=str(find_font()),
                    align=(bd.Align.CENTER, bd.Align.CENTER))
        if sk.sketch.area <= 0:
            raise BuildError(f"{who}: none of those characters could be drawn in the available font.", o["id"])
        return sk.sketch, o["depth"]
    if assets is None:
        raise BuildError(f"{who}: no pictures are available to build from.", o["id"])
    try:
        data = assets(o["asset"])
    except KeyError:
        raise BuildError(f"{who}: the picture it names is not stored with this design.", o["id"]) from None
    return _picture_shape(data, o, who), o["depth"]


def _picture_shape(data: bytes, o: dict[str, Any], who: str) -> Any:
    if len(data) > MAX_ASSET_BYTES:
        raise BuildError(f"{who}: that picture file is over {MAX_ASSET_BYTES // 1_000_000} MB.", o["id"])
    if data.lstrip()[:5] in (b"<?xml", b"<svg ") or b"<svg" in data[:2048]:
        return _svg_shape(data, o, who)
    return _raster_shape(data, o, who)


def _svg_shape(data: bytes, o: dict[str, Any], who: str) -> Any:
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "a.svg"
        p.write_bytes(data)
        try:
            items = bd.import_svg(str(p))
        except Exception as e:
            raise BuildError(f"{who}: I could not read that SVG picture ({type(e).__name__}).", o["id"]) from None
    faces = [i for i in items if isinstance(i, bd.Face)]
    if not faces:
        raise BuildError(f"{who}: that SVG has no filled shapes to raise. Strokes alone cannot be printed.", o["id"])
    sk = bd.Sketch(faces)
    bb = sk.bounding_box()
    scale = o["width"] / max(bb.size.X, 1e-6)
    sk = sk.scale(scale)
    bb = sk.bounding_box()
    c = bb.center()
    return bd.Pos(-c.X, -c.Y, 0) * sk


def _raster_shape(data: bytes, o: dict[str, Any], who: str) -> Any:
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:
        raise BuildError(f"{who}: that file is not a picture I can read (PNG, JPEG or SVG).", o["id"]) from None
    scale = min(1.0, MAX_IMAGE_PX / max(im.size))
    if scale < 1.0:
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
    if im.mode in ("RGBA", "LA", "PA"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        im = Image.alpha_composite(bg, rgba)       # transparent counts as white paper
    grey = im.convert("L")
    w, h = grey.size
    px = grey.load()
    ink = [[(px[x, y] < o["threshold"]) != o["invert"] for x in range(w)] for y in range(h)]
    rects = _merge_runs(ink, w, h)
    if not rects:
        raise BuildError(f"{who}: nothing in that picture is dark enough to raise at this cut-off. "
                         "Try a different darkness cut-off, or swap light and dark.", o["id"])
    if len(rects) > MAX_IMAGE_RECTS:
        raise BuildError(f"{who}: that picture is too detailed to build as relief ({len(rects)} pieces; "
                         f"the most I will do is {MAX_IMAGE_RECTS}). Use a simpler picture or an SVG.", o["id"])
    k = o["width"] / w                                  # millimetres per pixel
    pieces = [bd.Pos((x0 + x1) / 2 * k - o["width"] / 2, -((y0 + y1) / 2) * k + h * k / 2, 0)
              * bd.Rectangle((x1 - x0) * k, (y1 - y0) * k) for x0, x1, y0, y1 in rects]
    fused = pieces[0].fuse(*pieces[1:]) if len(pieces) > 1 else pieces[0]
    return bd.Sketch(fused.faces()) if hasattr(fused, "faces") else fused


def _merge_runs(ink: list[list[bool]], w: int, h: int) -> list[tuple[int, int, int, int]]:
    """Row runs of ink, joined downwards when the same run repeats: far fewer pieces than one per pixel."""
    open_runs: dict[tuple[int, int], int] = {}
    out: list[tuple[int, int, int, int]] = []
    for y in range(h + 1):
        runs: list[tuple[int, int]] = []
        if y < h:
            x = 0
            while x < w:
                if ink[y][x]:
                    x0 = x
                    while x < w and ink[y][x]:
                        x += 1
                    runs.append((x0, x))
                else:
                    x += 1
        for r, start in sorted(open_runs.items()):
            if r not in runs:
                out.append((r[0], r[1], start, y))
        open_runs = {r: open_runs.get(r, y) for r in runs}
    return sorted(out, key=lambda t: (t[2], t[0]))


def _emboss(body: Any, o: dict[str, Any], assets: Callable[[str], bytes] | None) -> Any:
    who, face = _step_who(o), o["face"]
    plane = _frame(_target_face(body, face, who, o["id"]), face)
    flat, depth = _flat_solid(o, assets)
    flat = bd.Pos(o["offset"][0], o["offset"][1], 0) * flat
    out_dir, in_dir = (0, 0, 1), (0, 0, -1)
    probe = plane * bd.extrude(flat, SUPPORT_MM if o["mode"] == "raised" else depth, dir=in_dir)
    probe_v = probe.volume
    backed = (body & probe).volume if probe_v > 0 else 0.0
    if probe_v <= 0 or backed < BACKED_FRACTION * probe_v:
        pct = 0 if probe_v <= 0 else round(100 * backed / probe_v)
        if o["mode"] == "engraved" and backed > 0:
            raise BuildError(f"{who}: engraving {depth:g} mm deep would cut through the part or off its edge; "
                             f"only {pct}% of it would be in solid material. Make it shallower or smaller.", o["id"])
        raise BuildError(f"{who}: only {pct}% of it would sit on the {face} of the part; the rest would hang off "
                         "the edge or over empty space. Make it smaller, shorter or move it.", o["id"])
    # No "did the volume change by the right amount" check on the result: the kernel's volume of a fused solid with
    # curved lettering is only good to a few percent (measured 5% low on a part that was joined correctly), so such a
    # test fails good parts. The backing test above compares like with like and is the one that can tell a letter
    # hanging over an edge from one sitting on the face.
    if o["mode"] == "raised":
        out = body + plane * bd.extrude(flat, depth, dir=out_dir)
    else:
        out = body - probe
    if not out.is_valid or len(out.solids()) != len(body.solids()):
        raise BuildError(f"{who}: it did not join the {face} cleanly. Try moving or resizing it.", o["id"])
    return out


# ------------------------------------------------------------------------------------------------ screw holes
HOLE_OVER = 0.5           # mm every hole cutter starts outside the surface, so no face of it lies exactly on the part's
HOLE_FULL = 0.995         # a piece of a hole that must be in solid material counts as "in" at this share of its volume
HOLE_PROBE_R = 0.05       # mm radius of the thin rod used to measure how thick the part is along the hole's line


def _down_cyl(d: float, top: float, bottom: float) -> Any:
    """A cylinder on the hole's axis from ``top`` down to ``bottom`` (local z; the surface is z = 0, the part is below)."""
    return bd.Pos(0, 0, bottom) * bd.Cylinder(d / 2, top - bottom, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))


@dataclass
class HolePlan:
    cutter: Any                                   # everything the hole takes away, placed on the part
    must_fill: list[tuple[Any, str]]              # (solid, sentence): each must lie in solid material, or the hole is refused
    probe: Any                                    # a thin rod along the axis: its overlap / its section is the part's thickness
    probe_area: float


def _probe_at(o: dict[str, Any], plane: Any, reach: float) -> Any:
    """The thin rod along the hole's axis, placed: its overlap with the part over HOLE_PROBE_AREA is the part's thickness."""
    return plane * bd.Pos(o["offset"][0], o["offset"][1], 0) * _down_cyl(2 * HOLE_PROBE_R, 0, -reach)


HOLE_PROBE_AREA = math.pi * HOLE_PROBE_R ** 2


def _thread_cutter(o: dict[str, Any], length: float, through: bool) -> tuple[Any, list[tuple[Any, str]]]:
    """A printed thread ``length`` deep (local frame, surface at z = 0) with its 45 degree lead-in, and the pieces of it that
    must lie in solid material. The thread is the catalogue's own (``thread_rod``) grown by THREAD_CLEARANCE, running
    THREAD_OVER past the surface and, right through, past the far face too, so no face of it lies on the part's."""
    from .shapes.build_mech import matched_thread
    from .shapes.kit import ShapeError
    size, who = o["size"], _step_who(o)
    why = holes.thread_refusal(size, length)
    if why:
        raise BuildError(f"{who}: {why}{' (that is how thick the part is along the hole)' if through else ''}.", o["id"])
    pitch, nom, over = holes.THREAD_PITCH[size], holes.nominal(size), holes.THREAD_OVER
    bottom = -(length + over) if through else -length
    # The groove is anchored at its bottom and its top is outside the part, so it can run further out than asked: the
    # matched sweep (see build_mech.matched_thread) only builds at certain lengths, and only it meshes with a printed post.
    try:
        rod, _ = matched_thread(nom, pitch, length + 2 * over, grow=holes.THREAD_CLEARANCE)
    except ShapeError:
        raise BuildError(f"{who}: the {size} thread would not build there. Try a slightly different depth.", o["id"]) from None
    rod = bd.Pos(0, 0, bottom) * rod
    top_d, ld = holes.lead_in(size)
    minor = holes.thread_minor(size)
    cone = bd.Pos(0, 0, -ld) * bd.Cone(minor / 2, top_d / 2 + HOLE_OVER, ld + HOLE_OVER,
                                         align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    cutter = rod.fuse(cone)
    if not cutter.is_valid or len(cutter.solids()) != 1:
        raise BuildError(f"{who}: the {size} thread would not build there. Try a slightly different depth.", o["id"])
    d = holes.hole_diameter(size, holes.PRINTED)
    must = [(bd.Pos(0, 0, -ld) * bd.Cone(minor / 2, top_d / 2, ld, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)),
             f"the lead-in at the mouth of the thread ({_fmt_mm(top_d)} mm wide) does not fit in the part there")]
    if through:
        must.append((_down_cyl(d, 0, -length), "a printed thread right through needs solid plastic all the way along it, "
                                               "and this line crosses a gap. Give it a depth instead"))
    else:
        must.append((_down_cyl(d, 0, -length), f"a {_fmt_mm(length)} mm deep thread there would break out of the part"))
    return cutter, must


def _hole_plan(o: dict[str, Any], plane: Any, reach: float, thick: float | None = None) -> HolePlan:
    """The hole in its own frame (the surface at z = 0, drilling towards minus z), placed with ``plane`` and ``offset``.
    ``reach`` is further than the part can be thick, so "right through" goes through everything on the line. ``thick`` is
    the part's measured thickness along the line, which a printed thread right through needs (it is that long)."""
    size, fit, head, depth = o["size"], o["fit"], o["head"], o["depth"]
    who = _step_who(o)
    at = plane * bd.Pos(o["offset"][0], o["offset"][1], 0)
    if fit == holes.PRINTED:
        through = depth <= 0
        if through and thick is None:
            raise BuildError(f"{who}: the part's thickness along the hole was not measured.", o["id"])
        cutter, must = _thread_cutter(o, thick if through else depth, through)
        return HolePlan(at * cutter, [(at * s, why) for s, why in must], _probe_at(o, plane, reach), HOLE_PROBE_AREA)
    d = holes.hole_diameter(size, fit)
    ins_d, ins_depth, ins_wall = holes.INSERT_HOLE[size]
    blind = fit == holes.INSERT or depth > 0
    bottom = -(depth if depth > 0 else ins_depth) if blind else -reach
    pieces = [_down_cyl(d, HOLE_OVER, bottom)]
    must: list[tuple[Any, str]] = []
    if fit == holes.NUT_TRAP:
        af, nut_depth = holes.nut_pocket(size)
        pieces.append(bd.Pos(0, 0, -nut_depth) * bd.extrude(bd.RegularPolygon(af / math.sqrt(3), 6), nut_depth + HOLE_OVER))
        must.append((bd.Pos(0, 0, -nut_depth) * bd.extrude(bd.RegularPolygon(af / math.sqrt(3), 6), nut_depth),
                     f"the {size} nut pocket ({_fmt_mm(af)} mm across, {_fmt_mm(nut_depth)} mm deep) does not fit in the part "
                     "there: it would break out of a side or through the far face"))
    recess = holes.head_recess(size, head)
    if head == holes.COUNTERBORE:
        cd, cdepth = recess
        pieces.append(_down_cyl(cd, HOLE_OVER, -cdepth))
        must.append((_down_cyl(cd, 0, -cdepth), f"the recess for the screw head ({_fmt_mm(cd)} mm wide, {_fmt_mm(cdepth)} mm "
                                                 "deep) does not fit in the part there"))
    elif head == holes.COUNTERSINK:
        cd, cdepth = recess
        # the cone carried on up past the surface, so it still meets the surface at exactly ``cd``
        pieces.append(bd.Pos(0, 0, -cdepth) * bd.Cone(d / 2, cd / 2 + HOLE_OVER, cdepth + HOLE_OVER,
                                                         align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)))
        must.append((bd.Pos(0, 0, -cdepth) * bd.Cone(d / 2, cd / 2, cdepth, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)),
                     f"the countersink ({_fmt_mm(cd)} mm wide) does not fit in the part there"))
    if blind:
        must.append((_down_cyl(d, 0, bottom), f"a {_fmt_mm(-bottom)} mm deep hole there would break out of the part"))
    else:
        must.append((_down_cyl(d, 0, -min(0.4, reach)), "the hole hangs off the edge of that side"))
    if fit == holes.INSERT:
        must.append((_down_cyl(ins_d + 2 * ins_wall, 0, -ins_depth),
                     f"an {size} heat-set insert needs at least {_fmt_mm(ins_wall)} mm of plastic all round its hole, and there "
                     "is less than that there"))
    cutter = pieces[0].fuse(*pieces[1:]) if len(pieces) > 1 else pieces[0]
    if cutter is None or cutter.volume <= 0:
        raise BuildError(f"{who} could not be drawn. Try a different size.", o["id"])
    return HolePlan(at * cutter, [(at * s, why) for s, why in must], _probe_at(o, plane, reach), HOLE_PROBE_AREA)


def _fmt_mm(x: float) -> str:
    return f"{round(x, 2):g}"


def _check_hole(plan: HolePlan, overlap: Callable[[Any], float], o: dict[str, Any]) -> None:
    """Refuse in words when a piece of the hole that has to be in solid material is not. ``overlap(solid)`` is the volume the
    part shares with ``solid``."""
    who = _step_who(o)
    thick = overlap(plan.probe) / plan.probe_area
    if thick < 0.05:
        raise BuildError(f"{who}: there is no part at that place on the {o['face']} side to drill into. Move it onto the part.",
                         o["id"])
    for solid, why in plan.must_fill:
        if overlap(solid) < HOLE_FULL * solid.volume:
            raise BuildError(f"{who}: {why} (the part is about {_fmt_mm(thick)} mm thick along that line). Move it, use a "
                             "smaller size, or change the depth.", o["id"])


def _thickness(o: dict[str, Any], overlap: Callable[[Any], float], plane: Any, reach: float) -> float | None:
    """How thick the part is along the hole's line, measured only when a printed thread right through needs it."""
    if o["fit"] != holes.PRINTED or o["depth"] > 0:
        return None
    thick = overlap(_probe_at(o, plane, reach)) / HOLE_PROBE_AREA
    if thick < 0.05:
        raise BuildError(f"{_step_who(o)}: there is no part at that place on the {o['face']} side to drill into. Move it onto "
                         "the part.", o["id"])
    return thick


def _hole(body: Any, o: dict[str, Any]) -> tuple[Any, Any]:
    """-> (the part with the hole, the cutter, which is what "copies" repeat)."""
    face = _target_face(body, o["face"], _step_who(o), o["id"])
    bb = body.bounding_box()
    plane, reach = _frame(face, o["face"]), bb.diagonal + 2.0
    plan = _hole_plan(o, plane, reach, _thickness(o, lambda s: _overlap(body, s), plane, reach))
    _check_hole(plan, lambda s: _overlap(body, s), o)
    out = body - plan.cutter
    if not out.is_valid or out.volume >= body.volume - 1e-6:
        raise BuildError(f"{_step_who(o)} did not cut the part cleanly. Try moving it.", o["id"])
    return out, plan.cutter


# ------------------------------------------------------------------------------------------------ copies, mirror, hollow
def _copies(placed: Any, o: dict[str, Any]) -> list[Any]:
    """The extra copies of a placed shape (not the first, which already exists), in order."""
    n = o["copies"]
    if o["op"] == "repeat_row":
        dx, dy, dz = o["step"]
        return [bd.Pos(dx * i, dy * i, dz * i) * placed for i in range(1, n)]
    cx, cy = o["centre_x"], o["centre_y"]
    c = placed.bounding_box().center()
    if math.hypot(c.X - cx, c.Y - cy) < schema.MIN_STEP_MM:
        raise BuildError(f"{_step_who(o)}: the shape being copied sits on the middle of the circle, so every copy would land "
                         "on top of it. Move the shape away from the middle, or move the middle.", o["id"])
    return [bd.Pos(cx, cy, 0) * bd.Rot(0, 0, 360.0 * i / n) * bd.Pos(-cx, -cy, 0) * placed for i in range(1, n)]


def _overlap(a: Any, b: Any) -> float:
    """Volume the two share. The kernel answers ``None``, not an empty shape, when they do not meet."""
    common = a & b
    return 0.0 if common is None else common.volume


def _repeat(body: Any, last: tuple[Any, bool] | None, o: dict[str, Any]) -> Any:
    """Copy the step before this one. -> the body with every copy added or cut, the same way the original was."""
    who = _step_who(o)
    if last is None:
        raise BuildError(f"{who}: there is no shape just before it to copy.", o["id"])
    placed, cut = last
    copies = _copies(placed, o)
    if cut:
        # A copy that misses the part cuts nothing, and the other holes look right, so one missing hole would go unseen.
        # Every copy is therefore tested on its own against the part as it stood.
        missed = [i + 2 for i, c in enumerate(copies) if _overlap(body, c) < 1e-6]
        if missed:
            shown = ", ".join(str(m) for m in missed[:5]) + (" and more" if len(missed) > 5 else "")
            raise BuildError(f"{who}: {'copies' if len(missed) > 1 else 'copy'} {shown} would not touch the part, so "
                             f"{'they' if len(missed) > 1 else 'it'} would cut nothing. "
                             "Use fewer copies, or move them so every one lands on the part.", o["id"])
        return body.cut(*copies)
    return body.fuse(*copies)


def _mirror(body: Any, o: dict[str, Any]) -> Any:
    who, d = _step_who(o), o["position"]
    origin, normal = {"left and right": ((d, 0, 0), (1, 0, 0)), "front and back": ((0, d, 0), (0, 1, 0)),
                      "top and bottom": ((0, 0, d), (0, 0, 1))}[o["across"]]
    mirrored = body.mirror(bd.Plane(origin=origin, z_dir=normal))
    out = body.fuse(mirrored)
    if out.volume < body.volume + 1e-6:
        raise BuildError(f"{who}: the part already looks the same on both sides of that line, so mirroring adds nothing. "
                         "Move the mirror, or leave this step out.", o["id"])
    return out


def _hollow(body: Any, o: dict[str, Any]) -> Any:
    who, side = _step_who(o), o["open_side"]
    opening = _target_face(body, side, who, o["id"])
    try:
        out = bd.offset(body, amount=-o["wall"], openings=[opening])
    except Exception:
        out = None
    if out is None or not out.is_valid or not 0 < out.volume < body.volume - 1e-6 or not out.solids():
        raise BuildError(f"{who}: a wall of {o['wall']:g} mm will not fit inside this part, or its shape cannot be "
                         "hollowed that way. Try a thinner wall or a different open side.", o["id"])
    return out


# ------------------------------------------------------------------------------------------------ the build
@dataclass
class Built:
    shape: Any
    log: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)      # things the customer should be told about the build (a mesh's colours dropped)


def build(part: Part, assets: Callable[[str], bytes] | None = None, heads: list[dict[str, Any]] | None = None) -> Built:
    """Build every step in order. Raises ``BuildError`` (one sentence naming the step); never returns a part that
    failed a step. ``heads`` is the chosen printer's loaded reels (``Printer.materials``), used only by a logo to pick
    which head prints which colour."""
    if part.ops and part.ops[0]["op"] == "logo":
        return _build_logo(part, assets, heads)
    if part.ops and part.ops[0]["op"] == "mesh":
        return _build_on_mesh(part, assets)
    body: Any = None
    log: list[dict[str, Any]] = []
    last: tuple[Any, bool] | None = None          # the shape the previous step made, and whether it cut: what "copies" repeat
    for o in part.ops:
        who, k = _step_who(o), o["op"]
        prev, last = last, None
        try:
            if k in ("fillet", "chamfer"):
                body = _round_edges(body, o)
            elif k in ("emboss_text", "emboss_image"):
                body = _emboss(body, o, assets)
            elif k in ("repeat_row", "repeat_circle"):
                body = _repeat(body, prev, o)
            elif k == "mirror":
                body = _mirror(body, o)
            elif k == "hollow":
                body = _hollow(body, o)
            elif k == "hole":
                body, cutter = _hole(body, o)
                last = (cutter, True)
            else:
                s = _make_shape(o)
                last = (s, o.get("mode") == "cut")
                if o.get("mode") == "cut":
                    before = body.volume
                    body = body - s
                    if body.volume >= before - 1e-6:
                        raise BuildError(f"{who} does not touch the part, so it cuts nothing. Check its position.", o["id"])
                else:
                    body = s if body is None else body + s
        except BuildError:
            raise
        except Exception as e:
            raise BuildError(f"{who} could not be built ({type(e).__name__}). Try different sizes or positions.",
                             o["id"]) from None
        _check_valid(body, who)
        log.append({"step": o["id"], "volume_mm3": round(body.volume, 3)})
    return Built(body, log)


# ------------------------------------------------------------------------------------------------ measuring
def _welded_mesh(shape: Any, tol: float = MESH_TOL, angle: float = MESH_ANGLE) -> tuple[Any, Any]:
    """The triangle mesh the slicer will be given, with the kernel's duplicate vertices (it repeats them along face
    seams) welded by position. -> (vertices (N,3) float, triangles (M,3) int), degenerate triangles removed."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    verts, tris = shape.tessellate(tol, angle)
    raw = np.array([(v.X, v.Y, v.Z) for v in verts]).reshape(-1, 3)
    # Weld by DISTANCE, not by rounding coordinates. Rounding to 4 places split two copies of one corner whose
    # coordinates straddled a rounding boundary (-29.18385...), which reported "6 open edges" on perfectly sound parts
    # for particular sizes only: the tessellation repeats a vertex per face and the copies differ by ~1e-12.
    pairs = cKDTree(raw).query_pairs(WELD_MM, output_type="ndarray")
    n = len(raw)
    _, label = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)), directed=False)
    pts = raw[np.unique(label, return_index=True)[1]]       # one point per cluster: its first member, labels in order
    t = np.array([[label[a], label[b], label[c]] for a, b, c in tris], dtype=np.int64).reshape(-1, 3)
    keep = (t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])
    return pts, t[keep]


def mesh_edges(shape: Any) -> dict[str, int]:
    """Watertightness of what the slicer will actually be given: every edge of the triangle mesh must be shared by
    exactly two triangles."""
    import numpy as np
    pts, t = _welded_mesh(shape)
    e = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
    uniq, counts = np.unique(e, axis=0, return_counts=True)
    out = {"triangles": int(len(t)), "open_edges": int((counts == 1).sum()),
           "overshared_edges": int((counts > 2).sum()), "degenerate_triangles": 0}
    if out["open_edges"]:
        # WHERE, so a person or a model told "it has open edges" can find them. The midpoints of the first few, in mm.
        bad = uniq[counts == 1][:5]
        out["open_edge_points"] = [[round(float(c), 1) for c in (pts[a] + pts[b]) / 2] for a, b in bad]
    return out


def thin_walls(shape: Any, min_wall: float) -> dict[str, Any]:
    """How thick is the material, measured the way it matters for printing: from a point on each surface, straight
    in along the surface's own direction until it comes out the other side.

    Done on the triangle mesh with plain arithmetic rather than by shrinking and regrowing the solid in the kernel:
    that shrink-and-regrow was tried first and gave a wrong answer on a part with one thin divider (it reported 65,000
    mm3 lost from a 69,000 mm3 part) and raised an error on another, and a thickness check that is sometimes wrong
    is worse than none.

    EVERY triangle is measured, from its centre. There is deliberately no sampling: an earlier version measured an even
    spread by area once a part passed 6,000 triangles, and on a tray with 55 letters of 3 mm lettering it used 232 samples,
    found a thin patch of 1.1 mm2 against a true 151.6 mm2, and passed a fragile part. Big triangles soak up an area-spread
    and the small ones that matter are the thin strokes. A part with more than MAX_SAMPLES triangles is therefore
    ``checked: False`` (unknown), never a pass from partial evidence.
    ``thin_area_mm2`` is the total area of the triangles whose thickness came out under ``min_wall``."""
    try:
        # a DEEP copy (a shallow one shares the mesh): the kernel keeps the finest mesh it has made on a shape and will not re-mesh it coarser, so measuring
        # the original would silently depend on whether an export had been done first (3x the triangles, found in review)
        pts, t = _welded_mesh(copy.deepcopy(shape), 0.05, 0.3)
    except Exception as e:
        return {"checked": False, "error": f"{type(e).__name__}: {e}"[:200]}
    return thin_walls_of(pts, t, min_wall)


def thin_walls_of(pts: Any, t: Any, min_wall: float) -> dict[str, Any]:
    """``thin_walls`` on a triangle mesh already in hand (welded, closed): what a design that starts from a mesh is measured with."""
    import numpy as np
    try:
        a, b, c = pts[t[:, 0]], pts[t[:, 1]], pts[t[:, 2]]
        nrm = np.cross(b - a, c - a)
        area = np.linalg.norm(nrm, axis=1) / 2
        ok = area > 1e-9
        a, b, c, nrm, area = a[ok], b[ok], c[ok], nrm[ok], area[ok]
        nrm /= (2 * area)[:, None]
        # the kernel's windings are not guaranteed outward; the signed volume says which way they all are
        signed = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)
        if signed < 0:
            nrm = -nrm
        cen = (a + b + c) / 3
        n = len(area)
        if n > MAX_SAMPLES:
            return {"checked": False, "error": f"the surface has {n} triangles, more than the {MAX_SAMPLES} I measure "
                                                "completely, and I will not report a thickness from part of it"}
        idx = np.arange(n)
        e1, e2 = b - a, c - a
        thick = np.full(n, THICK_CAP_MM)           # nothing nearer than the cap means "at least this thick"
        hit_face = np.full(n, -1, dtype=np.int64)  # the triangle each ray came out through, to tell a wall from a wedge
        plane_d = np.einsum("tk,tk->t", a, nrm)    # each triangle's plane: n . x = plane_d
        # HOW MANY RAYS AT ONCE, from the size of the mesh. A fixed 256 built several 256 x n tables plus arrays for every candidate
        # pair, which on a 23,000-triangle tray with lettering peaked at 1.5 GB -- over the 2,000 MB line at which a watcher on the
        # user's Mac stops any Python process, with the rest of the process on top. The answer is the same at any batch size; only
        # the memory and the speed change.
        step = max(8, min(256, MEASURE_BATCH_CELLS // max(n, 1)))
        for lo in range(0, n, step):
            s = idx[lo:lo + step]
            org = cen[s] - nrm[s] * ORIGIN_OFFSET
            d = -nrm[s]
            # First, cheaply and for every (sample, triangle) pair: where does the ray cross the triangle's PLANE?
            # Only pairs that cross within the cap go on to the exact in-triangle test, so the cost is dominated by a
            # matrix product rather than by n x n cross products.
            denom = d @ nrm.T
            with np.errstate(all="ignore"):
                t_plane = (plane_d[None, :] - org @ nrm.T) / denom
            cand = (np.abs(denom) > 1e-9) & (t_plane > MIN_HIT) & (t_plane < THICK_CAP_MM)
            si, ti = np.nonzero(cand)
            if len(si) == 0:
                continue
            # Moller-Trumbore on the candidate pairs only
            dd, oo = d[si], org[si]
            pv = np.cross(dd, e2[ti])
            det = np.einsum("pk,pk->p", e1[ti], pv)
            with np.errstate(all="ignore"):
                inv = 1.0 / det
                tv = oo - a[ti]
                u = np.einsum("pk,pk->p", tv, pv) * inv
                qv = np.cross(tv, e1[ti])
                v = np.einsum("pk,pk->p", dd, qv) * inv
                dist = np.einsum("pk,pk->p", e2[ti], qv) * inv
            good = (np.abs(det) > 1e-12) & (u >= 0) & (v >= 0) & (u + v <= 1) & (dist > MIN_HIT)
            if good.any():
                near = np.full(len(s), np.inf)
                np.minimum.at(near, si[good], dist[good])
                got = near < np.inf
                better = near + ORIGIN_OFFSET < thick[lo:lo + step]
                # which triangle was the nearest hit: the one whose distance equals the minimum for its sample
                nearest = good & (dist <= near[si] + 1e-9)
                who = np.full(len(s), -1, dtype=np.int64)
                who[si[nearest]] = ti[nearest]
                upd = got & better
                hit_face[lo:lo + step][upd] = who[upd]
                thick[lo:lo + step][got] = np.minimum(thick[lo:lo + step][got], near[got] + ORIGIN_OFFSET)
        thin = thick < min_wall - 0.005             # a wall of exactly min_wall must not read as thin
        # A WALL AND A WEDGE ARE DIFFERENT THINGS. Straight in from a face of a real wall, the ray comes out through a face
        # that looks back at it (the normals are nearly opposite). Straight in from the base of a cone, or the flank of a
        # screw thread, it comes out through a face at a slant: the material is a sharp edge or a fine ridge, thin only
        # because it tapers to a point. Such an edge prints (a solid cone does) and is merely delicate, so it is counted
        # apart and reported as a warning, never as a wall too thin to print. A genuine 0.2 mm wall is still all "wall".
        opposite = np.zeros(n, dtype=bool)
        has = hit_face >= 0
        opposite[has] = np.einsum("ij,ij->i", nrm[has], nrm[hit_face[has]]) < -WALL_FACING
        wall_thin = thin & (opposite | ~has)
        # Where a ridge is cut off flat (the ends of a threaded rod) the tooth tapers down to the cut face: its flank is a SLANTED
        # surface whose ray lands on the end plane a fraction of a millimetre away. That is a wedge, not a wall. A flat shelf is
        # different: a 0.2 mm flange at the bed is itself level, so it is NOT exempt however much solid sits beside it. Only
        # slanted triangles (normal more than ~6 degrees off vertical) that look at an end plane are forgiven.
        for z_end in (float(cen[:, 2].min()), float(cen[:, 2].max())):
            on_plane = (np.abs(cen[:, 2] - z_end) < 0.05) & (np.abs(nrm[:, 2]) > 0.99)
            toward_plane = np.zeros(n, dtype=bool)
            toward_plane[has] = on_plane[hit_face[has]]
            slanted = np.abs(nrm[:, 2]) < 0.995
            hit_slanted = np.zeros(n, dtype=bool)
            hit_slanted[has] = slanted[hit_face[has]]
            # the wedge from either side: a slanted flank looking at the end plane, or the end plane looking at a slanted flank
            wall_thin = wall_thin & ~((toward_plane & slanted) | (on_plane & hit_slanted))
        i_min = int(np.argmin(thick))
        wall_thick = np.where((opposite | ~has) & ~(thin & ~wall_thin), thick, THICK_CAP_MM)
        i_wall = int(np.argmin(wall_thick))
        edge_thin = thin & ~wall_thin
        edge_thick = np.where(~(opposite | ~has) | (thin & ~wall_thin), thick, THICK_CAP_MM)
        i_edge = int(np.argmin(edge_thick))
        return {"checked": True, "samples": int(len(idx)), "min_mm": round(float(thick[i_min]), 3),
                "at": [round(float(x), 1) for x in cen[i_min]], "min_wall_mm": min_wall,
                "thin_area_mm2": round(float(area[wall_thin].sum()), 2),
                "wall_min_mm": round(float(wall_thick[i_wall]), 3), "wall_at": [round(float(x), 1) for x in cen[i_wall]],
                "edge_area_mm2": round(float(area[edge_thin].sum()), 2),
                "edge_min_mm": round(float(edge_thick[i_edge]), 3)}
    except Exception as e:
        return {"checked": False, "error": f"{type(e).__name__}: {e}"[:200]}


def surfaces(shape: Any) -> dict[str, Any]:
    bb = shape.bounding_box()
    base = 0.0
    overhang: list[tuple[float, float]] = []
    for f in shape.faces():
        if f.geom_type != bd.GeomType.PLANE or f.normal_at().Z > -0.999:
            continue
        z = f.center().Z
        if abs(z - bb.min.Z) < 1e-4:
            base += f.area
        elif f.area >= 4.0:
            overhang.append((round(z - bb.min.Z, 1), round(f.area, 1)))
    overhang.sort(key=lambda t: (-t[1], t[0]))
    return {"base_area_mm2": round(base, 2), "overhangs": [{"height_mm": h, "area_mm2": a} for h, a in overhang[:5]],
            "overhang_area_mm2": round(sum(a for _, a in overhang), 1)}


def measure(shape: Any, min_wall: float) -> dict[str, Any]:
    """Every fact the printability checks need, as plain data (so they can be tested without the kernel)."""
    if isinstance(shape, MeshShape):
        return shape.measure(min_wall)
    if isinstance(shape, LogoShape):
        out = measure(shape.fused, min_wall)
        out["logo"] = shape.info
        return out
    bb = shape.bounding_box()
    out: dict[str, Any] = {
        "volume_mm3": round(shape.volume, 3), "area_mm2": round(shape.area, 3),
        "size_mm": [round(bb.size.X, 3), round(bb.size.Y, 3), round(bb.size.Z, 3)],
        "min_mm": [round(bb.min.X, 3), round(bb.min.Y, 3), round(bb.min.Z, 3)],
        "max_mm": [round(bb.max.X, 3), round(bb.max.Y, 3), round(bb.max.Z, 3)],
        "solids": len(shape.solids()), "valid": bool(shape.is_valid)}
    out["mesh"] = mesh_edges(shape)
    out["thin"] = thin_walls(shape, min_wall)
    out.update(surfaces(shape))
    return out


# ------------------------------------------------------------------------------------------------ exports
def _normalise_step(path: Path) -> None:
    """Two things in a STEP file depend on something other than the part: the wall-clock time in the header, and the
    id on each assembly-usage line, which is a counter that keeps climbing for as long as the process lives (so a
    long-running worker would give a different file for the same part every time). Both are replaced: the time by a
    fixed one, the ids by 1, 2, 3 in file order."""
    text = path.read_text(encoding="utf-8")
    new = re.sub(r"(FILE_NAME\('[^']*',')[^']*(')", lambda m: m.group(1) + FIXED_STEP_TIME + m.group(2), text, count=1)
    if new == text and FIXED_STEP_TIME not in text:
        raise BuildError("The STEP file did not have the header I expected, so I cannot make it repeatable.")
    n = itertools.count(1)
    new = re.sub(r"(NEXT_ASSEMBLY_USAGE_OCCURRENCE\(')\d+(')", lambda m: f"{m.group(1)}{next(n)}{m.group(2)}", new)
    path.write_text(new, encoding="utf-8")


def _write_3mf(shape: Any, path: Path) -> None:
    """A 3MF is a zip of three small files. Written here rather than by the kernel's mesher because that one stamps a
    fresh UUID and the current time into the file, so the same part never gave the same bytes twice."""
    _write_3mf_mesh(*_welded_mesh(shape), path)


def _write_3mf_mesh(pts: Any, tris: Any, path: Path) -> None:
    import zipfile
    verts = "".join(f'<vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in pts)
    faces = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in tris)
    model = ('<?xml version="1.0" encoding="UTF-8"?>'
             '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             '<metadata name="Application">PrinterPilot</metadata><resources><object id="1" type="model"><mesh>'
             f'<vertices>{verts}</vertices><triangles>{faces}</triangles></mesh></object></resources>'
             '<build><item objectid="1"/></build></model>')
    files = (("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
              'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
              'relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-'
              '3dmodel+xml"/></Types>'),
             ("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
              'package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.'
              'microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'),
             ("3D/3dmodel.model", model))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files:
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type, zi.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(zi, text)


def write_preview(shape: Any, path: Path, fineness: float = 0.003, max_bytes: int = 300_000) -> dict[str, Any]:
    """A light STL for looking at, not for printing: tolerance is a share of the part's own size, and the file is made
    coarser until it fits ``max_bytes``. Smooth surfaces look smooth because the app computes normals, so a modest mesh
    is enough. Never used for slicing or export: those use ``write_formats`` at print quality."""
    if isinstance(shape, MeshShape):
        return shape.write_preview(path, max_bytes)
    if isinstance(shape, LogoShape):
        shape = shape.fused
    bb = shape.bounding_box()
    diag = math.sqrt(bb.size.X ** 2 + bb.size.Y ** 2 + bb.size.Z ** 2)
    tol = max(fineness * diag, 0.02)
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(5):
        # a deep copy, because the kernel keeps the finest mesh it has made on a shape and will not re-mesh it coarser
        bd.export_stl(copy.deepcopy(shape), str(path), tolerance=tol, angular_tolerance=0.3)
        if path.stat().st_size <= max_bytes:
            break
        tol *= 2.5
    return {"bytes": path.stat().st_size, "triangles": (path.stat().st_size - 84) // 50,
            "size_mm": [round(bb.size.X, 2), round(bb.size.Y, 2), round(bb.size.Z, 2)],
            "volume_cm3": round(shape.volume / 1000, 3)}


def write_formats(shape: Any, targets: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Write any of step / stl / 3mf / glb to the given paths. -> {format: {path, bytes, sha256}}.
    A design that starts from a mesh has no STEP (a STEP holds exact surfaces, and a mesh has only triangles), so it is left
    out for one; ``MESH_FORMATS`` are what such a design does have."""
    if isinstance(shape, (MeshShape, LogoShape)):
        return shape.write_formats(targets)
    out: dict[str, dict[str, Any]] = {}
    for fmt, p in targets.items():
        path = Path(p)
        path.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "step":
            bd.export_step(shape, str(path))
            _normalise_step(path)
        elif fmt == "stl":
            bd.export_stl(shape, str(path), tolerance=MESH_TOL, angular_tolerance=MESH_ANGLE)
        elif fmt == "3mf":
            _write_3mf(shape, path)
        elif fmt == "glb":
            bd.export_gltf(shape, str(path), binary=True, linear_deflection=MESH_TOL, angular_deflection=MESH_ANGLE)
        else:
            raise BuildError(f"I cannot export to {fmt!r}.")
        if not path.is_file() or path.stat().st_size == 0:
            raise BuildError(f"The {fmt.upper()} file was not written.")
        data = path.read_bytes()
        out[fmt] = {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return out


# ------------------------------------------------------------------------------------------------ a design that starts from a mesh
# THE FIRST STEP IS A MODEL THE CUSTOMER ALREADY HAS (``mesh``: an STL or 3MF stored with the design). The kernel cannot hold a
# customer's mesh as a solid in useful time (``mesh_child.py``: 43 s to sew 78,000 triangles, no finished boolean in five
# minutes), so from that step on the part is a MESH and every later step is done to it with ``manifold3d``:
#   * a shape (box, cylinder, outline, tray, pot, divider, ready-made shape) is still drawn by the kernel, exactly as in any
#     design, then turned into triangles and joined to the mesh or cut from it: a hole is a cylinder with "cut";
#   * copies in a row or round a circle repeat that shape, and a mirror mirrors the whole mesh;
#   * lettering and pictures go on the named side of the mesh (``model_emboss.place``), the middle of that side shifted by
#     ``offset``, found by looking straight in at the model;
#   * ROUNDED EDGES, BEVELLED EDGES and HOLLOWING are refused (by ``schema.parse``, in words): they pick a model's edges or offset
#     its faces, and a mesh has no edges to pick, only many small flat triangles.
# There is no STEP of such a design (``MESH_FORMATS``), and a 3MF's colours are not kept: a design is one colour, which is said.
MESH_STEP_MAX_TRIANGLES = 600_000        # the most triangles a design may start from (measured: ~0.5 GB in the worker at this size)
MESH_FORMATS = ("stl", "3mf", "glb")
MESH_TAG = 1 << 40                       # face ids from here up are a tool's, never the model's own
_mesh_cache: dict[str, tuple[Any, Any, list[str], str]] = {}   # asset sha -> (vertices, triangles, notes, file name); the latest ONE only


def _who_mesh(o: dict[str, Any]) -> str:
    return _step_who(o)


def _load_mesh_asset(o: dict[str, Any], assets: Callable[[str], bytes] | None) -> tuple[Any, Any, list[str]]:
    """The model a ``mesh`` step names, as one closed triangle mesh in plate millimetres (every printing part joined), with what
    the customer should be told about it. Cached by content, so a live preview does not read and join the file every time."""
    import numpy as np
    from . import model_emboss as me
    from . import model_import as mi
    who = _step_who(o)
    hit = _mesh_cache.get(o["model"])
    if hit is not None:
        return hit[0], hit[1], list(hit[2])
    if assets is None:
        raise BuildError(f"{who}: the model it starts from is not available here.", o["id"])
    try:
        data = assets(o["model"])
    except KeyError:
        raise BuildError(f"{who}: the model it starts from is not stored with this design.", o["id"]) from None
    suffix = ".3mf" if data[:2] == b"PK" else ".stl"
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / f"model{suffix}"
        p.write_bytes(data)
        try:
            model = mi.load_model(p)
        except mi.ModelImportError as e:
            raise BuildError(f"{who}: {e.reason.replace('model' + suffix, o['name'])}", o["id"]) from None
    parts = [q for q in model.parts if q.role == "normal_part" and q.printable]
    if not parts:
        raise BuildError(f"{who}: {o['name']} has no part that prints.", o["id"])
    total = sum(q.mesh.n_triangles for q in parts)
    if total > MESH_STEP_MAX_TRIANGLES:
        raise BuildError(f"{who}: {o['name']} has {total:,} triangles, more than the {MESH_STEP_MAX_TRIANGLES:,} a design can "
                         "start from. Use a lower-detail copy of the model; most slicers have a Simplify option.", o["id"])
    notes: list[str] = []
    solids = []
    for q in parts:
        m = q.matrix("plate")
        R = np.array(m[:9], dtype=np.float64).reshape(3, 3)
        v = np.asarray(q.mesh.vertices, dtype=np.float64).reshape(-1, 3) @ R + np.array(m[9:12])
        t = np.asarray(q.mesh.triangles, dtype=np.int64).reshape(-1, 3)
        if np.linalg.det(R) < 0:
            t = t[:, [0, 2, 1]]
        try:
            solids.append(me.manifold_of(v, t))
        except me.EmbossRefused:
            raise BuildError(f"{who}: {q.name} in {o['name']} has gaps or pinched places in its surface, so its inside cannot be "
                             "told from its outside. Mend it, or use another copy of the model.", o["id"]) from None
    import manifold3d as m3d
    M = solids[0] if len(solids) == 1 else m3d.Manifold.batch_boolean(solids, m3d.OpType.Add)
    if len(parts) > 1:
        notes.append(f"{o['name']} has {len(parts)} parts; the design joins them into one.")
    painted = any(q.mesh.split_paint or any(q.mesh.paint) for q in parts)
    extruders = {q.extruder for q in parts if q.extruder is not None}
    if model.kind == "3mf" and (painted or len(extruders) > 1):
        notes.append(f"The colours of {o['name']} are not kept: a design is printed in one colour. To keep them, change the model "
                     "itself with the model tools instead.")
    left_out = [q.name for q in model.parts if q not in parts]
    if left_out:
        notes.append(f"{len(left_out)} part(s) of {o['name']} that do not print (modifiers, supports) were left out.")
    v, t, _ = me.arrays_of(M)
    _mesh_cache.clear()
    _mesh_cache[o["model"]] = (v, t, notes, o["name"])
    return v, t, list(notes)


def _placed_mesh(v: Any, t: Any, o: dict[str, Any]) -> Any:
    """The model scaled about its own bottom centre, turned about Z, and set with its bottom centre on ``at`` (the same rule
    as every other first step)."""
    import numpy as np
    from . import model_emboss as me
    lo, hi = v.min(axis=0), v.max(axis=0)
    base = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])
    p = (v - base) * float(o["scale"])
    r = math.radians(o["rotate_z"])
    c, s_ = math.cos(r), math.sin(r)
    p = p @ np.array([[c, s_, 0.0], [-s_, c, 0.0], [0.0, 0.0, 1.0]]) + np.array(o["at"], dtype=np.float64)
    return me.manifold_of(p, t)


def _tool_of(shape: Any, who: str, sid: str) -> Any:
    from . import model_emboss as me
    pts, tris = _welded_mesh(shape)
    try:
        return me.manifold_of(pts, tris, MESH_TAG)
    except me.EmbossRefused:
        raise BuildError(f"{who} could not be turned into a shape that joins the model. Try different sizes.", sid) from None


def _mesh_copies(placed: Any, o: dict[str, Any]) -> list[Any]:
    n = o["copies"]
    if o["op"] == "repeat_row":
        dx, dy, dz = o["step"]
        return [placed.translate([dx * i, dy * i, dz * i]) for i in range(1, n)]
    cx, cy = o["centre_x"], o["centre_y"]
    b = placed.bounding_box()
    if math.hypot((b[0] + b[3]) / 2 - cx, (b[1] + b[4]) / 2 - cy) < schema.MIN_STEP_MM:
        raise BuildError(f"{_step_who(o)}: the shape being copied sits on the middle of the circle, so every copy would land on top "
                         "of it. Move the shape away from the middle, or move the middle.", o["id"])
    return [placed.translate([-cx, -cy, 0]).rotate([0, 0, 360.0 * i / n]).translate([cx, cy, 0]) for i in range(1, n)]


def _mesh_emboss(M: Any, o: dict[str, Any], assets: Callable[[str], bytes] | None) -> Any:
    from . import model_emboss as me
    who, face = _step_who(o), o["face"]
    n = _FACE_AXIS[face]
    flat, depth = _flat_solid(o, assets)
    try:
        cs = me.sketch_section(flat)
    except me.EmbossRefused as e:
        raise BuildError(f"{who}: {e.reason}.", o["id"]) from None
    b = M.bounding_box()
    lo, hi = (b[0], b[1], b[2]), (b[3], b[4], b[5])
    mid = [(lo[k] + hi[k]) / 2 for k in range(3)]
    x, y, _ = me.frame(n, level_x=face == "top")
    through = [mid[k] + o["offset"][0] * x[k] + o["offset"][1] * y[k] for k in range(3)]
    reach = max(hi[k] - lo[k] for k in range(3)) + 10.0
    hit = me.surface_point(M, through, n, reach)
    if hit is None:
        raise BuildError(f"{who}: looking at the {face} of the model at that place there is no surface to put it on (it is over "
                         "a gap or off the edge). Shift it onto the model.", o["id"])
    try:
        return me.place(M, cs, hit[0], n, depth, o["mode"], level_x=face == "top", tool_tag=MESH_TAG).solid
    except me.EmbossRefused as e:
        raise BuildError(f"{who}: {e.reason}.", o["id"]) from None


def _mesh_hole(M: Any, o: dict[str, Any]) -> tuple[Any, Any]:
    """A screw hole in a design that starts from a mesh: the surface found the way lettering finds it (looking straight in at
    the named side, the middle of that side shifted by ``offset``), the hole drawn by the kernel there and cut with manifold3d."""
    from . import model_emboss as me
    who, face = _step_who(o), o["face"]
    n = _FACE_AXIS[face]
    b = M.bounding_box()
    lo, hi = (b[0], b[1], b[2]), (b[3], b[4], b[5])
    mid = [(lo[k] + hi[k]) / 2 for k in range(3)]
    x, _, _ = me.frame(n, level_x=face == "top")
    y = (n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0])
    through = [mid[k] + o["offset"][0] * x[k] + o["offset"][1] * y[k] for k in range(3)]
    reach = math.dist(lo, hi) + 10.0
    hit = me.surface_point(M, through, n, reach)
    if hit is None:
        raise BuildError(f"{who}: looking at the {face} of the model at that place there is no surface to drill into (it is over "
                         "a gap or off the edge). Shift it onto the model.", o["id"])
    o0, plane = {**o, "offset": [0.0, 0.0]}, bd.Plane(origin=tuple(hit[0]), x_dir=x, z_dir=n)
    overlap = lambda s: (M ^ _tool_of(s, who, o["id"])).volume()      # noqa: E731
    plan = _hole_plan(o0, plane, reach, _thickness(o0, overlap, plane, reach))
    _check_hole(plan, overlap, o)
    tool = _tool_of(plan.cutter, who, o["id"])
    out = M - tool
    if out.volume() >= M.volume() - 1e-6:
        raise BuildError(f"{who} does not touch the model, so it cuts nothing. Check its position.", o["id"])
    return out, tool


def _build_on_mesh(part: Part, assets: Callable[[str], bytes] | None) -> Built:
    """``build`` for a design whose first step is a ``mesh``. See the section comment."""
    first = part.ops[0]
    v, t, notes = _load_mesh_asset(first, assets)
    M = _placed_mesh(v, t, first)
    log: list[dict[str, Any]] = [{"step": first["id"], "volume_mm3": round(M.volume(), 3)}]
    last: tuple[Any, bool] | None = None
    for o in part.ops[1:]:
        who, k = _step_who(o), o["op"]
        prev, last = last, None
        try:
            if k in schema.NOT_ON_A_MESH:
                raise BuildError(f"{who}: {schema.NOT_ON_A_MESH_WORDS}", o["id"])
            if k in ("emboss_text", "emboss_image"):
                M = _mesh_emboss(M, o, assets)
            elif k in ("repeat_row", "repeat_circle"):
                if prev is None:
                    raise BuildError(f"{who}: there is no shape just before it to copy.", o["id"])
                tool, cut = prev
                copies = _mesh_copies(tool, o)
                if cut:
                    missed = [i + 2 for i, c in enumerate(copies) if (M ^ c).volume() < 1e-6]
                    if missed:
                        shown = ", ".join(str(m) for m in missed[:5]) + (" and more" if len(missed) > 5 else "")
                        raise BuildError(f"{who}: {'copies' if len(missed) > 1 else 'copy'} {shown} would not touch the model, so "
                                         f"{'they' if len(missed) > 1 else 'it'} would cut nothing. Use fewer copies, or move them "
                                         "so every one lands on the model.", o["id"])
                    for c in copies:
                        M = M - c
                else:
                    import manifold3d as m3d
                    M = m3d.Manifold.batch_boolean([M, *copies], m3d.OpType.Add)
            elif k == "hole":
                M, tool = _mesh_hole(M, o)
                last = (tool, True)
            elif k == "mirror":
                d = o["position"]
                nrm = {"left and right": (1, 0, 0), "front and back": (0, 1, 0), "top and bottom": (0, 0, 1)}[o["across"]]
                shift = [d * c for c in nrm]
                mirrored = M.translate([-c for c in shift]).mirror(list(nrm)).translate(shift)
                before = M.volume()
                M = M + mirrored
                if M.volume() < before + 1e-6:
                    raise BuildError(f"{who}: the model already looks the same on both sides of that line, so mirroring adds "
                                     "nothing. Move the mirror, or leave this step out.", o["id"])
            else:
                tool = _tool_of(_make_shape(o), who, o["id"])
                last = (tool, o.get("mode") == "cut")
                before = M.volume()
                if o.get("mode") == "cut":
                    M = M - tool
                    if M.volume() >= before - 1e-6:
                        raise BuildError(f"{who} does not touch the model, so it cuts nothing. Check its position.", o["id"])
                else:
                    M = M + tool
        except BuildError:
            raise
        except Exception as e:
            raise BuildError(f"{who} could not be built ({type(e).__name__}). Try different sizes or positions.", o["id"]) from None
        if M.is_empty() or M.volume() <= 0:
            raise BuildError(f"{who} would leave nothing of the model.", o["id"])
        log.append({"step": o["id"], "volume_mm3": round(M.volume(), 3)})
    if notes:
        log[0]["notes"] = notes
    return Built(MeshShape(M), log, notes)


class MeshShape:
    """A design that started from a mesh, as the measuring and writing code needs it."""

    def __init__(self, M: Any):
        self.M = M

    def arrays(self) -> tuple[Any, Any]:
        from . import model_emboss as me
        v, t, _ = me.arrays_of(self.M)
        return v, t

    def measure(self, min_wall: float) -> dict[str, Any]:
        import numpy as np
        b = self.M.bounding_box()
        lo, hi = [b[0], b[1], b[2]], [b[3], b[4], b[5]]
        pts, t = self.arrays()
        out: dict[str, Any] = {
            "volume_mm3": round(self.M.volume(), 3), "area_mm2": round(self.M.surface_area(), 3),
            "size_mm": [round(hi[k] - lo[k], 3) for k in range(3)], "min_mm": [round(x, 3) for x in lo],
            "max_mm": [round(x, 3) for x in hi], "solids": len(self.M.decompose()), "valid": True}
        e = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
        _, counts = np.unique(e, axis=0, return_counts=True)
        out["mesh"] = {"triangles": int(len(t)), "open_edges": int((counts == 1).sum()),
                       "overshared_edges": int((counts > 2).sum()), "degenerate_triangles": 0}
        out["thin"] = thin_walls_of(pts, t, min_wall)
        # the surfaces facing straight down: the one on the bed, and overhangs grouped by height
        a, bb, c = pts[t[:, 0]], pts[t[:, 1]], pts[t[:, 2]]
        nrm = np.cross(bb - a, c - a)
        area = np.linalg.norm(nrm, axis=1) / 2
        down = (area > 1e-12) & (nrm[:, 2] < -0.999 * np.maximum(np.linalg.norm(nrm, axis=1), 1e-30))
        z = (a[:, 2] + bb[:, 2] + c[:, 2]) / 3
        base = float(area[down & (np.abs(z - lo[2]) < 1e-4)].sum())
        levels: dict[float, float] = {}
        for zi, ai in zip(np.round(z[down & (np.abs(z - lo[2]) >= 1e-4)] - lo[2], 1), area[down & (np.abs(z - lo[2]) >= 1e-4)]):
            levels[float(zi)] = levels.get(float(zi), 0.0) + float(ai)
        over = sorted(((h, round(ar, 1)) for h, ar in levels.items() if ar >= 4.0), key=lambda q: (-q[1], q[0]))
        out.update({"base_area_mm2": round(base, 2), "overhangs": [{"height_mm": h, "area_mm2": ar} for h, ar in over[:5]],
                    "overhang_area_mm2": round(sum(ar for _, ar in over), 1)})
        return out

    def _write_stl(self, pts: Any, t: Any, path: Path) -> None:
        import struct
        import numpy as np
        a, b, c = pts[t[:, 0]], pts[t[:, 1]], pts[t[:, 2]]
        nrm = np.cross(b - a, c - a)
        ln = np.linalg.norm(nrm, axis=1)
        nrm = nrm / np.where(ln > 0, ln, 1.0)[:, None]
        rec = np.zeros(len(t), dtype=[("n", "<f4", 3), ("a", "<f4", 3), ("b", "<f4", 3), ("c", "<f4", 3), ("x", "<u2")])
        rec["n"], rec["a"], rec["b"], rec["c"] = nrm, a, b, c
        with open(path, "wb") as f:
            f.write(b"PrinterPilot design".ljust(80, b"\0") + struct.pack("<I", len(t)))
            f.write(rec.tobytes())

    def write_formats(self, targets: dict[str, str]) -> dict[str, dict[str, Any]]:
        pts, t = self.arrays()
        out: dict[str, dict[str, Any]] = {}
        for fmt, p in targets.items():
            path = Path(p)
            path.parent.mkdir(parents=True, exist_ok=True)
            if fmt == "step":
                continue                                    # a mesh has no exact surfaces to write as a STEP
            if fmt == "stl":
                self._write_stl(pts, t, path)
            elif fmt == "3mf":
                _write_3mf_mesh(pts, t, path)
            elif fmt == "glb":
                path.write_bytes(_glb(pts, t))
            else:
                raise BuildError(f"I cannot export to {fmt!r}.")
            if not path.is_file() or path.stat().st_size == 0:
                raise BuildError(f"The {fmt.upper()} file was not written.")
            data = path.read_bytes()
            out[fmt] = {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        return out

    def write_preview(self, path: Path, max_bytes: int = 300_000) -> dict[str, Any]:
        """A light STL for LOOKING at: the mesh's corners snapped together on a grid until it fits ``max_bytes``. Never printed."""
        import numpy as np
        pts, t = self.arrays()
        b = self.M.bounding_box()
        size = [b[3] - b[0], b[4] - b[1], b[5] - b[2]]
        budget = max(1, (max_bytes - 84) // 50)
        cell = max(size) / 400.0
        vv, tt = pts, t
        for _ in range(12):
            if len(tt) <= budget:
                break
            key = np.floor(pts / cell).astype(np.int64)
            _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
            inv = inv.reshape(-1)
            sums = np.zeros((len(first), 3))
            np.add.at(sums, inv, pts)
            vv = sums / np.bincount(inv, minlength=len(first))[:, None]
            tt = inv[t]
            tt = tt[(tt[:, 0] != tt[:, 1]) & (tt[:, 1] != tt[:, 2]) & (tt[:, 0] != tt[:, 2])]
            tt = tt[np.sort(np.unique(np.sort(tt, axis=1), axis=0, return_index=True)[1])]     # one of each, winding kept
            cell *= 1.6
        path.parent.mkdir(parents=True, exist_ok=True)
        self._write_stl(vv, tt, path)
        return {"bytes": path.stat().st_size, "triangles": int(len(tt)), "size_mm": [round(x, 2) for x in size],
                "volume_cm3": round(self.M.volume() / 1000, 3)}


def _glb(pts: Any, t: Any) -> bytes:
    """A binary glTF of one mesh (positions and triangles, no normals: a viewer works them out), written here so the same
    design gives the same bytes and nothing more than numpy is needed."""
    import json
    import struct
    import numpy as np
    pos = np.ascontiguousarray(pts, dtype="<f4")
    idx = np.ascontiguousarray(t, dtype="<u4").reshape(-1)
    bin_ = pos.tobytes() + idx.tobytes()
    bin_ += b"\0" * (-len(bin_) % 4)
    lo, hi = pos.min(axis=0).tolist(), pos.max(axis=0).tolist()
    doc = {"asset": {"version": "2.0", "generator": "PrinterPilot"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [{"mesh": 0}], "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
           "buffers": [{"byteLength": len(bin_)}],
           "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": pos.nbytes, "target": 34962},
                           {"buffer": 0, "byteOffset": pos.nbytes, "byteLength": idx.nbytes, "target": 34963}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3", "min": lo, "max": hi},
                         {"bufferView": 1, "componentType": 5125, "count": len(idx), "type": "SCALAR"}]}
    js = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode()
    js += b" " * (-len(js) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(bin_), 0x004E4942) + bin_
    return struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body


# ------------------------------------------------------------------------------------------------ a multicolour logo
# THE ``logo`` STEP (schema: always the only step). The picture becomes one PART PER COLOUR, all in one frame:
#   * colours are read from the SVG's fills and line strokes, or from a PNG reduced to at most ``max_colours`` flat colours, and
#     shades within ``merge`` (CIEDE2000) of each other are one colour (``logo.cluster``);
#   * what a later shape paints over is taken out of the earlier one, as the picture is drawn, so no two colours overlap;
#   * a patch narrower than 0.8 mm everywhere, or smaller than a 0.8 mm square, is dropped and counted (``logo.MIN_FEATURE_MM``);
#   * with a backing (``base`` > 0) the backing is the whole outline of the logo in ``base_colour``: under the other colours when
#     they stand up ("raised"), or round them with their tops flush when they are let in ("inlay"). Without one, every colour
#     is a part of its own ``height`` and they sit side by side.
# Parts are checked to share no volume before anything is written: a colour printed inside another is the defect this exists
# to prevent, so overlap is refused rather than written. Each part gets its head from ``logo.plan_heads``.
LOGO_DISJOINT_MM3 = 1e-3


class LogoShape:
    """A logo design as the measuring and writing code needs it: the parts, and all of them joined (for the checks)."""

    def __init__(self, parts: list[dict[str, Any]], info: dict[str, Any], loaded: dict[int, str] | None = None):
        self.parts = parts
        self.info = info
        self.loaded = loaded or {}              # extruder -> the reel colour on that head, for heads the logo does not use
        solids = [p["shape"] for p in parts]
        self.fused = solids[0].fuse(*solids[1:]).clean() if len(solids) > 1 else solids[0]
        self.compound = bd.Compound(children=solids)

    def write_formats(self, targets: dict[str, str]) -> dict[str, dict[str, Any]]:
        from . import logo as lg
        out: dict[str, dict[str, Any]] = {}
        plain = {f: p for f, p in targets.items() if f in ("stl",)}
        whole = {f: p for f, p in targets.items() if f in ("step", "glb")}
        out.update(write_formats(self.fused, plain))          # one STL: the outline a single-colour printer can still print
        out.update(write_formats(self.compound, whole))       # STEP and the coloured preview keep the parts apart
        if "3mf" in targets:
            path = Path(targets["3mf"])
            path.parent.mkdir(parents=True, exist_ok=True)
            meshes = []
            for p in self.parts:
                pts, tris = _welded_mesh(p["shape"])
                meshes.append(lg.MeshPart(p["name"], p["extruder"], pts.tolist(), tris.tolist()))
            lg.write_parts_3mf(meshes, path, self.info.get("name") or "Logo", colours=[p["hex"] for p in self.parts],
                               filaments=self.info.get("heads_known"), loaded=self.loaded)
            data = path.read_bytes()
            out["3mf"] = {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        unknown = set(targets) - {"stl", "step", "glb", "3mf"}
        if unknown:
            raise BuildError(f"I cannot export to {sorted(unknown)[0]!r}.")
        return out


def _svg_logo_items(data: bytes, who: str, sid: str) -> tuple[list[tuple[str, Any]], list[str]]:
    """(colour, face) in the order the SVG paints them, in the SVG's own units. A line becomes the band its stroke draws."""
    from ocpsvg import import_svg_document
    from OCP.TopoDS import TopoDS_Face, TopoDS_Wire
    from . import logo as lg

    def meta(el: Any, _parents: Any) -> tuple[Any, Any, float]:
        def rgba(c: Any) -> Any:
            if c is None or getattr(c, "value", None) is None:
                return None
            return (c.red, c.green, c.blue, c.alpha / 255)
        sw = getattr(el, "implicit_stroke_width", None) or getattr(el, "stroke_width", None) or 0.0
        return rgba(el.fill), rgba(el.stroke), float(sw)

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "logo.svg"
        p.write_bytes(data)
        try:
            doc = list(import_svg_document(str(p), metadata=meta))
        except Exception as e:
            raise BuildError(f"{who}: I could not read that SVG ({type(e).__name__}).", sid) from None
    notes: list[str] = []
    items: list[tuple[str, Any]] = []

    def colour(c: Any) -> str | None:
        if c is None or c[3] < 0.05:
            return None
        return lg.hex_of(lg.over_white(*c))

    def band(w: Any, width: float) -> Any:
        half = width / 2
        if w.is_closed:
            outer, inner = w.offset_2d(half, kind=bd.Kind.ARC), w.offset_2d(-half, kind=bd.Kind.ARC)
            f = bd.Face(outer)
            try:
                return f - bd.Face(inner)
            except Exception:
                return f
        return bd.Face(w.offset_2d(half, kind=bd.Kind.ARC, closed=False))

    for shape, (fill, stroke, width) in doc:
        if isinstance(shape, TopoDS_Face):
            f = bd.Face(shape)
            c = colour(fill)
            if c is not None and f.area > 0:
                items.append((c, f))
            sc = colour(stroke)
            if sc is not None and width > 0:
                for w in f.wires():
                    try:
                        items.append((sc, band(w, width)))
                    except Exception:
                        notes.append("One outline in the SVG could not be drawn as a band and was left out.")
        elif isinstance(shape, TopoDS_Wire):
            sc = colour(stroke)
            if sc is None or width <= 0:
                continue
            try:
                items.append((sc, band(bd.Wire(shape), width)))
            except Exception:
                notes.append("One line in the SVG could not be drawn as a band and was left out.")
        if len(items) > lg.MAX_SVG_SHAPES:
            raise BuildError(f"{who}: that SVG has more than {lg.MAX_SVG_SHAPES} shapes, which is a drawing rather than a logo. "
                             "Simplify it, or save it with fewer shapes.", sid)
    if not items:
        raise BuildError(f"{who}: that SVG has no filled shapes or lines with a colour, so there is nothing to print.", sid)
    return items, notes


def _loop_face(outer: list, holes: list, k: float, cx: float, cy: float) -> Any:
    def wire(loop: list) -> Any:
        return bd.Wire.make_polygon([((x - cx) * k, (cy - y) * k) for x, y in loop], close=True)
    f = bd.Face(wire(outer), [wire(h) for h in holes])
    return f if f.is_valid and f.area > 0 else None


def _png_logo_regions(data: bytes, o: dict[str, Any], who: str) -> tuple[list[str], list[Any], list[str]]:
    """-> (colours, one sketch per colour already in millimetres and centred, notes). The patches of a PNG never overlap."""
    from . import logo as lg
    try:
        lab = lg.label_png(data, o["merge"], o["max_colours"])
    except ValueError as e:
        raise BuildError(f"{who}: {e}.", o["id"]) from None
    except Exception:
        raise BuildError(f"{who}: that file is not a picture I can read (SVG or PNG).", o["id"]) from None
    rows = [y for y in range(lab.height) if any(v >= 0 for v in lab.labels[y])]
    cols = [x for x in range(lab.width) if any(lab.labels[y][x] >= 0 for y in rows)]
    x0, x1, y0, y1 = cols[0], cols[-1] + 1, rows[0], rows[-1] + 1
    k = o["width"] / (x1 - x0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    regions: list[Any] = []
    for i in range(len(lab.clustering.colours)):
        faces = []
        for r in lg.trace(lab.labels, i):
            f = _loop_face(lg.simplify(r.outer), [lg.simplify(h) for h in r.holes], k, cx, cy)
            if f is None:       # straightening crossed a line over itself: the exact staircase always makes a sound face
                f = _loop_face(r.outer, r.holes, k, cx, cy)
            if f is not None:
                faces.append(f)
        regions.append(_union(faces) if faces else None)
    # Straightened outlines of two neighbouring colours do not follow the same line exactly, so they can overlap by a sliver.
    # The smaller colour (a detail, later in the list) keeps the sliver, as it would if painted on top.
    covered = None
    for i in range(len(regions) - 1, -1, -1):
        r = regions[i]
        if r is None:
            continue
        if covered is not None:
            r = r - covered
            regions[i] = r if r is not None and r.area > 1e-9 else None
        covered = regions[i] if covered is None else (covered + regions[i] if regions[i] is not None else covered)
    return lab.clustering.colours, regions, list(lab.clustering.notes)


def _printable(face: Any) -> bool:
    """Wider than ``MIN_FEATURE_MM`` somewhere, and bigger than a square of it."""
    from . import logo as lg
    if face.area < lg.MIN_AREA_MM2:
        return False
    try:
        inner = bd.offset(face, -lg.MIN_FEATURE_MM / 2)
        return inner.area > 1e-6
    except Exception:            # the kernel cannot offset an empty result: decide from the shape's average width instead
        perim = sum(e.length for e in face.edges())
        return perim > 0 and 2 * face.area / perim >= lg.MIN_FEATURE_MM / 2


def _union(faces: list[Any]) -> Any:
    out = None
    for f in faces:
        out = f if out is None else out + f
    return out


def _build_logo(part: Part, assets: Callable[[str], bytes] | None, heads: list[dict[str, Any]] | None) -> Built:
    from . import logo as lg
    o = part.ops[0]
    who, sid = _step_who(o), o["id"]
    if assets is None:
        raise BuildError(f"{who}: no pictures are available to build from.", sid)
    try:
        data = assets(o["asset"])
    except KeyError:
        raise BuildError(f"{who}: the picture it names is not stored with this design.", sid) from None
    if len(data) > MAX_ASSET_BYTES:
        raise BuildError(f"{who}: that picture file is over {MAX_ASSET_BYTES // 1_000_000} MB.", sid)
    notes: list[str] = []
    is_svg = data.lstrip()[:5] in (b"<?xml", b"<svg ") or b"<svg" in data[:2048]
    if is_svg:
        items, more = _svg_logo_items(data, who, sid)
        notes += more
        cl = lg.cluster([(c, f.area) for c, f in items], o["merge"], o["max_colours"])
        notes += cl.notes
        colours = cl.colours
        bb = bd.Compound(children=[f for _, f in items]).bounding_box()
        k = o["width"] / max(bb.size.X, 1e-9)
        c = bb.center()
        placed = [(cl.index_of[col], bd.Pos(-c.X * k, -c.Y * k, 0) * f.scale(k)) for col, f in items]
        # As the picture is drawn: what is painted later covers what was painted before it.
        visible: list[list[Any]] = [[] for _ in colours]
        covered = None
        for idx, f in reversed(placed):
            v = f if covered is None else f - covered
            if v is not None and v.area > 1e-9:
                visible[idx].extend(v.faces())
            covered = f if covered is None else covered + f
        regions = [_union(fs) for fs in visible]
    else:
        colours, regions, more = _png_logo_regions(data, o, who)
        notes += more
    present = [i for i, r in enumerate(regions) if r is not None and r.area > 1e-9]
    if not present:
        raise BuildError(f"{who}: nothing in that picture has a colour to print.", sid)
    silhouette = _union([regions[i] for i in present])
    n = len(colours)
    base_on = o["base"] > 0
    b = o["base_colour"] - 1
    if base_on and b >= n:
        raise BuildError(f"{who}: the logo has {n} colour{'s' if n != 1 else ''}, so the backing colour must be a number from "
                         f"1 to {n}, not {o['base_colour']}.", sid)
    dropped, dropped_area = 0, 0.0
    kept: dict[int, list[Any]] = {}
    for i in present:
        if base_on and i == b:
            continue                                   # the backing colour is the whole outline, not its own patches
        good = []
        for f in regions[i].faces():
            if _printable(f):
                good.append(f)
            else:
                dropped += 1
                dropped_area += f.area
        if good:
            kept[i] = good
    if dropped:
        notes.append(f"{dropped} speck{'s' if dropped != 1 else ''} or hairline{'s' if dropped != 1 else ''} "
                     f"({dropped_area:.1f} mm² in all) {'were' if dropped != 1 else 'was'} left out: a 0.4 mm nozzle cannot "
                     f"print anything narrower than about {lg.MIN_FEATURE_MM:g} mm.")
    else:
        notes.append(f"The smallest thing a 0.4 mm nozzle can print is about {lg.MIN_FEATURE_MM:g} mm across; nothing in "
                     "this logo is smaller than that.")
    t, h = o["base"], o["height"]
    bodies: list[tuple[int, str, Any]] = []
    try:
        if base_on:
            top = t + h if o["mode"] == "inlay" else t
            backing = bd.extrude(silhouette, top)
            for i, fs in kept.items():
                body = bd.Pos(0, 0, t) * bd.extrude(_union(fs), h)
                if o["mode"] == "inlay":
                    backing = backing - body
                bodies.append((i, "colour", body))
            bodies.insert(0, (b, "backing", backing))
        else:
            for i, fs in kept.items():
                bodies.append((i, "colour", bd.extrude(_union(fs), h)))
    except BuildError:
        raise
    except Exception as e:
        raise BuildError(f"{who}: the colours could not be made into parts ({type(e).__name__}). Try a simpler picture.",
                         sid) from None
    bodies = [(i, role, s) for i, role, s in bodies if s is not None and s.volume > 1e-6]
    if not bodies:
        raise BuildError(f"{who}: every colour in that picture is smaller than a 0.4 mm nozzle can print.", sid)
    for x in range(len(bodies)):
        for y in range(x + 1, len(bodies)):
            shared = _overlap(bodies[x][2], bodies[y][2])
            if shared > LOGO_DISJOINT_MM3:
                raise BuildError(f"{who}: colours {bodies[x][0] + 1} and {bodies[y][0] + 1} came out overlapping by "
                                 f"{shared:.2f} mm³, so the logo was not made. Try a slightly different size.", sid)
    used = sorted({i for i, _, _ in bodies})
    try:
        explicit = lg.parse_heads_text(o["heads"], len(used))
    except ValueError as e:
        raise BuildError(f"{who}: {e}.", sid) from None
    mats = lg.heads_from_materials(heads or [])
    area_of = {i: (silhouette.area if base_on and i == b else regions[i].area) for i in used}
    rows = lg.plan_heads([colours[i] for i in used], mats, explicit, areas=[area_of[i] for i in used])
    ext = {i: r["extruder"] for i, r in zip(used, rows)}
    parts: list[dict[str, Any]] = []
    for i, role, s in sorted(bodies, key=lambda t3: used.index(t3[0])):
        n_colour = used.index(i) + 1
        name = f"{'Backing' if role == 'backing' else 'Colour'} {n_colour} ({colours[i]})"
        s.color = bd.Color(colours[i])
        s.label = name
        parts.append({"name": name, "colour": n_colour, "hex": colours[i], "role": role, "extruder": ext[i], "shape": s})
    for r, i in zip(rows, used):
        r["area_mm2"] = round(area_of[i], 1)
        r["role"] = "backing" if base_on and i == b else "colour"
    shared_heads = len({p["extruder"] for p in parts}) < len(parts)
    if shared_heads:
        notes.append("Some colours share a head, so they will print in the same filament.")
    info = {"name": part.name, "source": "svg" if is_svg else "png", "mode": o["mode"] if base_on else "side by side",
            "heads_known": max([m.tool + 1 for m in mats] or [0]) or None,
            "min_feature_mm": lg.MIN_FEATURE_MM, "dropped": {"count": dropped, "area_mm2": round(dropped_area, 2)},
            "colours": rows,
            "parts": [{"name": p["name"], "colour": p["colour"], "hex": p["hex"], "role": p["role"], "extruder": p["extruder"],
                       "volume_mm3": round(p["shape"].volume, 2)} for p in parts],
            "notes": notes}
    shape = LogoShape(parts, info, {m.tool + 1: m.colour_hex for m in mats if m.colour_hex})
    log = [{"step": sid, "volume_mm3": round(sum(p["shape"].volume for p in parts), 3), "parts": len(parts), "notes": notes}]
    return Built(shape, log, notes)
