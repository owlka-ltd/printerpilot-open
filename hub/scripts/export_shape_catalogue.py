#!/usr/bin/env python3
"""Write the shape catalogue the hub serves at /v1/cad/shapes into the app's test fixtures.

The app decodes this exact file in PrinterPilotTests (HubModelsShapesTests), so a change to the catalogue that the app's
decoder cannot read fails a test on the phone side, and a change to the catalogue that is not exported here fails
hub/tests/test_cad_shapes.py. Run it after changing anything under hub/printerpilot_hub/cad/shapes/:

    cd hub && .venv/bin/python3 scripts/export_shape_catalogue.py
"""
import json
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HUB))

from printerpilot_hub.cad.shapes.catalogue import CATALOGUE      # noqa: E402

OUT = HUB.parent / "PrinterPilotTests" / "Fixtures" / "shape-catalogue.json"

if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(CATALOGUE.describe(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(CATALOGUE.shapes)} shapes)")
