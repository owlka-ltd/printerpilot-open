"""Multi-material mapping and flush volumes (docs/SPEC-ADAPT-FLOW.md section 5).

Maps the source's filaments to what is PHYSICALLY LOADED on the target right now (the driver's ``materials``
list), and recomputes the flush matrix for the target's size. A target that cannot print the colour count is
refused honestly with a plain sentence and the options a person actually has.

Proven case carried over from `an earlier conversion script`: a dual-nozzle source (H2D) carries a 2 x n x n flush matrix.
A target has one matrix, so the first nozzle's n x n block is kept.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from typing import Any

from .. import colour_names as _colour_names

DEFAULT_FLUSH_MM3 = 280          # Orca's own default between two different colours
COLOUR_CLOSE, COLOUR_POOR = 60.0, 150.0
MAX_EXACT = 6                    # brute-force assignment up to this many filaments, greedy beyond
_FAMILIES = ("PETG", "PET", "PLA", "ABS", "ASA", "TPU", "TPE", "PA", "PC", "PVA", "HIPS")


@dataclass
class Capacity:
    kind: str                    # "single" | "tools" | "ams" | "unknown"
    slots: int                   # how many colours the printer can hold at once (0 when unknown)
    why: str = ""
    # TRUE when ``slots`` is what is LOADED right now, not what the machine can hold. A Bambu driver lists only
    # occupied trays (drivers/bambu.py skips an empty one), so an A1 with one spool in its four-tray AMS lite reads as
    # ONE slot. Saying "your printer has one" of that is a claim about hardware the driver never measured.
    state_limited: bool = False


@dataclass
class Assignment:
    source_slot: int             # 1-based, as the file numbers them
    source_colour: str | None
    source_type: str | None
    target_slot: int | None      # the tool / tray the printer knows it as (0-based); None = nothing loaded to match
    target_colour: str | None = None
    target_type: str | None = None
    target_name: str | None = None
    match: str = "unmatched"     # exact | close | poor | order | unmatched
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Refusal:
    reason: str
    # AN OFFERED OPTION MUST BE ONE THE API CAN ACTUALLY TAKE (review). The first version offered
    # "split_plates" in the sentence and in this list while `adapt()` had no way to accept it, so the
    # refusal promised something no caller could do. Only list what `adapt(option=...)` implements; add
    # the string here in the same change that implements it, never before.
    options: list[str] = field(default_factory=list)       # implemented: "one_colour"
    measurement: dict[str, Any] = field(default_factory=dict)


@dataclass
class MaterialPlan:
    capacity: Capacity
    assignments: list[Assignment] = field(default_factory=list)
    refusal: Refusal | None = None
    warnings: list[str] = field(default_factory=list)
    identity_order: bool = False       # assignment is slot i -> tool i (painting survives)
    one_colour: bool = False           # every source filament deliberately collapsed onto one tool
    # Which source colours were folded onto one head, named for the customer: [{"sources": [1, 5], "head": 2,
    # "names": "light green + dark green", "sentence": "..."}]. Empty unless a merge happened.
    merges: list[dict[str, Any]] = field(default_factory=list)
    # Colour dots for a warning: [{"text": <exactly one of `warnings`>, "colours": ["#D4B1DD", "#F55A7C"]}]. A list of
    # pairs, not an object keyed by the sentence, because the phone's snake-case key conversion rewrites dictionary keys.
    warning_colours: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"capacity": self.capacity.__dict__, "assignments": [a.to_dict() for a in self.assignments],
                "refusal": self.refusal.__dict__ if self.refusal else None, "warnings": list(self.warnings),
                "identity_order": self.identity_order, "one_colour": self.one_colour, "merges": list(self.merges),
                "warning_colours": list(self.warning_colours)}


# ------------------------------------------------------------------------------------------ colours and types
def rgb(hexstr: str | None) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?", (hexstr or "").strip())
    if not m:
        return None
    h = m.group(1)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def colour_distance(a: str | None, b: str | None) -> float | None:
    ra, rb = rgb(a), rgb(b)
    if ra is None or rb is None:
        return None
    return sum((x - y) ** 2 for x, y in zip(ra, rb)) ** 0.5


WHITE = ("#FFFFFF", "#FFFFFFFF", "FFFFFF", "FFFFFFFF")


def colour_reported(m: dict[str, Any]) -> bool:
    """Does this slot really say what colour it holds? A tag (RFID spool id) does; any colour other than opaque white does.
    Opaque white with neither is what an untagged spool looks like on most printers, NOT a white spool, so it is "not
    known" there (a blank-RFID slot shows unknown, never white PLA).

    EXCEPT a head that keeps its own per-head record of the reel, which is the Snapmaker U1: its `print_task_config` holds
    the colour set on the printer's own screen for every loaded head (the driver marks such a slot with the `official`
    key). White there is a white reel. THE PRINTER'S HEAD REPORT IS THE TRUTH (HARD, after newts printed white while the
    U1 said white): calling it "not known" is deciding the report is wrong. Real-maker check: Make called the U1's white
    head 2 "colour not known" while its page showed white."""
    col = (m.get("colour_hex") or "").upper()
    if m.get("spool_id"):
        return True
    if "official" in m:
        return bool(col)
    return bool(col) and col not in WHITE


def type_family(t: str | None) -> str:
    u = (t or "").upper().strip()
    for f in _FAMILIES:
        if u.startswith(f):
            return "PET" if f == "PETG" else f
    return u


def same_type(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and type_family(a) == type_family(b)


# ------------------------------------------------------------------------------------------ capacity
def capacity(extruders: int | None, loaded: list[dict[str, Any]] | None, family: str = "") -> Capacity:
    """How many colours can the target hold at once? ``extruders`` is the machine profile's nozzle count."""
    if extruders and extruders > 1:
        return Capacity("tools", extruders)
    trays = [m for m in (loaded or []) if m.get("slot") != 254]
    if len(trays) >= 2:
        return Capacity("ams", len(trays), state_limited=True)
    if loaded is None and family == "bambu":
        return Capacity("unknown", 0, "Your printer is not reachable, so I cannot see whether an AMS is attached.")
    # A Bambu with 0 or 1 spool showing: that is the loaded count, not the machine's limit.
    return Capacity("single", 1, state_limited=(family == "bambu"))


