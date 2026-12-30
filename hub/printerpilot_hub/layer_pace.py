"""A BAMBU PRINT'S FINISH TIME FROM ITS MEASURED PACE, not from the printer's own countdown.

WHY. A Bambu printer's `mc_remaining_time` is the sliced file's own `M73 R` figure read back at the current position, divided by
the speed mode. It never learns. A countdown that is 20-25% pessimistic for a whole print is a whole day on a
95-hour job. Until now the hub passed that countdown through unchanged (`eta_method: gcode`).

HOW. The hub keeps its own copy of every job file (`print_files.py`) and `layer_profile.py` reads from it the minutes
the slicer says remain at the start of every layer. So for any stretch of the print the hub knows two durations: how
long it REALLY took (watched live, printing time only) and how long the FILE said it would take. Their ratio, applied
to what the file says is still to come, is the estimate:

    remaining = (file minutes left from the current position) x ratio

THE RATIO, in order of preference:
  1. RECENT, AT THE CURRENT SPEED MODE: the newest measured layers at the speed the printer is set to now, up to RECENT_FILE_S of
     file time. A slow band (fine detail, supports) shows up here, and so does the user switching the H3C to Sport: the old pace no
     longer describes the print, and the new one is measured.
  2. ANCHOR: everything measured on this print so far, each stretch scaled to 100% speed by the speed it ran at, then
     to the current speed. Before the hub has measured an hour of the file (it was restarted, or this is the first
     deploy mid-print) the anchor is the whole print so far instead: elapsed time over the file time to here.
  The two are blended by how much recent evidence there is (`w = recent file time / RECENT_FILE_S`), so a speed change
  moves the estimate over about RECENT_FILE_S of file time rather than in one jump.

SPEED MODES. Bambu's levels set `spd_mag` (silent 50, standard 100, sport 124, ludicrous 166) and the printer scales its countdown
by exactly that. Real prints do not speed up in proportion (they are acceleration-limited; on an SV08 3x the feedrate
bought 11%, see `eta_blend.py`), so the proportional scaling is used ONLY to carry old evidence across a change until the new
speed has been measured, never as the answer for long.

WHEN IT SAYS NOTHING, and the printer's countdown stands (method stays `gcode`):
  * no kept copy of the file yet, or its layer scan has not finished, or the file has no `M73 R` / `M73 L` markers;
  * the file is not this print: its layer count differs from the printer's `total_layer_num`;
  * too early: under MIN_DONE_S, or under MIN_DONE_FRAC of the file, measured (the first layers and the printer's
    own heat-up and calibration would dominate the ratio);
  * a ratio outside RATIO_SANE (0.4 to 2.5): something is wrong with the reading, and the countdown is the safer number.

PAUSES. Measured stretches count printing time only, so a pause does not read as slowness. The whole-print fallback
anchor cannot tell (Bambu reports no print clock); it is used only until an hour has been measured.

STATE. Each printer's measured stretches are kept in `<data>/layer_pace/<printer>.json` (the newest MAX_INTERVALS), so
a hub restart does not throw away the recent pace. READ-ONLY towards the printer: this reads the status the hub already
has and the hub's own copy of the file. It sends nothing.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .models import eta_confidence, fmt_eta, iso

log = logging.getLogger("printerpilot.layer_pace")

RECENT_FILE_S = 3 * 3600          # how much file time "recent" means, and how much it takes to outweigh the anchor
ANCHOR_MIN_FILE_S = 3600          # measured stretches needed before they, not the whole-print elapsed, are the anchor
MIN_DONE_S = 20 * 60              # never before this much of the file is done ...
MIN_DONE_FRAC = 0.05              # ... nor before this fraction of it
RATIO_SANE = (0.4, 2.5)
GAP_S = 5 * 60                    # an observation gap longer than this makes the layer in progress unmeasured
MAX_INTERVALS = 600
SAME_SPEED = 0.5                  # speed percentages this close are the same speed mode
PACE_CONFIDENCE = 0.8             # base confidence of a measured pace (above the countdown's 0.7, below corroborated 0.95)


@dataclass
class Interval:
    """A measured stretch: layers `start` to `end` (exclusive) took `wall_s` of printing time where the file said
    `file_s`, at a time-averaged speed of `mag` percent, finishing at `at` (unix seconds)."""
    start: int
    end: int
    wall_s: float
    file_s: float
    mag: float
    at: float

    def to_json(self) -> list[float]:
        return [self.start, self.end, round(self.wall_s, 1), round(self.file_s, 1), round(self.mag, 1), round(self.at)]

    @staticmethod
    def from_json(v: Any) -> "Interval | None":
        try:
            s, e, w, f, m, a = v
            return Interval(int(s), int(e), float(w), float(f), float(m), float(a))
        except (TypeError, ValueError):
            return None


@dataclass
class Estimate:
    remaining_s: float
    ratio: float
    basis: str
    recent_weight: float


def clock_table(profile: dict[str, Any]) -> dict[int, float]:
    """layer -> minutes the slicer says remain at its start."""
    return {int(r["layer"]): float(r["r_min"]) for r in profile.get("layers") or []
            if isinstance(r, dict) and isinstance(r.get("r_min"), (int, float))}


def _r(table: dict[int, float], layer: int) -> float | None:
    return table.get(layer)


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def _hours(s: float) -> str:
    return f"{s / 3600:.1f} h" if s >= 5400 else f"{round(s / 60)} min"


def estimate(profile: dict[str, Any], *, layer: int, total_layers: int | None, mag_now: float,
             intervals: list[Interval], in_layer_s: float | None, elapsed_s: float | None) -> Estimate | None:
    """The pace estimate for a print now on `layer`, or None when there is honestly nothing better than the printer's
    countdown (module note). Pure."""
    table = clock_table(profile)
    if not table or profile.get("layer_numbers") != "m73":
        return None
    top = max(table)
    if total_layers and total_layers != top:
        return None                                   # the kept file is not this print
    r0, r_here = profile.get("total_r_min"), _r(table, layer)
    if not isinstance(r0, (int, float)) or r_here is None or layer < 1 or r0 <= 0:
        return None
    mag_now = mag_now if mag_now and mag_now > 0 else 100.0
    span_s = max(0.0, (r_here - (_r(table, layer + 1) if _r(table, layer + 1) is not None else 0.0)) * 60)

    # -- the ratio ---------------------------------------------------------------------------------------------------
    recent_wall = recent_file = 0.0
    for iv in reversed(intervals):
        if recent_file >= RECENT_FILE_S:
            break
        if abs(iv.mag - mag_now) <= SAME_SPEED:
            recent_wall += iv.wall_s
            recent_file += iv.file_s
    all_file = sum(iv.file_s for iv in intervals)
    anchor = None
    anchor_from = ""
    if all_file >= ANCHOR_MIN_FILE_S:
        norm = sum(iv.wall_s * iv.mag / 100.0 for iv in intervals) / all_file
        anchor, anchor_from = norm * 100.0 / mag_now, "measured"
    elif elapsed_s and elapsed_s > 0:
        done0 = (r0 - r_here) * 60 + (span_s / 2)
        if done0 > 0:
            anchor, anchor_from = elapsed_s / done0, "whole print"

    file_done = (r0 - r_here) * 60
    enough = file_done >= max(MIN_DONE_S, MIN_DONE_FRAC * r0 * 60) or recent_file >= max(MIN_DONE_S, ANCHOR_MIN_FILE_S)
    if not enough:
        return None
    w = min(1.0, recent_file / RECENT_FILE_S) if recent_file > 0 else 0.0
    if anchor is None:
        if recent_file < ANCHOR_MIN_FILE_S:
            return None
        ratio, w = recent_wall / recent_file, 1.0
    elif w > 0:
        ratio = w * (recent_wall / recent_file) + (1 - w) * anchor
    else:
        ratio = anchor
    if not (RATIO_SANE[0] <= ratio <= RATIO_SANE[1]):
        log.debug("layer pace ratio %.2f is out of range on layer %d; keeping the printer's countdown", ratio, layer)
        return None

    # -- where in the current layer ------------------------------------------------------------------------------------
    if in_layer_s is not None and span_s > 0:
        in_layer_file = min(in_layer_s / ratio, span_s * 0.95)
    else:
        in_layer_file = span_s / 2
    remaining = max(0.0, r_here * 60 - in_layer_file) * ratio

    if w >= 0.999:
        how = f"the last {_hours(recent_file * ratio)} of printing ran at {_pct(recent_file and recent_wall / recent_file)}"
    elif anchor_from == "measured" and w > 0:
        how = f"this print has run at {_pct(anchor)} of the file's times, {_pct(recent_wall / recent_file)} lately"
    elif anchor_from == "measured":
        how = f"this print has run at {_pct(anchor)} of the file's times"
    else:
        how = f"{_hours(elapsed_s or 0)} so far against the file's {_hours(file_done)}, {_pct(anchor or ratio)}"
    basis = f"From how fast this print has really gone: {how} of the time the file gave, so the file's " \
            f"{_hours(r_here * 60)} still to go is about {_hours(remaining)}."
    return Estimate(remaining, ratio, basis, w)


class PaceTracker:
    """One printer's measured stretches for its current print. Fed every status reading; cheap per call."""

    def __init__(self, key: tuple[str, str], intervals: list[Interval] | None = None) -> None:
        self.key = key
        self.intervals: list[Interval] = list(intervals or [])
        self.layer: int | None = None
        self.layer_seen_start = False      # did we see this layer begin? Only then is its time measured
        self.in_layer_s = 0.0
        self.mag_s = 0.0                   # sum of speed x printing seconds in this layer
        self.last_at: float | None = None
        self.last_state: str | None = None
        self.dirty = False

    def observe(self, now: float, state: str, layer: int, mag: float, table: dict[int, float]) -> None:
        if self.last_at is not None:
            dt = now - self.last_at
            if dt > GAP_S or dt < 0:
                self.layer_seen_start = False          # we were not watching: this layer's time is unknown
            elif self.last_state == "printing" and state == "printing":
                self.in_layer_s += dt
                self.mag_s += dt * mag
        self.last_at, self.last_state = now, state
        if self.layer is None or layer < self.layer:
            self._start_layer(layer, seen=False)
            return
        if layer > self.layer:
            if self.layer_seen_start and self.layer >= 1 and self.in_layer_s > 0:
                a, b = _r(table, self.layer), _r(table, layer)
                if a is not None and b is not None and a > b:
                    mag_avg = self.mag_s / self.in_layer_s
                    self.intervals.append(Interval(self.layer, layer, self.in_layer_s, (a - b) * 60, mag_avg, now))
                    del self.intervals[:-MAX_INTERVALS]
                    self.dirty = True
            self._start_layer(layer, seen=True)

    def _start_layer(self, layer: int, *, seen: bool) -> None:
        self.layer, self.layer_seen_start = layer, seen
        self.in_layer_s = self.mag_s = 0.0

    def in_layer(self) -> float | None:
        return self.in_layer_s if self.layer_seen_start else None


