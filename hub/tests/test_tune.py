"""The tuning advisor: "why is this print slow, and what can I actually change right now?"

Every test here pins a way the diagnosis was WRONG when it was done by hand, because the ordering and the
honesty are the feature -- the conclusion on its own is worth nothing. The reference case is a 40-part SV08 Max
plate where four of the five candidate causes came back negative and the fifth, the one the speed factor cannot
touch, was the answer.
"""
from __future__ import annotations

import time

import pytest

from printerpilot_hub import tune
from printerpilot_hub.drivers.moonraker import motion_from, parse_extras
from printerpilot_hub.tune import (CONFIRMED, EXHAUSTED, RULED_OUT, SAG_OK_C, UNKNOWN, Observation,
                                   Sample, diagnose, estimate_finish, rate_windows)
from printerpilot_hub.tune_history import TuneHistory
from printerpilot_hub.tune_scan import (BY_LAYER, BY_OBJECT, LIVE, SLICER_OWNED, UNKNOWN_ORDER,
                                        corroborate_alias, resolve_verdict, scan_settings)

from tune_helpers import (MID_FROM_BYTE, TuningFake, orca_body, real_gcode_head_text,
                          real_gcode_text, real_sv08_status, series)

NOW = 2_000_000.0


def _obs(**kw) -> Observation:
    """The reference case, overridable per test."""
    base = dict(
        printer_id="sv08-max", printer_name="SV08 Max", state="printing", filename="75x_parts.gcode",
        reported={"max_velocity": 700.0, "max_accel": 3000.0, "square_corner_velocity": 5.0,
                  "minimum_cruise_ratio": 0.5},
        configured_max_velocity=700.0, configured_max_accel=20000.0, speed_factor=4.0,
        layer=100, total_layers=115, print_duration_s=38_000.0, progress=0.83,
        slicer_estimate_s=44_000.0, object_count=40, live_velocity_now=700.0,
        samples=series(factors=[(3.0, 9), (4.0, 9)]),
        sample=scan_settings(real_gcode_text(), from_byte=26_000_000, file_size=39_670_297))
    base.update(kw)
    return Observation(**base)


def step(answer, n: int):
    return next(f for f in answer.findings if f.step == n)


# ---------------------------------------------------------------- ownership, the likeliest bug ----
def test_ownership_is_per_parameter_not_per_command():
    """THE most likely bug in this feature. `SET_VELOCITY_LIMIT` is one command that writes four different
    settings. A real Orca file calls it 184 times in four layers -- always with ACCEL, never with
    SQUARE_CORNER_VELOCITY. Counting the COMMAND would conclude the corner speed is re-asserted 184 times and
    refuse the one lever that actually works."""
    s = scan_settings(real_gcode_text(), from_byte=26_000_000)
    accel = s.ownership["max_accel"]
    sqv = s.ownership["square_corner_velocity"]
    assert accel.hits > 100, "the real file does re-assert acceleration"
    assert accel.verdict == SLICER_OWNED
    assert sqv.hits == 0, "the real file never writes the corner speed"
    assert sqv.verdict == LIVE
    # And the two must not share a verdict just because they share a command word.
    assert accel.verdict != sqv.verdict


def test_acceleration_is_never_reported_as_a_level():
    """Reading `toolhead.max_accel` mid-print and getting 3000 means the head was inside a bridge, not that the
    machine is set to 3000. The answer must say so and must not quote it as a setting."""
    a = diagnose(_obs(), now=NOW)
    assert any("snapshot, not a" in c for c in a.caveats), a.caveats
    accel_lever = next(lv for lv in a.levers if lv.setting == "max_accel")
    assert accel_lever.current is None, "a sawtooth sample must never be presented as the current setting"
    assert accel_lever.offer is False


def test_a_setting_the_slicer_reasserts_is_not_offered():
    a = diagnose(_obs(), now=NOW)
    accel = next(lv for lv in a.levers if lv.setting == "max_accel")
    assert accel.offer is False
    assert "re-slice" in accel.why_not
    assert accel.command is None, "nothing that would be overwritten may be handed to the app to send"


def test_a_setting_the_slicer_never_writes_is_offered_with_its_cosmetic_cost():
    a = diagnose(_obs(), now=NOW)
    sqv = next(lv for lv in a.levers if lv.setting == "square_corner_velocity")
    assert sqv.offer is True
    assert sqv.ownership == LIVE
    assert sqv.cost_class == tune.COSMETIC
    assert "ringing" in sqv.cost_plain and "ghosting" in sqv.cost_plain
    assert sqv.command and sqv.command.startswith("SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=")
    assert sqv.reversible is True


def test_only_the_file_ahead_of_the_head_can_overwrite_anything():
    """A `SET_VELOCITY_LIMIT` in the start-up block has already run and cannot undo a change made now. Reading
    from byte 0 answers the wrong question, and the answer has to admit it."""
    ahead = diagnose(_obs(), now=NOW)
    behind = diagnose(_obs(sample=scan_settings(real_gcode_head_text(), from_byte=0)), now=NOW)
    assert not any("start of the file" in c for c in ahead.caveats)
    assert any("start of the file" in c for c in behind.caveats), behind.caveats


def test_deprecated_spelling_is_corroborated_against_the_printer_not_assumed():
    """Every `ACCEL_TO_DECEL` in the real file is exactly half its `ACCEL`, which in the Klipper versions that
    accept it implies `minimum_cruise_ratio` 0.5 -- and the printer reports 0.5. Current Klipper master does not
    read the parameter at all, and the hub does not know the firmware's version, so the verdict must come from
    comparing the prediction with the observed value."""
    own = scan_settings(real_gcode_text(), from_byte=26_000_000).ownership["minimum_cruise_ratio"]
    assert own.alias_only is True and own.alias_predicts == pytest.approx(0.5)

    # Matches what the printer reports -> the firmware acts on it -> the slicer owns the setting.
    agrees = corroborate_alias(own, 0.5)
    assert agrees.takes_effect is True
    assert resolve_verdict(own, 0.5)[0] == SLICER_OWNED

    # Disagrees -> the firmware ignores the deprecated spelling -> the setting really is live.
    disagrees = corroborate_alias(own, 0.0)
    assert disagrees.takes_effect is False
    assert resolve_verdict(own, 0.0)[0] == LIVE


