"""The picture inside a model file.

A slicer has already rendered the thing the customer made, and it put that render INSIDE the file. So nothing here
renders geometry: it reads a picture a slicer wrote, which is why a list of 24 files costs milliseconds and not a
3D engine.

WHERE THE PICTURE IS. A 3MF is a zip. Measured against the user's own 24 files: 20 carried ``Metadata/plate_1.png`` and the
smaller ``Metadata/plate_1_small.png``, 12 also carried Orca's larger ``Auxiliaries/.thumbnails/thumbnail_3mf.png``, 2
carried an image under neither of those names (hence the fallback passes below), and 2 carried no image at all. Sliced
G-code carries the same picture as base64 inside ``; thumbnail begin``/``end`` comment blocks. An STL carries nothing at
all -- there is no field for it in the format -- so a caller must have something to draw when the answer is ``None``, and
that is not a failure.

SMALL BY DEFAULT, AND THAT IS A BANDWIDTH DECISION. Across the user's folder the small pictures total 211 KiB against 1,110
KiB for the full ones -- 5.3x -- and this list is fetched over the relay from his phone. ``PREFER_SMALL`` picks the small
variant for a list; a detail screen asks for ``PREFER_LARGE``.

THREAT MODEL: ordinary mistakes and ordinary files, not a hostile archive. A zip that lies about its contents, a
truncated file, a PNG that is not a PNG -- each returns ``None`` rather than raising, because a broken thumbnail
must cost an icon and never the screen it was on. Two limits keep an ordinary accident from becoming a problem: a
member larger than ``MAX_BYTES`` is skipped (a zip bomb is not the worry; a 527 KB render in a list of 24 is), and
only the first ``GCODE_SCAN_BYTES`` of a G-code file are read, because the thumbnail is always in its header and a
sliced file can be a gigabyte.
"""
from __future__ import annotations

import base64
import binascii
import functools
import io
import re
import zipfile
from pathlib import Path
from typing import Any

# A thumbnail is an icon, not an asset: anything bigger than this is the wrong member to have picked. Orca's
# `thumbnail_middle.png` reaches 527 KB in this folder, which is exactly the member a list must not pick.
MAX_BYTES = 2 * 1024 * 1024
# A slicer writes its thumbnails in the header. Orca and Bambu are inside the first few hundred KB; this is
# generous and still bounded, so a 1 GB sliced file costs one short read.
GCODE_SCAN_BYTES = 1 << 20

PREFER_SMALL = "small"
PREFER_LARGE = "large"

# 3MF members, best first. `plate_1` is the slicer's render of the plate: it is what the customer recognises, and it was
# present in 20 of the user's 24 files. The `_small` variants lead for a list. `thumbnail.png` and `.thumbnail/` cover
# generic 3MF writers that are not Orca or Bambu.
_SMALL_FIRST = (
    "metadata/plate_1_small.png",
    "metadata/plate_1.png",
    "auxiliaries/.thumbnails/thumbnail_small.png",
    "metadata/thumbnail_small.png",
    "metadata/thumbnail.png",
    "thumbnail.png",
)
_LARGE_FIRST = (
    "metadata/plate_1.png",
    "auxiliaries/.thumbnails/thumbnail_3mf.png",
    "metadata/plate_1_small.png",
    "auxiliaries/.thumbnails/thumbnail_small.png",
    "metadata/thumbnail.png",
    "thumbnail.png",
)
# A PROJECT OF SEVERAL PLATES: the picture of the whole project first, then plate 1. a MakerWorld nutcracker of 10 plates: its picture
# everywhere was plate 1, which is eight grey dowel pegs. Plate 1 of a multi-plate project is whatever the designer happened to put first
# (pegs, connectors, a support insert), never "the model". The project picture is the model: Bambu Studio and MakerWorld write it as
# ``Auxiliaries/.thumbnails/thumbnail_*`` (the designer's cover, in colour). A file of several plates WITHOUT one falls back to plate 1, as
# before.
_PROJECT_SMALL_FIRST = (
    "auxiliaries/.thumbnails/thumbnail_small.png",
    "auxiliaries/.thumbnails/thumbnail_3mf.png",
)
_PROJECT_LARGE_FIRST = (
    "auxiliaries/.thumbnails/thumbnail_3mf.png",
    "auxiliaries/.thumbnails/thumbnail_small.png",
)
_PLATE_NUMBER_RE = re.compile(r"^metadata/plate_(\d+)\.png$")

# Anything plate-shaped, for a file whose plate is not numbered 1 (a multi-plate project where plate 1 was
# deleted). Ordered by name so the answer is stable rather than whatever the zip happens to list first.
_PLATE_RE = re.compile(r"^metadata/plate_\d+(_small)?\.png$")
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")

_THUMB_BEGIN = re.compile(rb";\s*thumbnail(?:_[A-Za-z]+)?\s+begin\s+(\d+)[xX](\d+)\s+(\d+)")
_THUMB_END = re.compile(rb";\s*thumbnail(?:_[A-Za-z]+)?\s+end")

