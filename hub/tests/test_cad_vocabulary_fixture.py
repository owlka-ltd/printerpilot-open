"""The app's copies of the design vocabulary are the current one. The phone draws its picker, editors and limits from it."""
import json
import re
from pathlib import Path

from printerpilot_hub.cad import schema

APP = Path(__file__).resolve().parents[2]
FIXTURE = APP / "PrinterPilotTests" / "Fixtures" / "cad-vocabulary.json"
MOCK = APP / "PrinterPilot" / "Hub" / "MockHubCadVocabulary.swift"
FIX = "run `cd hub && .venv/bin/python3 scripts/export_cad_vocabulary.py` and commit the result"


def _now() -> dict:
    return json.loads(json.dumps(schema.vocabulary()))


def test_the_apps_test_fixture_is_the_current_vocabulary():
    assert FIXTURE.is_file(), FIX
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == _now(), "the vocabulary changed: " + FIX


def test_the_demo_macs_copy_is_the_current_vocabulary():
    m = re.search(r'#"""\n(.*)\n"""#', MOCK.read_text(encoding="utf-8"), re.S)
    assert m, FIX
    assert json.loads(m.group(1)) == _now(), "the vocabulary changed: " + FIX


def test_an_outlines_limits_are_published_and_are_the_ones_it_enforces():
    prof = next(f for f in _now()["steps"]["prism"]["fields"] if f["kind"] == "profile")
    poly = next(p for p in prof["profiles"] if p["kind"] == "polygon")["points"]
    assert (poly["min"], poly["max"], poly["extent"]) == (3, 64, 600)
    ok = {"schema": 1, "name": "n", "ops": [{"id": "p", "op": "prism", "height": 5,
                                              "profile": {"kind": "polygon", "points": [[0, 0], [10, 0], [0, 10]]}}]}
    schema.parse(ok)
    many = [[10 * i % 97, (i * i) % 89] for i in range(poly["max"] + 1)]
    ok["ops"][0]["profile"]["points"] = many
    try:
        schema.parse(ok)
    except schema.PartError as e:
        assert f"between {poly['min']} and {poly['max']} corner points" in e.reason
    else:
        raise AssertionError("one corner too many was accepted")
    kinds = {p["kind"]: p for p in prof["profiles"]}
    assert [f["name"] for f in kinds["rounded_rect"]["fields"]] == ["width", "depth", "radius"]
    assert kinds["regular_polygon"]["fields"][0]["max"] == 12
