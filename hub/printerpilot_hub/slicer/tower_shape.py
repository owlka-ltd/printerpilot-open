"""No prime tower too tall for how thin it is.

THE FAILURE. A two-colour TPU ball on the Snapmaker U1 was given a tower 36 x 11.5 mm and 219 mm high. It came loose 167 mm
up and leaned on the ball. Nothing had looked at the tower's shape: OrcaSlicer 2.4.2 does not widen a tall one (2.5.1 does).

WHAT IS MEASURED. The finished G-code, never the settings: every line the file draws as "Prime tower", layer by layer. The
brim is left out: it holds the foot down, it does not stop a thin tower bending. ``slenderness`` is the worst, over every
height, of (how much tower stands above) / (its thinnest width there), so ribs that taper upwards are judged fairly.
A plain straight tower gives height / thinnest side.

THE LIMIT is a judgement, not a test result. 6 : 1 is what the slicers themselves aim for (OrcaSlicer's own table asks for
20 mm at 100 mm tall, 40 at 250, 60 at 350: 5.0 to 6.25). A flexible filament gets 5 : 1. See ``docs/PRIME-TOWER-LIMIT.md``.

THREAT MODEL: accidents.
"""
from __future__ import annotations

import logging
import math
import re
import zipfile
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .prime_tower import NO_ROOM, Sturdier

log = logging.getLogger(__name__)

LIMIT = 6.0
LIMIT_FLEXIBLE = 5.0
FLEXIBLE = re.compile(r"TPU|TPE|TPC|PEBA|EVA|FLEX", re.I)
CONFLICT = "slicing-conflict"      # in the warning a slice carries when the slicer saw two things in one place
TOO_THIN = "tower_too_thin"       # a slice refused for it
TRIES = 3                        # how many times a slice is made again with a thicker tower
SHORT_MM = 15.0                  # a tower this low cannot topple
SLICE_MM = 2.0                   # the height each measured cross-section covers

_NUM = rb"([-+]?(?:\d+\.?\d*|\.\d+))"
_X, _Y, _E = re.compile(rb"\bX" + _NUM), re.compile(rb"\bY" + _NUM), re.compile(rb"\bE" + _NUM)
_Z = re.compile(rb"^;\s?(?:Z|Z_HEIGHT):\s*" + _NUM)
_TYPES = re.compile(rb"^; filament_type = (.+)$")


@dataclass(frozen=True)
class Shape:
    """One tower: ``width`` x ``depth`` is its body near the foot, brim left out, turned to its narrowest."""
    height: float
    width: float
    depth: float
    slenderness: float
    box: tuple[float, float, float, float]       # everything it draws, brim included
    flexible: bool = False

    @property
    def limit(self) -> float:
        return LIMIT_FLEXIBLE if self.flexible else LIMIT

    @property
    def too_thin(self) -> bool:
        return self.height > SHORT_MM and self.slenderness > self.limit + 0.05

    def to_dict(self) -> dict[str, float | bool]:
        return {"height_mm": round(self.height, 1), "width_mm": round(self.width, 1), "depth_mm": round(self.depth, 1),
                "slenderness": round(self.slenderness, 1), "limit": self.limit, "too_thin": self.too_thin}


Pt = tuple[float, float]


