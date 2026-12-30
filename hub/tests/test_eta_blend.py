"""The blended finish-time estimate: three sources, the hand-over across the first third, and pauses.

Every history row here has the shape and the NUMBERS of real rows pulled read-only from the user's own two Klipper
machines (`/server/history/list`, 200 rows from the Snapmaker U1 and 127 from the Sovol SV08 Max), so a test that passes
here is not passing against a shape that only exists in this file.
"""
from datetime import datetime, timezone

import pytest

from printerpilot_hub import eta_blend
from printerpilot_hub.drivers import moonraker

NOW = datetime(2026, 10, 5, 1, 0, 0, tzinfo=timezone.utc)

# Four real completed runs of `10x_Owl_Beacon_U1_5h48m.gcode` on the U1, trimmed to the fields used here.
BUTTER_EST = 22610.0
BUTTER_FIL = 63301.6


def row(print_duration, total_duration, *, filename="10x_Owl_Beacon_U1_5h48m.gcode", status="completed",
        est=BUTTER_EST, filament=BUTTER_FIL, plan=BUTTER_FIL):
    return {"filename": filename, "status": status, "print_duration": print_duration,
            "total_duration": total_duration, "filament_used": filament,
            "metadata": {"estimated_time": est, "filament_total": plan}}


BUTTER_HISTORY = [row(23148.2, 23268.3), row(23148.3, 23281.4), row(23155.0, 23270.1), row(22706.0, 22833.0)]

# Enough OTHER files, with the U1's real ratios, for `slicer_bias` to have something to measure.
OTHER_FILES = [
    row(46162.0, 46772.0, filename="Borealis_v1.0_PLA_12h46m.gcode", est=48665.0, filament=1.0, plan=1.0),
    row(23954.0, 24562.0, filename="Token_V5_PLA_6h19m.gcode", est=24206.0, filament=1.0, plan=1.0),
    row(14236.0, 14860.0, filename="20up_Macaroon_PLA_4h9m.gcode", est=14715.0, filament=1.0, plan=1.0),
    row(30749.0, 31357.0, filename="45up_Macaroon_PLA_8h14m.gcode", est=31913.0, filament=1.0, plan=1.0),
]


# ---------------- pauses: the thing that must not lie in either direction ----------------
def test_a_pause_does_not_move_the_remaining_work():
    """ASSERTION: an hour of pause leaves `remaining_s` IDENTICAL, and the naive wall-clock pace would have
    added two hours of fictional work at the halfway point.

    This is the whole reason every source in `eta_blend` lives on the PRINT clock. Klipper freezes
    `print_duration` while paused and progress cannot move either, so `print_duration / progress` is the same
    number before and after. `total_duration` grows through the pause, which is why using it would lie.
    """
    before = eta_blend.blend(0.50, 10_000.0, wall_gap_s=400.0, slicer_s=20_000.0)
    after = eta_blend.blend(0.50, 10_000.0, wall_gap_s=400.0 + 3600.0, slicer_s=20_000.0, paused=True)
    assert before is not None and after is not None
    assert after.remaining_s == pytest.approx(before.remaining_s)

    naive_wall_pace = (400.0 + 3600.0 + 10_000.0) / 0.50 * 0.50
    assert naive_wall_pace - before.remaining_s == pytest.approx(4000.0, abs=1.0)


def test_resuming_is_not_treated_as_catching_up():
    """ASSERTION: the estimate just after a two-hour pause ends equals the estimate just before it began, even
    though the WALL gap has grown by two hours between the two.

    The other direction of the same bug. Nothing is "made up" on resume, so the number cannot be absurdly
    optimistic; it is simply the number it always was. The two calls differ in `wall_gap_s` -- which is what a
    pause does to Klipper -- so a pace computed on the wall clock would be visibly different here.
    """
    before = eta_blend.blend(0.40, 8_000.0, wall_gap_s=400.0, slicer_s=20_000.0, paused=False)
    resumed = eta_blend.blend(0.40, 8_000.0, wall_gap_s=400.0 + 7_200.0, slicer_s=20_000.0, paused=False)
    assert before is not None and resumed is not None
    assert resumed.remaining_s == pytest.approx(before.remaining_s)


def test_a_paused_estimate_says_the_finish_time_keeps_moving():
    """ASSERTION: the basis of a paused estimate says the work left is fixed and the finish time is not.

    The remaining WORK is constant; the finish INSTANT slides one second per second. Both are true and the
    customer must not have to work out which the number on screen is.
    """
    est = eta_blend.blend(0.40, 8_000.0, wall_gap_s=5_000.0, slicer_s=20_000.0, paused=True)
    assert est is not None
    assert est.basis.startswith("Paused.")
    assert "finish time moves on" in est.basis


# ---------------- never a number with no basis, never a finish in the past ----------------
def test_with_no_baseline_and_no_measurable_pace_it_says_nothing():
    """ASSERTION: `blend` returns None rather than a number when it has nothing to go on.

    A first print of an unsliced-metadata file, nine minutes in and 0.5% done: that is the exact state in which a
    finish time eleven minutes in the past reached the user's phone. "Estimating" is the honest answer here and None
    is how this module says it.
    """
    assert eta_blend.blend(0.005, 540.0) is None
    assert eta_blend.blend(0.0, 0.0) is None


def test_the_remaining_time_is_never_negative():
    """ASSERTION: remaining_s >= 0 for every source and every progress, so a finish instant computed as
    `now + remaining` can never land in the past."""
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    for p in (0.001, 0.01, 0.02, 0.1, 0.33, 0.5, 0.9, 0.99, 1.0):
        for kw in ({}, {"slicer_s": BUTTER_EST}, {"prior": prior}, {"prior": prior, "slicer_s": BUTTER_EST}):
            est = eta_blend.blend(p, 20_000.0, **kw)
            if est is not None:
                assert est.remaining_s >= 0.0, (p, kw)


