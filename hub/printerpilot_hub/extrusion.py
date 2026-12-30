"""How much plastic SHOULD have come out by now, corrected for objects the customer skipped.

watching an SV08 Max pause itself every seventeen minutes with "Nozzle clog detected" while extruding
98% of what the file asked for:

    "the algorythm needs changing to adjust for skipped objects."

He is right, and the error is in the direction that matters. Comparing `filament_used`
against `filament_total x progress` is the cheapest honest check that plastic is still
coming out -- but **an excluded object keeps advancing the file position while extruding
nothing**, so the shortfall grows as the print goes on and looks exactly like
under-extrusion. Measured on his print: seven of seventy-five objects skipped, and the
ratio fell steadily from 98.1% to 97.5% over an hour for that reason alone. A fixed
tolerance measured from the start of the print would have tripped near the END of a
healthy print and left it paused overnight at 95% done.

**The expectation is corrected. The tolerance is NOT widened.** `docs/SPEC-WATCHING-A-PRINT.md`
is explicit about that, and it is the whole design: a tolerance loosened to accommodate an
explainable drift stops catching the thing it exists for.

## Where the numbers come from

Nothing here is estimated from geometry. The sliced file already says, exactly:

* `EXCLUDE_OBJECT_DEFINE NAME=<name> ...` -- one per object, so the roster is known.
* `EXCLUDE_OBJECT_START NAME=<name>` / `EXCLUDE_OBJECT_END` around every object's moves on
  every layer.
* `G1 ... E<n>` -- the extrusion itself, absolute by default (`M82`) or relative after `M83`, and summed
  **net**: a retraction subtracts, because the un-retract that follows pushes the same plastic out
  again. Counting only positives double-counts every pair, and on the real file that was 64,082
  mm across 80,105 retractions -- it reported a healthy print at 80% of expectation. Net also matches
  `print_stats.filament_used`, which is the figure it is compared against, exactly: 257,648 mm from
  both.

Verified against the real file on the user's printer, `75x_Owl_Nightlight_fast_SV08Max.gcode`: 75
DEFINEs and a START/END pair per object per layer. So per-object extrusion is a parse, not a guess, and
`plan()` does that parse once per file.

## Why exclusion needs a LAYER, not just a name

An object excluded at layer 150 extruded normally for 150 layers. Subtracting its whole
share would under-state the expectation as badly as ignoring it over-states it, and in the
opposite direction -- which would mask a real restriction. So an exclusion is recorded as
(name, the layer it was excluded at) and only the extrusion ABOVE that layer is removed.

## An UNKNOWN exclusion layer is "I cannot tell", not a guess in either direction

The first version of this module treated `None` as "excluded from the start" and called that the
pessimistic, safe choice. **Measured against the user's live print, that was wrong and dangerous**: at
layer 175 of 188, with eight objects skipped late (around layer 150, after they had almost finished
printing), subtracting their WHOLE extrusion gave a corrected ratio of **112.2%** against a true 100.2%.
A twelve-point cushion is not caution -- it is exactly enough to swallow a real restriction and say
nothing, which is the one failure `docs/SPEC-WATCHING-A-PRINT.md` calls the way this feature dies.

There is no safe guess. Subtract nothing and a healthy print looks starved; subtract
everything and a starved print looks healthy. So an exclusion whose layer is unknown makes
the whole comparison **unanswerable**: `ratio` returns `None` and `expected_mm` refuses.

That is a requirement on the CALLER, and an easy one: poll `exclude_object.excluded_objects`
and stamp `print_stats.info.current_layer` the first time a name appears. The watcher is
already polling. What it must not do is start mid-print and invent the layers it missed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_DEFINE = re.compile(r"^EXCLUDE_OBJECT_DEFINE\s+NAME=(\S+)", re.I)
_START = re.compile(r"^EXCLUDE_OBJECT_START\s+NAME=(\S+)", re.I)
_END = re.compile(r"^EXCLUDE_OBJECT_END", re.I)
_LAYER = re.compile(r"^;\s*(?:LAYER|layer)[:= ]\s*(\d+)")
_LAYER_CHANGE = re.compile(r"^;\s*(?:CHANGE_LAYER|LAYER_CHANGE)\s*$", re.I)
_E = re.compile(r"[Ee](-?\d*\.?\d+)")


def _code(line: str) -> str:
    """The line with any trailing `;` comment removed. A comment reading `; e0.4 nozzle`
    would otherwise be parsed as an extrusion."""
    i = line.find(";")
    return line if i < 0 else line[:i]
# G2/G3 are arc moves and carry E exactly as G1 does. Leaving them out makes the
# expectation come out LOW, which hides starvation -- the dangerous direction. They are rare
# (Klipper needs `gcode_arcs` loaded and the slicer must emit them), which is precisely why
# a missing case here would go unnoticed for a long time.
_MOVE = re.compile(r"^G[0-3](?=[\s;]|$)")


@dataclass
class Plan:
    """What the file says, per object and per layer. Pure data, no printer involved."""

    total_mm: float = 0.0
    #: object name (lower-cased, as Klipper reports it) -> {layer -> extrusion mm}
    by_object: dict[str, dict[int, float]] = field(default_factory=dict)
    #: extrusion not inside any object: skirt, brim, purge, wipe towers
    unattributed_mm: float = 0.0
    layers: int = 0
    objects: list[str] = field(default_factory=list)

    def object_total(self, name: str) -> float:
        """That object's NET extrusion. A layer entry can be negative when a retraction
        lands inside the object and its un-retract lands outside -- rare, small, and left
        signed rather than clamped, because clamping is what caused the 24% over-count."""
        return sum((self.by_object.get(name.lower()) or {}).values())

    def object_above(self, name: str, layer: int | None) -> float:
        """That object's extrusion strictly ABOVE `layer`; everything if `layer is None`."""
        per = self.by_object.get(name.lower()) or {}
        if layer is None:
            return sum(per.values())
        return sum(mm for n, mm in per.items() if n > layer)


