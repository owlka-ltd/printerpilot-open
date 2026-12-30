"""SIZE VS HOW MANY FIT: the table behind "Shrinking to 90% fits 9 instead of 5".

Two separate answers, because they cost very different amounts:

COUNTS (``counts``) are geometry and are fast: the same ``packing.pack`` that ``fits.for_printer`` and "Prepare N copies"
use, rotation allowed and the printer's keep-out zones respected, once per scale step. Cached by file content + printer's
plate + gap + scale, so a second look at the same table is free.

TIME AND FILAMENT (``Estimator``) are NOT geometry, and an earlier version of the fits agent dropped its mesh formula for
being badly wrong (106-150 g against a real 36 g for the fidget macaroon). Measured again on the Borealis dragon: its mesh
volume is 170 cm3, which would be 211 g if SOLID; the slicer, which prints shells and sparse infill, says 82.5 g (39%). The
share of a model that is plastic depends on wall thickness against the size of the part, so no formula on volume alone can
be right across models, and it is worse across SIZES (shells scale with area, infill with volume). So the estimate is built
from the slicer's own numbers, measured, never from the mesh:

1. A BACKGROUND SLICE of ONE piece at two sizes (the current one and 70% of it, or 80% or 60% when Orca refuses that one), on the printer's own standard profile and
   PLA, takes 10-30 s each for a 977,000-triangle model. Two sizes give this model's own growth exponents (measured on the
   dragon: weight grows as size^2.5 and time as size^1.85, not the size^3 a volume formula says), and the table is read off
   that curve. Nothing is sent to a printer and nothing is kept: the G-code is read for its totals and deleted.
2. CALIBRATION from the prints the hub kept of this model (``anchors_from_history``): their real time and weight, divided by
   what the slicer curve says for that size, is a correction that carries the customer's own settings (infill, walls,
   filament) into the table. Rows near a kept print's size are marked calibrated.
3. With no slice available (no Orca, a refused slice) the kept prints alone scale to the other sizes with generic exponents,
   labelled rough. With neither there is no number: a blank, never a guess.

THREAT MODEL: accidents. This is an estimate for choosing a size, not a promise; every figure is "about" and the response
carries a plain sentence on how far off it has been.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import struct
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from .. import paths
from . import copies as copies_mod
from . import fits as fits_mod
from . import tower as tower_mod
from .source import is_filament_key

log = logging.getLogger("printerpilot.sizes")

SCALE_LO, SCALE_HI = 0.05, 20.0
MAX_SCALES = 60
SECOND_SLICE_RATIOS = (0.7, 0.8, 0.6)   # the second anchor slice is the first of these fractions of the first size that slices
SECOND_SLICE_RATIO = SECOND_SLICE_RATIOS[0]
DEFAULT_EXP_GRAMS = 2.5           # used only with ONE anchor; measured on the dragon (slices at 0.6, 0.8, 1.0)
DEFAULT_EXP_TIME = 1.9
EXP_LO, EXP_HI = 1.0, 3.2         # a fitted exponent outside this is a slicer quirk, not physics: clamp it
CAL_RATIO_LO, CAL_RATIO_HI = 0.5, 2.0   # a kept print this far from the slicer curve was made with other settings
CAL_NEAR = 1.3                    # a row within this factor of a kept print's size counts as calibrated by it
SLICE_TIMEOUT_S = 300.0
PLA_DENSITY = 1.24
KEEP_STL = 4
FAILED_RETRY_S = 600.0            # a refused slice is not run again for this long: every poll must not re-slice a model Orca refuses


# ---------------------------------------------------------------------------------------------- scale steps
def default_scales(current: float = 1.0) -> list[float]:
    """50% to 130% in 5% steps, plus the current size when it is not on the grid. Ascending, no repeats."""
    out = {round(0.5 + 0.05 * i, 4) for i in range(17)}
    out.add(round(float(current), 4))
    return sorted(out)


def validate_scales(raw: Any) -> list[float]:
    if not isinstance(raw, list) or not raw or len(raw) > MAX_SCALES:
        raise ValueError(f"scales is a list of 1 to {MAX_SCALES} sizes, as factors (1 is the file's own size).")
    out = []
    for s in raw:
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not SCALE_LO <= s <= SCALE_HI:
            raise ValueError(f"Each size is a factor between {SCALE_LO} and {SCALE_HI}.")
        out.append(round(float(s), 4))
    return sorted(set(out))


# ---------------------------------------------------------------------------------------------- file identity + mesh facts
_sha_memo: "OrderedDict[tuple[str, int, int], str]" = OrderedDict()
_lock = threading.Lock()


def file_sha(path: Path) -> str:
    """Content hash, remembered per file version (path, size, mtime) so asking again does not re-read 20 MB."""
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    with _lock:
        if key in _sha_memo:
            _sha_memo.move_to_end(key)
            return _sha_memo[key]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    got = h.hexdigest()
    with _lock:
        _sha_memo[key] = got
        while len(_sha_memo) > 64:
            _sha_memo.popitem(last=False)
    return got


_mesh_memo: "OrderedDict[str, tuple[float, float, float]]" = OrderedDict()


def mesh_size(path: Path, sha: str) -> tuple[float, float, float]:
    """(x, y, z) extent of the model in mm as the file has it. Raises ``copies.CopiesError`` when unreadable."""
    with _lock:
        if sha in _mesh_memo:
            return _mesh_memo[sha]
    xyz = _triangles(path)
    ext = tuple(round(max(xyz[a::3]) - min(xyz[a::3]), 3) for a in range(3)) if len(xyz) >= 9 else (0.0, 0.0, 0.0)
    with _lock:
        _mesh_memo[sha] = ext   # type: ignore[assignment]
        while len(_mesh_memo) > 32:
            _mesh_memo.popitem(last=False)
    return ext  # type: ignore[return-value]


def _triangles(path: Path) -> Any:
    from .. import preview3mf
    try:
        soup = preview3mf.read_stl_triangles(path) if path.suffix.lower() == ".stl" else preview3mf.read_triangles(path)
    except preview3mf.PreviewError as e:
        raise copies_mod.CopiesError(getattr(e, "reason", None) or str(e), "Check the file opens in your slicer.") from None
    if path.suffix.lower() == ".stl":
        copies_mod.lay_flat(soup)        # the same turn the layout makes, so the height is the height that will print
    return soup.xyz


# ---------------------------------------------------------------------------------------------- counts
_counts: "OrderedDict[tuple, dict[str, Any]]" = OrderedDict()


def _bed_key(bed: Any, cfg: dict[str, Any] | None) -> str:
    used = {k: v for k, v in (cfg or {}).items() if k in tower_mod.KEYS or k == "enable_support" or is_filament_key(k)}
    blob = json.dumps([bed.to_dict(), bed.bambu, used], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


def counts(path: Path, target: fits_mod.Target, scales: list[float], *, gap_mm: float | None = None,
           cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """How many fit at each of ``scales`` on ``target``'s plate. Raises ``copies.CopiesError`` for an unreadable file."""
    if target.bed is None:
        return {"ok": True, "printer_id": target.printer_id, "name": target.name, "rows": [],
                "reason": f"I do not know how big the {target.name}'s bed is, so I cannot say how many fit."}
    sha = file_sha(path)
    src = fits_mod.read_source(path)
    if cfg is None:
        cfg = copies_mod._project_settings(path)
    gap, margin = copies_mod.spacing(cfg, gap_mm)
    bk = _bed_key(target.bed, cfg)
    x, y, z = mesh_size(path, sha)
    w0, d0 = src.box[2] - src.box[0], src.box[3] - src.box[1]
    rows = []
    for s in scales:
        key = (sha, target.printer_id, bk, round(gap, 3), round(margin, 3), s)
        with _lock:
            hit = _counts.get(key)
            if hit is not None:
                _counts.move_to_end(key)
        if hit is None:
            places, _bed, _tower = copies_mod.pack_for(src, target.bed, cfg, gap=gap, margin=margin, scale=s)
            hit = {"scale": s, "fits": len(places)}
            with _lock:
                _counts[key] = hit
                while len(_counts) > 4000:
                    _counts.popitem(last=False)
        rows.append({**hit, "footprint_mm": [round(w0 * s, 1), round(d0 * s, 1)],
                     "largest_mm": round(max(x, y, z, w0, d0) * s, 1), "height_mm": round(z * s, 1)})
    return {"ok": True, "printer_id": target.printer_id, "name": target.name, "rows": rows, "gap_mm": gap,
            "edge_margin_mm": margin, "size_mm": [round(x, 1), round(y, 1), round(z, 1)],
            "bed_mm": [round(v, 1) for v in target.bed.size]}


