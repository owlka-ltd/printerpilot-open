#!/usr/bin/env python3
"""Backtest the ETA against REAL prints. Read-only, offline, and it never contacts a printer.

    cd hub && PYTHONPATH=. .venv/bin/python scripts/eta_backtest.py

WHY THIS FILE EXISTS. The ETA model's constants were chosen by a leave-one-out measurement over 183 real runs and the
harness that did it was never committed -- so the next person to touch the model had a docstring full of numbers and no
way to reproduce or extend them. This is that harness, written down. Every input is a file on disk; running it costs
nothing and risks nothing.

THREE MEASUREMENTS, and they answer different questions.

  1. BASELINE, leave-one-out over every completed run (`--part baseline`). Each run is predicted from history
     that ENDED BEFORE it, at 0.5% progress so the pace carries no weight and the prior/slicer baseline is
     the whole answer. Error is |predicted - actual| / actual of the TOTAL print time. This is the
     measurement behind `prior_weight`, `slicer_bias` and the CONF_* constants.

  2. MID-PRINT, at real instants of real runs (`--part midprint`). This is the hard one, because it needs the
     printer's state DURING a print and Moonraker's history records only the end of one. Three local sources
     are joined to recover it, and none of them is modelled:
       * `recorder.sqlite` frames -- (timestamp, layer) for 99 real jobs, 74k rows. The real layer counter
         over real time.
       * the real gcode file -- `SET_PRINT_STATS_INFO CURRENT_LAYER=n` is literally what `print_stats.info`
         becomes, the byte offset of that line over the file size is literally `virtual_sdcard.progress`, and
         the last `M73 P` before it is literally `display_status.progress`. So progress at a layer is read,
         not simulated.
       * Moonraker history -- the run's own measured `print_duration` is the truth to score against.
     A run qualifies only when all three join, which is what limits this part to the files whose gcode is
     still on the Mac. It is a small number of runs and a large number of instants; both are reported,
     because 229 instants from 2 runs is not the same evidence as 229 instants from 229 runs.

  3. CONFIDENCE CALIBRATION (`--part calibration`). Confidence is a claim about the size of the possible error, so the
     test is whether the estimates it labels "Reliable" (>= 0.75, the app's own cut-off) really are more accurate than
     the ones it does not. Reported before and change.

WHAT IT FOUND ON, which is why `eta_blend` has a layer basis that cannot move a finish time:

    basis                        median      p90      worst     (229 instants, 2 real runs of one file --
    pace                          1.33%     3.01%      4.67%      scoring the pace needs the progress the
    layer, recent rate            9.30%    12.63%    561.31%      printer would have reported, recovered from
    layer, since-start average   10.47%   201.58%    895.39%      the real gcode, so it reaches only files
    layer, with the byte budget  11.28%    12.50%     15.13%      still on this Mac)

The layer basis ALONE, which needs no gcode and so reaches further -- 467 instants, 5 runs, 2 printers,
4 files -- was 12.08% median / 42.76% p90 / 561.31% worst on a recent rate and 25.42% / 110.27% / 955.30%
on a since-start average.

The layer counter was proposed as the better unit and, head to head, measured 7x worse at the median. Restricting it to
instants where its rate was provably steady did not save it. It is kept as a CORROBORATOR only -- see the
layer-basis section of `eta_blend` -- and `--part midprint` is the thing to re-run before anyone proposes
promoting it again.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from printerpilot_hub import eta_blend as E  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "eta_backtest"
# Where a real gcode file may be found for a history filename. Only used by `--part midprint`, which simply
# skips a run whose file is not here -- it is evidence we happen to still have, not a dependency.
GCODE_DIRS = (Path.home() / "Downloads", Path.home() / "Desktop")
RELIABLE = 0.75          # the app's own "Reliable" cut-off, StatusLogic.confidence


# ---------------------------------------------------------------------------------- loading, all read-only
def load_history(d: Path) -> dict[str, list[dict]]:
    out = {}
    for f in sorted(d.glob("*.json.gz")):
        with gzip.open(f, "rt") as fh:
            out[f.name.split(".")[0]] = (json.load(fh).get("jobs") or [])
    return out


def ro(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


_CUR = re.compile(rb"^SET_PRINT_STATS_INFO\s+CURRENT_LAYER=(\d+)")
_TOT = re.compile(rb"^SET_PRINT_STATS_INFO\s+TOTAL_LAYER=(\d+)")
_M73 = re.compile(rb"^M73 P(\d+)(?: R(\d+))?")


def gcode_profile(path: Path) -> dict:
    """Per-layer (layer, byte offset, M73 percent) read out of a real file. See the module docstring for why
    each of those three is the printer's own report rather than a model of it."""
    layers, total_layer, p, off = [], None, 0, 0
    with path.open("rb") as f:
        for line in f:
            m = _M73.match(line)
            if m:
                p = int(m.group(1))
            elif line.startswith(b"SET_PRINT_STATS_INFO"):
                mt = _TOT.match(line)
                if mt and total_layer is None:
                    total_layer = int(mt.group(1))
                mc = _CUR.match(line)
                if mc:
                    layers.append((int(mc.group(1)), off, p))
            off += len(line)
    return dict(size=off, total_layer=total_layer, layers=layers)