# `.stl` is here although an STL embeds no picture: the hub DRAWS one (`model_preview`), so the phone should ask.
MODEL_SUFFIXES = (".3mf", ".stl", ".gcode", ".gco", ".gc")


def content_type(data: bytes) -> str:
    """The picture's type, from its own first bytes rather than from a file name inside a zip."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"                    # MakerWorld and Printables covers (Find the original)
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "application/octet-stream"


def _looks_like_an_image(data: bytes) -> bool:
    return content_type(data) != "application/octet-stream"


# ---------------------------------------------------------------------------------------------------- plates with a sprite
# A multi-part single-plate project is sliced as one big plate with its parts scattered across it, so the slicer's picture of it is a
# few tiny sprites in a sea of empty plate. Cropped to what is actually drawn, the same picture is a recognisable gecko. Conservative
# on purpose: a picture that already fills the frame, or has nothing drawn, or whose background cannot be told, is returned UNCHANGED
# (the very same bytes).
SPRITE_MAX_SHARE = 0.45        # crop only when the drawn part's bounding box covers less than this share of the picture
SPRITE_MARGIN = 0.08           # of the content's longer side, on every side
SPRITE_MIN_SIDE_PX = 4         # a speck smaller than this is not a model
SPRITE_ALPHA_MIN = 16          # an alpha above this is drawn
SPRITE_COLOUR_DELTA = 24       # a channel this far from the background colour is drawn
SPRITE_MIN_GAIN = 0.9          # a crop barely smaller than the picture is not worth re-encoding


@functools.lru_cache(maxsize=64)
def crop_to_content(data: bytes) -> bytes:
    """The picture with the empty plate around its drawn part cropped away, or ``data`` itself when it should not change.

    The drawn part is found from the alpha channel when the picture has transparency, else as whatever differs from the
    background colour (the four corners must agree on one). When its bounding box covers under ``SPRITE_MAX_SHARE`` of the
    picture, the picture is cropped to that box plus ``SPRITE_MARGIN``, made square, and scaled back up to the original's
    larger side (LANCZOS). Never raises: a picture Pillow cannot read comes back as it was."""
    try:
        from PIL import Image
        import numpy as np
        im = Image.open(io.BytesIO(data))
        fmt = im.format
        if fmt not in ("PNG", "JPEG"):
            return data
        im.load()
        w, h = im.size
        if w < 16 or h < 16:
            return data
        rgba = np.asarray(im.convert("RGBA"))
        alpha = rgba[..., 3]
        if alpha.min() < 255 and (alpha < SPRITE_ALPHA_MIN).any():
            drawn = alpha >= SPRITE_ALPHA_MIN
        else:
            rgb = rgba[..., :3].astype(int)
            corners = [rgb[0, 0], rgb[0, -1], rgb[-1, 0], rgb[-1, -1]]
            if any(int(abs(c - corners[0]).max()) > SPRITE_COLOUR_DELTA for c in corners[1:]):
                return data                                  # no one background colour: not a plate on a plain ground
            drawn = np.abs(rgb - corners[0]).max(axis=2) > SPRITE_COLOUR_DELTA
        ys, xs = np.where(drawn)
        if not len(xs):
            return data                                      # nothing drawn at all
        x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
        bw, bh = x1 - x0, y1 - y0
        if min(bw, bh) < SPRITE_MIN_SIDE_PX or (bw * bh) / (w * h) >= SPRITE_MAX_SHARE:
            return data
        side = min(max(bw, bh) * (1 + 2 * SPRITE_MARGIN), w, h)
        if side >= SPRITE_MIN_GAIN * min(w, h):
            return data
        side = int(round(side))
        left = min(max(int(round((x0 + x1) / 2 - side / 2)), 0), w - side)
        top = min(max(int(round((y0 + y1) / 2 - side / 2)), 0), h - side)
        out = im.crop((left, top, left + side, top + side)).resize((max(w, h), max(w, h)), Image.LANCZOS)
        buf = io.BytesIO()
        if fmt == "JPEG":
            out.convert("RGB").save(buf, "JPEG", quality=90)
        else:
            out.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception:                                        # noqa: BLE001 - a thumbnail must cost an icon, never the screen
        return data


def from_3mf(path: Path, prefer: str = PREFER_SMALL, plate: int | None = None) -> bytes | None:
    """The best embedded picture in a 3MF, or ``None``; a plate that is mostly empty is cropped to what is drawn
    (``crop_to_content``). ``plate``: that one slicer plate's own picture (``Metadata/plate_<n>.png``), or ``None`` when the
    file has none for it. Never raises for a bad file."""
    data = _from_3mf(path, prefer, plate)
    return crop_to_content(data) if data else None


def plate_count(names: Any) -> int:
    """How many numbered plate pictures a 3MF carries (``Metadata/plate_<n>.png``, lower-cased names): its plate count."""
    return len({m.group(1) for n in names if (m := _PLATE_NUMBER_RE.match(n))})


def _from_3mf(path: Path, prefer: str, plate: int | None = None) -> bytes | None:
    order = _SMALL_FIRST if prefer == PREFER_SMALL else _LARGE_FIRST
    try:
        with zipfile.ZipFile(path) as z:
            by_lower: dict[str, zipfile.ZipInfo] = {}
            for info in z.infolist():
                if not info.is_dir():
                    by_lower.setdefault(info.filename.lower(), info)

            def read(info: zipfile.ZipInfo) -> bytes | None:
                if info.file_size > MAX_BYTES:
                    return None
                try:
                    data = z.read(info)
                except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
                    return None            # RuntimeError: an encrypted member. ValueError: a lying header.
                return data if data and _looks_like_an_image(data) else None

            if plate is not None:
                for want in ((f"metadata/plate_{plate}_small.png", f"metadata/plate_{plate}.png") if prefer == PREFER_SMALL
                             else (f"metadata/plate_{plate}.png", f"metadata/plate_{plate}_small.png")):
                    info = by_lower.get(want)
                    if info is not None and (data := read(info)) is not None:
                        return data
                return None
            if plate_count(by_lower) >= 2:
                order = (_PROJECT_SMALL_FIRST if prefer == PREFER_SMALL else _PROJECT_LARGE_FIRST) + order
            for want in order:
                info = by_lower.get(want)
                if info is not None and (data := read(info)) is not None:
                    return data
            plates = sorted(n for n in by_lower if _PLATE_RE.match(n))
            if prefer == PREFER_SMALL:
                plates.sort(key=lambda n: ("_small" not in n, n))
            for n in plates:
                if (data := read(by_lower[n])) is not None:
                    return data
            for n in sorted(by_lower):
                if n.endswith(_IMAGE_SUFFIXES) and (data := read(by_lower[n])) is not None:
                    return data
    except (OSError, zipfile.BadZipFile, ValueError):
        return None
    return None


def from_gcode(path: Path, prefer: str = PREFER_SMALL) -> bytes | None:
    """The embedded picture in sliced G-code, or ``None``; cropped like a 3MF's (``crop_to_content``)."""
    data = _from_gcode(path, prefer)
    return crop_to_content(data) if data else None


