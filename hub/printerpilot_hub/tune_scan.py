"""What the RUNNING FILE says about the settings we might want to change, and about the shape of its moves.

WHY THIS EXISTS AT ALL. The hub can ask a Klipper printer for `toolhead.max_accel` and get a number back. That
number is very nearly useless mid-print, and acting on it is the single most likely way to get the tuning
advisor wrong. A sliced file re-asserts acceleration several times a SECOND -- measured on the file the SV08 Max
was printing, a 2 MB sample held **1,141 `SET_VELOCITY_LIMIT` commands, a median 1,230 bytes apart**, setting a
different acceleration per feature (20000 sparse infill, 8000 inner wall, 6000 outer wall, 3000 bridge) and
**zero `M204`**. So:

* Reading `max_accel` and seeing 3000 does not mean the machine is set to 3000. It means the head was inside a
  bridge when the query landed. **That value is a sample of a sawtooth and must never be reported as a level.**
* A mid-print acceleration change CANNOT PERSIST on such a file. Anything sent is overwritten within about
  1,230 bytes. The honest answer is "your slicer owns this one; change it and re-slice", not a change that
  appears to work and does nothing.
* `SQUARE_CORNER_VELOCITY` appears NOWHERE in that file, so a change to it DOES persist for the rest of the
  print. That is the whole difference between a lever that works and one that does not.

**Nothing short of reading the file tells you which is which**, which is why this module reads the file and
there is no hardcoded table of "settings the slicer owns". A different slicer, profile or firmware will differ.

THREE DESIGN DECISIONS THAT ARE EASY TO GET WRONG, each of which was a bug in an earlier draft:

1. **Ownership is per PARAMETER, not per COMMAND.** `SET_VELOCITY_LIMIT` is one command that can write four
   unrelated settings. Counting the command name would have found 1,141 hits and concluded that
   `SQUARE_CORNER_VELOCITY` is re-asserted 1,141 times -- refusing the ONE lever that actually works. So a
   writer is a (command, parameter) pair and only an occurrence carrying that parameter counts.

2. **Only the part of the file AHEAD of the head can overwrite anything.** A `SET_VELOCITY_LIMIT` in the
   start-up macro has already run; it cannot undo a change made now. Scanning from byte zero finds the start
   macro and wrongly calls a live setting slicer-owned. Callers pass the sample from the CURRENT file position
   forward, and `scan_settings` reports `from_byte` so a caller cannot forget which it gave.

3. **A deprecated spelling still writes the setting, and whether it does is a property of the FIRMWARE.**
   Every `SET_VELOCITY_LIMIT` in that file carries `ACCEL_TO_DECEL` at exactly half its `ACCEL`. In Klipper
   versions that accept it, `ACCEL_TO_DECEL` writes `minimum_cruise_ratio` as `1 - accel_to_decel/accel`, which
   for this file is a constant 0.5 -- and the printer reported `minimum_cruise_ratio: 0.5`. In current Klipper
   master `cmd_SET_VELOCITY_LIMIT` does not read `ACCEL_TO_DECEL` at all, and the SV08 runs a vendor fork whose
   version the hub does not know. **So this module does not decide.** It reports the alias hits and what they
   PREDICT, and `corroborate_alias` compares that prediction with the value the printer actually reports. A
   prediction that matches means the alias is live on this firmware; one that does not means the firmware
   ignores it; an inconsistent prediction means we cannot tell. Only the first two are safe to act on.

WHAT IT DELIBERATELY DOES NOT DO. It does not decide what any of this means, does not rank causes and does not
offer anything. `tune.py` does that. This module reports numbers and admissions of ignorance.
"""

from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from typing import Any

from .object_names import is_tower

# How much of the file to read from the head's position. 2 MB is ~30 s of printing on the file this was measured
# on, which is far more than the ~1,230-byte re-assertion gap needs, and is a single Range request rather than a
# 40 MB download over the same HTTP service that answers the printer's own status queries.
SAMPLE_BYTES = 2_000_000


@dataclass(frozen=True)
class Writer:
    """One way a G-code file can write one machine setting.

    `param` None means the command itself carries the value (`M220 S300`); otherwise only an occurrence of
    `command` that carries `param=` counts, which is what makes ownership per-parameter (decision 1 above).

    `alias_for_ratio` marks the deprecated `ACCEL_TO_DECEL` spelling, whose effect depends on the firmware and
    so is never assumed -- see decision 3 and `corroborate_alias`.
    """

    command: str
    param: str | None = None
    alias_for_ratio: bool = False

    @property
    def label(self) -> str:
        base = self.command if self.param is None else f"{self.command} {self.param}="
        return f"{base} (deprecated spelling)" if self.alias_for_ratio else base