def find_gcode(name: str) -> Path | None:
    for d in GCODE_DIRS:
        p = d / name
        if p.is_file():
            return p
    return None


# ------------------------------------------------------------------------------------------------ reporting
def dist(v: list[float]) -> str:
    v = sorted(v)
    if not v:
        return "n=0"
    n = len(v)
    def q(f): return v[min(n - 1, int(f * n))]
    return (f"n={n:5} mean={statistics.fmean(v) * 100:7.2f}%  median={statistics.median(v) * 100:7.2f}%  "
            f"p90={q(0.9) * 100:8.2f}%  worst={v[-1] * 100:9.2f}%")


# --------------------------------------------------------------------------------- 1. the baseline, LOO
def baseline_runs(rows: list[dict]) -> list[dict]:
    """Every completed run with a slicer estimate, predicted only from history that ENDED BEFORE it.
    `tests/test_eta_backtest.py` holds the thresholds these results have to meet."""
    rows = sorted([r for r in rows if r.get("start_time")], key=lambda r: r["start_time"])
    out = []
    for r in rows:
        if not (r.get("status") == "completed" and r.get("print_duration")
                and (r.get("metadata") or {}).get("estimated_time")):
            continue
        past = [x for x in rows if x.get("end_time") and x["end_time"] < r["start_time"]]
        meta, truth = r["metadata"], float(r["print_duration"])
        prior = E.prior_from_history(past, r["filename"], meta.get("estimated_time"), meta.get("filament_total"))
        est = E.blend(0.005, 0.0, slicer_s=meta.get("estimated_time"), prior=prior,
                      bias=E.slicer_bias(past, r["filename"]))
        if est is None:
            continue
        tag = est.method
        if prior is not None:
            # Bucketed by what the estimate RESTS ON, never by the exact run count: a line reading
            # "prior+slicer [43 run(s)] n=1" is one run wearing a category, and forty of them hid the
            # four buckets that carry the finding.
            tag += (" [agreeing prior]" if prior.agreeing else
                    " [1 prior run]" if prior.runs == 1 else " [priors DISAGREE]")
        out.append(dict(run=r, truth=truth, slicer=float(meta["estimated_time"]), tag=tag,
                        error=abs(est.remaining_s / (1 - 0.005) - truth) / truth))
    return out


def part_baseline(hist: dict[str, list[dict]]) -> None:
    print("=" * 110)
    print("1. BASELINE, leave-one-out: every completed run predicted only from history that ENDED BEFORE it")
    print("=" * 110)
    for pid, rows in hist.items():
        done = baseline_runs(rows)
        buckets: dict[str, list[float]] = {}
        for d in done:
            buckets.setdefault(d["tag"], []).append(d["error"])
            buckets.setdefault("ALL", []).append(d["error"])
        print(f"\n  {pid}: {len(done)} completed runs with a slicer estimate")
        for k in sorted(buckets, key=lambda k: -len(buckets[k])):
            print(f"     {k:28} {dist(buckets[k])}")


