"""Does this site model fit HIS printers? Computed by PrinterPilot, not taken from the site's printer filters.

WHY (side): Printables' printer filter only matches models carrying a G-code for that exact printer, so "vase" + SV08 Max gave none.
The question he actually has is "will it fit my printers", and that is geometry we can do.

TWO SOURCES OF EVIDENCE, and what each may claim:
  * A FILE (Printables): the model's own STL/3MF, measured by the SAME `adapt.fits.answer` that answers "how many copies
    fit" for a Library model, plus a HEIGHT check against the printer's printable height. Verdicts: "fits" (at least one
    copy fits the plate and it is no taller than the printer prints), "too_big" (not one copy fits the plate, or it is
    taller), "unknown" (no bed known, no height known, the file could not be read). A plate fit with an unknown printer
    height is "unknown" and says why; it is never promoted to "fits".
  * A PROFILE'S SOURCE BED (MakerWorld, where downloads need his sign-in): a MakerWorld profile is sliced for one Bambu
    printer, so its plate is at most that printer's build volume. If that volume fits inside his printer in X, Y and Z,
    the profile fits: "fits". Otherwise this bound says nothing (the model itself may be small), so "unknown", NEVER
    "too_big". The volumes are Bambu's published ones, in `BAMBU_VOLUMES`; a printer not in that table is unknown.

THREAT MODEL: accidents (a stale bed, a file the reader cannot open, a printer with no profile). Every unknown is said in
one plain sentence; nothing is guessed in the customer's favour.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..adapt import copies as copies_mod
from ..adapt import fits as fits_mod
from .common import norm

# Bambu Lab's published build volumes (mm), by the name MakerWorld uses in `devProductName`.
_V256 = (256.0, 256.0, 256.0)
_H2D = (350.0, 320.0, 325.0)
BAMBU_VOLUMES: dict[str, tuple[float, float, float]] = {
    norm(n): v for n, v in (
        ("X1", _V256), ("X1 Carbon", _V256), ("X1E", _V256), ("P1S", _V256), ("P1P", _V256), ("P2S", _V256),
        ("A1", _V256), ("A1 mini", (180.0, 180.0, 180.0)), ("H2D", _H2D), ("H2D Pro", _H2D), ("H2C", _H2D),
        ("H2S", (340.0, 320.0, 340.0)),
    )}


def _bed_xy(bed: Any) -> tuple[float, float] | None:
    try:
        w, d = bed.size
        return float(w), float(d)
    except (AttributeError, TypeError, ValueError):
        return None


def _within(small: tuple[float, float], big: tuple[float, float]) -> bool:
    """`small` fits inside `big`, turned if need be (a plate can be rotated 90 degrees on the bed)."""
    a, b = sorted(small)
    c, d = sorted(big)
    return a <= c + 0.5 and b <= d + 0.5


def source_volume(printer_name: Any) -> tuple[float, float, float] | None:
    return BAMBU_VOLUMES.get(norm(printer_name))


def profile_fits(profile: dict[str, Any], targets: list[dict[str, Any]]) -> list[str]:
    """The printer ids a MakerWorld profile certainly fits, by its source printer's build volume."""
    vol = source_volume(profile.get("printer"))
    if vol is None:
        return []
    out = []
    for t in targets:
        xy, h = _bed_xy(t.get("bed")), t.get("height_mm")
        if xy and h and _within(vol[:2], xy) and vol[2] <= float(h) + 0.5:
            out.append(t["printer_id"])
    return out