class LayerPaceEta:
    """The Manager's hook (`Manager.layer_eta`). For a job whose finish time is the printer's own countdown (`eta_method`
    `gcode`, i.e. Bambu), replace it with the pace estimate when there is one. Never raises."""

    KEPT_TTL_S = 60.0

    def __init__(self, kept_path: Callable[[str, str, Any], Any], profiles: Any, *,
                 clock: Callable[[], float] = time.time, state_dir: Path | None = None) -> None:
        self._kept_path = kept_path
        self._profiles = profiles
        self._clock = clock
        self._state_dir = state_dir
        self._trackers: dict[str, PaceTracker] = {}
        self._kept: dict[str, tuple[tuple[str, str], float, Any]] = {}

    def state_dir(self) -> Path:
        if self._state_dir is None:
            from . import paths
            self._state_dir = paths.data_dir() / "layer_pace"
        self._state_dir.mkdir(parents=True, exist_ok=True)
        return self._state_dir

    def __call__(self, pid: str, p: dict[str, Any]) -> None:
        try:
            self._apply(pid, p)
        except Exception:          # an estimate refinement must never hide the printer
            log.exception("layer pace ETA failed for %s", pid)

    def _kept_for(self, pid: str, key: tuple[str, str]) -> Any:
        now = self._clock()
        have = self._kept.get(pid)
        if have and have[0] == key and (have[2] is not None or now - have[1] < self.KEPT_TTL_S):
            return have[2]
        path = self._kept_path(pid, key[0], key[1] or None)
        self._kept[pid] = (key, now, path)
        return path

    def _tracker(self, pid: str, key: tuple[str, str]) -> PaceTracker:
        t = self._trackers.get(pid)
        if t is not None and t.key == key:
            return t
        t = PaceTracker(key, self._load(pid, key))
        self._trackers[pid] = t
        return t

    def _load(self, pid: str, key: tuple[str, str]) -> list[Interval]:
        f = self.state_dir() / f"{pid}.json"
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            log.warning("unreadable layer pace state %s; starting afresh", f)
            return []
        if [doc.get("file"), doc.get("started_at")] != list(key):
            return []
        return [iv for iv in (Interval.from_json(v) for v in doc.get("intervals") or []) if iv is not None]

    def _save(self, pid: str, t: PaceTracker) -> None:
        f = self.state_dir() / f"{pid}.json"
        tmp = f.with_suffix(".part")
        try:
            tmp.write_text(json.dumps({"file": t.key[0], "started_at": t.key[1],
                                       "intervals": [iv.to_json() for iv in t.intervals]}), encoding="utf-8")
            os.replace(tmp, f)
            t.dirty = False
        except OSError:
            log.warning("could not save the layer pace state for %s", pid, exc_info=True)

    def _apply(self, pid: str, p: dict[str, Any]) -> None:
        job = p.get("job")
        state = p.get("state")
        if not isinstance(job, dict) or state not in ("printing", "paused") or job.get("eta_method") != "gcode":
            if state not in ("printing", "paused"):
                self._trackers.pop(pid, None)
            return
        key = (str(job.get("file") or ""), str(job.get("started_at") or ""))
        if not key[0]:
            return
        path = self._kept_for(pid, key)
        profile = self._profiles.get(path) if path else None
        if not profile:
            return
        table = clock_table(profile)
        layer = int(job.get("layer") or 0)
        mag = p.get("speed_factor")
        mag_pct = float(mag) * 100 if isinstance(mag, (int, float)) and not isinstance(mag, bool) and mag > 0 else 100.0
        now = self._clock()
        t = self._tracker(pid, key)
        t.observe(now, str(state), layer, mag_pct, table)
        if t.dirty:
            self._save(pid, t)
        est = estimate(profile, layer=layer, total_layers=job.get("total_layers") or None, mag_now=mag_pct,
                       intervals=t.intervals, in_layer_s=t.in_layer(), elapsed_s=job.get("elapsed_s"))
        if est is None:
            return
        when = datetime.fromtimestamp(now + est.remaining_s, timezone.utc)
        remaining = round(est.remaining_s)
        p["job"] = {**job, "eta_at": iso(when), "eta_str": fmt_eta(when), "remaining_s": remaining,
                    "eta_method": "pace", "eta_basis": est.basis, "eta_sources": ["pace"],
                    "printer_remaining_s": job.get("remaining_s"),
                    "eta_confidence": eta_confidence(float(job.get("progress") or 0.0), remaining, PACE_CONFIDENCE)}
