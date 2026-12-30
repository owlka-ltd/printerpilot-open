"""AI printer tuning: propose setting changes from what THIS customer's printer has actually done, never from generic advice.

PrinterPilot wins on the PRINTER, not on the file. Any forum can say "lower your outer wall speed for PETG". Only this hub holds
the history of how this printer, on this filament, with these settings, actually turned out. So the tool reads that history and
answers only what it supports.

WHAT IT TUNES FROM (``PrintEvidence``, one per past print on this printer):
  * the settings that print was sliced with;
  * the material it used (the ledger's own record, not a guess from a file name);
  * how it ended: the customer's own rating when they gave one (``poor``/``failed`` is bad, ``great``/``ok`` is good --
    their word beats ours), otherwise the printer's own verdict (``failed`` and ``cancelled_by_printer`` are bad,
    ``success`` is good). A print the CUSTOMER cancelled, a partial, an unknown or a hub that lost sight of the printer
    is NEITHER: cancelling says nothing about the settings, so it is never counted either way.

HOW IT DECIDES, mechanically and with no model in the loop (a model asked "what should I change" answers from the
forums; this answers from the prints). Within one printer and one filament type it looks for a setting whose values
SEPARATE the bad prints from the good ones cleanly: every bad print on one side of every good print. The proposal is
the value the good prints already used that sits nearest the bad ones, so it only ever moves a setting back to a value
that has WORKED on this machine, and never to an invented number. Then it is honest about what that proves:

  * fewer than ``MIN_BAD`` bad or ``MIN_GOOD`` good prints with settings on record: it says it does not have enough, and
    proposes nothing. One failure is an event, not a pattern.
  * more than ``MAX_ATTRIBUTABLE`` settings separate the groups: they changed together (a different profile), so it
    cannot say which one mattered. It says so and proposes nothing, rather than naming one at random.
  * a few settings separate them: they are proposed together, and the reason says it cannot tell which of them mattered.

WHAT IT NEVER DOES TO THE CUSTOMER'S SETTINGS: it applies nothing. The result is a list of proposals marked
``applied: False`` with a reason a person can read, pointing at the prints behind it. Trying them is the existing slice
flow (``ask/slice.py``): a candidate slice, a plan card showing what changed, undo by not using it. Nothing is saved.

THE PRINTER-SAFETY BOUNDARY IS A PROPERTY OF THIS CODE, in three independent layers:

  1. NO REACH. This module imports nothing that can talk to a printer (no executor, driver, manager or server), and
     ``ToolContext`` offers no driver. The evidence arrives as plain records from a read-only source. A test reads this
     file's imports and fails if one is added.
  2. NO VOCABULARY. A proposal is a slicer SETTING (key and value) for the NEXT slice. There is no field in
     ``Change`` or in the result that can hold a printer command, and ``commands_sent`` is always empty. Starting a
     print is not expressible here at all. A running print is never touched: nothing here reads or changes live state.
  3. NOTHING THAT RUNS ON THE PRINTER OR THE COMPUTER. A setting is never proposed if ``Reach.gate`` gates it (the
     G-code scripts, ``post_process``), if the schema types it as text, or if it lives in the machine profile (limits,
     bed shape, nozzle) instead of the print or filament profile. Tuning moves slicing values, not the machine's limits.

If the evidence points at something a setting cannot fix (prints failing in their first layers, say), the result says so
and names the route: anything that has to be sent to the printer goes through the printer controls, which read the
printer's state first and ask the owner for anything outside the short mid-print list. This tool will not look for a way
around that.

REFUSED, NOT CLAMPED, inherited from ``Reach.check``: a value the schema forbids is dropped with the reason, not nudged.

THREAT MODEL. This stops a tool that is merely WRONG: it over-reads three prints, blames a setting that changed alongside
twenty others, tunes from a print the customer cancelled, or reaches for a command. It is not an adversarial boundary:
it does not defend against someone who writes their own evidence source or edits the hub's files. The statistics are
deliberately simple (clean separation, minimum counts); they establish "your prints agree", not causation, and the
reason text says "so far" rather than "because".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Protocol

from ..adapt.ai import _scalar
from ..slicer import plan as plan_mod
from .reach import Reach
from .tools import Tool, ToolContext, ToolResult

MIN_BAD = 2                    # one failure is an event, not a pattern
MIN_GOOD = 2                   # a single good print is a coincidence, not a range that works
MAX_ATTRIBUTABLE = 3           # more settings than this changed together: cannot say which one mattered
EARLY_LAYER = 3                # a print that ended by this layer ended at the start
MAX_PRINTS = 200

GOOD_RATINGS = ("great", "ok")
BAD_RATINGS = ("poor", "failed")
GOOD_OUTCOMES = ("success",)
BAD_OUTCOMES = ("failed", "cancelled_by_printer")

# Only these schema types are tuned: a switch, a choice or a number. Text is a script or a name, never a tuning value.
_TUNABLE = frozenset({"coBool", "coEnum", "coInt", "coFloat", "coPercent", "coFloatOrPercent",
                      "coBools", "coEnums", "coInts", "coFloats", "coPercents", "coFloatsOrPercents"})
_NUMERIC = frozenset({"coInt", "coFloat", "coPercent", "coFloatOrPercent",
                      "coInts", "coFloats", "coPercents", "coFloatsOrPercents"})
# Which preset file a setting lives in. The machine profile (limits, bed shape, nozzle) is not tuned here.
_TUNABLE_SCOPES = frozenset({"process", "filament"})


# ------------------------------------------------------------------------------------------------ the evidence
@dataclass(frozen=True)
class PrintEvidence:
    attempt_id: str
    printer_id: str
    when: str                                # ISO time, sorts as text
    materials: tuple[str, ...]               # the material types the print used, e.g. ("PETG",)
    settings: Mapping[str, Any] | None       # the resolved slicer settings, or None if none were recorded
    outcome: str | None = None               # the ledger's attributed outcome
    end_state: str | None = None             # the printer's own word: complete | cancelled | error
    rating: str | None = None                # the customer's: great | ok | poor | failed
    last_layer: int | None = None
    pauses: int = 0

    @property
    def filament(self) -> str | None:
        """One material type, or None when the print mixed materials: a mixed print cannot speak for one filament."""
        kinds = {m.strip().upper() for m in self.materials if m and m.strip()}
        return next(iter(kinds)) if len(kinds) == 1 else None

    @property
    def verdict(self) -> str:
        return verdict_of(self.outcome, self.end_state, self.rating)


def verdict_of(outcome: str | None, end_state: str | None, rating: str | None) -> str:
    """good | bad | unknown. The customer's rating outranks everything; a customer cancel and a lost printer are unknown."""
    if rating in BAD_RATINGS:
        return "bad"
    if rating in GOOD_RATINGS:
        return "good"
    if outcome in BAD_OUTCOMES or (outcome in (None, "unknown") and end_state == "error"):
        return "bad"
    if outcome in GOOD_OUTCOMES or (outcome in (None, "unknown") and end_state == "complete"):
        return "good"
    return "unknown"


