"""Doubles and real-shaped builders for the tuning advisor's tests.

Everything here is built from a REAL capture or a REAL sliced file. The one thing this suite must not do is
accept a payload the firmware would never produce: a stub that accepts what the device refuses has already
cost this project a day.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from printerpilot_hub.drivers.base import Unsupported
from printerpilot_hub.tune import Sample

from fakes import FakeDriver

FIXTURES = Path(__file__).parent / "fixtures"

# The HEAD of a real Orca-sliced SV08 Max file (first four layers), including its base64 thumbnail comments and
# its start-up macro. Use this for the "a command in the start block has already run" case -- and note it HOMES,
# so its move geometry is correctly untrustworthy.
REAL_GCODE_HEAD = FIXTURES / "orca_sv08max_first4layers.gcode"
# A real contiguous slice from the MIDDLE of the file the SV08 Max was printing (bytes 26,000,000 onward of a
# 39,670,297-byte job). This is what the advisor actually reads: no start macro, no homing, just the per-feature
# `SET_VELOCITY_LIMIT` churn and the short moves of a 40-part plate.
REAL_GCODE_MID = FIXTURES / "orca_sv08max_midfile.gcode"
MID_FROM_BYTE = 26_000_000


def real_gcode_text() -> str:
    """The mid-file slice -- the default, because it is the part of the file the advisor reads."""
    return REAL_GCODE_MID.read_text(errors="replace")


def real_gcode_head_text() -> str:
    return REAL_GCODE_HEAD.read_text(errors="replace")


def real_sv08_status() -> dict[str, Any]:
    """The Klipper objects dict from a real SV08 Max capture taken mid-print."""
    return json.loads((FIXTURES / "moonraker_sv08.json").read_text())["status"]


def orca_body(*, accel_pairs: list[tuple[int, int]], sqv: float | None = None,
              mcr: float | None = None, dwells: int = 0, move_mm: float = 3.0, moves: int = 400) -> str:
    """A file shaped like the real thing: per-feature `SET_VELOCITY_LIMIT ACCEL=.. ACCEL_TO_DECEL=..` between
    runs of short extruding moves. `accel_pairs` is cycled, which is how a real file reads -- the acceleration
    is a sawtooth across features, not a level."""
    out: list[str] = ["; shaped like a real Orca file", "G90", "G21", "G92 E0"]
    x = 0.0
    for i in range(moves):
        if i % 10 == 0:
            a, atd = accel_pairs[(i // 10) % len(accel_pairs)]
            line = f"SET_VELOCITY_LIMIT ACCEL={a} ACCEL_TO_DECEL={atd}"
            if sqv is not None:
                line += f" SQUARE_CORNER_VELOCITY={sqv:g}"
            if mcr is not None:
                line += f" MINIMUM_CRUISE_RATIO={mcr:g}"
            out.append(line)
        x += move_mm
        out.append(f"G1 X{x:.3f} Y10.000 E0.1 F18000")
    for _ in range(dwells):
        out.append("G4 P500")
    return "\n".join(out) + "\n"


def series(*, factors: list[tuple[float, int]], start: float = 1_000_000.0, step_s: float = 1200.0,
           layers_per_window: int = 10, total_layers: int = 115, nozzle_c: float = 229.6,
           nozzle_target_c: float = 230.0, live_velocity: float = 700.0) -> list[Sample]:
    """A time series at one or more speed factors. `factors` is [(speed_factor, points)]; each window advances
    `layers_per_window` layers over its own span, so two windows with the same layers and the same span measure
    the same achieved rate -- which is the 400%-vs-300% tie the advisor has to notice."""
    out: list[Sample] = []
    at = start
    layer = 10
    prog = 0.1
    dur = 1000.0
    for factor, points in factors:
        for i in range(points):
            out.append(Sample(at=at, layer=layer, total_layers=total_layers, progress=prog,
                              print_duration_s=dur, speed_factor=factor, nozzle_c=nozzle_c,
                              nozzle_target_c=nozzle_target_c, live_velocity=live_velocity))
            at += step_s
            dur += step_s
            layer += max(1, round(layers_per_window / max(1, points - 1))) if points > 1 else 0
            prog += 0.01
    return out


class TuningFake(FakeDriver):
    """A printing driver that answers the three read-only calls the advisor makes, and records whether anything
    tried to WRITE. `sent` staying empty is asserted by `test_the_advisor_never_sends_anything`."""

    def __init__(self, pid: str = "sv08-max", *, gcode: str | None = None, reported: dict | None = None,
                 configured: dict | None = None, file_position: int = 26_000_000,
                 file_size: int = 39_670_297, layer: int = 100, total_layers: int = 115,
                 objects: int = 40, support_motion: bool = True, support_range: bool = True,
                 nozzle_c: float = 229.6, nozzle_target_c: float = 230.0, speed_factor: float = 4.0,
                 live_velocity: float = 700.0, estimated_time_s: float | None = 44_000.0):
        super().__init__(pid, "printing")
        self._gcode = gcode if gcode is not None else real_gcode_text()
        self._reported = reported if reported is not None else {
            "max_velocity": 700.0, "max_accel": 3000.0,        # 3000 = a bridge; a SAMPLE, not a level
            "square_corner_velocity": 5.0, "minimum_cruise_ratio": 0.5}
        self._configured = configured if configured is not None else {"max_velocity": 700.0,
                                                                      "max_accel": 20000.0}
        self._fp, self._fs = file_position, file_size
        self._layer, self._total = layer, total_layers
        self._objects, self._est = objects, estimated_time_s
        self._support_motion, self._support_range = support_motion, support_range
        self._nozzle = (nozzle_c, nozzle_target_c)
        self._speed, self._vel = speed_factor, live_velocity
        self.ranges_asked: list[tuple[int, int]] = []

    async def status(self) -> dict[str, Any]:
        p = await super().status()
        p["job"] = {"file": "75x_parts.gcode", "started_at": "2025-05-26T04:37:57Z",
                    "progress": self._fp / self._fs, "layer": self._layer, "total_layers": self._total,
                    "print_duration_s": 38_000.0, "total_duration_s": 38_500.0}
        p["temps"] = {"nozzles": [{"id": "extruder", "current": self._nozzle[0], "target": self._nozzle[1]}],
                      "bed": {"current": 60.0, "target": 60.0}, "chamber": None}
        p["speed_factor"] = self._speed
        p["live_velocity"] = self._vel
        p["file_position"], p["file_size"] = self._fp, self._fs
        return p

    async def motion_limits(self) -> dict[str, Any]:
        if not self._support_motion:
            raise Unsupported("motion limits", "This printer does not report its settings.")
        return {"reported": dict(self._reported), "configured": dict(self._configured)}

    async def fetch_job_range(self, start: int, length: int) -> str:
        if not self._support_range:
            raise Unsupported("job file range", "This printer cannot serve part of the running file.")
        self.ranges_asked.append((start, length))
        return self._gcode

    async def print_objects(self) -> dict[str, Any]:
        return {"objects": [{"name": f"part{i}"} for i in range(self._objects)]}

    async def file_metadata(self, path: str) -> dict[str, Any]:
        return {"estimated_time_s": self._est}
