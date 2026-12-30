"""Which head's reel is the colour this file's tool asked for -- proposed, never decided.

WHY THIS MODULE IS NOT A `==`. Measured on a Snapmaker U1: the slicer's nominal yellow is `#FCEF01` and the reel
on the head correctly serving it reads `#F8F81C`. The mapping is RIGHT and the two strings differ, so an
equality check badges every correctly-mapped tool as wrong. The comparison has to be perceptual, and it has to
come back as a DISTANCE rather than a verdict.

THE METRIC IS CIEDE2000, AND THAT CHOICE IS MEASURED, NOT PREFERRED. Three candidates were run
against the two captures in `tests/fixtures/u1_tool_map_measured.json`, where the printer's own
`extruder_map_table` is the ground truth a proposal has to reproduce:

    metric (2 tools) (4 tools) Rec. 601 luma [3, 0] WRONG [3, 0, 2, 1] right plain RGB [3, 1] right [3, 0, 2, 1]
    right CIE dE76 [3, 1] right [3, 0, 2, 1] right CIEDE2000 [3, 1] right [3, 0, 2, 1] right

**Rec. 601 is the metric the printer's OWN firmware uses** (`_weighted_rgb_distance` in Snapmaker's
`klippy/extras/print_task_config.py`) and it is the one that fails. It weights green at 0.587, so a
saturated blue reads as dark rather than as blue: the file's `#012BF2` comes out NEARER TO BLACK
(37.4) than to the blue reel `#1E88E5` (55.3) that was actually serving it. Copying the firmware
would have proposed printing the blue parts in black -- the exact 2 h 49 m defect, re-created by the
thing meant to prevent it. CIEDE2000 is kept over dE76 because it is right on both captures AND its
numbers carry a published meaning (below), which is what lets the screen say HOW near in English.

THE ASSIGNMENT IS GLOBAL, AND THAT IS ALSO MEASURED. Picking each tool's nearest head independently
-- the obvious implementation -- is WRONG on the four-colour capture for every one of the four
metrics above: the file's light purple `#D4B1DD` is nearer to the white reel (dE2000 24.4) than to
the purple one it belongs on (38.8), so greedy steals white from the tool that needs it exactly and
proposes `[1, 0, 2, 1]`. Minimising the TOTAL distance over a one-to-one assignment gives
`[3, 0, 2, 1]`, the printer's own answer. See `test_colour_match.py`.

NOTHING HERE DECIDES ANYTHING. `propose` returns a suggestion and a per-tool distance; the customer
confirms or changes it on the phone. A proposal is never started on its own -- the whole incident was
a wrong guess running for 2 h 49 m, so a guess that starts itself is the defect, however good the
guess is.
"""
from __future__ import annotations

import itertools
import math
from typing import Any, Iterable, Sequence

# CIEDE2000 bands, anchored to the MEASURED correctly-mapped pairs rather than to taste. Every
# number in the right-hand column is a pair the printer itself chose, so no band below may read as
# "wrong" -- the worst of them only ever asks for a look.
#
#   dE2000   band        measured correctly-mapped pairs that land here
#   0        identical   #FFFFFF -> #FFFFFF
#   <= 2     same        (none measured; standard "only a trained eye sees it")
#   <= 10    same_shade  3.1 (#FCEF01->#F8F81C), 3.6 (#FFF144->#F8F81C), 4.3 (#161616->#000000)
#   <= 25    near        (none measured)
#   <= 50    same_family 28.7 (#012BF2->#1E88E5), 38.8 (#D4B1DD->#8E24AA)
#   > 50     look        -- no measured correct mapping is this far apart
SAME = 2.0
SAME_SHADE = 10.0
NEAR = 25.0
SAME_FAMILY = 50.0

# A head whose material is not the one the tool asked for is pushed to the back of the queue, but is
# never made ineligible: it is their printer, and a PETG reel in a PLA file's head is a thing to SHOW,
# not a thing to refuse over. The penalty is above the largest meaningful dE2000 (100, "opposite
# colours") so material agreement outranks colour whenever a material-matching head exists at all,
# and the proposal still exists when none does. Neither measured capture is affected: both are
# all-PLA, which `test_colour_match.py` pins.
TYPE_MISMATCH_PENALTY = 120.0

# Above this many one-to-one options the exact search is abandoned for the greedy one. A real printer
# has at most 4 heads, so P(4,4)=24 and the exact branch is what always runs; the cap only stops a
# malformed `heads` from costing minutes. 40320 = P(8,8).
_EXACT_ASSIGNMENT_BUDGET = 40320

_PHRASES = {
    "identical": "exactly this colour",
    "same": "the same colour",
    "same_shade": "the same colour to the eye",
    "near": "close, a slightly different shade",
    "same_family": "the same colour but a clearly different shade",
    "look": "a different colour -- worth a look before you start",
}


