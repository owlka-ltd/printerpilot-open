"""What can be asked for. One place, so a refusal names what IS possible and the app never has to guess.

The AI never invents a capability: if a request is outside these lists the answer says so in plain words and, where it
helps, points at the menu route that does exist."""
from __future__ import annotations

from typing import Any

from ..cad.shapes.catalogue import CATALOGUE

# A drawn outline is the customer's own picture, like lettering: a model that could write the points could also change
# them. So the "draw your own" shapes are never chosen by the AI; they stay a hands-on tool.
NOT_AI_CHOSEN_CATEGORIES = frozenset({"sketch"})

# The only kinds of thing the AI is asked about in "ask why". Each is resolved to hub facts before any model call.
WHY_SUBJECTS = ("print", "check", "slice", "setting", "printer")

# Stated here rather than imported from ``ask.variants``, which imports the sandbox and the kernel-side service: this
# module is read by the capabilities route on every app start. Pinned equal by test_ask_variants.py.
MAX_OPTIONS = 5


def design_shape_ids() -> list[str]:
    return [s.id for s in CATALOGUE.shapes
            if s.category not in NOT_AI_CHOSEN_CATEGORIES and not any(p.kind == "points" for p in s.params)]


def describe(*, ai_ready: bool, ai_note: str = "") -> dict[str, Any]:
    n = len(design_shape_ids())
    return {
        "ai_ready": ai_ready, "ai_note": ai_note,
        # Written from what the hub DOES since the generator was wired in. It designs for the description; a
        # catalogue shape is the disclosed fallback, so "cannot" says that rather than claiming the catalogue is
        # all there is.
        "design": {"can": "Design what you describe by writing the geometry for it, build it and check it prints: "
                          "a gear train, an articulated figure, a holder with several compartments. Ask for several "
                          f"and it comes back with up to {MAX_OPTIONS} genuinely different designs to choose from, "
                          "with a question about anything in your description it needs to know.",
                   "cannot": [f"Always manage it: when it cannot get a design through the printability checks it "
                              f"offers the closest of {n} ready-made shapes instead, and tells you that is what "
                              "happened rather than passing it off as what you asked for.",
                              "Draw a free-form outline.",
                              "Add your own words or a picture (you add those yourself).",
                              "Change a design you already made from this screen (open the design and ask there)."]},
        # Written from what the hub DOES. Before that this said the assistant could touch only "the allowed list" (32
        # settings) and could not change printer or filament choices; neither was true of the product, whose All
        # settings screen reaches every print setting in OrcaSlicer's schema. The assistant now reaches the same
        # settings, from the same schema (ask/reach.py), so this sentence does not name a count that can go stale.
        "slice": {"can": "Change any setting you can change on the All settings screen, and switch to a different "
                         "printer profile, print profile or filament that OrcaSlicer lists for your printer. It tells "
                         "you what it changed and why, in plain words, with the change that matters most first, and "
                         "slices again so you see what it did. Nothing is kept: drop its changes and every setting "
                         "is as it was.",
                  "cannot": ["Change a setting you have locked.",
                             "Go ahead without your yes on the two kinds of change that are safety checks: a script of "
                             "commands for your printer, or a program to run on your computer. On the Ask screen it "
                             "shows you exactly what it would do, marked as not applied, and waits for your yes to "
                             "that exact change; where it cannot ask (the quick adapt path) it leaves the change out "
                             "and shows it as not applied.",
                             "Change a setting that is a set of positions, such as the bed outline or an exclusion "
                             "zone (use All settings).",
                             "Change what OrcaSlicer works out for itself or how to reach a printer, which are not "
                             "print settings.",
                             "Use a profile made for a different printer, or choose which of your printers the file "
                             "is for (you pick that)."]},
        "why": {"can": "Explain a print, a check, a slice result or a setting from what this hub has recorded, and what a "
                       "printer's own macros do, quoting the macros it read.",
                "cannot": ["Guess about something nothing was recorded for.",
                           "Read a maker's firmware source code unless you allow that file to be downloaded first.",
                           "Say how a Bambu printer decided something: its firmware is closed."],
                "subjects": list(WHY_SUBJECTS)},
        "menus_still_complete": True,
    }