# ---------------- the hand-over ----------------
def test_the_handover_runs_from_one_percent_to_a_third_and_is_complete_there():
    """ASSERTION: the pace carries exactly 0 at 1%, exactly 1 at a third and after, and rises monotonically in
    between. This is the curve the user asked for: reweight over the first third, then be fully in the
    extrapolation."""
    assert eta_blend.pace_weight(0.0) == 0.0
    assert eta_blend.pace_weight(0.01) == 0.0
    assert eta_blend.pace_weight(1 / 3) == 1.0
    assert eta_blend.pace_weight(0.9) == 1.0
    assert eta_blend.pace_weight(1 / 6) == pytest.approx(0.5, abs=0.02)
    ws = [eta_blend.pace_weight(i / 1000) for i in range(0, 1001)]
    assert all(b >= a for a, b in zip(ws, ws[1:]))


def test_the_handover_has_no_jump_at_either_end():
    """ASSERTION: stepping across 1% and across a third moves the estimate by under a minute, on a print whose
    measured pace is 20% SLOWER than its baseline -- so a hand-over implemented as a step rather than a ramp
    would jump by over an hour here and be caught.

    A customer watching the screen must not see the finish time lurch as the method changes under it. The
    off-schedule pace is the point: with a print running exactly to its baseline, every shape of hand-over
    looks continuous and the test would pin nothing.
    """
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    assert prior is not None
    pace_total = prior.print_s * 1.20          # 20% off the baseline: inside DISAGREE_HARD, so no override
    for edge in (0.01, 1 / 3):
        lo = eta_blend.blend(edge - 1e-4, pace_total * (edge - 1e-4), prior=prior, slicer_s=BUTTER_EST)
        hi = eta_blend.blend(edge + 1e-4, pace_total * (edge + 1e-4), prior=prior, slicer_s=BUTTER_EST)
        assert lo is not None and hi is not None
        assert abs(hi.remaining_s - lo.remaining_s) < 60.0, edge
    # And the ramp really did travel the whole way: the two ends differ by about the baseline/pace gap.
    at_floor = eta_blend.blend(0.01, pace_total * 0.01, prior=prior, slicer_s=BUTTER_EST)
    at_end = eta_blend.blend(1 / 3, pace_total / 3, prior=prior, slicer_s=BUTTER_EST)
    assert at_floor is not None and at_end is not None
    assert at_floor.weight_on_pace == 0.0 and at_end.weight_on_pace == 1.0


def test_early_on_the_estimate_leans_on_the_baseline_not_the_pace():
    """ASSERTION: at 2% through, a pace saying the print will take FOUR TIMES as long moves the answer by less
    than 10%, not by the 300% it would move if the pace were believed. At 50% the pace is the whole answer.

    Measured justification: M73 reports whole percent, so at 1-2% the pace carries +/- 25-50% of pure quantisation
    error. Believing it there is what put a finish time in the past on the user's phone. The ramp is what converts "the
    pace is screaming" into a 9% nudge rather than a new estimate.
    """
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    baseline_only = eta_blend.blend(0.02, 0.0, prior=prior, slicer_s=BUTTER_EST)
    early = eta_blend.blend(0.02, 23_148.0 * 4 * 0.02, prior=prior, slicer_s=BUTTER_EST)
    assert baseline_only is not None and early is not None
    assert early.weight_on_pace < 0.05
    drift = (early.remaining_s - baseline_only.remaining_s) / baseline_only.remaining_s
    assert 0.0 < drift < 0.10, drift          # moved towards the pace, but only just
    late = eta_blend.blend(0.50, 23_148.0 * 0.50, prior=prior, slicer_s=BUTTER_EST)
    assert late is not None and late.weight_on_pace == 1.0


def test_the_pace_uses_the_whole_print_so_far_not_a_recent_slice():
    """ASSERTION: the pace total is exactly `print_duration / progress`, i.e. cumulative from the print's start.

    A two-minute window said one of the user's prints would finish at 06:06 and a four-minute window said 08:10. Short
    windows lie, so no window shorter than the whole print is used anywhere in this module.
    """
    est = eta_blend.blend(0.50, 11_000.0)
    assert est is not None
    assert est.method == "pace"
    assert est.remaining_s == pytest.approx(11_000.0)      # total 22,000, half of it left


# ---------------- a prior from a different configuration ----------------
def test_a_baseline_the_pace_flatly_contradicts_is_dropped():
    """ASSERTION: a baseline more than DISAGREE_HARD away from the measured pace is discarded the moment the
    pace exists, the method becomes `pace` alone, and the basis SAYS the old source stopped being used.

    This is what makes a prior recorded under a different configuration safe without having to guess which knob moved.
    An SV08 Max was running a file at `speed_factor` 3.0 while this was written; the history records no speed
    factor, so no amount of keying could have caught it, and the disagreement does.
    """
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    # Twice as fast as every prior run: at 5% through, only 580 s of print clock has gone by.
    est = eta_blend.blend(0.05, 23_148.0 * 0.5 * 0.05, prior=prior, slicer_s=BUTTER_EST)
    assert est is not None
    assert est.weight_on_pace == 1.0 and est.method == "pace" and est.sources == ("pace",)
    assert "no longer" in est.basis
    assert est.remaining_s == pytest.approx(23_148.0 * 0.5 * 0.95, rel=0.01)


def test_the_speed_factor_is_never_multiplied_into_the_estimate():
    """ASSERTION: the same inputs give the same remaining time at `speed_factor` 1.0 and 3.0; only the
    confidence and the wording change.

    MEASURED, an SV08 Max on `40x_Owl_Nightlight_on_side_SV08Max.gcode` at `speed_factor` 3.0: the print was
    taking 39,480 s against a 44,263 s slicer estimate, so 3.0x on the dial bought 11%, not 3x. Dividing the estimate by
    3.0 would have predicted 4.10 h for an 11.0 h print, an error of -62.6%.
    """
    kw = dict(progress=0.05, print_duration_s=23_148.0 * 0.05, slicer_s=BUTTER_EST)
    stock = eta_blend.blend(**kw, speed_factor=1.0)
    fast = eta_blend.blend(**kw, speed_factor=3.0)
    assert stock is not None and fast is not None
    assert fast.remaining_s == pytest.approx(stock.remaining_s)
    assert fast.confidence <= stock.confidence
    assert "300% speed" in fast.basis