# Which G-code writes which machine setting. This is a map of the G-CODE LANGUAGE -- it is not a list of what
# any particular slicer does, which is measured per file, per printer, per job. Keys are Klipper
# `toolhead`/`gcode_move` object fields so a caller can line an entry up with the value the printer reports.
WRITERS: dict[str, tuple[Writer, ...]] = {
    "max_accel": (Writer("SET_VELOCITY_LIMIT", "ACCEL"), Writer("M204")),
    "square_corner_velocity": (Writer("SET_VELOCITY_LIMIT", "SQUARE_CORNER_VELOCITY"),),
    "minimum_cruise_ratio": (Writer("SET_VELOCITY_LIMIT", "MINIMUM_CRUISE_RATIO"),
                             Writer("SET_VELOCITY_LIMIT", "ACCEL_TO_DECEL", alias_for_ratio=True)),
    "max_velocity": (Writer("SET_VELOCITY_LIMIT", "VELOCITY"),),
    "speed_factor": (Writer("M220"),),
    "extrude_factor": (Writer("M221"),),
    "nozzle_target": (Writer("M104"), Writer("M109")),
}

# Verdicts for `SettingOwnership.verdict`. Only LIVE may be offered as a mid-print change.
LIVE = "live"                      # the file ahead never writes it, so a change persists to the end of the print
SLICER_OWNED = "slicer_owned"      # the file re-asserts it; anything sent is overwritten
ALIAS_UNCERTAIN = "alias_uncertain"  # only a deprecated spelling writes it and we cannot tell if it takes effect

_WORD = re.compile(r"[A-Z][A-Z0-9_]*", re.ASCII)
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass
class SettingOwnership:
    """Whether the rest of the running file writes one setting, and what it writes."""

    setting: str
    hits: int = 0
    # Byte offsets within the sample at which a write was seen. Kept so the gap is a MEASUREMENT and a caller
    # can say "a median 1,230 bytes apart" rather than "often".
    offsets: list[int] = field(default_factory=list)
    # Value written -> how many times. More than one entry is what makes the reported live value a sawtooth
    # sample rather than a level.
    values: dict[float, int] = field(default_factory=dict)
    via: list[str] = field(default_factory=list)          # Writer.label for each writer actually seen
    alias_only: bool = False                              # every hit came from a deprecated spelling
    # What the alias hits predict the setting should be, if they all agree. None when they disagree or there
    # were none. Compared against the printer's reported value by `corroborate_alias`.
    alias_predicts: float | None = None
    # Writes whose VALUE could not be read, e.g. `M204 P3000 T5000` (the Marlin spelling, no `S`). Counted in
    # `hits` because the write is what decides ownership; excluded from `values` because we do not know it.
    unreadable_values: int = 0

    @property
    def median_gap_bytes(self) -> int | None:
        if len(self.offsets) < 2:
            return None
        gaps = [b - a for a, b in zip(self.offsets, self.offsets[1:])]
        return int(statistics.median(gaps))

    @property
    def verdict(self) -> str:
        if self.hits == 0:
            return LIVE
        return ALIAS_UNCERTAIN if self.alias_only else SLICER_OWNED

    @property
    def is_sawtooth(self) -> bool:
        """True when the file writes more than one distinct value, which is exactly when the printer's reported
        value is a sample of a waveform and must not be printed as a setting."""
        return len(self.values) > 1

    @property
    def value_range(self) -> tuple[float, float] | None:
        return (min(self.values), max(self.values)) if self.values else None

    def to_dict(self) -> dict[str, Any]:
        lo_hi = self.value_range
        return {"setting": self.setting, "verdict": self.verdict, "writes_ahead": self.hits,
                "median_gap_bytes": self.median_gap_bytes, "via": list(self.via),
                "is_sample_of_sawtooth": self.is_sawtooth,
                "values_written": sorted(self.values), "value_range": list(lo_hi) if lo_hi else None,
                "alias_only": self.alias_only, "alias_predicts": self.alias_predicts,
                "writes_with_unreadable_value": self.unreadable_values}