class EvidenceSource(Protocol):
    """READ-ONLY. Anything with this one method will do; it is how the tool is kept away from the printer."""
    def prints(self, printer_id: str, limit: int) -> list[PrintEvidence]: ...


# ------------------------------------------------------------------------------------------------ the analysis
@dataclass
class Change:
    key: str
    label: str
    value: str
    was: str | None
    why: str
    bad_prints: tuple[str, ...]
    good_prints: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "to": self.value, "from": self.was, "why": self.why,
                "evidence": {"bad_prints": list(self.bad_prints), "good_prints": list(self.good_prints)},
                "applied": False}


@dataclass
class GroupResult:
    filament: str
    good: int
    bad: int
    unknown: int
    no_settings: int
    status: str            # proposals | not_enough_evidence | no_failures | confounded | nothing_to_change
    reason: str
    changes: list[Change] = field(default_factory=list)
    refused: list[plan_mod.Rejection] = field(default_factory=list)
    observations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"filament": self.filament, "good": self.good, "bad": self.bad, "unknown": self.unknown,
                "without_recorded_settings": self.no_settings, "status": self.status, "reason": self.reason}


def _raw(v: Any) -> str | None:
    """One value as Orca writes it, or None when it is a list of several (a per-extruder value cannot be attributed)."""
    if isinstance(v, (list, tuple)):
        if len(v) != 1:
            return None
        v = v[0]
    return None if v is None else str(v).strip()