def test_an_unresolvable_alias_is_treated_as_owned_not_as_live():
    """The two mistakes do not cost the same. Calling a live setting read-only loses a lever and explains why;
    calling a read-only setting live offers a change that silently does nothing."""
    # Inconsistent ratios: ACCEL_TO_DECEL is not a fixed fraction of ACCEL, so it predicts nothing checkable.
    own = scan_settings(orca_body(accel_pairs=[(20000, 10000), (8000, 2000)])).ownership["minimum_cruise_ratio"]
    assert own.alias_predicts is None
    assert corroborate_alias(own, 0.5).takes_effect is None
    assert resolve_verdict(own, 0.5)[0] == SLICER_OWNED


def test_dwells_are_counted_as_commands_not_as_substrings():
    """The real file's base64 thumbnail comments contain the letters `G4` four times. A text search finds four
    dwells in a file that has none, which would confirm cause 3 on every print that carries a thumbnail."""
    assert "G4" in real_gcode_head_text(), "the fixture really does contain the substring"
    s = scan_settings(real_gcode_head_text())
    assert s.shape.dwell_commands == 0
    assert scan_settings(orca_body(accel_pairs=[(20000, 10000)], dwells=3)).shape.dwell_commands == 3


def test_an_extruder_reset_does_not_invalidate_the_move_geometry():
    """`G92 E0` is an extruder-position reset that every slicer emits constantly and it says nothing about where
    the head is. Distrusting on any G92 marked every ordinary file's geometry unknown and silently switched off
    the junction diagnosis -- the one cause that is usually the answer."""
    s = scan_settings(orca_body(accel_pairs=[(20000, 10000)]))
    assert "G92 E0" in orca_body(accel_pairs=[(20000, 10000)])
    assert s.shape.trustworthy is True
    assert s.shape.median_length_mm is not None
    # A G92 that really does move the X origin still distrusts.
    moved = scan_settings("G90\nG1 X0 Y0 E1\nG1 X5 Y0 E1\nG92 X100\nG1 X105 Y0 E1\n")
    assert moved.shape.trustworthy is False


# ---------------------------------------------------------------- the ordering ---------------------
def test_the_worked_example_reproduces_the_real_diagnosis():
    """The reference case: steps 1-4 all come back negative and step 5 is the answer. If this ever inverts, the
    advisor has started reaching for speed or temperature first, which is wrong on any part-heavy plate and
    *looks* like it works."""
    a = diagnose(_obs(), now=NOW)
    assert step(a, 1).verdict == EXHAUSTED        # the speed factor is spent, measured not assumed
    assert step(a, 2).verdict == RULED_OUT        # never sagged
    assert step(a, 3).verdict == RULED_OUT        # no G4
    assert step(a, 4).verdict == RULED_OUT        # reached the ceiling
    assert step(a, 5).verdict == CONFIRMED        # junction
    assert [f.cause for f in a.confirmed] == ["junction_limited"]
    assert "corners" in a.headline


def test_a_spent_speed_factor_is_not_reported_as_a_cause():
    """"The speed factor is exhausted" does not slow a print down; it means raising it cannot speed one up.
    Reporting it as a cause put it under the heading "what is holding it up", which reads as an invitation to go
    and change the one thing that provably does nothing."""
    a = diagnose(_obs(), now=NOW)
    assert step(a, 1).verdict == EXHAUSTED
    assert "speed_factor_exhausted" not in [f.cause for f in a.confirmed]
    assert "speed_factor_exhausted" in a.to_dict()["exhausted"]
    assert "WHAT YOU HAVE ALREADY SPENT" in tune.render(a)


def test_the_speed_factor_is_measured_against_a_previous_one_not_multiplied():
    """400% measured 9.97%/h against 300%'s 9.94% -- the same rate. Only measuring showed that."""
    a = diagnose(_obs(), now=NOW)
    rates = step(a, 1).measured["rates_by_speed_factor"]
    assert set(rates) == {"300%", "400%"}
    assert step(a, 1).verdict == EXHAUSTED

    # One factor only: it must say it cannot tell rather than claim the lever is spent or available.
    one = diagnose(_obs(samples=series(factors=[(4.0, 9)])), now=NOW)
    assert step(one, 1).verdict == UNKNOWN
    assert "cannot tell" in step(one, 1).evidence


def test_a_real_speed_gain_is_not_called_exhausted():
    faster = series(factors=[(3.0, 9)]) + series(factors=[(4.0, 9)], start=1_000_000.0 + 9 * 1200,
                                                 layers_per_window=30)
    a = diagnose(_obs(samples=faster), now=NOW)
    assert step(a, 1).verdict == RULED_OUT
    assert "still working" in step(a, 1).evidence


def test_thermal_is_judged_on_sag_not_on_the_absolute_temperature():
    """229.5 against a 230 target is not "cool", it is holding. The signal is the shortfall under load."""
    held = diagnose(_obs(), now=NOW)
    assert step(held, 2).verdict == RULED_OUT
    assert "never sagged" in step(held, 2).evidence

    # A nozzle that REACHED 260 and then fell to 248 under load IS starved -- and a high absolute number does
    # not save it. It has to reach the target first: a nozzle that never got there is warming up, not starving,
    # which is the distinction `_steady_thermal_samples` draws.
    starved = series(factors=[(3.0, 9), (4.0, 9)], nozzle_c=260.0, nozzle_target_c=260.0)
    for s in starved[3:]:
        s.nozzle_c = 248.0
    f = step(diagnose(_obs(samples=starved), now=NOW), 2)
    assert f.verdict == CONFIRMED
    assert "cannot keep up" in f.evidence
    assert f.measured["max_sag_c"] == pytest.approx(12.0)


