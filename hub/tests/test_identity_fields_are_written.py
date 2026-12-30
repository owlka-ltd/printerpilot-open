"""Every ledger identity field must be WRITTEN by the product, or declared as a known gap.

WHY THIS EXISTS. The same defect was found five times in one day, in five unrelated places, and each time by
accident:

  * `firmware_version` — an attempts column read by `ask/why.py` and shown by `JobDetailLogic`, whose only writer
    in the entire tree was a test fixture.
  * `cadReady` in the app — declared `false`, assigned nowhere, so both CAD doors permanently told him
    the design engine was not installed on a Mac where it was installed and working.
  * `addPrinterButton` — renamed in the app, left behind in the tests.
  * "Print again" — the hub's file list and the printer's own start command both existed and had never
    been joined, so a file sitting on the printer reported as gone.
  * `eta_history` in the chat route — declared, passed in, read by nothing.

A field wired at ONE end is the most expensive shape of bug here, because nothing fails. The screen
renders, the column exists, the test passes, and the value is simply always empty — so it is found by a
customer asking why a number is blank, which is how all five of these surfaced.

WHAT THIS CHECKS, AND WHAT IT CANNOT. It greps the product package (never the tests) for each field
being assigned as a keyword or built into a dict literal. That is a weak proxy: it proves a mention, not
that the value is non-empty or correct, and a field assembled by a loop over variable names would slip
past. It is here to catch the shape above — declared and never populated — not to prove correctness.
Deliberately crude, because a check nobody can read is a check nobody maintains.
"""
import pathlib
import re

from printerpilot_hub import ledger

# KNOWN GAPS, each with the reason it is not written yet. Adding a name here is a decision; leaving one
# out is a failing test. Remove a line the moment its field is genuinely populated.
KNOWN_UNWRITTEN = {
    "variant": "The catalogue has the field and the drivers do not report one. Shown beside brand and "
               "model on the job screen, so that line is blank today. Worth closing.",
    "cad_engine": "Only meaningful for a print that came from the in-app CAD; the CAD path does not "
                  "record it yet.",
    "project_revision": "Belongs to the project/revision model, which nothing in the print path reads "
                        "today.",
    "ambient_if_known": "No printer in the fleet reports an ambient temperature separate from the "
                        "chamber. Genuinely unknowable rather than unwired.",
}


def _product_source() -> str:
    """Every .py in the package, and NOT the tests — a test fixture writing a field proves nothing."""
    root = pathlib.Path(__file__).resolve().parent.parent / "printerpilot_hub"
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in root.rglob("*.py"))


def _is_written(field: str, blob: str) -> bool:
    return bool(re.search(rf"\b{re.escape(field)}\s*=", blob)
                or re.search(rf"""["']{re.escape(field)}["']\s*:""", blob))


def test_every_identity_field_is_written_or_a_declared_gap():
    """MUTATION: delete `firmware_version=p.get("firmware")` from `recorder.py`.

    That restores the exact state this was written for, and this test goes red naming the field.
    """
    blob = _product_source()
    missing = sorted(f for f in ledger.IDENTITY_FIELDS
                     if not _is_written(f, blob) and f not in KNOWN_UNWRITTEN)
    assert not missing, (
        f"these ledger fields are read somewhere but written nowhere in the product: {missing}. "
        "Either populate them, or add them to KNOWN_UNWRITTEN with the reason — a column that is "
        "always empty is worse than no column, because the screen still draws a row for it."
    )


def test_the_known_gap_list_has_no_stale_entries():
    """MUTATION: leave a field in KNOWN_UNWRITTEN after wiring it up.

    Without this the list only ever grows, and a list that only grows stops meaning anything.
    """
    blob = _product_source()
    stale = sorted(f for f in KNOWN_UNWRITTEN if _is_written(f, blob))
    assert not stale, f"these are written now and should come out of KNOWN_UNWRITTEN: {stale}"


def test_the_gap_list_only_names_real_fields():
    """MUTATION: rename a column without touching this list.

    A reason attached to a field that no longer exists reads as a documented gap and is noise.
    """
    unknown = sorted(set(KNOWN_UNWRITTEN) - set(ledger.IDENTITY_FIELDS))
    assert not unknown, f"KNOWN_UNWRITTEN names fields the ledger does not have: {unknown}"


def test_every_declared_gap_carries_a_reason():
    """A bare name teaches the next reader nothing; the reason is the whole value of the list."""
    thin = sorted(f for f, why in KNOWN_UNWRITTEN.items() if len(why.strip()) < 40)
    assert not thin, f"these gaps need a real reason, not a placeholder: {thin}"
