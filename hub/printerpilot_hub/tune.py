"""Why is this print slow, and what can I actually change right now?

THIS MODULE ONLY EVER ADVISES. It sends nothing to any printer, holds no driver and has no write path. It
returns a diagnosis and a list of candidate changes; whether any of them is sent is the app's decision, through
`executor.py` and the mid-print safety profiles, with whatever confirmation those require. Keeping the advisor
read-only is deliberate: the whole value here is a judgement about a print that is already running, and a
judgement that can also act is one bad inference away from costing someone a plate.

WHY THE ORDER IS THE PRODUCT. "The print is slow" has at least five candidate causes. On the 40-part SV08 Max
plate, **four of the five were wrong**, and each of the four would have looked like it worked: raise the speed
factor and the numbers change, raise the nozzle and the numbers change, and neither buys a minute. An advisor
that reaches for speed or temperature first is wrong on any part-heavy plate and *appears* to be right. So the
order below is fixed, every step is a MEASUREMENT, and the answer names what it ruled out and how. That is the
deliverable, not the conclusion on its own -- a confident wrong answer is worse than none, and six wrong finish
times in one night is what this module is built to stop.

THE ORDER, and what each step actually found that night:

1. **Is the speed factor already exhausted?** 400% measured 9.97%/h against 300%'s 9.94% -- identical. Raising
   it further was free and useless. Measuring beat multiplying.
2. **Is it thermally limited?** The signal is SAG, not absolute value. The nozzle held 229.5-230.4 against a
   230 target and never sagged, which killed the obvious lever.
3. **Is it dwell-limited?** Zero `G4` in a 2 MB sample. No baked-in waits.
4. **Are commanded feedrates being scaled at all?** The head was observed at the machine's full 700 mm/s
   ceiling, so scaling was working.
5. **THE ANSWER, usually: junction and acceleration.** `square_corner_velocity` at its default 5 with
   `minimum_cruise_ratio` 0.5, on a plate of many small parts, decelerates the head at every one of thousands
   of corners. **`M220` cannot touch this, which is why 1 to 4 all come back negative.** Measured on that
   plate: 98.4% of extruding moves were shorter than the 24.5 mm the head needs to reach 700 mm/s and stop
   again, median 3.15 mm. The head never cruises, so the commanded feedrate was never the binding limit.

TWO THINGS THAT ARE NOT NEGOTIABLE HERE, both learned the same night:

* **Before offering ANY mid-print change, read the running file for the command that sets it.** A setting the
  slicer re-asserts is read-only during a print and the honest answer is "your slicer owns this one; change it
  and re-slice". See `tune_scan.py`, which is the whole of that logic.
* **Progress is not time.** `virtual_sdcard.progress` is BYTE position. A sparse region has few bytes per
  second and a dense one has many, so the byte rate swings with geometry: a clean 10-minute byte window gave an
  ETA of 11:17 while layer count and the slicer's own estimate both gave ~09:15. The byte number was honestly
  measured and badly wrong. `print_stats.info.current_layer` is the honest unit, and a window is void if the
  settings changed inside it.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .models import finish_words
from .tune_scan import (BY_LAYER, BY_OBJECT, LIVE, SLICER_OWNED, UNKNOWN_ORDER, FileSample,
                        accel_distance_mm, corroborate_alias, resolve_verdict)

# ---- verdicts ----------------------------------------------------------------------------------
RULED_OUT = "ruled_out"      # measured, and it is not the cause
CONFIRMED = "confirmed"      # measured, and it is a cause
UNKNOWN = "unknown"          # not measured, or not measured for long enough -- never guessed
# Measured, and the LEVER is spent -- which is not the same as a cause. "The speed factor is exhausted" does not
# slow a print down; it means raising it cannot speed one up. Reporting it as a cause (an earlier draft did) put
# "the speed factor has stopped buying anything" under the heading "what is holding it up", which reads as an
# invitation to go and change the one thing that provably does nothing.
EXHAUSTED = "exhausted"

# ---- cost classes for a lever ------------------------------------------------------------------
COSMETIC = "cosmetic"        # the print looks worse: ringing, ghosting. Offerable, with the cost said plainly.
MECHANICAL = "mechanical"    # a skipped step, a layer shift, the plate lost. REFUSED, even when asked for.
NO_COST = "none"

# ---- thresholds. Every one of these is a judgement; they are named so a reviewer can argue with them. ------
# Two speed factors whose achieved rates are within this of each other have the same rate. 400% vs 300% came in at 9.97
# and 9.94 %/h, a 0.3% difference, and calling that "faster" is what wasted a ration of the user's night.
SPEED_TIE_FRACTION = 0.05
# Nozzle sag the hub treats as "never sagged" / "clearly starved". 229.5 against a 230 target is 0.5 C.
SAG_OK_C = 1.5
SAG_LIMITED_C = 5.0
MIN_THERMAL_SAMPLES = 3
# How long after the nozzle's TARGET changes before a shortfall counts again. A first layer often runs hotter,
# and the drop to the running target is a target change, not the hot end failing to keep up.
THERMAL_SETTLE_S = 60.0
# The head reached the ceiling if it got this close to it. 700 mm/s observed against a 700 ceiling.
CEILING_REACHED_FRACTION = 0.9
# A square_corner_velocity at or under this is at or near Klipper's default of 5 and is a suspect.
SQV_SUSPECT_MM_S = 6.0
# This much of the extruding moves being too short to ever cruise is what makes a plate junction-bound.
SHORT_MOVE_FRACTION = 0.8
# The most this module will ever suggest raising square_corner_velocity to. Above this the cost stops being
# purely cosmetic on most machines, and the point of a bounded suggestion is that it can be argued about.
SQV_SUGGEST_MAX_MM_S = 25.0
# A window shorter than this, or shorter than this many layers, cannot support a finish time. A 2-minute sample
# said 06:06 and a 4-minute sample said 08:10 for the same print; the 2-minute one reached the user.
MIN_WINDOW_S = 600.0
MIN_WINDOW_LAYERS = 2
# How far the speed factor may sit from 100% before the slicer's estimate stops modelling the print. The
# slicer computed its figure at stock speed and the per-printer bias was measured there too, so outside this
# band the quoted time is named as the slicer's view rather than a reading off the machine. `eta_blend` draws
# the same line at the same width (`STOCK_SPEED_TOL`).
OFF_STOCK_TOLERANCE = 0.02

# Two ETAs further apart than this disagree, and a disagreement is reported rather than averaged.
ETA_DISAGREE_S = 900.0
# How much a layer-based claim may exceed the file that is left before it is thrown out as impossible rather
# than merely optimistic. 15% absorbs sampling noise in `progress`; the measured failure overshot by 2x.
BYTE_BUDGET_TOLERANCE = 0.15


# ---- what the advisor is given ------------------------------------------------------------------
@dataclass
class Sample:
    """One row of a time series taken while the print ran. The advisor never samples anything itself: a
    tuning answer is built from a stretch of history, and a module that polls to build its own history would
    starve the printer's single-threaded Moonraker of the status its own UI depends on."""

    at: float                              # epoch seconds
    layer: int | None = None
    total_layers: int | None = None
    progress: float | None = None           # virtual_sdcard.progress -- BYTE fraction, not time
    print_duration_s: float | None = None   # excludes paused time, which is why it and not total_duration
    speed_factor: float | None = None       # gcode_move.speed_factor, 1.0 == 100%
    nozzle_c: float | None = None
    nozzle_target_c: float | None = None
    live_velocity: float | None = None      # motion_report.live_velocity