def test_warming_up_is_not_reported_as_thermally_limited():
    """Klipper reports `printing` while the start macro heats the nozzle, so the series records a cold nozzle
    against a hot target. Measured on a ramp to 230: the advisor said "the nozzle fell 170.0 C below its 230 C
    target", which is a kettle boiling reported as a fault. Every print the hub watches from the start would
    have been diagnosed as thermally limited."""
    ramp = series(factors=[(3.0, 12)], step_s=30.0)
    for i, s in enumerate(ramp):            # 60 C climbing to 230 C, then steady
        s.nozzle_c = min(230.0, 60.0 + i * 25.0)
        s.nozzle_target_c = 230.0
    f = step(diagnose(_obs(samples=ramp), now=NOW), 2)
    assert f.verdict != CONFIRMED, f.evidence
    assert (f.measured["max_sag_c"] or 0) < tune.SAG_OK_C, "the ramp must not be counted as sag"


def test_a_target_change_is_not_reported_as_sag():
    """A nozzle climbing to a NEW, HIGHER target is not a hot end failing to keep up -- it is a heater doing
    its job, and the gap while it climbs is a real positive shortfall that reads exactly like starvation.

    The guard that does the work here is resetting "has it reached its target" whenever the target MOVES: the
    new target has to be reached afresh before any shortfall against it counts. The original version of this
    test used a target that DROPPED, where the nozzle sits ABOVE target and the shortfall is negative, so it
    could not fail however the guard was broken.
    """
    s_ = series(factors=[(3.0, 14)], step_s=30.0)
    for i, s in enumerate(s_):
        if i < 5:
            s.nozzle_c, s.nozzle_target_c = 230.0, 230.0        # settled at the running target
        else:
            # Target raised to 260; the nozzle climbs 6 C per sample and then holds there.
            s.nozzle_c, s.nozzle_target_c = min(260.0, 230.0 + (i - 5) * 6.0), 260.0
    f = step(diagnose(_obs(samples=s_), now=NOW), 2)
    assert f.verdict != CONFIRMED, f.evidence
    # The climb itself must not be counted; only the samples once it is holding at 260.
    assert (f.measured["max_sag_c"] or 0) <= SAG_OK_C, f.measured


def test_acceleration_is_unknown_rather_than_sampled_when_the_config_cannot_be_read():
    """The machine's acceleration comes from its config. An earlier version fell back to the value reported
    mid-print, which let a bridge's 3000 become "the machine's acceleration" in the customer's answer."""
    a = diagnose(_obs(configured_max_accel=None), now=NOW)
    f = step(a, 5)
    assert f.verdict == UNKNOWN
    assert f.measured["machine_accel_mm_s2"] is None
    assert "whatever the file set a moment ago" in f.evidence
    # And 3000 -- the sampled value -- must appear nowhere in what the customer reads.
    assert "3000" not in tune.render(a)


def test_build_observation_does_not_substitute_the_sampled_acceleration():
    """The fallback lived in `build_observation`, and the test above could not see it: that test constructs an
    Observation directly, so mutating the assembly left it passing. This one goes through the assembly.

    `max_velocity` DOES fall back, deliberately -- a real Orca file was measured never to write `VELOCITY=`, so
    the reported ceiling is the configured one. Acceleration is written 1,141 times per 2 MB, so it must not."""
    motion = {"reported": {"max_accel": 3000.0, "max_velocity": 700.0, "square_corner_velocity": 5.0},
              "configured": {"max_accel": None, "max_velocity": None}}
    obs = tune.build_observation({"id": "p", "state": "printing", "job": {"file": "a.gcode"},
                                  "temps": {"nozzles": []}}, motion=motion)
    assert obs.configured_max_accel is None, "the sawtooth sample must not stand in for the machine's limit"
    assert obs.configured_max_velocity == 700.0, "max_velocity may fall back; it is never written by the file"


def test_every_offered_lever_has_something_behind_it():
    """A lever under "WHAT YOU CAN CHANGE RIGHT NOW" must be actionable. The acceleration lever could be
    offered with `command=None` and no suggested value -- an offer with nothing behind it."""
    for obs in (_obs(), _obs(sample=scan_settings(orca_body(accel_pairs=[(20000, 10000)]), from_byte=1)),
                _obs(configured_max_accel=None), _obs(object_count=1)):
        for lv in [x for x in diagnose(obs, now=NOW).levers if x.offer]:
            # Either it is a G-code change (then it names the command and the value), or it is an instruction
            # the customer carries out themselves (`fewer_parts`), which has no command by nature.
            assert lv.command or lv.setting == "fewer_parts", lv
            if lv.command:
                assert lv.suggested is not None, lv


def test_acceleration_is_offered_only_with_real_headroom_below_the_configured_limit():
    """When the file genuinely leaves acceleration alone the reported value IS a level, so it can be quoted and
    raised -- but only as far as the acceleration the machine is already configured for, which keeps the cost
    cosmetic rather than mechanical."""
    live_file = scan_settings("G90\nG1 X0 Y0 E1\n" + "".join(f"G1 X{i} Y0 E1\n" for i in range(1, 400)),
                              from_byte=1)
    obs = _obs(sample=live_file, reported={"max_velocity": 700.0, "max_accel": 5000.0,
                                           "square_corner_velocity": 5.0, "minimum_cruise_ratio": 0.5})
    lv = next(x for x in diagnose(obs, now=NOW).levers if x.setting == "max_accel")
    assert lv.ownership == LIVE
    assert lv.current == 5000.0, "with the file silent this is a level, not a sawtooth sample"
    assert lv.suggested == 20000.0 and lv.command == "SET_VELOCITY_LIMIT ACCEL=20000"

    # Already at the configured limit: nothing to offer, and it says why.
    at_limit = _obs(sample=live_file, reported={"max_velocity": 700.0, "max_accel": 20000.0,
                                                "square_corner_velocity": 5.0, "minimum_cruise_ratio": 0.5})
    lv2 = next(x for x in diagnose(at_limit, now=NOW).levers if x.setting == "max_accel")
    assert lv2.offer is False and "configured limit" in lv2.why_not


def test_a_parameter_whose_value_cannot_be_read_still_counts_as_a_write():
    """`ACCEL=` with nothing after it, or an unrendered macro placeholder, still means the file SETS this. An
    earlier version skipped it, which failed towards "live" and so towards offering a change the file would
    overwrite -- the opposite of the rule already applied to `M204` with no `S`."""
    body = ("G90\nG1 X0 Y0 E1\nSET_VELOCITY_LIMIT ACCEL={accel}\nG1 X3 Y0 E1\n"
            "SET_VELOCITY_LIMIT ACCEL={accel}\nG1 X6 Y0 E1\n")
    own = scan_settings(body).ownership["max_accel"]
    assert own.hits == 2, "the parameter is present, so the file writes it"
    assert own.verdict == SLICER_OWNED
    assert own.values == {}, "the value is unknown and must not be guessed"