@dataclass
class MoveShape:
    """The geometry of the moves ahead, which is what decides whether the head can ever reach the machine's
    speed ceiling. A plate of many small parts is bound by its CORNERS, not by its commanded feedrate, and this
    is the measurement that shows it: on the 40-part SV08 Max plate 98.4% of extruding moves were shorter than
    the 24.5 mm the head needs to accelerate to 700 mm/s and back, with a median of 3.15 mm."""

    moves: int = 0
    extruding_moves: int = 0
    lengths_mm: list[float] = field(default_factory=list)   # extruding moves only
    dwell_commands: int = 0                                 # `G4`, a wait baked into the file
    truncated: bool = False                                 # the sample stops before the end of the file
    # False when the file did something that makes a position tracker lie, so a caller reports the move
    # geometry as unknown rather than wrong. A mid-file sample starts mid-air by construction, so the FIRST
    # move after the sample boundary is skipped rather than measured against a position we never saw.
    trustworthy: bool = True
    untrustworthy_because: str = ""

    @property
    def median_length_mm(self) -> float | None:
        return round(statistics.median(self.lengths_mm), 3) if self.lengths_mm else None

    def fraction_shorter_than(self, mm: float) -> float | None:
        if not self.lengths_mm:
            return None
        return sum(1 for d in self.lengths_mm if d < mm) / len(self.lengths_mm)

    def to_dict(self) -> dict[str, Any]:
        return {"moves": self.moves, "extruding_moves": self.extruding_moves,
                "median_extruding_move_mm": self.median_length_mm,
                "dwell_commands": self.dwell_commands, "truncated": self.truncated,
                "trustworthy": self.trustworthy, "untrustworthy_because": self.untrustworthy_because}


@dataclass
class PlateOrder:
    """Whether the plate is printed a LAYER at a time across every part, or a PART at a time.

    WHY THIS IS WORTH READING THE FILE FOR. "Can I stop at 72% and keep the parts that are finished?" is the
    first thing anyone reaches for against a deadline, and on a by-layer plate the answer is **no, you get
    nothing** -- every layer visits every part, so all of them are three-quarters tall and none is a part.
    Sliced by object the answer reverses completely and stopping keeps everything already finished.

    **Being wrong in the permissive direction destroys the plate**, so `unknown` must never be reported as
    "yes you can". The signal is `EXCLUDE_OBJECT_START NAME=` markers counted between `;LAYER_CHANGE` markers:
    more than one distinct object inside a single layer IS by-layer printing, measured rather than assumed.
    """

    order: str = "unknown"              # BY_LAYER | BY_OBJECT | UNKNOWN_ORDER
    objects_seen: int = 0
    layer_changes: int = 0
    max_objects_in_one_layer: int = 0
    because: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"order": self.order, "objects_seen": self.objects_seen, "layer_changes": self.layer_changes,
                "max_objects_in_one_layer": self.max_objects_in_one_layer, "because": self.because}


BY_LAYER = "by_layer"
BY_OBJECT = "by_object"
UNKNOWN_ORDER = "unknown"


@dataclass
class FileSample:
    """One sample of the running file, and where in the file it came from. `from_byte` is carried so a caller
    cannot forget whether it handed over the start of the file (which has already run and proves nothing about
    what can be overwritten) or the part ahead of the head (which is the only part that can)."""

    from_byte: int
    bytes_read: int
    file_size: int | None = None
    ownership: dict[str, SettingOwnership] = field(default_factory=dict)
    shape: MoveShape = field(default_factory=MoveShape)
    plate: PlateOrder = field(default_factory=PlateOrder)

    @property
    def is_ahead_of_head(self) -> bool:
        return self.from_byte > 0

    @property
    def covers_to_end(self) -> bool:
        """True when the sample runs to the end of the file, so "never set again" is a claim about the whole
        remainder. A 2 MB sample of a 40 MB job does NOT, and a verdict drawn from it may only ever say "not in
        the next 2 MB" -- a slicer that re-asserts a setting from layer 90 onward would not appear in it."""
        return self.file_size is not None and (self.from_byte + self.bytes_read) >= self.file_size

    @property
    def scanned_label(self) -> str:
        mb = self.bytes_read / 1_000_000
        return f"{mb:.1f} MB" if mb >= 0.1 else f"{self.bytes_read:,} bytes"

    def to_dict(self) -> dict[str, Any]:
        return {"from_byte": self.from_byte, "bytes_read": self.bytes_read, "file_size": self.file_size,
                "covers_to_end": self.covers_to_end,
                "ownership": {k: v.to_dict() for k, v in sorted(self.ownership.items())},
                "shape": self.shape.to_dict(), "plate": self.plate.to_dict()}


