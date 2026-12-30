"""Three sources for a finish time, blended, handing over to the observed pace across the first third.

Pure functions. Nothing here opens a socket; the driver hands in the two reads it already makes.

THE THREE SOURCES, each reduced to one number -- a TOTAL print time T:

  1. PRIOR     the median `print_duration` of this printer's own completed runs of this same file.
  2. SLICER    the file's `metadata.estimated_time`, corrected by this printer's measured bias (`slicer_bias`).
  3. PACE      `print_duration / progress` -- what the machine is actually doing, now.

  baseline  B = prior and slicer combined (whichever exist)
  pace      P = print_duration / progress
  total     T = (1 - w) * B + w * P          remaining = T * (1 - progress)

WHICH CLOCK EVERY PART USES, because this is where a pause lies if you get it wrong.

  THE PRINT CLOCK -- `print_stats.print_duration` -- carries all three sources and the whole of the arithmetic
  above. Klipper computes it as `total_duration - prev_pause_duration - init_duration`, so it excludes paused
  time AND the pre-extrusion heat-up. It is the clock in which a print's length is a property of the print.

  THE WALL CLOCK -- `print_stats.total_duration` -- is used for exactly two things, and nothing else:
    (a) how much of the heat-up is still to come, `max(0, prior_heatup - (total_duration - print_duration))`:
        that gap is init + pauses already taken, so once extrusion has started the term is zero and the only
        time it is positive is before the first extrusion, when it is exactly the heat-up still to wait through.
    (b) turning remaining print-seconds into an instant, `now + remaining`.

  A PAUSE THEREFORE NEEDS NO ARITHMETIC AT ALL, and that is the point of putting the sources on the print clock.
  Paused for an hour: `print_duration` does not advance and progress does not move, so P is the same number it
  was before the pause and the remaining WORK does not grow by an hour of imagined slowness. The finish INSTANT
  does slide forward one second per second, which is the truth -- pause an hour, finish an hour later -- and on
  resume nothing is "caught up", so the estimate is not absurdly optimistic either. The naive wall-clock pace
  (`total_duration / progress`) fails in exactly that first direction: an hour's pause at the halfway point adds
  two hours of fictional remaining work. That is the bug this module does not have, and
  `test_a_pause_does_not_move_the_remaining_work` is the pin.

THE CURVE. `w` is linear in progress, 0 at PACE_FLOOR (1%) and 1 at BLEND_END (1/3), and 1 after. Linear because there is no
evidence for a better shape, and a straight line has no corner except at its two ends where the estimate is continuous. Why
it ends at a third, measured rather than taken on faith: M73 reports progress in WHOLE PERCENT on both of the user's Klipper
machines (the hub's own samples step 1.0, 2.0, 3.0 ...), so the quantisation alone puts +/- 0.5/p of relative error into P
-- about +/- 50% at 1%, +/- 5% at 10%, +/- 1.5% at a third. A third is where that noise falls below the prior's own
run-to-run spread, so it is where pace stops being the worse of the two. The user's instinct and the arithmetic agree.

WHAT WINDOW THE PACE USES: the WHOLE PRINT SO FAR. P is cumulative (`print_duration / progress`), never a recent slice. A
recent-slice pace is what told the user a print would finish at 06:06 from a two-minute sample and 08:10 from a four-minute
one; it is deliberately not used anywhere here.

WHY THE PRIOR OUTWEIGHS THE SLICER -- measured on the user's own two printers, from `/server/history/list` (184 completed
runs). The same file on the same printer repeats almost exactly: run-to-run spread was 0.0% to 2.0% for eleven of the U1's
repeated files (33 runs of one Borealis plate: 4.0%, and that includes two outliers). The slicer is a model and is biased
PER PRINTER: median `print_duration / estimated_time` was 0.968 on the U1 (3% pessimistic) and 1.130 on the SV08 Max (13%
OPTIMISTIC -- a real print takes 13% longer than it says), with per-file values spanning 0.836 to 1.090 and 0.885 to 1.746.
So the prior takes PRIOR_WEIGHT of the baseline, the slicer is corrected by the printer's own measured median before it is
used at all, and the slicer is never dropped, because a prior can still be an unusual day.

SPEED FACTOR: READ, REPORTED, AND NEVER MULTIPLIED BY. Moonraker's history records no speed factor, so a prior's own factor
is unknowable -- which is the whole hazard: the same file at 300% is not the same print. The naive repair, dividing a source
by the live factor, was MEASURED AND IS WRONG: an SV08 Max was running `40x_Owl_Nightlight_on_side_SV08Max.gcode` at
`speed_factor` 3.0 and the print was taking 39,480 s against a 44,263 s slicer estimate -- 3.0x on the dial bought 11%,
because the machine is acceleration and flow limited, not feedrate limited. Dividing the estimate by 3.0 would have
predicted 4.10 h for an 11.0 h print, an error of -62.6%. So nothing here is scaled by the factor. It lowers confidence, it
is named in the basis text, and the thing that actually protects the estimate is the override below.

THE DISAGREEMENT OVERRIDE is what makes a wrong-configuration prior safe, and it does not need to know WHY the
configuration differs. Once the pace is a MEASUREMENT rather than rounding (DISAGREE_FLOOR), if P disagrees with
the baseline by more than DISAGREE_HARD the baseline is describing a different print -- a speed override, a
changed profile, a different filament, a worn nozzle -- and `w` jumps to 1: pace only, with the baseline's
contribution gone and the confidence reported as what pace alone deserves. Keying the prior on everything one
can think of protects against the cases one thought of; measuring the disagreement protects against the rest.
The floor is load-bearing in the other direction and was found by a test, not by reasoning: without it, a print
2% through whose progress has merely rounded down discards a prior worth 0.70% mean error over 117 real runs and
replaces it with a pace that can be 25% out from quantisation alone.

HONESTY. `Blend.sources` names what the number rests on and `Blend.basis` says it in plain English, because an
estimate from a slicer figure is a different claim from one extrapolated from two measured hours and the customer
must be able to tell. When there is no baseline and the print is too young for pace, this returns None -- there
is honestly nothing to say, and "Estimating" is a better answer than a confident wrong number.

CONFIDENCE MEANS CORROBORATED, and until then it did not. It was `min(0.95, 0.2 + progress)` wherever the pace carried the
number -- a function of the PERCENTAGE ALONE -- so a single unchecked extrapolation at 70.61% returned 0.91 and read
"Reliable" on the app's own 0.75 cut-off while disagreeing with the slicer by 4%. The rule now is: **one basis is capped
(CONF_LONE_BASIS_CAP); agreement with an INDEPENDENT basis is what lifts it, in proportion to how well they agree and to
what that other basis is itself worth.** Measured over 224 real completed runs, one basis was wrong by 16-31% at the 90th
percentile and two agreeing ones by 0.26-1.28%, which is the whole argument. `Blend.corroborated_by` names who agreed.

A FOURTH SOURCE WAS PROPOSED, MEASURED, AND REFUSED THE NUMBER -- the layer counter. Head to head it was 7x
worse than the pace at the median and 4x worse at the 90th percentile, so it is kept only as a corroborator;
the file position (`virtual_sdcard.progress`) is used
as a conserved BUDGET that can prove a layer basis arithmetically impossible. Both are in the layer-basis
section below, with the numbers, and `scripts/eta_backtest.py` re-runs every one of them offline.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any

PACE_FLOOR = 0.01            # below this the pace is quantisation noise; also the old driver's own guard
# WITH NO BASELINE AT ALL (no slicer figure, no history) the pace is the only thing there is, and in the first
# few percent it is wildly wrong: slow first layers make `elapsed / progress` huge., SV08 on a 28 h 35 m file,
# 1.3 h in at 1.01 %: 128 h, "done Sun 03:35", on a lock screen. Below this, with nothing else to lean on, the
# honest answer is no answer (the card then says "estimating"). A baseline, when there is one, is untouched:
# it carries the number until the pace has earned its share.
PACE_ONLY_FLOOR = 0.05
BLEND_END = 1.0 / 3.0        # at and past a third of the print the estimate is entirely pace
# How the prior and the calibrated slicer share the baseline: the prior wins outright while the two agree, and
# the mix moves towards even as they diverge. Chosen by sweep, not by taste -- see `prior_weight`.
PRIOR_TRUST_BELOW = 0.05     # they agree this closely: the prior alone
PRIOR_TRUST_ABOVE = 0.15     # they are this far apart: PRIOR_WEIGHT_FLOOR
PRIOR_WEIGHT_FLOOR = 0.50
AGREE_SPREAD = 0.02          # "agree" = (max - min) / median no wider than this
SAME_SLICE_TOL = 0.01        # a prior's recorded slicer estimate must match this file's within 1%
FILAMENT_TOL = 0.25          # ... and its filament used must be within 25% of the plan
DISAGREE_HARD = 0.25         # pace this far from the baseline: the baseline is a different print, drop it
# ... but NEVER below this much progress. The override exists so a measured pace can overrule a baseline that
# describes a different configuration; below this the pace is not a measurement. M73 reports whole percent, so
# the pace carries +/- 0.5/p of quantisation error on its own: +/- 50% at 1%, +/- 25% at 2%, +/- 10% at 5%. At
# 2% a print that is exactly on schedule can read as 25% out, which is the threshold itself -- so an override
# allowed there would discard a prior worth 0.70% mean error (measured, 117 real runs) on nothing but rounding.
# At 5% the rounding is +/- 10%, comfortably inside the threshold, so a disagreement there is real.
DISAGREE_FLOOR = 0.05
STOCK_SPEED_TOL = 0.02       # |speed_factor - 1| within this counts as stock speed

# ---- THE LAYER BASIS: A CORROBORATOR, AND DELIBERATELY NEVER THE NUMBER.
# `print_stats.info` -> {"total_layer": N, "current_layer": n}, when the firmware and the file both carry it.
# It is a pace measured in LAYERS rather than in progress units, so it is genuinely INDEPENDENT of progress --
# which is the whole of its value, and also the whole of its limit.
#
# MEASURED, and it lost badly. Two measurements with DIFFERENT reach, reported separately because conflating
# them would overstate the case. Both score against each run's own measured `print_duration`, and
# `scripts/eta_backtest.py` re-runs both offline.
#
# (a) THE LAYER BASIS ALONE -- 467 instants, five real completed runs, both printers, four distinct files.
#     Needs only the layer counter and the print clock, which is why it reaches this far.
#
#         layer, recent rate          12.08%  median    42.76%  p90    561.31%  worst
#         layer, since-start average  25.42%  median   110.27%  p90    955.30%  worst
#
# (b) THE HEAD-TO-HEAD AGAINST PACE -- 229 instants, two real runs, ONE file. Narrower on purpose: scoring
#     the pace needs the `progress` the printer would have reported at each instant, which is recovered from
#     the real gcode, so it reaches only files still on this Mac. One file is not four, and that is stated
#     rather than averaged away.
#
#         pace (what ships today)      1.33%  median     3.01%  p90      4.67%  worst
#         layer, recent rate           9.30%  median    12.63%  p90    561.31%  worst
#         layer, since-start average  10.47%  median   201.58%  p90    895.39%  worst
#         layer, with the byte budget 11.28%  median    12.50%  p90     15.13%  worst
#
#     The last row is the budget check below doing its job: same basis, tail cut from 895% to 15%. It is the
#     reason a layer basis is safe to consult at all, and it still does not make it competitive.
#
# So LAYERS ARE NOT UNIFORM, on real plates, in both directions. On `10x_Owl_Beacon_U1_5h48m.gcode` the first
# 25% of layers is 54% of the print: ten copies of a part with a wide base, where the early layers cost several
# times the late ones. On the live `40x_Owl_Nightlight` plate the per-layer cost went 756 s -> 190 s -> 426 s as
# the speed factor was moved. Restricting the basis to instants where the recent rate was provably STABLE did
# not save it (pace 1.22% median against the layer basis's 10.35%). A plate of forty identical short parts
# printed by layer is the friendly case and even it is not uniform enough.
#
# WHY IT IS STILL HERE. Confidence must be able to mean CORROBORATED, and corroboration needs a second opinion
# that does not come from the same measurement. On the live print, whole-print pace put the finish at 09:35 and
# the recent layer rate at 09:41 -- two independent units agreeing to 1% of the total, which is real evidence
# about the estimate even though the layer number itself is the worse of the two. `_corroboration` is a
# 10%-wide test, so a basis good to ~10% is good enough to pass or fail that test while being far too coarse to
# carry the answer. Both things are true at once, and keeping them apart is the point.
LAYER_FIRST_TYPICAL = 2      # layer 1 is brim/raft/slow-first-layer and is never a sample of a typical layer
LAYER_MIN_CURRENT = 6        # below this, one atypical first layer still dominates a since-start average
# A recent rate needs this many layers of span, and the number is set by the SAMPLER, not by taste. A poll
# every ~110 s puts +/-110 s of slop on each end of the window, so a rate from ONE transition is +/-110 s per
# layer, which over the 31 layers left on the live print is +/- an hour -- and that is exactly the artefact
# that produced the 11:22 outlier in the first report of this gap. Four transitions divide that slop by four
# (+/-55 s per layer, about +/-28 minutes over 31 layers), which fits inside the 10% corroboration test and
# would NOT be good enough to carry the number. One more reason it does not carry the number.
LAYER_RECENT_MIN_SPAN = 4
MID_LAYER = 0.5              # the current layer is in progress, so half of it is expected to be done

# ---- BYTES ARE A CONSERVED BUDGET AND LAYERS ARE NOT. THIS IS WHAT FALSIFIES A LAYER BASIS.
#
# The whole file is 100% of itself, so the file share still to be printed is a FIXED budget that no geometry
# can enlarge. "Cost per layer" has no such budget: a layer can cost anything. That asymmetry is a free,
# arithmetic test of the layer basis's own PREMISE -- that the layers still to come resemble the ones just
# printed. Measured on the live print:
#
#     layers 84 and 85 cost 1.71% and 1.80% of the file each, against a 0.87% since-start average
#     25.9% of the file remained, with 29 layers left
#     29 layers at 1.8% each needs 52% of the file -- TWICE what exists
#
# So those layers CANNOT be typical of what is left; the remaining ones must average about 0.89%, half the
# cost. The layer basis built on the recent rate said 10:41 and on the raw per-layer cost 12:30, against a
# true cluster at 09:35-09:38. The byte budget rules both out before any judgement is applied, which is why
# this is a refusal and not a down-weighting: it is not that the basis is probably poor here, it is that its
# premise is arithmetically false.
#
# IT ONLY FIRES IN ONE DIRECTION, and that is deliberate rather than an oversight. Recent layers costing MORE
# file than the budget allows is impossible, so it refuses. Recent layers costing LESS than the budget allows
# is perfectly possible -- the remaining layers may genuinely be dearer -- so there is nothing to falsify and
# the basis stands, to be accepted or rejected by the corroboration test like any other.
LAYER_BUDGET_TOL = 0.05      # 5% of slack for sampler slop before a premise is called impossible
# Uniformity, measured rather than assumed: the file share per layer over the first half of the sample window
# against the second half. A two-point comparison is coarse -- it is what a handful of samples can honestly
# support, and it is not a distribution -- but it catches the case this basis dies of, which is a plate whose
# per-layer cost is CHANGING under the sampler. On the live print the two halves differed by a factor of two.
LAYER_UNIFORM_TOL = 0.50

# Bias: the printer's own median print_duration / estimated_time, over files OTHER than this one.
BIAS_MIN_FILES = 3           # fewer than this and there is no measurement, so the slicer is used uncorrected
BIAS_CLAMP = (0.5, 2.0)      # a median outside this is not a bias, it is bad data

# Confidence of each ingredient, 0..1, before `models.eta_confidence` raises it near the end.
CONF_SLICER = 0.30           # a model, and measurably biased per printer
CONF_SLICER_CALIBRATED = 0.40  # ... with this printer's own bias taken out
CONF_PRIOR = 0.50            # one measured run of this exact file
CONF_PRIOR_SPREAD = 0.40     # two or more runs that DISAGREE: we know the print is not repeatable
CONF_PRIOR_AGREEING = 0.76   # two or more that agree to 2%: a measurement, not a model
CONF_OFF_STOCK_CAP = 0.45    # cap on any baseline confidence when the speed factor is not stock
AGREEMENT_RANGE = 0.10       # pace within 10% of the baseline is full corroboration, 0 at 10% apart
# What the layer counter is worth AS A CORROBORATOR -- never as the answer. Below CONF_SLICER on purpose: the
# measurement in the header puts the recent form's 90th-percentile error at 42.76% against 16-31% for an
# uncalibrated slicer estimate, so it is the weakest evidence here, and the since-start form (p90 110.27%) is
# weaker again. A basis this coarse can still tell you that two independent units agree to within 10%.
CONF_LAYER_RECENT = 0.25
CONF_LAYER_SINCE_START = 0.15

# ---- THE LONE-BASIS CAP: WHAT THE CONFIDENCE NUMBER MEANS, IN WORDS
#
# IN WORDS, because it reaches a customer's screen as one: the app shows "Reliable" at 0.75 and above, "Fairly
# sure" from 0.40, and "Rough guess" below that. So this cap says **a finish time resting on ONE basis is at
# most "Fairly sure", and only agreement with an independent basis can earn "Reliable"**. Nothing else in the
# estimate is allowed to buy that word -- not a high percentage, not a long elapsed time.
#
# CHOSEN FROM THE BACKTEST, not from taste. Leave-one-out over 224 completed runs on both of the user's Moonraker
# printers, each predicted only from history that ENDED BEFORE it, |predicted - actual| / actual of the total:
#
#     sources                                    median      p90      worst
#     slicer alone (one basis)          U1        3.11%   31.25%   94702.17%
#                                       SV08      5.08%   16.64%      33.56%
#     prior + slicer, prior agreeing    U1        0.03%    1.28%       6.01%
#                                       SV08      0.00%    0.26%       7.46%
#
# Two independent bases that agree were ~20x better at the 90th percentile than one basis alone. A p90 of 16
# to 31% is two to four hours out on a twelve-hour print: that is not "Reliable" by any reading, and with a
# median of 3 to 5% it is not a "Rough guess" either. So a lone basis sits in the middle of the band the data
# puts it in, and agreement is what lifts it out.
#
# WHAT WENT WRONG WITHOUT IT (found by running this on a live print). `pace_conf` was `min(0.95, 0.2 + progress)` -- a
# function of PROGRESS ALONE, with no reference to whether anything else agreed. A pace-only estimate at 70.61%
# therefore returned 0.91 and read "Reliable" while disagreeing with the slicer by 4% and with a byte-window pace by
# 13%, on a print at 3.0x speed that no prior had ever seen. The corroboration term existed but was wired as `max(conf,
# ...)`, so with `pace_conf` already above every baseline confidence it could never do anything. It was dead code
# wearing the name of the fix.
CONF_LONE_BASIS_CAP = 0.60


def pace_weight(progress: float) -> float:
    """How much of the estimate the observed pace carries, 0 at PACE_FLOOR rising to 1 at BLEND_END."""
    return max(0.0, min(1.0, (progress - PACE_FLOOR) / (BLEND_END - PACE_FLOOR)))


def prior_weight(prior_s: float, slicer_s: float) -> float:
    """The prior's share of the baseline, from how far it and the calibrated slicer disagree.

    MEASURED, by sweeping this against 97 real completed runs on the user's two printers where both a prior and a
    calibrated slicer estimate existed (leave-one-out: each run predicted from history that ENDED BEFORE it). Error is
    |predicted - actual| / actual of the total print time.

        prior alone (weight 1.0)      mean 0.61%   median 0.01%   worst 17.73%
        a flat 0.75                   mean 0.96%   median 0.58%   worst 14.06%
        a flat 0.90                   mean 0.75%   median 0.24%   worst 16.26%
        THIS, 0.05 / 0.15 / 0.50      mean 0.59%   median 0.01%   worst 10.39%

    A FIXED weight is a straight trade of the mean against the tail and does not beat the prior on its own: at
    0.75 the mean nearly doubles to buy a tail of 14%. This one does beat it, on all three figures at once,
    because it spends the slicer only where it is needed. The prior and the slicer disagree by more than 5% on
    4 runs of 97 and by more than 15% on ONE, so 93 prints are unaffected; on the one that drove the old 17.7%
    tail (a single-run prior of 12,233 s against a true 14,870 s, with the calibrated slicer saying 14,417 s --
    3.0% out) the disagreement is itself the evidence that the prior is describing a different print.

    That is the general principle this module leans on twice: a disagreement between two independent sources is
    information, and it is available WITHOUT having to guess which configuration changed. The other use of it is
    the pace override in `blend`.
    """
    if slicer_s <= 0:
        return 1.0
    d = abs(prior_s - slicer_s) / slicer_s
    if d <= PRIOR_TRUST_BELOW:
        return 1.0
    if d >= PRIOR_TRUST_ABOVE:
        return PRIOR_WEIGHT_FLOOR
    span = PRIOR_TRUST_ABOVE - PRIOR_TRUST_BELOW
    return 1.0 - (1.0 - PRIOR_WEIGHT_FLOOR) * (d - PRIOR_TRUST_BELOW) / span


def _pos(v: Any) -> float | None:
    """A strictly positive real, or None. Bools are not numbers here and NaN is not a value."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and f > 0 else None


