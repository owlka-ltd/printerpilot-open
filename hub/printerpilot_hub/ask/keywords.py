"""Plain keywords from a sentence, with no AI. Used when the model cannot be asked.

A sentence like "I want to find small things we can see at a glance" is not a search: pasted into a keyword box it matches nothing.
This drops the words that carry no subject and keeps the rest, in the order they were written, so the local index (or a site's own
box) is asked for words rather than a sentence. It is deliberately dumb: no stemming, no synonyms, no scoring.

The Swift twin is `SearchKeywords` in PrinterPilot/Features/Make/SearchKeywords.swift; the two lists are kept identical
by a test on each side that pins the same sample sentence.
"""
from __future__ import annotations

import re

MAX_KEYWORDS = 8

STOPWORDS = frozenset("""
a about above after again all also am an and any are as at be because been before being below between both but by can
cannot could did do does doing down during each else few for from further get give had has have having he her here hers
him his how i if in into is it its just like looking make me more most much my need needs no nor not now of off on once
only or other our ours out over own please same she should so some such than that the their theirs them then there these
they this those through to too under until up us very want wanted was we were what when where which while who whom why will
with would you your yours find finding search show something anything things thing stuff
can't don't i'd i'll i'm i've let lets see seen see's good nice great cool
""".split())

_WORD = re.compile(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)*")


def keywords(text: str, limit: int = MAX_KEYWORDS) -> list[str]:
    """The subject words of ``text``, lower-cased, de-duplicated, in written order, at most ``limit``."""
    out: list[str] = []
    for w in _WORD.findall(text or ""):
        w = w.lower()
        if len(w) < 2 or w in STOPWORDS or w in out:
            continue
        out.append(w)
        if len(out) >= limit:
            break
    return out
