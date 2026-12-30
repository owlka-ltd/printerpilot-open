"""Replay real Bambu prints through `layer_pace` and score it against the printer's own countdown. READ-ONLY.

    python scripts/layer_pace_backtest.py <job_key> <layer profile .json | job file> [--db tune_history.sqlite]

The timeline is the hub's own `tune_history.sqlite` (layer, speed factor, every ~30 s). A profile is
`python -m printerpilot_hub.layer_profile <job file> <out.json>`, or pass the job file and it is scanned here.
The score is TIME TO REACH THE LAST LAYER (or --until-layer N, for a print still running), so it is exact to the
sample; every estimate is read as time-to-that-layer too. Pauses come from the hub's ledger (`attempt_events` kind
`pause`, --ledger): inside one the replay reports the printer paused, as the live hub sees it, and "actual" counts
PRINTING time only, since no estimator can know about a pause still to come.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from printerpilot_hub import layer_pace, layer_profile  # noqa: E402


def load(db: Path, job_key: str, total: int) -> list[tuple[float, int, float]]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute("select at_ms, layer, speed_factor from tune_samples where job_key=? and total_layers=? "
                       "order by at_ms", (job_key, total)).fetchall()
    return [(a / 1000.0, int(l or 0), float(s or 1.0) * 100) for a, l, s in rows]


def load_pauses(ledger: Path, printer: str, t0: float, t1: float) -> list[tuple[float, float]]:
    if not ledger.is_file():
        return []
    con = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    rows = con.execute("select e.at_epoch, e.end_epoch from attempt_events e join attempts a on a.attempt_id=e.attempt_id "
                       "where e.kind='pause' and a.printer_id=? and e.end_epoch is not null and e.end_epoch>? and e.at_epoch<?",
                       (printer, t0, t1)).fetchall()
    return [(float(a), float(b)) for a, b in rows]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("job_key")
    ap.add_argument("profile")
    ap.add_argument("--db", default=str(Path.home() / ".local/share/printerpilot/tune_history.sqlite"))
    ap.add_argument("--until-layer", type=int)
    ap.add_argument("--ledger", default=str(Path.home() / ".local/share/printerpilot/ledger.sqlite"))
    ap.add_argument("--printer", default="bambu-h3c")
    a = ap.parse_args()
    src = Path(a.profile)
    prof = json.loads(src.read_text()) if src.suffix == ".json" else layer_profile.scan_file(src)
    table = layer_pace.clock_table(prof)
    total = max(table)
    samples = load(Path(a.db), a.job_key, total)
    if not samples:
        print("no samples")
        return 1
    end_layer = a.until_layer or total
    first_end = next((t for t, l, _ in samples if l >= end_layer), None)
    if first_end is None:
        print(f"layer {end_layer} never reached")
        return 1
    start = samples[0][0]
    pauses = load_pauses(Path(a.ledger), a.printer, start, first_end)

    def paused_between(t0: float, t1: float) -> float:
        return sum(max(0.0, min(t1, b) - max(t0, a_)) for a_, b in pauses)

    def is_paused(t: float) -> bool:
        return any(a_ <= t < b for a_, b in pauses)
    end_r = table.get(end_layer, 0.0)
    tr = layer_pace.PaceTracker(("x", "y"))
    print(f"{a.job_key}: {total} layers, file {prof['total_r_min'] / 60:.1f} h, reached layer {end_layer} after "
          f"{(first_end - start) / 3600:.2f} h, {paused_between(start, first_end) / 3600:.2f} h of it paused")
    print(f"{'layer':>6} {'elapsed':>8} {'actual_left':>11} {'countdown':>10} {'err':>6} {'pace':>8} {'err':>6} ratio")
    marks = sorted({max(1, round(end_layer * f)) for f in (0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95)})
    shown = set()
    for t, layer, mag in samples:
        if t >= first_end:
            break
        tr.observe(t, "paused" if is_paused(t) else "printing", layer, mag, table)
        if layer in marks and layer not in shown and tr.layer_seen_start:
            shown.add(layer)
            actual = first_end - t - paused_between(t, first_end)
            r_here = table.get(layer)
            countdown = (r_here - end_r) * 60 * 100 / mag if r_here is not None else None
            est = layer_pace.estimate(prof, layer=layer, total_layers=total, mag_now=mag, intervals=tr.intervals,
                                      in_layer_s=tr.in_layer(), elapsed_s=t - start)
            pace = None
            if est is not None:
                pace = est.remaining_s - end_r * 60 * est.ratio
            def e(x):
                return f"{(x - actual) / actual * 100:+5.1f}%" if x is not None else "   -  "
            print(f"{layer:>6} {(t - start) / 3600:>7.2f}h {actual / 3600:>10.2f}h "
                  f"{(countdown or 0) / 3600:>9.2f}h {e(countdown)} {(pace or 0) / 3600:>7.2f}h {e(pace)} "
                  f"{est.ratio if est else float('nan'):.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