# --------------------------------------------------------------- 2. mid-print, at real instants of real runs
def midprint_runs(hist: dict[str, list[dict]], data: Path):
    """Real runs where the layer series, the gcode and the measured truth all join."""
    rec = ro(data / "recorder.sqlite")
    merged: dict[tuple, dict] = {}
    for jid, pid, fn in rec.execute("select job_id,printer_id,file from jobs"):
        if pid not in hist:
            continue
        frames = rec.execute("select at_ms,layer from frames where job_id=? and layer>0 order by at_ms",
                             (jid,)).fetchall()
        if len({l for _, l in frames}) < 10:
            continue
        mid = (frames[0][0] + frames[-1][0]) / 2000.0
        cand = [h for h in hist[pid] if h.get("status") == "completed" and h.get("start_time")
                and h.get("end_time") and h["start_time"] <= mid <= h["end_time"] + 120]
        if len(cand) != 1 or not cand[0].get("print_duration"):
            continue
        h = cand[0]
        g = find_gcode((h.get("filename") or "").rsplit("/", 1)[-1])
        if g is None:
            continue
        # The recorder restarts mid-print, so several of its jobs can be fragments of ONE real run. Merging
        # them by the history row they land in is what stops one run being counted as seven.
        key = (pid, h["job_id"], h["start_time"])
        run = merged.setdefault(key, dict(printer=pid, hist=h, gcode=g, first={}))
        for at, l in frames:
            run["first"][l] = min(run["first"].get(l, at), at)
    return list(merged.values())


def part_midprint(hist: dict[str, list[dict]], data: Path) -> None:
    print("=" * 110)
    print("2. MID-PRINT at real instants: which UNIT predicts the finish best?")
    print("=" * 110)
    runs = midprint_runs(hist, data)
    if not runs:
        print("  no run joins a layer series, a local gcode file and a measured truth -- nothing to report")
        return
    agg: dict[str, list[float]] = {}
    for run in runs:
        h, prof = run["hist"], gcode_profile(run["gcode"])
        truth = float(h["print_duration"])
        heat = max(0.0, float(h.get("total_duration") or truth) - truth)
        tl = prof["total_layer"] or (h.get("metadata") or {}).get("layer_count")
        byte = {n: o / prof["size"] for n, o, _ in prof["layers"]}
        m73 = {n: p / 100.0 for n, _, p in prof["layers"]}
        ls = sorted(run["first"])
        per: dict[str, list[float]] = {}
        for i, l in enumerate(ls):
            pd = max(0.0, (run["first"][l] / 1000.0 - h["start_time"]) - heat)
            prog, bp = m73.get(l), byte.get(l)
            if pd <= 0 or prog is None or bp is None or prog < E.BLEND_END or not tl:
                continue
            samples = [(max(0.0, (run["first"][x] / 1000.0 - h["start_time"]) - heat), x, byte.get(x))
                       for x in ls[max(0, i - 40):i]]
            per.setdefault("pace (what ships)", []).append(abs(pd / prog - truth) / truth)
            for label, kw in (("layer, recent rate", dict(samples=samples)),
                              ("layer, since-start", dict()),
                              ("layer, with the byte budget", dict(samples=samples, byte_progress=bp))):
                lb = E.layer_basis(l, tl, pd, **kw)
                if lb is not None:
                    per.setdefault(label, []).append(abs(lb.total_s - truth) / truth)
        if not per:
            continue
        print(f"\n  {run['printer']}  {str(h.get('filename'))[:42]:42} truth={truth:7.0f}s  layers={tl}")
        for k, v in per.items():
            print(f"     {k:30} {dist(v)}")
            agg.setdefault(k, []).extend(v)
    print(f"\n  POOLED over {len(runs)} real runs")
    for k, v in agg.items():
        print(f"     {k:30} {dist(v)}")
    print("\n  Read this as: the layer counter is the WORSE unit on real plates, by a wide margin, which is")
    print("  why `eta_blend` lets it speak about confidence and never about the finish time.")


