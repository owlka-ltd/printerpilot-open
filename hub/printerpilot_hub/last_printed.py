"""When was this file last printed? Answered from the PRINT LEDGER, by name, because nothing better exists.

WHY THIS IS A NAME MATCH AND NOT A JOIN. The ledger has columns built for exactly this question -- ``model_ref`` and
``gcode_sha256`` (see ``ledger.IDENTITY_FIELDS``, both indexed) -- and on this Mac BOTH ARE NULL ON EVERY ATTEMPT:
162 of 162 and 109 of 109 so the pattern holds as the ledger grows rather than being one unlucky snapshot.
``source`` is NULL too. The only thing any attempt records about what it printed is ``attempt_print.printer_file``:
the name of the file as it sits on the printer. So the only available link between a 3MF in the customer's folder
and a print of it is the name, and this module is that link, kept in one place and pure so it can be tested on its
own.

It is NOT a replacement for the real join. When the adapt and slice paths start writing ``model_ref`` through to
``start_attempt``, a file's prints can be looked up exactly and this heuristic should be demoted to a fallback for
old attempts. Nothing here makes that harder: ``attribute`` takes rows, so a caller can pass exact matches instead.

THREAT MODEL: ordinary mistakes, not an adversary. A customer naming two models "a.3mf" and "a 2.3mf" is ordinary;
a customer crafting a name to steal another file's print history is not something this defends against, and the
only consequence would be a wrong date on a list.

WHAT IT REFUSES TO GUESS, which matters more than what it matches. A printer file is usually the SLICED output and
carries the slicer's decorations: ``10x_Owl_Beacon_U1_5h48m.gcode`` for ``Owl_Beacon.3mf``. So an exact-name rule
finds almost nothing, and a substring rule is needed. But a substring rule run on short names matches everything,
and Bambu's default plate names (``0.15mm layer, 1 walls, 19% infill.3mf``) describe the SETTINGS and name no
model at all. Hence the three guards below: a minimum length for substring matching, "longest wins" so the most
specific name takes it, and a refusal when two names tie. An unmatched file reads "Not printed yet", which is the
truth: this hub has no record of printing it.
"""
from __future__ import annotations

from typing import Any, Iterable

# Extensions stripped before comparing, longest first so ".gcode.3mf" is taken off whole rather than leaving ".gcode".
_STRIPPED = (".gcode.3mf", ".gcode", ".gco", ".gc", ".3mf", ".stl", ".step", ".stp", ".obj")

# A folder name shorter than this is never matched as a SUBSTRING of a printer file. "a.3mf" normalises to "a",
# which is inside almost every printer file name; attributing every print on the Mac to it would be worse than
# saying nothing. An EXACT match is still honoured at any length, because that is not a guess.
MIN_KEY_FOR_SUBSTRING = 4


def key(name: str) -> str:
    """A name reduced to what can be compared: lower case, no extension, letters and digits only.

    Deliberately the same rule as the app's ``LibraryMatch.key`` (PrinterPilot/Features/Viewer/ViewerLogic.swift),
    so the hub and the phone agree on when two file names are "the same model". Spaces, underscores and
    punctuation all vanish, which is what makes "Owl Beacon" and "Owl_Beacon" one name.
    """
    s = str(name).lower()
    for ext in _STRIPPED:
        if s.endswith(ext):
            s = s[: -len(ext)]
            break
    return "".join(c for c in s if c.isalnum())


def prints_from_ledger(ledger: Any) -> list[tuple[str, str]]:
    """``Ledger.printed_files()``, but a ledger that cannot be read returns nothing instead of raising.

    A missing print history must NOT empty the customer's file list. Every file then reads "Not printed yet",
    which is wrong-but-harmless and fixes itself on the next listing, where an exception would lose the whole
    screen -- the files, their names, their sizes, everything -- because one date was unavailable.
    """
    try:
        return ledger.printed_files()
    except Exception:                                               # noqa: BLE001 - see the docstring: never lose the list
        return []


def attribute(names: Iterable[str], prints: Iterable[tuple[str, str]]) -> dict[str, str]:
    """``{file name: when it was last printed}`` for the names that can be matched. Pure.

    ``names`` are file names in the customer's folder; ``prints`` are ``(printer_file, when)`` pairs. A name absent
    from the result has no print this hub can honestly attribute to it.

    The rule, in order, for each print:
      1. A folder name whose key is EXACTLY the print's key takes it, at any length.
      2. Otherwise the folder names whose key is INSIDE the print's key compete, and the LONGEST wins -- it is the
         most specific, which is why ``Owl_Nightlight_for_Upload_lots`` beats ``Owl_Nightlight_for_Upload`` on a
         print of the former rather than both being called ambiguous.
      3. A tie on that length is AMBIGUOUS and matches nothing. Two equally-good answers is not an answer.
    Each file then keeps the LATEST time it was given, so the result is "last printed" and not "first".
    """
    by_key = _index(names)
    out: dict[str, str] = {}
    for printer_file, when in prints:
        if not when:
            continue
        for name in match(by_key, printer_file):
            if when > out.get(name, ""):                            # ISO-8601 Z strings compare correctly as text
                out[name] = when
    return out


def _index(names: Iterable[str]) -> dict[str, list[str]]:
    by_key: dict[str, list[str]] = {}
    for n in names:
        k = key(n)
        if k:
            by_key.setdefault(k, []).append(n)
    return by_key


def match(by_key: dict[str, list[str]], printer_file: str) -> list[str]:
    """The folder names ONE print can honestly be attributed to: none, one, or several files that share a key
    ("a.3mf" and "a.stl" are one model). This is rules 1-3 of ``attribute``, pulled out so the richer
    ``attribute_all`` cannot drift from it: two answers to "which file was this print?" is how a list ends up saying
    two different things about one file."""
    pk = key(printer_file)
    if not pk:
        return []
    hits = by_key.get(pk)
    if hits is None:
        inside = [k for k in by_key if len(k) >= MIN_KEY_FOR_SUBSTRING and k in pk]
        if not inside:
            return []
        longest = max(len(k) for k in inside)
        best = [k for k in inside if len(k) == longest]
        if len(best) != 1:
            return []                                               # ambiguous: say nothing
        hits = by_key[best[0]]
    return list(hits)


def attribute_all(names: Iterable[str], prints: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """``{file name: [every print attributed to it, newest first]}``. Same matching as ``attribute``, but it keeps
    the whole record of each print (outcome, layer, printer) instead of only the latest date, because "it failed at
    layer 57" needs the row and not the timestamp. ``prints`` are dicts with at least ``file`` and ``when``."""
    by_key = _index(names)
    out: dict[str, list[dict[str, Any]]] = {}
    for rec in prints:
        if not rec.get("when") or not rec.get("file"):
            continue
        for name in match(by_key, str(rec["file"])):
            out.setdefault(name, []).append(rec)
    for lst in out.values():
        lst.sort(key=lambda r: str(r["when"]), reverse=True)
    return out


def records_from_ledger(ledger: Any) -> list[dict[str, Any]]:
    """``Ledger.print_records()``, never raising, for the same reason as ``prints_from_ledger``: a print history that
    cannot be read costs the notes about prints, never the list of files."""
    try:
        return ledger.print_records()
    except Exception:                                               # noqa: BLE001 - never lose the list
        return []
