"""MEASURED versus INFERRED, as a data shape rather than a sentence in a prompt.

WHY THIS FILE EXISTS. Ledger section W, the worked example: a 2-minute sample said the print would finish at
06:06, a 4-minute sample said 08:10, and the optimistic number was relayed to the user as if it were a finding.
Six different ETAs for one print in one night. The standing rule is that a hypothesis relayed as a fact IS a false claim, and
the brief for this route is explicit that the distinction must live "in the output shape, not in the prompt
alone".

SO THE MODEL CANNOT MINT A MEASUREMENT. Only a tool can. Every tool returns ``Observation`` rows the hub
itself wrote -- the value, how it was obtained, when, and over what window -- and each gets a short ``ref``
(``o1``, ``o2``, ...). The model's answer carries ``findings``, and a finding that says ``measured`` must
cite the refs it rests on. ``ground()`` then CHECKS that: a finding citing nothing, or citing a ref no tool
produced, is DEMOTED to ``inferred`` and carries a note saying so. It is never dropped -- an inference is
useful and is allowed to be wrong; a guess wearing the word "measured" is not.

THE RATE RULE IS SEPARATE AND STRICTER. A claim about a rate, a finish time or "will it make it" is the
exact shape that went wrong, and the honest version has to say how long it watched. A finding of that shape
is demoted unless at least one cited observation carries a ``window_s``. "Say how long it watched" becomes
a property of the data, so an answer that cannot say it cannot claim it.

THREAT MODEL (the review bar): this stops the ACCIDENT of a sincere model over-reading its own evidence. It
is not evasion-proof -- a model that writes "the nozzle is at 230" as prose in ``text`` is not citing
anything and nothing here can stop it. What it does stop is the structured claim the phone renders with a
"measured" badge, which is the one the customer would believe.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

MEASURED = "measured"
INFERRED = "inferred"
# A third verdict, and the strongest of the three, because it needs no weighing of sources at all.
IMPOSSIBLE = "impossible"

MAX_CLAIM = 400
MAX_NOTE = 300
MAX_FINDINGS = 20

# Said to the model, and used by `ground` only as the note on a demotion.
DEMOTED_NO_SOURCE = ("Called a measurement but cited nothing the hub measured, so it is recorded as an "
                     "inference.")
DEMOTED_UNKNOWN_REF = ("Called a measurement but cited something that was never measured in this "
                       "conversation, so it is recorded as an inference.")
DEMOTED_NO_INSTRUMENT = ("This is a claim about a rate or a finish time and nothing it cites names the "
                         "instrument it came from, so neither its accuracy nor its source can be "
                         "checked. It is recorded as an inference.")
DEMOTED_NO_WINDOW = ("This is a claim about a rate or a finish time, and nothing it cites says how long "
                     "was watched, so it is recorded as an inference.")
DEMOTED_SHORT_WINDOW = ("This is a claim about a rate or a finish time, and the measurement behind it "
                        "watched for less than {need:.0f} seconds, so it is recorded as an inference. "
                        "A two-minute sample and a four-minute sample of the same print once gave "
                        "finish times two hours apart.")
UNCHECKED_BUDGET = ("I could not check this against a measured quantity, so it is not confirmed to be "
                    "arithmetically possible -- only unrefuted.")

# The shortest window that may back a rate or finish-time claim. It MUST match
# `printer_tools.MIN_WINDOW_S`, and a test asserts that, but it is restated here rather than imported:
# `facts` is the leaf module and importing the tools into it would make a cycle. A reviewer found the
# hole this closes -- `_measure_progress` breaks out of its loop on a driver error mid-window and
# reports whatever it watched, so a 12-second window could arrive stamped and back a finish time.
MIN_CREDIBLE_WINDOW_S = 120.0

# A claim of this shape is about a RATE or a TIME, which is the family that cost six wrong ETAs.
#
# TWO PATTERNS, AND THAT IS THE WHOLE LESSON OF GETTING THIS WRONG TWICE IN A ROW.
#
# First it was too NARROW, and a reviewer measured it: "done in about 3 hours", "ready by morning",
# "complete around 6am" and "needs 4 more hours" all came back False, so an instant instrument read
# could back any of them as a measurement. Those are the six-wrong-ETAs claim in other words.
#
# Then the fix was too BROAD -- `done` was added as a bare word, and "about 40% done" became a
# finish-time claim. That is a plain progress statement, honestly backed by an instrument with a known
# error, and demoting it is the same confident wrongness pointed the other way. It cost a real
# measurement its badge, which is NOT the cheap direction after all: an assistant that will not stand
# behind its own measurements is no more use than one that overstates them.
#
# So: a claim counts if it uses a rate or finishing WORD, or if it names a TIME QUANTITY. "40% done"
# does neither. "done in 3 hours" names one. The distinguishing feature is a duration or a clock time,
# never the word "done" on its own.
_RATE_WORDS = re.compile(
    r"\b(finish(es|ed|ing)?|eta|rate|per hour|/h|%/h|mm/s|speed|faster|slower|sooner|by \d|remaining|"
    r"will (?:it |he |she |they )?(?:make|hit|miss)|on track|ahead of|behind|left to go|time left)\b",
    re.I)
_TIME_QTY = re.compile(
    r"(\b\d+(?:\.\d+)?\s*(?:h|hrs?|hours?|m|mins?|minutes?)\b"      # "3 hours", "40 minutes", "90m"
    r"|\b\d+\b[^.;]{0,14}?\b(?:hours?|hrs?|minutes?|mins?)\b"       # "4 more hours", "a further 2 hrs"
    r"|\b\d{1,2}[:.]\d{2}\b"                                        # "08:10"
    r"|\b\d{1,2}\s*(?:am|pm)\b"                                     # "6am"
    r"|o'?clock"
    r"|\bovernight\b"
    r"|\bby (?:morning|lunch|lunchtime|tonight|midnight|tomorrow|then|the morning)\b)", re.I)


def is_rate_claim(claim: str) -> bool:
    c = claim or ""
    return bool(_RATE_WORDS.search(c) or _TIME_QTY.search(c))


# ---- CONSERVATION LAWS: falsifying an answer rather than only reasoning towards one ----------------------
# Written, from the worst measurement failure of the night. Six finish times were given for one print, then
# corrected twice more, and the last correction reversed the central claim: layer count had been called the honest
# unit for that plate, and the per-layer costs proved it was not -- layer 84 took 12.3 minutes and 1.71% of the
# file, layer 85 took 13.1 and 1.80%, against a 6.6-minute average. A six-fold spread across forty identical parts.
#
# WHAT SETTLED IT WAS NOT BETTER JUDGEMENT. It was arithmetic. About a quarter of the file remained, and
# twenty-nine layers at 1.8% each needs twice that. The layer-based answers were therefore not merely less
# accurate, they were IMPOSSIBLE, and nothing had to be weighed to see it.
#
# So a budget is a quantity that CANNOT be exceeded, measured by the hub. A finding may state what it
# implies, and `ground` refuses to publish one that spends more of a budget than exists: the basis becomes
# `impossible` and the note NAMES the quantity it contradicts. The model does not perform the check and
# cannot wave it through -- it states the implication, the hub does the comparison.
#
# NO FALSE POSITIVES BY CONSTRUCTION: a finding that states no implication, or names a budget the hub does
# not hold, is left exactly as it was. Silence is not a verdict here. That matters, because an over-eager
# impossibility claim would be the same disease in a new coat.
# ---- NAME THE SOURCE, AND ITS MEASURED ERROR ------------------------------------------------------------
# Added from a failure that is worth recording in full, because it is the same mistake as the six ETAs wearing a
# different hat. The conclusion reached from the live print was that the hub's progress source was WORSE than byte
# position, and that conclusion was one sentence away from reaching the user. Then 229 real mid-print instants were
# measured against each run's own `print_duration`:
#
#   the slicer's raw remaining-minutes   median 0.27%   p90 0.38%
#   the slicer's M73 time-percent        median 1.35%   p90 3.24%   <- what the hub actually uses
#   byte position                        median 1.92%   p90 2.97%
#   layer count, recent rate             median 9.30%   p90 12.63%
#
# The incumbent was the BETTER instrument and the comparison had been made backwards: two POSITION
# measures agreeing with each other says nothing about which of them tracks TIME.
#
# So a number on its own is not auditable. "About 09:40" and "about 09:40, from the slicer's own estimate, which is
# within half a percent on this printer" are different sentences, and only the second can be checked by the user or
# by anyone else. `Observation` therefore carries the source, and the source carries its measured error -- they
# travel together, so the model cannot report the number and drop the part that makes it checkable.
@dataclass(frozen=True)
class Source:
    name: str
    about: str                      # plain words, for the sentence the customer reads
    median_error_pct: float
    p90_error_pct: float
    caveat: str = ""


# THE MEASUREMENT ABOVE, as data. `n` is stated so a later reader can see how much it rests on.
SOURCE_SAMPLE_N = 229
SOURCES: dict[str, Source] = {
    "slicer_remaining_minutes": Source(
        "slicer_remaining_minutes", "the slicer's own remaining-time figure", 0.27, 0.38),
    "slicer_time_percent": Source(
        "slicer_time_percent", "the slicer's time-percent marker (M73)", 1.35, 3.24,
        # THE OBSERVABILITY GAP, stated rather than papered over, and there are TWO routes to it:
        # the hub's own fallback to `virtual_sdcard.progress` when `display_status` carries nothing,
        # and Klipper mirroring the byte position into `display_status` for a file with no M73. Either
        # way the number looks identical from outside, so a figure from this field is the 1.35%
        # instrument or the 1.92% one and the hub cannot say which. Quoting 1.35% would be claiming the
        # better of two instruments without knowing which was read.
        "For a file with no M73 marker this figure is the byte position instead -- both because "
        "Klipper mirrors it into the same field and because the hub falls back to it -- and nothing "
        "tells the two apart, so the real error may be the byte-position figure."),
    "byte_position": Source(
        "byte_position", "how far through the file the printer has read", 1.92, 2.97),
    "layer_rate": Source(
        "layer_rate", "layers done so far and the recent rate", 9.30, 12.63,
        "Layers are not equal: on one real 40-part plate two consecutive layers cost 1.71% and 1.80% of "
        "the file against a 6.6-minute average, a six-fold spread. This is the worst of the four."),
    "measured_here": Source(
        "measured_here", "progress watched directly over a stated window", 0.0, 0.0,
        "The error figure is not applicable: this is not an instrument reading, it is the change this "
        "hub watched happen. Its honesty comes from the window length, not from a calibration."),
}


@dataclass(frozen=True)
class Budget:
    """A measured quantity that cannot be exceeded."""
    name: str                       # the key a finding's `implies` names, e.g. "file_remaining_pct"
    remaining: float
    unit: str                       # plain words, for the sentence shown to the customer
    how: str
    at: float

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "remaining": round(self.remaining, 3), "unit": self.unit,
                "how": self.how, "at": round(self.at, 1)}


def exceeds(implies: Any, budgets: dict[str, Budget]) -> str | None:
    """-> the sentence naming the contradiction, or None.

    `implies` is `{"budget": name, "amount": number}` -- what the claim would have to spend. None is
    returned for anything unstated, unparseable or about a budget the hub does not hold, because an
    unchecked claim is not a refuted one.
    """
    if not isinstance(implies, dict):
        return None
    b = budgets.get(implies.get("budget")) if isinstance(implies.get("budget"), str) else None
    if b is None:
        return None
    amount = implies.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        return None
    amount = float(amount)
    if amount != amount or abs(amount) == float("inf") or amount <= b.remaining:
        return None
    return (f"That cannot be right. It needs {amount:g} {b.unit} and only {b.remaining:g} {b.unit} "
            f"remain ({b.how}). The answer contradicts a quantity that cannot be exceeded, so it is wrong "
            f"however it was worked out.")


@dataclass(frozen=True)
class Observation:
    """One thing the HUB measured. Constructed only by a tool, never from model output."""
    ref: str
    what: str                      # plain words, for the customer
    value: Any
    how: str                       # how it was obtained, e.g. "read from the printer's status"
    at: float                      # epoch seconds
    window_s: float | None = None  # how long it was watched; None for an instant read
    source: str | None = None      # a key in SOURCES, for anything read off an instrument

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"ref": self.ref, "what": self.what, "value": self.value, "how": self.how,
                             "at": round(self.at, 1)}
        if self.window_s is not None:
            d["watched_for_s"] = round(self.window_s, 1)
        # THE NUMBER AND ITS ERROR TRAVEL TOGETHER. Not two fields the model may quote one of: the
        # error is attached here, from the table, so there is no version of this row that carries the
        # figure without what is known about how wrong it can be.
        s = SOURCES.get(self.source or "")
        if s is not None:
            d["source"] = s.name
            d["source_is"] = s.about
            d["typical_error_pct"] = s.median_error_pct
            d["worst_error_pct"] = s.p90_error_pct
            d["error_measured_over_n_instants"] = SOURCE_SAMPLE_N
            if s.caveat:
                d["source_caveat"] = s.caveat
        elif self.source:
            # A source the table does not know. Said plainly rather than dropped: "I do not have an
            # error figure for this" is useful, and silently omitting it would read as "no error".
            d["source"] = self.source
            d["typical_error_pct"] = None
            d["source_caveat"] = ("This hub has no measured error for that source, so treat the figure "
                                  "as unverified and say so.")
        return d


@dataclass
class Finding:
    claim: str
    basis: str                      # MEASURED | INFERRED | IMPOSSIBLE
    refs: list[str] = field(default_factory=list)
    note: str = ""                  # written by the HUB on a demotion, never by the model
    sources: list[str] = field(default_factory=list)   # the instruments behind it, from the cited rows

    def says_source(self) -> str:
        """The phrase the phone can put after the number: what it came from and how wrong that gets.

        Built from the SOURCES table rather than from anything the model wrote, so a finding cannot be
        published with a flattering error figure it made up.
        """
        parts = []
        for name in self.sources:
            s = SOURCES.get(name)
            if s is None:
                continue
            if s.name == "measured_here":
                parts.append(s.about)
            else:
                parts.append(f"{s.about}, typically within {s.median_error_pct:g}% "
                             f"(worst {s.p90_error_pct:g}% over {SOURCE_SAMPLE_N} readings)")
        return "; ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        d = {"claim": self.claim, "basis": self.basis, "from": list(self.refs)}
        if self.sources:
            d["sources"] = list(self.sources)
            said = self.says_source()
            if said:
                d["from_what"] = said
        if self.note:
            d["note"] = self.note
        return d


class Observer:
    """Hands out refs in order, so a ref is unique within one conversation and short enough to cite."""

    def __init__(self, start: int = 0, clock: Any = time.time) -> None:
        self._n = start
        self._clock = clock
        self.rows: list[Observation] = []

    def add(self, what: str, value: Any, how: str, *, window_s: float | None = None,
            source: str | None = None) -> Observation:
        self._n += 1
        o = Observation(f"o{self._n}", what, value, how, self._clock(), window_s, source)
        self.rows.append(o)
        return o

    def refs(self) -> dict[str, Observation]:
        return {o.ref: o for o in self.rows}

    def to_list(self) -> list[dict[str, Any]]:
        return [o.to_dict() for o in self.rows]


def _text(v: Any, cap: int) -> str:
    return v.strip()[:cap] if isinstance(v, str) else ""


def ground(raw: Any, known: dict[str, Observation],
           budgets: dict[str, Budget] | None = None) -> list[Finding]:
    """Model output -> findings the hub is willing to stand behind the BASIS of.

    Nothing is dropped for being wrong: a claim stays a claim. What is corrected is the WORD on it.
    The budget check runs FIRST and outranks everything, because an impossible claim does not become
    truer for having been measured -- and on the night this was written, the measured-looking answers
    were the wrong ones.
    """
    out: list[Finding] = []
    budgets = budgets or {}
    if not isinstance(raw, list):
        return out
    for item in raw[:MAX_FINDINGS]:
        if not isinstance(item, dict):
            continue
        claim = _text(item.get("claim"), MAX_CLAIM)
        if not claim:
            continue
        refs = [r for r in (item.get("from") or []) if isinstance(r, str)][:8]
        broke = exceeds(item.get("implies"), budgets)
        if broke:
            out.append(Finding(claim, IMPOSSIBLE, refs, broke))
            continue
        # A claim that STATED an implication the hub could not check is unrefuted, not confirmed, and the
        # phone must be able to tell those apart. A reviewer's point: without this, "checked and fine"
        # and "I had no budget to check against" look identical, which is a silent fail-open.
        unchecked = UNCHECKED_BUDGET if (isinstance(item.get("implies"), dict)
                                         and not exceeds(item.get("implies"), budgets)
                                         and str((item.get("implies") or {}).get("budget"))
                                         not in budgets) else ""
        wants_measured = _text(item.get("basis"), 16).lower() == MEASURED
        if not wants_measured:
            out.append(Finding(claim, INFERRED, refs, unchecked))
            continue
        cited = [known[r] for r in refs if r in known]
        windows = [o.window_s for o in cited if o.window_s]
        if not refs:
            out.append(Finding(claim, INFERRED, refs, _join(DEMOTED_NO_SOURCE, unchecked)))
        elif not cited:
            out.append(Finding(claim, INFERRED, refs, _join(DEMOTED_UNKNOWN_REF, unchecked)))
        elif is_rate_claim(claim) and not windows:
            out.append(Finding(claim, INFERRED, refs, _join(DEMOTED_NO_WINDOW, unchecked)))
        elif is_rate_claim(claim) and max(windows) < MIN_CREDIBLE_WINDOW_S:
            out.append(Finding(claim, INFERRED, refs,
                               _join(DEMOTED_SHORT_WINDOW.format(need=MIN_CREDIBLE_WINDOW_S),
                                     unchecked)))
        elif is_rate_claim(claim) and not any(o.source for o in cited):
            # A time or rate figure whose INSTRUMENT is not named cannot be audited, by the user or by anyone.
            # This is the 229-instant lesson: the number was never the problem, the missing "from what, and how
            # wrong is that" was. Only the rate family is held to it, because that is the family where picking
            # the wrong instrument cost an hour of claimed finish time.
            out.append(Finding(claim, INFERRED, refs, _join(DEMOTED_NO_INSTRUMENT, unchecked)))
        else:
            out.append(Finding(claim, MEASURED, [o.ref for o in cited], unchecked,
                               sources=sorted({o.source for o in cited if o.source})))
    return out


def _join(*parts: str) -> str:
    return " ".join(p for p in parts if p)