@dataclass
class Observation:
    """Everything the advisor was handed. Assembled by the route from the driver's cached status, the hub's own
    ETA history and ONE byte-range sample of the running file."""

    printer_id: str = ""
    printer_name: str = "this printer"
    state: str = ""                         # print_stats.state
    filename: str = ""
    # What the printer reports RIGHT NOW. Any of these may be a sample of a sawtooth; never render one as a
    # level without asking `tune_scan` whether the file writes it. Keys are Klipper `toolhead` fields.
    reported: dict[str, float | None] = field(default_factory=dict)
    # The machine's CONFIGURED ceilings, from `configfile.settings.printer`. These are the real limits; the
    # `reported` ones can have been moved by the file or by an earlier command.
    configured_max_velocity: float | None = None
    configured_max_accel: float | None = None
    speed_factor: float | None = None
    layer: int | None = None
    total_layers: int | None = None
    print_duration_s: float | None = None
    total_duration_s: float | None = None
    progress: float | None = None
    slicer_estimate_s: float | None = None  # the slicer's own TOTAL estimate, from the file's metadata
    # The slicer's own LIVE remaining estimate (`M73 R`, surfaced by the printer). Measured head to head on 229
    # real mid-print instants this is by far the best instrument available -- 0.27% median error against 1.92%
    # for byte position and 9.30% for a recent layer rate -- and it was simply unused.
    slicer_remaining_s: float | None = None
    # This printer's measured slicer bias, as a multiplier on the slicer's remaining estimate. The SV08 Max runs
    # 1.130 and the U1 0.968, so quoting an uncorrected slicer estimate is 13% out on the machine the user actually
    # uses. None means "not measured for this printer", and then the estimate is quoted uncorrected and SAYS so
    # rather than silently pretending to a precision it does not have.
    eta_bias: float | None = None
    object_count: int | None = None         # from Klipper's `exclude_object`; >1 means parts can be dropped
    live_velocity_now: float | None = None  # motion_report.live_velocity at the moment of the request
    samples: list[Sample] = field(default_factory=list)
    sample: FileSample | None = None        # the file AHEAD of the head. None when it could not be read.

    @property
    def printing(self) -> bool:
        return self.state in ("printing", "paused")


def build_observation(printer: dict[str, Any], *, motion: dict[str, Any] | None = None,
                      sample: FileSample | None = None, history: list[dict[str, Any]] | None = None,
                      object_count: int | None = None,
                      slicer_estimate_s: float | None = None,
                      slicer_remaining_s: float | None = None,
                      eta_bias: float | None = None) -> Observation:
    """Assemble an Observation from the hub's own Printer dict, the driver's motion limits, one file sample and
    the recorded series. Kept out of the route so the assembly can be tested against a real capture, and kept
    tolerant of every piece being absent: a missing piece makes a step report UNKNOWN, which is a result."""
    job = printer.get("job") or {}
    nozzles = (printer.get("temps") or {}).get("nozzles") or []
    rows = history or []
    samples = [Sample(at=(r.get("at_ms") or 0) / 1000.0, layer=r.get("layer"),
                      total_layers=r.get("total_layers"), progress=r.get("progress"),
                      print_duration_s=r.get("print_duration_s"), speed_factor=r.get("speed_factor"),
                      nozzle_c=r.get("nozzle_c"), nozzle_target_c=r.get("nozzle_target_c"),
                      live_velocity=r.get("live_velocity"))
               for r in rows if r.get("at_ms")]
    reported = dict((motion or {}).get("reported") or {})
    configured = (motion or {}).get("configured") or {}
    return Observation(
        printer_id=str(printer.get("id") or ""),
        printer_name=str(printer.get("name") or "this printer"),
        state=str(printer.get("state") or ""),
        filename=str(job.get("file") or ""),
        reported=reported,
        # `max_velocity` falls back to the reported value when the config cannot be read, because `VELOCITY=`
        # was measured never to appear in a real Orca file -- the reported ceiling IS the configured one.
        #
        # `max_accel` DOES NOT, and must not. `SET_VELOCITY_LIMIT ACCEL=` appears 1,141 times per 2 MB, so the
        # reported value is a sample of a sawtooth; an earlier version fell back to it here, which let a
        # bridge's 3000 become "the machine's acceleration" in the answer whenever the config read failed.
        # With no configured value the acceleration is simply unknown, and step 5 says so.
        configured_max_velocity=configured.get("max_velocity") or reported.get("max_velocity"),
        configured_max_accel=configured.get("max_accel"),
        speed_factor=printer.get("speed_factor"),
        layer=job.get("layer"), total_layers=job.get("total_layers"),
        print_duration_s=job.get("print_duration_s"), total_duration_s=job.get("total_duration_s"),
        progress=job.get("progress"), slicer_estimate_s=slicer_estimate_s,
        slicer_remaining_s=slicer_remaining_s, eta_bias=eta_bias,
        object_count=object_count, live_velocity_now=printer.get("live_velocity"),
        samples=samples, sample=sample)


# ---- findings -----------------------------------------------------------------------------------
@dataclass
class Finding:
    """One candidate cause, measured. `evidence` carries the numbers in plain English because the ruled-out
    steps are the point of the answer, not footnotes to it."""

    step: int
    cause: str
    title: str
    verdict: str
    evidence: str
    measured: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"step": self.step, "cause": self.cause, "title": self.title, "verdict": self.verdict,
                "evidence": self.evidence, "measured": self.measured}


@dataclass
class Lever:
    """Something that could be changed, and what it costs. `offer` False is a first-class answer: "your slicer
    owns this one" and "I will not raise that" are both more useful than a change that does nothing."""

    setting: str
    title: str
    offer: bool
    cost_class: str
    cost_plain: str
    ownership: str = LIVE
    command: str | None = None          # the exact G-code, for the app to put through its own safety check
    current: float | None = None
    suggested: float | None = None
    why_not: str = ""
    refused_even_if_asked: bool = False
    reversible: bool = True
    # Filled in by the route from `safety.Profiles`, never decided here: this module does not own safety policy.
    needs_confirmation: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"setting": self.setting, "title": self.title, "offer": self.offer,
                "cost_class": self.cost_class, "cost": self.cost_plain, "ownership": self.ownership,
                "command": self.command, "current": self.current, "suggested": self.suggested,
                "why_not": self.why_not, "refused_even_if_asked": self.refused_even_if_asked,
                "reversible": self.reversible, "needs_confirmation": self.needs_confirmation}


# ---- rate windows and the finish time -----------------------------------------------------------
@dataclass
class RateWindow:
    """A stretch of the print during which the settings did not change.

    **A window that spans a settings change is void, not averaged.** Averaging across one is how the same print
    got six different finish times in a night: the rate before and the rate after are two measurements of two
    different machines."""

    from_at: float
    to_at: float
    speed_factor: float | None
    layers_done: int = 0
    byte_delta: float = 0.0
    # The printer's own `print_duration` delta across the window. This EXCLUDES paused time, which is exactly
    # why rates are measured against it rather than the wall clock: a 20-minute pause inside a window shows
    # zero layers for 20 minutes, which on wall-clock time reads as the print having slowed down and produces
    # a confidently late finish. None when the printer did not report it, and then the wall clock is all there
    # is and `paused_s` says so.
    print_seconds: float | None = None

    @property
    def wall_seconds(self) -> float:
        return max(0.0, self.to_at - self.from_at)

    @property
    def seconds(self) -> float:
        """Time the printer was actually PRINTING across this window."""
        return self.print_seconds if self.print_seconds is not None else self.wall_seconds

    @property
    def paused_s(self) -> float:
        """How much of the window the printer was not printing. Zero when it cannot be known."""
        if self.print_seconds is None:
            return 0.0
        return max(0.0, self.wall_seconds - self.print_seconds)

    @property
    def layers_per_hour(self) -> float | None:
        return (self.layers_done / self.seconds) * 3600.0 if self.seconds > 0 and self.layers_done > 0 else None

    @property
    def byte_pct_per_hour(self) -> float | None:
        return (self.byte_delta * 100.0 / self.seconds) * 3600.0 if self.seconds > 0 and self.byte_delta > 0 \
            else None

    @property
    def usable(self) -> bool:
        return self.seconds >= MIN_WINDOW_S and self.layers_done >= MIN_WINDOW_LAYERS

    def to_dict(self) -> dict[str, Any]:
        return {"seconds": round(self.seconds, 1), "wall_seconds": round(self.wall_seconds, 1),
                "paused_s": round(self.paused_s, 1), "speed_factor": self.speed_factor,
                "layers_done": self.layers_done, "layers_per_hour": _r(self.layers_per_hour),
                "byte_pct_per_hour": _r(self.byte_pct_per_hour), "usable": self.usable}


def _r(v: float | None, places: int = 2) -> float | None:
    return None if v is None else round(v, places)


