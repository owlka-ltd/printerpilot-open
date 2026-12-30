"""A picture for a 3MF or STL that carries none of its own.

WHY THIS EXISTS. A slicer writes a render into a 3MF it has sliced, and `thumbnails` reads it for free. But an STL has
no field for a picture at all, and a 3MF a slicer never touched (a downloaded project, a CAD export) has none either.
Those rows used to fall back to a generic icon, so a folder of models read as a column of identical cubes.

WHAT IT DRAWS. A shaded view of the mesh from the same front-left, 35-degrees-above angle as the G-code drawing
(`gcode_preview`), so a folder mixing both reads as one set. Painter's algorithm: triangles sorted far to near and
filled flat, lit from the camera's upper left. A 3MF's own per-part colours are used where it has them.

COST. Parsing is the cost, not drawing: `preview3mf.read_triangles` walks the XML in pure Python (about 4.5 s for a
million-triangle project, measured by that module). Drawing is capped at `MAX_DRAWN` triangles by taking an even
stride, so a dense scan costs about as much as a small part. Like the G-code drawing this is only ever run in a
SEPARATE low-priority process (see `PreviewService`), never inside the hub.

WHAT IT IS NOT. A preview, not the model: no textures, no smoothing, and thin features can vanish when a very dense
mesh is thinned. Nothing is drawn for a file with no triangles; the caller then says so rather than showing a blank.
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from . import hostos

BACKGROUND = (20, 22, 26)
SIZE = 512
SUPERSAMPLE = 3
# Past this many triangles an even stride is drawn instead of all of them. (Was 500,000 at 2x until then: a 2.3-million-triangle model
# kept every fifth triangle and its surface was speckled with gaps. The drawing runs in a separate low-priority process.)
MAX_DRAWN = 2_500_000
# Same figure the 3D viewer refuses beyond: a model this big is not a hobby part and not worth the memory.
MAX_BYTES = 400 * 1024 * 1024
# A part with no colour of its own is drawn in neutral material grey (the picture must look like the object; never a made-up
# colour). Orca's stock "#F2754E" is what it writes for a filament nobody coloured, so it is treated the same. One value, shared
# with the G-code drawing.
from .gcode_preview import NEUTRAL as DEFAULT_COLOUR      # noqa: E402 - beside the constant it replaced
_ORCA_DEFAULT = "F2754E"


class RenderError(Exception):
    """Carries a sentence the screen can show as is."""


def _triangles(path: Path, budget: int = MAX_DRAWN) -> list[Any]:
    from .preview3mf import PreviewError, read_for_preview, read_stl_triangles
    try:
        suffix = path.suffix.lower()
        if suffix == ".3mf":
            # A plate of copies is simplified per distinct mesh to ``budget`` (small parts kept) instead of being refused
            # for its placed count or thinned by an even stride that speckles a hanging loop away.
            return read_for_preview(path, budget)
        if suffix == ".stl":
            return read_stl_triangles(path)
    except PreviewError as e:
        raise RenderError(str(e)) from None
    raise RenderError(f"{path.name} is not a kind of file the hub can draw.")


def _hex_to_rgb(s: str | None) -> tuple[int, int, int]:
    if not s:
        return DEFAULT_COLOUR
    h = s.strip().lstrip("#")
    if h[:6].upper() == _ORCA_DEFAULT:
        return DEFAULT_COLOUR
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        return DEFAULT_COLOUR


def render(path: str | Path, out_png: str | Path, *, size: int = SIZE) -> dict[str, Any]:
    """Draw ``path`` into ``out_png``. Raises ``RenderError`` with a customer-readable sentence when it cannot."""
    p = Path(path)
    started = time.monotonic()
    try:
        total = p.stat().st_size
    except OSError as e:
        raise RenderError("The hub cannot read this file.") from e
    if total > MAX_BYTES:
        raise RenderError(f"This file is {total / 2**20:.0f} MB, which is too large for the hub to draw.")
    tris = _triangles(p)
    if not tris:
        raise RenderError("This file has no triangles in it, so there is nothing to draw.")
    n_all = len(tris)
    if n_all > MAX_DRAWN:
        tris = tris[:: math.ceil(n_all / MAX_DRAWN)]
    small = _shaded(tris, size, BACKGROUND).convert("RGB")
    _save_png(small, out_png)
    return {"triangles": n_all, "drawn": len(tris), "seconds": round(time.monotonic() - started, 1)}


def _arrays(tris: Any) -> tuple[Any, Any]:
    """(corners (n, 3, 3), colours (n, 3)) of a triangle list or a ``preview3mf._Soup``, the soup read in bulk."""
    import numpy as np
    if hasattr(tris, "xyz") and hasattr(tris, "col"):
        pts = np.frombuffer(tris.xyz, dtype=np.float64).reshape(-1, 3, 3)
        lut = np.array([_hex_to_rgb(c) for c in tris.palette] or [DEFAULT_COLOUR], dtype=np.float64)
        rgb = lut[np.frombuffer(tris.col, dtype=np.dtype(f"u{tris.col.itemsize}"))]
        return pts, rgb
    pts = np.array([[t[0], t[1], t[2]] for t in tris], dtype=np.float64)
    rgb = np.array([_hex_to_rgb(t[3]) for t in tris], dtype=np.float64)
    return pts, rgb


def _shaded(tris: Any, size: int, background: tuple[int, ...], *, fill: float = 0.88) -> Any:
    """The model drawn flat-shaded at ``size`` px from the shared front-left, 35-degrees-above camera, filling ``fill`` of
    the frame. ``background`` of four values (alpha 0) draws on transparency, as a slicer's own plate picture is."""
    import numpy as np
    from PIL import Image, ImageDraw

    pts, rgb = _arrays(tris)
    if not np.isfinite(pts).all():
        raise RenderError("This file has broken coordinates in it, so the hub cannot draw it.")

    az, el = math.radians(-35.0), math.radians(35.0)
    ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)
    right = np.array([ca, -sa, 0.0])
    up = np.array([sa * se, ca * se, ce])
    toward = np.array([-sa * ce, -ca * ce, se])                                   # points at the camera

    sx = pts @ right
    sy = -(pts @ up)
    depth = (pts @ toward).mean(axis=1)
    minx, maxx, miny, maxy = sx.min(), sx.max(), sy.min(), sy.max()
    big = size * SUPERSAMPLE
    margin = (1 - fill) / 2 * big
    scale = (big - 2 * margin) / max(maxx - minx, maxy - miny, 1e-6)
    offx = (big - (maxx - minx) * scale) / 2 - minx * scale
    offy = (big - (maxy - miny) * scale) / 2 - miny * scale

    # Flat shading. The normal's absolute cosine to the light, because a mesh with inconsistent winding must not
    # draw half its faces black.
    nrm = np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0])
    ln = np.linalg.norm(nrm, axis=1)
    ln[ln == 0] = 1.0
    nrm /= ln[:, None]
    light = toward * 0.8 + up * 0.5 + right * -0.3
    light /= np.linalg.norm(light)
    lit = 0.35 + 0.65 * np.abs(nrm @ light)

    mode = "RGBA" if len(background) == 4 else "RGB"
    img = Image.new(mode, (big, big), tuple(background))
    draw = ImageDraw.Draw(img)
    X = sx * scale + offx
    Y = sy * scale + offy
    shade = (rgb * lit[:, None]).clip(0, 255).astype(np.uint8)
    opaque = (255,) if mode == "RGBA" else ()
    for i in np.argsort(depth):                                                   # far first
        draw.polygon([(X[i, 0], Y[i, 0]), (X[i, 1], Y[i, 1]), (X[i, 2], Y[i, 2])],
                     fill=tuple(int(v) for v in shade[i]) + opaque)
    return img.resize((size, size), Image.LANCZOS)


