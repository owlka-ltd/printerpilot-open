"""Ask for anything: the customer says what they want, and what makes that safe is what happens to the ANSWER.

THERE ARE TWO SHAPES HERE, and the difference matters. Previously, this file described only the first and said "the
model never writes geometry", which was already untrue of ``generate.py`` and became untrue of the PRODUCT the moment
that path was wired to the route. Both are written down now.

  SHAPE 1, TYPED CHOICES (``design.py``, ``slice.py``, ``why.py``). The model may only choose one id from a closed list
  we hand it, give values for named settings with declared types and ranges, or write prose that changes nothing. Every
  choice goes through the seam (``llm.propose`` / ``llm.explain``), which DROPS anything outside what the caller
  allowed, and then through the same deterministic checks a hand-made request gets. A proposal outside the allowed set
  is REFUSED with the reason; nothing is clamped to fit.

  SHAPE 2, WRITTEN GEOMETRY, CHECKED BEFORE IT COUNTS (``generate.py``, ``variants.py``). The model writes a build123d
  script. A narrow vocabulary is not what makes this safe; what makes it safe is that the script runs in a contained
  sandbox and the SOLID IT LEAVES is measured and put through the same printability checks as every other design, and
  only a part that passes is stored or shown. ESTIMATES CHOOSE, BUILDS DECIDE: nothing believes the model about its own
  result -- the piece count it claims is counted, and every number on screen comes from the measurement or from the
  customer's own words.

THE ASKS
  make.py       "a 40 mm hook that holds a broom handle" -> the GENERATOR designs it, builds it and checks it. A
                catalogue shape is offered only if that fails, and then the answer says so first (/v1/ask/design).
  variants.py   the same brief -> THREE TO FIVE genuinely different designs, every one built and checked, with the
                difference between them MEASURED, plus a question about the brief. Nothing is stored until the
                customer picks one (/v1/ask/design/options).
  generate.py   the generator itself: one script, run, measured, repaired on failure, stored only if it passes.
  design.py     the catalogue path: one shape + its numbers. Narrow on purpose, and now the FALLBACK, not the answer.
  slice.py      "make this stronger" -> typed edits to slicer settings -> a candidate slice whose plan card shows what
                changed and what it did to time and filament.
  why.py        "why did this fail?" -> prose grounded in facts the hub gathered. With no facts it declines without
                asking the model.
  capabilities.py  what can be asked, so a refusal can name what IS possible instead of inventing a capability.

WHAT THIS THREAT MODEL IS: it stops a model that is merely WRONG -- the wrong shape, a number out of range, a script
that loops or makes something unprintable. It is not an adversarial boundary, and ``cad/sandbox.py`` says the same of
itself. No path here can reach a printer: the printer-command allowlist is a different layer and is untouched by this
one.
"""