def rate_windows(samples: list[Sample]) -> list[RateWindow]:
    """Split a time series at every settings change, so no rate is ever measured across one.

    Only `speed_factor` splits a window today, because it is the only setting the hub can see change in its own
    history samples. A window is therefore "constant as far as the hub can tell", which is why
    `Answer.caveats` says so rather than claiming the settings were constant."""
    out: list[RateWindow] = []
    # `is not None`, not truthiness: a timestamp of 0.0 is a time, and `if s.at` silently dropped it.
    ordered = sorted([s for s in samples if s.at is not None], key=lambda s: s.at)
    run: list[Sample] = []
    for s in ordered:
        if run and s.speed_factor is not None and run[-1].speed_factor is not None \
                and not math.isclose(s.speed_factor, run[-1].speed_factor, rel_tol=1e-6):
            if len(run) >= 2:
                out.append(_window(run))
            # The new window starts AT the first sample carrying the new factor, not at the one before it.
            # Carrying the previous sample over (an earlier version did) made every window straddle the change
            # by one sampling interval -- up to 30 s of the old settings inside the new window's rate, which is
            # the averaging-across-a-change this function exists to prevent.
            run = []
        run.append(s)
    if len(run) >= 2:
        out.append(_window(run))
    return out


def _window(run: list[Sample]) -> RateWindow:
    a, b = run[0], run[-1]
    layers = 0
    if a.layer is not None and b.layer is not None:
        layers = max(0, b.layer - a.layer)
    bytes_ = 0.0
    if a.progress is not None and b.progress is not None:
        bytes_ = max(0.0, b.progress - a.progress)
    printed = None
    if a.print_duration_s is not None and b.print_duration_s is not None:
        printed = max(0.0, b.print_duration_s - a.print_duration_s)
    # The factor of the window is the one in force THROUGH it, which is the later sample's: a window is cut at
    # the change and restarted from it.
    return RateWindow(from_at=a.at, to_at=b.at, speed_factor=b.speed_factor, layers_done=layers,
                      byte_delta=bytes_, print_seconds=printed)


@dataclass
class Eta:
    """A finish time, WHERE IT CAME FROM, and how long it watched.

    **ONE SOURCE QUOTES A TIME, AND IT COMES FROM THE SLICER.** Measured head to head on 229 real mid-print
    instants, against each run's own `print_duration`:

    | instrument | median error | p90 |
    | --- | --- | --- |
    | the slicer's own remaining estimate (`M73 R`) | **0.27%** | **0.38%** |
    | the pace estimator that ships today | 1.33% | 3.01% |
    | the slicer's time-percent | 1.35% | 3.24% |
    | byte position (`virtual_sdcard.progress`) | 1.92% | 2.97% |
    | a recent layer rate | 9.30% | 12.63% |

    So layers are 7x worse than the best and are not a time source here. **Bytes are not either** -- they are
    the weaker of the two instruments this module originally compared, not the better one, and an earlier
    version of this file quoted a byte-derived finish time as its answer. Byte rate stays, as a THROUGHPUT
    measure and as a feasibility check; it no longer produces the number anyone is told.

    **WHAT ACTUALLY SHIPS TODAY IS NOT THE 0.27% ROW, AND THIS DOCSTRING USED TO IMPLY IT WAS.** `M73 R` is
    the top row and it is **NOT WIRED**: nothing sets `Observation.slicer_remaining_s`, the route passes it as
    None, so `_quote_slicer` always falls through to `estimated_time - print_duration`. That subtraction is a
    DIFFERENT instrument and it is **unmeasured** -- it is not in the table above, and it may well be worse
    than the 1.33% pace estimator sitting beside it, because a total fixed at slice time knows nothing about
    the speed factor the print is actually running at. Do not quote 0.27% for the number this module returns;
    the measured claim belongs to a row that is not in use. Wiring `M73 R` is what would earn it.

    The estimate is corrected by that printer's measured bias (`Observation.eta_bias`), which is
    `median(print_duration / estimated_time)` -- a ratio of TOTALS, 1.130 on the SV08 Max and 0.968 on the U1.
    Because it is a ratio of totals it multiplies the TOTAL and the elapsed clock is then subtracted; applying
    it to a remainder scales time that has already happened and runs 39 minutes early at five hours elapsed.
    Everything else in here is a cross-check, labelled as one.
    """

    basis: str = "none"            # slicer_bias_corrected | slicer_uncorrected | none
    finish_epoch: float | None = None
    source_plain: str = ""         # where the quoted time came from, in words, for the customer
    bias: float | None = None      # the multiplier applied, if any
    watched_s: float = 0.0
    # Cross-checks ONLY. Never assigned to `finish_epoch`; kept so the answer can show its working and so a
    # wild disagreement is visible rather than hidden.
    layers_epoch: float | None = None
    bytes_epoch: float | None = None
    slicer_epoch: float | None = None
    throughput: dict[str, Any] = field(default_factory=dict)
    caveats: list[str] = field(default_factory=list)
    disagreement_s: float | None = None
    # Non-empty when extrapolating the recent layer cost would have needed more file than exists. Kept as
    # evidence for why a layer rate is not used to quote a time.
    impossible_because: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"basis": self.basis, "finish_epoch": self.finish_epoch, "source": self.source_plain,
                "bias": self.bias, "watched_s": round(self.watched_s, 1),
                "cross_checks": {"layers_epoch": self.layers_epoch, "bytes_epoch": self.bytes_epoch,
                                 "slicer_epoch": self.slicer_epoch},
                "throughput": dict(self.throughput),
                "disagreement_s": _r(self.disagreement_s, 0),
                "impossible_because": self.impossible_because, "caveats": list(self.caveats)}


def estimate_finish(obs: Observation, *, now: float) -> Eta:
    """Build a finish time from observed progress over a stretch at constant settings.

    TWO UNITS, AND THEY ARE NOT PEERS. A layer-based figure is a CLAIM; the file's remaining bytes are a
    CONSERVED BUDGET that can falsify it outright. Per-layer cost varies six-fold on a real plate, so
    multiplying out a recent layer cost can produce a time that is not merely wrong but impossible -- needing
    more file than exists. That check runs here and discards the layer figure when it fails.

    Refuses rather than guesses. A window shorter than `MIN_WINDOW_S` or thinner than `MIN_WINDOW_LAYERS`
    yields basis "slicer" (the file's own estimate, clearly labelled as the slicer's) or "none", and says how
    long it actually watched. That refusal is the feature: the optimistic 2-minute number is the one that
    reached the user and had to be corrected."""
    eta = Eta()
    wins = rate_windows(obs.samples)
    _quote_slicer(eta, obs, now=now)
    if not wins:
        eta.caveats.append("I have no history of this print at constant settings yet, so I have not measured "
                           "a rate at all.")
        return eta

    w = wins[-1]
    eta.watched_s = w.seconds
    if len(wins) > 1:
        eta.caveats.append(f"The settings changed {len(wins) - 1} time(s) during this print, so I measured only "
                           f"the {_mins(w.seconds)} since the last change. Earlier stretches are a different "
                           f"machine and averaging across them is how an estimate goes wrong.")
    if not w.usable:
        eta.caveats.append(f"I have watched {_mins(w.seconds)} and {w.layers_done} layer(s) at these settings. "
                           f"That is not enough to give you a finish time -- it needs "
                           f"{_mins(MIN_WINDOW_S)} and {MIN_WINDOW_LAYERS} layers. "
                           f"A 2-minute sample of this print once said 06:06 and a 4-minute one said 08:10.")
        return eta

    if w.paused_s > 60.0:
        eta.caveats.append(f"The print was paused for about {_mins(w.paused_s)} inside the stretch I measured. "
                           f"I measured the rate against the printer's own printing clock, which excludes "
                           f"that, so the pause has not been counted as the print running slowly.")
    lph = w.layers_per_hour
    if lph and obs.layer is not None and obs.total_layers:
        remaining_layers = max(0, obs.total_layers - obs.layer)
        eta.layers_epoch = now + (remaining_layers / lph) * 3600.0
    bph = w.byte_pct_per_hour
    if bph and obs.progress is not None:
        remaining_pct = max(0.0, 100.0 - obs.progress * 100.0)
        eta.bytes_epoch = now + (remaining_pct / bph) * 3600.0

    # THROUGHPUT, not time. These say how fast the print is going, which is what a tuning answer is about.
    # Neither is ever assigned to `finish_epoch`: measured against 229 real instants a layer rate is 9.30% out
    # and byte position 1.92%, against 0.27% for the slicer's own remaining estimate.
    eta.throughput = {"layers_per_hour": _r(lph), "file_pct_per_hour": _r(bph),
                      "measured_over_s": round(w.seconds, 1), "speed_factor": w.speed_factor}

    # Evidence for WHY a layer rate does not quote a time here: extrapolating the recent per-layer cost can
    # need more file than physically remains.
    eta.impossible_because = _falsify_against_byte_budget(w, obs)
    if eta.impossible_because:
        eta.layers_epoch = None
        eta.caveats.append(eta.impossible_because)

    if eta.finish_epoch and eta.bytes_epoch:
        eta.disagreement_s = eta.bytes_epoch - eta.finish_epoch
        if abs(eta.disagreement_s) > ETA_DISAGREE_S:
            eta.caveats.append(
                f"Cross-check: at the rate it is working through the file, the bytes left would run to about "
                f"{_clock(eta.bytes_epoch)}, against the {_clock(eta.finish_epoch)} I have quoted. I am not "
                f"averaging them and I am not switching to the byte figure -- byte position runs fast through "
                f"sparse regions and slow through dense ones, so it drifts with the shape of the plate rather "
                f"than with time. On the one print measured end to end it came out 54 minutes wide. Treat the "
                f"gap as a reason to re-check later, not as a second opinion of equal weight.")
    return eta