def _hull(pts: Iterable[Pt]) -> list[Pt]:
    p = sorted(set(pts))
    if len(p) < 3:
        return p

    def half(seq: Iterable[Pt]) -> list[Pt]:
        out: list[Pt] = []
        for q in seq:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1])
                                    - (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(q)
        return out[:-1]
    return half(p) + half(reversed(p))


def _sides(hull: list[Pt]) -> tuple[float, float]:
    """(longer, thinnest) side of the narrowest rectangle round the outline."""
    if len(hull) < 3:
        return (math.dist(hull[0], hull[-1]) if hull else 0.0, 0.0)
    best = (math.inf, math.inf)
    for i, a in enumerate(hull):
        b = hull[(i + 1) % len(hull)]
        n = math.dist(a, b)
        if n < 1e-9:
            continue
        ux, uy = (b[0] - a[0]) / n, (b[1] - a[1]) / n
        along = [q[0] * ux + q[1] * uy for q in hull]
        off = [-q[0] * uy + q[1] * ux for q in hull]
        best = min(best, (max(off) - min(off), max(along) - min(along)))
    return best[1], best[0]


def measure_lines(lines: Iterable[bytes]) -> Shape | None:
    """The tower these G-code lines draw, or None when they draw none."""
    z = top = 0.0
    tower = brim = swap = relative = False
    x = y = None
    body: dict[int, set[Pt]] = {}                # height band -> where the walls stand
    zs: dict[int, float] = {}
    lo_x = lo_y = math.inf
    hi_x = hi_y = -math.inf
    flexible = False
    first_z: float | None = None
    for line in lines:
        c = line[:1]
        if c == b";":
            if line.startswith((b";TYPE:", b"; FEATURE:")):
                tower = b"rime tower" in line
                x = y = None
                swap = False
            elif b"WIPE_TOWER_BRIM_START" in line:
                brim = True
            elif b"WIPE_TOWER_BRIM_END" in line:
                brim = False
            elif tower and b"CP TOOLCHANGE UNLOAD" in line:
                swap = True                      # the printer's own head-swap moves are not the tower
            elif tower and b"CP TOOLCHANGE WIPE" in line:
                swap = False
                x = y = None
            elif m := _Z.match(line):
                z = float(m.group(1))
            elif m := _TYPES.match(line.rstrip()):
                flexible = bool(FLEXIBLE.search(m.group(1).decode("utf-8", "replace")))
            continue
        if not tower or c != b"G":
            continue
        if line[:3] in (b"G90", b"G91"):
            relative = line[:3] == b"G91"
            continue
        if relative or line[:3] not in (b"G1 ", b"G0 ", b"G2 ", b"G3 "):
            continue
        a, b = x, y
        if m := _X.search(line):
            x = float(m.group(1))
        if m := _Y.search(line):
            y = float(m.group(1))
        if swap or None in (a, b, x, y) or (a == x and b == y):
            continue
        m = _E.search(line)
        if m is None or float(m.group(1)) <= 0:
            continue
        lo_x, hi_x, lo_y, hi_y = min(lo_x, a, x), max(hi_x, a, x), min(lo_y, b, y), max(hi_y, b, y)
        top = max(top, z)
        first_z = z if first_z is None else first_z
        if brim or z <= first_z:                 # the first layer carries the brim, marked (Orca) or not (Bambu Studio)
            continue
        k = int(z / SLICE_MM)
        zs.setdefault(k, z)
        body.setdefault(k, set()).update(((a, b), (x, y)))
    if top <= 0 or not body:
        return None
    foot = _sides(_hull(body[min(body)]))
    worst = max((top - zs[k]) / max(_sides(_hull(p))[1], 0.1) for k, p in body.items())
    # the body starts one layer up; what stands on the bed is the whole height
    worst = max(worst, top / max(foot[1], 0.1))
    return Shape(top, foot[0], foot[1], worst, (lo_x, lo_y, hi_x, hi_y), flexible)


def measure(path: str | Path) -> Shape | None:
    """The tower in one plain G-code file."""
    with open(path, "rb") as f:
        return measure_lines(f)


def _plates(path: Path) -> Iterator[Shape | None]:
    if path.suffix.lower() != ".3mf":
        yield measure(path)
        return
    with zipfile.ZipFile(path) as z:
        for n in sorted(z.namelist()):
            if re.fullmatch(r"Metadata/plate_\d+\.gcode", n):
                with z.open(n) as f:
                    yield measure_lines(f)


def worst_in(path: str | Path) -> Shape | None:
    """The most top-heavy tower in a sliced file (every plate of a 3MF); None when it has none."""
    found = [s for s in _plates(Path(path)) if s is not None]
    return max(found, key=lambda s: s.slenderness / s.limit) if found else None


def sentence(s: Shape) -> str:
    return f"The prime tower is {s.height:.0f} mm tall but only {s.depth:.0f} mm thick, so it could come loose or fall over"


def too_thin_in(path: str | Path) -> str | None:
    """The one sentence about a ready-made file whose tower is too thin for its height, or None. Never raises: a tower that
    cannot be measured is not a reason to refuse a print."""
    try:
        s = worst_in(path)
    except Exception as e:  # noqa: BLE001 - see above; the bed floor has already read this file and judged it
        log.warning("could not measure the prime tower in %s: %s: %s", path, type(e).__name__, e)
        return None
    return sentence(s) if s is not None and s.too_thin else None


async def until_sturdy(once: Callable[[Sturdier | None, int], Awaitable[Any]]) -> Any:
    """Slice; while the tower comes out too thin, slice again with a thicker one. Both slicers' ``slice`` is this round their
    own single pass, so no route that slices can skip it.

    ``once(sturdier, n)`` makes the n-th slice and returns its ``SliceResult``: refused as ``TOO_THIN``, with ``tower`` set and
    its G-code deleted, when the tower is too thin. AFTER slicing and not before, because a tower is only as tall as the last
    colour change, which nothing but the slice knows."""
    res = await once(None, 0)
    thin: Shape | None = res.tower if _refused(res) else None
    if thin is None:
        return res
    aim, side, grow = thin.limit * 0.93, 0.0, 0.0
    for n in range(1, TRIES + 1):
        last: Shape = res.tower
        need = last.depth * last.slenderness / aim           # its worst height decides, not only its foot
        grow += need - last.depth
        side = max(side * last.slenderness / aim, need)
        res = await once(Sturdier(last.height, side, grow), n)
        if not _refused(res):
            break
    if res.ok and any(CONFLICT in w for w in res.warnings):
        from .runner import SliceError           # runner imports this module
        # a file with several plates keeps its own tower positions, so a thicker one can reach a part there
        res.ok, res.gcode_path, res.project_path = False, None, None
        res.error = SliceError("conflict", "")
        why = "a thicker one would run into a part where it stands"
        res.error.message = _cannot(thin, why)
    elif res.ok:
        got = res.tower
        res.warnings.insert(0, f"The prime tower would have been {thin.height:.0f} mm tall and only {thin.depth:.0f} mm thick, "
                               "which can come loose or fall over, so PrinterPilot made it sturdier"
                               + (f": {got.depth:.0f} mm thick." if got is not None else "."))
    elif res.error.kind in (NO_ROOM, TOO_THIN):
        why = (f"making it thick enough (about {side:.0f} mm) leaves no room on the bed" if res.error.kind == NO_ROOM
               else "it could not be made thick enough")
        res.error.message = _cannot(thin, why)
    else:
        res.error.message = f"{sentence(thin)}, and slicing it again with a thicker one failed. {res.error.message}"
    return res


def _cannot(thin: Shape, why: str) -> str:
    return (f"{sentence(thin)}, and {why}. Nothing was kept. Move, shrink or remove something, or switch Prime tower off (the "
            "colours may then bleed into each other).")


def _refused(res: Any) -> bool:
    return not res.ok and res.error is not None and res.error.kind == TOO_THIN and res.tower is not None