# ------------------------------------------------------------------------------------------ mapping
def _cost(src_type: str | None, src_col: str | None, tool: dict[str, Any]) -> float:
    c = 0.0 if (not src_type or not tool.get("type") or same_type(src_type, tool.get("type"))) else 1000.0
    d = colour_distance(src_col, tool.get("colour_hex"))
    return c + (d if d is not None else 100.0)


def _grade(d: float | None) -> str:
    if d is None:
        return "order"
    return "exact" if d <= COLOUR_CLOSE else ("close" if d <= COLOUR_POOR else "poor")


def _refuse_count(k: int, cap: Capacity, what: str) -> Refusal:
    printer_has = {"single": "your printer has one", "tools": f"your printer has {cap.slots}",
                   "ams": f"your printer has {cap.slots} loaded"}.get(cap.kind, "your printer cannot take them")
    if cap.state_limited and cap.kind == "single":
        printer_has = "your printer has one loaded"
    noun = "colour" if k == 1 else "colours"
    return Refusal(f"This uses {k} {noun} and {printer_has}. I can print it in one colour instead.",
                   ["one_colour"],
                   {"colours_needed": k, "colours_available": cap.slots, "printer_holds": what,
                    "colours_are_loaded": cap.state_limited})


def map_one_colour(types: list[str], colours: list[str], cap: Capacity,
                   loaded: list[dict[str, Any]] | None, *, painted: bool = False) -> MaterialPlan:
    """Print a multi-colour model in ONE colour, on the best-matching loaded tool.

    This is the option the refusal offers, so it exists because the refusal names it.
    Every source filament is assigned to the same tool, which makes every object print
    in that colour; `remap_extruders` then collapses the whole file onto that slot.
    """
    plan = MaterialPlan(capacity=cap)
    tools = [m for m in (loaded or []) if m.get("loaded", True)]
    unseen = not tools
    if unseen:
        # Nothing readable from the printer. Do not refuse: the whole model goes on the first tool, said plainly, and
        # the colour sheet lets him move it.
        tools = assumed_tools(cap)[:1]
    # Choose the tool that best matches the model's FIRST filament: that is the one the
    # maker treated as the body colour often enough to be the least surprising default.
    best = min(tools, key=lambda m: _cost(types[0] if types else "", colours[0] if colours else "", m))
    slot = best.get("slot", 0)
    for i in range(len(types)):
        src_type = types[i] if i < len(types) else None
        src_col = colours[i] if i < len(colours) else None
        plan.assignments.append(Assignment(
            source_slot=i + 1, source_colour=src_col, source_type=src_type,
            target_slot=slot, target_colour=best.get("colour_hex"), target_type=best.get("type"),
            target_name=best.get("name"),
            # Every source colour deliberately lands on ONE tool, so only the one the
            # customer will actually see is a real colour match; the rest are not, and
            # saying so is the honest label.
            match=("order" if unseen else _grade(_cost(src_type, src_col, best))) if i == 0 else "one_colour",
            note="" if i == 0 else "printed in the chosen single colour"))
    if unseen and cap.kind == "single":
        plan.warnings.append(f"Your printer has one extruder, so the model prints in whatever filament you have "
                             f"loaded, not in its {len(types)} colours.")
    elif unseen:
        plan.warnings.append(f"{NO_SIGHT}, so I put the whole model on tool {slot + 1}. Change the tool in the colour "
                             f"sheet if that is not the one you want.")
    else:
        plan.warnings.append(f"Printing all {len(types)} colours in one: "
                             f"{best.get('name') or best.get('type') or 'the loaded filament'}.")
    plan.one_colour = True
    return plan