# ------------------------------------------------------------------------------- 3. confidence calibration
def part_calibration(hist: dict[str, list[dict]], data: Path) -> None:
    print("=" * 110)
    print('3. CONFIDENCE CALIBRATION: are the estimates labelled "Reliable" actually the accurate ones?')
    print("=" * 110)
    runs = midprint_runs(hist, data)
    rows: list[tuple[float, float]] = []       # (confidence, error)
    for run in runs:
        h, prof = run["hist"], gcode_profile(run["gcode"])
        truth = float(h["print_duration"])
        heat = max(0.0, float(h.get("total_duration") or truth) - truth)
        meta = h.get("metadata") or {}
        tl = prof["total_layer"] or meta.get("layer_count")
        byte = {n: o / prof["size"] for n, o, _ in prof["layers"]}
        m73 = {n: p / 100.0 for n, _, p in prof["layers"]}
        past = [x for x in hist[run["printer"]] if x.get("end_time") and x["end_time"] < h["start_time"]]
        prior = E.prior_from_history(past, h["filename"], meta.get("estimated_time"),
                                     meta.get("filament_total"))
        bias = E.slicer_bias(past, h["filename"])
        ls = sorted(run["first"])
        for i, l in enumerate(ls):
            pd = max(0.0, (run["first"][l] / 1000.0 - h["start_time"]) - heat)
            prog, bp = m73.get(l), byte.get(l)
            if pd <= 0 or prog is None or bp is None or not tl:
                continue
            samples = [(max(0.0, (run["first"][x] / 1000.0 - h["start_time"]) - heat), x, byte.get(x))
                       for x in ls[max(0, i - 40):i]]
            est = E.blend(prog, pd, slicer_s=meta.get("estimated_time"), prior=prior, bias=bias,
                          layer=l, total_layers=tl, layer_samples=samples, byte_progress=bp)
            if est is None:
                continue
            predicted_total = pd + est.remaining_s
            # BEFORE: the confidence this estimate would have carried under the progress-only curve that shipped
            # until then, `min(0.95, 0.2 + progress)`, for the branch where the pace carries the number. It
            # referred to nothing but the percentage, which is the whole defect.
            before = min(0.95, 0.2 + prog) if est.weight_on_pace >= 1.0 else est.confidence
            rows.append((before, est.confidence, abs(predicted_total - truth) / truth))
    if not rows:
        print("  nothing to calibrate")
        return
    for when, idx in (("BEFORE (progress-only curve)", 0), ("AFTER  (capped + corroborated)", 1)):
        rel = [r[2] for r in rows if r[idx] >= RELIABLE]
        not_rel = [r[2] for r in rows if r[idx] < RELIABLE]
        print(f"  {when}")
        print(f'     labelled "Reliable" (>= 0.75)  {dist(rel)}')
        print(f'     NOT labelled "Reliable"        {dist(not_rel)}')
    print(f"\n  {len(rows)} estimates. A confidence that means something separates the two buckets. These runs")
    print("  all have a four-run agreeing prior, so the accurate estimates KEEP the label -- they earn it by")
    print("  corroboration now instead of by the percentage. The lone-basis case is the live print in")
    print("  `test_the_live_print_that_found_this_gap`: 0.91 before, 0.67 after, nothing agreeing with it.")



# ------------------------------------------------------------------------ 4. what the lock screen was really shown
BANDS = ((0, 5), (5, 10), (10, 33.4), (33.4, 66), (66, 100.01))


