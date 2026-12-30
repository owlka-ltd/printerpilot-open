"""Pictures for the made-up workshop: file thumbnails, 3MF plate pictures and camera stills. Drawn with Pillow, deterministic."""
from __future__ import annotations

import io
import math
import time
from typing import Any

from PIL import Image, ImageDraw


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")[:6]
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _shape(d: ImageDraw.ImageDraw, kind: str, w: int, h: int, colours: list[str]) -> None:
    cx, cy = w / 2, h / 2
    c0 = _hex(colours[0]) if colours else (90, 160, 90)
    c1 = _hex(colours[1]) if len(colours) > 1 else tuple(max(0, v - 60) for v in c0)
    s = min(w, h) / 300
    if kind == "dragon":
        d.polygon([(cx - 110 * s, cy + 60 * s), (cx - 40 * s, cy - 20 * s), (cx + 10 * s, cy - 90 * s),
                   (cx + 60 * s, cy - 40 * s), (cx + 120 * s, cy - 70 * s), (cx + 80 * s, cy + 10 * s),
                   (cx + 110 * s, cy + 70 * s), (cx, cy + 40 * s)], fill=c0, outline=(20, 20, 20))
        d.polygon([(cx - 40 * s, cy - 20 * s), (cx - 90 * s, cy - 110 * s), (cx + 10 * s, cy - 50 * s)], fill=c1)
        # The eye is drawn in a colour the model really has (its third, else its second): a yellow eye on a two-colour
        # dragon made a maker look for a third colour Make never listed (real-maker check).
        eye = _hex(colours[2]) if len(colours) > 2 else c1
        d.ellipse([cx + 60 * s, cy - 55 * s, cx + 72 * s, cy - 43 * s], fill=eye, outline=(20, 20, 20))
    elif kind == "newt":
        for i in range(9):
            x = cx - 110 * s + i * 26 * s
            y = cy + 25 * s * math.sin(i * 0.9)
            col = _hex(colours[i % len(colours)]) if colours else c0
            d.ellipse([x - 18 * s, y - 14 * s, x + 18 * s, y + 14 * s], fill=col, outline=(20, 20, 20))
        d.ellipse([cx + 108 * s, cy - 22 * s, cx + 150 * s, cy + 18 * s], fill=c0, outline=(20, 20, 20))
        for lx, ly in ((-60, -30), (-60, 30), (30, -30), (30, 30)):
            d.line([cx + lx * s, cy + ly * s * 0.3, cx + (lx - 15) * s, cy + ly * s * 1.6], fill=c1, width=int(6 * s) or 1)
    elif kind == "tree":
        for i, col in enumerate(colours or ["#2E7D32"]):
            top = cy - 110 * s + i * 50 * s
            d.polygon([(cx, top), (cx - (50 + 25 * i) * s, top + 70 * s), (cx + (50 + 25 * i) * s, top + 70 * s)],
                      fill=_hex(col), outline=(20, 20, 20))
        d.rectangle([cx - 12 * s, cy + 90 * s, cx + 12 * s, cy + 120 * s], fill=(110, 70, 40))
    elif kind == "boat":
        d.polygon([(cx - 110 * s, cy + 20 * s), (cx + 110 * s, cy + 20 * s), (cx + 70 * s, cy + 80 * s),
                   (cx - 80 * s, cy + 80 * s)], fill=c0, outline=(20, 20, 20))
        d.rectangle([cx - 40 * s, cy - 50 * s, cx + 30 * s, cy + 20 * s], fill=c0, outline=(20, 20, 20))
        d.rectangle([cx + 0 * s, cy - 90 * s, cx + 20 * s, cy - 50 * s], fill=c1)
    elif kind == "ornament":
        d.ellipse([cx - 100 * s, cy - 100 * s, cx + 100 * s, cy + 100 * s], fill=c0, outline=(20, 20, 20))
        for i, col in enumerate(colours[1:4]):
            r = (70 - 20 * i) * s
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=_hex(col))
        d.rectangle([cx - 10 * s, cy - 125 * s, cx + 10 * s, cy - 100 * s], fill=(200, 200, 200))
    elif kind == "slipper":
        d.polygon([(cx - 40 * s, cy - 110 * s), (cx + 30 * s, cy - 110 * s), (cx + 30 * s, cy + 30 * s),
                   (cx + 90 * s, cy + 60 * s), (cx + 60 * s, cy + 110 * s), (cx - 40 * s, cy + 80 * s)],
                  fill=c0, outline=(20, 20, 20))
        d.rectangle([cx - 50 * s, cy - 125 * s, cx + 40 * s, cy - 95 * s], fill=(245, 245, 245))
    elif kind == "egg":
        d.ellipse([cx - 80 * s, cy - 110 * s, cx + 80 * s, cy + 110 * s], fill=c0, outline=(20, 20, 20))
        for i in range(5):
            d.ellipse([cx - 60 * s + i * 25 * s, cy - 20 * s, cx - 40 * s + i * 25 * s, cy], fill=c1)
    else:   # cube
        d.polygon([(cx - 70 * s, cy - 30 * s), (cx, cy - 70 * s), (cx + 70 * s, cy - 30 * s), (cx, cy + 10 * s)], fill=c0)
        d.polygon([(cx - 70 * s, cy - 30 * s), (cx, cy + 10 * s), (cx, cy + 90 * s), (cx - 70 * s, cy + 50 * s)], fill=c1)
        d.polygon([(cx + 70 * s, cy - 30 * s), (cx, cy + 10 * s), (cx, cy + 90 * s), (cx + 70 * s, cy + 50 * s)],
                  fill=tuple(max(0, v - 30) for v in c1))