def makerworld_rows(page: dict[str, Any], targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    profiles = page.get("profiles") or []
    for t in targets:
        hit = next((p for p in profiles if t["printer_id"] in profile_fits(p, [t])), None)
        if hit is not None:
            v = source_volume(hit["printer"])
            basis = f"Made for a {v[0]:g} x {v[1]:g} mm bed, no bigger than your {t['name']}'s."
            rows.append({"printer_id": t["printer_id"], "name": t["name"], "verdict": "fits", "copies": None, "basis": basis})
            continue
        if t.get("bed") is None:
            basis = f"PrinterPilot does not know how big your {t['name']}'s bed is."
        elif not t.get("height_mm"):
            basis = f"PrinterPilot does not know how tall your {t['name']} can print, so it cannot compare the profiles' printers with it."
        elif not any(source_volume(p.get("printer")) for p in profiles):
            basis = "Its profiles are for printers PrinterPilot has no size for, so it cannot tell without the file."
        else:
            basis = (f"Its profiles are made for printers bigger than your {t['name']}, so it may still fit; "
                     "PrinterPilot cannot tell without the file.")
        rows.append({"printer_id": t["printer_id"], "name": t["name"], "verdict": "unknown", "copies": None, "basis": basis})
    return rows


def model_height(path: Path) -> float | None:
    """The model's Z extent in mm as the file places it, or None when it cannot be read."""
    try:
        if path.suffix.lower() == ".stl":
            src = fits_mod.read_source(path)
            tris = src.stl_triangles
        else:
            from ..preview3mf import read_triangles
            tris = read_triangles(path)
        from ..preview3mf import _Soup
        lo, hi = _Soup.of(tris).bounds()
        h = hi[2] - lo[2]
        return h if h == h and h > 0 and h != float("inf") else None
    except Exception:      # noqa: BLE001 - an unreadable height is "unknown", never a crash
        return None


def unreadable_reason(path: Path) -> str | None:
    """Why the hub cannot lay copies of this file out (not a model, several plates, empty), in the reader's own words, or
    None when it can. Reads through ``fits_mod.read_source`` so the work is remembered for the measure that follows."""
    try:
        fits_mod.read_source(path)
        return None
    except copies_mod.CopiesError as e:
        return e.reason
    except Exception:      # noqa: BLE001 - a file the reader chokes on is "cannot read", never a crash
        return f"{path.name} is not a model file PrinterPilot can read."


def file_rows(path: Path, targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each of his printers against a downloaded model file: copies from the footprint, then the height check."""
    try:
        ans = fits_mod.answer(path, [fits_mod.Target(t["printer_id"], t["name"], t.get("bed")) for t in targets])
    except copies_mod.CopiesError as e:
        return [{"printer_id": t["printer_id"], "name": t["name"], "verdict": "unknown", "copies": None,
                 "basis": e.reason} for t in targets]
    height = model_height(path)
    by_id = {r["printer_id"]: r for r in ans["printers"]}
    rows = []
    for t in targets:
        r = by_id.get(t["printer_id"]) or {}
        n = int(r.get("fits") or 0)
        row = {"printer_id": t["printer_id"], "name": t["name"], "copies": None}
        if r.get("bed") is None:
            row.update(verdict="unknown", basis=r.get("reason") or f"PrinterPilot does not know how big your {t['name']}'s bed is.")
        elif n == 0:
            row.update(verdict="too_big", copies=0, basis=r.get("reason") or f"Not even one fits on your {t['name']}'s bed.")
        elif height is None:
            row.update(verdict="unknown", copies=n,
                       basis=f"{n} fit on your {t['name']}'s bed, but PrinterPilot could not measure how tall the model is.")
        elif not t.get("height_mm"):
            row.update(verdict="unknown", copies=n,
                       basis=(f"{n} fit on your {t['name']}'s bed. It is {height:.0f} mm tall, and PrinterPilot does not "
                              f"know how tall your {t['name']} can print."))
        elif height > float(t["height_mm"]) + 0.5:
            row.update(verdict="too_big", copies=0,
                       basis=f"It is {height:.0f} mm tall and your {t['name']} prints up to {float(t['height_mm']):.0f} mm.")
        else:
            row.update(verdict="fits", copies=n,
                       basis=(f"Fits: {'one copy' if n == 1 else f'up to {n} copies'} on your {t['name']}'s bed, "
                              f"{height:.0f} mm tall against {float(t['height_mm']):.0f} mm."))
        rows.append(row)
    return rows


def note_variants(rows: list[dict[str, Any]], *, measured: str, files: int, small: dict[str, Any] | None) -> None:
    """Say honestly what a "too big" was measured on, and whether a smaller file of the same model fits (edits `rows`).

    The verdict stays "too_big": the file the customer would get by default is the big one, and nothing here picks the
    smaller file for him. A row gains `smaller` = {name, copies} only when that file fits the printer; every other
    too-big row says which file it was measured on, so a flat "too big" is never read as being about the whole model."""
    small_by_id = {r["printer_id"]: r for r in (small or {}).get("rows", [])}
    for r in rows:
        if r["verdict"] != "too_big":
            continue
        s = small_by_id.get(r["printer_id"])
        if s is not None and s["verdict"] == "fits":
            n = int(s.get("copies") or 1)
            r["smaller"] = {"name": small["name"], "copies": n}
            r["basis"] = (f"{r['basis']} That is the largest of this model's {files} files ({measured}). "
                          f"A smaller one, {small['name']}, fits your {r['name']}"
                          f"{'' if n == 1 else f' (up to {n})'}.")
        elif small is not None:
            r["basis"] = (f"{r['basis']} That is the largest of this model's {files} files ({measured}); "
                          f"the smallest, {small['name']}, does not fit either.")
        else:
            r["basis"] = (f"{r['basis']} That is the largest of this model's {files} files ({measured}); "
                          "PrinterPilot found no other file of the same kind to compare.")


def headline(rows: list[dict[str, Any]]) -> str:
    fit = [r["name"] for r in rows if r["verdict"] == "fits"]
    big = [r["name"] for r in rows if r["verdict"] == "too_big"]
    parts = []
    if fit:
        parts.append("Fits your " + " · ".join(fit))
    if big:
        parts.append(("too big for your " if parts else "Too big for your ") + " · ".join(big))
    if not parts:
        return "PrinterPilot could not tell whether this fits your printers."
    return "; ".join(parts)
