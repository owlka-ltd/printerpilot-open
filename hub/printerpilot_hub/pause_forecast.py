"""WHEN WILL THE NEXT PLANNED PAUSE (a colour change, an `M0`) ACTUALLY COME? Answered from the LIVE pace.

WHY THIS FILE EXISTS. The user was told the SV08 Max dragon's colour change (an `M600` at 55 mm) would come at 22:30. It came at
about 00:33, over two hours late. The estimate used the print's AVERAGE slowdown against the slicer (1.17x), but the stretch just
before the pause, which included a 0.16 mm fine-layer band, ran at 1.39x, and nothing looked again during the day. This is the
thing that looks again.

THE PRIMARY CLOCK IS `klipper_estimate` (Klipper's own motion planner run over the file), NOT THE RATIO. On the dragon file it said
52.27 h at the byte the Max had reached when the printer's real print clock read 52.26 h, and 52.58 h at the M600, which is when
the pause really came. The live-pace model below stays as (a) the fallback when the estimator is missing or fails, (b) the
cross-check: if the two differ by over ten minutes the user is told once, and (c) what widens the range. The estimator is re-run on
the current byte every five minutes (90 s inside the last half hour) and carried forward on the real print clock in between.

THE LIVE-PACE MODEL, in three pieces.

1. **The file, read once per print** (`PauseScan`). One streamed read finds every planned pause (`M600`, `M601`, `PAUSE`,
   `M0`, `M1`, never inside a comment) with its byte offset, and builds an index of the slicer's own clock: each
   `M73 ... R<minutes>` marker is "the slicer says R minutes remain at this byte". So the slicer's elapsed time at any
   byte is `total - R(byte)`, interpolated between markers. The scan is chunked and the maths is pure so a 400 MB file is
   never held whole.
2. **The pace, measured recently** (`PaceTracker`). The hub notes, every half minute or so, (print clock, byte the printer has
   reached). Mapped through the index that is (print clock, slicer clock). The ratio over the last `RECENT_WINDOW_S` of print
   clock is "how slow is it running NOW". The whole-print average is deliberately not used: it is exactly the number that was
   wrong.
3. **The range** (`forecast`). Central estimate: remaining slicer time to the pause times the recent ratio. Earliest: the
   lower of the recent ratio and the median of past stretches at a similar layer height. Latest: the higher of the recent
   ratio and the WORST past stretch at a similar layer height (the 0.16 mm band is what ran 1.39x, so a recent window
   that happens to sit in coarse layers cannot hide it).

THE CLOCK IS `print_duration`, NOT THE WALL CLOCK. Klipper's `print_duration` excludes pauses, so a ten-minute stop to
change a reel does not read as the print having slowed. The wall-clock time of the pause is `now + remaining print
time`, which holds because a pause only ever happens after the printing in front of it.

WHAT THIS CANNOT DO, said plainly: a file with no `M73 R` markers has no slicer clock to measure against, so it gets NO
forecast (never a guess). Moonraker printers only: Bambu has no readable file. THE THREAT MODEL IS ACCIDENTS. READ-ONLY
towards the printer: one streamed GET of the file the printer already holds, throttled; no command is ever sent.
"""
from __future__ import annotations

import asyncio
import bisect
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

from . import klipper_estimate, paths

log = logging.getLogger("printerpilot.pause_forecast")

#: How much recent print time the pace is measured over. Long enough to ride out a single odd layer, short enough that
#: a stretch of fine layers shows up inside it.
RECENT_WINDOW_S = 45 * 60
#: Under this much print clock in the window, the recent pace is not a measurement and no forecast is made.
MIN_WINDOW_S = 8 * 60
#: A past stretch used for the worst/typical pace at a layer height is this long on the print clock.
SEGMENT_S = 15 * 60
#: Two layer heights this close are "similar" (0.16 vs 0.16 is similar; 0.16 vs 0.20 is not).
SIMILAR_HEIGHT_MM = 0.021
#: Samples closer together than this are one sample.
SAMPLE_GAP_S = 20.0
MAX_SAMPLES = 6000

