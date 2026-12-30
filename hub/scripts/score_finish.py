#!/usr/bin/env python3
"""Score competing ETA predictions against a print's REAL measured duration. Read-only, offline.

    python3 hub/scripts/score_finish.py                      # reads /tmp/pp-finish.json
    python3 hub/scripts/score_finish.py --finish <path>      # or somewhere else

WHAT IT NEEDS: a JSON file holding the finished print's truth, with a `print_duration` in seconds (and
`total_duration` if you have it). That file was produced by a capture script polling `print_stats.state` and
writing the moment the state left "printing", because the only honest truth for a finish-time prediction is the
finish.

WHY THIS IS SEPARATE FROM `eta_backtest.py`, which is the obvious place for it. That harness's mid-print part
reconstructs the progress the printer WOULD have reported at each past instant, and it does that by reading the
real gcode -- `SET_PRINT_STATS_INFO CURRENT_LAYER=n`, the byte offset of that line, and the last `M73 P` before
it. So it can only score runs whose gcode is still on this Mac. The print that produced three disagreeing
predictions was `40x_Owl_Nightlight_on_side_SV08Max.gcode`, which is NOT on this Mac -- it is on the printer,
and that printer was nine hours into a job against a delivery deadline, so fetching a large file off it was the
one thing not worth doing.

This script needs none of that. The predictions were already computed from live samples, so scoring them is
arithmetic against one number, and it will work for any future print the same way: record what each basis
predicted, then compare. Keeping it separate is the point -- a scorer that needed the gcode would have been
unable to settle the one case it was written for.

THE PREDICTIONS BELOW ARE A RECORD, NOT A CONFIGURATION. They are what the three sources actually said at print
clock 9.927 h, on one query, written down before the answer was known -- which is what makes scoring them
meaningful rather than a fit. Replace them for a new print; do not quietly adjust them for this one.

    display_status.progress   85.00%   the slicer's M73 time-percent -- what the hub's ETA uses
    virtual_sdcard.progress   77.58%   the byte position in the file
    print_stats.info          89 of 115 layers = 77.39%

Bytes and layers agreed to within 0.19 of a percentage point and M73 was the outlier by about 1.1 hours, which
is why this print is worth scoring at all: the three disagree by over an hour, so the truth separates them
cleanly.

**BUT IT IS ONE PRINT, AND IT DOES NOT OUTRANK THE BACKTEST.** There is also a 233-instant measurement over two completed runs in which M73 was the
BEST of these sources at the median (1.35% against the byte position's 1.92%). If this one print contradicts
that, the honest reading is "one print disagreed with 233 instants", not "the backtest was wrong" -- a single
run is how the layer basis nearly got shipped on this very branch.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Print-clock TOTALS in hours, as the three sources read them at print clock 9.927 h. Measured accuracy
# of each source over 233 real mid-print instants was compared as well.
PREDICTIONS: dict[str, float] = {
    "M73 / display_status.progress 85.00% (what the hub's ETA uses)": 11.68,
    "bytes / virtual_sdcard.progress 77.58%": 12.80,
    "layers / print_stats.info 89 of 115 (77.39%)": 12.83,
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--finish", type=Path, default=Path("/tmp/pp-finish.json"))
    a = ap.parse_args()
    if not a.finish.is_file():
        print(f"{a.finish} is not here yet -- the print has not finished, so there is no truth to score "
              f"against. Nothing is wrong; come back when it has.", file=sys.stderr)
        return 1
    try:
        d = json.loads(a.finish.read_text())
    except (OSError, ValueError) as e:
        print(f"cannot read {a.finish}: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    truth_s = d.get("print_duration") or d.get("print_duration_s")
    if not truth_s:
        # Refused rather than guessed: `total_duration` includes heat-up and pauses and is NOT the same
        # quantity the predictions are in, so silently substituting it would score the wrong clock.
        print(f"no `print_duration` in {a.finish} -- found keys {sorted(d)}. The predictions are on the PRINT "
              f"clock, so `total_duration` is not a substitute for it.", file=sys.stderr)
        return 2
    truth = float(truth_s) / 3600.0
    print(f"TRUTH: print_duration {truth:.3f} h ({float(truth_s):.0f} s)")
    if d.get("total_duration"):
        print(f"       total_duration {float(d['total_duration']) / 3600:.3f} h "
              f"(includes heat-up and any pause -- not what the predictions are in)")
    print()
    for label, total in sorted(PREDICTIONS.items(), key=lambda kv: abs(kv[1] - truth)):
        err = (total - truth) / truth
        print(f"  {err * 100:+7.2f}%  predicted {total:5.2f} h  {'EARLY' if err < 0 else 'late '}  {label}")
    print("\n  Ranked best first. THE SIGN MATTERS as much as the size: a prediction that ran EARLY told the user")
    print("  his print would be ready before it was, which is the direction that sends him to the printer for")
    print("  nothing. A late one only costs him a wait he was already having.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