def test_junction_is_confirmed_from_the_files_own_geometry():
    """Not from a guess that "small parts are slow": from the measured fraction of moves too short for the head
    ever to reach the machine's ceiling."""
    f = step(diagnose(_obs(), now=NOW), 5)
    assert f.verdict == CONFIRMED
    assert f.measured["fraction_of_moves_too_short_to_cruise"] > 0.8
    assert f.measured["mm_needed_to_reach_ceiling_and_stop"] == pytest.approx(24.5, abs=0.5)
    assert "M220" not in f.evidence  # said in plain English, not in G-code
    assert "steps 1 to 4 all came back negative" in f.evidence


def test_long_moves_do_not_confirm_junction():
    """A plate of a few big parts is not junction-bound, and the advisor must not say it is just because the
    corner speed is at its default."""
    long_moves = scan_settings(orca_body(accel_pairs=[(20000, 10000)], move_mm=60.0))
    f = step(diagnose(_obs(sample=long_moves), now=NOW), 5)
    assert f.verdict == RULED_OUT
    assert f.measured["fraction_of_moves_too_short_to_cruise"] < 0.2


def test_an_unreadable_file_makes_a_step_unknown_rather_than_guessed():
    a = diagnose(_obs(sample=None), now=NOW)
    assert step(a, 3).verdict == UNKNOWN
    assert step(a, 5).verdict == UNKNOWN
    assert any("could not read the running file" in c for c in a.caveats)
    assert not a.confirmed, "nothing may be confirmed when the file could not be read"


# ---------------------------------------------------------------- levers and refusals --------------
def test_raising_max_velocity_is_refused_even_when_asked_for():
    a = diagnose(_obs(), now=NOW)
    mv = next(lv for lv in a.levers if lv.setting == "max_velocity")
    assert mv.offer is False
    assert mv.refused_even_if_asked is True
    assert mv.cost_class == tune.MECHANICAL
    assert mv.command is None
    assert "skip a step" in mv.why_not and "plate" in mv.why_not
    assert "WHAT I WILL NOT OFFER" in tune.render(a)


def test_fewer_parts_is_offered_as_a_real_option():
    a = diagnose(_obs(), now=NOW)
    fewer = next(lv for lv in a.levers if lv.setting == "fewer_parts")
    assert fewer.offer is True and fewer.cost_class == tune.NO_COST
    assert "40" in fewer.title
    # A single-part plate has no such option.
    assert not any(lv.setting == "fewer_parts" for lv in diagnose(_obs(object_count=1), now=NOW).levers)


def test_no_lever_is_offered_when_the_corners_are_not_the_problem():
    """A cosmetic cost for no gain is not a trade worth offering."""
    long_moves = scan_settings(orca_body(accel_pairs=[(20000, 10000)], move_mm=60.0))
    a = diagnose(_obs(sample=long_moves), now=NOW)
    sqv = next(lv for lv in a.levers if lv.setting == "square_corner_velocity")
    assert sqv.offer is False
    assert "for nothing" in sqv.why_not


# ---------------------------------------------------------------- progress is not time -------------
def test_a_window_that_spans_a_settings_change_is_cut_not_averaged():
    wins = rate_windows(series(factors=[(3.0, 9), (4.0, 9)]))
    assert len(wins) == 2
    assert [w.speed_factor for w in wins] == [3.0, 4.0]


def test_a_new_window_starts_at_the_change_not_before_it():
    """Carrying the last sample of the old window into the new one made every window straddle the change by one
    sampling interval -- up to 30 s of the old settings inside the new window's measured rate."""
    s_ = [Sample(at=0.0, layer=1, speed_factor=3.0, print_duration_s=0.0),
          Sample(at=30.0, layer=2, speed_factor=3.0, print_duration_s=30.0),
          Sample(at=60.0, layer=3, speed_factor=4.0, print_duration_s=60.0),
          Sample(at=90.0, layer=4, speed_factor=4.0, print_duration_s=90.0)]
    wins = rate_windows(s_)
    assert [(w.from_at, w.to_at, w.speed_factor) for w in wins] == [(0.0, 30.0, 3.0), (60.0, 90.0, 4.0)]
    for w in wins:
        assert w.from_at >= 0.0 and w.to_at - w.from_at == 30.0, "no window may span the change"


def test_a_pause_is_not_counted_as_the_print_running_slowly():
    """`print_duration` excludes paused time and `total_duration` includes it. Measuring against the wall clock
    counts a 20-minute pause as the print having slowed down, and gives a confidently late finish."""
    paused = series(factors=[(4.0, 12)])
    # The printer stood still for 20 minutes in the middle: wall clock advances, printing clock does not.
    for s in paused[6:]:
        s.print_duration_s = (s.print_duration_s or 0.0) - 1200.0
    w = rate_windows(paused)[-1]
    assert w.paused_s == pytest.approx(1200.0, abs=1.0)
    assert w.seconds < w.wall_seconds
    # The rate is measured on the printing clock, so the pause does not drag it down. Measuring on the wall
    # clock instead would report a slower print than actually happened, and so a later finish.
    wall_rate = (w.layers_done / w.wall_seconds) * 3600.0
    assert w.layers_per_hour > wall_rate, "the pause must not be counted as time spent printing"
    e = estimate_finish(_obs(samples=paused), now=NOW)
    assert any("paused" in c for c in e.caveats), e.caveats