def _rgb(value: str | None) -> tuple[int, int, int] | None:
    """`(r, g, b)` from `"#RRGGBB"`, `"RRGGBB"` or `"RRGGBBAA"`; None from anything else.

    Alpha is DISCARDED rather than blended against an assumed background. The U1 reports every reel
    as `...FF` (measured), so there is no transparency to honour, and inventing a backdrop to
    composite against would move the colour we are matching on.
    """
    s = (value or "").strip().lstrip("#")
    if len(s) not in (6, 8):
        return None
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return None


def to_lab(value: str | None) -> tuple[float, float, float] | None:
    """CIE L*a*b* under D65, via sRGB -> linear -> XYZ. None when the hex is unreadable."""
    rgb = _rgb(value)
    if rgb is None:
        return None
    r, g, b = (c / 255.0 for c in rgb)

    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = lin(r), lin(g), lin(b)
    x = r * 0.4124564 + g * 0.3575761 + b * 0.1804375
    y = r * 0.2126729 + g * 0.7151522 + b * 0.0721750
    z = r * 0.0193339 + g * 0.1191920 + b * 0.9503041
    # D65 white point, matching the sRGB matrix above
    x, y, z = x / 0.95047, y / 1.00000, z / 1.08883

    def f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else 7.787 * t + 16.0 / 116.0

    fx, fy, fz = f(x), f(y), f(z)
    return 116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)