def _save_png(img: Any, out_png: str | Path) -> None:
    out = Path(out_png)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".part")
    os.close(fd)
    try:
        img.save(tmp, "PNG", optimize=True)
        hostos.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            hostos.unlink(tmp)


# ---- ONE COPY, CLOSE UP -------------------------------------------------------------------------------------------------
# On the "This print" sheet of a plate of 12 slippers The slicer's own picture (``Metadata/plate_1.png``, 512 px) draws all 12
# copies from above; a 2.4 mm loop is a few pixels there. When every build item places the SAME object
# (``preview3mf.copies_of_one``), the detail picture is one copy drawn large, small parts kept (``preview3mf``'s per-mesh
# simplification), with the slicer's plate picture inset in the corner so the picture still says "a plate of these". Transparent
# like the slicer's picture it replaces, so it sits on the same card the same way. Only the LARGE picture changes: a list's icon
# stays the slicer's small one.
CLOSEUP_TRIANGLES = 600_000        # one copy, drawn from at most this many (a 512 px picture shows no more)
CLOSEUP_INSET = 0.36               # the plate picture's side, as a share of the picture's
CLOSEUP_COPY = 0.8                 # the copy's side when a plate picture is inset beside it


def render_closeup(path: str | Path, out_png: str | Path, *, size: int = SIZE) -> dict[str, Any]:
    """Draw ONE copy of a plate of copies into ``out_png``, the slicer's plate picture (if the file has one) inset bottom
    right. Raises ``RenderError`` with a customer-readable sentence."""
    from PIL import Image, ImageDraw
    from . import thumbnails
    from .preview3mf import PreviewError, read_scene

    p = Path(path)
    started = time.monotonic()
    try:
        if p.stat().st_size > MAX_BYTES:
            raise RenderError(f"This file is {p.stat().st_size / 2**20:.0f} MB, which is too large for the hub to draw.")
        scene = read_scene(p)
        one = scene.one_copy()
        tris, n_all, _b = scene.preview_soup(CLOSEUP_TRIANGLES, one)
    except PreviewError as e:
        raise RenderError(str(e)) from None
    except OSError as e:
        raise RenderError("The hub cannot read this file.") from e
    copies = len(scene.items)
    plate = thumbnails.extract(p, thumbnails.PREFER_LARGE)
    img = _shaded(tris, size, (0, 0, 0, 0), fill=0.94 if plate else 0.88)
    if plate:
        # The copy keeps the top-left 80% of the picture, the plate the bottom-right corner it leaves free.
        shrunk = img.resize((round(size * CLOSEUP_COPY), round(size * CLOSEUP_COPY)), Image.LANCZOS)
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        img.alpha_composite(shrunk, (0, 0))
        import io
        try:
            inset = Image.open(io.BytesIO(plate)).convert("RGBA")
        except Exception:                                      # noqa: BLE001 - a broken inset costs the inset only
            inset = None
        if inset is not None:
            side = round(size * CLOSEUP_INSET)
            inset.thumbnail((side - 8, side - 8), Image.LANCZOS)
            pad = round(size * 0.02)
            x0, y0 = size - side - pad, size - side - pad
            # A soft card behind the plate picture, so it reads as "the whole plate", separate from the copy above it.
            card = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            ImageDraw.Draw(card).rounded_rectangle((x0, y0, x0 + side, y0 + side), radius=round(side * 0.1),
                                                   fill=(255, 255, 255, 235), outline=(0, 0, 0, 40), width=2)
            img = Image.alpha_composite(img, card)
            img.alpha_composite(inset, (x0 + (side - inset.width) // 2, y0 + (side - inset.height) // 2))
    _save_png(img, out_png)
    return {"triangles": n_all, "drawn": len(tris), "copies": copies, "inset": bool(plate),
            "seconds": round(time.monotonic() - started, 1)}


# Fewest triangles one copy is thinned to when it is tiny on screen: below this a copy stops looking like itself.
MIN_PER_COPY = 800
# Most triangles of a model a plate copy is drawn from (the one-model drawing uses MAX_DRAWN). The drawing runs in a separate
# low-priority process with a five-minute budget, so a plate may afford more than a lone model: a copy is drawn from every
# triangle of a model up to this size, evenly thinned beyond it.
MAX_PLATE_TRIS = MAX_DRAWN
# A plate is drawn at this many times the final size before it is shrunk, so the edges of every copy are smooth.
PLATE_SUPERSAMPLE = 3
# Triangles drawn per pixel of a copy's own picture, at most. Fewer than about one per pixel leaves holes between the
# triangles an even stride keeps, which is the speckle a plate used to have.
TRIS_PER_PIXEL = 16


def render_plate(model_path: str | Path, instances: list[dict[str, Any]], out_png: str | Path, *,
                 size: int = SIZE) -> dict[str, Any]:
    """Draw ``model_path`` once at EVERY instance of a plate layout (``plate_layout``) into ``out_png``, fitted so all the
    copies fill the picture. Same camera and lighting as ``render``, so a plate picture and a one-model picture sit together.

    An instance is ``{"x", "y", "rotation_deg", "scale"}`` (extra keys are ignored): the mesh is moved so the centre of its XY
    bounding box is the origin and its lowest point is z = 0, scaled, turned anticlockwise about Z, then moved to (x, y).

    ONE SPRITE PER LOOK, NOT ONE SHARED TRIANGLE BUDGET (render quality is crucial). The first plate drawing shared ``MAX_DRAWN``
    triangles between all copies, so each copy of a 2.3-million-triangle macaroon kept every 40th triangle and the surface was speckled
    with gaps. Now each distinct (turn, scale) is drawn ONCE as its own picture, with the triangle budget the one-model drawing gives a
    whole model (cut only when a copy is so small on screen that the extra triangles would be invisible), and that picture is placed at
    every copy's spot, far copies first. Separate objects on a plate do not pass through one another, so ordering whole copies by
    distance is exact for them. Skipped copies are NOT drawn differently: a tile's picture does not change while a print runs
    (print_picture.py); the apps mark them from the layout's ``skipped``. Raises ``RenderError`` with a customer-readable sentence."""
    import numpy as np
    from PIL import Image, ImageDraw

    p = Path(model_path)
    started = time.monotonic()
    if not instances:
        raise RenderError("There are no copies to draw.")
    try:
        total = p.stat().st_size
    except OSError as e:
        raise RenderError("The hub cannot read this file.") from e
    if total > MAX_BYTES:
        raise RenderError(f"This file is {total / 2**20:.0f} MB, which is too large for the hub to draw.")
    tris = _triangles(p, MAX_PLATE_TRIS)
    if not tris:
        raise RenderError("This file has no triangles in it, so there is nothing to draw.")
    n_all = len(tris)
    lo, hi = tris.bounds() if hasattr(tris, "bounds") else (None, None)
    if n_all > MAX_PLATE_TRIS:
        tris = tris[:: math.ceil(n_all / MAX_PLATE_TRIS)]
    base = np.array([[t[0], t[1], t[2]] for t in tris], dtype=np.float64)
    rgb1 = np.array([_hex_to_rgb(t[3]) for t in tris], dtype=np.float64)
    if not np.isfinite(base).all():
        raise RenderError("This file has broken coordinates in it, so the hub cannot draw it.")
    if lo is None:
        lo, hi = base.reshape(-1, 3).min(axis=0), base.reshape(-1, 3).max(axis=0)
    origin = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]], dtype=np.float64)

    az, el = math.radians(-35.0), math.radians(35.0)
    ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)
    right = np.array([ca, -sa, 0.0])
    up = np.array([sa * se, ca * se, ce])
    toward = np.array([-sa * ce, -ca * ce, se])
    light = toward * 0.8 + up * 0.5 + right * -0.3
    light /= np.linalg.norm(light)

    def turned(rot: float, scl: float) -> Any:
        a_ = math.radians(rot)
        c, s_ = math.cos(a_), math.sin(a_)
        q = (base - origin) * scl
        x, y = q[..., 0].copy(), q[..., 1].copy()
        q[..., 0], q[..., 1] = x * c - y * s_, x * s_ + y * c
        return q

    def look(inst: dict[str, Any]) -> tuple[float, float]:
        return round(float(inst.get("rotation_deg") or 0), 1), round(float(inst.get("scale") or 1.0), 4)

    # Each distinct look: its points, and where its picture's corners fall on the screen relative to where it stands.
    looks: dict[tuple[float, float], Any] = {}
    ext: dict[tuple[float, float], tuple[float, float, float, float]] = {}
    for inst in instances:
        k = look(inst)
        if k not in looks:
            q = turned(*k)
            looks[k] = q
            sxk, syk = q @ right, -(q @ up)
            ext[k] = (float(sxk.min()), float(sxk.max()), float(syk.min()), float(syk.max()))
    anchors = [(float(i["x"]) * right[0] + float(i["y"]) * right[1], -(float(i["x"]) * up[0] + float(i["y"]) * up[1]))
               for i in instances]
    minx = min(ax + ext[look(i)][0] for ax, i in zip((a_[0] for a_ in anchors), instances))
    maxx = max(ax + ext[look(i)][1] for ax, i in zip((a_[0] for a_ in anchors), instances))
    miny = min(ay + ext[look(i)][2] for ay, i in zip((a_[1] for a_ in anchors), instances))
    maxy = max(ay + ext[look(i)][3] for ay, i in zip((a_[1] for a_ in anchors), instances))
    big = size * PLATE_SUPERSAMPLE
    margin = 0.06 * big
    scale = (big - 2 * margin) / max(maxx - minx, maxy - miny, 1e-6)
    offx = (big - (maxx - minx) * scale) / 2 - minx * scale
    offy = (big - (maxy - miny) * scale) / 2 - miny * scale

    sprites: dict[tuple[float, float], tuple[Any, int, int, int]] = {}
    for k, q in looks.items():
        x0, x1, y0, y1 = ext[k]
        w, h = max(2, math.ceil((x1 - x0) * scale) + 2), max(2, math.ceil((y1 - y0) * scale) + 2)
        keep = np.arange(len(q))
        budget = max(MIN_PER_COPY, int(w * h * TRIS_PER_PIXEL))
        if len(q) > budget:
            keep = keep[:: math.ceil(len(q) / budget)]
        pts = q[keep]
        nrm = np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0])
        ln = np.linalg.norm(nrm, axis=1)
        ln[ln == 0] = 1.0
        nrm /= ln[:, None]
        lit = 0.35 + 0.65 * np.abs(nrm @ light)
        shade = (rgb1[keep] * lit[:, None]).clip(0, 255).astype(np.uint8)
        X = (pts @ right - x0) * scale + 1
        Y = (-(pts @ up) - y0) * scale + 1
        depth = (pts @ toward).mean(axis=1)
        sprite = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(sprite)
        for i in np.argsort(depth):
            draw.polygon([(X[i, 0], Y[i, 0]), (X[i, 1], Y[i, 1]), (X[i, 2], Y[i, 2])],
                         fill=(int(shade[i, 0]), int(shade[i, 1]), int(shade[i, 2]), 255))
        sprites[k] = (sprite, len(pts), w, h)

    img = Image.new("RGB", (big, big), BACKGROUND)
    # far copies first: a bigger distance along the camera's axis is further away
    order = sorted(range(len(instances)),
                   key=lambda i: float(instances[i]["x"]) * toward[0] + float(instances[i]["y"]) * toward[1])
    drawn = 0
    for i in order:
        k = look(instances[i])
        sprite, n, _w, _h = sprites[k]
        ax, ay = anchors[i]
        img.paste(sprite, (round((ax + ext[k][0]) * scale + offx - 1), round((ay + ext[k][2]) * scale + offy - 1)), sprite)
        drawn += n
    small = img.resize((size, size), Image.LANCZOS)

    out = Path(out_png)
    fd, tmp = tempfile.mkstemp(dir=out.parent, prefix=out.name + ".", suffix=".part")
    os.close(fd)
    try:
        small.save(tmp, "PNG", optimize=True)
        hostos.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            hostos.unlink(tmp)
    return {"triangles": n_all, "drawn": drawn, "copies": len(instances), "looks": len(sprites),
            "seconds": round(time.monotonic() - started, 1)}


def _main(argv: list[str]) -> int:
    """``python -m printerpilot_hub.model_preview IN OUT [BUDGET]``. Same contract as ``gcode_preview._main``: the
    reason is the last line of stdout when it cannot draw. BUDGET is accepted and ignored (the parent enforces it)."""
    import json
    if len(argv) < 3 or (argv[1] == "--plate" and len(argv) < 5) or (argv[1] == "--closeup" and len(argv) < 4):
        print("usage: model_preview IN OUT [BUDGET_S] | --plate LAYOUT.json MODEL OUT | --closeup MODEL OUT")
        return 2
    hostos.lower_own_priority(15)
    try:
        if argv[1] == "--plate":                    # `--plate LAYOUT.json MODEL OUT`: the same contract, many copies
            layout = json.loads(Path(argv[2]).read_text())
            report = render_plate(argv[3], layout["instances"], argv[4])
        elif argv[1] == "--closeup":                # `--closeup MODEL OUT`: one copy of a plate of copies, close up
            report = render_closeup(argv[2], argv[3])
        else:
            report = render(argv[1], argv[2])
    except RenderError as e:
        print(str(e))
        return 1
    except Exception as e:                                     # noqa: BLE001 - a crash must still give a sentence
        print("The hub could not draw this file.")
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
