"""What was found and what was done, in words a customer can read. No jargon: no "mesh", "extruder", "island", "body".

Every sentence here is built from a measured fact the detector or the fix reported; none is a template that would be
true whatever happened. In particular:

* the offer says how many pieces and how many colours, because those are what the customer can check against the model;
* a fix that fell back to the slicer's outline adjustment SAYS it fell back, why, and what that costs;
* a fix that joined the pieces in the model but whose slice still shows loose patches says so rather than claiming success.
"""
from __future__ import annotations

from typing import Any

from . import detect, islands
from .apply import CONTOUR_COMP_MM, Outcome
from .pieces import Layout


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one}" if n == 1 else f"{n} {many or one + 's'}"


def _colours(layout: Layout, object_id: str) -> int:
    o = next(x for x in layout.objects if x.id == object_id)
    return len({p.body for p in o.pieces if p.printable})


def _called(f: detect.ObjectFinding, copies: int) -> str:
    name = f.name.strip() or "this model"
    return name if copies == 1 else f"each of the {copies} copies of {name}"


def offer(report: detect.Report, layout: Layout) -> dict[str, Any]:
    """The plain-English offer for a model that needs it, or the plain statement that it does not."""
    risky = [f for f in report.objects if f.at_risk]
    if not risky:
        if not report.measured_all:
            return {"needed": False, "measured_all": False,
                    "headline": "I could not check every part of this model, so I cannot say whether it needs this.",
                    "details": [b.why_not and f"One part: {b.why_not}." for f in report.objects for b in f.bodies
                                if not b.measured]}
        return {"needed": False, "measured_all": True,
                "headline": "This model is not built from loose pieces that only touch at their edges, so there is nothing to fuse."}
    details: list[str] = []
    for f in risky:
        copies = 1 + len(f.same_as)
        for b in f.bodies:
            if not b.at_risk:
                continue
            lo, hi = b.gap_min_mm, b.gap_max_mm
            gap = (f"{lo:.2f} mm" if lo == hi else f"{lo:.2f} to {hi:.2f} mm") if lo is not None else "a hair"
            details.append(
                f"In {_called(f, copies)}, {_n(b.pieces, 'piece')} of one colour sit side by side with only {gap} "
                f"between them, in {_n(b.clusters, 'group')}. Nothing joins them.")
    headline = ("This model is built from many separate pieces that only touch at their edges. Models built this way are "
                "prone to splitting along those lines.")
    return {"needed": True, "measured_all": report.measured_all, "headline": headline, "details": details,
            "offer": "I can fuse the pieces of each colour into solid shapes. Pieces of different colours stay separate, "
                     "so a multicolour model stays multicolour, and your original file is not changed."}


def describe(outcome: Outcome, layout: Layout, comparison: islands.Comparison | None = None,
             verify_note: str = "") -> dict[str, Any]:
    """What was done, per object, in plain sentences, plus the measured before and after when there is one."""
    lines: list[str] = []
    for o in outcome.objects:
        copies = len(o.object_ids)
        who = o.name.strip() or "the model"
        who = who if copies == 1 else f"each of the {copies} copies of {who}"
        if o.method == "fused":
            for b in o.bodies:
                lines.append(f"I fused the {b.pieces_fused} loose pieces of one colour in {who} into "
                             f"{_n(b.solids_after, 'solid shape')}, joining them wherever two touched or nearly touched.")
            ncol = _colours(layout, o.object_ids[0])
            if ncol > 1:
                lines.append(f"The colours were not mixed: it still prints in {ncol} colours.")
        elif o.method == "compensation":
            lines.append(f"I could not fuse the pieces of {who} ({o.reason}).")
            lines.append(f"Instead I told the slicer to thicken every outline by {CONTOUR_COMP_MM} mm so neighbouring pieces "
                         "overlap, and set its hole adjustment to 0 so holes keep their true size.")
            lines.append("The cost is detail: small raised shapes on top surfaces come out a little fatter.")
        if o.skipped_painted:
            lines.append(f"{_n(o.skipped_painted, 'piece')} with painted colours in {who} were left as they were, "
                         "because fusing would erase the painting.")
    if not outcome.changed:
        lines.append("I changed nothing.")
    res: dict[str, Any] = {"changed": outcome.changed, "lines": lines, "file": outcome.dst}
    if comparison is not None and comparison.before is not None:
        res["measured"] = {"before": comparison.before, "after": comparison.after, "layer": comparison.layer}
        res["lines"].append(f"I checked it by slicing both versions: on a typical layer the plastic was in "
                            f"{_n(comparison.before, 'separate patch', 'separate patches')} before and is in "
                            f"{_n(comparison.after or 0, 'patch', 'patches')} now.")
        if comparison.after is not None and comparison.after >= comparison.before:
            res["lines"].append("That did not improve, so I would not rely on this fix for this model.")
    elif comparison is not None:
        res["lines"].append("I sliced both versions to check, but the plastic was already in one piece on every layer, "
                            "so there was nothing to compare.")
    elif verify_note:
        res["lines"].append(verify_note)
    return res