def _base(name: Any) -> str:
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1]


@dataclass(frozen=True)
class Prior:
    """What this printer's own history says about this exact file. All times are PRINT-clock seconds."""
    print_s: float               # median print_duration of the usable runs
    runs: int
    heatup_s: float              # median (total_duration - print_duration), floored at 0
    spread: float                # (max - min) / median; 0 for a single run

    @property
    def agreeing(self) -> bool:
        return self.runs >= 2 and self.spread <= AGREE_SPREAD


def prior_from_history(rows: Any, filename: str, slicer_s: float | None = None,
                       filament_mm: float | None = None) -> Prior | None:
    """Moonraker `/server/history/list` rows -> the prior for `filename`, or None if nothing qualifies.

    KEYED ON: this printer (the history is the printer's own, so another machine's run can never appear here),
    the file's own base name, a recorded slicer estimate matching this file's within SAME_SLICE_TOL, a filament
    figure within FILAMENT_TOL of the plan, status exactly "completed" (the PRINTER's word, so a cancelled or
    klippy_shutdown run never counts) and a positive `print_duration`.

    DELIBERATELY EXCLUDED, and each for a measured reason:
      * the speed factor, because the history does not record it -- see the module doc for why multiplying by the
        live one is worse than useless, and what guards this instead;
      * a run of the same name on a DIFFERENT printer, which prints at a different speed. It cannot reach here;
      * anything the printer did not call "completed";
      * a re-slice under the same name. `estimated_time` changes when a file is re-sliced, and the run whose
        recorded estimate no longer matches the file now printing is not a run of this print;
      * A "completed" run that evidently did not print the file. Measured on a Snapmaker U1: `QUADTOOL_TEST.gcode` has two
        completed rows whose `print_duration` is 122 s against a 34,793 s estimate. The filament check is what catches
        those, and dropping it would have put a two-minute prior on a ten-hour print.

    The total is the MEDIAN of the survivors, so one odd run does not move it.
    """
    want = _base(filename)
    if not want:
        return None
    prints: list[float] = []
    gaps: list[float] = []
    for r in rows or []:
        if not isinstance(r, dict) or r.get("status") != "completed" or _base(r.get("filename")) != want:
            continue
        pd = _pos(r.get("print_duration"))
        if pd is None:
            continue
        meta = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
        then = _pos(meta.get("estimated_time"))
        if slicer_s and then and abs(then - slicer_s) / slicer_s > SAME_SLICE_TOL:
            continue
        used = _pos(r.get("filament_used"))
        planned = _pos(filament_mm) or _pos(meta.get("filament_total"))
        if used and planned and abs(used - planned) / planned > FILAMENT_TOL:
            continue
        prints.append(pd)
        td = _pos(r.get("total_duration"))
        gaps.append(max(0.0, td - pd) if td else 0.0)
    if not prints:
        return None
    med = statistics.median(prints)
    return Prior(print_s=med, runs=len(prints), heatup_s=statistics.median(gaps),
                 spread=(max(prints) - min(prints)) / med if len(prints) > 1 else 0.0)


