"""Will it print? Plain sentences naming the measurement and the limit, from facts the kernel measured.

Pure Python on purpose: the kernel hands back numbers (``builder.measure``) and the policy lives here, so every
rule is testable without it and none of it can crash the hub.

THE RULES OF THIS FILE
  * Four answers, not two: pass, warn (prints, but read this), fail (will not print as it is) and UNKNOWN. A check
    that could not run says so; it is never counted as a pass. ``ready`` is true only when nothing failed and
    nothing the print depends on is unknown.
  * Every sentence names the number and the limit it was held against, in words a hobbyist uses.
  * The bed comes from the slicer's own machine profile for the printer, the same source the adapt flow uses.
    Where that is not available the answer is "I do not know the bed", not a default.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..adapt import source

PASS, WARN, FAIL, UNKNOWN = "pass", "warn", "fail", "unknown"
THICKNESS_TOL_MM = 0.01          # the mesh is faceted, so a true 1.2 mm wall can measure 1.197; limits are applied this much loosely
MIN_THIN_AREA_MM2 = 2.0          # a thin patch smaller than this is a sharp edge, not a wall
MIN_BASE_MM2 = 25.0              # less than this touching the bed and it will not stay put
THICK_CAP = 5.0                  # the builder's own cap: "no nearer surface than this" is simply thick
SUPPORT_AREA_MM2 = 30.0          # flat undersides above the bed larger than this need supports


@dataclass(frozen=True)
class Limits:
    nozzle_mm: float = 0.4
    wall_fail_mm: float = 0.4        # one line of a 0.4 mm nozzle: thinner than this cannot be printed at all
    wall_one_line_mm: float = 0.8    # under two lines it prints as a single thin line: it works, and it snaps
    wall_warn_mm: float = 1.2        # three lines: the usual advice for a wall that must stand up to being used

    @property
    def measure_wall_mm(self) -> float:
        return self.wall_warn_mm


@dataclass(frozen=True)
class Bed:
    width_mm: float
    depth_mm: float
    height_mm: float | None
    printer: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"width_mm": self.width_mm, "depth_mm": self.depth_mm, "height_mm": self.height_mm,
                "printer": self.printer}


def bed_from_settings(settings: dict[str, Any], printer_name: str = "") -> Bed | None:
    """From a resolved Orca machine preset (``printable_area`` and ``printable_height``)."""
    size = source.polygon_size(source.parse_polygon(settings.get("printable_area")))
    if not size:
        return None
    h = settings.get("printable_height")
    h = h[0] if isinstance(h, list) and h else h
    try:
        height = float(h) if h not in (None, "") else None
    except (TypeError, ValueError):
        height = None
    return Bed(size[0], size[1], height, printer_name)


def _c(key: str, status: str, sentence: str, **measurement: Any) -> dict[str, Any]:
    return {"check": key, "status": status, "sentence": sentence, "measurement": measurement}


def _mm(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".")


def fits_bed(size: list[float], bed: Bed | None) -> dict[str, Any]:
    if bed is None:
        return _c("bed", UNKNOWN, "I do not know this printer's bed size, so I cannot say whether it fits.",
                  part_mm=size)
    w, d, h = size
    who = f"the {bed.printer}" if bed.printer else "the printer"
    shown = f"{_mm(w)} x {_mm(d)} x {_mm(h)} mm"
    if bed.height_mm is not None and h > bed.height_mm + 1e-6:
        return _c("bed", FAIL, f"It is {_mm(h)} mm tall and {who} can print up to {_mm(bed.height_mm)} mm.",
                  part_mm=size, bed_mm=[bed.width_mm, bed.depth_mm, bed.height_mm])
    straight = w <= bed.width_mm + 1e-6 and d <= bed.depth_mm + 1e-6
    turned = d <= bed.width_mm + 1e-6 and w <= bed.depth_mm + 1e-6
    if not (straight or turned):
        return _c("bed", FAIL, f"It is {_mm(w)} x {_mm(d)} mm across and {who}'s bed is "
                  f"{_mm(bed.width_mm)} x {_mm(bed.depth_mm)} mm.", part_mm=size,
                  bed_mm=[bed.width_mm, bed.depth_mm, bed.height_mm])
    room = min(bed.width_mm - w, bed.depth_mm - d) if straight else min(bed.width_mm - d, bed.depth_mm - w)
    return _c("bed", PASS, f"It is {shown} and fits {who}'s {_mm(bed.width_mm)} x {_mm(bed.depth_mm)} mm bed"
              + ("" if straight else " turned a quarter turn") + ".", part_mm=size,
              bed_mm=[bed.width_mm, bed.depth_mm, bed.height_mm], spare_mm=round(room, 1))


def evaluate(metrics: dict[str, Any], bed: Bed | None, limits: Limits = Limits(),
             expect_pieces: int | None = None) -> dict[str, Any]:
    """-> {"ready": bool, "checks": [...], "summary": sentence}.

    ``expect_pieces`` is for a design that is SEVERAL pieces on purpose (a gear train on its shafts, a print-in-place
    articulated figure, a set laid out on one plate). It is a CLAIM made by whoever wrote the design and it is CHECKED, not
    trusted: the count of separate solids actually built must equal it, so a piece that came apart or went missing still
    fails. Left as None, one piece is required, exactly as before."""
    out: list[dict[str, Any]] = []
    if not metrics.get("valid") or metrics.get("volume_mm3", 0) <= 0:
        out.append(_c("solid", FAIL, "The geometry engine reports this shape as broken, so it cannot be printed."))
    else:
        out.append(_c("solid", PASS, "The shape is a sound solid."))
    n = metrics.get("solids", 0)
    if expect_pieces is not None and expect_pieces != 1:
        if n == expect_pieces:
            out.append(_c("one_piece", PASS, f"It is {n} separate pieces, as designed.", pieces=n))
        else:
            out.append(_c("one_piece", FAIL, f"The design was meant to be {expect_pieces} separate pieces but it came out "
                          f"as {n}. Something that should be joined is not touching, or a piece is missing.", pieces=n))
    elif n != 1:
        out.append(_c("one_piece", FAIL, f"It is {n} separate pieces, not one. Something is not touching the rest "
                      "(a floating shape or lettering off the edge).", pieces=n))
    else:
        out.append(_c("one_piece", PASS, "It is one piece."))
    mesh = metrics.get("mesh") or {}
    if not mesh:
        out.append(_c("watertight", UNKNOWN, "I could not check that the surface is sealed."))
    elif mesh.get("open_edges") or mesh.get("overshared_edges"):
        out.append(_c("watertight", FAIL, f"The surface has {mesh.get('open_edges', 0)} open and "
                      f"{mesh.get('overshared_edges', 0)} doubled edges, so a slicer may misread it.", **mesh))
    else:
        out.append(_c("watertight", PASS, "The surface is sealed, with no holes or doubled edges.",
                      triangles=mesh.get("triangles")))
    out.append(fits_bed(metrics["size_mm"], bed))
    out.append(_walls(metrics, limits))
    base = metrics.get("base_area_mm2", 0.0)
    if base < MIN_BASE_MM2:
        out.append(_c("base", FAIL, f"Only {_mm(base)} mm² of it touches the bed; it needs at least "
                      f"{_mm(MIN_BASE_MM2)} mm² to stay put.", base_area_mm2=base))
    else:
        out.append(_c("base", PASS, f"{_mm(base)} mm² sits flat on the bed.", base_area_mm2=base))
    oh = metrics.get("overhang_area_mm2", 0.0)
    if oh >= SUPPORT_AREA_MM2:
        top = (metrics.get("overhangs") or [{}])[0]
        out.append(_c("overhang", WARN, f"There are flat undersides above the bed totalling {_mm(oh)} mm² "
                      f"(the biggest {_mm(top.get('height_mm', 0))} mm up), which will need support material.",
                      overhang_area_mm2=oh))
    else:
        out.append(_c("overhang", PASS, "Nothing hangs out over empty space, so it needs no support material."))
    failed = [c for c in out if c["status"] == FAIL]
    unknown = [c for c in out if c["status"] == UNKNOWN]
    ready = not failed and not any(c["check"] in ("bed", "walls", "watertight") for c in unknown)
    if failed:
        summary = "It will not print as it is: " + " ".join(c["sentence"] for c in failed)
    elif unknown:
        summary = "I could not check everything: " + " ".join(c["sentence"] for c in unknown)
    else:
        warned = [c for c in out if c["status"] == WARN]
        summary = "It should print well." if not warned else "It should print, but note: " + " ".join(
            c["sentence"] for c in warned)
    return {"ready": ready, "checks": out, "summary": summary}


def _walls(metrics: dict[str, Any], limits: Limits) -> dict[str, Any]:
    t = metrics.get("thin") or {}
    if not t.get("checked"):
        return _c("walls", UNKNOWN, "I could not measure how thick the walls are"
                  + (f" ({t['error']})." if t.get("error") else "."))
    # Walls are judged on their own. `wall_min_mm` leaves out the points where the material only tapers to an edge (the rim
    # of a cone, the crest of a thread); a measurement without it (older data) is treated as all wall, as it always was.
    thinnest, area = t.get("wall_min_mm", t["min_mm"]), t.get("thin_area_mm2", 0.0)
    where_at = t.get("wall_at", t.get("at"))
    up = None
    if where_at and metrics.get("min_mm"):
        up = round(where_at[2] - metrics["min_mm"][2], 1)
    where = f", about {_mm(up)} mm up from the bed" if up is not None else ""
    m = dict(thinnest_mm=thinnest, thin_area_mm2=area, fail_below_mm=limits.wall_fail_mm,
             one_line_below_mm=limits.wall_one_line_mm, warn_below_mm=limits.wall_warn_mm)
    if area >= MIN_THIN_AREA_MM2 and thinnest < limits.wall_fail_mm - THICKNESS_TOL_MM:
        return _c("walls", FAIL, f"The thinnest part is {thinnest:g} mm{where}, thinner than the {limits.nozzle_mm:g} mm "
                  "line a nozzle that size can print, so it will not come out (lettering this small is the usual "
                  "cause: make it bigger).", **m)
    if area >= MIN_THIN_AREA_MM2 and thinnest < limits.wall_one_line_mm - THICKNESS_TOL_MM:
        return _c("walls", WARN, f"The thinnest part is {thinnest:g} mm{where}, about one line of plastic. It will "
                  "print, but it is fragile (fine lettering is the usual cause: bigger letters are sturdier).", **m)
    if area >= MIN_THIN_AREA_MM2 and thinnest < limits.wall_warn_mm - THICKNESS_TOL_MM:
        return _c("walls", WARN, f"The thinnest part is {thinnest:g} mm{where}. It will print, but anything under "
                  f"{limits.wall_warn_mm:g} mm is fragile.", **m)
    edge_area = t.get("edge_area_mm2", 0.0)
    if edge_area >= MIN_THIN_AREA_MM2 and t.get("edge_min_mm", THICK_CAP) < limits.wall_warn_mm - THICKNESS_TOL_MM:
        return _c("walls", WARN, "Every wall is thick enough, but some of it tapers to a sharp edge or a fine ridge (the rim of a "
                  "cone, the crest of a screw thread). That prints, but it is delicate and may come out rough or break off "
                  "if knocked.", edge_mm=t.get("edge_min_mm"), edge_area_mm2=edge_area, **m)
    return _c("walls", PASS, f"Every wall is at least {limits.wall_warn_mm:g} mm thick.", **m)


def time_answer(seconds: int | None, limit_hours: float | None, why_not: str | None = None) -> dict[str, Any]:
    """The print-time answer. ``seconds`` must come from the slicer; with none the answer is that it is unknown."""
    if seconds is None:
        return {"status": UNKNOWN, "seconds": None, "hours": None, "within_limit": None,
                "sentence": why_not or "I cannot tell you the print time without the slicer."}
    hours = round(seconds / 3600, 2)
    nice = f"{int(seconds // 3600)} h {int(seconds % 3600 // 60)} min"
    if limit_hours is None:
        return {"status": PASS, "seconds": seconds, "hours": hours, "within_limit": None,
                "sentence": f"The slicer says it will take {nice}."}
    ok = seconds <= limit_hours * 3600
    return {"status": PASS if ok else FAIL, "seconds": seconds, "hours": hours, "within_limit": ok,
            "sentence": f"The slicer says it will take {nice}, "
                        + (f"inside your {limit_hours:g} hour limit." if ok else f"over your {limit_hours:g} hour limit.")}