# ---------------- what the prior is keyed on ----------------
def test_the_prior_ignores_a_completed_run_that_did_not_print_the_file():
    """ASSERTION: a `completed` row whose filament says it barely extruded is not a prior.

    REAL CASE, a Snapmaker U1: `QUADTOOL_TEST.gcode` has two rows the printer calls `completed` whose
    `print_duration` is 122 s against a 34,793 s estimate. Without this check a two-minute prior would have
    been put on a ten-hour print, which is a confident wrong number of the worst kind.
    """
    rows = BUTTER_HISTORY + [row(122.0, 745.0, filament=18.0)]
    prior = eta_blend.prior_from_history(rows, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    assert prior is not None and prior.runs == 4
    assert prior.print_s == pytest.approx(23_148.25, abs=1.0)


def test_the_prior_ignores_a_reslice_under_the_same_name():
    """ASSERTION: a run whose recorded slicer estimate no longer matches the file now printing is excluded.

    Re-slicing changes `metadata.estimated_time`. The same name is not the same print, and a prior from the
    old slice is a prior from a different configuration.
    """
    rows = BUTTER_HISTORY + [row(40_000.0, 40_600.0, est=41_000.0, filament=BUTTER_FIL, plan=BUTTER_FIL)]
    prior = eta_blend.prior_from_history(rows, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    assert prior is not None and prior.runs == 4


def test_the_prior_ignores_everything_the_printer_did_not_call_completed():
    """ASSERTION: cancelled, klippy_shutdown and in_progress rows never reach the prior. Of the 327 history rows read
    off the user's two machines, 124 are cancelled and 14 ended in a Klipper fault; a cancelled run's
    `print_duration` is how far it got, not how long the print takes."""
    rows = BUTTER_HISTORY + [row(900.0, 1500.0, status="cancelled"),
                             row(1200.0, 1800.0, status="klippy_shutdown"),
                             row(300.0, 400.0, status="in_progress")]
    prior = eta_blend.prior_from_history(rows, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    assert prior is not None and prior.runs == 4


def test_the_prior_ignores_another_file():
    """ASSERTION: only runs of this file's own base name count, and a path prefix does not hide the match."""
    prior = eta_blend.prior_from_history(BUTTER_HISTORY + OTHER_FILES,
                                         "subdir/10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    assert prior is not None and prior.runs == 4


def test_no_usable_history_is_no_prior_rather_than_a_guess():
    """ASSERTION: nothing to go on returns None, not a number from a neighbouring file."""
    assert eta_blend.prior_from_history(OTHER_FILES, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST) is None
    assert eta_blend.prior_from_history([], "x.gcode") is None
    assert eta_blend.prior_from_history(None, "x.gcode") is None
    assert eta_blend.prior_from_history(BUTTER_HISTORY, "") is None


# ---------------- the slicer's measured per-printer bias ----------------
def test_the_slicer_bias_is_measured_from_other_files_only():
    """ASSERTION: the file being predicted is excluded from its own printer's bias measurement, and fewer than
    BIAS_MIN_FILES distinct files is no measurement at all.

    MEASURED on the user's machines: median print_duration / estimated_time is 0.968 on the U1 (slicer 3%
    pessimistic) and 1.130 on the SV08 Max (slicer 13% OPTIMISTIC). Counting the predicted file's own runs
    would be counting the prior twice.
    """
    bias = eta_blend.slicer_bias(BUTTER_HISTORY + OTHER_FILES, "10x_Owl_Beacon_U1_5h48m.gcode")
    assert bias is not None and bias.files == 4
    assert bias.factor == pytest.approx(0.961, abs=0.01)     # the four OTHER files' own median ratio
    assert eta_blend.slicer_bias(BUTTER_HISTORY + OTHER_FILES[:2], "10x_Owl_Beacon_U1_5h48m.gcode") is None


def test_a_nonsense_ratio_does_not_become_a_bias():
    """ASSERTION: the 122-second run of a ten-hour file (ratio 0.004) is kept out of the bias too, so one
    aborted print cannot shift every other estimate on the printer."""
    rows = OTHER_FILES + [row(122.0, 745.0, filename="QUADTOOL_TEST.gcode", est=34_793.0, filament=1.0, plan=1.0)]
    bias = eta_blend.slicer_bias(rows, "10x_Owl_Beacon_U1_5h48m.gcode")
    assert bias is not None and bias.files == 4
    assert 0.9 < bias.factor < 1.05


def test_the_bias_is_applied_to_the_slicer_estimate():
    """ASSERTION: with a measured bias the slicer-only estimate is the raw figure times that factor, and the
    confidence is higher than for an uncorrected one."""
    bias = eta_blend.Bias(factor=1.13, files=31)
    plain = eta_blend.blend(0.005, 100.0, slicer_s=10_000.0)
    fixed = eta_blend.blend(0.005, 100.0, slicer_s=10_000.0, bias=bias)
    assert plain is not None and fixed is not None
    assert plain.remaining_s == pytest.approx(10_000.0 * 0.995)
    assert fixed.remaining_s == pytest.approx(10_000.0 * 1.13 * 0.995)
    assert fixed.confidence > plain.confidence


# ---------------- how the prior and the slicer share the baseline ----------------
def test_the_prior_wins_outright_while_the_slicer_agrees_with_it():
    """ASSERTION: within PRIOR_TRUST_BELOW the prior takes the whole baseline, and past PRIOR_TRUST_ABOVE it
    takes PRIOR_WEIGHT_FLOOR, moving smoothly between.

    MEASURED by sweep over 97 real completed runs where both sources existed (leave-one-out, each run
    predicted only from history that ended before it): prior alone was 0.61% mean / 17.73% worst, a flat 0.75
    was 0.96% / 14.06%, and this curve is 0.59% / 10.39% -- better than either source on the mean, the median
    AND the worst case, because it spends the slicer only on the 4 runs in 97 where the two disagree.
    """
    assert eta_blend.prior_weight(10_000.0, 10_200.0) == 1.0
    assert eta_blend.prior_weight(10_000.0, 12_000.0) == eta_blend.PRIOR_WEIGHT_FLOOR
    mid = eta_blend.prior_weight(10_000.0, 11_000.0)
    assert eta_blend.PRIOR_WEIGHT_FLOOR < mid < 1.0
    ws = [eta_blend.prior_weight(10_000.0, 10_000.0 * (1 + i / 1000)) for i in range(0, 300)]
    assert all(b <= a + 1e-12 for a, b in zip(ws, ws[1:]))


def test_a_prior_that_fights_the_slicer_carries_less_confidence():
    """ASSERTION: when the prior and the calibrated slicer disagree, the confidence falls towards what the
    slicer alone would deserve. We do not know which of the two describes this print, and the number on screen
    must not claim we do."""
    prior = eta_blend.Prior(print_s=10_000.0, runs=3, heatup_s=500.0, spread=0.005)
    agree = eta_blend.blend(0.005, 50.0, prior=prior, slicer_s=10_100.0)
    fight = eta_blend.blend(0.005, 50.0, prior=prior, slicer_s=13_000.0)
    assert agree is not None and fight is not None
    assert fight.confidence < agree.confidence


def test_prior_runs_that_agree_with_each_other_are_trusted_more_than_one_run():
    """ASSERTION: a prior built from several runs that agree to within AGREE_SPREAD carries more confidence
    than a single run.

    MEASURED over the same 97 runs: an agreeing prior was wrong by 0.23% on average against 1.00% for a
    disagreeing one. The confidence difference is that measurement, not a feeling.
    """
    one = eta_blend.Prior(print_s=10_000.0, runs=1, heatup_s=500.0, spread=0.0)
    many = eta_blend.Prior(print_s=10_000.0, runs=4, heatup_s=500.0, spread=0.005)
    loose = eta_blend.Prior(print_s=10_000.0, runs=4, heatup_s=500.0, spread=0.15)
    assert many.agreeing and not one.agreeing and not loose.agreeing
    c = {k: eta_blend.blend(0.005, 50.0, prior=v).confidence for k, v in
         (("one", one), ("many", many), ("loose", loose))}
    assert c["many"] > c["one"] > c["loose"]


# ---------------- heat-up, the one place the wall clock is read ----------------
def test_heatup_still_to_come_is_added_and_then_vanishes():
    """ASSERTION: before the first extrusion the prior's typical heat-up is added to the wait, and once the
    wall-clock gap has covered it nothing is added.

    `print_duration` excludes the pre-extrusion heat-up (Klipper subtracts `init_duration`), but the customer waits
    through it, so it belongs in a finish TIME. Measured on a Snapmaker U1: the gap is 115-135 s on this file and 610-640
    s on his Borealis plates.
    """
    prior = eta_blend.Prior(print_s=10_000.0, runs=3, heatup_s=600.0, spread=0.005)
    cold = eta_blend.blend(0.0, 0.0, prior=prior, wall_gap_s=0.0)
    warm = eta_blend.blend(0.0, 0.0, prior=prior, wall_gap_s=600.0)
    assert cold is not None and warm is not None
    assert cold.remaining_s - warm.remaining_s == pytest.approx(600.0)
    assert warm.remaining_s == pytest.approx(10_000.0)
    # And a long pause (a huge gap) never SUBTRACTS time.
    paused = eta_blend.blend(0.0, 0.0, prior=prior, wall_gap_s=20_000.0)
    assert paused is not None and paused.remaining_s == pytest.approx(10_000.0)


# ---------------- what the customer is told ----------------
def test_the_basis_names_which_sources_the_number_rests_on():
    """ASSERTION: `sources` and the plain-English `basis` distinguish a slicer-only estimate, a prior-backed one, a blend
    and a pure extrapolation. A hypothesis relayed to the user is a CLAIM; the customer must be able to tell a model
    from a measurement."""
    prior = eta_blend.Prior(print_s=10_000.0, runs=3, heatup_s=0.0, spread=0.005)
    slicer_only = eta_blend.blend(0.005, 50.0, slicer_s=10_000.0)
    baseline = eta_blend.blend(0.005, 50.0, prior=prior, slicer_s=10_000.0)
    mixed = eta_blend.blend(0.10, 1_000.0, prior=prior, slicer_s=10_000.0)
    paced = eta_blend.blend(0.60, 6_000.0, prior=prior, slicer_s=10_000.0)
    assert slicer_only is not None and baseline is not None and mixed is not None and paced is not None
    assert slicer_only.sources == ("slicer",) and "slicer's estimate" in slicer_only.basis
    assert baseline.sources == ("prior", "slicer") and "your last 3 runs of this file" in baseline.basis
    assert mixed.method == "blend" and mixed.sources == ("prior", "slicer", "pace")
    assert "%)" in mixed.basis            # the split is stated, not implied
    assert paced.sources == ("pace",) and "actually going" in paced.basis


def test_a_single_prior_run_is_described_in_the_singular():
    est = eta_blend.blend(0.005, 50.0,
                          prior=eta_blend.Prior(print_s=10_000.0, runs=1, heatup_s=0.0, spread=0.0))
    assert est is not None and "your last run of this file" in est.basis


# ---------------- through the driver ----------------
def _print_stats(progress, print_duration, total_duration, state="printing", speed_factor=1.0):
    return {
        "print_stats": {"filename": "10x_Owl_Beacon_U1_5h48m.gcode", "state": state,
                        "print_duration": print_duration, "total_duration": total_duration,
                        "filament_used": 27_234.0, "info": {"total_layer": 172, "current_layer": 8}},
        "display_status": {"progress": progress},
        "virtual_sdcard": {"progress": progress},
        "gcode_move": {"speed_factor": speed_factor, "extrude_factor": 1.0},
        "heater_bed": {"temperature": 60.0, "target": 60.0},
        "extruder": {"temperature": 215.0, "target": 215.0},
    }


META = {"estimated_time": BUTTER_EST, "filament_total": BUTTER_FIL, "layer_count": 172}


def test_parse_status_uses_the_baseline_early_and_never_dates_the_finish_in_the_past():
    """ASSERTION: nine minutes into a 0.5%-done print, parse_status reports a finish time AFTER `now`, drawn
    from the prior rather than from the pace.

    This is the exact state that put "ETA Sun 15:46" on the user's phone at 15:57. The pace-only estimate correctly
    refused to answer and something else then filled the gap with a past instant. There is now a source that CAN
    answer, and the thing it answers with is in the future.
    """
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    bias = eta_blend.slicer_bias(BUTTER_HISTORY + OTHER_FILES, "10x_Owl_Beacon_U1_5h48m.gcode")
    out = moonraker.parse_status(_print_stats(0.005, 420.0, 555.0), printer_id="u1", now=NOW, meta=META,
                                 prior=prior, bias=bias)
    job = out["job"]
    assert job["eta_at"] is not None
    assert datetime.fromisoformat(job["eta_at"].replace("Z", "+00:00")) > NOW
    assert job["remaining_s"] > 0
    assert job["eta_method"] == "prior+slicer"
    assert "prior" in job["eta_sources"]
    assert job["eta_basis"]
    assert job["remaining_s"] == pytest.approx(23_148.0 * 0.995, rel=0.05)


def test_parse_status_falls_back_to_pace_with_no_history_at_all():
    """ASSERTION: with prior and bias both None, parse_status produces exactly the pace-only estimate that
    shipped before this work -- `print_duration * (1 - p) / p` -- so a printer whose history cannot be read
    loses the improvement and nothing else."""
    out = moonraker.parse_status(_print_stats(0.50, 11_000.0, 11_400.0), printer_id="u1", now=NOW, meta={})
    job = out["job"]
    assert job["eta_method"] == "pace"
    assert job["remaining_s"] == pytest.approx(11_000.0, abs=1.0)
    assert job["eta_sources"] == ["pace"]


def test_parse_status_still_says_nothing_when_it_has_nothing():
    """ASSERTION: no metadata, no history and half a percent of progress leaves eta_at absent rather than
    guessed, which is the behaviour the in-the-past fix depends on."""
    out = moonraker.parse_status(_print_stats(0.005, 540.0, 600.0), printer_id="u1", now=NOW, meta={})
    job = out["job"]
    assert job["eta_at"] is None and job["remaining_s"] is None and job["eta_method"] is None
    assert "eta_basis" not in job


def test_parse_status_keeps_the_print_clock_out_of_the_pause():
    """ASSERTION: a paused job's remaining time is computed from `print_duration`, so it matches the same job
    unpaused with an hour less wall clock on it.

    The two dicts differ ONLY in `total_duration` and `state`, which is what a pause looks like to Klipper.
    """
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    running = moonraker.parse_status(_print_stats(0.50, 11_000.0, 11_400.0), printer_id="u1", now=NOW,
                                     meta=META, prior=prior)
    paused = moonraker.parse_status(_print_stats(0.50, 11_000.0, 11_400.0 + 3600.0, state="paused"),
                                    printer_id="u1", now=NOW, meta=META, prior=prior)
    assert running["job"]["remaining_s"] == paused["job"]["remaining_s"]
    assert paused["state"] == "paused"


def test_parse_status_reports_the_speed_factor_without_scaling_by_it():
    """ASSERTION: through the driver, a 300% speed factor changes the wording and not the number.

    an SV08 Max was in exactly this state while this was written, and the measured speedup was 11%.
    """
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    stock = moonraker.parse_status(_print_stats(0.05, 1_157.0, 1_290.0), printer_id="u1", now=NOW,
                                   meta=META, prior=prior)
    fast = moonraker.parse_status(_print_stats(0.05, 1_157.0, 1_290.0, speed_factor=3.0), printer_id="u1",
                                  now=NOW, meta=META, prior=prior)
    assert stock["job"]["remaining_s"] == fast["job"]["remaining_s"]
    assert "300% speed" in fast["job"]["eta_basis"]
    assert fast["job"]["eta_confidence"] <= stock["job"]["eta_confidence"]


def test_confidence_does_not_fall_as_a_well_behaved_print_progresses():
    """ASSERTION: on a print running exactly to a four-run agreeing prior, confidence never DROPS between 1%
    and 99%, and in particular does not drop across the hand-over at a third.

    Confidence is about the size of the possible error, not about which formula produced the number. Once the
    estimate is pace alone the prior still corroborates it, so dropping to what pace would deserve unaided
    would show the customer falling confidence on a print that is going perfectly -- the same complaint behind
    `models.eta_confidence`, arriving from the other direction.
    """
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    assert prior is not None and prior.agreeing
    confs = []
    for i in range(1, 100):
        p = i / 100
        est = eta_blend.blend(p, prior.print_s * p, prior=prior, slicer_s=BUTTER_EST)
        assert est is not None
        confs.append((p, est.confidence))
    for (p_lo, c_lo), (p_hi, c_hi) in zip(confs, confs[1:]):
        assert c_hi >= c_lo - 1e-9, f"confidence fell from {c_lo} at {p_lo} to {c_hi} at {p_hi}"


def test_a_pace_that_contradicts_the_baseline_does_not_borrow_its_confidence():
    """ASSERTION: the corroboration above is real corroboration -- a pace 20% off the baseline gets only what
    pace alone deserves, so the fix cannot be used to inflate a contradicted number.

    20% is deliberate: it is outside AGREEMENT_RANGE (10%), so there is nothing to corroborate, but INSIDE
    DISAGREE_HARD (25%), so the override has not fired and the corroboration branch really is the code under
    test. A first version of this test used a 2x pace, which tripped the override instead and so passed even
    with the corroboration broken -- caught by the revert-check, not by reading it.
    """
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    assert prior is not None
    agreeing = eta_blend.blend(0.50, prior.print_s * 0.50, prior=prior, slicer_s=BUTTER_EST)
    contradicted = eta_blend.blend(0.50, prior.print_s * 1.20 * 0.50, prior=prior, slicer_s=BUTTER_EST)
    assert agreeing is not None and contradicted is not None
    assert contradicted.weight_on_pace == 1.0 and contradicted.method == "pace"
    assert "no longer being used" not in contradicted.basis      # the override did NOT fire
    assert contradicted.confidence < agreeing.confidence
    # Exactly the lone-basis cap: nothing corroborates this number, so nothing may lift it. Updated when
    # the cap landed -- it used to read `min(0.95, 0.2 + 0.50)`, the uncapped progress-only curve, which
    # is the thing the cap replaced.
    assert contradicted.confidence == pytest.approx(min(eta_blend.CONF_LONE_BASIS_CAP, 0.2 + 0.50), abs=0.01)
    assert contradicted.corroborated_by == ()


def test_an_unmeasured_estimate_is_never_stamped_reliable_near_the_end():
    """ASSERTION: a print whose printer reports no print clock at all, 95% through with twenty minutes of
    slicer-estimated time left, keeps the slicer's own low confidence instead of being raised to 0.95.

    Found by independent review. `models.eta_confidence` raises confidence when little time is left, which is
    right when the time left is MEASURED -- a prediction twenty minutes out is nearly certain whoever made it.
    With no pace in the number the time left is the claim itself, so the raise would have put "Reliable" on a
    slicer's guess. The measured sibling must still get the raise, or the fix has broken the thing it was
    guarding.
    """
    no_clock = moonraker.parse_status(_print_stats(0.95, 0.0, 400.0), printer_id="u1", now=NOW, meta=META)
    job = no_clock["job"]
    assert job["eta_at"] is not None and job["remaining_s"] > 0
    assert job["eta_sources"] == ["slicer"]
    assert job["eta_confidence"] < 0.5, job["eta_confidence"]

    measured = moonraker.parse_status(_print_stats(0.95, 22_000.0, 22_400.0), printer_id="u1", now=NOW,
                                      meta=META)
    assert measured["job"]["eta_sources"] == ["pace"]
    assert measured["job"]["eta_confidence"] >= 0.8


def test_the_skipped_objects_correction_still_applies_on_top_of_the_blend():
    """ASSERTION: skipping objects still brings the finish time in and still costs confidence, now applied to
    the blended number rather than to the pace-only one. The existing behaviour is not regressed by this work."""
    prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode", BUTTER_EST, BUTTER_FIL)
    excl = {"total": 10, "skipped": 4, "skipped_names": ["a", "b", "c", "d"], "current": "e"}
    plain = moonraker.parse_status(_print_stats(0.50, 11_000.0, 11_400.0), printer_id="u1", now=NOW,
                                   meta=META, prior=prior)
    cut = moonraker.parse_status(_print_stats(0.50, 11_000.0, 11_400.0), printer_id="u1", now=NOW,
                                 meta=META, prior=prior, exclusion=excl)
    assert cut["job"]["remaining_s"] < plain["job"]["remaining_s"]
    assert cut["job"]["remaining_s"] == pytest.approx(plain["job"]["remaining_s"] * 0.6, rel=0.01)
    assert cut["job"]["eta_note"]


# ---------------------------------------------------------------------------------------------------------
# THE LAYER COUNTER. Found by running `blend` against a real, hard, live print: `print_stats.info` carries
# {"total_layer": 115, "current_layer": 84} and nothing read it, and a pace-only estimate returned confidence
# 0.91. Both are addressed, and NOT in the way first proposed -- the backtest put the layer basis 7x behind the
# pace at the median and 4x behind at the 90th percentile, so it corroborates and never contributes. See the
# layer-basis section of `eta_blend` for the two measurements and what each one reaches.
# ---------------------------------------------------------------------------------------------------------

# The live print, sampled ~05:00: 40 copies of one part on the SV08 Max at 3.0x speed.
LIVE = dict(progress=0.7061, print_duration_s=32603.0, slicer_s=44263.0, speed_factor=3.0,
            layer=84, total_layers=115)


def test_the_live_print_that_found_this_gap():
    """ASSERTION: on the exact live sample, the finish time is UNCHANGED and the confidence is no longer 0.91.

    WHY THAT IS THE RIGHT ANSWER, and it is the opposite of the first proposal. The brief expected the layer
    count to move the number, because layer count (09:11) and the slicer (09:05) agreed while pace sat at
    09:37. Two measurements settled it the other way:

      * the backtest -- head to head over 229 real mid-print instants the pace was wrong by 1.33% at the
        median and the layer basis by 9.30%, with a 561% worst case against the pace's 4.67%, so moving the
        number towards layers would have made other prints worse to improve this one;
      * the byte budget -- 25.9% of the file remained with 29 layers to go, while the layers just printed had
        cost 1.71% and 1.80% of the file each. Twenty-nine at that cost needs 52% of a file that has 26% left,
        so those layers CANNOT be typical of what is left and the layer basis's premise is arithmetically
        false. Bytes are conserved; layer cost is not.

    So the number stays where the measured-best basis puts it, and what changes is the CLAIM made about it:
    13,570 s either way, but 0.91 ("Reliable" on the app's 0.75 cut-off) becomes 0.67 ("Fairly sure"), because
    one basis weakly backed by an uncalibrated slicer is not a corroborated finish time.
    """
    before_fix_remaining = 13570.0
    est = eta_blend.blend(**LIVE)
    assert est is not None
    assert est.remaining_s == pytest.approx(before_fix_remaining, abs=1.0)
    assert est.method == "pace" and est.sources == ("pace",)
    assert est.confidence == pytest.approx(0.67, abs=0.01)
    assert est.confidence < 0.75, "a single basis must not read 'Reliable' on the app's own cut-off"


def test_the_layer_counter_never_moves_the_finish_time():
    """ASSERTION: adding layer data to any call changes `remaining_s` by exactly nothing.

    This is the pin on the whole design decision. The layer basis measured 7x worse than the pace, so it is
    allowed to speak about confidence and never about the answer. A future change that wires it into the
    arithmetic -- however reasonable it looks -- fails here.
    """
    for p in (0.02, 0.10, 0.3333, 0.50, 0.7061, 0.95):
        layer = int(p * 115) or 1
        # Both windows, because they are separate code paths: the since-start average (no samples) and the
        # recent rate (samples spanning enough layers). A version of this test that only passed the first
        # would leave the recent-window path free to move the number.
        samples = [(30_000.0 * p * (1 - k / 20.0), max(2, layer - k), p * (1 - k / 20.0))
                   for k in (12, 9, 6, 3)]
        for label, kw in (("since-start", dict()), ("recent", dict(layer_samples=samples))):
            bare = eta_blend.blend(p, 30_000.0 * p, slicer_s=30_000.0)
            with_layers = eta_blend.blend(p, 30_000.0 * p, slicer_s=30_000.0, layer=layer,
                                          total_layers=115, byte_progress=p, **kw)
            assert bare is not None and with_layers is not None
            assert with_layers.remaining_s == pytest.approx(bare.remaining_s, abs=1e-6), f"{label} at {p}"
            assert with_layers.sources == bare.sources
            assert with_layers.weight_on_pace == bare.weight_on_pace
    # ... and the recent window really was exercised above, not silently refused by every guard.
    exercised = eta_blend.layer_basis(60, 115, 18_000.0,
                                      [(14_400.0, 48, 0.48), (15_300.0, 51, 0.51), (16_200.0, 54, 0.54)])
    assert exercised is not None and exercised.window == "the last 6 layers"


def test_a_lone_basis_cannot_read_reliable_however_far_in_it_is():
    """ASSERTION: with nothing to corroborate it, a pace-only estimate is capped, at every progress.

    The defect this replaces: `pace_conf` was `min(0.95, 0.2 + progress)`, a function of PROGRESS ALONE, so it
    reached 0.91 at 71% and 0.95 at 75% while resting on one unchecked extrapolation. Measured justification
    is in CONF_LONE_BASIS_CAP: over 224 real completed runs a single basis was wrong by 16-31% at the 90th
    percentile against 0.26-1.28% for two agreeing ones.
    """
    for p in (0.34, 0.50, 0.7061, 0.90, 0.99):
        est = eta_blend.blend(p, 20_000.0 * p)       # no slicer, no prior, no layers: pace and nothing else
        assert est is not None and est.sources == ("pace",) and est.corroborated_by == ()
        assert est.confidence <= eta_blend.CONF_LONE_BASIS_CAP + 1e-9, f"at progress {p}"
        assert est.confidence < 0.75


def test_agreement_with_an_independent_basis_is_what_earns_confidence():
    """ASSERTION: the same pace scores strictly higher when an independent basis agrees with it, and the lift
    is bigger for a basis that is itself worth more.

    This is the rule in one line: agreement raises, a lone basis is capped. It also pins the SECOND factor --
    the corroborator's own worth -- because without it an agreeing but feeble source could buy "Reliable" on
    its own, which is the original defect wearing a different hat.
    """
    p, total = 0.50, 20_000.0
    alone = eta_blend.blend(p, total * p)
    weak = eta_blend.blend(p, total * p, slicer_s=total)                      # CONF_SLICER, 0.30
    strong_prior = eta_blend.prior_from_history(BUTTER_HISTORY, "10x_Owl_Beacon_U1_5h48m.gcode",
                                                BUTTER_EST, BUTTER_FIL)
    assert strong_prior is not None and strong_prior.agreeing
    strong = eta_blend.blend(p, strong_prior.print_s * p, prior=strong_prior, slicer_s=BUTTER_EST)
    assert alone is not None and weak is not None and strong is not None
    assert alone.confidence < weak.confidence < strong.confidence
    assert "slicer" in weak.corroborated_by
    assert strong.confidence >= 0.75      # two agreeing bases DO earn "Reliable"


def test_a_layer_basis_that_needs_more_file_than_exists_is_refused():
    """ASSERTION: the byte budget refuses a layer basis outright, and it is the BYTES that do it.

    The live arithmetic, which is the whole point of the check: the layers just printed cost ~1.7% of the file
    each, 30.5 layers remain, so the premise needs 43% of a file with 27.7% left. The control is the same
    call without the byte position -- it answers, which proves the refusal comes from the budget and not from
    some other guard.
    """
    expensive = [(31000.0, 80, 0.6525), (31430.0, 81, 0.6696), (31860.0, 82, 0.6867),
                 (32290.0, 83, 0.7040), (32740.0, 84, 0.7061)]
    assert eta_blend.layer_basis(85, 115, 33337.6, expensive, 0.723199) is None
    assert eta_blend.layer_basis(85, 115, 33337.6, [(t, l) for t, l, _ in expensive]) is not None


def test_a_layer_cost_that_is_moving_stands_the_basis_down():
    """ASSERTION: when the file share per layer doubles across the sample window, there is no layer basis.

    The live print did exactly this -- 756 s, then 190 s, then 426 s per layer as the speed factor moved -- so
    "forty identical parts printed by layer" was not the uniform case it looked like. The control is a plate
    whose cost holds, which is accepted: the test would pass vacuously if the guard refused everything.
    """
    moving = [(1000.0, 10, 0.100), (1200.0, 15, 0.110), (1400.0, 20, 0.120), (2000.0, 25, 0.160)]
    steady = [(1000.0, 10, 0.10), (1500.0, 15, 0.15), (2000.0, 20, 0.20), (2500.0, 25, 0.25)]
    assert eta_blend.layer_basis(30, 100, 2600.0, moving, 0.200) is None
    assert eta_blend.layer_basis(30, 100, 3000.0, steady, 0.30) is not None


def test_a_rate_from_too_few_transitions_is_not_a_basis():
    """ASSERTION: a recent rate needs LAYER_RECENT_MIN_SPAN completed transitions; two will not do.

    Measured, not cautious: one transition read through a ~110 s sampler carries +/-110 s per layer, which
    over the 31 layers left on the live print is +/- an hour -- and that artefact is what produced an 11:22
    reading against a true cluster at 09:35-09:38. With too few transitions the code declines the recent rate
    rather than answering from noise; here it falls back to the since-start window, which is honest about
    being the whole print.
    """
    two_transitions = [(32481.9, 83, 0.704009), (32602.3, 84, 0.706096)]
    got = eta_blend.layer_basis(85, 115, 33337.6, two_transitions, 0.723199)
    assert got is not None and got.window == "every layer so far"
    assert "the last" not in got.window


def test_the_layer_counter_simply_does_not_exist_rather_than_defaulting():
    """ASSERTION: every shape of missing or inconsistent layer data yields NO basis, never a guess.

    `print_stats.info` is `{}` on some firmware and on some files, `total_layer` can be absent while
    `current_layer` is present (a rate with no idea how many are left is useless for a finish time), and the
    pair can be inconsistent. None of these may become a default.
    """
    assert eta_blend.layer_basis(None, 115, 30_000.0) is None
    assert eta_blend.layer_basis(0, 115, 30_000.0) is None
    assert eta_blend.layer_basis(84, None, 30_000.0) is None      # rate known, layers left unknown
    assert eta_blend.layer_basis(84, 0, 30_000.0) is None
    assert eta_blend.layer_basis(120, 115, 30_000.0) is None      # counter past the total: inconsistent
    assert eta_blend.layer_basis(84, 115, 0.0) is None
    assert eta_blend.layer_basis(True, 115, 30_000.0) is None     # a bool is not a layer number
    assert eta_blend.layer_basis(3, 115, 30_000.0) is None        # too early: layer 1 would set the average
    assert eta_blend.layer_basis(84.5, 115, 30_000.0) is None     # not a whole layer


def test_a_stalled_or_backwards_layer_counter_never_divides_by_zero():
    """ASSERTION: a counter that stalls or goes backwards produces an answer or None, never an exception and
    never a conclusion that the print has stopped.

    A tall single-layer feature legitimately holds the counter still for a long time, so a stall is not a
    fault to be reported -- it just means the recent window has no span and the since-start view is used.
    """
    stalled = [(29_000.0, 84, 0.70), (30_000.0, 84, 0.71), (31_000.0, 84, 0.72)]
    got = eta_blend.layer_basis(84, 115, 32_000.0, stalled, 0.73)
    assert got is not None and got.window == "every layer so far"
    assert got.seconds_per_layer > 0 and got.total_s >= 32_000.0
    backwards = [(29_000.0, 90, 0.70), (30_000.0, 88, 0.71)]
    back = eta_blend.layer_basis(84, 115, 32_000.0, backwards, 0.72)
    # A negative rate is the failure mode a backwards counter causes, so the sign is the assertion. Without
    # it this test passes on a `LayerBasis` holding a total BEFORE the print started.
    assert back is not None and back.seconds_per_layer > 0 and back.total_s >= 32_000.0
    assert eta_blend.blend(0.70, 32_000.0, slicer_s=45_000.0, layer=84, total_layers=115,
                           layer_samples=backwards, byte_progress=0.72) is not None


def test_with_nothing_but_the_pace_the_first_five_percent_say_nothing():
    """SV08, 28 h 35 m file, 1.3 h in at 1.01 % -> pure pace said 128 h ("done Sun 03:35"). With no slicer figure
    and no history the early pace is the only instrument and it is always wrong, so there is no answer until it
    has run to PACE_ONLY_FLOOR. MUTATION: set PACE_ONLY_FLOOR to 0.01."""
    assert eta_blend.blend(0.0101, 4_700.0) is None
    assert eta_blend.blend(0.04, 4_900.0) is None
    assert eta_blend.blend(0.05, 5_000.0) is not None


def test_the_slicer_figure_carries_the_early_print_that_pace_alone_gets_wrong():
    """The same instant WITH the file's own estimate: 28.3 h left, not 128 h (the card would read Tue night)."""
    est = eta_blend.blend(0.0101, 4_700.0, slicer_s=102_900.0)
    assert est is not None and est.method == "blend"
    assert est.remaining_s / 3600 == pytest.approx(28.3, abs=0.2)


# ---------------- the file's own claim is a fence ----------------
H = 3600.0
FILE_CLAIM = 28.58 * H      # `275pct_Borealis_PLA_0.2_1d3h50m.gcode`: the user's "all done by Sun 03:35" on a Monday


def test_the_files_own_claim_fences_every_early_estimate():
    """A baseline that says 130 h of a file that says 28 h 35 m must not reach a lock screen. Here the prior is
    the absurd thing (one wrong run recorded as this file's history) and the slicer is the file's own claim; the
    mix is 79 h, 2.8x the claim, and the answer is "nothing to say" rather than a confident wrong one.

    MUTATION: make `within_the_files_claim` return True unconditionally. This test fails."""
    prior = eta_blend.Prior(print_s=130 * H, runs=1, heatup_s=300.0, spread=0.0)
    assert eta_blend.blend(0.02, 1800.0, slicer_s=FILE_CLAIM, prior=prior) is None
    # ... and the same inputs with a prior that agrees with the file are answered normally.
    ok = eta_blend.Prior(print_s=29 * H, runs=2, heatup_s=300.0, spread=0.01)
    est = eta_blend.blend(0.02, 1800.0, slicer_s=FILE_CLAIM, prior=ok)
    assert est is not None and 0.8 * FILE_CLAIM < 1800.0 + est.remaining_s < 1.2 * FILE_CLAIM


def test_the_fence_lifts_once_the_pace_is_a_measurement():
    """Past a third the pace may overrule the file: a print running 3x slow says so then, and hiding it would be
    its own lie. MUTATION: drop the `progress >= BLEND_END` clause in `within_the_files_claim`. This test fails."""
    est = eta_blend.blend(0.5, 100 * H, slicer_s=FILE_CLAIM)
    assert est is not None and 190 * H < 100 * H + est.remaining_s < 210 * H


def test_the_fence_is_about_the_file_so_no_file_figure_means_no_fence():
    assert eta_blend.within_the_files_claim(500 * H, None, 0.02) is True
    assert eta_blend.within_the_files_claim(500 * H, 0, 0.02) is True


def test_the_fence_edges_are_where_the_header_says():
    assert eta_blend.within_the_files_claim(2.5 * FILE_CLAIM, FILE_CLAIM, 0.1)
    assert not eta_blend.within_the_files_claim(2.51 * FILE_CLAIM, FILE_CLAIM, 0.1)
    assert eta_blend.within_the_files_claim(0.4 * FILE_CLAIM, FILE_CLAIM, 0.1)
    assert not eta_blend.within_the_files_claim(0.39 * FILE_CLAIM, FILE_CLAIM, 0.1)