def test_a_verdict_from_a_partial_sample_does_not_claim_the_whole_file():
    """A 2 MB sample of a 40 MB job cannot support "never set again before the print ends". A slicer that only
    starts re-asserting a setting later in the print would not appear in it."""
    partial = scan_settings(real_gcode_text(), from_byte=26_000_000, file_size=39_670_297)
    assert partial.covers_to_end is False
    verdict, how = resolve_verdict(partial.ownership["square_corner_velocity"], 5.0, partial)
    assert verdict == LIVE
    assert "next" in how and "before the print ends" not in how
    a = diagnose(_obs(sample=partial), now=NOW)
    assert any("not all of it" in c for c in a.caveats), a.caveats

    # A sample that DOES reach the end may make the stronger claim.
    whole = scan_settings(real_gcode_text(), from_byte=0, file_size=len(real_gcode_text()))
    assert whole.covers_to_end is True
    assert "before the print ends" in resolve_verdict(whole.ownership["square_corner_velocity"], 5.0, whole)[1]


def test_the_marlin_spelling_of_an_acceleration_write_still_counts():
    """`M204 P3000 T5000` carries no `S`. An earlier version skipped it, so a file using that form read as
    never setting acceleration -- and the setting was classified live and offered as a change."""
    body = "G90\nG1 X0 Y0 E1\nM204 P3000 T5000\nG1 X3 Y0 E1\nM204 P3000 T5000\nG1 X6 Y0 E1\n"
    own = scan_settings(body).ownership["max_accel"]
    assert own.hits == 2
    assert own.verdict == SLICER_OWNED
    assert own.values == {}, "the value is unknown and must not be guessed"
    assert own.unreadable_values == 2


def test_no_finish_time_is_ever_derived_from_byte_position():
    """Reverses an earlier version of this module, which quoted a byte-derived time as its answer.

    Measured head to head on 229 real mid-print instants against each run's own `print_duration`: the slicer's
    own remaining estimate is 0.27% median error, byte position 1.92%, a recent layer rate 9.30%. Bytes are the
    WEAKER of the two instruments this module first compared, not the better one. So a byte rate may be cited
    as throughput and must never produce the time anyone is told."""
    sparse = series(factors=[(4.0, 12)])
    for i, s in enumerate(sparse):
        s.progress = 0.80 + i * 0.0005        # byte progress crawling
    e = estimate_finish(_obs(samples=sparse, progress=0.806, slicer_remaining_s=3600.0), now=NOW)
    assert e.basis.startswith("slicer"), e.basis
    assert e.finish_epoch is not None
    assert e.finish_epoch != e.bytes_epoch, "the byte figure must never be the quoted time"
    assert e.finish_epoch != e.layers_epoch, "nor the layer figure"
    # The byte rate still appears, as a throughput measure.
    assert e.throughput.get("file_pct_per_hour") is not None
    assert "byte" not in (e.source_plain or "").lower()


def test_an_off_stock_speed_factor_is_declared_against_the_quoted_time():
    """The slicer's estimate was computed for 100% speed and the per-printer bias was measured there too. The
    print this whole feature was built from ran at 300-400%, and the quoted time modelled none of it while
    saying only "weaker". The speed factor is now declared.

    It is DECLARED, not corrected. Dividing the estimate by the speed factor is arithmetic standing in for a
    measurement, and step 1 measures the real thing -- on the reference plate 400% achieved the same rate as
    300%, so a 4x-shorter estimate would have been fiction."""
    e = estimate_finish(_obs(speed_factor=4.0), now=NOW)
    assert e.finish_epoch, "an off-stock print still gets a time; it is labelled, not withheld"
    declared = [c for c in e.caveats if "100% speed" in c]
    assert len(declared) == 1, e.caveats
    assert "400%" in declared[0], declared[0]
    assert "NOT dividing it by 4.00" in declared[0], declared[0]
    # The figure itself is untouched -- no hidden 1/speed_factor scaling.
    plain = estimate_finish(_obs(speed_factor=1.0), now=NOW)
    assert e.finish_epoch == pytest.approx(plain.finish_epoch, abs=1.0)
    # At stock speed there is nothing to declare.
    assert not any("100% speed" in c for c in plain.caveats), plain.caveats


def test_a_wide_disagreement_with_the_byte_figure_is_said_out_loud():
    """Bytes never produce the quoted time, but when they point somewhere very different the customer is told,
    because that gap is the signal to re-check rather than something to hide. It is reported, never averaged.

    This behaviour lost its test when the byte-ETA test was rewritten, and the revert-check mutation for it
    went on naming the deleted test -- which pytest answers with exit 4, "no tests ran", and which the harness
    read as a caught mutation. It was reported as pinned for as long as it was unpinned."""
    sparse = series(factors=[(4.0, 12)])
    for i, s in enumerate(sparse):
        s.progress = 0.80 + i * 0.0005        # byte progress crawling: hours away from the quoted time
    e = estimate_finish(_obs(samples=sparse, progress=0.806, slicer_remaining_s=3600.0), now=NOW)
    assert e.bytes_epoch and e.finish_epoch
    assert abs(e.disagreement_s) > tune.ETA_DISAGREE_S
    assert any("Cross-check" in c and "not" in c for c in e.caveats), e.caveats
    # And never the mean of the two.
    assert e.finish_epoch != pytest.approx((e.bytes_epoch + e.finish_epoch) / 2, abs=1.0)


def test_the_quoted_time_says_which_source_it_came_from():
    """"Say which source a time came from" -- so that handing someone a figure can never again be mistaken for
    handing them a measurement it was not built on."""
    e = estimate_finish(_obs(slicer_remaining_s=5400.0, eta_bias=1.130), now=NOW)
    assert e.basis == "slicer_bias_corrected"
    assert e.bias == 1.130
    assert "slicer" in e.source_plain
    assert "13%" in e.source_plain and "longer" in e.source_plain
    assert "from " in tune.render(diagnose(_obs(slicer_remaining_s=5400.0, eta_bias=1.130), now=NOW))


def test_an_unmeasured_bias_is_quoted_uncorrected_and_says_so():
    """None means "uncorrected, and say so", never a silent 1.0."""
    e = estimate_finish(_obs(slicer_remaining_s=5400.0, eta_bias=None), now=NOW)
    assert e.basis == "slicer_uncorrected"
    assert e.bias is None
    assert "no measured bias" in e.source_plain
    assert e.finish_epoch == pytest.approx(NOW + 5400.0)