def _num(s: str) -> float | None:
    x = _scalar(s)
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _tunable(reach: Reach, key: str) -> bool:
    d = reach._def(key)
    if d is None or d.type not in _TUNABLE or d.scope not in _TUNABLE_SCOPES:
        return False
    if reach.why_not(key) is not None:
        return False
    return reach.gate(key, "", {}) is None          # nothing that runs on the printer or the computer, ever


def _join(items: list[str]) -> str:
    return ", ".join(items[:-1]) + (" and " if len(items) > 1 else "") + items[-1] if items else ""


def _describe(vals: list[str]) -> str:
    nums = [_num(v) for v in vals]
    if all(n is not None for n in nums):
        lo, hi = min(nums), max(nums)           # type: ignore[type-var]
        f = lambda x: str(int(x)) if float(x).is_integer() else str(round(x, 3))   # noqa: E731
        return f(lo) if lo == hi else f"{f(lo)} to {f(hi)}"
    return _join(sorted(set(vals)))


def _separators(good: list[PrintEvidence], bad: list[PrintEvidence], reach: Reach
                ) -> list[tuple[str, str, list[str], list[str]]]:
    """-> [(key, the value to go back to, bad values seen, good values seen)] for every tunable key whose values split
    the two groups cleanly. Needs the key recorded in at least MIN_BAD bad and MIN_GOOD good prints."""
    keys = set.intersection(*(set(p.settings or {}) for p in good + bad)) if good and bad else set()
    out = []
    for key in sorted(keys):
        if not _tunable(reach, key):
            continue
        g = [(p, _raw(p.settings[key])) for p in good]       # type: ignore[index]
        b = [(p, _raw(p.settings[key])) for p in bad]        # type: ignore[index]
        if any(v is None for _, v in g + b):
            continue
        gv, bv = [v for _, v in g], [v for _, v in b]        # type: ignore[misc]
        if reach._def(key).type in _NUMERIC:
            gn, bn = [_num(v) for v in gv], [_num(v) for v in bv]
            if any(n is None for n in gn + bn):
                continue
            if max(gn) < min(bn):                             # type: ignore[type-var]
                target = gv[gn.index(max(gn))]                # type: ignore[type-var]
            elif min(gn) > max(bn):                           # type: ignore[type-var]
                target = gv[gn.index(min(gn))]                # type: ignore[type-var]
            else:
                continue
        else:
            if set(gv) & set(bv):
                continue
            target = max(set(gv), key=lambda v: (gv.count(v), max(p.when for p, x in g if x == v)))
        out.append((key, target, bv, gv))
    return out