def _quote_slicer(eta: Eta, obs: Observation, *, now: float) -> None:
    """Set the one quoted finish time: the slicer's own remaining estimate, corrected by this printer's bias.

    Prefers the slicer's LIVE remaining figure (`M73 R`) over total-estimate-minus-elapsed, because that is the
    0.27%-median instrument and the subtraction is not: a total estimate is fixed at slice time and knows
    nothing about the speed factor the print is actually running at. Whichever it used is named in
    `source_plain`, because "say which source a time came from" is the whole point of this rework.
    """
    bias = obs.eta_bias if (obs.eta_bias and obs.eta_bias > 0) else None
    uncorrected: float | None = None
    corrected: float | None = None
    source = ""

    if obs.slicer_remaining_s is not None and obs.slicer_remaining_s > 0:
        uncorrected = obs.slicer_remaining_s
        source = "the slicer's own estimate of the time left, as the printer is reporting it"
        # A REMAINING figure scales by the whole bias: if this machine runs 13% longer than its slicer
        # predicts, the slicer's view of the time left is optimistic by the same proportion.
        corrected = uncorrected * bias if bias else None
    elif obs.slicer_estimate_s and obs.print_duration_s is not None:
        gap = obs.slicer_estimate_s - obs.print_duration_s
        if gap > 0:
            uncorrected = gap
            source = ("the slicer's total estimate for the file, less the time already printed -- weaker than "
                      "the printer's own live figure, which this printer is not reporting")
            # **THE BIAS APPLIES TO THE ESTIMATE, NOT TO TIME THAT HAS ALREADY HAPPENED.** The bias is
            # `median(print_duration / estimated_time)`, a ratio of TOTALS -- so the corrected TOTAL is
            # `estimate * bias` and the time left is that total less the elapsed clock. `eta_blend` does
            # exactly this (it multiplies the total, never a remainder).
            #
            # Scaling the gap instead -- `(estimate - elapsed) * bias` -- multiplies the already-elapsed real
            # time by the bias as well, and is wrong by `elapsed * (1 - bias)`. On the SV08 Max's measured
            # 1.130 at five hours elapsed that is **39 minutes early**, quoted confidently and labelled only
            # "weaker". That was the defect this branch shipped with.
            corrected = (obs.slicer_estimate_s * bias) - obs.print_duration_s if bias else None

    if uncorrected is None:
        return
    eta.slicer_epoch = now + uncorrected

    # THE SLICER'S ESTIMATE WAS COMPUTED FOR 100% SPEED, AND THE BIAS WAS MEASURED THERE TOO. At an off-stock
    # speed factor neither models what the machine is doing, and the motivating print for this whole feature
    # ran at 300-400%. `eta_blend` caps its confidence for the same reason (`CONF_OFF_STOCK_CAP`).
    #
    # It is SAID, not corrected. Dividing the estimate by the speed factor would be the exact error this
    # module exists to prevent -- multiplying instead of measuring -- and the measurement says it would be
    # wrong: on this plate 400% achieved the same rate as 300%, so the speed factor had stopped buying time
    # and a 4x-shorter estimate would have been nonsense. The one print scored end to end at this speed came
    # in 13 minutes from the slicer's figure, so the honest line is "this does not model it" and not "this is
    # useless".
    sf = obs.speed_factor
    if sf is not None and abs(sf - 1.0) > OFF_STOCK_TOLERANCE:
        eta.caveats.append(
            f"This figure comes from the slicer's estimate, which was worked out for 100% speed, and you are "
            f"running at {sf * 100:.0f}%. It does not model that. I am deliberately NOT dividing it by "
            f"{sf:.2f}: a speed factor does not shorten a print in proportion -- step 1 above measures what "
            f"yours is actually achieving -- so scaling the estimate would be arithmetic standing in for a "
            f"measurement. Treat the time as the slicer's view, not as a reading off your machine.")

    if corrected is not None and corrected > 0:
        eta.bias = bias
        eta.basis = "slicer_bias_corrected"
        pct = abs((bias or 1.0) - 1.0) * 100.0
        direction = "longer" if (bias or 1.0) > 1 else "shorter"
        remaining = corrected
        eta.source_plain = (f"{source}, stretched by {bias:.3f} because this printer has measurably "
                            f"run about {pct:.0f}% {direction} than its slicer predicts")
    elif corrected is not None:
        # The correction puts the finish in the PAST: this print has already run longer than the corrected
        # total. Quoting a past time is useless and quoting the corrected one as a future time is a lie, so the
        # uncorrected figure is quoted and named as a floor rather than a prediction.
        eta.basis = "slicer_uncorrected"
        remaining = uncorrected
        eta.source_plain = (f"{source}. This printer's measured bias of {bias:.3f} would put the finish in the "
                            f"past, so this is the uncorrected figure -- treat it as the earliest this can "
                            f"end, not as a prediction")
    else:
        eta.basis = "slicer_uncorrected"
        remaining = uncorrected
        eta.source_plain = (f"{source}. I have no measured bias for this printer yet, so it is uncorrected -- "
                            f"on the machines where that has been measured the slicer is out by up to 13%")
    eta.finish_epoch = now + remaining


def _falsify_against_byte_budget(w: RateWindow, obs: Observation) -> str | None:
    """Is the layer-based finish time ARITHMETICALLY IMPOSSIBLE given how much file is left?

    **Layer count is not a conserved quantity. Bytes are.** Measured on the 40-part plate: layer 84 cost 12.3
    minutes and 1.71% of the file, layer 85 cost 13.1 minutes and 1.80%, against a since-start average of 6.6
    minutes -- a six-fold spread. Extrapolating those gave finish times of 10:41 and 12:30 and **both were
    impossible**: 29 remaining layers at 1.8% of the file each needs 52% of the file, and only about 25% of it
    was left.

    So a layer figure is a claim and this is the check that throws it out, rather than merely disagreeing with
    it. Returns the plain reason it cannot happen, or None when the claim fits in what remains.
    """
    if obs.progress is None or not obs.total_layers or obs.layer is None:
        return None
    if w.layers_done <= 0 or w.byte_delta <= 0:
        return None
    per_layer = w.byte_delta / w.layers_done            # fraction of the WHOLE file per layer, recently
    remaining_layers = max(0, obs.total_layers - obs.layer)
    if remaining_layers <= 0:
        return None
    needed = per_layer * remaining_layers
    left = max(0.0, 1.0 - obs.progress)
    if needed <= left * (1.0 + BYTE_BUDGET_TOLERANCE):
        return None
    return (f"I will not give you a layer-based time, because the arithmetic does not work. The "
            f"{remaining_layers} layers still to print have recently been costing {per_layer * 100:.2f}% of "
            f"the file each, which would need {needed * 100:.0f}% of the file -- and only {left * 100:.0f}% of "
            f"it is left. Layers near the top of a plate are cheaper than the ones through the middle, so a "
            f"recent per-layer cost cannot simply be multiplied out.")