@dataclass(frozen=True)
class Bias:
    factor: float                # multiply a slicer estimate by this
    files: int                   # how many distinct OTHER files it was measured over


def slicer_bias(rows: Any, exclude_filename: str = "") -> Bias | None:
    """This printer's measured slicer bias: median(print_duration / estimated_time), or None if unmeasurable.

    One value per distinct FILE (its own median), so thirty-three runs of one plate do not outvote everything else.
    The file being predicted is excluded, because its own runs are already the prior and must not be counted twice.
    Measured on the user's machines: 0.968 on the U1, 1.130 on the SV08 Max -- a real, stable, per-printer
    correction worth more than the 13% it removes on the Sovol.

    Requires BIAS_MIN_FILES distinct files, and refuses a median outside BIAS_CLAMP: beyond that it is not a
    bias but bad data, and a wrong correction is worse than none.
    """
    skip = _base(exclude_filename)
    per_file: dict[str, list[float]] = {}
    for r in rows or []:
        if not isinstance(r, dict) or r.get("status") != "completed":
            continue
        name = _base(r.get("filename"))
        if not name or name == skip:
            continue
        pd = _pos(r.get("print_duration"))
        meta = r.get("metadata") if isinstance(r.get("metadata"), dict) else {}
        est = _pos(meta.get("estimated_time"))
        if pd is None or est is None:
            continue
        ratio = pd / est
        if not BIAS_CLAMP[0] <= ratio <= BIAS_CLAMP[1]:
            continue        # a 122 s "completed" run of a ten-hour file is not evidence about the slicer
        per_file.setdefault(name, []).append(ratio)
    if len(per_file) < BIAS_MIN_FILES:
        return None
    med = statistics.median(statistics.median(v) for v in per_file.values())
    if not BIAS_CLAMP[0] <= med <= BIAS_CLAMP[1]:
        return None
    return Bias(factor=med, files=len(per_file))