def _from_gcode(path: Path, prefer: str) -> bytes | None:
    """The embedded picture in sliced G-code, uncropped.

    A slicer writes several sizes, each as a block of base64 in comments::

        ; thumbnail begin 32x32 1234
        ; iVBORw0KGgo...
        ; thumbnail end

    All the blocks in the header are collected and ONE is chosen by pixel area, so "small" means the smallest
    usable picture rather than whichever the slicer wrote first. A block whose base64 is truncated (the read
    budget ended mid-block) decodes to nothing and is skipped, which is why decoding is tried before choosing.
    """
    try:
        with path.open("rb") as f:
            head = f.read(GCODE_SCAN_BYTES)
    except OSError:
        return None

    found: list[tuple[int, bytes]] = []
    pos = 0
    while (m := _THUMB_BEGIN.search(head, pos)) is not None:
        area = int(m.group(1)) * int(m.group(2))
        end = _THUMB_END.search(head, m.end())
        if end is None:
            break                          # the block runs past the read budget: there is nothing whole to use
        payload = bytearray()
        for line in head[m.end():end.start()].splitlines():
            line = line.strip()
            if line.startswith(b";"):
                payload += line[1:].strip()
        pos = end.end()
        if not payload or len(payload) > MAX_BYTES * 2:     # base64 is ~4/3 of the bytes it carries
            continue
        try:
            data = base64.b64decode(bytes(payload), validate=True)
        except (binascii.Error, ValueError):
            continue
        if data and len(data) <= MAX_BYTES and _looks_like_an_image(data):
            found.append((area, data))
    if not found:
        return None
    found.sort(key=lambda t: t[0])
    return found[0][1] if prefer == PREFER_SMALL else found[-1][1]


def extract(path: Path, prefer: str = PREFER_SMALL, plate: int | None = None) -> bytes | None:
    """The picture inside this model file, or ``None`` when it has none (every STL, and any file a slicer has not
    touched). ``None`` is an ordinary answer: the caller draws its own icon for the kind of file it is. ``plate`` asks for
    one slicer plate's picture of a 3MF (any other file has no plates, so ``None``)."""
    suffix = path.suffix.lower()
    if plate is not None:
        return from_3mf(path, prefer, plate) if suffix == ".3mf" else None
    if suffix == ".3mf":
        return from_3mf(path, prefer)
    if suffix in (".gcode", ".gco", ".gc"):
        return from_gcode(path, prefer)
    return None


def could_have_one(name: str) -> bool:
    """Whether a file of this NAME could carry a picture at all, without opening it.

    Lets a listing tell the phone which rows are worth asking for, so 24 rows do not each fire a request that
    comes back 404. It is deliberately a question about the FORMAT: a 3MF that happens to carry no picture still
    answers true here, and the phone's one request for it 404s and falls back. The alternative -- opening all 24
    archives to be sure -- would make every listing pay for a detail nobody has looked at yet.
    """
    return name.lower().endswith(MODEL_SUFFIXES)
