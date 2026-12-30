"""Klipper's OWN motion planner as a clock: `klipper_estimator` (Annex-Engineering, v3.7.3).

WHY. The live-pace forecast (`pause_forecast`) extrapolates a slowdown ratio. The coordinator measured the better tool:
running this estimator on the dragon file truncated at the byte the SV08 Max had reached gave 52.27 h, the printer's real
`print_duration` was 52.26 h, and truncated at the M600 it gave 52.58 h, the pause the printer then hit at 00:33. It
simulates the printer's real velocity, acceleration and cruise limits move by move, so a fine-layer band that runs slow is
slow in the estimate too.

HOW IT IS USED. Time at a byte = the estimator's total over the file CUT at that byte (cut on a line start). The wait
for a pause is `T(pause byte) - T(current byte)`, both from the same configuration.

THE CONFIG comes from Moonraker's `configfile.settings` (read through the driver; the estimator cannot reach a printer
itself on macOS, where local-network access is blocked for it). `config_from_settings` builds its `--config_file` JSON.

DEPENDENCIES, said plainly: the release binary is x86_64 and runs on Apple-silicon Macs under Rosetta 2. It is not in git
(8.7 MB). It is looked for in `$PRINTERPILOT_KLIPPER_ESTIMATOR`, `<data dir>/bin/klipper_estimator`, then
`~/tools/klipper_estimator/klipper_estimator_osx`, then PATH; `scripts/install_klipper_estimator.sh` puts it in the second
place. Absent or failing, `pause_forecast` falls back to the live pace and says so. READ-ONLY: it only reads a copy of the
file the hub already streamed; nothing is sent to a printer.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

from . import hostos, paths

CHUNK = 1 << 20
TIMEOUT_S = 300


def find_binary() -> str | None:
    cands = [os.environ.get("PRINTERPILOT_KLIPPER_ESTIMATOR"), str(paths.data_dir() / "bin" / "klipper_estimator"),
             str(Path("~/tools/klipper_estimator/klipper_estimator_osx").expanduser()),
             shutil.which("klipper_estimator")]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def _num(v: Any, default: float | None = None) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def config_from_settings(settings: dict[str, Any]) -> dict[str, Any] | None:
    """Moonraker `configfile.settings` -> the estimator's config, or None when the printer is not described well enough
    to simulate (no velocity or acceleration limit). Mirrors the hand-built config proven on the Max:
    `printer.max_velocity`, `max_accel`, `minimum_cruise_ratio`, `square_corner_velocity`, the extruder's
    `instantaneous_corner_velocity`, the Z limits and the extrude-only limits."""
    pr = settings.get("printer") or {}
    ex = settings.get("extruder") or {}
    vel, acc = _num(pr.get("max_velocity")), _num(pr.get("max_accel"))
    if not vel or not acc:
        return None
    cruise = _num(pr.get("minimum_cruise_ratio"))
    if cruise is None:                                   # older Klipper: max_accel_to_decel
        a2d = _num(pr.get("max_accel_to_decel"))
        cruise = max(0.0, min(1.0, a2d / acc)) if a2d else 0.5
    cfg: dict[str, Any] = {"max_velocity": vel, "max_acceleration": acc, "minimum_cruise_ratio": cruise,
                           "square_corner_velocity": _num(pr.get("square_corner_velocity"), 5.0),
                           "instant_corner_velocity": _num(ex.get("instantaneous_corner_velocity"), 1.0),
                           "move_checkers": []}
    zv, za = _num(pr.get("max_z_velocity")), _num(pr.get("max_z_accel"))
    al = settings.get("axis_limiter") or {}
    zv, za = _num(al.get("max_velocity"), zv), _num(al.get("max_accel"), za)
    if zv and za:
        cfg["move_checkers"].append({"axis_limiter": {"axis": [0.0, 0.0, 1.0], "max_velocity": zv, "max_accel": za}})
    ev, ea = _num(ex.get("max_extrude_only_velocity")), _num(ex.get("max_extrude_only_accel"))
    if ev and ea:
        cfg["move_checkers"].append({"extruder_limiter": {"max_velocity": ev, "max_accel": ea}})
    return cfg


def config_hash(cfg: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]


def _copy_prefix(src: str, n: int, dst: str) -> None:
    left = n
    with open(src, "rb") as a, open(dst, "wb") as b:
        while left > 0:
            buf = a.read(min(CHUNK, left))
            if not buf:
                break
            b.write(buf)
            left -= len(buf)


async def time_at(binary: str, cfg_path: str, src: str, nbytes: int, scratch: str) -> float:
    """Seconds the estimator says the first `nbytes` of `src` take. Cuts a scratch copy (the estimator reads a path),
    runs it niced, deletes the copy. `nbytes` must be a line start. Raises RuntimeError on any failure."""
    await asyncio.to_thread(_copy_prefix, src, nbytes, scratch)
    try:
        # `hostos.spawn`: the one door for starting a program (Windows Job Object, own process group). `background` and the
        # taskpolicy prefix keep a 10-second CPU burst from competing with the hub's own work for a print that is running.
        proc = await hostos.spawn(
            *hostos.background_prefix(), binary, "--config_file", cfg_path, "estimate", "--format", "json",
            "--omit-layer-times", "--omit-move-kinds", scratch, background=True,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT_S)
        except asyncio.TimeoutError:
            hostos.kill_child(proc)
            raise RuntimeError("klipper_estimator timed out")
        if proc.returncode != 0:
            raise RuntimeError(f"klipper_estimator exited {proc.returncode}: {err.decode(errors='replace')[:200]}")
        return total_from_json(out)
    finally:
        try:
            os.unlink(scratch)
        except OSError:
            pass


def total_from_json(out: bytes | str) -> float:
    try:
        seqs = json.loads(out)["sequences"]
        return float(sum(float(s["total_time"]) for s in seqs))
    except (ValueError, KeyError, TypeError) as e:
        raise RuntimeError(f"unreadable estimator output: {e}") from e