# ---------------------------------------------------------------------------------------------- anchors and the curve
@dataclass
class Anchor:
    scale: float
    grams: float | None             # per piece
    seconds: float | None           # per piece
    kind: str                       # "slicer" | "history"
    label: str = ""                 # "your 16-copy print at 60% on the SV08 Max"


def _ln(x: float) -> float:
    return math.log(x)


def _exponent(a: Anchor, b: Anchor, which: str, default: float) -> float:
    va, vb = getattr(a, which), getattr(b, which)
    if not va or not vb or va <= 0 or vb <= 0 or a.scale == b.scale:
        return default
    return min(EXP_HI, max(EXP_LO, _ln(vb / va) / _ln(b.scale / a.scale)))


@dataclass
class Curve:
    """The slicer's own numbers for one piece, as a power law through its anchors."""
    anchors: list[Anchor]
    exp_grams: float
    exp_time: float
    measured: bool                  # True when the exponents came from two slices, False when they are the defaults

    @classmethod
    def from_slices(cls, anchors: list[Anchor]) -> "Curve | None":
        pts = sorted((a for a in anchors if a.kind == "slicer"), key=lambda a: a.scale)
        if not pts:
            return None
        if len(pts) >= 2 and pts[-1].scale / pts[0].scale >= 1.15:
            lo, hi = pts[0], pts[-1]
            return cls(pts, _exponent(lo, hi, "grams", DEFAULT_EXP_GRAMS), _exponent(lo, hi, "seconds", DEFAULT_EXP_TIME), True)
        return cls(pts, DEFAULT_EXP_GRAMS, DEFAULT_EXP_TIME, False)

    def at(self, scale: float) -> tuple[float | None, float | None]:
        ref = min(self.anchors, key=lambda a: abs(_ln(scale / a.scale)))
        g = ref.grams * (scale / ref.scale) ** self.exp_grams if ref.grams else None
        t = ref.seconds * (scale / ref.scale) ** self.exp_time if ref.seconds else None
        return g, t