# ---- the five steps, in order -------------------------------------------------------------------
def _speed_factor_step(obs: Observation) -> Finding:
    wins = [w for w in rate_windows(obs.samples) if w.usable and w.layers_per_hour and w.speed_factor]
    by_factor: dict[float, list[float]] = {}
    for w in wins:
        by_factor.setdefault(round(w.speed_factor or 0.0, 3), []).append(w.layers_per_hour or 0.0)
    rates = {f: statistics.mean(v) for f, v in by_factor.items()}
    measured = {"rates_by_speed_factor": {f"{int(f * 100)}%": _r(r) for f, r in sorted(rates.items())},
                "unit": "layers per hour", "windows_measured": len(wins)}
    if len(rates) < 2:
        seen = ", ".join(f"{int(f * 100)}%" for f in sorted(rates)) or "none"
        return Finding(1, "speed_factor_exhausted", "Is the speed factor already exhausted?", UNKNOWN,
                       f"I cannot tell yet. I have a clean measurement at {seen} only, and telling whether a "
                       f"higher speed factor is still buying time needs two of them at the same settings "
                       f"otherwise. Raising it and watching for {_mins(MIN_WINDOW_S)} would answer it.",
                       measured)
    lo, hi = min(rates), max(rates)
    r_lo, r_hi = rates[lo], rates[hi]
    gain = (r_hi - r_lo) / r_lo if r_lo > 0 else 0.0
    if gain <= SPEED_TIE_FRACTION:
        return Finding(1, "speed_factor_exhausted", "Is the speed factor already exhausted?", EXHAUSTED,
                       f"Yes, it is exhausted. At {int(hi * 100)}% this print managed {r_hi:.2f} layers/hour "
                       f"and at {int(lo * 100)}% it managed {r_lo:.2f} -- the same rate. The speed factor has "
                       f"stopped buying anything, so raising it further is free and useless.",
                       measured | {"gain_fraction": _r(gain, 4)})
    return Finding(1, "speed_factor_exhausted", "Is the speed factor already exhausted?", RULED_OUT,
                   f"No -- the speed factor is still working. {int(hi * 100)}% gave {r_hi:.2f} layers/hour "
                   f"against {int(lo * 100)}%'s {r_lo:.2f}, which is {gain * 100:.0f}% more.",
                   measured | {"gain_fraction": _r(gain, 4)})


def _steady_thermal_samples(samples: list[Sample]) -> list[Sample]:
    """Only the stretch where the nozzle was supposed to be AT its target already.

    **Warm-up is not sag, and this nearly shipped as a false "thermally limited" on every print the hub
    watched from the beginning.** Klipper reports `printing` while the start macro heats the nozzle, so the
    series records a cold nozzle against a hot target -- a measured 170 C "shortfall" that is simply a kettle
    boiling. Two exclusions, both of them the same idea:

    * Nothing before the nozzle FIRST reaches its target. Until then the gap is the ramp, not starvation.
    * Nothing in the `THERMAL_SETTLE_S` after the target CHANGES (first layer often runs hotter), and the new
      target has to be reached afresh before anything counts again.

    Both make the step report less than the truth and never more: the worst case is missing a real thermal
    limit in the first minute of a print, which the next request re-measures.
    """
    usable: list[Sample] = []
    target: float | None = None
    changed_at: float | None = None
    reached = False
    for s in sorted(samples, key=lambda x: x.at):
        if s.nozzle_c is None or not s.nozzle_target_c or s.nozzle_target_c <= 0:
            continue
        if target is None or abs(s.nozzle_target_c - target) > 0.5:
            if target is not None:
                changed_at = s.at
            target, reached = s.nozzle_target_c, False
        if (s.nozzle_target_c - s.nozzle_c) <= SAG_OK_C:
            reached = True          # it got there; from here a shortfall means something
        if not reached:
            continue
        if changed_at is not None and (s.at - changed_at) < THERMAL_SETTLE_S:
            continue
        usable.append(s)
    return usable


def _thermal_step(obs: Observation) -> Finding:
    steady = _steady_thermal_samples(obs.samples)
    sags = [(s.nozzle_target_c - s.nozzle_c) for s in steady]       # type: ignore[operator]
    temps = [s.nozzle_c for s in steady if s.nozzle_c is not None]
    targets = {s.nozzle_target_c for s in steady if s.nozzle_target_c}
    measured = {"samples": len(sags), "max_sag_c": _r(max(sags)) if sags else None,
                "mean_sag_c": _r(statistics.mean(sags)) if sags else None,
                "nozzle_range_c": [_r(min(temps), 1), _r(max(temps), 1)] if temps else None,
                "targets_c": sorted(targets)}
    title = "Is it thermally limited?"
    if len(sags) < MIN_THERMAL_SAMPLES:
        return Finding(2, "thermally_limited", title, UNKNOWN,
                       f"I cannot tell. I need at least {MIN_THERMAL_SAMPLES} nozzle readings against a target "
                       f"and I have {len(sags)}. The thing to look for is the nozzle SAGGING below its target "
                       f"under load, not the number itself.", measured)
    worst = max(sags)
    rng = f"{min(temps):.1f}-{max(temps):.1f}" if temps else "?"
    tgt = f"{sorted(targets)[0]:g}" if targets else "?"
    if worst <= SAG_OK_C:
        return Finding(2, "thermally_limited", title, RULED_OUT,
                       f"No. The nozzle held {rng} C against a {tgt} C target and never sagged -- worst "
                       f"shortfall {worst:.1f} C. A hotter nozzle buys nothing here, which kills the obvious "
                       f"lever. The signal is sag under load, not the absolute temperature.", measured)
    if worst >= SAG_LIMITED_C:
        return Finding(2, "thermally_limited", title, CONFIRMED,
                       f"Yes. The nozzle fell {worst:.1f} C below its {tgt} C target, so the hot end cannot "
                       f"keep up with the flow being asked of it. It is melting as fast as it can and the head "
                       f"is waiting on plastic.", measured)
    return Finding(2, "thermally_limited", title, UNKNOWN,
                   f"Borderline. Worst shortfall was {worst:.1f} C against a {tgt} C target, which is more than "
                   f"I would call steady and less than I would call starved. I am not counting it either way.",
                   measured)


def _dwell_step(obs: Observation) -> Finding:
    title = "Is it dwell-limited -- waits baked into the file?"
    if obs.sample is None:
        return Finding(3, "dwell_limited", title, UNKNOWN,
                       "I could not read the running file, so I cannot say whether it contains waits.", {})
    n = obs.sample.shape.dwell_commands
    measured = {"g4_commands": n, "bytes_scanned": obs.sample.bytes_read,
                "from_byte": obs.sample.from_byte}
    kb = obs.sample.bytes_read / 1_000_000
    if n == 0:
        return Finding(3, "dwell_limited", title, RULED_OUT,
                       f"No. There is not one `G4` wait in the next {kb:.1f} MB of the file, so "
                       f"nothing is pausing on purpose.", measured)
    return Finding(3, "dwell_limited", title, CONFIRMED,
                   f"Partly. The file holds {n:,} `G4` waits in the next {kb:.1f} MB. Those are instructions "
                   f"to stand still and no setting on the printer will skip them -- they come out at the "
                   f"slicer.", measured)