def _params(rest: str) -> dict[str, str]:
    """Parameters of a macro call, as `{NAME: raw value}`. Klipper macro arguments are `NAME=VALUE`."""
    out: dict[str, str] = {}
    for tok in rest.split():
        if "=" in tok:
            k, _, v = tok.partition("=")
            out[k.strip().upper()] = v.strip()
    return out


def _float(raw: str | None) -> float | None:
    if raw is None:
        return None
    m = _NUM.search(raw)
    if m is None:
        return None
    try:
        v = float(m.group(0))
    except ValueError:
        return None
    return v if v == v and abs(v) != float("inf") else None


def _strip_comment(line: str) -> str:
    return line.split(";", 1)[0].strip()


def _plate_order(objects_all: set[str], layer_changes: int, max_in_layer: int) -> PlateOrder:
    """Settle by-layer versus by-object from the markers counted in one pass.

    The decisive observation is MORE THAN ONE distinct object inside a single layer. Two weaker fallbacks,
    both of which can only move the verdict towards `by_layer` or `unknown` and never towards the permissive
    `by_object`:

    * More distinct objects than there were layer segments means at least one segment held several, even when
      no segment in the sample was complete -- which is the usual case for a 2 MB window of a 40 MB file.
    * One object and no evidence of a second is NOT by-object printing on its own; a sample taken from the
      middle of one part looks identical. It needs at least one layer change to show the part did not change
      with the layer.
    """
    n = len(objects_all)
    segments = layer_changes + 1
    if n == 0:
        return PlateOrder(UNKNOWN_ORDER, 0, layer_changes, 0,
                          "the file carries no object markers, so I cannot tell how it is ordered")
    if max_in_layer > 1:
        return PlateOrder(BY_LAYER, n, layer_changes, max_in_layer,
                          f"one layer of this file visits {max_in_layer} different parts")
    if n > segments:
        return PlateOrder(BY_LAYER, n, layer_changes, max_in_layer,
                          f"the {_plural(layer_changes, 'layer')} I read touch {n} different parts, so a layer "
                          f"covers more than one of them")
    if n == 1 and layer_changes >= 1:
        return PlateOrder(BY_OBJECT, n, layer_changes, max_in_layer,
                          "the layers I read all stay on the same part, so this file prints one part at a time")
    return PlateOrder(UNKNOWN_ORDER, n, layer_changes, max_in_layer,
                      "I did not read enough of the file to tell whether a layer covers one part or all of them")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def scan_settings(text: str, *, from_byte: int = 0, file_size: int | None = None,
                  writers: dict[str, tuple[Writer, ...]] | None = None) -> FileSample:
    """Read one sample of a sliced file and report, per setting, whether the file ahead writes it.

    `text` is the sample; `from_byte` is where it started in the file. Never raises on bad content: a sample of
    binary rubbish yields a FileSample that found nothing, and every check built on it is then reported as
    skipped rather than guessed. Costs one pass.
    """
    writers = writers or WRITERS
    sample = FileSample(from_byte=from_byte, bytes_read=len(text.encode("utf-8", "replace")),
                        file_size=file_size)
    for name in writers:
        sample.ownership[name] = SettingOwnership(setting=name)

    # Position tracking for move lengths. A mid-file sample begins mid-air, so X/Y stay None until the file
    # names them and the first move is measured only once both are known -- it is skipped, not invented.
    x: float | None = None
    y: float | None = None
    absolute = True
    shape = sample.shape
    offset = 0
    # Plate order: distinct `EXCLUDE_OBJECT_START NAME=` per `;LAYER_CHANGE` segment. See PlateOrder.
    objects_all: set[str] = set()
    objects_this_layer: set[str] = set()
    layer_changes = 0
    max_in_layer = 0

    def distrust(why: str) -> None:
        if shape.trustworthy:
            shape.trustworthy = False
            shape.untrustworthy_because = why

    for raw in text.splitlines(keepends=True):
        here = offset
        offset += len(raw.encode("utf-8", "replace"))
        if raw.lstrip().startswith(";LAYER_CHANGE"):
            layer_changes += 1
            max_in_layer = max(max_in_layer, len(objects_this_layer))
            objects_this_layer = set()
        line = _strip_comment(raw)
        if not line:
            continue
        if line.startswith("EXCLUDE_OBJECT_START"):
            name = _params(line.partition(" ")[2]).get("NAME")
            if name and not is_tower(name):
                objects_all.add(name)
                objects_this_layer.add(name)
        head, _, rest = line.partition(" ")
        cmd = head.upper()

        if cmd in ("G1", "G0", "G2", "G3"):
            shape.moves += 1
            mx = re.search(r"X(-?[\d.]+)", line)
            my = re.search(r"Y(-?[\d.]+)", line)
            me = re.search(r"E(-?[\d.]+)", line)
            if not (mx or my):
                continue
            gx = _float(mx.group(1)) if mx else None
            gy = _float(my.group(1)) if my else None
            if absolute:
                nx = gx if gx is not None else x
                ny = gy if gy is not None else y
            else:
                # Relative: a move with no X simply does not move in X, so the offset is zero, not unknown.
                nx = None if x is None else x + (gx or 0.0)
                ny = None if y is None else y + (gy or 0.0)
            extruding = me is not None and (_float(me.group(1)) or 0.0) > 0
            if extruding:
                shape.extruding_moves += 1
                if None not in (x, y, nx, ny):
                    d = ((nx - x) ** 2 + (ny - y) ** 2) ** 0.5    # type: ignore[operator]
                    if d > 0:
                        shape.lengths_mm.append(d)
            x, y = nx, ny
            continue

        if cmd == "G4":
            shape.dwell_commands += 1
            continue
        if cmd == "G90":
            absolute = True
            continue
        if cmd == "G91":
            absolute = False
            continue
        if cmd == "G92":
            # ONLY when it names X or Y. `G92 E0` is an extruder-position reset that every slicer emits
            # constantly -- all five in the measured 2 MB sample were `G92 E0` -- and it says nothing about
            # where the head is. An earlier draft distrusted on any G92, which marked the move geometry of
            # every ordinary file unknown and silently disabled the junction diagnosis entirely.
            if re.search(r"\b[XY]-?[\d.]", line):
                distrust("the file resets the X or Y origin (G92) inside the sample")
                x = y = None
            continue
        if cmd == "G28":
            distrust("the file homes (G28) inside the sample, so the head's position is unknown from here")
            x = y = None
            continue

        # ---- setting writes -------------------------------------------------------------------
        params = _params(rest) if "=" in rest else {}
        for name, ws in writers.items():
            own = sample.ownership[name]
            for w in ws:
                if w.command != cmd:
                    continue
                if w.param is None:
                    # The command carries its own value: `M220 S300`, `M104 S230`.
                    #
                    # A command with NO readable `S` still COUNTS AS A WRITE. `M204 P3000 T5000` is the
                    # Marlin-flavour spelling some slicers emit and Klipper accepts, and it carries no `S` at
                    # all -- an earlier version skipped it, so a file using that form read as never setting
                    # acceleration and the setting was classified live and offered. The value is unknown, so
                    # none is recorded; the HIT is what decides ownership.
                    m = re.search(r"\bS(-?[\d.]+)", line)
                    val = _float(m.group(1)) if m else None
                elif w.param in params:
                    # The parameter IS present, so the file writes this setting -- whether or not its value
                    # parses. An unrendered macro placeholder or a bare `ACCEL=` used to `continue` here, which
                    # failed towards "live" and so towards OFFERING a change that the file would overwrite.
                    # That is the opposite of the rule applied to `M204` with no `S` two branches up.
                    val = _float(params[w.param])
                else:
                    continue
                own.hits += 1
                own.offsets.append(from_byte + here)
                if w.alias_for_ratio:
                    # `ACCEL_TO_DECEL` does not state the ratio; it implies it, against the ACCEL in the same
                    # command. Record what it predicts, not the raw number, so the prediction can be checked.
                    accel = _float(params.get("ACCEL"))
                    implied = (1.0 - (val / accel)) if (val is not None and accel) else None
                    if implied is not None:
                        own.values[round(implied, 6)] = own.values.get(round(implied, 6), 0) + 1
                elif val is not None:
                    own.values[val] = own.values.get(val, 0) + 1
                else:
                    # A write whose value could not be read (`M204 P3000` has no `S`). It counts as a write --
                    # the setting is not ours to change -- but it contributes no value, so a caller asking
                    # "what does the file set this to" correctly gets nothing rather than a guess.
                    own.unreadable_values += 1
                if w.label not in own.via:
                    own.via.append(w.label)

    max_in_layer = max(max_in_layer, len(objects_this_layer))
    sample.plate = _plate_order(objects_all, layer_changes, max_in_layer)
    shape.truncated = not sample.covers_to_end

    for own in sample.ownership.values():
        ws = writers[own.setting]
        direct = [w.label for w in ws if not w.alias_for_ratio]
        own.alias_only = own.hits > 0 and not any(v in direct for v in own.via)
        if own.alias_only and len(own.values) == 1:
            own.alias_predicts = next(iter(own.values))
    return sample


