"""THE JOB FILE, LAYER BY LAYER: how complex each layer is, and how long the slicer said it would take. For EVERY printer.

WHY THIS FILE EXISTS. The printer page's "Layer complexity" and "Speed profile" charts (iOS `PrinterCharts.swift`, the Mac's
printer detail) draw `speed_graph` from `GET /v1/printers/<id>/analytics`. Previously, the only source of that graph was the
old SV08 speed daemon (`sv08-print-tools/gcode_profile.py`, which wrote `gcode_profile.json` into Moonraker's config
folder), so the H3C, the A1, the U1 and any Klipper printer without that daemon never had either chart. The hub keeps its
own copy of every job file (`print_files.py`), so it now works the graph out itself from that copy.

WHAT `alpha` MEANS, matched to the daemon so the existing charts draw unchanged. Per layer, over the EXTRUDING moves only:

    alpha = (v^2 - jv^2) / (a * d)

  v   the harmonic-mean feedrate (distance / sum of distance/feedrate), mm/s
  jv  the effective junction speed: from the 25th percentile of the turn angle between consecutive extrusion moves,
      mapped between the corner speed and v exactly as the daemon's `sample_junction_velocity` does
  a   the mean acceleration the file itself asks for on those moves (`M204 S`/`P`, `SET_VELOCITY_LIMIT ACCEL=`)
  d   the mean extrusion segment length, mm

capped at 20. Low alpha: long straight moves, where printing faster really is faster. High alpha: short, twisty moves
that spend their time accelerating. `optimal_speed_pct` is the daemon's own `max(round(min(1/sqrt(alpha), 10) * 100), 50)`.

DIFFERENCES FROM THE DAEMON, said plainly:
  * The corner speed comes from the FILE (`SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=`, or Marlin/Bambu jerk
    `M205 X`), default 5 mm/s (Klipper's own default). The daemon read the SV08's printer.cfg; the hub has no config
    for a Bambu printer, so the file is the only honest source for every printer alike.
  * Acceleration is the file's per-feature value, not capped by the printer's maximum (unknown for a Bambu).
    A FILE THAT NEVER SETS AN ACCELERATION GETS NO ALPHA AT ALL: inventing one would invent the chart.
  * Arcs (`G2`/`G3`, which Bambu Studio writes by the hundred thousand) are measured along the arc; the daemon only
    read `G0`/`G1`. A move counts as extruding only if it pushes filament forward (relative `E>0` or absolute E rising);
    the daemon counted any `E`, so a wipe (which retracts while moving) was "extrusion" there and is not here.
  * The turn-angle percentile is read from a fixed 64-bin histogram per layer instead of a random 1,000-sample
    reservoir: the same answer to within a bin, but the same answer every time, and bounded memory.

THE SLICER'S CLOCK, for the Bambu pace ETA (`layer_pace.py`). Every `M73 P.. R<minutes>` is "R minutes left at this
point"; the value standing when a layer starts is that layer's `r_min`. Layers are numbered by `M73 L<n>` when the file
carries it (Bambu: it is what the printer's `layer_num` reports), else by counting `;LAYER_CHANGE` / `; CHANGE_LAYER`
comments from 1 (Orca / Klipper: what `print_stats.info.current_layer` counts).

COST. One streamed pass, never the whole file in memory: a 350 MB H3C plate is about a million moves a minute of
Python. So it runs in a SEPARATE PROCESS (`python -m printerpilot_hub.layer_profile <file> <out.json>`), never in the
hub's own: a thread would hold the GIL against every phone request for that minute. The result is a few hundred KB of
JSON cached on disk by (path, size, mtime), so each file is read once, ever. READ-ONLY: the job file is opened for
reading and nothing is sent to any printer.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import sys
import time
import zipfile
from pathlib import Path
from typing import IO, Any, Callable, Iterable

from . import hostos

log = logging.getLogger("printerpilot.layer_profile")

SCHEMA = 1
DEFAULT_CORNER_V = 5.0        # Klipper's own square_corner_velocity default, mm/s
ALPHA_CAP = 20.0
COS_BINS = 64
CHUNK = 1 << 20


def _num(tok: bytes) -> float | None:
    try:
        v = float(tok)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def junction_velocity(hist: list[int], scv: float, avg_feed: float) -> float:
    """The daemon's `sample_junction_velocity`, from a cos(theta) histogram instead of a sorted sample. Fewer than 5
    turns is "not enough data": the corner speed itself."""
    n = sum(hist)
    if n < 5:
        return scv
    want, seen, cos_p25 = n // 4, 0, 1.0
    for i, c in enumerate(hist):
        seen += c
        if seen > want:
            cos_p25 = -1.0 + (i + 0.5) * 2.0 / COS_BINS
            break
    jv = scv + (avg_feed - scv) * cos_p25 if cos_p25 >= 0 else scv * (1.0 + cos_p25)
    return max(0.5, min(jv, avg_feed))


def layer_alpha(avg_seg: float, avg_feed: float, accel: float, jv: float) -> float:
    """The daemon's `layer_alpha_from_geometry`, unchanged: (v^2 - jv^2) / (a * d), capped at 20; 1.0 when undefined."""
    if avg_seg > 0.01 and avg_feed > 0 and accel > 0:
        v_sq = avg_feed ** 2
        jv_sq = min(jv, avg_feed) ** 2
        return min(max(0.001, v_sq - jv_sq) / (accel * avg_seg), ALPHA_CAP)
    return 1.0


