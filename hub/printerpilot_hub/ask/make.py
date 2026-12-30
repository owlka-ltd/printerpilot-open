"""Make a part from a description: THE GENERATOR FIRST, the catalogue only as a disclosed fallback.

Previously, the phone's "describe it and let the AI build it" reached ``ask/design.py`` -- which picks ONE shape from a
catalogue of about forty and fills in its numbers -- and ``ask/generate.py``, which writes and runs real geometry code and has
produced a 13-piece articulated dragon and a 3-stage gear reducer, had NO caller outside its own tests. The best thing in the
hub was unreachable from the product. This module is the wiring.

THE ORDER IS THE WHOLE POINT. A description is answered by DESIGNING for it. Only when that cannot be made to pass the
printability checks is a catalogue shape offered instead, and then:

  * the customer is TOLD, in the first sentence, that this is not the thing they described;
  * they are told WHY the generator could not do it, in its own words;
  * ``ai.substituted`` carries the same fact as a field, so a screen that shows nothing but the shape still has it.

the user's standing rule is that a guess is never presented as a result. A catalogue shape handed over in silence for "an
articulated dragon" is exactly that, and it is the one failure this file exists to make impossible.

NOTHING HERE WEAKENS EITHER PATH. The generator still stores only a part that built and passed every check
(``generate.build_and_check``); the catalogue path still refuses rather than build a different part from the one
described. This module only chooses which to ask, and says which answered.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import design as design_mod
from . import generate as gen

# The single-part route is synchronous for the customer: they are waiting. The generator gets fewer repair attempts here
# than its own default, so a request that it cannot satisfy reaches the fallback while they are still looking at the
# screen. The several-options route (``variants.py``) is where the generator is given room.
GEN_ATTEMPTS = 2


@dataclass
class MakeOutcome:
    created: bool
    route: str = ""                                 # "generated" | "catalogue" | "" (nothing was made)
    message: str = ""                               # one plain sentence, and it LEADS with any substitution
    part: Any | None = None                         # catalogue route only: a Part the caller must store
    revision: dict[str, Any] | None = None          # generated route only: already stored and checked
    info: dict[str, Any] = field(default_factory=dict)

    @property
    def substituted(self) -> bool:
        return self.route == "catalogue"


def _why_not(o: gen.GenerateOutcome) -> str:
    last = o.attempts[-1].reason if o.attempts else ""
    return last or o.message


async def make_part(provider: Any, cad: Any, request: str, *, entry: dict[str, Any] | None = None,
                    bed: dict[str, Any] | None = None, answers: str = "", gen_attempts: int = GEN_ATTEMPTS,
                    **sandbox_kw: Any) -> MakeOutcome:
    """Design the thing that was asked for; fall back to the catalogue only after saying so."""
    g = await gen.generate_part(provider, cad, request, entry=entry, answers=answers, max_attempts=gen_attempts,
                                **sandbox_kw)
    if g.ok:
        return MakeOutcome(True, "generated", g.message, revision=g.revision, info=g.info())

    why = _why_not(g)
    if g.unfinished:
        # NOT a failed design, and a catalogue shape is not the answer to it. The usual cause is that no printer was
        # named, so the bed size is unknown and the fit could not be checked. Saying "I could not design that" here
        # would be a false reason, and offering a hook instead would be a guess dressed as a result.
        return MakeOutcome(False, "unfinished",
                           f"I designed that, but I will not keep a part I could not finish checking. {why} "
                           "Choose a printer and ask again, and I will check it against that printer's bed.",
                           info={"route": "unfinished", "generator": g.info()})
    d = await design_mod.propose_design(provider, request, printer=entry, bed=bed)
    told = ("I could not design that and get it through the printability checks. The problem was: "
            f"{why.rstrip('.')}. ")
    if not d.ok:
        info = {**d.info(), "route": "none", "generator": g.info()}
        return MakeOutcome(False, "", told + "Nor is there a shape I already know how to make that fits what you "
                           f"described: {d.message}", info=info)
    info = {**d.info(), "route": "catalogue", "generator": g.info(),
            "substituted": {"instead_of": "a design written for what you described", "why": why,
                            "shape_name": d.shape_name, "attempts": [a.__dict__ for a in g.attempts]}}
    return MakeOutcome(True, "catalogue", told + f"This is NOT the thing you described: it is the closest shape I "
                       f"already know how to make, a {(d.shape_name or 'shape').lower()}. {d.message}",
                       part=d.part, info=info)