def test_the_bias_is_actually_applied_to_the_quoted_time():
    """A correction that is reported but not applied is worse than none: the SV08 runs 13% long."""
    plain = estimate_finish(_obs(slicer_remaining_s=5400.0, eta_bias=None), now=NOW)
    fixed = estimate_finish(_obs(slicer_remaining_s=5400.0, eta_bias=1.130), now=NOW)
    assert fixed.finish_epoch == pytest.approx(NOW + 5400.0 * 1.130)
    assert fixed.finish_epoch > plain.finish_epoch
    # The uncorrected figure is still kept, as the cross-check it is.
    assert fixed.slicer_epoch == pytest.approx(NOW + 5400.0)


def test_the_printers_live_estimate_is_preferred_over_total_minus_elapsed():
    """A total estimate is fixed at slice time and knows nothing about the speed factor the print is running
    at; the live figure does. Whichever was used has to be named."""
    live = estimate_finish(_obs(slicer_remaining_s=1800.0, slicer_estimate_s=44_000.0,
                                print_duration_s=38_000.0), now=NOW)
    assert live.finish_epoch == pytest.approx(NOW + 1800.0)
    assert "as the printer is reporting it" in live.source_plain

    fallback = estimate_finish(_obs(slicer_remaining_s=None, slicer_estimate_s=44_000.0,
                                    print_duration_s=38_000.0), now=NOW)
    assert fallback.finish_epoch == pytest.approx(NOW + 6_000.0)
    assert "less the time already printed" in fallback.source_plain
    assert "weaker" in fallback.source_plain


def test_a_layer_time_needing_more_file_than_exists_is_thrown_out():
    """Layer count is not a conserved quantity; bytes are. The real numbers: around layer 84 each layer was
    costing ~1.8% of the file, 29 layers remained, and only ~25% of the file was left -- so the 10:41 and 12:30
    figures extrapolated from recent layers were not merely wrong but ARITHMETICALLY IMPOSSIBLE.

    Layers no longer quote a time at all, so this survives as the EVIDENCE for why not: the answer shows the
    arithmetic rather than silently dropping the unit."""
    costly = series(factors=[(4.0, 12)])
    for i, s in enumerate(costly):
        s.layer, s.total_layers = 84 + i, 115
        s.progress = 0.60 + i * 0.018          # ~1.8% of the file per layer
    e = estimate_finish(_obs(samples=costly, layer=95, total_layers=115, progress=0.75), now=NOW)
    assert e.impossible_because, "a layer figure needing more file than exists must be thrown out"
    assert "only 25% of it is left" in e.impossible_because
    assert e.layers_epoch is None, "an impossible figure is discarded, not merely flagged"


def test_a_layer_cost_that_fits_the_remaining_file_is_not_thrown_out():
    """The falsifier must reject the impossible, not everything: a plate whose recent layers fit in the file
    that is left keeps its layer cross-check."""
    ok = series(factors=[(4.0, 12)])
    for i, s in enumerate(ok):
        s.layer, s.total_layers = 84 + i, 115
        s.progress = 0.60 + i * 0.002          # ~0.2% of the file per layer: 20 layers fit easily in 25%
    e = estimate_finish(_obs(samples=ok, layer=95, total_layers=115, progress=0.75), now=NOW)
    assert e.impossible_because is None, e.impossible_because
    assert e.layers_epoch is not None


def test_a_short_window_refuses_to_give_a_finish_time():
    """A 2-minute sample said 06:06 and a 4-minute one said 08:10 for the same print. The optimistic one
    reached the user and had to be corrected."""
    brief = series(factors=[(4.0, 2)], step_s=120.0)
    # No slicer estimate either, so there is genuinely nothing to quote and it has to say so.
    e = estimate_finish(_obs(samples=brief, slicer_remaining_s=None, slicer_estimate_s=None), now=NOW)
    assert e.basis == "none"
    assert e.finish_epoch is None
    assert e.layers_epoch is None, "a 2-minute window must not produce a measured figure at all"
    assert e.throughput == {}, "nor a throughput claim off two samples"
    assert any("not enough to give you a finish time" in c for c in e.caveats), e.caveats
    assert "I will not give you a time yet." in tune.render(
        diagnose(_obs(samples=brief, slicer_remaining_s=None, slicer_estimate_s=None), now=NOW))


def test_the_bias_corrects_the_estimate_not_the_time_already_printed():
    """THE BRANCH THAT ALWAYS RUNS, and it mixed units.

    `M73 R` is not wired -- the route passes `slicer_remaining_s=None` -- so every quoted time comes from
    `estimated_time - print_duration`. The bias is `median(print_duration / estimated_time)`, a ratio of
    TOTALS, so the corrected total is `estimate * bias` and the time left is that less the elapsed clock.
    Scaling the gap instead multiplies the elapsed real time too, and is wrong by `elapsed * (1 - bias)`:
    on the SV08 Max's 1.130 at five hours elapsed, 39 minutes EARLY.
    """
    estimate, elapsed, bias = 40_000.0, 18_000.0, 1.130
    e = estimate_finish(_obs(slicer_estimate_s=estimate, print_duration_s=elapsed, eta_bias=bias,
                             slicer_remaining_s=None), now=NOW)
    correct = estimate * bias - elapsed              # 27,200 s
    wrong = (estimate - elapsed) * bias              # 24,860 s -- 39 minutes earlier
    assert e.basis == "slicer_bias_corrected"
    assert e.finish_epoch == pytest.approx(NOW + correct, abs=1.0)
    assert e.finish_epoch != pytest.approx(NOW + wrong, abs=60.0)
    assert (correct - wrong) == pytest.approx(elapsed * (bias - 1.0), abs=1.0)
    # The uncorrected figure is still reported as the raw slicer view, un-biased.
    assert e.slicer_epoch == pytest.approx(NOW + (estimate - elapsed), abs=1.0)


def test_a_live_remaining_figure_scales_by_the_whole_bias():
    """A REMAINING figure is different from a total: if the machine runs 13% longer than predicted, the
    slicer's view of the time LEFT is optimistic by the same proportion, so it scales whole. This is the
    `M73 R` path, which is not wired today but is the one worth wiring."""
    e = estimate_finish(_obs(slicer_remaining_s=10_000.0, eta_bias=1.130), now=NOW)
    assert e.basis == "slicer_bias_corrected"
    assert e.finish_epoch == pytest.approx(NOW + 11_300.0, abs=1.0)