def _blend(points: list[tuple[float, float]], scale: float) -> float:
    """The correction ratio at ``scale``: linear in log size between the kept prints either side, the nearest one beyond the
    ends, 1.0 with none."""
    pts = sorted(points)
    if not pts:
        return 1.0
    if scale <= pts[0][0]:
        return pts[0][1]
    if scale >= pts[-1][0]:
        return pts[-1][1]
    for (s0, r0), (s1, r1) in zip(pts, pts[1:]):
        if s0 <= scale <= s1:
            if s1 == s0:
                return r0
            w = _ln(scale / s0) / _ln(s1 / s0)
            return r0 + (r1 - r0) * w
    return pts[-1][1]


def estimate_rows(scales: list[float], slices: list[Anchor], history: list[Anchor]) -> dict[str, Any]:
    """Per-piece grams and seconds at each scale, with where each came from.

    basis: "history" (a kept print's own size), "calibrated" (the slicer curve times a correction from a kept print near
    that size), "slicer" (the curve, corrected by a kept print farther away when there is one, or not corrected at all),
    "rough" (kept prints scaled with generic exponents, no slice) or None (nothing to go on)."""
    curve = Curve.from_slices(slices)
    notes: list[str] = []
    # How the slicer curve compares with each kept print: that ratio carries the customer's own settings.
    cal: list[tuple[Anchor, float | None, float | None]] = []
    if curve is not None:
        for h in history:
            mg, mt = curve.at(h.scale)
            rg = h.grams / mg if h.grams and mg else None
            rt = h.seconds / mt if h.seconds and mt else None
            rg = rg if rg is not None and CAL_RATIO_LO <= rg <= CAL_RATIO_HI else None
            rt = rt if rt is not None and CAL_RATIO_LO <= rt <= CAL_RATIO_HI else None
            if rg is not None or rt is not None:
                cal.append((h, rg, rt))
    out_rows: dict[str, dict[str, Any]] = {}
    for s in scales:
        row: dict[str, Any] = {"scale": s, "grams": None, "seconds": None, "basis": None, "calibrated": False, "from": ""}
        exact = next((h for h in history if abs(_ln(s / h.scale)) < 0.02), None)
        if exact is not None and (exact.grams or exact.seconds):
            row.update(grams=exact.grams, seconds=exact.seconds, basis="history", calibrated=True, **{"from": exact.label})
        elif curve is not None:
            g, t = curve.at(s)
            basis, label = "slicer", "the slicer's own estimate for one piece"
            near = min(cal, key=lambda c: abs(_ln(s / c[0].scale)), default=None)
            if near is not None:
                # The correction is blended smoothly BETWEEN kept prints (in log size), never switched at the midpoint: a
                # switch showed 172 g at 120% and 151 g at 125% on the real dragon.
                g = g * _blend([(c[0].scale, c[1]) for c in cal if c[1] is not None], s) if g is not None else g
                t = t * _blend([(c[0].scale, c[2]) for c in cal if c[2] is not None], s) if t is not None else t
                close = abs(_ln(s / near[0].scale)) <= _ln(CAL_NEAR)
                basis = "calibrated" if close else "slicer"
                label = f"the slicer's estimate, adjusted to match {near[0].label}"
                row["calibrated"] = close
            row.update(grams=g, seconds=t, basis=basis, **{"from": label})
        elif history:
            h = min(history, key=lambda a: abs(_ln(s / a.scale)))
            g = h.grams * (s / h.scale) ** DEFAULT_EXP_GRAMS if h.grams else None
            t = h.seconds * (s / h.scale) ** DEFAULT_EXP_TIME if h.seconds else None
            row.update(grams=g, seconds=t, basis="rough", **{"from": f"scaled from {h.label}, with typical growth rates"})
        if row["grams"] is not None:
            row["grams"] = round(row["grams"], 1)
        if row["seconds"] is not None:
            row["seconds"] = int(round(row["seconds"]))
        out_rows[str(s)] = row
    return {"rows": out_rows, "exp_grams": curve.exp_grams if curve else None, "exp_time": curve.exp_time if curve else None,
            "exponents_measured": bool(curve and curve.measured), "notes": notes,
            "checks": [{"from": h.label, "grams_ratio": None if rg is None else round(rg, 2),
                        "time_ratio": None if rt is None else round(rt, 2)} for h, rg, rt in cal]}