@dataclass
class AliasVerdict:
    """Whether a deprecated-spelling write actually takes effect on THIS printer's firmware."""

    takes_effect: bool | None      # None = cannot tell
    predicted: float | None
    observed: float | None
    because: str


def corroborate_alias(own: SettingOwnership, observed: float | None, *, tolerance: float = 0.02) -> AliasVerdict:
    """Decide whether the file's deprecated-spelling writes are reaching the machine, by checking what they
    predict against what the printer reports.

    This exists because the hub does not know the printer's Klipper version and must not guess. Current Klipper
    master does not read `ACCEL_TO_DECEL` at all; older versions wrote `minimum_cruise_ratio` from it. The
    difference decides whether `minimum_cruise_ratio` is a lever or a read-only.

    **The unresolved case is treated as owned by the slicer, not as live**, because the cost of the two mistakes
    is not symmetric: calling a live setting read-only loses a lever and tells the customer the truth about why,
    while calling a read-only setting live offers a change that silently does nothing -- the exact failure this
    whole module exists to prevent.
    """
    if own.hits == 0:
        return AliasVerdict(None, None, observed, "the file ahead never writes it")
    if own.alias_predicts is None:
        return AliasVerdict(None, None, observed,
                            f"the file's {own.via[0] if own.via else 'writes'} imply "
                            f"{len(own.values)} different values, so they predict nothing checkable")
    if observed is None:
        return AliasVerdict(None, own.alias_predicts, None, "the printer does not report this setting")
    if abs(own.alias_predicts - observed) <= tolerance:
        return AliasVerdict(True, own.alias_predicts, observed,
                            f"the file implies {own.alias_predicts:g} and the printer reports {observed:g}, "
                            f"so this firmware does act on the deprecated spelling")
    return AliasVerdict(False, own.alias_predicts, observed,
                        f"the file implies {own.alias_predicts:g} but the printer reports {observed:g}, "
                        f"so this firmware ignores the deprecated spelling")