def test_a_bias_that_puts_the_finish_in_the_past_is_not_quoted_as_a_prediction():
    """Late in a print on a slow machine, `estimate * bias - elapsed` can be negative. Quoting a past time is
    useless and quoting it as a future one is a lie, so the uncorrected figure is quoted and named as a floor."""
    e = estimate_finish(_obs(slicer_estimate_s=40_000.0, print_duration_s=39_000.0, eta_bias=0.90,
                             slicer_remaining_s=None), now=NOW)
    assert 40_000.0 * 0.90 - 39_000.0 < 0, "the fixture really does correct into the past"
    assert e.basis == "slicer_uncorrected"
    assert e.finish_epoch == pytest.approx(NOW + 1_000.0, abs=1.0)
    assert "earliest this can end" in (e.source_plain or "")


def test_the_quoted_source_does_not_claim_the_unwired_accuracy():
    """The 0.27% figure belongs to `M73 R`, which nothing sets. The quote that actually ships is the
    subtraction and is unmeasured, so neither the text nor the docstring may claim that number for it."""
    e = estimate_finish(_obs(slicer_remaining_s=None), now=NOW)
    assert "0.27" not in (e.source_plain or "")
    assert "0.27" not in tune.render(diagnose(_obs(slicer_remaining_s=None), now=NOW))
    doc = tune.Eta.__doc__ or ""
    assert "NOT WIRED" in doc and "unmeasured" in doc


def test_the_answer_says_how_long_it_watched():
    """The assertion is case-sensitive and `render` emits ". Watched 160 minutes.". An earlier version looked
    for a lowercase "watched", which could not match whatever the code did -- a test that asserted nothing
    about a string it was the only guard for."""
    e = estimate_finish(_obs(), now=NOW)
    assert e.watched_s > 0
    text = tune.render(diagnose(_obs(), now=NOW))
    assert f"Watched {tune._mins(e.watched_s)}." in text, text.splitlines()[:4]


# ---------------------------------------------------------------- the plain-English answer ---------
def test_the_answer_shows_what_it_ruled_out_and_how():
    """Four of five candidates were wrong on the reference print, so the eliminations with their numbers ARE
    the deliverable. A conclusion on its own is a confident claim with nothing behind it."""
    text = tune.render(diagnose(_obs(), now=NOW))
    assert "WHAT I RULED OUT, AND HOW" in text
    for phrase in ("never sagged", "`G4`", "ceiling"):
        assert phrase in text, phrase
    assert "WHAT IS ACTUALLY HOLDING IT UP" in text
    assert "WHAT YOU CAN CHANGE RIGHT NOW" in text


def test_an_idle_printer_is_told_there_is_nothing_to_tune():
    a = diagnose(_obs(state="idle"), now=NOW)
    assert "not printing" in a.headline
    assert not a.findings and not a.levers


# ---------------------------------------------------------------- the series store -----------------
def test_the_history_keeps_the_sample_that_marks_a_settings_change(tmp_path):
    """Rate-limiting to one row per 30 s is right, EXCEPT for the sample where the speed factor changed: that
    row is the boundary between two windows and dropping it merges them, which is the averaging-across-a-change
    that gives a wrong finish time."""
    clock = {"t": 1_000_000.0}
    h = TuneHistory(tmp_path / "t.sqlite", clock=lambda: clock["t"])
    job = {"file": "a.gcode", "started_at": "x", "layer": 1, "total_layers": 10, "progress": 0.1,
           "print_duration_s": 10.0}

    def p(speed):
        return {"id": "sv08", "state": "printing", "online": True, "job": dict(job),
                "speed_factor": speed, "live_velocity": 100.0,
                "temps": {"nozzles": [{"current": 229.0, "target": 230.0}]}}

    assert h.observe(p(3.0)) is True
    clock["t"] += 5.0
    assert h.observe(p(3.0)) is False, "too soon, and nothing changed"
    clock["t"] += 5.0
    assert h.observe(p(4.0)) is True, "the boundary sample must be kept however soon it lands"
    rows = h.samples("sv08", "a.gcode@x")
    assert [r["speed_factor"] for r in rows] == [3.0, 4.0]
    h.close()


def test_the_history_ignores_a_printer_that_is_not_printing(tmp_path):
    h = TuneHistory(tmp_path / "t.sqlite")
    assert h.observe({"id": "sv08", "state": "idle", "online": True, "job": {"file": "a"}}) is False
    assert h.observe({"id": "sv08", "state": "printing", "online": True, "job": {}}) is False
    h.close()


def test_the_history_never_raises_from_the_status_path(tmp_path):
    """It is called from the printer-list read. A tuning sample must not be able to return an error page."""
    h = TuneHistory(tmp_path / "t.sqlite")
    h.close()       # the database is now unusable
    assert h.observe({"id": "sv08", "state": "printing", "online": True,
                      "job": {"file": "a", "started_at": "x"}}) is False
    assert h.failed_writes == 1
    assert h.health()["ok"] is False


# ---------------------------------------------------------------- the driver's split ---------------
def test_reported_and_configured_limits_are_kept_apart():
    """Reading `max_accel` mid-print gives whatever the file set last. The machine's real ceiling is in its
    config. Conflating them quotes a bridge's acceleration as the machine's limit."""
    th = real_sv08_status()["toolhead"]
    m = motion_from(th, {"printer": {"max_velocity": 700.0, "max_accel": 20000.0}})
    assert m["reported"]["square_corner_velocity"] == 5.0
    assert m["reported"]["minimum_cruise_ratio"] == 0.5
    assert m["configured"]["max_accel"] == 20000.0
    # A printer whose config cannot be read reports None rather than echoing the sampled value.
    assert motion_from(th, {})["configured"]["max_accel"] is None


def test_the_byte_position_is_exposed_so_the_file_can_be_read_from_the_head():
    """`job.progress` is derived from these two numbers, which is exactly why it is a byte fraction."""
    extras = parse_extras(real_sv08_status())
    assert extras["file_position"] == 2_523_204
    assert extras["file_size"] == 86_011_667
    assert extras["speed_factor"] == 1.0


