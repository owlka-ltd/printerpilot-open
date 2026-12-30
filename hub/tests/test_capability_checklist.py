"""THE CAPABILITY CHECKLIST IS A RELEASE GATE (redesign, step 9).

`docs/capabilities.json` names, for every thing a person can do, a real test on the iPhone and on the Mac;
`scripts/check_capabilities.py` fails when a named test is missing or a side is only a gap. This runs it with the hub suite
so a renamed or deleted test, or a new gap, is caught before a release. MUTATION: rename any test named in the checklist.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _checker():
    spec = importlib.util.spec_from_file_location("check_capabilities", ROOT / "scripts" / "check_capabilities.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_capability_has_a_real_test_on_both_sides():
    mod = _checker()
    doc = json.loads((ROOT / "docs" / "capabilities.json").read_text(encoding="utf-8"))
    problems, gaps = mod.check(doc, allow_gaps=False)
    assert problems == [], "\n".join(problems)
    assert len(doc["rows"]) >= 25


def test_the_gate_fails_on_a_missing_test_and_on_an_unallowed_gap():
    mod = _checker()
    bad = {"rows": [{"area": "X", "capability": "y", "ios": ["PrinterPilotTests/Nope.swift::testNope"], "mac": [],
                     "mac_gap": "not built"}]}
    problems, gaps = mod.check(bad, allow_gaps=False)
    assert any("test not found" in p for p in problems)
    assert any("--allow-gaps" in p for p in problems) and gaps
    assert not any("--allow-gaps" in p for p in mod.check(bad, allow_gaps=True)[0])