def part_published(data: Path) -> None:
    """Score the finish times the hub PUBLISHED (`eta_history.sqlite`, one row per sample of the payload the app
    was shown) against how those prints really ended, then replay the same instants under the rule that
    `analytics.overlay` now applies. Read-only.

    TRUTH is the last sample of a job that reached 99%: the print's end, to within one sampling interval. A job
    that never got there (hub restart split it, cancelled, still running) has no truth and is skipped, not guessed.
    ERROR is |published finish - real end| as a share of that job's whole length, and in HOURS, because "off by 4%"
    hides a 33-hour miss on a 3-day print and the user's standard is. The WORST CASE is reported beside the median
    for the same reason.

    THE REPLAY is deliberately modest about what it can know. Every published row carries (progress, elapsed,
    remaining); the file's slicer figure is not stored, so the hub's own FIRST sample of the job (made at 0%,
    before the daemon had anything to say, method prior / slicer / prior+slicer) stands in for the baseline. Where
    the job has no such first sample the replay has NO baseline, and the rule is the hub's own: nothing under
    5%, pace after. `elapsed` is wall clock, which includes heat-up and any pause, so the replayed pace is a
    little PESSIMISTIC, never optimistic. Rows the hub published itself (anything but `daemon`) are kept as
    published: the replay changes only whose number wins.
    """
    db = data / "eta_history.sqlite"
    print("=" * 110)
    print("4. WHAT THE LOCK SCREEN WAS SHOWN: published finish times vs how the prints really ended")
    print("=" * 110)
    if not db.is_file():
        print(f"  skipped: no {db}")
        return
    rows = ro(db).execute("select printer_id, job_key, file, at_ms, progress_pct, elapsed_s, remaining_s, "
                          "finish_ts, method from eta_samples order by job_key, at_ms").fetchall()
    jobs: dict[str, list[tuple]] = {}
    for r in rows:
        jobs.setdefault(r[1], []).append(r)
    scored = {"as published": {}, "new rule": {}}
    refused = {b: [0, 0] for b in BANDS}          # [replay answered "estimating", total replayed daemon rows]
    worst: dict[str, tuple[float, str]] = {}
    used = 0
    for key, rs in jobs.items():
        printer = rs[0][0]
        if printer == "bambu-a1" or rs[-1][4] < 99.0 or len(rs) < 20:
            continue                                  # the A1 reports the printer's own figure, not ours
        used += 1
        end, begin = rs[-1][3] / 1000.0, rs[0][3] / 1000.0
        span = max(end - begin, 1.0)
        first = rs[0]
        base = first[6] if first[8] in ("prior", "slicer", "prior+slicer") else None
        for _p, _k, _f, at, pct, el, rem, fin, method in rs[:-1]:
            t = at / 1000.0
            band = next(b for b in BANDS if b[0] <= pct < b[1])
            pub_err = abs(fin - end)
            scored["as published"].setdefault((method, band), []).append((pub_err / span, pub_err / 3600, key))
            if method != "daemon":
                new_err = pub_err
            else:
                refused[band][1] += 1
                est = E.blend(pct / 100.0, el or max(0.0, t - begin), slicer_s=base)
                if est is None or not E.within_the_files_claim((el or t - begin) + est.remaining_s, base, pct / 100.0):
                    refused[band][0] += 1
                    continue
                new_err = abs((t + est.remaining_s) - end)
            scored["new rule"].setdefault((method, band), []).append((new_err / span, new_err / 3600, key))
    print(f"  {used} completed sv08-max / snapmaker-u1 jobs, {len(rows)} published samples in the file\n")
    for label, table in scored.items():
        print(f"  {label.upper()}   (error as a share of the whole print | worst miss in HOURS)")
        pooled: list[tuple] = []
        for (method, band), v in sorted(table.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            pooled.extend(v)
            fr = sorted(x[0] for x in v)
            print(f"     {method:13} {band[0]:>4.0f}-{min(band[1], 100):<3.0f}%  n={len(v):5} median={statistics.median(fr) * 100:6.1f}%  "
                  f"p90={fr[min(len(fr) - 1, int(0.9 * len(fr)))] * 100:6.1f}%  worst={fr[-1] * 100:6.1f}% = {max(x[1] for x in v):6.1f} h")
        fr = sorted(x[0] for x in pooled)
        w = max(pooled, key=lambda x: x[1])
        print(f"     {'ALL':13} {'':8}  n={len(pooled):5} median={statistics.median(fr) * 100:6.1f}%  "
              f"p90={fr[int(0.9 * (len(fr) - 1))] * 100:6.1f}%  worst={fr[-1] * 100:6.1f}% ; worst in hours: {w[1]:.1f} h ({w[2]})\n")
    print("  Replayed daemon rows answered 'estimating' (no number shown) instead, by band:")
    for b, (n_ref, n_tot) in refused.items():
        if n_tot:
            print(f"     {b[0]:>4.0f}-{min(b[1], 100):<3.0f}%   {n_ref:4} of {n_tot:4}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--part", choices=("all", "baseline", "midprint", "calibration", "published"), default="all")
    ap.add_argument("--history", type=Path, default=FIXTURES,
                    help="directory of <printer>.json.gz Moonraker history snapshots")
    ap.add_argument("--data", type=Path, default=Path.home() / ".local" / "share" / "printerpilot",
                    help="hub data dir, read-only, for recorder.sqlite")
    a = ap.parse_args()
    hist = load_history(a.history)
    if not hist:
        print(f"no history snapshots in {a.history}", file=sys.stderr)
        return 2
    print(f"history: " + ", ".join(f"{k} ({len(v)} rows)" for k, v in hist.items()) + "\n")
    if a.part in ("all", "baseline"):
        part_baseline(hist)
        print()
    if a.part in ("all", "midprint"):
        if (a.data / "recorder.sqlite").is_file():
            part_midprint(hist, a.data)
            print()
        else:
            print(f"2. MID-PRINT skipped: no recorder.sqlite under {a.data}\n")
    if a.part in ("all", "calibration"):
        if (a.data / "recorder.sqlite").is_file():
            part_calibration(hist, a.data)
        else:
            print(f"3. CALIBRATION skipped: no recorder.sqlite under {a.data}")
    if a.part in ("all", "published"):
        print()
        part_published(a.data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