def _feedrate_step(obs: Observation) -> Finding:
    title = "Are the commanded feedrates being scaled at all?"
    vels = [s.live_velocity for s in obs.samples if s.live_velocity is not None]
    if obs.live_velocity_now is not None:
        vels.append(obs.live_velocity_now)
    ceiling = obs.configured_max_velocity or obs.reported.get("max_velocity")
    measured = {"peak_live_velocity_mm_s": _r(max(vels), 1) if vels else None,
                "mean_live_velocity_mm_s": _r(statistics.mean(vels), 1) if vels else None,
                "machine_ceiling_mm_s": ceiling, "samples": len(vels)}
    if not vels or not ceiling:
        return Finding(4, "feedrate_not_scaled", title, UNKNOWN,
                       "I cannot tell -- I have no head-speed readings, or the machine does not report a "
                       "velocity ceiling to compare them against.", measured)
    peak = max(vels)
    if peak >= ceiling * CEILING_REACHED_FRACTION:
        return Finding(4, "feedrate_not_scaled", title, RULED_OUT,
                       f"No, scaling is working. The head was seen at {peak:.0f} mm/s against the machine's "
                       f"{ceiling:.0f} mm/s ceiling, so the speed factor is reaching the moves and the limit "
                       f"is not there.", measured)
    return Finding(4, "feedrate_not_scaled", title, UNKNOWN,
                   f"The head never got above {peak:.0f} mm/s against a {ceiling:.0f} mm/s ceiling. That is "
                   f"not proof the scaling is broken -- on a plate of small parts the head cannot reach the "
                   f"ceiling however fast you ask, which is what step 5 measures. I am not counting this as "
                   f"the cause.", measured)


def _junction_step(obs: Observation) -> Finding:
    title = "Is it junction- and acceleration-limited?"
    sqv = obs.reported.get("square_corner_velocity")
    # The CONFIGURED acceleration only. Never the reported one: mid-print that is whatever the file set last,
    # and using it here would quote a bridge's 3000 as the machine's limit in the sentence the customer reads.
    accel = obs.configured_max_accel
    ceiling = obs.configured_max_velocity or obs.reported.get("max_velocity")
    shape = obs.sample.shape if obs.sample else None
    need = accel_distance_mm(sqv or 0.0, ceiling or 0.0, accel or 0.0) if (sqv is not None and ceiling and
                                                                           accel) else None
    need_total = need * 2 if need else None
    frac = shape.fraction_shorter_than(need_total) if (shape and need_total) else None
    measured = {"square_corner_velocity_mm_s": sqv, "minimum_cruise_ratio": obs.reported.get(
        "minimum_cruise_ratio"), "machine_accel_mm_s2": accel, "machine_ceiling_mm_s": ceiling,
        "mm_needed_to_reach_ceiling_and_stop": _r(need_total, 1),
        "median_extruding_move_mm": shape.median_length_mm if shape else None,
        "fraction_of_moves_too_short_to_cruise": _r(frac, 4),
        "extruding_moves_measured": shape.extruding_moves if shape else None,
        "geometry_trustworthy": shape.trustworthy if shape else None}
    if shape is None or frac is None or not shape.trustworthy:
        if shape is None:
            why = "I could not read the running file"
        elif not shape.trustworthy:
            why = shape.untrustworthy_because or "I could not measure the move lengths reliably"
        elif accel is None:
            why = ("this printer does not tell the hub the acceleration it is CONFIGURED for, and the value it "
                   "reports mid-print is whatever the file set a moment ago rather than a setting")
        elif ceiling is None:
            why = "this printer does not report a top speed to measure its moves against"
        else:
            why = "I could not measure the move lengths reliably"
        return Finding(5, "junction_limited", title, UNKNOWN,
                       f"I cannot measure this: {why}. This is usually the answer on a plate of many small "
                       f"parts, so not being able to check it is the gap worth closing.", measured)
    if sqv is None:
        return Finding(5, "junction_limited", title, UNKNOWN,
                       "The printer does not report its corner speed, so I cannot check the limit that "
                       "usually binds on a plate like this.", measured)
    if frac >= SHORT_MOVE_FRACTION and sqv <= SQV_SUSPECT_MM_S:
        mcr = obs.reported.get("minimum_cruise_ratio")
        mcr_bit = (f" `minimum_cruise_ratio` is {mcr:g}, which also stops short moves ever using the "
                   f"machine's {accel:,.0f} acceleration." if mcr else "")
        return Finding(5, "junction_limited", title, CONFIRMED,
                       f"Yes -- this is it. The corner speed is {sqv:g} mm/s, and {frac * 100:.1f}% of the "
                       f"extruding moves still to print are shorter than the {need_total:.0f} mm the head would "
                       f"need to reach {ceiling:.0f} mm/s and stop again. The median move is "
                       f"{shape.median_length_mm:g} mm. So the head spends the print accelerating and braking "
                       f"and almost never cruises, and it drops to {sqv:g} mm/s at every corner -- thousands of "
                       f"them on a plate of small parts.{mcr_bit} "
                       f"**This is why steps 1 to 4 all came back negative: the speed factor scales the "
                       f"commanded feedrate, and the feedrate was never the binding limit.**", measured)
    if sqv > SQV_SUSPECT_MM_S:
        return Finding(5, "junction_limited", title, RULED_OUT,
                       f"Not the default, at least. The corner speed is already {sqv:g} mm/s, well above "
                       f"Klipper's default of 5, so the easy part of this has been done. "
                       f"{frac * 100:.1f}% of moves are still too short to cruise.", measured)
    return Finding(5, "junction_limited", title, RULED_OUT,
                   f"No. Only {frac * 100:.1f}% of the extruding moves are too short to reach the machine's "
                   f"ceiling, so the head does get to cruise and the corners are not what is holding it up.",
                   measured)