def optimal_speed_pct(alpha: float) -> int:
    """The daemon's figure: `max(round(min(1/sqrt(alpha), 10) * 100), 50)`."""
    opt = 10.0 if alpha <= 0.001 else min(1.0 / math.sqrt(alpha), 10.0)
    return max(round(opt * 100), 50)


class _Layer:
    __slots__ = ("key", "r_min", "segs", "dist", "cruise", "accel_sum", "hist")

    def __init__(self, key: int, r_min: float | None) -> None:
        self.key, self.r_min = key, r_min
        self.segs, self.dist, self.cruise, self.accel_sum = 0, 0.0, 0.0, 0.0
        self.hist = [0] * COS_BINS


class LayerScanner:
    """Feed it the file in chunks of any size; `finish()` returns the profile dict. Pure: no I/O of its own."""

    def __init__(self) -> None:
        self._tail = b""
        self.x = self.y = 0.0
        self.e_abs = 0.0
        self.relative_e = True        # Orca and Bambu both write M83; M82 switches
        self.absolute_xy = True
        self.feed = 50.0              # mm/s
        self.accel: float | None = None
        self.accel_seen = False
        self.scv: float | None = None
        self.r_now: float | None = None
        self.r_first: float | None = None
        self.m73_layers = False
        self.comment_layers = 0
        self.layers: list[_Layer] = []
        self.cur: _Layer | None = None
        self.prev_dir: tuple[float, float] | None = None

    # ---- feeding --------------------------------------------------------------------------------------------------
    def feed_bytes(self, chunk: bytes) -> None:
        data = self._tail + chunk
        cut = data.rfind(b"\n") + 1
        self._tail = data[cut:]
        for line in data[:cut].split(b"\n"):
            self._line(line)

    def _new_layer(self, key: int) -> None:
        self.cur = _Layer(key, self.r_now)
        self.layers.append(self.cur)
        self.prev_dir = None

    def _line(self, raw: bytes) -> None:
        if not raw:
            return
        c0 = raw[:1]
        if c0 == b";":
            body = raw[1:].lstrip()
            if body.startswith(b"LAYER_CHANGE") or body.startswith(b"CHANGE_LAYER"):
                self.comment_layers += 1
                if not self.m73_layers:
                    self._new_layer(self.comment_layers)
            return
        if c0 not in (b"G", b"M", b"S", b"g", b"m"):
            return
        semi = raw.find(b";")
        if semi >= 0:
            raw = raw[:semi]
        parts = raw.split()
        if not parts:
            return
        cmd = parts[0].upper()
        if cmd in (b"G1", b"G0", b"G2", b"G3"):
            self._move(cmd, parts)
        elif cmd == b"M73":
            self._m73(parts)
        elif cmd == b"M204":
            got: dict[bytes, float] = {}
            for p in parts[1:]:
                v = _num(p[1:])
                if v is not None:
                    got[p[:1].upper()] = v
            a = got.get(b"S", got.get(b"P"))
            if a and a > 0:
                self.accel, self.accel_seen = a, True
        elif cmd == b"M205":
            for p in parts[1:]:
                if p[:1].upper() == b"X":
                    v = _num(p[1:])
                    if v and v > 0:
                        self.scv = v
        elif cmd == b"SET_VELOCITY_LIMIT":
            for p in parts[1:]:
                k, _, v = p.partition(b"=")
                n = _num(v)
                if n is None or n <= 0:
                    continue
                if k.upper() == b"ACCEL":
                    self.accel, self.accel_seen = n, True
                elif k.upper() == b"SQUARE_CORNER_VELOCITY":
                    self.scv = n
        elif cmd == b"M82":
            self.relative_e = False
        elif cmd == b"M83":
            self.relative_e = True
        elif cmd == b"G90":
            self.absolute_xy = True
        elif cmd == b"G91":
            self.absolute_xy = False
        elif cmd == b"G92":
            for p in parts[1:]:
                if p[:1].upper() == b"E":
                    v = _num(p[1:])
                    if v is not None:
                        self.e_abs = v

    def _m73(self, parts: list[bytes]) -> None:
        for p in parts[1:]:
            k = p[:1].upper()
            if k == b"R":
                v = _num(p[1:])
                if v is not None and v >= 0:
                    self.r_now = v
                    if self.r_first is None:
                        self.r_first = v
            elif k == b"L":
                v = _num(p[1:])
                if v is None:
                    continue
                n = int(v)
                if not self.m73_layers:
                    # The first `M73 L`: the file numbers its own layers. Whatever the comments opened so far was the same
                    # layer (Bambu writes `; CHANGE_LAYER` a few lines before `M73 L1`), so relabel it rather than add one.
                    self.m73_layers = True
                    if self.cur is not None and self.cur.segs == 0:
                        self.cur.key = n
                        continue
                if self.cur is None or self.cur.key != n:
                    self._new_layer(n)

    def _move(self, cmd: bytes, parts: list[bytes]) -> None:
        x, y = self.x, self.y
        e = None
        i = j = None
        for p in parts[1:]:
            k = p[:1].upper()
            v = _num(p[1:])
            if v is None:
                continue
            if k == b"X":
                x = v if self.absolute_xy else self.x + v
            elif k == b"Y":
                y = v if self.absolute_xy else self.y + v
            elif k == b"E":
                e = v
            elif k == b"F":
                if v > 0:
                    self.feed = v / 60.0
            elif k == b"I":
                i = v
            elif k == b"J":
                j = v
        dx, dy = x - self.x, y - self.y
        if cmd in (b"G2", b"G3") and (i is not None or j is not None):
            dist = _arc_length(self.x, self.y, x, y, i or 0.0, j or 0.0, cmd == b"G2")
        else:
            dist = math.hypot(dx, dy)
        sx, sy = self.x, self.y
        self.x, self.y = x, y
        extruding = False
        if e is not None:
            if self.relative_e:
                extruding = e > 0
            else:
                extruding = e > self.e_abs
                self.e_abs = e
        if not extruding or dist < 0.001:
            if dist >= 0.001:
                self.prev_dir = None      # a travel breaks the chain of turns, as in the daemon (it only paired extrusions)
            return
        if self.cur is None:
            self._new_layer(0)            # before the first layer marker (the purge line): not a layer, dropped by finish()
        lay = self.cur
        assert lay is not None
        lay.segs += 1
        lay.dist += dist
        lay.cruise += dist / self.feed
        lay.accel_sum += self.accel if self.accel else 0.0
        chord = math.hypot(x - sx, y - sy)
        if chord > 0.001:
            d = ((x - sx) / chord, (y - sy) / chord)
            if self.prev_dir is not None:
                c = max(-1.0, min(1.0, self.prev_dir[0] * d[0] + self.prev_dir[1] * d[1]))
                lay.hist[min(COS_BINS - 1, int((c + 1.0) * COS_BINS / 2.0))] += 1
            self.prev_dir = d

    # ---- result ---------------------------------------------------------------------------------------------------
    def finish(self) -> dict[str, Any]:
        if self._tail:
            self._line(self._tail)
            self._tail = b""
        scv = self.scv or DEFAULT_CORNER_V
        merged: dict[int, _Layer] = {}
        for lay in self.layers:
            if lay.key <= 0:
                continue
            have = merged.get(lay.key)
            if have is None:
                merged[lay.key] = lay
            else:                                   # the same layer number twice: one layer
                have.segs += lay.segs
                have.dist += lay.dist
                have.cruise += lay.cruise
                have.accel_sum += lay.accel_sum
                have.hist = [a + b for a, b in zip(have.hist, lay.hist)]
        rows = []
        for key in sorted(merged):
            lay = merged[key]
            row: dict[str, Any] = {"layer": key, "r_min": lay.r_min}
            if self.accel_seen and lay.segs > 0 and lay.accel_sum > 0:
                avg_seg = lay.dist / lay.segs
                avg_feed = lay.dist / lay.cruise if lay.cruise > 0.001 else self.feed
                accel = lay.accel_sum / lay.segs
                a = layer_alpha(avg_seg, avg_feed, accel, junction_velocity(lay.hist, scv, avg_feed))
                row["alpha"] = round(a, 4)
                row["optimal_speed_pct"] = optimal_speed_pct(a)
            rows.append(row)
        return {"schema": SCHEMA, "layers": rows, "total_r_min": self.r_first,
                "layer_numbers": "m73" if self.m73_layers else "comments",
                "has_alpha": any("alpha" in r for r in rows),
                "has_clock": any(r["r_min"] is not None for r in rows)}