def plan(lines: object) -> Plan:
    """Parse a sliced file into a `Plan`. `lines` is any iterable of text lines.

    Streaming on purpose: these files are hundreds of megabytes and the hub must not hold
    one in memory to answer a question about a few hundred millimetres of filament.
    """
    p = Plan()
    current: str | None = None
    layer = 0
    absolute = True                 # M82 is the default; Orca and PrusaSlicer both emit M83
    last_e = 0.0
    seen_layer_marker = False

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line[0] == ";":
            m = _LAYER.match(line)
            if m:
                layer = int(m.group(1))
                seen_layer_marker = True
            elif _LAYER_CHANGE.match(line) and seen_layer_marker is False:
                layer += 1          # a slicer that numbers nothing still changes layers
            continue
        if line[0] == "M":
            if line.startswith("M82"):
                absolute = True
                continue
            if line.startswith("M83"):
                absolute = False
                continue
            if line.startswith("M73"):
                continue
        if line[0] == "G":
            if line.startswith("G92"):
                m = _E.search(_code(line))
                if m:
                    last_e = float(m.group(1))      # the datum moved; no plastic came out
                continue
            if _MOVE.match(line):
                m = _E.search(_code(line))
                if not m:
                    continue
                e = float(m.group(1))
                if absolute:
                    delta, last_e = e - last_e, e
                else:
                    delta = e
                if delta == 0:
                    continue
                # A RETRACTION SUBTRACTS. It is not "not extrusion" -- it pulls filament
                # back, and the un-retract that follows pushes the SAME plastic out again.
                # Counting only positives therefore double-counts every retraction pair.
                #
                # Measured on the real file, 75x_Owl_Nightlight_fast_SV08Max.gcode: positive E only 321,729 mm
                #   (+24.87% -- nonsense) net 257,648 mm the slicer's own 257,648 mm (exact, to the millimetre)
                # The gap was 64,082 mm across 80,105 retractions. The first version of
                # this parser skipped negatives and reported the print at 80% of
                # expectation when it was on target -- the very false alarm this module
                # exists to prevent, written into the thing preventing it.
                #
                # Net is also the only COMPARABLE figure: `print_stats.filament_used`,
                # the number this is measured against, is itself net.
                p.total_mm += delta
                if current is None:
                    p.unattributed_mm += delta
                else:
                    p.by_object.setdefault(current, {})
                    p.by_object[current][layer] = p.by_object[current].get(layer, 0.0) + delta
            continue
        m = _DEFINE.match(line)
        if m:
            name = m.group(1).lower()
            if name not in p.objects:
                p.objects.append(name)
            p.by_object.setdefault(name, {})
            continue
        m = _START.match(line)
        if m:
            current = m.group(1).lower()
            p.by_object.setdefault(current, {})
            continue
        if _END.match(line):
            current = None

    p.layers = layer
    return p