# ---- levers --------------------------------------------------------------------------------------
def levers_for(obs: Observation, findings: list[Finding]) -> list[Lever]:
    """What could be changed, each with its cost, and each checked against the running file first.

    Three rules, all of which were a wrong answer before they were a rule:
    * A setting the file re-asserts is NOT offered. Sending it looks like it works and does nothing.
    * Raising `max_velocity` past the machine's configured ceiling is REFUSED, even if the customer asks. The
      cost is mechanical: a skipped step, a layer shift, the plate.
    * On a plate printed by layer, dropping parts is a real option and is often the only one that works. It
      gets said.
    """
    out: list[Lever] = []
    sample = obs.sample
    sqv = obs.reported.get("square_corner_velocity")
    confirmed = {f.cause for f in findings if f.verdict == CONFIRMED}

    # --- corner speed: the lever that actually works on a part-heavy plate ---------------------
    own = sample.ownership.get("square_corner_velocity") if sample else None
    if own is not None and sqv is not None:
        verdict, how = resolve_verdict(own, sqv, sample)
        offer = verdict == LIVE and "junction_limited" in confirmed
        suggested = min(SQV_SUGGEST_MAX_MM_S, max(sqv * 2.0, sqv + 5.0)) if sqv else None
        out.append(Lever(
            setting="square_corner_velocity",
            title="Raise the speed the head is allowed to carry through a corner",
            offer=offer, cost_class=COSMETIC,
            cost_plain="The print will look worse on visible curves and corners -- ringing and ghosting, the "
                       "faint echo you see after a sharp edge. Nothing mechanical is at risk, and sending the "
                       "old value back undoes it immediately.",
            ownership=verdict,
            command=(f"SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY={suggested:g}"
                     if offer and suggested else None),
            current=sqv, suggested=suggested if offer else None,
            why_not=("" if offer else
                     (f"Your slicer owns this one -- {how}. Change it and re-slice." if verdict != LIVE
                      else "The corners are not what is holding this print up, so raising this would cost you "
                           "surface quality for nothing.")),
            reversible=True))

    # --- acceleration: usually read-only mid-print, and that is the honest answer --------------
    own = sample.ownership.get("max_accel") if sample else None
    if own is not None:
        reported_accel = obs.reported.get("max_accel")
        verdict, how = resolve_verdict(own, reported_accel, sample)
        ceiling_accel = obs.configured_max_accel
        # WHEN THE FILE LEAVES ACCELERATION ALONE, THE REPORTED VALUE IS A LEVEL AND NOT A SAWTOOTH, so it can
        # be quoted and a change to it persists. Raising it only as far as the machine's CONFIGURED
        # acceleration keeps the cost cosmetic -- that is a limit the machine already accepts -- which is why
        # the suggestion is clamped to it rather than being a free number.
        headroom = (verdict == LIVE and reported_accel is not None and ceiling_accel is not None
                    and not own.is_sawtooth and reported_accel < ceiling_accel)
        offer_accel = bool(headroom and "junction_limited" in confirmed)
        if verdict == LIVE and not headroom:
            why = ("Acceleration is already at the machine's configured limit, so there is nothing to raise it "
                   "to without going past what the machine is set up for."
                   if reported_accel is not None and ceiling_accel is not None
                   else "I cannot tell what this machine's configured acceleration is, so I will not suggest a "
                        "number for it.")
        elif verdict == LIVE:
            why = ("" if offer_accel else
                   "The corners are not what is holding this print up, so raising this would cost you surface "
                   "quality for nothing.")
        else:
            why = (f"Your slicer owns this one -- {how}. Anything I send is overwritten a fraction of a "
                   f"second later, so a change here would look like it worked and do nothing. To change it, "
                   f"change the acceleration in your slicer profile and re-slice.")
        out.append(Lever(
            setting="max_accel",
            title="Raise acceleration",
            offer=offer_accel, cost_class=COSMETIC,
            cost_plain="Faster direction changes shake the machine more, so corners ring and tall thin parts "
                       "can wobble.",
            ownership=verdict,
            command=(f"SET_VELOCITY_LIMIT ACCEL={ceiling_accel:g}" if offer_accel else None),
            # Quoted ONLY when the file leaves it alone. While the slicer is re-asserting it this is a sample
            # of a sawtooth and reporting it as the current setting is the bug this module was built around.
            current=(reported_accel if verdict == LIVE and not own.is_sawtooth else None),
            suggested=(ceiling_accel if offer_accel else None),
            why_not=why,
            reversible=True))

    # --- minimum cruise ratio -------------------------------------------------------------------
    own = sample.ownership.get("minimum_cruise_ratio") if sample else None
    mcr = obs.reported.get("minimum_cruise_ratio")
    if own is not None and mcr is not None:
        verdict, how = resolve_verdict(own, mcr, sample)
        out.append(Lever(
            setting="minimum_cruise_ratio",
            title="Let short moves use the machine's full acceleration",
            offer=verdict == LIVE and "junction_limited" in confirmed, cost_class=COSMETIC,
            cost_plain="Short moves get more aggressive, which shows up as ringing on small details.",
            ownership=verdict,
            command=("SET_VELOCITY_LIMIT MINIMUM_CRUISE_RATIO=0" if verdict == LIVE and
                     "junction_limited" in confirmed else None),
            current=mcr, suggested=0.0 if verdict == LIVE else None,
            why_not="" if verdict == LIVE else f"Your slicer owns this one -- {how}.",
            reversible=True))

    # --- max velocity: refused, and the refusal is the point ------------------------------------
    ceiling = obs.configured_max_velocity
    if ceiling:
        out.append(Lever(
            setting="max_velocity",
            title=f"Raise the machine's top speed above {ceiling:.0f} mm/s",
            offer=False, cost_class=MECHANICAL,
            cost_plain="A motor asked to go faster than it is configured for can skip a step, and a skipped "
                       "step shifts every layer above it -- which means the whole plate, not a blemish.",
            ownership=LIVE,
            command=None, current=ceiling,
            why_not="PrinterPilot will not offer this, and will not do it if you ask: past the speed this "
                    "machine is set up for, a motor can skip a step and you lose the entire plate rather than "
                    "some surface finish.",
            refused_even_if_asked=True, reversible=False))

    # --- fewer parts ------------------------------------------------------------------------------
    if (obs.object_count or 0) > 1 and "junction_limited" in confirmed:
        n = obs.object_count or 0
        out.append(Lever(
            setting="fewer_parts",
            title=f"Print fewer than {n} parts on the plate",
            offer=True, cost_class=NO_COST,
            cost_plain="You get fewer parts out of this run, and nothing about the ones you do get is worse. "
                       "On a plate printed layer by layer this is often the only thing that actually works, "
                       "because the time goes into the corners of every part on every layer.",
            ownership=LIVE, command=None, why_not="", reversible=False))
    return out


@dataclass
class EarlyStop:
    """Can the print be stopped now and the finished parts kept?

    THE FIRST THING ANYONE REACHES FOR AGAINST A DEADLINE, and on a by-layer plate the answer is no -- you get
    nothing. Every layer visits every part, so at 72% all forty parts are 72% tall and not one of them is a
    part. Sliced by object the answer reverses completely.

    **`keeps_anything` is None when it cannot be told, and None must never be shown as yes.** Being wrong in
    the permissive direction means someone cancels a print expecting a box of finished parts and ends up with
    forty ruined ones, which is the plate destroyed on our advice.
    """

    keeps_anything: bool | None = None
    plain: str = ""
    parts: int | None = None
    order: str = UNKNOWN_ORDER

    def to_dict(self) -> dict[str, Any]:
        return {"keeps_anything": self.keeps_anything, "plain": self.plain, "parts": self.parts,
                "order": self.order}


def early_stop_for(obs: Observation) -> EarlyStop:
    """Settle "can I stop now and keep what is finished?" from the running file."""
    if obs.sample is None:
        return EarlyStop(None, "I could not read the running file, so I cannot tell you whether stopping now "
                               "would leave you with any finished parts. Do not count on it.")
    plate = obs.sample.plate
    n = plate.objects_seen or obs.object_count
    pct = f"{obs.progress * 100:.0f}%" if obs.progress is not None else "this point"
    if plate.order == BY_LAYER:
        return EarlyStop(
            False,
            f"No -- stopping now gives you nothing usable. This plate is printed a layer at a time across "
            f"every part ({plate.because}), so at {pct} all {n} of them are {pct} tall and none of them is "
            f"finished. If you need some parts early, that is a decision at slicing time: sliced one part at "
            f"a time, stopping would keep everything already done.",
            parts=n, order=plate.order)
    if plate.order == BY_OBJECT:
        # HOW MANY PARTS THERE ARE comes from the printer's own object list, NOT from the sample. A 2 MB window
        # of a 40 MB file sits inside ONE part of a by-object plate, so `objects_seen` is 1 there and says
        # nothing about the plate. Getting this backwards is the permissive error that costs someone the plate:
        # with a single part there is nothing already finished to keep, and "stopping keeps the finished parts"
        # would be inviting them to cancel for nothing.
        total_parts = obs.object_count if obs.object_count else plate.objects_seen
        if not total_parts or total_parts <= 1:
            return EarlyStop(
                False,
                f"No -- there is only one part on this plate and it is {pct} done, so stopping now leaves you "
                f"with an unfinished part rather than a finished one.",
                parts=total_parts, order=plate.order)
        # AND AT LEAST ONE PART HAS TO BE FINISHED. Early in a by-object plate the answer is still no: at 2% of
        # a forty-part plate nothing is done, and "stopping keeps the finished parts" invites a cancel that
        # returns nothing. On a by-object file the parts are printed in sequence, so byte progress is a fair
        # proxy for how many are complete; floored, so it under-claims rather than over-claims.
        done = int((obs.progress or 0.0) * total_parts) if obs.progress is not None else None
        if done is not None and done < 1:
            return EarlyStop(
                False,
                f"Not yet -- this file does print one part at a time ({plate.because}), but at {pct} not one "
                f"of the {total_parts} parts is finished, so stopping now would leave you with nothing. "
                f"Once the first part is done, stopping keeps it.",
                parts=total_parts, order=plate.order)
        return EarlyStop(
            True,
            f"Yes -- this file prints one part at a time ({plate.because}), so of the {total_parts} parts the "
            f"ones already done are finished and stopping keeps them. You lose the one on the bed right now, "
            f"and the ones not started yet.",
            parts=total_parts, order=plate.order)
    return EarlyStop(
        None,
        f"I cannot tell, so do not count on keeping anything: {plate.because}. Assume stopping costs you the "
        f"whole plate unless you know the file was sliced one part at a time.",
        parts=n, order=plate.order)


