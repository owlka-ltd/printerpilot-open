#!/usr/bin/env python3
"""Writes the MADE-UP print history in this folder. It reads nothing: every name, date and time below is invented.

    python3 tests/fixtures/eta_backtest/make_history.py
"""
from __future__ import annotations

import gzip
import json
import random
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent

FIRST = ("amber", "brisk", "cobalt", "dapper", "ember", "fable", "garnet", "hazel", "indigo", "juniper", "kestrel",
         "linen", "maple", "nimbus")
SECOND = ("bracket", "planter", "gear", "lantern", "hook", "tray", "spool_guide", "knob", "vase", "clip", "stand",
          "lid", "hinge", "funnel")

# Each entry is how many COMPLETED runs one invented file has. `slicer` is the typical print time / slicer estimate.
PRINTERS = {
    "snapmaker-u1": dict(tag="U1", slicer=0.95, seed=4101, stray=2, unsliced=1, cancelled=86, shutdown=2,
                         runs=[41, 17, 12, 9, 8, 7, 6, 4, 4, 4, 3, 3, 3, 3] + [2] * 4 + [1] * 19,
                         hours=(0.3, 3.0, 6.7, 12.6, 14.0, 24.0, 80.0)),
    "sv08-max": dict(tag="SV08Max", slicer=1.14, seed=4102, stray=0, unsliced=11, cancelled=40, shutdown=12,
                     runs=[11, 6, 4, 4, 4, 3] + [2] * 6 + [1] * 26,
                     hours=(0.05, 0.5, 8.0, 21.0, 33.0, 46.0, 50.0)),
}


def pick_seconds(rng: random.Random, points: tuple) -> float:
    """A duration from a piecewise-linear spread through `points` (hours at 0, 10, 25, 50, 75, 90 and 100%)."""
    at = (0.0, 0.10, 0.25, 0.50, 0.75, 0.90, 1.0)
    u = rng.random()
    i = next(i for i in range(1, len(at)) if u <= at[i])
    f = (u - at[i - 1]) / (at[i] - at[i - 1])
    return 3600.0 * (points[i - 1] + f * (points[i] - points[i - 1]))


def make(cfg: dict) -> list[dict]:
    rng = random.Random(cfg["seed"])
    names, files = set(), []
    for runs in cfg["runs"]:
        nominal = pick_seconds(rng, cfg["hours"])
        while True:
            h, m = divmod(int(nominal // 60), 60)
            name = f"{rng.choice(FIRST)}_{rng.choice(SECOND)}_PLA_{cfg['tag']}_{h}h{m:02d}m.gcode"
            if name not in names:
                break
        names.add(name)
        ratio = cfg["slicer"] * rng.gauss(1.0, 0.035)
        files.append(dict(name=name, runs=runs, nominal=nominal, estimate=max(120, int(nominal / ratio)),
                          filament=nominal * rng.uniform(1.6, 3.2), layers=rng.randrange(60, 900)))

    plan: list[tuple[str, dict]] = [("completed", f) for f in files for _ in range(f["runs"])]
    plan += [("cancelled", rng.choice(files)) for _ in range(cfg["cancelled"])]
    plan += [("klippy_shutdown", rng.choice(files)) for _ in range(cfg["shutdown"])]
    plan += [("unsliced", rng.choice(files)) for _ in range(cfg["unsliced"])]
    rng.shuffle(plan)
    # One file re-sliced much finer under the same name: same plastic, more than twice the time. The runs of the old
    # slice say nothing about the new one.
    old = dict(name=f"resliced_dome_PLA_{cfg['tag']}_4h00m.gcode", nominal=4 * 3600.0,
               estimate=int(4 * 3600 / cfg["slicer"]), filament=31000.0, layers=200)
    new = dict(old, nominal=2.4 * old["nominal"], estimate=int(2.4 * old["estimate"]), layers=480)
    plan += [("completed", old)] * 3 + [("completed", new)]

    plan.append(("in_progress", rng.choice(files)))

    # One file whose first "completed" runs plainly did not print it (a couple of minutes against hours of estimate),
    # followed by a real run: without the filament check those minutes would become the real run's prior.
    if cfg["stray"]:
        seconds = 9.6 * 3600
        odd = dict(name=f"four_colour_check_PLA_{cfg['tag']}_9h36m.gcode", nominal=seconds,
                   estimate=int(seconds / cfg["slicer"]), filament=seconds * 2.1, layers=310)
        at = len(plan) // 2
        plan[at:at] = [("stray", odd)] * cfg["stray"] + [("completed", odd)]

    clock = datetime(2025, 1, 6, 9, 0, tzinfo=timezone.utc).timestamp() + rng.uniform(0, 3600)
    jobs = []
    for i, (kind, f) in enumerate(plan):
        pd = f["nominal"] * rng.gauss(1.0, 0.0015)
        if rng.random() < 0.03:                              # the speed was changed for this run
            pd *= rng.choice((0.86, 0.91, 1.09))
        used = f["filament"] * rng.gauss(1.0, 0.002)
        heat = rng.uniform(380, 640) if rng.random() > 0.04 else rng.uniform(4000, 30000)
        status = kind
        if kind in ("cancelled", "klippy_shutdown", "unsliced", "in_progress"):
            share = rng.uniform(0.0, 0.7) if rng.random() > 0.15 else rng.uniform(0.975, 0.999)
            pd, used = pd * share, used * share
            status = "cancelled" if kind == "unsliced" else kind
        if kind == "stray":
            pd, used, status = rng.uniform(90, 160), rng.uniform(5, 40), "completed"
        start = clock
        end = start + pd + heat
        clock = end + rng.uniform(600, 14 * 3600)
        meta = {} if kind == "unsliced" else {"estimated_time": f["estimate"],
                                              "filament_total": round(f["filament"], 2), "layer_count": f["layers"]}
        jobs.append({"job_id": f"{i + 1:06X}", "filename": f["name"], "status": status,
                     "start_time": round(start, 7), "end_time": None if kind == "in_progress" else round(end, 7),
                     "print_duration": pd, "total_duration": pd + heat, "filament_used": used, "metadata": meta})
    return jobs[::-1]                                        # newest first, as the printer lists them


def main() -> None:
    for printer, cfg in PRINTERS.items():
        body = json.dumps({"_captured": "MADE UP by make_history.py -- not a capture of any printer",
                           "jobs": make(cfg)}, separators=(",", ":"))
        with (HERE / f"{printer}.json.gz").open("wb") as fh:
            with gzip.GzipFile(filename="", fileobj=fh, mode="wb", mtime=0) as z:
                z.write(body.encode())


if __name__ == "__main__":
    main()