def _count(v: Any) -> int | None:
    """A layer counter as a positive whole number, or None. `print_stats.info` is `{}` on some firmware and on
    some files, and the keys are absent, `None` or `0` rather than reliably present -- so every one of those
    means THE BASIS DOES NOT EXIST. It never means a default."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if f != f or f < 1 or f != int(f):
        return None
    return int(f)


@dataclass(frozen=True)
class LayerBasis:
    """A total print time derived from the layer counter. All times are PRINT-clock seconds."""
    total_s: float
    seconds_per_layer: float
    layers_left: float
    window: str                  # "the last N layers" | "every layer so far" -- WHICH rate produced it
    span_layers: float           # how many layers the rate was measured over


def layer_basis(current_layer: Any, total_layer: Any, print_duration_s: Any,
                samples: Any = None, byte_progress: Any = None) -> LayerBasis | None:
    """`(total_layer - current_layer) * seconds_per_layer`, or None when the counter cannot support it.

    A SECOND OPINION, NOT AN ANSWER. Nothing in this module lets the return value move a finish time; it
    reaches `blend` only through `_corroboration`, where it can raise confidence by agreeing with the pace and
    lower it by disagreeing. The measurement that put it in that role rather than in the arithmetic is in the
    module header: head to head on 229 real mid-print instants it was 7x worse than the pace at the median and
    4x worse at the 90th percentile, with a tail the pace never goes near. It is independent of progress, and
    that is all it is good for.

    WHICH RATE:

      * A RECENT rate -- `(pd - pd0) / (layer - layer0)` from a sample at least LAYER_RECENT_MIN_SPAN layers
        back -- is PREFERRED whenever the caller has the samples for one, and over the widest sample available
        (467 instants, five runs, four files) it measured twice as good as the alternative, 12.08% against
        25.42% at the median. Layers are not uniform: on a part with a wide base the
        early layers cost several times the late ones, and on the live plate the per-layer cost nearly doubled
        mid-print when the speed factor moved. A recent rate tracks that; a since-start average cannot.
      * A SINCE-START average -- `pd / (current_layer - 0.5)` -- is the fallback for a caller that kept no
        samples. `LayerBasis.window` says which one produced the number, so a caller never has to guess, and
        `blend` reports it to the customer in those words.

    THE HALF-LAYER. `current_layer` is the layer IN PROGRESS, so `current_layer - 1` layers are finished and
    some fraction of the current one is. The expected fraction is a half, so the work done is
    `current_layer - 0.5` layers and the work left is `total_layer - current_layer + 0.5`. Using whole numbers
    biases the estimate in one direction or the other by a layer, which on a 115-layer plate is 0.9%.

    EVERY WAY THIS REFUSES, each because the alternative is inventing data:
      * `current_layer` absent, None, 0, negative or not a whole number -> None.
      * `total_layer` absent while `current_layer` is present -> None. Knowing the rate without knowing how many
        layers are left tells you nothing about a finish time.
      * `current_layer > total_layer` -> None. The pair is inconsistent and neither half can be trusted.
      * a since-start average below LAYER_MIN_CURRENT -> None. At layer 3 the brim layer is a third of the
        average; the trap is one atypical layer setting the rate for all of them.
      * `print_duration_s` not positive -> None.
      * FEWER THAN LAYER_RECENT_MIN_SPAN completed transitions -> no recent rate, because a rate measured
        across one or two transitions through a slow poll is sampler noise wearing a number's clothes. It was
        measured: one transition seen through a 110 s sampler read as 11:22 against a true cluster at
        09:19-09:41. The code declines rather than answers.
      * a STALLED counter (no sample far enough back) -> falls back to the since-start average, which is still
        true. It never divides by zero and it never concludes the print has stopped: a tall single-layer feature
        legitimately holds the counter still for a long time.
      * a BACKWARDS counter -> any sample at or beyond the current layer simply fails the span test and is
        ignored, so a counter that went back takes the since-start fallback rather than a negative rate.
      * THE BYTE BUDGET SAYS THE PREMISE IS FALSE -> None, and this is the one refusal that is arithmetic
        rather than caution. See the header: the file share the measured layers consumed, over the layers
        left, cannot exceed the file share that remains. `byte_progress` is `virtual_sdcard.progress`, and
        `samples` may carry it as a third element `(print_duration_s, current_layer, byte_progress)`.
      * THE PER-LAYER COST IS MOVING -> None. Uniformity is measured across the window's two halves, not
        assumed from the plate looking repetitive.

    Both byte tests are SKIPPED, not failed, when the byte position is absent: a test that cannot run must
    never be the reason a basis is refused.
    """
    cl = _count(current_layer)
    tl = _count(total_layer)
    pd = _pos(print_duration_s)
    if cl is None or tl is None or pd is None or cl > tl:
        return None
    layers_left = tl - cl + MID_LAYER
    bp = _frac(byte_progress)
    seen = _first_sightings(samples, cl)

    # A recent rate, if the caller kept samples. Prefer the MOST RECENT window with enough span: it is the one
    # that best describes the layers about to be printed.
    best: tuple[float, float, float | None] | None = None   # (span, seconds_per_layer, byte_progress_then)
    for layer0 in sorted(seen, reverse=True):
        then, bp0 = seen[layer0]
        span = cl - layer0
        elapsed = pd - then
        if span < LAYER_RECENT_MIN_SPAN or elapsed <= 0:
            continue                              # stalled, backwards, or too short to be a rate
        best = (float(span), elapsed / span, bp0)
        break
    if best is not None:
        span, spl, bp_then = best
        if not _layers_can_be_typical(bp, bp_then, span, layers_left):
            return None                           # the byte budget says the premise is false -- see the header
        if not _layer_cost_is_steady(cl, pd, bp, seen):
            return None                           # the per-layer cost is changing under us
        return LayerBasis(pd + spl * layers_left, spl, layers_left,
                          f"the last {int(span)} layers", span)

    if cl < LAYER_MIN_CURRENT:
        return None
    done = cl - MID_LAYER
    # The same budget test, with the window being the whole print: a since-start average that needs more file
    # than remains is impossible for exactly the same reason.
    if not _layers_can_be_typical(bp, 0.0 if bp is not None else None, done, layers_left):
        return None
    spl = pd / done
    return LayerBasis(pd + spl * layers_left, spl, layers_left, "every layer so far", done)


def _first_sightings(samples: Any, before_layer: int) -> dict[int, tuple[float, float | None]]:
    """`{layer: (earliest print_duration, byte position then)}` for layers already finished.

    THE FIRST SIGHTING OF A LAYER IS A BOUNDARY; a later sample of the same layer is part-way through it. A
    poll every ~110 s against a ~400 s layer gives three or four samples per layer, so using them as they
    arrive makes "the file share per layer" a share of a PARTIAL layer and understates it -- which would have
    let a plate whose cost is plainly moving read as steady. Collapsing to first sightings also removes an
    order dependence: the rate no longer varies with the order the caller happened to store its samples in.
    Only layers strictly before the current one are kept; the layer in progress has no boundary yet.
    """
    seen: dict[int, tuple[float, float | None]] = {}
    for s in samples or []:
        try:
            then, layer0 = _pos(s[0]), _count(s[1])
            bp0 = _frac(s[2]) if len(s) > 2 else None
        except (TypeError, IndexError, KeyError):
            continue
        if then is None or layer0 is None or layer0 < LAYER_FIRST_TYPICAL or layer0 >= before_layer:
            continue                              # a window starting at layer 1 would carry the brim's cost
        old = seen.get(layer0)
        if old is None or then < old[0]:
            seen[layer0] = (then, bp0)
    return seen


def _frac(v: Any) -> float | None:
    """A 0..1 fraction, or None. `virtual_sdcard.progress` is the only caller's source and it is already
    0..1; anything outside that is not a file position and is refused rather than clamped."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and 0.0 <= f <= 1.0 else None