# ---- the answer ----------------------------------------------------------------------------------
@dataclass
class Answer:
    headline: str
    findings: list[Finding] = field(default_factory=list)
    levers: list[Lever] = field(default_factory=list)
    eta: Eta = field(default_factory=Eta)
    early_stop: EarlyStop = field(default_factory=EarlyStop)
    caveats: list[str] = field(default_factory=list)

    @property
    def confirmed(self) -> list[Finding]:
        return [f for f in self.findings if f.verdict == CONFIRMED]

    @property
    def ruled_out(self) -> list[Finding]:
        """Everything measured that is NOT the cause -- including a spent lever, because "raising this cannot
        help, and here is the measurement" is an elimination from the customer's point of view."""
        return [f for f in self.findings if f.verdict in (RULED_OUT, EXHAUSTED)]

    @property
    def exhausted(self) -> list[Finding]:
        return [f for f in self.findings if f.verdict == EXHAUSTED]

    def to_dict(self) -> dict[str, Any]:
        return {"headline": self.headline,
                "findings": [f.to_dict() for f in self.findings],
                "ruled_out": [f.cause for f in self.ruled_out],
                "confirmed": [f.cause for f in self.confirmed],
                "exhausted": [f.cause for f in self.exhausted],
                "levers": [lv.to_dict() for lv in self.levers],
                "eta": self.eta.to_dict(), "early_stop": self.early_stop.to_dict(),
                "caveats": list(self.caveats),
                "plain": render(self)}


def diagnose(obs: Observation, *, now: float) -> Answer:
    """Run the five steps in order and build the answer. Pure: no I/O, no clock of its own, nothing sent."""
    if not obs.printing:
        return Answer(headline=f"{obs.printer_name} is not printing right now, so there is nothing to tune.",
                      caveats=["Ask again while a print is running."])

    findings = [_speed_factor_step(obs), _thermal_step(obs), _dwell_step(obs),
                _feedrate_step(obs), _junction_step(obs)]
    levers = levers_for(obs, findings)
    eta = estimate_finish(obs, now=now)

    confirmed = [f for f in findings if f.verdict == CONFIRMED]
    unknown = [f for f in findings if f.verdict == UNKNOWN]
    spent = [f for f in findings if f.verdict == EXHAUSTED]
    # A headline per cause, written out. An earlier version took the first sentence of the evidence, which for
    # the thermal finding is the word "Yes." -- a headline that tells the customer nothing at all.
    headlines = {
        "junction_limited": ("The corners are what is slowing this print down, not the speed setting. "
                             "The speed factor cannot touch it."),
        "thermally_limited": ("The hot end cannot melt plastic as fast as this print is asking for it. "
                              "The head is waiting on the nozzle."),
        "dwell_limited": ("Part of this print is spent deliberately standing still -- the file itself asks "
                          "for the waits, so no printer setting will skip them."),
        "feedrate_not_scaled": ("The speed setting is not reaching the moves, so the print is running at the "
                                "file's own feedrates."),
        "speed_factor_exhausted": ("The speed factor has stopped buying anything on this print."),
    }
    if any(f.cause == "junction_limited" for f in confirmed):
        headline = headlines["junction_limited"]
    elif confirmed:
        headline = headlines.get(confirmed[0].cause) or confirmed[0].title
    elif unknown:
        headline = ("I cannot tell you yet why this print is slow, and I would rather say so than guess. "
                    f"{len(unknown)} of the five checks need more to go on.")
    elif spent:
        headline = ("Nothing I can measure is holding this print back except the levers you have already "
                    "spent -- and I measured that they are spent, rather than assuming it.")
    else:
        headline = "Nothing I can measure is holding this print back -- it is going as fast as this file allows."

    caveats: list[str] = []
    if obs.sample is None:
        caveats.append("I could not read the running file, so I cannot say which settings your slicer is "
                       "re-asserting. Without that, any setting change I offered might be overwritten a "
                       "fraction of a second later.")
    elif not obs.sample.is_ahead_of_head:
        caveats.append("I read the start of the file rather than the part still to print. A command in the "
                       "start-up block has already run and cannot overwrite a change made now, so treat the "
                       "ownership verdicts below as indicative only.")
    if obs.sample is not None and obs.sample.is_ahead_of_head and not obs.sample.covers_to_end:
        caveats.append(f"I read the next {obs.sample.scanned_label} of the file, not all of it. A setting your "
                       f"slicer only starts re-asserting later in the print would not show up here, so treat "
                       f"\"you can change this\" as good for that stretch rather than for the whole job.")
    sawtooth = [k for k, o in (obs.sample.ownership.items() if obs.sample else [])
                if o.is_sawtooth and o.verdict == SLICER_OWNED]
    for k in sawtooth:
        o = obs.sample.ownership[k]       # type: ignore[union-attr]
        lo, hi = o.value_range or (0, 0)
        caveats.append(f"Whatever the printer reports as {k.replace('_', ' ')} right now is a snapshot, not a "
                       f"setting: the file changes it between {lo:g} and {hi:g} about every "
                       f"{o.median_gap_bytes:,} bytes. I have not quoted it as a level.")
    return Answer(headline=headline, findings=findings, levers=levers, eta=eta,
                  early_stop=early_stop_for(obs), caveats=caveats)


# ---- plain English -------------------------------------------------------------------------------
def _mins(seconds: float) -> str:
    m = seconds / 60.0
    return f"{m:.0f} minutes" if m >= 1.5 else f"{seconds:.0f} seconds"


def _clock(epoch: float | None) -> str:
    if not epoch:
        return "unknown"
    at = datetime.fromtimestamp(epoch, timezone.utc)
    return finish_words(at) or at.astimezone().strftime("%H:%M")


def render(a: Answer) -> str:
    """The answer as plain text for a phone. The ruled-out section is NOT optional: four of the five candidates
    were wrong on the print this was built from, and showing the eliminations is what makes the conclusion worth
    trusting."""
    lines = [a.headline, ""]
    if a.eta.finish_epoch:
        lines.append(f"Finish: about {_clock(a.eta.finish_epoch)} -- from "
                     f"{a.eta.source_plain or a.eta.basis}. Watched {_mins(a.eta.watched_s)}.")
        tp = a.eta.throughput
        if tp.get("file_pct_per_hour"):
            lines.append(f"  Working through the file at {tp['file_pct_per_hour']:.2f}% an hour"
                         + (f" at {int((tp.get('speed_factor') or 1) * 100)}% speed." if tp.get("speed_factor")
                            else "."))
    else:
        lines.append("Finish: I will not give you a time yet.")
    for c in a.eta.caveats:
        lines.append(f"  - {c}")
    lines.append("")

    ruled = [f for f in a.findings if f.verdict == RULED_OUT]
    if ruled:
        lines.append("WHAT I RULED OUT, AND HOW")
        for f in ruled:
            lines.append(f"  {f.step}. {f.title} {f.evidence}")
        lines.append("")
    if a.exhausted:
        lines.append("WHAT YOU HAVE ALREADY SPENT")
        for f in a.exhausted:
            lines.append(f"  {f.step}. {f.evidence}")
        lines.append("")
    unknown = [f for f in a.findings if f.verdict == UNKNOWN]
    if unknown:
        lines.append("WHAT I COULD NOT CHECK")
        for f in unknown:
            lines.append(f"  {f.step}. {f.title} {f.evidence}")
        lines.append("")
    if a.confirmed:
        lines.append("WHAT IS ACTUALLY HOLDING IT UP")
        for f in a.confirmed:
            lines.append(f"  {f.step}. {f.evidence}")
        lines.append("")

    if a.early_stop.plain:
        lines.append("IF YOU STOP IT NOW")
        lines.append(f"  {a.early_stop.plain}")
        lines.append("")

    offerable = [lv for lv in a.levers if lv.offer]
    if offerable:
        lines.append("WHAT YOU CAN CHANGE RIGHT NOW")
        for lv in offerable:
            val = f" to {lv.suggested:g}" if lv.suggested is not None else ""
            lines.append(f"  - {lv.title}{val}. Cost: {lv.cost_plain}")
    held = [lv for lv in a.levers if not lv.offer]
    if held:
        lines.append("")
        lines.append("WHAT I WILL NOT OFFER, AND WHY")
        for lv in held:
            lines.append(f"  - {lv.title}. {lv.why_not}")
    if a.caveats:
        lines.append("")
        lines.append("WORTH KNOWING")
        for c in a.caveats:
            lines.append(f"  - {c}")
    return "\n".join(lines).strip()
