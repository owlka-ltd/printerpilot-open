"""The hub half of the "declared but never populated" contract. The phone half is
`PrinterPilotTests/LedgerWireContractTests.swift`, which decodes the file this test keeps fresh.

Three questions, each of which a plumbing test cannot answer:

1. Is the phone's fixture what the hub sends TODAY?  (regenerated and compared; WRITE_LEDGER_WIRE=1 rewrites it)
2. Does the fixture carry a real value under EVERY key?  A key that is null in the fixture cannot show that a decoder
   reads it, so a fixture that quietly goes sparse would turn the phone's test vacuous.
3. Does anything in production ever SPELL each ledger column?  This is the writer half. `firmware_version` sat in
   `IDENTITY_FIELDS`, in the table, in a reader and on a screen for weeks with its only writer in a test. Limits, said
   plainly: the scan counts a column spelled as a keyword or a dict key anywhere in the hub, so it catches a column that
   is spelled NOWHERE and cannot prove that a spelled one reaches `start_attempt`. A column nobody writes yet goes on
   `NO_PRODUCTION_WRITER` below, which makes it a decision; the test also fails when an entry there gains a writer.
"""
import ast
import json
import os
from pathlib import Path

from printerpilot_hub import ledger as L

import ledger_wire_fixture as W

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "PrinterPilotTests" / "Fixtures" / "ledger-attempts-wire.json"
HUB = ROOT / "hub" / "printerpilot_hub"

# Ledger columns that nothing in production code spells, as measured. Each is a recorded decision, not an
# endorsement: someone should either wire it or remove it. Adding a column to IDENTITY_FIELDS / FACT_FIELDS without a
# writer fails until it is listed here, which is the point.
NO_PRODUCTION_WRITER = {
    "ambient_if_known": "no sensor feeds it",
    "cad_engine": "the CAD path does not open attempts",
    "failed_at_height_mm": "no caller of finish_attempt measures it",
    "failure_detail": "only a human correction could set it",
    "project_revision": "the CAD path does not open attempts",
    "variant": "no driver reports one",
    # settings_sha256 is derived INSIDE start_attempt from `settings=`, so it has a writer that this scan cannot see
    "settings_sha256": "derived inside start_attempt from settings=; written via recorder._capture_settings",
}


def _populated(v):
    return v not in (None, "", [], {})


def test_the_phones_fixture_is_what_the_hub_sends_today():
    fresh = W.dumps(W.build())
    if os.environ.get("WRITE_LEDGER_WIRE") == "1":
        FIXTURE.write_text(fresh)
        return
    assert FIXTURE.is_file(), f"{FIXTURE} is missing: run with WRITE_LEDGER_WIRE=1 and commit it"
    assert FIXTURE.read_text() == fresh, (
        "the ledger's wire shape changed and the phone's fixture is stale: WRITE_LEDGER_WIRE=1 rewrites it, then "
        "run LedgerWireContractTests and either decode the new key or add it to that test's ignore list")


def synthetic_fixture_keys() -> set[str]:
    """Keys whose value in the fixture is INVENTED by ledger_wire_fixture.py because no production code writes them.
    For these, "has a value in some row" proves only that the key is on the wire, not that anything populates it.
    Derived from NO_PRODUCTION_WRITER, so wiring a writer removes the label with the entry."""
    return set(NO_PRODUCTION_WRITER)


def test_fixture_values_that_no_production_code_can_produce_are_named_as_synthetic():
    rows = W.build()
    populated = {k for r in rows for k in r if any(_populated(x.get(k)) for x in rows)}
    synthetic = sorted(synthetic_fixture_keys() & populated)
    # Said out loud on every run (pytest -s / failure output): these are NOT evidence that the hub fills them.
    print("SYNTHETIC fixture values (no production writer; do not read as proof they are populated):", synthetic)
    assert "failed_at_height_mm" in synthetic
    # failed_at_elapsed_s and failed_at_layer now have a production writer (Recorder -> _failed_at), so the fixture
    # value is no longer the only thing standing behind them; test_failed_how_far_in.py drives the real writer.
    assert "failed_at_elapsed_s" not in synthetic and "failed_at_layer" not in synthetic


def test_every_key_in_the_fixture_has_a_real_value_in_some_row():
    rows = W.build()
    keys = {k for r in rows for k in r}
    empty = sorted(k for k in keys if not any(_populated(r.get(k)) for r in rows))
    assert not empty, f"the fixture is vacuous for {empty}: extend ledger_wire_fixture.py so each carries a value"
    # and inside every nested record, which is where `approval_card_id` and its like live
    for k in ("materials", "commands", "eta_predictions", "intervention_log", "events", "blessed_tuple"):
        subs = [x for r in rows for x in (r[k] if isinstance(r[k], list) else [r[k]])]
        assert subs, f"{k} is empty in every row"
        for sk in {s for x in subs for s in x}:
            assert any(_populated(x.get(sk)) for x in subs), f"{k}.{sk} is empty in every nested record"


def test_every_declared_column_is_on_the_wire():
    wire = {k for r in W.build() for k in r}
    cols = (set(L.IDENTITY_FIELDS) - set(L.BLESSED_KEYS)) | set(L.FACT_FIELDS) | {"blessed_tuple"}
    assert not (cols - wire), f"declared in the ledger but absent from what it sends: {sorted(cols - wire)}"


def _spelled_in_production() -> set[str]:
    seen: set[str] = set()
    for f in HUB.rglob("*.py"):
        if f.name == "ledger.py":
            continue
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.keyword) and n.arg:
                seen.add(n.arg)
            elif isinstance(n, ast.Dict):
                seen |= {k.value for k in n.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return seen


def test_every_ledger_column_has_a_production_writer_or_a_recorded_reason():
    declared = set(L.IDENTITY_FIELDS) | set(L.FACT_FIELDS)
    spelled = _spelled_in_production()
    unwritten = {c for c in declared if c not in spelled}
    undecided = sorted(unwritten - set(NO_PRODUCTION_WRITER))
    assert not undecided, (
        f"{undecided} are declared on the ledger and spelled nowhere in production: nothing will ever populate them. "
        "Wire a writer, or add them to NO_PRODUCTION_WRITER with the reason")
    stale = sorted(c for c in NO_PRODUCTION_WRITER if c in spelled or c not in declared)
    stale = [c for c in stale if c != "settings_sha256"]
    assert not stale, f"{stale} are on NO_PRODUCTION_WRITER but now have a writer (or are not columns): remove them"