PAINTED_SENTENCE = ("The colours on this model are painted onto its surface, so I can't merge them automatically: "
                    "merging works on whole parts, and getting painted colour wrong without telling you is worse than "
                    "not doing it.")


def _merge_tools(loaded: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """The loaded tools a merge may use: the ones the printer reported, in slot order, not the external spool."""
    return sorted([m for m in (loaded or []) if m.get("slot") != 254 and m.get("loaded", True)],
                  key=lambda m: m.get("slot", 0))


def _pad(types: list[str], colours: list[str]) -> tuple[int, list[Any], list[Any]]:
    k = max(len(types), len(colours), 1)
    return k, list(types) + [None] * (k - len(types)), list(colours) + [None] * (k - len(colours))


# ------------------------------------------------------------------------------------------ naming and merging
def colour_name(hexstr: str | None) -> str:
    """The plain-English name of the nearest well-known colour, for a sentence a customer reads. The palette and the
    perceptual distance live in ``colour_names`` so every sentence the hub writes names colours the same way."""
    return _colour_names.colour_name(hexstr)


def _group_distance(types: list[Any], colours: list[Any], a: list[int], b: list[int]) -> float:
    ia, ib = a[0], b[0]            # a group is represented by its first member
    d = colour_distance(colours[ia], colours[ib])
    return (500.0 if d is None else d) + (0.0 if (not types[ia] or not types[ib] or same_type(types[ia], types[ib])) else 1000.0)


def merge_groups(types: list[Any], colours: list[Any], n: int) -> list[list[int]]:
    """Fold ``len(colours)`` colours into ``n`` groups by repeatedly merging the two CLOSEST colours (a different material
    counts as far apart). Smallest colour distance only: the hub does not measure how much of the model each colour
    covers. Groups are returned in order of their first member, which is the file's order."""
    groups = [[i] for i in range(len(colours))]
    while len(groups) > max(n, 1):
        a, b = min(((x, y) for x in range(len(groups)) for y in range(x + 1, len(groups))),
                   key=lambda xy: _group_distance(types, colours, groups[xy[0]], groups[xy[1]]))
        groups[a] = groups[a] + groups[b]
        del groups[b]
    return groups


def merge_assignment(types: list[Any], colours: list[Any], tools: list[dict[str, Any]]
                     ) -> tuple[list[list[int]], dict[int, dict[str, Any]]]:
    """-> (groups, {source index: the tool its group goes on}). The groups come from ``merge_groups``; each group then
    takes the tool that suits it, one group per tool, by the smallest total colour cost."""
    groups = merge_groups(types, colours, len(tools))
    cost = lambda g, t: _cost(types[g[0]], colours[g[0]], t)       # noqa: E731
    if len(groups) <= MAX_EXACT:
        chosen = min(itertools.permutations(tools, len(groups)),
                     key=lambda perm: sum(cost(g, perm[j]) for j, g in enumerate(groups)))
    else:
        left, chosen_l = list(tools), []
        for g in groups:
            best = min(left, key=lambda t, g=g: cost(g, t))
            chosen_l.append(best)
            left.remove(best)
        chosen = tuple(chosen_l)
    return groups, {i: chosen[j] for j, g in enumerate(groups) for i in g}


def _tell_apart(names: list[str], hexes: list[Any]) -> list[str]:
    """Two colours with the same name ("lilac" and "lilac") are told apart by lightness, in words: "lighter lilac" and
    "darker lilac"; three or more get "lightest", "middle", "darkest". Never a hex code."""
    def lightness(h: Any) -> float:
        lab = _colour_names.colour_match.to_lab(h)
        return lab[0] if lab else 0.0
    out = list(names)
    for name in set(names):
        idx = sorted((i for i, n in enumerate(names) if n == name), key=lambda i: lightness(hexes[i]))
        if len(idx) < 2:
            continue
        labels = ["darker", "lighter"] if len(idx) == 2 else (["darkest"] + ["middle"] * (len(idx) - 2) + ["lightest"])
        for lab_word, i in zip(labels, idx):
            out[i] = f"{lab_word} {name}"
    return out


def merge_sentences(groups: list[list[int]], by_source: dict[int, dict[str, Any]], colours: list[Any]) -> list[dict[str, Any]]:
    """One entry per group that holds more than one colour, named: "light green + dark green -> one head"."""
    out = []
    for g in groups:
        if len(g) < 2:
            continue
        names = [colour_name(colours[i]) for i in g]
        if len(set(names)) < len(names):
            names = _tell_apart(names, [colours[i] for i in g])
        head = by_source[g[0]].get("slot", 0)
        joined = " + ".join(names)
        out.append({"sources": [i + 1 for i in g], "head": head, "names": joined,
                    "sentence": f"{joined} share tool {head + 1}"})
    return out


NO_SIGHT = "I can't see what is loaded on your printer right now"


def assumed_tools(cap: Capacity) -> list[dict[str, Any]]:
    """Tools to PROPOSE onto when the printer would not say what it holds: one per slot the machine has, in order, with no
    colour or type claimed (None, never a guessed white). Used only to build an EDITABLE proposal in the file's order;
    a colour match is never claimed against them. "Computer says no" is not an answer for somebody's own printer (the
    U1 refused with "Nothing is loaded" when the hub merely had no reading of it)."""
    n = cap.slots if cap.slots and cap.slots > 0 else 1
    return [{"slot": i, "tool": i, "colour_hex": None, "type": None, "name": f"Tool {i + 1}", "assumed": True} for i in range(n)]


def fit_detail(types: list[str], colours: list[str], loaded: list[dict[str, Any]] | None,
               painted: bool) -> dict[str, Any]:
    """What the app needs to let the customer sort the colours out: the file's colours, the printer's loaded ones, and
    the nearest-colour assignment a merge would make. Part of a count refusal's ``measurement``."""
    k, types, colours = _pad(types, colours)
    tools = _merge_tools(loaded)
    out: dict[str, Any] = {"painted": bool(painted)}
    if not tools:
        return out
    out["sources"] = [{"slot": i + 1, "colour": colours[i], "type": types[i]} for i in range(k)]
    out["targets"] = [{"slot": m.get("slot", 0), "name": m.get("name") or m.get("type"),
                       "colour": m.get("colour_hex"), "type": m.get("type")} for m in tools]
    groups, by_src = merge_assignment(types, colours, tools)
    out["suggested"] = {str(i + 1): by_src[i].get("slot", 0) for i in range(k)}
    out["merges"] = merge_sentences(groups, by_src, colours)
    out["merge_sentence"] = ("Print in {} colours: ".format(len(groups)) + "; ".join(m["sentence"] for m in out["merges"])
                             ) if out["merges"] else None
    return out


def refusal_options(loaded: list[dict[str, Any]] | None, painted: bool) -> list[str]:
    """What a colour-count refusal may offer, and only what `adapt()` implements. MERGING THE CLOSEST COLOURS COMES FIRST (one colour
    must not be the only offer), then one colour. A merge needs at least two loaded colours to merge onto (one is just
    `one_colour`). It works on painted models too since the paint is remapped with the parts (`rewrite.remap_paint_bytes`), so
    `painted` no longer removes it."""
    return ["merge_colours", "one_colour"] if len(_merge_tools(loaded)) >= 2 else ["one_colour"]


def _assign(plan: MaterialPlan, i: int, src_type: Any, src_col: Any, m: dict[str, Any], *, order: bool = False) -> None:
    d = colour_distance(src_col, m.get("colour_hex"))
    grade = "order" if order else _grade(d)
    note = ""
    if src_type and m.get("type") and not same_type(src_type, m.get("type")):
        note = f"File wants {src_type}, {m.get('type')} is loaded."
        plan.warnings.append(f"Colour {i + 1} wants {src_type} but tool {m.get('slot', 0) + 1} holds {m.get('type')}.")
    plan.assignments.append(Assignment(i + 1, src_col, src_type, m.get("slot", 0), m.get("colour_hex"),
                                       m.get("type"), m.get("name"), grade, note))


def map_merge(types: list[str], colours: list[str], cap: Capacity, loaded: list[dict[str, Any]] | None,
              *, painted: bool = False) -> MaterialPlan:
    """Fit N source colours onto the M loaded tools by MERGING THE CLOSEST COLOURS first (smallest colour distance,
    a different material counting as far apart), then putting each group on the tool that suits it. The plan names what
    was merged (`plan.merges`) so the customer reads "light green + dark green share tool 3", not a table.

    A model painted onto its surface is merged too: `rewrite.write_adapted` remaps the painted triangles with the parts.
    Proven on Busy Gecko 3.0's paint strings (read and rewritten byte for byte); NOT yet proven that Orca slices the
    result as intended on every file."""
    k, types, colours = _pad(types, colours)
    plan = MaterialPlan(capacity=cap)
    tools = _merge_tools(loaded)
    if not tools:
        # Not a dead end: fold the file's colours onto the printer's slots in the file's order, and say so.
        tools = assumed_tools(cap)
        for i in range(k):
            _assign(plan, i, types[i], colours[i], tools[i % len(tools)], order=True)
        plan.warnings.append(f"{NO_SIGHT}, so I folded the {k} colours onto {min(k, len(tools))} tool"
                             f"{'' if len(tools) == 1 else 's'} in the file's order. Check them in the colour sheet.")
        return plan
    groups, by_src = merge_assignment(types, colours, tools)
    plan.merges = merge_sentences(groups, by_src, colours)
    firsts = {g[0] for g in groups}
    for i in range(k):
        _assign(plan, i, types[i], colours[i], by_src[i])
        if i not in firsts:
            plan.assignments[-1].match = "merged"
            plan.assignments[-1].note = "merged with a close colour on the same tool"
    used = {a.target_slot for a in plan.assignments}
    if plan.merges:
        plan.warnings.append(f"Printing in {len(used)} colours. Merged: " + "; ".join(m["sentence"] for m in plan.merges) + ".")
    else:
        plan.warnings.append(f"Merged {k} colours onto the {len(used)} you have loaded.")
    return plan


def map_by_hand(types: list[str], colours: list[str], cap: Capacity, loaded: list[dict[str, Any]] | None,
                colour_map: dict[int, int], *, painted: bool = False) -> MaterialPlan:
    """The customer's own assignment: ``colour_map[source_slot (1-based)] = loaded tool slot``. Every source colour must
    be placed and every target must be a loaded tool, or the plan is refused in words (nothing is guessed)."""
    k, types, colours = _pad(types, colours)
    plan = MaterialPlan(capacity=cap)
    by_slot = {m.get("slot", 0): m for m in _merge_tools(loaded)}
    if not by_slot:
        by_slot = {m["slot"]: m for m in assumed_tools(cap)}     # he knows what he loaded; we could not read it
    missing = [i + 1 for i in range(k) if (i + 1) not in colour_map]
    unknown = sorted({v for v in colour_map.values() if v not in by_slot})
    if missing or unknown or not by_slot:
        why = ("I can't see what is loaded on that printer." if not by_slot else
               f"Colour{'s' if len(missing) != 1 else ''} {', '.join(map(str, missing))} "
               f"{'have' if len(missing) != 1 else 'has'} no filament chosen." if missing else
               "One of the chosen filaments is not loaded on that printer.")
        plan.refusal = Refusal(why, [], {"colours_needed": k})
        return plan
    for i in range(k):
        _assign(plan, i, types[i], colours[i], by_slot[colour_map[i + 1]])
    plan.warnings += hand_map_mismatches(plan, by_slot, cap)
    return plan


def hand_map_mismatches(plan: MaterialPlan, by_slot: dict[Any, dict[str, Any]], cap: Capacity) -> list[str]:
    """One plain sentence per colour the customer put on a head that reports a CLEARLY different colour, and nothing when
    they match. It used to say "Colours assigned the way you chose: 2 onto 2." whatever he chose, which told him
    nothing (real-maker check). The head's report is the truth (printer-safety, FILE COLOURS MUST MATCH), so a red put
    on a white head is said out loud; a head that does not report its colour is left to the colour step."""
    word = "tray" if cap.kind == "ams" else "head"
    out = []
    for a in plan.assignments:
        head = by_slot.get(a.target_slot) or {}
        if a.match != "poor" or not a.source_colour or not colour_reported(head):
            continue
        held = " ".join(x for x in (colour_name(a.target_colour).lower(), (a.target_type or "").strip()) if x)
        out.append(f"{colour_name(a.source_colour).capitalize()} prints from {word} {(a.target_slot or 0) + 1}, which holds {held}. "
                   "Change it in Settings if that is not what you want.")
    return out


def map_materials(types: list[str], colours: list[str], cap: Capacity, loaded: list[dict[str, Any]] | None,
                  *, painted: bool = False) -> MaterialPlan:
    """Assign each source filament to a loaded tool/tray. Never invents a spool the printer does not hold."""
    k = max(len(types), len(colours), 1)
    types = list(types) + [None] * (k - len(types))                # type: ignore[list-item]
    colours = list(colours) + [None] * (k - len(colours))          # type: ignore[list-item]
    plan = MaterialPlan(capacity=cap)
    if cap.kind == "unknown":
        # An offline Bambu: whether an AMS is attached is unknown. Propose the file's order onto up to four trays
        # (an AMS lite's size) rather than refuse; a bigger file is offered as one colour, which now always works.
        if k > 4:
            plan.refusal = _refuse_count(k, Capacity("ams", 4, state_limited=True), "ams")
            plan.refusal.options = ["one_colour"]
            return plan
        plan.assignments = [Assignment(i + 1, colours[i], types[i], i, match="order",
                                       note="Printer not reachable: assigned in file order.") for i in range(k)]
        plan.identity_order = True
        plan.warnings.append(f"{NO_SIGHT}, so I assigned the colours in the order the file lists them. "
                             f"Check them in the colour sheet.")
        return plan
    if k > 1 and cap.kind == "single" and not cap.state_limited:
        # A one-extruder printer that is not reporting a changeable spool count (the SV08 Max): there is nothing to
        # choose and nothing to ask. It prints the model in whatever it has loaded, and says so.
        return map_one_colour(types, colours, cap, loaded, painted=painted)
    if k > 1 and k > cap.slots:
        plan.refusal = _refuse_count(k, cap, cap.kind)
        plan.refusal.options = refusal_options(loaded, painted)
        plan.refusal.measurement.update(fit_detail(types, colours, loaded, painted))
        return plan
    tools = [m for m in (loaded or []) if m.get("slot") != 254]
    if k == 1 and cap.kind == "single":
        ext = (loaded or [None])[0]
        a = Assignment(1, colours[0], types[0], None)
        if not ext and not cap.state_limited:
            # A one-nozzle printer that reports nothing loaded (an SV08 Max with no filament sensor report): there is one
            # nozzle and nothing to decide, exactly as for several colours above. Leaving the slot empty refused every
            # one-colour model for it, a plain STL included ("could not decide which loaded filament"; Mac UX sweep).
            a = Assignment(1, colours[0], types[0], 0, match="order",
                           note="The printer does not say what is loaded, so it prints with whatever is in it.")
            plan.warnings.append("Your printer does not say which filament is loaded, so it prints with whatever is in "
                                 "it. Check the filament before you start.")
        if ext:
            d = colour_distance(colours[0], ext.get("colour_hex"))
            a = Assignment(1, colours[0], types[0], 0, ext.get("colour_hex"), ext.get("type"), ext.get("name"),
                           _grade(d))
            if types[0] and ext.get("type") and not same_type(types[0], ext["type"]):
                plan.warnings.append(f"This was set up for {types[0]} and {ext['type']} is loaded, so I used "
                                     f"{ext['type']} settings.")
        plan.assignments, plan.identity_order = [a], True
        return plan
    if loaded is None:
        # Offline toolchanger: we know the head count, not the spools. Assign in file order and say so.
        plan.assignments = [Assignment(i + 1, colours[i], types[i], i, match="order",
                                       note="Printer not reachable: assigned in file order.") for i in range(k)]
        plan.identity_order = True
        plan.warnings.append("Your printer is not reachable, so I could not match colours to what is loaded. "
                             "Colours are assigned in the order the file lists them.")
        return plan
    if len(tools) < k:
        plan.refusal = Refusal(f"This uses {k} colours and only {len(tools)} "
                               f"{'is' if len(tools) == 1 else 'are'} loaded on your printer right now. Load the "
                               f"rest, or I can print it in one colour.",
                               refusal_options(loaded, painted),
                               {"colours_needed": k, "colours_loaded": len(tools),
                                **fit_detail(types, colours, loaded, painted)})
        return plan
    order = sorted(tools, key=lambda m: m.get("slot", 0))
    if painted:
        # Colours are painted onto the model by slot number, so slot i must stay slot i. Reordering would
        # silently recolour the model.
        chosen = list(order[:k])
        if [m.get("slot") for m in chosen] != list(range(k)):
            plan.refusal = Refusal(f"This model has its {k} colours painted on by number, and tools 1 to {k} are not "
                                   f"all loaded, so I cannot rearrange them without recolouring the model. Load "
                                   f"tools 1 to {k}, or I can print it in one colour.", ["one_colour"],
                                   {"colours_needed": k})
            return plan
        plan.identity_order = True
    elif k <= MAX_EXACT:
        chosen = list(min(itertools.permutations(order, k),
                          key=lambda perm: sum(_cost(types[i], colours[i], perm[i]) for i in range(k))))
        plan.identity_order = all(chosen[i] is order[i] for i in range(k))
    else:
        left, chosen = list(order), []
        for i in range(k):
            best = min(left, key=lambda m, i=i: _cost(types[i], colours[i], m))
            chosen.append(best)
            left.remove(best)
        plan.identity_order = all(chosen[i] is order[i] for i in range(k))
    for i, m in enumerate(chosen):
        d = colour_distance(colours[i], m.get("colour_hex"))
        mismatch = bool(types[i]) and bool(m.get("type")) and not same_type(types[i], m.get("type"))
        grade = _grade(d)
        note = ""
        if mismatch:
            note = f"File wants {types[i]}, {m.get('type')} is loaded."
            plan.warnings.append(f"Colour {i + 1} wants {types[i]} but tool {m.get('slot', 0) + 1} holds "
                                 f"{m.get('type')}.")
        elif grade == "poor":
            note = "Nothing loaded is close to this colour."
            # Said in colour NAMES ("lilac"), never hex. The hexes ride beside it in `warning_colours` so each client can
            # draw a dot; they are not in the sentence, which a person cannot picture.
            text = (f"Nothing loaded is close to colour {i + 1} ({_colour_names.colour_name(colours[i])}); I used the "
                    f"nearest loaded spool ({_colour_names.colour_name(m.get('colour_hex'))}).")
            plan.warnings.append(text)
            plan.warning_colours.append({"text": text, "colours": [h for h in (_colour_names.normalise_hex(colours[i]),
                                                                              _colour_names.normalise_hex(m.get("colour_hex"))) if h]})
        plan.assignments.append(Assignment(i + 1, colours[i], types[i], m.get("slot", i), m.get("colour_hex"),
                                           m.get("type"), m.get("name"), grade, note))
    if painted and not plan.identity_order:      # pragma: no cover  (identity by construction when painted)
        plan.warnings.append("Painted colours kept in file order.")
    if painted and k > 1:
        plan.warnings.append("The colours are painted onto the model, so I kept them in the file's order rather "
                             "than rearranging to the closest spools.")
    return plan


# ------------------------------------------------------------------------------------------ flush volumes
def _floats(v: Any) -> list[float] | None:
    try:
        return [float(x) for x in v]
    except (TypeError, ValueError):
        return None


def source_flush_block(matrix: Any, n: int) -> tuple[list[float] | None, str]:
    """The n x n block of a source flush matrix, or (None, why). Keeps the first nozzle's block of a 2 x n x n."""
    vals = _floats(matrix)
    if vals is None or n <= 0:
        return None, "the file has no usable flush matrix"
    if len(vals) == n * n:
        return vals, "used as is"
    if len(vals) > n * n and len(vals) % (n * n) == 0:
        return vals[: n * n], (f"dual-nozzle source: {len(vals)} values cut to the first nozzle's "
                               f"{n} x {n} block ({n * n})")
    return None, f"the file's flush matrix has {len(vals)} values, which does not fit {n} colours"


def target_flush_matrix(m: int, target_matrix: Any = None, source_matrix: Any = None, source_n: int = 0,
                        assignments: list[Assignment] | None = None) -> tuple[list[str], dict[str, Any]]:
    """m x m flush matrix for the target, row-major, as Orca stores it (strings).

    Base is the target profile's own matrix when it has the right size, else Orca's default between colours.
    Where the source gave a figure for a pair that is mapped to the target, the LARGER of the two is kept: more
    purge only wastes a little plastic, less can leave a stripe of the old colour in the next one."""
    info: dict[str, Any] = {"size": m * m}
    base = _floats(target_matrix)
    if base is not None and len(base) == m * m:
        grid = [base[i * m:(i + 1) * m] for i in range(m)]
        info["base"] = "target profile"
    else:
        grid = [[0.0 if i == j else float(DEFAULT_FLUSH_MM3) for j in range(m)] for i in range(m)]
        info["base"] = f"default {DEFAULT_FLUSH_MM3} mm3 between colours"
    block, why = source_flush_block(source_matrix, source_n)
    info["source_rule"] = why
    info["source_values"] = len(_floats(source_matrix) or [])
    used = 0
    if block is not None and assignments:
        for a in assignments:
            for b in assignments:
                if a is b or a.target_slot is None or b.target_slot is None:
                    continue
                ti, tj = a.target_slot, b.target_slot
                if ti >= m or tj >= m or a.source_slot > source_n or b.source_slot > source_n:
                    continue
                sv = block[(a.source_slot - 1) * source_n + (b.source_slot - 1)]
                if sv > grid[ti][tj]:
                    grid[ti][tj] = sv
                    used += 1
    info["source_values_used"] = used
    return [str(int(v)) if float(v).is_integer() else str(v) for row in grid for v in row], info
