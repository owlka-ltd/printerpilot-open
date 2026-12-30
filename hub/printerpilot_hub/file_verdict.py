"""One plain sentence per file about whether it is the good one. Pure: no disk, no ledger, no network.

He picked the wrong paddle off a list of near-identical names and printed it (``Blocky_Paddle_FUSED_v2``,
``Blocky_Paddle_ONE_PIECE``, ``25x_..._v3_4mmHole_...``, ``25x_..._v4_CLOSEDTOP_..._USE_THIS``) and ended up typing
``USE_THIS`` into a file name by hand. The hub already knows far more about each file than its name: which printer it was
sliced for, when, whether it was ever printed and how that went. This module turns those facts into sentences, so that the
obviously-right file is obviously right without anyone parsing a version suffix.

THE THREE RULES THIS MODULE IS BUILT AROUND, in the order they bite:

1. NEVER GUESS. A sentence is produced only from a fact somebody recorded. If we do not know whether a file is good,
   it gets NO verdict at all (``None``) and the row says nothing, because a sentence like "probably fine" is
   confidence we do not have. Concretely:
     * how a print ended comes from the printer's own end state or the customer's own answer, never from a file
       name; an ``offline`` or missing end state is "the app did not see how it ended", never "failed" and never
       "worked";
     * "newer version" needs BOTH an explicit version number in two names AND the higher number having the later
       change date. A file that disagrees with its own name (v4 older on disk than v3) gets no claim in either
       direction;
     * two files with the same version number are a tie and a tie is not a newest;
     * "Newer slice" needs the same printer, the same customer-typed name (minus what the slicer added), the same tallest
       point AND about the same filament weight, and then compares only the slicer's own banner times (which carry no time
       zone) with each other. On the real folder a 27-minute test and a 10-hour plate of one model share a name and
       a height, and weigh 11 g against 288 g: the weight is what keeps them apart.
2. NEVER HIDE. This module adds a sentence to every file it can; it removes nothing and orders nothing. A file that
   is the older version, or cannot be printed on any of his printers, is still in the list and still openable;
   the sentence tells him where the better one is.
3. EVERY BAD SENTENCE NAMES A WAY FORWARD (``fix``). "None of your printers can print this" is a dead end; "make one for
   your printer from the original model" is a route. The rule: it is THEIR printer, never "computer says no".

WHAT A "VERSION" IS, because that is the one place a name is read. A name is split on spaces, underscores, dashes and
brackets. The first token shaped like ``v3`` or ``v1.2`` is its version; the tokens BEFORE it (minus quantity words
like ``25x`` or ``20up``) are its base. Two files are versions of one model only when they are the same KIND of file
(sliced G-code against sliced G-code, project against project) and have the same non-empty base. Everything after the
version token is decoration (``4mmHole``, ``CLOSEDTOP``, ``USE_THIS``) and is deliberately ignored: it cannot make
two models the same, and it cannot make them different either, which is the point. The honest cost is that
``Paddle_FUSED_v2`` and ``Paddle_ONE_PIECE`` are not linked, because nothing in either name says they are one model.

THREAT MODEL: ordinary mistakes. A customer who names two unrelated models ``Box_v1`` and ``Box_v2`` gets a
"newer version" note on the first; that is the accepted cost of reading version numbers at all, and it is a sentence,
not an action.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone, tzinfo
from typing import Any

from .file_facts import FileFacts
from .slicer.profiles import _norm, identity_names

GOOD, WARN, BAD, INFO = "good", "warn", "bad", "info"

# How far apart two slice times must be before one counts as newer. Two slices a few seconds apart are one
# sitting, and the banner has one-second resolution.
SLICE_GAP_S = 60

_EXT = re.compile(r"\.(?:gcode|gco|gc|3mf|stl|step|stp|obj)", re.I)
_SPLIT = re.compile(r"[\s_\-+()\[\]]+")
_VERSION = re.compile(r"^v(\d+(?:\.\d+)*)$", re.I)
_QUANTITY = re.compile(r"^(?:\d+x|x\d+|\d+up)$", re.I)


# ----------------------------------------------------------------------------------------------- print outcomes
def job_stem(path: str | None) -> str:
    """A printer file or job name without folder or print-file extension, lower case: `/cache/Dragon.gcode.3mf` ->
    `dragon`. A Bambu names its job without the `.3mf`, and a Klipper list and job can differ by folder."""
    last = str(path or "").rsplit("/", 1)[-1].lower()
    for ext in (".gcode.3mf", ".3mf", ".gcode", ".gco", ".gc"):
        if last.endswith(ext):
            return last[: -len(ext)]
    return last


def classify_print(rec: dict[str, Any]) -> dict[str, Any]:
    """What one ledger row says about how the print went: ``{"kind": success|partial|failed|cancelled|unknown,
    "layer": int|None}``.

    The customer's or the hub's attributed ``outcome`` wins when it says anything; it is the answer to "how was
    this print?" and may correct the printer's raw end state (a print the printer called cancelled that the
    customer says was fine). Where it says ``unknown`` or nothing, the PRINTER'S own end state is used: ``complete``
    worked, ``error`` failed, ``cancelled`` was cancelled. Anything else (``offline``, ``printing``, ``idle``, no
    end state at all) is ``unknown``. That is an answer, not a gap: "the app lost the printer" must not be turned
    into either a pass or a fail.

    The layer is the last layer the hub SAW, which is where the print had got to, and not a diagnosis.
    """
    outcome = rec.get("outcome")
    end = rec.get("end_state")
    kind = "unknown"
    if outcome in ("success",):
        kind = "success"
    elif outcome == "partial":
        kind = "partial"
    elif outcome == "failed":
        kind = "failed"
    elif outcome in ("cancelled_by_user", "cancelled_by_printer"):
        kind = "cancelled"
    elif end == "complete":
        kind = "success"
    elif end == "error":
        kind = "failed"
    elif end == "cancelled":
        kind = "cancelled"
    layer = None
    for k in ("failed_at_layer", "last_layer"):
        v = rec.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            layer = int(v)
            break
    return {"kind": kind, "layer": layer if kind in ("failed", "cancelled", "partial") else None}


def _day(when: str, now: datetime, tz: tzinfo | None) -> str:
    try:
        d = datetime.strptime(when[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return "an earlier date"
    d = d.astimezone(tz) if tz is not None else d.astimezone()
    out = f"{d.day} {d.strftime('%b')}"
    ref = now.astimezone(tz) if tz is not None else now.astimezone()
    return out if d.year == ref.year else f"{out} {d.year}"


def _duration(seconds: int) -> str:
    m = max(1, round(seconds / 60))
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h >= 48:
        return f"{h // 24} d {h % 24} h"
    return f"{h} h {m} min" if m else f"{h} h"


# --------------------------------------------------------------------------------------------------- versions
def split_version(name: str) -> tuple[str, tuple[int, ...]] | None:
    """``(base, version)`` for a name that carries an explicit version number, else None.

    ``25x_Paddle_FUSED_v3_4mm_hole.3mf`` -> ``("paddle fused", (3,))``. The tokens before the first ``vN`` are the
    base, quantity words dropped, lower-cased. No version token, or an empty base, is None: such a file is not
    placed in any family.
    """
    tokens = [t for t in _SPLIT.split(_EXT.sub("", name)) if t]
    base: list[str] = []
    for t in tokens:
        m = _VERSION.match(t)
        if m:
            if not base:
                return None
            return " ".join(base).lower(), tuple(int(x) for x in m.group(1).split("."))
        if _QUANTITY.match(t):
            continue
        base.append(t)
    return None


def _label(v: tuple[int, ...]) -> str:
    return "v" + ".".join(str(x) for x in v)


def _fact(kind: str, text: str, tone: str, weight: int, fix: str = "") -> dict[str, Any]:
    f: dict[str, Any] = {"kind": kind, "text": text, "tone": tone, "weight": weight}
    if fix:
        f["fix"] = fix
    return f


# --------------------------------------------------------------------------------------------------- the build
def build_verdicts(items: list[dict[str, Any]], facts: dict[str, FileFacts], prints: dict[str, list[dict[str, Any]]],
                   printers: list[dict[str, Any]], fits: dict[str, dict[str, Any]] | None = None, *,
                   now: datetime | None = None, tz: tzinfo | None = None,
                   this_printer: dict[str, Any] | None = None,
                   printing_now: str | None = None) -> dict[str, dict[str, Any] | None]:
    """``{file name: verdict or None}`` for every item.

    ``items`` are the folder listing's rows (``name``, ``kind``, ``modified``); ``facts`` what each file says about
    itself (``file_facts``); ``prints`` the ledger rows attributed to each name (``last_printed.attribute_all``);
    ``printers`` the paired printers (``id``, ``name``, ``brand``, ``model``, ``family``); ``fits`` an optional
    ``filament.fit`` answer per name.

    ``this_printer`` is set when the list being annotated is ONE printer's own file list (the files stored on it). The
    question is then "is this file for THIS machine", so a file sliced for another model is told so ("it will not
    print here as it is") rather than "none of your printers", and a file sliced for this one says nothing about it:
    being on this printer already says that.

    A verdict is ``{"headline", "tone", "best", "facts": [{kind, text, tone, fix?}]}``; ``None`` means nothing is
    known that is worth saying.
    """
    now = now or datetime.now(timezone.utc)
    fits = fits or {}
    # THE FILE ON THE PRINTER RIGHT NOW. `printing_now` is the job file of THIS printer while it is printing or paused
    # (a printer's own list only). Its newest ledger row is the run in progress, which has no end yet, so it read
    # "Printed ... but the app did not see how it ended" on the Macaroon file while it was printing. It says "Printing
    # now" instead, and only FINISHED runs count as history.
    live = job_stem(printing_now) if printing_now else ""
    by_name = {i["name"]: i for i in items}
    acc: dict[str, list[dict[str, Any]]] = {n: [] for n in by_name}
    best: dict[str, bool] = {n: False for n in by_name}

    owned = [(p, identity_names(p)) for p in printers]

    def owners_of(model: str) -> list[dict[str, Any]]:
        n = _norm(model)
        return [p for p, names in owned if n and n in names]

    # --- which printer, and whether it is his
    if printers:
        for name, it in by_name.items():
            f = facts.get(name)
            if f is None or not f.printer_name:
                continue
            mine = owners_of(f.printer_name)
            if this_printer is not None:
                if f.is_gcode and not any(p is this_printer or p.get("id") == this_printer.get("id") for p in mine):
                    here = str(this_printer.get("name") or this_printer.get("id") or "printer")
                    acc[name].append(_fact(
                        "wrong_printer",
                        f"Sliced for a {f.printer_name}, but this is your {here}, so it will not print here as it is.",
                        BAD, 0, "Slice it again for this printer from the original 3MF or STL of this model."))
            elif f.is_gcode:
                if mine:
                    names = " and ".join(str(p.get("name") or p.get("id")) for p in mine)
                    acc[name].append(_fact("sliced_for", f"Sliced for your {names}.", INFO, 70))
                else:
                    acc[name].append(_fact(
                        "wrong_printer",
                        f"Sliced for a {f.printer_name}, which is not one of your printers, so none of them can "
                        "print this file as it is.", BAD, 0,
                        "Make a version for your printer from the original 3MF or STL of this model."))
            elif it.get("kind") == "3mf" and not mine:
                acc[name].append(_fact(
                    "set_up_for", f"Set up for a {f.printer_name}. PrinterPilot redoes it for your printer when "
                                  "you prepare it.", INFO, 80))

    # --- how it went the last time(s) it was printed
    pnames = {str(p.get("id")): str(p.get("name") or p.get("id")) for p in printers}
    if live:
        for name in by_name:
            if job_stem(name) == live:
                acc[name].append(_fact("printing", "Printing now on this printer.", INFO, -1))
    # NO OUTCOME LINES ON FILES. This used to say "Printed successfully on ...", "Failed ...", or "Printed ... but the app did
    # not see how it ended" under every file that had been printed. Nothing is said about how an earlier print went. The hub
    # still RECORDS every run (time and weight estimates and the Jobs history read the ledger); only the sentence is gone.
    # `prints` is still accepted so callers do not change.

    # --- filament, only when it is a problem
    for name, doc in fits.items():
        if name not in by_name or not isinstance(doc, dict):
            continue
        v = doc.get("verdict")
        text = str(doc.get("headline") or "").strip()
        if v in ("wont_fit", "tight") and text:
            acc[name].append(_fact(
                "filament", text, WARN if v == "wont_fit" else INFO, 20 if v == "wont_fit" else 55,
                "Put a fuller reel on before you start it. The print will still start."))

    # --- grams and time
    for name, f in facts.items():
        if name not in by_name or not f.is_gcode:
            continue
        bits = []
        if f.grams:
            bits.append(f"about {f.grams:.0f} g of filament")
        if f.time_s:
            bits.append(f"about {_duration(f.time_s)}")
        if bits:
            acc[name].append(_fact("numbers", "Takes " + " and ".join(bits) + ".", INFO, 100))

    # --- versions and slices
    _versions(by_name, facts, prints, acc, best, now, tz)
    _slices(by_name, facts, acc, best, now, tz)

    out: dict[str, dict[str, Any] | None] = {}
    for name in by_name:
        fs = sorted(acc[name], key=lambda f: f["weight"])
        if not fs:
            out[name] = None
            continue
        is_best = best[name] and not any(f["tone"] == BAD for f in fs)
        public = [{k: v for k, v in f.items() if k != "weight"} for f in fs]
        out[name] = {"headline": fs[0]["text"], "tone": fs[0]["tone"], "best": is_best, "facts": public}
    return out


def _cls(it: dict[str, Any]) -> str:
    return "sliced" if it.get("kind") == "gcode" else "project"


def _versions(by_name: dict[str, dict[str, Any]], facts: dict[str, FileFacts],
              prints: dict[str, list[dict[str, Any]]], acc: dict[str, list[dict[str, Any]]],
              best: dict[str, bool], now: datetime, tz: tzinfo | None) -> None:
    groups: dict[tuple[str, str], list[tuple[str, tuple[int, ...]]]] = {}
    for name, it in by_name.items():
        sv = split_version(name)
        if sv:
            groups.setdefault((sv[0], _cls(it)), []).append((name, sv[1]))
    for members in groups.values():
        versions = {v for _, v in members}
        if len(versions) < 2:
            continue                        # one version number is not a family: nothing to compare
        top = max(versions)
        # A name that disagrees with the disk is not trusted in either direction: the higher number must also be
        # the later change. (ISO-8601 UTC strings sort as text.)
        top_mod = max(str(by_name[n].get("modified") or "") for n, v in members if v == top)
        low_mod = max((str(by_name[n].get("modified") or "") for n, v in members if v != top), default="")
        if not top_mod or top_mod < low_mod:
            continue
        top_names = [n for n, v in members if v == top]
        for name, v in members:
            if v == top:
                if len(top_names) != 1:
                    continue                # a tie at the top is not a newest
                acc[name].append(_fact("newest", f"Newest version ({_label(top)}) of this model.", GOOD, 30))
                best[name] = True
            else:
                where = f": {top_names[0]}" if len(top_names) == 1 else ""
                acc[name].append(_fact(
                    "older", f"An older version ({_label(v)}). A newer one ({_label(top)}) is in your folder{where}.",
                    WARN, 35,
                    "Use the newer one unless you want this one on purpose. This file is still here if you do."))


_TIME_TOKEN = re.compile(r"^(?:\d+[dhms])+$", re.I)
_LAYER_TOKEN = re.compile(r"^0\.\d+$")
_MATERIALS = {"pla", "petg", "abs", "asa", "tpu", "pc", "pa", "pet", "pva", "hips"}
HEIGHT_TOL_MM = 0.05
WEIGHT_RATIO = 1.25


def slice_stem(name: str, printer_name: str | None) -> str:
    """A G-code file's name with ONLY the parts the slicer or the app wrote removed: the print time (``10h17m``), the
    material (``PLA``), the layer height (``0.2``), the printer's own name (``Sovol SV08 MAX``) and any version
    token. What is left is what the customer typed, so two files with the same stem are two slices of the same thing
    that they named. ``20x`` and ``100x`` are kept: they are the customer's, and a 20-plate and a 100-plate are not
    the same print.
    """
    drop = {t.lower() for t in _SPLIT.split(printer_name or "") if t}
    out = []
    for t in _SPLIT.split(_EXT.sub("", name)):
        tl = t.lower()
        if (not t or tl in drop or tl in _MATERIALS or _TIME_TOKEN.match(t) or _LAYER_TOKEN.match(t)
                or _VERSION.match(t)):
            continue
        out.append(tl)
    return " ".join(out)


def _slices(by_name: dict[str, dict[str, Any]], facts: dict[str, FileFacts], acc: dict[str, list[dict[str, Any]]],
            best: dict[str, bool], now: datetime, tz: tzinfo | None) -> None:
    """Several slices of ONE print for the same printer, told apart by the slicer's own banner time.

    Two G-code files are slices of one print only when ALL of these hold: the same printer, the same customer-typed
    stem (``slice_stem``), the same tallest point (within 0.05 mm) and about the same filament weight
    (``_same_weight``). Height and weight are the evidence that the CONTENT is the same: on the user's folder a
    27-minute test and a 10-hour plate of the same model share a stem AND a height, and differ 25-fold in weight. A
    name on its own is not enough, and that is the whole reason this is not just a name match.

    Files already in a version family are left to ``_versions``, so a file never gets two competing notes.
    """
    groups: dict[tuple[str, str, int], list[str]] = {}
    for name, it in by_name.items():
        f = facts.get(name)
        if it.get("kind") != "gcode" or f is None or f.sliced_at is None or f.height_mm is None \
                or not f.printer_name or split_version(name):
            continue
        stem = slice_stem(name, f.printer_name)
        if len(stem) < 4:
            continue                        # a stem that short matches everything
        groups.setdefault((stem, _norm(f.printer_name), round(f.height_mm / HEIGHT_TOL_MM)), []).append(name)
    for members in groups.values():
        for cluster in _same_weight(members, facts):
            ordered = sorted(cluster, key=lambda n: facts[n].sliced_at or 0.0, reverse=True)
            newest = ordered[0]
            t_new = facts[newest].sliced_at or 0.0
            if t_new - (facts[ordered[1]].sliced_at or 0.0) < SLICE_GAP_S:
                continue                    # two at the same sitting: no newest
            stamp = datetime.fromtimestamp(t_new, tz) if tz is not None else datetime.fromtimestamp(t_new)
            ref = now.astimezone(tz) if tz is not None else now.astimezone()
            when = f"{stamp.day} {stamp.strftime('%b')}" + ("" if stamp.year == ref.year else f" {stamp.year}")
            acc[newest].append(_fact("newest", f"Newest slice of this print (sliced {when}).", GOOD, 31))
            best[newest] = True
            for name in ordered[1:]:
                if t_new - (facts[name].sliced_at or 0.0) >= SLICE_GAP_S:
                    acc[name].append(_fact(
                        "older", f"An older slice of this print. A newer one was made on {when}: {newest}.", WARN, 36,
                        "Use the newer one unless you want this one on purpose. This file is still here if you do."))


def _same_weight(members: list[str], facts: dict[str, FileFacts]) -> list[list[str]]:
    """Split files that share a name and a height into groups that also take about the same filament.

    A 27-minute test and a 10-hour plate of one model share a stem and a height (it is the same model) and are not
    two slices of one print: they weigh 11 g and 288 g. A reslice of the same print with different settings moves
    the weight by a few percent, so within ``WEIGHT_RATIO`` is the evidence that the CONTENT matches. A file that
    does not state its weight cannot be placed and is left out, which means no note rather than a guessed one.
    Greedy by seed, newest first, so the grouping does not depend on dictionary order.
    """
    left = sorted((m for m in members if facts[m].grams), key=lambda n: facts[n].sliced_at or 0.0, reverse=True)
    out: list[list[str]] = []
    while left:
        seed = left.pop(0)
        g = facts[seed].grams or 0.0
        mine = [seed] + [m for m in left if max(g, facts[m].grams or 0.0) / max(min(g, facts[m].grams or 0.0), 1e-9)
                         <= WEIGHT_RATIO]
        left = [m for m in left if m not in mine]
        if len(mine) > 1:
            out.append(mine)
    return out


# ---------------------------------------------------------------------------------------------- filament helper
def fit_candidates(items: list[dict[str, Any]], facts: dict[str, FileFacts], printers: list[dict[str, Any]],
                   limit: int = 24) -> list[tuple[str, dict[str, Any], FileFacts]]:
    """The G-code files whose filament is worth asking the printer about: sliced for a printer he owns, and stating
    how much filament they take. Capped, because each is a question to a live printer's reel records."""
    owned = [(p, identity_names(p)) for p in printers]
    out: list[tuple[str, dict[str, Any], FileFacts]] = []
    for it in items:
        f = facts.get(it["name"])
        if f is None or not f.is_gcode or not f.printer_name or not f.filament_mm:
            continue
        n = _norm(f.printer_name)
        mine = [p for p, names in owned if n in names]
        if len(mine) == 1:                  # two printers of one model: which reel is meant is a guess, so ask none
            out.append((it["name"], mine[0], f))
        if len(out) >= limit:
            break
    return out