def _layers_can_be_typical(bp: float | None, bp_then: float | None,
                           span: float, layers_left: float) -> bool:
    """Could the layers still to come cost what the measured ones cost, given the file left? BYTES DECIDE.

    `bp` is the byte position now, `bp_then` the byte position at the start of the measuring window. The file
    share those `span` layers consumed, extrapolated over `layers_left`, cannot exceed the share that is
    actually left -- the file does not get longer. True when it fits or when there is nothing to test with:
    with no byte position this test cannot run, and a test that cannot run must not refuse a basis.
    """
    if bp is None or bp_then is None or span <= 0 or layers_left <= 0:
        return True
    share_left = 1.0 - bp
    per_layer = (bp - bp_then) / span
    if per_layer <= 0:
        return True                               # no file consumed over the window: nothing is implied
    return per_layer * layers_left <= share_left * (1.0 + LAYER_BUDGET_TOL)


def _layer_cost_is_steady(cl: int, pd: float, bp: float | None,
                          seen: dict[int, tuple[float, float | None]]) -> bool:
    """Is the file share per layer HOLDING, or changing under the sampler? Measured, not assumed.

    The window is split at a LAYER BOUNDARY and the file share per layer compared across the two halves. Wide
    apart and the layers are not uniform in the only sense that matters here -- the cost is moving -- so the
    basis stands down. True when there is not enough to judge with: this test exists to refuse a basis it has
    caught, never to refuse one it could not look at.
    """
    if bp is None:
        return True
    pts = sorted((l, b) for l, (_, b) in seen.items() if b is not None)
    if len(pts) < 3:
        return True
    mid = pts[len(pts) // 2]
    first_span, late_span = mid[0] - pts[0][0], cl - mid[0]
    if first_span <= 0 or late_span <= 0:
        return True
    early = (mid[1] - pts[0][1]) / first_span
    late = (bp - mid[1]) / late_span
    if early <= 0 or late <= 0:
        return True
    return abs(late - early) / early <= LAYER_UNIFORM_TOL


@dataclass(frozen=True)
class Blend:
    remaining_s: float           # WALL-clock seconds from now until the finish instant, >= 0
    confidence: float            # 0..1, before models.eta_confidence's near-the-end raise
    method: str                  # pace | slicer | prior | prior+slicer | blend
    weight_on_pace: float
    basis: str                   # plain English, for the customer
    sources: tuple[str, ...] = field(default=())   # which of prior / slicer / pace the number rests on
    # Independent bases that AGREE with the number without contributing to it -- the whole reason `confidence`
    # is allowed above CONF_LONE_BASIS_CAP. Kept separate from `sources` deliberately: `sources` answers "what
    # is this number made of", and a corroborator is not an ingredient. Conflating them would have the layer
    # counter appear to be moving a finish time it is explicitly not allowed to move.
    corroborated_by: tuple[str, ...] = field(default=())

    @property
    def measured(self) -> bool:
        """Did anything the PRINTER is doing contribute to this number, or is it entirely a model?

        This gates `models.eta_confidence`'s near-the-end raise, and that gate is the point. The raise exists
        because "twenty minutes left" is nearly certain however little we understand of the print -- but that
        reasoning holds only when the twenty minutes is a MEASUREMENT. With no pace in the number, "twenty
        minutes left" is itself the claim being made, so raising confidence on the strength of it would stamp
        "Reliable" on a slicer's guess. Found by review: with `print_duration` absent while progress runs on, a
        baseline-only estimate could reach 0.95.
        """
        return self.weight_on_pace > 0.0


def _hm(seconds: float) -> str:
    m = int(round(seconds / 60))
    return f"{m // 60} h {m % 60:02d} m" if m >= 60 else f"{m} m"


# ---- THE FILE'S OWN CLAIM IS A FENCE, NOT A SOURCE.
# -- a 28 h 35 m file read "done Sun 03:35" on a Monday. Whatever produced a total, before the print has run a third of its
# length it may not be more than PLAUSIBLE_HIGH times, or less than PLAUSIBLE_LOW times, what the FILE ITSELF says. Measured
# per-file ratios of real print time to slicer estimate span 0.836 to 1.746 (see the module header), so the fence is wide
# enough that no real print touches it and narrow enough that a 4.4x extrapolation cannot pass. Past a third the pace is a
# measurement and may overrule the file; a print genuinely running 3x slow says so then, not at 1%.
PLAUSIBLE_LOW = 0.4
PLAUSIBLE_HIGH = 2.5


def within_the_files_claim(total_s: float, slicer_s: float | None, progress: float) -> bool:
    """False when `total_s` (a whole-print time on the print clock) is wildly outside the slicer's own figure
    for a print that has not yet run a third of its length. True whenever there is no claim to compare with."""
    claim = _pos(slicer_s)
    if claim is None or progress >= BLEND_END or total_s <= 0:
        return True
    return PLAUSIBLE_LOW <= total_s / claim <= PLAUSIBLE_HIGH


def blend(progress: float, print_duration_s: float | None, *, slicer_s: float | None = None,
          prior: Prior | None = None, bias: Bias | None = None, wall_gap_s: float | None = None,
          speed_factor: float | None = None, paused: bool = False,
          layer: Any = None, total_layers: Any = None, layer_samples: Any = None,
          byte_progress: Any = None) -> Blend | None:
    """The estimate, or None when there is honestly nothing to say.

    `progress` is 0..1. `print_duration_s` is the PRINT clock. `wall_gap_s` is
    `total_duration - print_duration`, i.e. heat-up plus any pause already taken. `speed_factor` is
    `gcode_move.speed_factor` as read from the printer; it is never multiplied into the answer.

    `layer` / `total_layers` are `print_stats.info`'s `current_layer` / `total_layer`, and `layer_samples` is
    an optional sequence of earlier `(print_duration_s, current_layer)` observations -- or
    `(print_duration_s, current_layer, byte_progress)`, which is what the driver supplies and what the byte
    tests below need. They reach the
    CONFIDENCE and nothing else: see the layer-basis section of the header for the two measurements that put
    them there rather than in the arithmetic. Pinned by
    `test_the_layer_counter_never_moves_the_finish_time`.

    `byte_progress` is `virtual_sdcard.progress`, the file position, and it is NOT a fourth source. It is the
    conserved budget that can prove a layer basis impossible -- see LAYER_BUDGET_TOL. Passing it can only ever
    REMOVE a corroborator, so it can lower confidence and never raise it.

    THE FENCE: an answer whose whole-print time is outside `within_the_files_claim` is withheld (None) rather
    than shown. Pinned by `test_the_files_own_claim_fences_every_early_estimate`.
    """
    out = _blend(progress, print_duration_s, slicer_s=slicer_s, prior=prior, bias=bias, wall_gap_s=wall_gap_s,
                 speed_factor=speed_factor, paused=paused, layer=layer, total_layers=total_layers,
                 layer_samples=layer_samples, byte_progress=byte_progress)
    if out is None:
        return None
    p = max(0.0, min(1.0, progress if isinstance(progress, (int, float)) and not isinstance(progress, bool) else 0.0))
    pd = _pos(print_duration_s) or 0.0
    if not within_the_files_claim(pd + out.remaining_s, slicer_s, p):
        return None
    return out


def _blend(progress: float, print_duration_s: float | None, *, slicer_s: float | None = None,
           prior: Prior | None = None, bias: Bias | None = None, wall_gap_s: float | None = None,
           speed_factor: float | None = None, paused: bool = False,
           layer: Any = None, total_layers: Any = None, layer_samples: Any = None,
           byte_progress: Any = None) -> Blend | None:
    p = max(0.0, min(1.0, progress if isinstance(progress, (int, float)) and not isinstance(progress, bool)
                     else 0.0))
    pd = _pos(print_duration_s) or 0.0
    slicer_raw = _pos(slicer_s)
    sf = _pos(speed_factor)
    off_stock = sf is not None and abs(sf - 1.0) > STOCK_SPEED_TOL

    pace_total = pd / p if (p > PACE_FLOOR and pd > 0) else None

    # The layer counter, as a corroborator only. It never enters `total` below -- grep this function for
    # `lay` and the only uses are the confidence call and the sentence that names it to the customer.
    lay = layer_basis(layer, total_layers, pd, layer_samples, byte_progress)
    lay_worth = (CONF_LAYER_RECENT if lay is not None and lay.window != "every layer so far"
                 else CONF_LAYER_SINCE_START)

    # ---- the baseline: prior and slicer, each on the print clock
    slicer_total = slicer_raw
    slicer_conf = CONF_SLICER
    if slicer_raw is not None and bias is not None:
        slicer_total = slicer_raw * bias.factor
        slicer_conf = CONF_SLICER_CALIBRATED
    base: float | None = None
    base_conf = 0.0
    method = ""
    base_name = ""
    base_sources: tuple[str, ...] = ()
    disagree = 0.0
    if prior is not None and slicer_total is not None:
        pw = prior_weight(prior.print_s, slicer_total)
        disagree = abs(prior.print_s - slicer_total) / slicer_total
        base = pw * prior.print_s + (1 - pw) * slicer_total
        method = "prior+slicer"
        base_sources = ("prior", "slicer")
        base_name = ("your last run of this file" if prior.runs == 1 else
                     f"your last {prior.runs} runs of this file")
        if pw < 1.0:
            base_name += " and the slicer's estimate"
    elif prior is not None:
        base, method, base_sources = prior.print_s, "prior", ("prior",)
        base_name = f"your last {prior.runs} runs of this file" if prior.runs > 1 else "your last run of this file"
    elif slicer_total is not None:
        base, method, base_sources = slicer_total, "slicer", ("slicer",)
        base_name = "the slicer's estimate"
    if prior is not None:
        # A prior whose own runs AGREE is a measurement, not a model, and the gap is measured: over the same 97
        # runs, an agreeing prior was wrong by 0.23% on average against 1.00% for a disagreeing one.
        base_conf = (CONF_PRIOR_AGREEING if prior.agreeing else
                     CONF_PRIOR_SPREAD if prior.runs >= 2 else CONF_PRIOR)
        if disagree > PRIOR_TRUST_BELOW:
            # The prior and the slicer do not agree, so one of them is describing a different print and we do
            # not know which. Fall back towards what the slicer alone would deserve, over the same span the
            # weight uses, so the number and the confidence in it move together.
            t = min(1.0, (disagree - PRIOR_TRUST_BELOW) / (PRIOR_TRUST_ABOVE - PRIOR_TRUST_BELOW))
            base_conf = base_conf + (slicer_conf - base_conf) * t
    elif base is not None:
        base_conf = slicer_conf
    if base is not None and off_stock:
        # The baseline describes a run at a speed we cannot look up. Still used -- it is usually right, and
        # dropping a 0.1%-spread prior for a dial setting that measurably bought 11% would be the worse error --
        # but it is not allowed to read as a measurement.
        base_conf = min(base_conf, CONF_OFF_STOCK_CAP)

    # ---- no baseline at all: pace, or nothing
    if base is None:
        if pace_total is None or p < PACE_ONLY_FLOOR:
            return None
        rem = pd * (1 - p) / p
        # The layer counter may be the ONLY other thing we have here, and then it is the only reason this
        # estimate can read as anything better than a single unchecked extrapolation.
        conf, corrob = _measured_conf(p, pace_total, [("layer", lay.total_s, lay_worth)] if lay else [])
        basis = "Based on how the print is actually going."
        if corrob:
            basis += f" The layer count ({lay.window}) agrees with it."
        return Blend(max(0.0, rem), round(max(0.0, min(1.0, conf)), 2), "pace", 1.0,
                     _prefix(paused, rem, sf) + basis, ("pace",), corrob)

    # ---- the hand-over
    w = pace_weight(p) if pace_total is not None else 0.0
    forced = False
    if pace_total is not None and p >= DISAGREE_FLOOR and abs(pace_total - base) / base > DISAGREE_HARD:
        w, forced = 1.0, True

    total = base if w <= 0.0 else (1 - w) * base + w * pace_total
    remaining = max(0.0, total * (1 - p))
    if prior is not None and wall_gap_s is not None:
        # Heat-up the customer has not yet waited through. Zero once extrusion has started; see the module doc.
        remaining += max(0.0, prior.heatup_s - max(0.0, wall_gap_s))

    corrob: tuple[str, ...] = ()
    if w >= 1.0:
        method, sources = "pace", ("pace",)
        # THE NUMBER is the pace alone past the hand-over, and the other bases CORROBORATE it: confidence is
        # about the size of the possible error, not about which formula produced the number. Without a lift
        # here the customer watches confidence FALL as the print progresses -- 0.73 from four agreeing prior
        # runs at 20% through, then 0.53 from pace alone at a third -- which is the exact complaint behind
        # `models.eta_confidence` ("a build due to finish in 5 minutes and the eta is 'fairly'"), arriving
        # from the other direction. A baseline the pace FLATLY contradicts has already been dropped by the
        # override above and is deliberately not offered as a corroborator when `forced`.
        others = [] if forced else [("+".join(base_sources) or "baseline", base, base_conf)]
        if lay is not None:
            others.append(("layer", lay.total_s, lay_worth))
        conf, corrob = _measured_conf(p, pace_total, others)
        if forced:
            basis = ("Based on how the print is actually going. It is running very differently from "
                     f"{base_name}, so that is no longer being used.")
            if off_stock and sf is not None:
                basis = (f"Running at {round(sf * 100)}% speed. Based on how the print is actually going, "
                         f"because {base_name} no longer matches it.")
        else:
            basis = "Based on how the print is actually going."
    else:
        # Before the hand-over the number is mostly the baseline, so confidence is mostly the baseline's. The
        # pace's own share is capped and lifted by agreement exactly as it is past the hand-over, so the two
        # sides of the hand-over cannot disagree about what a corroborated pace is worth.
        pc = min(CONF_LONE_BASIS_CAP, 0.2 + p)
        if w > 0 and pace_total is not None:
            others = [("+".join(base_sources) or "baseline", base, base_conf)]
            if lay is not None:
                others.append(("layer", lay.total_s, lay_worth))
            pc, corrob = _measured_conf(p, pace_total, others)
        conf = (1 - w) * base_conf + w * pc
        if w <= 0.0:
            sources = base_sources
            basis = f"Based on {base_name}, until the print has run long enough to measure its own pace."
        else:
            method, sources = "blend", base_sources + ("pace",)
            basis = (f"Based on {base_name} ({round((1 - w) * 100)}%) and how the print is actually going "
                     f"({round(w * 100)}%).")
        if disagree > PRIOR_TRUST_BELOW:
            # Its own sentence, not a clause wedged into the middle of the one above: the first attempt read
            # "...and the slicer's estimate, which do not agree (94%) and how the print is actually going (6%)",
            # where the percentages and the caveat fight each other.
            basis += " Your history and the slicer do not agree about this file, so it is less certain."
        if off_stock and sf is not None:
            basis = f"Running at {round(sf * 100)}% speed, which your history does not record. " + basis
    if lay is not None and "layer" in corrob:
        # Worth a sentence precisely because it is a DIFFERENT unit: a customer who can see that the layer
        # count and the clock tell the same story has a reason to believe the number that the percentage
        # alone does not give them. Said only when it is true -- a layer count that disagrees is not
        # mentioned here, it is already absent from the confidence.
        basis += f" The layer count ({lay.window}) agrees with it."
    return Blend(remaining, round(max(0.0, min(1.0, conf)), 2), method, w,
                 _prefix(paused, remaining, sf if not off_stock else None) + basis, sources, corrob)


def _corroboration(pace_total: float, base: float) -> float:
    """How much two independent totals back each other up: 1 when identical, 0 at AGREEMENT_RANGE apart."""
    if base <= 0:
        return 0.0
    return max(0.0, 1.0 - abs(pace_total - base) / base / AGREEMENT_RANGE)


def _measured_conf(progress: float, pace_total: float,
                   others: list[tuple[str, float, float]]) -> tuple[float, tuple[str, ...]]:
    """Confidence in a pace-derived total, and WHICH independent bases corroborated it.

    ONE BASIS IS CAPPED; AGREEMENT LIFTS IT. The cap is CONF_LONE_BASIS_CAP and the reasoning and the numbers
    behind it are there. The lift is

        conf = lone + (1 - lone) * agreement * what_that_basis_is_itself_worth

    so it takes BOTH halves. A basis that agrees exactly but is itself feeble (an uncorrected slicer estimate,
    0.30) lifts a little; a basis worth 0.76 because its own runs agree to 2% lifts a lot; a basis that
    disagrees by AGREEMENT_RANGE or more lifts nothing at all and the estimate stays capped. That second
    factor is what stops the old failure from coming back in a new costume: corroboration by something we have
    measured to be unreliable is not corroboration, and it must not be able to buy the word "Reliable" on its
    own.

    The best single corroborator wins rather than the sum, because two weak sources agreeing with the pace are
    not independent evidence of each other -- they are each independently weak, and adding them up would
    manufacture certainty out of two guesses.

    THE RESULT CAN EXCEED THE CORROBORATOR'S OWN CONFIDENCE, and that is intended rather than a leak. An
    agreeing four-run prior is worth CONF_PRIOR_AGREEING (0.76) BY ITSELF, before the print has shown anything;
    once the machine's own measured pace independently lands on the same total, there are two bases agreeing
    and that is strictly more evidence than either. The backtest says so too -- one basis was wrong by 16-31%
    at the 90th percentile, two agreeing ones by 0.26-1.28%. What may NOT happen is an uncorroborated estimate
    exceeding the cap, and `test_a_lone_basis_cannot_read_reliable_however_far_in_it_is` is the pin on that.
    """
    lone = min(CONF_LONE_BASIS_CAP, 0.2 + progress)
    best, names = 0.0, []
    for name, total, worth in others:
        c = _corroboration(pace_total, total)
        if c > 0.0:
            names.append(name)
            best = max(best, c * worth)
    return lone + (1.0 - lone) * best, tuple(names)


def _prefix(paused: bool, remaining: float, sf: float | None) -> str:
    """While paused the WORK left is fixed but the finish INSTANT slides, so say which is which."""
    if not paused:
        return ""
    return (f"Paused. About {_hm(remaining)} of printing left; the finish time moves on for as long as it "
            f"stays paused. ")