def resolve_verdict(own: SettingOwnership, observed: float | None,
                    sample: FileSample | None = None) -> tuple[str, str]:
    """`(verdict, one plain sentence saying how it was decided)` -- the single place a caller should ask whether
    a setting can be changed mid-print, because it folds the alias corroboration into the verdict.

    `sample` scopes the CLAIM to what was actually read. Without it a LIVE verdict used to say "never set again
    in the part of the file still to print", which a 2 MB sample of a 40 MB job cannot support."""
    if own.verdict == LIVE:
        if sample is None or sample.covers_to_end:
            return LIVE, (f"the {own.setting.replace('_', ' ')} is never set again before the print ends")
        return LIVE, (f"the {own.setting.replace('_', ' ')} is not set anywhere in the next "
                      f"{sample.scanned_label} of the file")
    if own.verdict == SLICER_OWNED:
        gap = own.median_gap_bytes
        where = f", a median {gap:,} bytes apart" if gap else ""
        scope = "before the print ends" if (sample is None or sample.covers_to_end) \
            else f"in the next {sample.scanned_label} alone"
        return SLICER_OWNED, (f"the file sets it {own.hits:,} more times {scope}{where} "
                              f"({', '.join(own.via)})")
    alias = corroborate_alias(own, observed)
    if alias.takes_effect is False:
        return LIVE, f"only a deprecated spelling writes it and {alias.because}"
    return SLICER_OWNED, (f"the file writes it {own.hits:,} more times, and {alias.because}"
                          if alias.takes_effect else
                          f"only a deprecated spelling writes it ({own.hits:,} times) and {alias.because}, "
                          f"so PrinterPilot will not offer a change it cannot promise")


def accel_distance_mm(from_mm_s: float, to_mm_s: float, accel_mm_s2: float) -> float | None:
    """How far the head travels accelerating from one speed to another. Used to turn "the moves are short" into
    "the moves are too short to ever reach the machine's ceiling", which is the difference between an
    observation and a diagnosis."""
    if accel_mm_s2 <= 0 or to_mm_s <= from_mm_s:
        return None
    return (to_mm_s ** 2 - from_mm_s ** 2) / (2.0 * accel_mm_s2)