#: Speaking to the user: tell him this long before the predicted pause, and again if the prediction moves more than this.
TELL_LEAD_S = 60 * 60
TELL_MOVE_S = 20 * 60
#: The estimator and the live pace differing by more than this is itself worth telling him, once per pause.
DRIFT_S = 10 * 60

# One pass over a chunk, in C. Group 1 an `M73` (args in 2), group 3 a planned pause, group 4 a layer height, group 5 a Z.
_LINE_RE = re.compile(
    rb"(?im)^[ \t]*(?:(M73)[ \t]+([^\n;]*)|(M600|M601|PAUSE|M0|M1)(?=[ \t;\r\n]|$)|;[ \t]*HEIGHT:[ \t]*([0-9.]+)"
    rb"|;[ \t]*Z:[ \t]*([0-9.]+))")
_R_RE = re.compile(rb"\bR[ \t]*([0-9]+(?:\.[0-9]+)?)", re.I)

KIND_FOR = {"M600": ("colour_change", "Colour change"), "M601": ("pause", "Pause"), "PAUSE": ("pause", "Pause"),
            "M0": ("pause", "Pause"), "M1": ("pause", "Pause")}


@dataclass
class PlannedPause:
    offset: int
    command: str
    kind: str
    label: str


@dataclass
class PauseScan:
    """What one pass over a file learns. `marks` are (byte offset, slicer seconds elapsed, layer height mm or 0)."""
    pauses: list[PlannedPause] = field(default_factory=list)
    marks: list[tuple[int, float, float]] = field(default_factory=list)
    total_s: float = 0.0
    size: int = 0

    def usable(self) -> bool:
        return len(self.marks) >= 3 and self.total_s > 0

    def slicer_elapsed(self, offset: float) -> float:
        """The slicer's own elapsed seconds at a byte, interpolated. Clamped to the first and last marker."""
        m = self.marks
        if not m:
            return 0.0
        offs = [x[0] for x in m]
        i = bisect.bisect_right(offs, offset)
        if i <= 0:
            return m[0][1]
        if i >= len(m):
            return m[-1][1]
        (o0, s0, _), (o1, s1, _) = m[i - 1], m[i]
        if o1 <= o0:
            return s1
        return s0 + (s1 - s0) * (offset - o0) / (o1 - o0)

    def height_at(self, offset: float) -> float:
        m = self.marks
        if not m:
            return 0.0
        i = bisect.bisect_right([x[0] for x in m], offset)
        return m[max(0, min(len(m) - 1, i - 1))][2]


class PauseScanner:
    """Feed it the file in order, in any chunking. `feed` is synchronous and CPU-bound (run it in a thread)."""

    def __init__(self) -> None:
        self._carry = b""
        self._base = 0           # byte offset of the first byte of `_carry`
        self._r_first: float | None = None
        self._height = 0.0
        self._saw_height = False
        self._last_z = 0.0
        self._last_r: float | None = None
        self.scan = PauseScan()

    def feed(self, chunk: bytes) -> None:
        data = self._carry + chunk
        cut = data.rfind(b"\n")
        if cut < 0:
            self._carry = data
            return
        body, self._carry = data[:cut + 1], data[cut + 1:]
        self._consume(body, self._base)
        self._base += len(body)

    def finish(self) -> PauseScan:
        if self._carry:
            self._consume(self._carry, self._base)
            self._base += len(self._carry)
            self._carry = b""
        self.scan.size = self._base
        return self.scan

    def _consume(self, body: bytes, base: int) -> None:
        sc = self.scan
        for m in _LINE_RE.finditer(body):
            off = base + m.start()
            if m.group(1):
                r = _R_RE.search(m.group(2))
                if not r:
                    continue
                rem = float(r.group(1)) * 60.0
                if self._r_first is None:
                    self._r_first = rem
                    sc.total_s = rem
                elif rem > sc.total_s:
                    sc.total_s = rem
                if rem != self._last_r:      # one mark per change of the minute counter: the step edges
                    self._last_r = rem
                    sc.marks.append((off, (self._r_first or rem) - rem, self._height))
            elif m.group(3):
                cmd = m.group(3).decode().upper()
                kind, label = KIND_FOR[cmd]
                sc.pauses.append(PlannedPause(off, cmd, kind, label))
            elif m.group(4):
                try:
                    self._height, self._saw_height = float(m.group(4)), True
                except ValueError:
                    pass
            elif m.group(5) and not self._saw_height:
                try:
                    z = float(m.group(5))
                except ValueError:
                    continue
                if z > self._last_z:
                    self._height = round(z - self._last_z, 3)
                self._last_z = z