def thumbnail(kind: str, colours: list[str], size: int = 300, fmt: str = "PNG", plate: bool = True) -> bytes:
    """`plate=False`: the model alone on a transparent background (PNG only), for the camera stills."""
    img = Image.new("RGBA" if not plate else "RGB", (size, size), (238, 238, 240) if plate else (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if plate:
        d.rectangle([size * 0.08, size * 0.82, size * 0.92, size * 0.9], fill=(205, 205, 210))   # the plate
    _shape(d, kind, size, size, colours)
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def camera_still(spec: dict[str, Any], status: dict[str, Any]) -> bytes:
    """A 640x480 JPEG: the printer's model on a bed, the printer name, its state and the time (so a refresh is visible)."""
    w, h = 640, 480
    ps = status.get("print_stats") or {}
    state = ps.get("state") or "standby"
    img = Image.new("RGB", (w, h), (32, 34, 40))
    d = ImageDraw.Draw(img)
    d.rectangle([60, 360, 580, 400], fill=(70, 72, 80))                      # bed
    job = spec.get("job") or {}
    f = next((x for x in spec.get("files", []) if x["name"] == ps.get("filename")), None) or {}
    if state in ("printing", "paused") and f:
        prog = float((status.get("virtual_sdcard") or {}).get("progress") or 0.0)
        sub = Image.open(io.BytesIO(thumbnail(f.get("art", "cube"), f.get("colours", []), 260, plate=False)))
        cut = int(260 * (1 - max(0.05, prog)))          # only the part printed so far: the bottom `prog` of the model
        part = sub.crop((0, cut, 260, 260))
        img.paste(part, (190, 360 - (260 - cut)), part)
    d.rectangle([0, 0, w, 34], fill=(0, 0, 0))
    d.text((10, 10), f"{spec['name']}  |  {state.upper()}  |  {time.strftime('%H:%M:%S')}  (made-up workshop)",
           fill=(255, 255, 255))
    if job.get("pause") == "runout" and state == "paused":
        d.text((10, 44), "Filament run-out: reel empty", fill=(255, 190, 60))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()