def _arc_length(x0: float, y0: float, x1: float, y1: float, i: float, j: float, clockwise: bool) -> float:
    cx, cy = x0 + i, y0 + j
    r = math.hypot(i, j)
    if r < 1e-6:
        return math.hypot(x1 - x0, y1 - y0)
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    sweep = a0 - a1 if clockwise else a1 - a0
    if sweep <= 1e-9:
        sweep += 2 * math.pi            # a start equal to the end is a full circle, as in G-code
    return r * sweep


# ---- reading a file ----------------------------------------------------------------------------------------------------
def _plate_member(z: zipfile.ZipFile) -> str | None:
    names = [n for n in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.gcode", n)]
    if "Metadata/plate_1.gcode" in names:
        return "Metadata/plate_1.gcode"
    return names[0] if len(names) == 1 else None


def open_gcode(path: Path) -> IO[bytes]:
    """The G-code a job file prints, as a binary stream: the file itself, or a sliced 3MF's plate (streamed out of the
    archive, never extracted). Raises ValueError for a 3MF with no single plate G-code."""
    if zipfile.is_zipfile(path):
        z = zipfile.ZipFile(path)
        member = _plate_member(z)
        if member is None:
            z.close()
            raise ValueError("this 3MF holds no single plate G-code")
        return z.open(member)
    return open(path, "rb")


def scan_file(path: Path) -> dict[str, Any]:
    sc = LayerScanner()
    with open_gcode(Path(path)) as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            sc.feed_bytes(chunk)
    return sc.finish()


def speed_graph(profile: dict[str, Any] | None, current_layer: int) -> list[dict[str, Any]]:
    """The analytics `speed_graph` from a profile: the same shape, and the same mapping, as the Moonraker driver's
    reading of the daemon's file (`map_speed_profile`). Empty when the file carried no alpha (see the module note)."""
    if not profile or not profile.get("has_alpha"):
        return []
    from .drivers.moonraker import map_speed_profile
    doc = {"layers": [{"layer": r["layer"], "alpha": r["alpha"], "optimal_speed_pct": r["optimal_speed_pct"]}
                      for r in profile.get("layers") or [] if "alpha" in r]}
    return map_speed_profile(doc, "", int(current_layer or 0))


# ---- the cache and the worker process ----------------------------------------------------------------------------------
def cache_key(path: Path) -> str:
    st = path.stat()
    return hashlib.sha256(f"{SCHEMA}|{path.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:24]


class LayerProfiles:
    """Profiles of job files, worked out once each in a child process and cached on disk. `get(path)` never blocks on a
    scan: it returns the cached profile, or None and starts the scan (one at a time). A failed file is not retried for
    RETRY_S. Thread-safe enough for the hub: everything here runs on the event loop."""

    RETRY_S = 30 * 60
    KEEP = 40                     # cached profiles kept on disk; each is a few hundred KB
    MEMORY = 6                    # held in memory

    def __init__(self, cache_dir: Path | None = None, *,
                 runner: Callable[[Path, Path], Any] | None = None, clock: Callable[[], float] = time.monotonic):
        self._dir = cache_dir
        self._runner = runner or _run_child
        self._clock = clock
        self._mem: dict[str, dict[str, Any]] = {}
        self._failed: dict[str, float] = {}
        self._task: asyncio.Task | None = None
        self._queue: list[tuple[str, Path]] = []

    def cache_dir(self) -> Path:
        if self._dir is None:
            from . import paths
            self._dir = paths.data_dir() / "layer_profiles"
        self._dir.mkdir(parents=True, exist_ok=True)
        return self._dir

    def get(self, path: Path | str | None) -> dict[str, Any] | None:
        if not path:
            return None
        p = Path(path)
        try:
            key = cache_key(p)
        except OSError:
            return None
        if key in self._mem:
            return self._mem[key]
        out = self.cache_dir() / f"{key}.json"
        if out.is_file():
            try:
                prof = json.loads(out.read_text(encoding="utf-8"))
                if isinstance(prof, dict) and prof.get("schema") == SCHEMA:
                    self._remember(key, prof)
                    return prof
            except (OSError, ValueError):
                log.warning("unreadable layer profile %s; working it out again", out)
        failed = self._failed.get(key)
        if failed is not None and self._clock() - failed < self.RETRY_S:
            return None
        if all(k != key for k, _ in self._queue):
            self._queue.append((key, p))
        self._kick()
        return None

    def _remember(self, key: str, prof: dict[str, Any]) -> None:
        self._mem[key] = prof
        while len(self._mem) > self.MEMORY:
            self._mem.pop(next(iter(self._mem)))

    def _kick(self) -> None:
        if self._task is not None and not self._task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._task = loop.create_task(self._drain())

    async def _drain(self) -> None:
        while self._queue:
            key, path = self._queue.pop(0)
            out = self.cache_dir() / f"{key}.json"
            t0 = time.monotonic()
            try:
                await self._runner(path, out)
                prof = json.loads(out.read_text(encoding="utf-8"))
                self._remember(key, prof)
                log.info("layer profile of %s: %d layers in %.0f s", path.name, len(prof.get("layers") or []),
                         time.monotonic() - t0)
            except asyncio.CancelledError:
                raise
            except Exception as e:      # noqa: BLE001 - a chart and an ETA refinement; the printer page goes on without
                log.warning("layer profile of %s failed: %s", path, e)
                self._failed[key] = self._clock()
            self._prune()

    def _prune(self) -> None:
        try:
            files = sorted(self.cache_dir().glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
            for f in files[self.KEEP:]:
                f.unlink()
        except OSError:
            log.warning("could not prune the layer profile cache", exc_info=True)


CHILD_TIMEOUT_S = 20 * 60


async def _run_child(path: Path, out: Path) -> None:
    """`python -m printerpilot_hub.layer_profile <path> <out>`, waited for without blocking the loop. The child lowers its
    own priority (`hostos.lower_own_priority`, which also works on Windows) and starts nothing of its own."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "printerpilot_hub.layer_profile", str(path), str(out),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        cwd=str(Path(__file__).resolve().parent.parent))
    try:
        _, err = await asyncio.wait_for(proc.communicate(), CHILD_TIMEOUT_S)
    except asyncio.TimeoutError:
        hostos.kill_child(proc)
        await proc.wait()
        raise RuntimeError("the layer scan took too long and was stopped")
    if proc.returncode != 0:
        raise RuntimeError((err or b"").decode("utf-8", "replace").strip()[-300:] or f"exit {proc.returncode}")


def main(argv: Iterable[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("usage: python -m printerpilot_hub.layer_profile <job file> <out.json>", file=sys.stderr)
        return 2
    src, out = Path(args[0]), Path(args[1])
    try:
        hostos.lower_own_priority(10)
    except OSError:
        pass
    prof = scan_file(src)
    tmp = out.with_suffix(".part")
    tmp.write_text(json.dumps(prof, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