def scan_bytes(data: bytes, chunk: int = 1 << 20) -> PauseScan:
    """Whole-buffer convenience for tests and small files; the live path streams through `PauseScanner`."""
    s = PauseScanner()
    for i in range(0, len(data), chunk):
        s.feed(data[i:i + chunk])
    return s.finish()


# --------------------------------------------------------------------------------------------------------------------
# The pace
# --------------------------------------------------------------------------------------------------------------------

@dataclass
class Forecast:
    pause: PlannedPause
    at: float                # epoch seconds, predicted
    earliest: float
    latest: float
    ratio: float | None      # recent print-seconds per slicer-second (live-pace basis; None when only the estimator spoke)
    ratio_low: float | None
    ratio_high: float | None
    whole_print_ratio: float | None
    window_s: float
    slicer_ahead_s: float
    basis: str = "live pace"          # "estimator" (klipper_estimator over the file) or "live pace"
    live_at: float | None = None      # what the live-pace method says, kept as a cross-check
    disagree_s: float = 0.0           # |estimator - live pace|, when both exist


def _segments(scan: PauseScan, samples: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Past stretches of `SEGMENT_S` of print clock, as (ratio, layer height). `samples` are (print clock, byte)."""
    out: list[tuple[float, float]] = []
    if len(samples) < 2:
        return out
    start = 0
    for i in range(1, len(samples)):
        if samples[i][0] - samples[start][0] >= SEGMENT_S:
            d_pd = samples[i][0] - samples[start][0]
            d_sl = scan.slicer_elapsed(samples[i][1]) - scan.slicer_elapsed(samples[start][1])
            hs = {h for (o, _, h) in scan.marks if samples[start][1] <= o <= samples[i][1] and h > 0}
            hs.add(scan.height_at(samples[start][1]))
            # A stretch that crosses from one layer height to another says nothing clean about either: skipped.
            if d_sl > 30 and max(hs) - min(hs) <= SIMILAR_HEIGHT_MM:
                out.append((d_pd / d_sl, scan.height_at((samples[i][1] + samples[start][1]) / 2)))
            start = i
    return out


def forecast(scan: PauseScan, samples: list[tuple[float, float]], position: int, now: float) -> Forecast | None:
    """The next planned pause AHEAD of `position`, or None when there is none or the pace cannot be measured.

    `samples` are (print clock seconds, file byte) oldest first, the last one being NOW. Pure."""
    if not scan.usable() or len(samples) < 2:
        return None
    ahead = [p for p in scan.pauses if p.offset > position + 1]
    if not ahead:
        return None
    nxt = ahead[0]
    pd_now = samples[-1][0]
    win = [s for s in samples if s[0] >= pd_now - RECENT_WINDOW_S]
    if len(win) < 2 or win[-1][0] - win[0][0] < MIN_WINDOW_S:
        return None
    d_sl = scan.slicer_elapsed(win[-1][1]) - scan.slicer_elapsed(win[0][1])
    d_pd = win[-1][0] - win[0][0]
    if d_sl < 30:
        return None
    recent = d_pd / d_sl
    now_sl = scan.slicer_elapsed(position)
    ahead_s = max(0.0, scan.slicer_elapsed(nxt.offset) - now_sl)
    # Layer heights between here and the pause: only past stretches at these heights say anything about them.
    heights = {round(h, 3) for (o, _, h) in scan.marks if position <= o <= nxt.offset and h > 0}
    h_here = scan.height_at(position)
    if h_here > 0:
        heights.add(round(h_here, 3))
    segs = _segments(scan, samples)
    similar = [r for (r, h) in segs if h > 0 and any(abs(h - x) <= SIMILAR_HEIGHT_MM for x in heights)]
    low = min([recent, *( [sorted(similar)[len(similar) // 2]] if similar else [] )])
    high = max([recent, *similar])
    total_sl = scan.slicer_elapsed(samples[-1][1]) - scan.slicer_elapsed(samples[0][1])
    whole = (pd_now - samples[0][0]) / total_sl if total_sl > 30 else None
    return Forecast(pause=nxt, at=now + ahead_s * recent, earliest=now + ahead_s * low, latest=now + ahead_s * high,
                    ratio=recent, ratio_low=low, ratio_high=high, whole_print_ratio=whole, window_s=d_pd,
                    slicer_ahead_s=ahead_s, live_at=now + ahead_s * recent)


def _clock(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).astimezone().strftime("%H:%M")


def estimated(pause: PlannedPause, remaining_s: float, now: float, live: Forecast | None) -> Forecast:
    """THE PRIMARY FORECAST: the estimator's remaining print time to the pause. The live-pace forecast, when there is one,
    is the cross-check: it widens the range and, if the two differ by over `DRIFT_S`, raises `disagree_s`."""
    remaining_s = max(0.0, remaining_s)
    at = now + remaining_s
    margin = max(5 * 60.0, 0.03 * remaining_s)
    lo, hi = at - margin, at + margin
    dis = 0.0
    if live is not None:
        lo, hi = min(lo, live.at), max(hi, live.at)
        dis = abs(live.at - at)
    return Forecast(pause=pause, at=at, earliest=lo, latest=hi, ratio=live.ratio if live else None,
                    ratio_low=live.ratio_low if live else None, ratio_high=live.ratio_high if live else None,
                    whole_print_ratio=live.whole_print_ratio if live else None, window_s=live.window_s if live else 0.0,
                    slicer_ahead_s=live.slicer_ahead_s if live else 0.0, basis="estimator",
                    live_at=live.live_at if live and live.live_at else (live.at if live else None), disagree_s=dis)


def describe(fc: Forecast, now: float) -> str:
    """The sentence for the app and the notice. Says the time, the range, and WHY it can be trusted or not."""
    days = (datetime.fromtimestamp(fc.at).date() - datetime.fromtimestamp(now).date()).days
    when = _clock(fc.at) + (" tomorrow" if days == 1 else f" in {days} days" if days > 1 else "")
    rng = ""
    if abs(fc.latest - fc.earliest) >= 10 * 60:
        rng = f", most likely between {_clock(fc.earliest)} and {_clock(fc.latest)}"
    text = f"{fc.pause.label} expected about {when}{rng}."
    if fc.basis == "estimator":
        text += " Worked out from the printer's own speed and acceleration limits over the rest of the file."
        if fc.disagree_s > DRIFT_S and fc.live_at:
            text += f" The print's recent pace says {_clock(fc.live_at)}, so treat the time as less certain."
    elif fc.ratio:
        text += f" Printing at {fc.ratio:.2f}x the slicer's time over the last {round(fc.window_s / 60)} minutes."
    return text


def payload(fc: Forecast, now: float) -> dict[str, Any]:
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return {"kind": fc.pause.kind, "label": fc.pause.label, "command": fc.pause.command, "offset": fc.pause.offset,
            "at": iso(fc.at), "earliest": iso(fc.earliest), "latest": iso(fc.latest),
            "in_s": max(0, round(fc.at - now)), "basis": fc.basis,
            "pace_ratio": round(fc.ratio, 3) if fc.ratio else None,
            "pace_ratio_range": [round(fc.ratio_low, 3), round(fc.ratio_high, 3)] if fc.ratio_low else None,
            "whole_print_ratio": round(fc.whole_print_ratio, 3) if fc.whole_print_ratio else None,
            "live_pace_at": iso(fc.live_at) if fc.live_at else None, "disagree_s": round(fc.disagree_s),
            "text": describe(fc, now)}


def should_tell(at: float, offset: int, now: float, told: dict[str, Any] | None) -> bool:
    """The user hears about a pause once it is within `TELL_LEAD_S`, then again whenever the prediction has moved by more than
    `TELL_MOVE_S` from what he was last told. `told` is {"offset", "at"} of the last notice for this print."""
    if told is None or told.get("offset") != offset:
        return at - now <= TELL_LEAD_S
    return abs(at - told["at"]) > TELL_MOVE_S


# --------------------------------------------------------------------------------------------------------------------
# The live part: one scan per print, one sample per half minute, the estimator refreshed every few minutes
# --------------------------------------------------------------------------------------------------------------------

StreamFn = Callable[[], AsyncIterator[bytes]]


@dataclass
class _Est:
    file: str
    e_pause: dict[int, float] = field(default_factory=dict)    # pause offset -> estimator seconds up to it
    pos: int = 0
    pd: float = 0.0
    e_now: float = 0.0                                         # estimator seconds up to `pos`
    error: str | None = None


class PauseForecaster:
    """Held by the manager. `observe(pid, printer)` is called with every served printer dict and is cheap and
    synchronous; the file scan and the estimator runs are background tasks. It never blocks a read and sends nothing."""

    RETRY_S = 10 * 60
    THROTTLE_EVERY = 4 << 20
    THROTTLE_SLEEP_S = 0.2     # about 20 MB/s at most: this runs against a printer that is busy printing
    POLL_S = 2.0
    EST_REFRESH_S = 5 * 60
    EST_REFRESH_NEAR_S = 90    # when the pause is under half an hour away

    def __init__(self, stream_for: Callable[[str], StreamFn | None], clock: Callable[[], float] = time.time,
                 settings_for: Callable[[str], Callable[[], Awaitable[dict[str, Any]]] | None] | None = None,
                 estimator: Callable[[], str | None] = klipper_estimate.find_binary,
                 cache_dir: Path | None = None) -> None:
        self._stream_for = stream_for
        self._clock = clock
        self._settings_for = settings_for
        self._estimator = estimator
        self._cache_dir = cache_dir
        self._scans: dict[str, tuple[str, PauseScan | None]] = {}   # pid -> (file, scan; None while unreadable)
        self._busy: dict[str, asyncio.Task] = {}
        self._est_task: dict[str, asyncio.Task] = {}
        self._est: dict[str, _Est] = {}
        self._latest: dict[str, tuple[int, float, str]] = {}        # pid -> (file position, print clock, state)
        self._failed_at: dict[str, tuple[str, float]] = {}
        self._samples: dict[str, tuple[str, list[tuple[float, float]]]] = {}
        self._last: dict[str, Forecast | None] = {}
        self._swept = False
        self._kept_files: set[str] = set()         # printers that may have files in the cache folder

    def _sweep(self) -> None:
        """Once, at the first reading after a start: any copy of a file left by a crashed hub or a removed printer."""
        self._swept = True
        try:
            for f in self.cache_dir().iterdir():
                if f.is_file():
                    f.unlink()
        except OSError:
            log.warning("could not sweep the pause forecast cache", exc_info=True)

    def cache_dir(self) -> Path:
        d = self._cache_dir or (paths.data_dir() / "pause_forecast")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def observe(self, pid: str, p: dict[str, Any]) -> dict[str, Any] | None:
        """Record this reading and return the `next_pause` payload (or None). Never raises."""
        try:
            return self._observe(pid, p)
        except Exception:      # a forecast is a nicety; it must never hide the printer
            log.exception("pause forecast failed for %s", pid)
            return None

    def _observe(self, pid: str, p: dict[str, Any]) -> dict[str, Any] | None:
        if not self._swept:
            self._sweep()
        job = p.get("job") if isinstance(p.get("job"), dict) else None
        if p.get("state") not in ("printing", "paused") or not job or not job.get("file"):
            self._forget(pid)
            return None
        fname = str(job["file"])
        pos, pd = p.get("file_position"), job.get("print_duration_s")
        if not isinstance(pos, int) or isinstance(pos, bool) or not isinstance(pd, (int, float)):
            return None
        now = self._clock()
        have = self._scans.get(pid)
        if have is None or have[0] != fname:
            self._forget(pid)
            self._start_scan(pid, fname, now, p.get("file_size"))
            return None
        scan = have[1]
        self._latest[pid] = (pos, float(pd), str(p.get("state")))
        f, samples = self._samples.get(pid, (fname, []))
        if f != fname or (samples and pd < samples[-1][0] - 1):   # a new run of the same file: the old clock is another print
            samples = []
        if not samples or pd - samples[-1][0] >= SAMPLE_GAP_S:
            samples.append((float(pd), float(pos)))
            if len(samples) > MAX_SAMPLES:
                del samples[:len(samples) - MAX_SAMPLES]
        self._samples[pid] = (fname, samples)
        if scan is None or p.get("state") != "printing":
            return None      # paused: the pause is happening (or something else stopped it); the old forecast is spent
        live = forecast(scan, samples, pos, now)
        fc = live
        est = self._est.get(pid)
        if est is not None and est.file == fname and est.error is None:
            nxt = next((q for q in scan.pauses if q.offset > pos + 1), None)
            if nxt is not None and nxt.offset in est.e_pause:
                done = est.e_now + max(0.0, float(pd) - est.pd)       # the estimator's clock, carried on by the print clock
                fc = estimated(nxt, est.e_pause[nxt.offset] - done, now, live if live and live.pause is nxt else None)
        self._last[pid] = fc
        return payload(fc, now) if fc else None

    #: A paused print whose file position is within this many bytes of a planned pause's offset, or that stopped inside the
    #: last forecast's window (widened by `NEAR_SLACK_S` each side), paused FOR that planned pause. The position window is
    #: lopsided because Klipper reports the position of the line it has read up to, which is at or just past the M600.
    NEAR_BEFORE_B = 64 * 1024
    NEAR_AFTER_B = 256 * 1024
    NEAR_SLACK_S = 10 * 60

    def expected_pause(self, pid: str, position: Any = None, now: float | None = None) -> dict[str, Any] | None:
        """Was the pause this printer is in the planned one (the slicer's M600 / M0)? `{kind, label, command, offset}` of the
        planned pause it matches, or None. Read-only and cheap; never raises.

        Two independent witnesses, either is enough: the printer's file position sits at a planned pause in the scanned
        file (works after a hub restart mid-pause), or the pause landed inside the window the last forecast gave. A
        pause with neither, a clog or a run-out or a button, is not labelled a colour change."""
        try:
            have = self._scans.get(pid)
            scan = have[1] if have else None
            if scan is not None and isinstance(position, int) and not isinstance(position, bool):
                for q in scan.pauses:
                    if q.offset - self.NEAR_BEFORE_B <= position <= q.offset + self.NEAR_AFTER_B:
                        return {"kind": q.kind, "label": q.label, "command": q.command, "offset": q.offset}
            fc = self._last.get(pid)
            t = self._clock() if now is None else now
            if fc is not None and fc.earliest - self.NEAR_SLACK_S <= t <= fc.latest + self.NEAR_SLACK_S:
                q = fc.pause
                return {"kind": q.kind, "label": q.label, "command": q.command, "offset": q.offset}
        except Exception:      # a label is a nicety; it must never hide the printer
            log.exception("expected_pause failed for %s", pid)
        return None

    def _forget(self, pid: str) -> None:
        self._scans.pop(pid, None)
        self._samples.pop(pid, None)
        self._last.pop(pid, None)
        self._est.pop(pid, None)
        self._latest.pop(pid, None)
        for d in (self._busy, self._est_task):
            t = d.pop(pid, None)
            if t is not None:
                t.cancel()
        self._drop_cache(pid)

    def _cache_path(self, pid: str, suffix: str) -> str:
        return str(self.cache_dir() / f"{pid}.{suffix}")

    def _drop_cache(self, pid: str) -> None:
        """Called on every reading of a printer that is not printing, so it touches the disk only when a scan has written
        there since. Kept on the list until a pass finds nothing: a cancelled run's thread can write one more file."""
        if pid not in self._kept_files:
            return
        found = False
        for suffix in ("gcode", "cfg.json", "cut.gcode"):
            try:
                os.unlink(self._cache_path(pid, suffix))
                found = True
            except FileNotFoundError:
                pass
            except OSError:
                found = True                       # still there: try again at the next reading
        if not found:
            self._kept_files.discard(pid)

    def _start_scan(self, pid: str, fname: str, now: float, size: Any = None) -> None:
        if pid in self._busy and not self._busy[pid].done():
            return
        failed = self._failed_at.get(pid)
        if failed and failed[0] == fname and now - failed[1] < self.RETRY_S:
            return
        stream = self._stream_for(pid)
        if stream is None:                       # not a printer whose file we can read: nothing to forecast, say nothing
            self._scans[pid] = (fname, None)
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        keep = False
        if self._estimator() and self._settings_for is not None:
            try:       # a copy of the file is kept for the estimator: only if the disk plainly has room for two of them
                keep = isinstance(size, int) and shutil.disk_usage(self.cache_dir()).free > 2.2 * size + (2 << 30)
            except OSError:
                keep = False
        self._busy[pid] = loop.create_task(self._scan(pid, fname, stream, keep))

    async def _scan(self, pid: str, fname: str, stream: StreamFn, keep: bool) -> None:
        sc = PauseScanner()
        sent = 0
        if keep:
            self._kept_files.add(pid)
        out = open(self._cache_path(pid, "gcode"), "wb") if keep else None
        try:
            async for chunk in stream():
                await asyncio.to_thread(sc.feed, chunk)
                if out is not None:
                    await asyncio.to_thread(out.write, chunk)
                sent += len(chunk)
                if sent >= self.THROTTLE_EVERY:
                    sent = 0
                    await asyncio.sleep(self.THROTTLE_SLEEP_S)
            result = sc.finish()
            useful = result.usable() and bool(result.pauses)
            self._scans[pid] = (fname, result if useful else None)
            log.info("pause scan of %s for %s: %d planned pauses, %d markers", fname, pid, len(result.pauses),
                     len(result.marks))
            if out is not None:
                out.close()
                out = None
                if useful:
                    self._start_est(pid, fname, result)
                else:
                    self._drop_cache(pid)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("pause scan of %s for %s failed: %s", fname, pid, e)
            self._failed_at[pid] = (fname, self._clock())
            self._drop_cache(pid)
        finally:
            if out is not None:
                out.close()
            if self._busy.get(pid) is asyncio.current_task():
                self._busy.pop(pid, None)

    def _start_est(self, pid: str, fname: str, scan: PauseScan) -> None:
        if pid in self._est_task or not os.path.exists(self._cache_path(pid, "gcode")):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._est_task[pid] = loop.create_task(self._est_loop(pid, fname, scan))

    async def _est_loop(self, pid: str, fname: str, scan: PauseScan) -> None:
        """Ask the estimator how long the file takes up to the current byte and up to the next pause, again every few
        minutes (it is the pace of the print that drifts, and the estimate is re-based on the real print clock each time)."""
        binary = self._estimator()
        est = _Est(file=fname)
        try:
            src, cut = self._cache_path(pid, "gcode"), self._cache_path(pid, "cut.gcode")
            settings = await self._settings_for(pid)()
            cfg = klipper_estimate.config_from_settings(settings or {})
            if cfg is None or binary is None:
                raise RuntimeError("the printer's motion limits are not readable")
            cfg_path = self._cache_path(pid, "cfg.json")
            await asyncio.to_thread(lambda: open(cfg_path, "w").write(json.dumps(cfg)))
            while self._scans.get(pid, ("",))[0] == fname:
                latest = self._latest.get(pid)
                if latest is None or latest[2] != "printing":
                    await asyncio.sleep(self.POLL_S)
                    continue
                pos, pd, _ = latest
                nxt = next((q for q in scan.pauses if q.offset > pos + 1), None)
                if nxt is None:
                    return
                if nxt.offset not in est.e_pause:
                    est.e_pause[nxt.offset] = await klipper_estimate.time_at(binary, cfg_path, src, nxt.offset, cut)
                e_now = await klipper_estimate.time_at(binary, cfg_path, src, pos, cut) if pos > 1024 else 0.0
                est.pos, est.pd, est.e_now, est.error = pos, pd, e_now, None
                self._est[pid] = est
                near = est.e_pause[nxt.offset] - e_now < 30 * 60
                await asyncio.sleep(self.EST_REFRESH_NEAR_S if near else self.EST_REFRESH_S)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            est.error = str(e)
            self._est[pid] = est         # live pace carries on, alone
            log.warning("pause estimate for %s failed (live pace is used instead): %s", pid, e)
        finally:
            if self._est_task.get(pid) is asyncio.current_task():
                self._est_task.pop(pid, None)