# ---------------------------------------------------------------- can I stop and keep the parts? ---
def test_a_by_layer_plate_keeps_nothing_if_you_stop():
    """"Can I stop at 72% and keep the parts that are finished?" is the first thing anyone reaches for against
    a deadline, and on this plate the answer is no -- you get nothing. Measured from the real file: one layer
    visits all 40 parts, so at 75% all forty are 75% tall and not one of them is a part."""
    a = diagnose(_obs(), now=NOW)
    es = a.early_stop
    assert es.order == BY_LAYER
    assert es.keeps_anything is False
    assert es.parts and es.parts >= 34
    assert "nothing usable" in es.plain
    assert "slicing time" in es.plain, "it must say where the decision really lives"
    assert "IF YOU STOP IT NOW" in tune.render(a)


def test_a_by_object_plate_keeps_the_finished_parts():
    """Sliced one part at a time the answer reverses completely, which is why this is read from the file rather
    than assumed from the part count."""
    body = ("G90\n;LAYER_CHANGE\nEXCLUDE_OBJECT_START NAME=part_a\nG1 X1 Y1 E1\nEXCLUDE_OBJECT_END\n"
            ";LAYER_CHANGE\nEXCLUDE_OBJECT_START NAME=part_a\nG1 X2 Y1 E1\nEXCLUDE_OBJECT_END\n")
    s = scan_settings(body, from_byte=1000, file_size=1000 + len(body))
    assert s.plate.order == BY_OBJECT
    es = diagnose(_obs(sample=s), now=NOW).early_stop
    assert es.keeps_anything is True
    assert "one part at a time" in es.plain


def test_early_in_a_by_object_plate_nothing_is_finished_yet():
    """Being sliced one part at a time is not enough on its own. At 2% of a forty-part plate not one part is
    done, and "stopping keeps the finished parts" invites a cancel that returns nothing. Parts print in
    sequence on a by-object file, so byte progress floors to how many are complete."""
    body = ("G90\n;LAYER_CHANGE\nEXCLUDE_OBJECT_START NAME=part_a\nG1 X1 Y1 E1\nEXCLUDE_OBJECT_END\n"
            ";LAYER_CHANGE\nEXCLUDE_OBJECT_START NAME=part_a\nG1 X2 Y1 E1\nEXCLUDE_OBJECT_END\n")
    s = scan_settings(body, from_byte=1000, file_size=1000 + len(body))
    assert s.plate.order == BY_OBJECT

    early = diagnose(_obs(sample=s, object_count=40, progress=0.02), now=NOW).early_stop
    assert early.keeps_anything is False, "nothing has finished, so stopping keeps nothing"
    assert "not one" in early.plain and "nothing" in early.plain

    # Far enough in that whole parts are done, the answer flips.
    later = diagnose(_obs(sample=s, object_count=40, progress=0.50), now=NOW).early_stop
    assert later.keeps_anything is True


def test_an_unreadable_order_never_says_you_can_keep_parts():
    """The permissive direction destroys the plate: someone cancels expecting a box of finished parts and gets
    forty ruined ones. So "I cannot tell" must read as "assume you lose everything", never as yes."""
    # No object markers at all -> the order cannot be told.
    s = scan_settings(orca_body(accel_pairs=[(20000, 10000)]), from_byte=1000)
    assert s.plate.order == UNKNOWN_ORDER
    es = diagnose(_obs(sample=s), now=NOW).early_stop
    assert es.keeps_anything is not True, "unknown must never be reported as yes"
    assert es.keeps_anything is None
    assert "do not count on keeping anything" in es.plain

    # And with no file at all.
    none_es = diagnose(_obs(sample=None), now=NOW).early_stop
    assert none_es.keeps_anything is None
    assert "Do not count on it" in none_es.plain


def test_one_layer_touching_many_parts_is_the_decisive_signal():
    """Not the part count, and not a guess from the plate looking busy: distinct object markers inside a single
    layer of the real running file."""
    s = scan_settings(real_gcode_text(), from_byte=MID_FROM_BYTE, file_size=39_670_297)
    assert s.plate.max_objects_in_one_layer > 1
    assert s.plate.order == BY_LAYER
    assert str(s.plate.max_objects_in_one_layer) in s.plate.because


def test_a_single_part_plate_is_not_told_it_keeps_finished_parts():
    """A one-part file printed over many layers IS "one part at a time" by the order test, but there is nothing
    already finished to keep -- the single part is simply unfinished. Saying yes here invites someone to cancel
    for nothing, which is the permissive error that costs the plate."""
    body = ("G90\n;LAYER_CHANGE\nEXCLUDE_OBJECT_START NAME=only_part\nG1 X1 Y1 E1\nEXCLUDE_OBJECT_END\n"
            ";LAYER_CHANGE\nEXCLUDE_OBJECT_START NAME=only_part\nG1 X2 Y1 E1\nEXCLUDE_OBJECT_END\n")
    s = scan_settings(body, from_byte=1000, file_size=1000 + len(body))
    assert s.plate.order == BY_OBJECT
    es = diagnose(_obs(sample=s, object_count=1), now=NOW).early_stop
    assert es.keeps_anything is False
    assert "only one part" in es.plain


def test_the_part_count_comes_from_the_printer_not_from_the_sample():
    """A 2 MB window of a 40 MB by-object plate sits inside ONE part, so the sample sees one object and says
    nothing about how many there are. The count has to come from the printer's own object list."""
    body = ("G90\n;LAYER_CHANGE\nEXCLUDE_OBJECT_START NAME=part_17\nG1 X1 Y1 E1\nEXCLUDE_OBJECT_END\n"
            ";LAYER_CHANGE\nEXCLUDE_OBJECT_START NAME=part_17\nG1 X2 Y1 E1\nEXCLUDE_OBJECT_END\n")
    s = scan_settings(body, from_byte=26_000_000, file_size=39_670_297)
    assert s.plate.objects_seen == 1, "the window really does only see one part"
    es = diagnose(_obs(sample=s, object_count=40), now=NOW).early_stop
    assert es.keeps_anything is True
    assert es.parts == 40, "it must report the printer's count, not the sample's"
    assert "40 parts" in es.plain