def accuracy_sentence(result: dict[str, Any], any_slice: bool) -> str:
    """One honest sentence on how far off these numbers can be, built from what was actually measured."""
    checks = result.get("checks") or []
    if checks:
        worst = max((abs(c[k] - 1.0) for c in checks for k in ("grams_ratio", "time_ratio") if c.get(k)), default=None)
        if worst is not None:
            return (f"Before adjusting, the slicer's figures were off your own past prints by up to {worst * 100:.0f}%. Rows marked "
                    "calibrated are adjusted to match one of those prints and should be closer; the rest could still be off "
                    "by about a quarter, more at sizes far from any print of yours.")
    if any_slice:
        return ("These come from the slicer's standard settings for this printer, not yours, so expect them to be within "
                "about 25% (a denser or slower profile will print heavier and longer).")
    return "These are rough: they scale one of your earlier prints with typical growth rates and could be off by 40% or more."


# ---------------------------------------------------------------------------------------------- history
def _tail_cm3(path: Path) -> tuple[float | None, float | None]:
    """(cm3 of filament, density) from a G-code's footer, for a profile whose weight line reads 0.00 (the SV08 profile of
    the 16-dragon print did: 379 cm3 of plastic and ``total filament used [g] = 0.00``)."""
    import re
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            f.seek(max(0, size - fits_mod.TAIL_BYTES))
            tail = f.read()
    except OSError:
        return None, None
    m = re.search(rb";\s*filament used \[cm3\]\s*=\s*([\d.]+)", tail)
    d = re.search(rb";\s*filament_density\s*=\s*([\d.]+)", tail)
    return (float(m.group(1)) if m else None), (float(d.group(1)) if d else None)