class UnknownExclusionLayer(ValueError):
    """An object is excluded but nobody recorded WHEN. The comparison is unanswerable.

    Named rather than a bare ValueError so a caller can tell this apart from a bad argument
    and report it honestly to the customer: "I cannot check this print's filament use,
    because an object was skipped before I started watching."
    """


def expected_mm(p: Plan, progress: float, excluded: dict[str, int | None] | None = None,
                layer: int | None = None) -> float:
    """What the file expects to have extruded at `progress`, minus the skipped objects.

    `progress` is the printer's own file position (0..1) -- NOT a layer ratio, because the
    file is not uniform and the printer reports position, not volume.

    `excluded` maps object name -> **the layer it was excluded at**. `layer` is the current
    layer and is REQUIRED whenever anything is excluded; it caps what can be subtracted: an object excluded at layer 150 cannot yet
    have saved the extrusion of layer 400, and subtracting it would quietly RAISE the
    measured ratio and hide a real restriction.

    Raises `UnknownExclusionLayer` if any exclusion layer is `None`. See the module docstring: there is no safe guess in either
    direction, and the 112.2%-versus-100.2% measurement on the user's own print is what settled it.
    """
    progress = min(max(progress, 0.0), 1.0)
    base = p.total_mm * progress
    if not excluded:
        return base
    if layer is None:
        # Without the current layer there is no cap, so EVERY future layer of an excluded
        # object gets subtracted -- the expectation collapses and a starved print reads as
        # healthy. That is the one direction this module must never err in, so it refuses
        # rather than accepting a caller that forgot to say where the print is.
        raise UnknownExclusionLayer(
            "the current layer is required to correct for skipped objects: without it "
            "every layer above the exclusion would be subtracted, including ones the "
            "printer has not reached")
    unknown = sorted(n for n, at in excluded.items() if at is None)
    if unknown:
        raise UnknownExclusionLayer(
            f"{len(unknown)} skipped object(s) with no recorded layer: {', '.join(unknown[:3])}"
            + (" and others" if len(unknown) > 3 else ""))
    saved = 0.0
    for name, from_layer in excluded.items():
        per = p.by_object.get(name.lower()) or {}
        for n, mm in per.items():
            if n <= from_layer:
                continue            # printed normally before it was skipped
            if n > layer:
                continue            # not reached yet, so nothing is saved yet
            saved += mm
    # Never below zero, and never above the base: a correction that exceeds the whole
    # expectation is a parse or bookkeeping error, and reporting a negative expectation
    # would make the ratio meaningless rather than wrong in a visible way.
    return max(base - min(saved, base), 0.0)


def ratio(used_mm: float, p: Plan, progress: float,
          excluded: dict[str, int | None] | None = None, layer: int | None = None) -> float | None:
    """`used_mm` as a fraction of the corrected expectation, or None when the question
    cannot be answered -- either because nothing has been extruded yet, or because an
    object was skipped at a layer nobody recorded.

    **None is never 1.0.** "I cannot tell" and "on target" must not be the same value,
    because a caller that treats them alike resumes a paused print on the strength of a
    division it could not do.
    """
    try:
        exp = expected_mm(p, progress, excluded, layer)
    except UnknownExclusionLayer:
        return None
    if exp <= 0:
        return None
    return used_mm / exp
