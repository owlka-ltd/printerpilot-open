#!/usr/bin/env python3
"""Write the design vocabulary the hub serves at /v1/cad/vocabulary into the app: the test fixture AND the demo Mac's copy.

The app reads its add-step picker, every field editor, every range and every outline limit from this document, so it is
the contract the phone is built on. PrinterPilotTests decodes the fixture (CadStepsTests), the demo Mac serves the Swift
copy, and hub/tests/test_cad_vocabulary_fixture.py fails when either is not what `cad.schema.vocabulary()` returns now.
Run it after changing anything in hub/printerpilot_hub/cad/schema.py:

    cd hub && .venv/bin/python3 scripts/export_cad_vocabulary.py
"""
import json
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HUB))

from printerpilot_hub.cad import schema      # noqa: E402

APP = HUB.parent
FIXTURE = APP / "PrinterPilotTests" / "Fixtures" / "cad-vocabulary.json"
MOCK = APP / "PrinterPilot" / "Hub" / "MockHubCadVocabulary.swift"

SWIFT = '''import Foundation

/// The hub's real design vocabulary (`cad.schema.vocabulary()`), written by hub/scripts/export_cad_vocabulary.py rather than
/// typed, so the demo Mac offers the same operations, fields, labels and ranges as a real one. hub/tests/test_cad_vocabulary_fixture.py
/// fails when it is out of date.
enum MockCadVocabulary {
    static let json = #"""
%s
"""#
}
'''

if __name__ == "__main__":
    v = schema.vocabulary()
    FIXTURE.write_text(json.dumps(v, indent=1) + "\n", encoding="utf-8")
    MOCK.write_text(SWIFT % json.dumps(v, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {FIXTURE} and {MOCK} ({len(v['steps'])} steps)")