def anchors_from_history(kept: list[dict[str, Any]], printer_id: str, printer_names: dict[str, str],
                         per_set: int = 1) -> list[Anchor]:
    """Per-piece real numbers from kept prints of this model whose size the hub recorded (``scale``).

    Time counts only from a print on THIS printer; weight carries across printers (same plastic, same model)."""
    out: list[Anchor] = []
    for k in kept:
        scale = k.get("scale")
        if not isinstance(scale, (int, float)) or scale <= 0:
            continue
        p = Path(k["path"])
        facts = fits_mod.gcode_facts(p)
        if facts is None:
            continue
        areas, grams, secs = facts
        copies = max(1, len(areas) // max(1, per_set)) if areas else 1
        if grams is None:
            cm3, dens = _tail_cm3(p)
            if cm3:
                grams = cm3 * (dens if dens else PLA_DENSITY)
        same = k.get("printer_id") == printer_id
        if grams is None and not (same and secs):
            continue
        name = printer_names.get(k.get("printer_id", ""), "your printer")
        what = f"your {copies}-copy print at {scale * 100:.0f}% on the {name}" if copies > 1 else \
            f"your print at {scale * 100:.0f}% on the {name}"
        out.append(Anchor(float(scale), grams / copies if grams else None,
                          secs / copies if (same and secs) else None, "history", what))
    # One anchor per size: the one made from the most copies on this printer (a fuller plate is the better per-piece figure).
    best: dict[float, Anchor] = {}
    for a in out:
        cur = best.get(a.scale)
        if cur is None or (a.seconds is not None, 1) > (cur.seconds is not None, 1):
            best[a.scale] = a
    return sorted(best.values(), key=lambda a: a.scale)


# ---------------------------------------------------------------------------------------------- the background slice
def write_stl(path: Path, dst: Path, centre: tuple[float, float] = (0.0, 0.0)) -> int:
    """The model as one binary STL (every part merged), returning the triangle count. Orca refuses a 3MF saved by a newer
    slicer than itself, and the totals do not depend on how the parts are grouped, so the mesh is what is sliced.

    The mesh is moved so the middle of its footprint is at ``centre`` (the printer's bed centre) and its lowest point is on
    the bed. Orca scales about the ORIGIN, so a model left where the author put it lands off a small bed once it is scaled,
    and a slice with arrange on crashed Orca (exit -11) on this dragon at 120% and 130% where arrange off did not."""
    xyz = _triangles(path)
    n = len(xyz) // 9
    if n:
        dx = centre[0] - (min(xyz[0::3]) + max(xyz[0::3])) / 2
        dy = centre[1] - (min(xyz[1::3]) + max(xyz[1::3])) / 2
        dz = -min(xyz[2::3])
        from array import array
        moved = array("d", xyz)
        for a, d in ((0, dx), (1, dy), (2, dz)):
            moved[a::3] = array("d", (v + d for v in xyz[a::3]))
        xyz = moved
    buf = bytearray(84 + 50 * n)
    buf[80:84] = struct.pack("<I", n)
    pack = struct.Struct("<12fH").pack_into
    off = 84
    for i in range(n):
        j = i * 9
        pack(buf, off, 0, 0, 0, xyz[j], xyz[j + 1], xyz[j + 2], xyz[j + 3], xyz[j + 4], xyz[j + 5], xyz[j + 6],
             xyz[j + 7], xyz[j + 8], 0)
        off += 50
    tmp = dst.with_suffix(".tmp")
    tmp.write_bytes(bytes(buf))
    os.replace(tmp, dst)
    return n


def _stl_dir() -> Path:
    d = paths.data_dir() / "size-table"
    d.mkdir(parents=True, exist_ok=True)
    stale = sorted(d.glob("*.stl"), key=lambda p: p.stat().st_mtime)
    for p in stale[:max(0, len(stale) - KEEP_STL + 1)]:
        p.unlink(missing_ok=True)
    return d


SliceOne = Callable[[Path, float], Awaitable["SliceTotals | None"]]


@dataclass
class SliceTotals:
    grams: float | None
    seconds: float | None
    profile: str = ""


class SliceCache:
    """Slice totals per (file, printer, profile names, scale), kept on disk so a hub restart does not re-slice."""

    def __init__(self, path: Path | None = None):
        self.path = path or (paths.data_dir() / "size_table_slices.json")
        self._data: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        if self._data is None:
            try:
                self._data = json.loads(self.path.read_text())
                if not isinstance(self._data, dict):
                    self._data = {}
            except (OSError, ValueError):
                self._data = {}
        return self._data

    @staticmethod
    def key(sha: str, printer_id: str, profile: str, scale: float) -> str:
        return f"{sha}|{printer_id}|{profile}|{scale:.4f}"

    def get(self, key: str) -> SliceTotals | None:
        v = self._load().get(key)
        return SliceTotals(v.get("grams"), v.get("seconds"), v.get("profile", "")) if isinstance(v, dict) else None

    def put(self, key: str, t: SliceTotals) -> None:
        d = self._load()
        d[key] = {"grams": t.grams, "seconds": t.seconds, "profile": t.profile}
        while len(d) > 400:
            d.pop(next(iter(d)))
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(d))
            os.replace(tmp, self.path)
        except OSError as e:                     # the cache is a convenience: a full disk costs a re-slice, not the answer
            log.info("could not save the size-table slice cache: %s", e)