def analyse_group(filament: str, prints: list[PrintEvidence], reach: Reach, locks: Iterable[str] = ()) -> GroupResult:
    """``prints`` are this printer's prints on ONE filament, any order."""
    prints = sorted(prints, key=lambda p: p.when, reverse=True)
    withset = [p for p in prints if p.settings]
    good = [p for p in withset if p.verdict == "good"]
    bad = [p for p in withset if p.verdict == "bad"]
    res = GroupResult(filament, sum(p.verdict == "good" for p in prints), sum(p.verdict == "bad" for p in prints),
                      sum(p.verdict == "unknown" for p in prints), sum(not p.settings for p in prints), "", "")
    n_bad_any = res.bad
    if n_bad_any == 0:
        res.status, res.reason = "no_failures", (f"None of your {filament} prints on this printer is recorded as bad, "
                                                 "so there is nothing here to tune from.")
        return res
    if len(bad) < MIN_BAD or len(good) < MIN_GOOD:
        missing = []
        if len(bad) < MIN_BAD:
            missing.append(f"{len(bad)} bad {filament} print{'s' if len(bad) != 1 else ''} with recorded settings "
                           f"(I need at least {MIN_BAD})")
        if len(good) < MIN_GOOD:
            missing.append(f"{len(good)} good one{'s' if len(good) != 1 else ''} (I need at least {MIN_GOOD})")
        extra = (f" {res.no_settings} other {filament} print{'s' if res.no_settings != 1 else ''} have no settings "
                 "recorded, so they cannot be compared." if res.no_settings else "")
        res.status, res.reason = "not_enough_evidence", ("I do not have enough prints on this filament to say. I have "
                                                         + " and ".join(missing) + "." + extra)
        return res
    early = [p for p in bad if p.last_layer is not None and p.last_layer <= EARLY_LAYER]
    if len(early) >= MIN_BAD and len(early) * 2 >= len(bad):
        res.observations.append(
            f"{len(early)} of your {len(bad)} bad {filament} prints ended by layer {EARLY_LAYER}. That points at the "
            "start of the print (the bed, the first layer) more than at settings used later. A setting change may not "
            "help; anything to do with the printer itself has to go through the printer controls, which check what "
            "the printer is doing and ask you first.")
    seps = _separators(good, bad, reach)
    if len(seps) > MAX_ATTRIBUTABLE:
        res.status = "confounded"
        res.reason = (f"{len(seps)} settings differ between your good and bad {filament} prints, all at once, which "
                      "usually means a different profile was used. I cannot tell which of them mattered, so I am not "
                      "going to pick one.")
        return res
    current = prints[0].settings or {}
    # Newest print with settings is "what you use now". A setting already at or past the good value needs no change.
    keep = []
    for key, target, bv, gv in seps:
        now = _raw(current.get(key)) if current else None
        d = reach._def(key)
        if now is not None and now == target:
            continue
        if now is not None and d.type in _NUMERIC and _num(now) is not None and _num(target) is not None:
            tn, gn, bn = _num(target), [_num(v) for v in gv], [_num(v) for v in bv]
            if (max(gn) < min(bn) and _num(now) <= tn) or (min(gn) > max(bn) and _num(now) >= tn):  # type: ignore[type-var]
                continue
        keep.append((key, target, bv, gv, now))
    if not keep:
        res.status = "nothing_to_change" if seps else "confounded"
        res.reason = ("Your most recent settings already match the ones that worked." if seps else
                      "Your bad and good prints do not differ in any one setting I can point to, so the evidence does "
                      "not say what to change.")
        return res
    together = len(seps) > 1
    proposals = []
    was = {k: now for k, _t, _b, _g, now in keep}
    for key, target, bv, gv, now in keep:
        d = reach._def(key)
        label = d.label or key
        why = (f"{len(bad)} of your {filament} prints went badly and {len(good)} went well. The bad ones had {label} "
               f"at {_describe(bv)}; the good ones had it at {_describe(gv)}. {target} is the value nearest the bad "
               f"ones that has worked on this printer, so far."
               + (" This and the other settings listed changed together, so I cannot tell which of them mattered; "
                  "try them together." if together else ""))
        proposals.append(plan_mod.Proposal(key, target, why))
    labels = {k: (reach._def(k).label or k) for k, *_ in keep}
    ok, refused = reach.check_proposals(proposals, locks, labels=labels, require_why=True, current=current)
    res.refused = refused
    for p in ok:
        res.changes.append(Change(p.key, labels[p.key], str(p.value), was[p.key], p.why,
                                  tuple(x.attempt_id for x in bad), tuple(x.attempt_id for x in good)))
    if res.changes:
        res.status = "proposals"
        res.reason = (f"Your {filament} prints on this printer: {len(bad)} bad, {len(good)} good. "
                      f"{len(res.changes)} setting{'s' if len(res.changes) != 1 else ''} to try.")
    else:
        res.status, res.reason = "nothing_to_change", ("The settings that separate your good prints from your bad ones "
                                                       "are locked or cannot be changed by the assistant.")
    return res