def delta_e(a: str | None, b: str | None) -> float | None:
    """CIEDE2000 between two hex colours, or None when either is unreadable.

    None is "cannot say", and every caller treats it as such. It must never collapse to 0 (which
    would read as a perfect match) nor to a large number (which would read as a clash); a colour
    nobody can parse is a colour nobody should be given a verdict about.
    """
    la, lb = to_lab(a), to_lab(b)
    if la is None or lb is None:
        return None
    l1, a1, b1 = la
    l2, a2, b2 = lb
    c1, c2 = math.hypot(a1, b1), math.hypot(a2, b2)
    cbar = (c1 + c2) / 2.0
    cbar7 = cbar ** 7
    g = 0.5 * (1.0 - math.sqrt(cbar7 / (cbar7 + 25.0 ** 7))) if cbar > 0 else 0.5
    a1p, a2p = (1.0 + g) * a1, (1.0 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360.0 if (a1p or b1) else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360.0 if (a2p or b2) else 0.0

    dlp = l2 - l1
    dcp = c2p - c1p
    if c1p * c2p == 0:
        dhp = 0.0
    elif abs(h2p - h1p) <= 180.0:
        dhp = h2p - h1p
    elif h2p - h1p > 180.0:
        dhp = h2p - h1p - 360.0
    else:
        dhp = h2p - h1p + 360.0
    dhhp = 2.0 * math.sqrt(c1p * c2p) * math.sin(math.radians(dhp) / 2.0)

    lbar = (l1 + l2) / 2.0
    cbarp = (c1p + c2p) / 2.0
    if c1p * c2p == 0:
        hbar = h1p + h2p
    elif abs(h1p - h2p) <= 180.0:
        hbar = (h1p + h2p) / 2.0
    elif h1p + h2p < 360.0:
        hbar = (h1p + h2p + 360.0) / 2.0
    else:
        hbar = (h1p + h2p - 360.0) / 2.0

    t = (1.0 - 0.17 * math.cos(math.radians(hbar - 30.0))
         + 0.24 * math.cos(math.radians(2.0 * hbar))
         + 0.32 * math.cos(math.radians(3.0 * hbar + 6.0))
         - 0.20 * math.cos(math.radians(4.0 * hbar - 63.0)))
    sl = 1.0 + (0.015 * (lbar - 50.0) ** 2) / math.sqrt(20.0 + (lbar - 50.0) ** 2)
    sc = 1.0 + 0.045 * cbarp
    sh = 1.0 + 0.015 * cbarp * t
    cbarp7 = cbarp ** 7
    rt = (-2.0 * math.sqrt(cbarp7 / (cbarp7 + 25.0 ** 7))
          * math.sin(math.radians(60.0 * math.exp(-(((hbar - 275.0) / 25.0) ** 2))))) if cbarp > 0 else 0.0
    return math.sqrt((dlp / sl) ** 2 + (dcp / sc) ** 2 + (dhhp / sh) ** 2
                     + rt * (dcp / sc) * (dhhp / sh))


def nearness(dist: float | None) -> dict[str, Any] | None:
    """`{"delta_e", "band", "phrase"}` for a distance, or None when there was no distance.

    NO BAND SAYS "WRONG". The worst one asks for a look, because two of the pairs the printer itself
    chose sit at 28.7 and 38.8 and a screen that called those wrong would be wrong twice over. See
    the band table at the top of this module.
    """
    if dist is None:
        return None
    if dist <= 0.0001:
        band = "identical"
    elif dist <= SAME:
        band = "same"
    elif dist <= SAME_SHADE:
        band = "same_shade"
    elif dist <= NEAR:
        band = "near"
    elif dist <= SAME_FAMILY:
        band = "same_family"
    else:
        band = "look"
    return {"delta_e": round(dist, 1), "band": band, "phrase": _PHRASES[band]}


# An unknown colour is worth slightly less than the worst real clash, so a head whose colour the
# printer did not state is used only once every head whose colour IS known has been considered -- but
# is still preferred over leaving a tool unassigned.
_UNKNOWN_COST = 100.0


def _cost(wanted_hex: str | None, wanted_type: str | None,
          head_hex: str | None, head_type: str | None) -> tuple[float, float | None]:
    """`(cost, colour_distance)` for putting one tool on one head.

    The cost is what the assignment minimises; the distance is what the customer is shown. A tool or
    head whose colour nobody stated contributes `_UNKNOWN_COST` rather than 0 -- otherwise an
    unreadable colour would look like a perfect match and win every assignment it appeared in.
    """
    dist = delta_e(wanted_hex, head_hex)
    cost = _UNKNOWN_COST if dist is None else dist
    if wanted_type and head_type and wanted_type.strip().upper() != head_type.strip().upper():
        cost += TYPE_MISMATCH_PENALTY
    return cost, dist


def propose(wanted_colours: Sequence[str | None],
            head_colours: Sequence[str | None],
            *,
            wanted_types: Sequence[str | None] | None = None,
            head_types: Sequence[str | None] | None = None,
            eligible_heads: Iterable[int] | None = None) -> list[dict[str, Any]]:
    """One suggested head per FILE TOOL, with how near its colour is, in file-tool order.

    `[{"tool", "head", "match": {...} | None, "exact": bool}]`. `head` is None for a tool nothing
    could be suggested for -- there were no eligible heads left -- and such a row is a gap the
    customer fills, never a silently dropped tool.

    `eligible_heads` is how an EMPTY head stays out of a suggestion while remaining visible on the
    screen: the caller passes only the heads holding filament. Passing None means every head in
    `head_colours` is eligible.

    ONE-TO-ONE WHERE IT FITS. With no more tools than eligible heads the result is a permutation, by
    exact minimisation of total cost -- two tools are never proposed the same head, because a file
    asking for two colours that printed from one reel would come out in one colour. With MORE tools
    than heads a permutation does not exist, so each tool takes its own nearest head and heads are
    reused; `exact` is False on every row in that case, which is the screen's cue to say the
    suggestion is a starting point.
    """
    tools = len(wanted_colours)
    heads = list(range(len(head_colours))) if eligible_heads is None else \
        sorted({h for h in eligible_heads if isinstance(h, int) and 0 <= h < len(head_colours)})
    wt = list(wanted_types or [])
    ht = list(head_types or [])

    def t_type(i: int) -> str | None:
        return wt[i] if i < len(wt) else None

    def h_type(h: int) -> str | None:
        return ht[h] if h < len(ht) else None

    def row(tool: int, head: int | None, exact: bool) -> dict[str, Any]:
        if head is None:
            return {"tool": tool, "head": None, "match": None, "exact": False}
        _, dist = _cost(wanted_colours[tool], t_type(tool), head_colours[head], h_type(head))
        return {"tool": tool, "head": head, "match": nearness(dist), "exact": exact}

    if not tools:
        return []
    if not heads:
        return [row(t, None, False) for t in range(tools)]

    costs = [[_cost(wanted_colours[t], t_type(t), head_colours[h], h_type(h))[0] for h in heads]
             for t in range(tools)]

    if tools <= len(heads) and math.perm(len(heads), tools) <= _EXACT_ASSIGNMENT_BUDGET:
        best: tuple[float, tuple[int, ...]] | None = None
        for perm in itertools.permutations(range(len(heads)), tools):
            total = sum(costs[t][perm[t]] for t in range(tools))
            if best is None or total < best[0]:
                best = (total, perm)
        assert best is not None
        return [row(t, heads[best[1][t]], True) for t in range(tools)]

    # More tools than heads, or an implausible head count: nearest head per tool, reuse allowed.
    return [row(t, heads[min(range(len(heads)), key=lambda i: costs[t][i])], False)
            for t in range(tools)]


def head_state(*, present: bool | None, head_type: str | None,
               wanted_type: str | None) -> dict[str, Any]:
    """What is wrong with a head, in words, so "head 2 is empty" needs no decoding.

    `{"empty": bool|None, "material_differs": bool|None, "note": str|None}`. `None` means the printer
    did not say, which is NOT the same as "fine" and must not be rendered as a tick.
    """
    out: dict[str, Any] = {"empty": None, "material_differs": None, "note": None}
    if isinstance(present, bool):
        out["empty"] = not present
        if not present:
            out["note"] = "This head is empty -- load a reel, or pick another head."
            return out
    if head_type and wanted_type:
        differs = head_type.strip().upper() != wanted_type.strip().upper()
        out["material_differs"] = differs
        if differs:
            out["note"] = (f"This head holds {head_type.strip()} and the file asks for "
                           f"{wanted_type.strip()}.")
    return out