@dataclass
class Job:
    key: tuple
    state: str = "running"          # running | done | failed
    anchors: list[Anchor] = field(default_factory=list)
    message: str = ""
    started: float = field(default_factory=time.time)
    finished: float = 0.0
    task: Any = None


class Estimator:
    """Runs the one-piece slices in the background, once per (file, printer, size), and shares the answer.

    ``slice_one(stl_path, scale)`` returns the totals for ONE piece at ``scale`` (None when the slice failed); the server
    supplies one that goes through the hub's one-slice-at-a-time gate with the printer's standard profile."""

    def __init__(self, cache: SliceCache | None = None):
        self.cache = cache or SliceCache()
        self.jobs: dict[tuple, Job] = {}

    def start(self, path: Path, printer_id: str, profile: str, scale: float, slice_one: SliceOne,
              centre: tuple[float, float] = (0.0, 0.0)) -> Job:
        sha = file_sha(path)
        key = (sha, printer_id, profile, round(scale, 4))
        job = self.jobs.get(key)
        if job is not None and job.state == "running":
            return job
        if job is not None and job.state == "done":
            return job
        if job is not None and job.state == "failed" and time.time() - job.finished < FAILED_RETRY_S:
            return job                  # the answer to every later poll is the same words, not another slice
        job = Job(key)
        self.jobs[key] = job
        while len(self.jobs) > 32:
            old = next((k for k, j in self.jobs.items() if j.state != "running"), None)
            if old is None:
                break
            del self.jobs[old]
        job.task = asyncio.ensure_future(self._run(job, path, sha, printer_id, profile, scale, slice_one, centre))
        return job

    async def _run(self, job: Job, path: Path, sha: str, printer_id: str, profile: str, scale: float, slice_one: SliceOne,
                   centre: tuple[float, float]) -> None:
        try:
            stl: Path | None = None

            async def totals(s: float) -> SliceTotals | None:
                nonlocal stl
                ck = self.cache.key(sha, printer_id, profile, s)
                got = self.cache.get(ck)
                if got is None:
                    if stl is None:
                        stl = _stl_dir() / f"{sha[:24]}-{round(centre[0])}x{round(centre[1])}.stl"
                        if not stl.is_file():
                            await asyncio.to_thread(write_stl, path, stl, centre)
                    got = await slice_one(stl, s)
                    if got is not None and (got.grams or got.seconds):
                        self.cache.put(ck, got)
                return got if got is not None and (got.grams or got.seconds) else None

            first = round(scale, 4)
            got = await totals(first)
            if got is None:
                job.message = "The slicer could not slice this one piece at this size."
            else:
                job.anchors.append(Anchor(first, got.grams, got.seconds, "slicer", "the slicer"))
                # The second size teaches this model's own growth rates. Orca occasionally refuses one size and takes its
                # neighbour, so a refused size is not the end: the next ratio is tried, and none of them leaves the
                # first anchor standing alone with generic exponents (which the answer says).
                for ratio in SECOND_SLICE_RATIOS:
                    other = round(scale * ratio, 4)
                    got2 = await totals(other)
                    if got2 is not None:
                        job.anchors.append(Anchor(other, got2.grams, got2.seconds, "slicer", "the slicer"))
                        break
            job.state = "done" if job.anchors else "failed"
            job.finished = time.time()
            if not job.anchors and not job.message:
                job.message = "The slicer gave no numbers."
        except asyncio.CancelledError:
            job.state, job.message, job.finished = "failed", "The hub stopped before this finished.", time.time()
            raise
        except Exception as e:                    # noqa: BLE001  a failed estimate must say so, never hang as "running"
            log.info("size-table slice failed: %s: %s", type(e).__name__, e)
            job.state, job.message, job.finished = "failed", f"The estimate failed: {type(e).__name__}.", time.time()

    def cached(self, path: Path, printer_id: str, profile: str, scale: float) -> list[Anchor]:
        """What is already known without starting anything: the first size, and the first second size that was kept."""
        sha = file_sha(path)
        out = []
        first = round(scale, 4)
        t = self.cache.get(self.cache.key(sha, printer_id, profile, first))
        if t is not None and (t.grams or t.seconds):
            out.append(Anchor(first, t.grams, t.seconds, "slicer", "the slicer"))
            for ratio in SECOND_SLICE_RATIOS:
                other = round(scale * ratio, 4)
                t2 = self.cache.get(self.cache.key(sha, printer_id, profile, other))
                if t2 is not None and (t2.grams or t2.seconds):
                    out.append(Anchor(other, t2.grams, t2.seconds, "slicer", "the slicer"))
                    break
        return out