def analyse(evidence: list[PrintEvidence], reach: Reach, *, filament: str | None = None,
            locks: Iterable[str] = ()) -> list[GroupResult]:
    """One result per filament type (or just the one asked for). Mixed-material prints belong to no group."""
    groups: dict[str, list[PrintEvidence]] = {}
    for p in evidence:
        if p.filament:
            groups.setdefault(p.filament, []).append(p)
    if filament:
        f = filament.strip().upper()
        return [analyse_group(f, groups.get(f, []), reach, locks)] if groups.get(f) else [
            GroupResult(f, 0, 0, 0, 0, "not_enough_evidence",
                        f"I have no recorded {f} prints on this printer, so I cannot tune for it.")]
    return [analyse_group(f, ps, reach, locks) for f, ps in sorted(groups.items())]


# ------------------------------------------------------------------------------------------------ as a tool
NEXT_STEP = ("Nothing has been changed and nothing was sent to the printer. These are proposals for the NEXT slice. "
             "Show the customer each change with its reason; if they agree, slice with exactly those changes (the "
             "slice flow shows a plan card and nothing is kept unless they use it). A running print is not touched.")


def _tell(groups: list[GroupResult]) -> str:
    if not groups:
        return "I have no print history for this printer yet, so there is nothing to tune from."
    n = sum(len(g.changes) for g in groups)
    if n:
        return f"I found {n} setting{'s' if n != 1 else ''} to try, from your own prints. Nothing has been changed."
    return " ".join(g.reason for g in groups)


async def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    source: EvidenceSource | None = ctx.extra.get("tuning_evidence")
    reach: Reach | None = ctx.extra.get("reach")
    pid = (ctx.printer or {}).get("id")
    if not pid:
        return ToolResult(False, "I need to know which printer to tune. Pick one first.")
    if source is None or reach is None or not reach.ready:
        return ToolResult(False, "This hub cannot read its print history or the slicer's settings list right now, so "
                                 "it cannot tune anything. Nothing was changed.")
    limit = min(int(args.get("max_prints", MAX_PRINTS)), MAX_PRINTS)
    evidence = [e for e in source.prints(str(pid), limit) if e.printer_id == str(pid)]
    if not evidence:
        return ToolResult(True, _tell([]), {"status": "no_history", "applied": False, "commands_sent": [],
                                            "proposals": [], "groups": []})
    groups = analyse(evidence, reach, filament=args.get("filament"), locks=args.get("locked", []))
    changes = [c for g in groups for c in g.changes]
    status = "proposals" if changes else (groups[0].status if len(groups) == 1 else "no_clear_cause")
    data = {"status": status, "printer": str(pid), "applied": False, "commands_sent": [], "needs_customer_yes": True,
            "groups": [g.to_dict() for g in groups], "proposals": [c.to_dict() for c in changes],
            "refused": [r.to_dict() for g in groups for r in g.refused],
            "observations": [o for g in groups for o in g.observations], "next_step": NEXT_STEP}
    # ``shown`` is True only for something that PASSED its checks: every proposal went through Reach.check_proposals.
    return ToolResult(True, _tell(groups), data, shown=bool(changes))


TOOL = Tool(
    name="tune_printer",
    summary=("Suggest slicer setting changes for the selected printer, from how its own past prints turned out. Use it "
             "when the customer asks how to improve their prints, why prints on this printer keep failing, or to tune a "
             "filament. It reads this printer's history and proposes only what the history supports, or says it does "
             "not have enough. It changes nothing and sends nothing to the printer; the customer must agree to each "
             "change before it is sliced."),
    input_schema={"type": "object",
                  "properties": {"filament": {"type": "string"},
                                 "locked": {"type": "array"},
                                 "max_prints": {"type": "integer"}},
                  "required": []},
    run=_run, reaches_screen=True)


def register_into(registry: Any) -> None:
    registry.register(TOOL)