# ---------------------------------------------------------------------------------------------- insight
def insight(rows: list[dict[str, Any]], current: float) -> str:
    """The one-line headline: what a smaller size buys and how far a bigger one can go. ``rows``: [{scale, fits}]."""
    ordered = sorted(rows, key=lambda r: r["scale"])
    here = next((r for r in ordered if abs(r["scale"] - current) < 1e-6), None)
    if here is None:
        return ""
    cur = here["fits"]
    pct = lambda s: f"{s * 100:.0f}%"        # noqa: E731
    if cur == 0:
        fit = [r for r in ordered if r["fits"] >= 1 and r["scale"] < current]
        if fit:
            top = fit[-1]
            return f"Too big at {pct(current)}: {pct(top['scale'])} is the largest size here that fits ({top['fits']})."
        return "It does not fit at any size in this table."
    parts = []
    jump = next((r for r in reversed(ordered) if r["scale"] < current and r["fits"] > cur), None)
    if jump is not None:
        parts.append(f"Shrinking to {pct(jump['scale'])} fits {jump['fits']} instead of {cur}.")
    top = None
    for r in ordered:
        if r["scale"] > current:
            if r["fits"] != cur:
                break
            top = r
    if top is not None:
        parts.append(f"Growing to {pct(top['scale'])} still fits {cur}.")
    if not parts:
        parts.append(f"{cur} fit at {pct(current)}; no smaller size in this table fits more.")
    return " ".join(parts)
