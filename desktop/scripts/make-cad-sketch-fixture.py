#!/usr/bin/env python3
"""Generate desktop/src-tauri/tests/fixtures/cad_sketch_wire.json from the hub's REAL code (Mac round 2: the sketch editor).

Records, from `printerpilot_hub.cad.sketch` (the code behind `POST /v1/cad/sketch/solve`) and `printerpilot_hub.cad.schema`
(the code that parses a part with variables and links), with no network, no CAD kernel, no printer and no Claude:

  * `bracket`: an L-shaped bracket with a hole, EXACTLY as the Mac's sketch editor draws it (the Rust test draws it click by
    click and compares), and `bracket_answer`, what the hub's solver says about it (fully defined);
  * `wider` / `wider_answer`: the same with the first measurement typed as 50 (the solver moves the points);
  * `over` / `over_answer`: the same with an extra length that disagrees with the others (the solver names the rules);
  * `fields`: the vocabulary's sketch fields of `loft` (bottom, top) and `sweep` (profile, path), with their `draws`;
  * `shapes` / `verdicts`: small sketches and what the hub's own step check (`sketch.for_step`) says about each for the
    `draws` it is tried as: "ok", or its refusal sentence;
  * `linked_part` / `linked_parsed`: an extrude step drawn as the bracket, with a variable `width` and the first measurement
    linked to it, and the part as the hub's own parser leaves it (the linked number written in, the sketch re-solved), plus
    `linked_variables` (what a Revision says about the variables).

Inputs typed here are the sketches; it is the hub that accepts, solves or refuses them. Run with the hub's interpreter:

  /Users/alex/code/PrinterPilot/hub/.venv/bin/python desktop/scripts/make-cad-sketch-fixture.py
"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "hub"))

from printerpilot_hub.cad import schema, sketch  # noqa: E402

POINTS = {"p1": [0, 0], "p2": [40, 0], "p3": [40, 10], "p4": [10, 10], "p5": [10, 30], "p6": [0, 30], "p7": [30, 5]}
LINES = [("l1", "p1", "p2"), ("l2", "p2", "p3"), ("l3", "p3", "p4"), ("l4", "p4", "p5"), ("l5", "p5", "p6"), ("l6", "p6", "p1")]
AUTO = [("k1", "horizontal", "l1"), ("k2", "vertical", "l2"), ("k3", "horizontal", "l3"), ("k4", "vertical", "l4"),
        ("k5", "horizontal", "l5"), ("k6", "vertical", "l6")]

bracket = {
    "plane": "flat",
    "points": POINTS,
    "entities": [{"id": i, "type": "line", "a": a, "b": b} for i, a, b in LINES] + [{"id": "c1", "type": "circle", "centre": "p7", "r": 3}],
    "constraints": [{"id": i, "type": t, "on": on} for i, t, on in AUTO] + [
        {"id": "k7", "type": "fixed", "a": "p1"},
        {"id": "d1", "type": "distance", "on": "l1", "value": 40},
        {"id": "d2", "type": "distance", "on": "l2", "value": 10},
        {"id": "d3", "type": "distance", "on": "l3", "value": 30},
        {"id": "d4", "type": "distance", "on": "l4", "value": 20},
        {"id": "d5", "type": "distance_x", "a": "p1", "b": "p7", "value": 30},
        {"id": "d6", "type": "distance_y", "a": "p1", "b": "p7", "value": 5},
        {"id": "d7", "type": "diameter", "on": "c1", "value": 6},
    ],
}

wider = copy.deepcopy(bracket)
wider["constraints"][7]["value"] = 50

over = copy.deepcopy(bracket)
over["constraints"].append({"id": "d8", "type": "distance", "on": "l5", "value": 12})

linked_part = {
    "schema": 1,
    "name": "PP test bracket",
    "ops": [{"id": "extrude", "op": "extrude", "sketch": copy.deepcopy(bracket), "height": 5}],
    "variables": [{"name": "width", "value": 50}],
    "links": {"extrude.sketch.d1": "width"},
}
parsed = schema.parse(copy.deepcopy(linked_part)).to_dict()

def rect(x0, y0, w, d, p="p", l="l"):
    pts = {f"{p}1": [x0, y0], f"{p}2": [x0 + w, y0], f"{p}3": [x0 + w, y0 + d], f"{p}4": [x0, y0 + d]}
    ents = [{"id": f"{l}{i + 1}", "type": "line", "a": f"{p}{i + 1}", "b": f"{p}{(i + 1) % 4 + 1}"} for i in range(4)]
    return pts, ents


r1p, r1e = rect(-20, -10, 15, 20)
r2p, r2e = rect(5, -10, 15, 20, p="q", l="m")
shapes_ = {
    "path_left": {"points": {"p1": [0, 0], "p2": [0, 20], "p3": [-15, 20]},
                  "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"}, {"id": "l2", "type": "line", "a": "p2", "b": "p3"}],
                  "constraints": [{"id": "k1", "type": "fixed", "a": "p1"}]},
    "path_with_circle": {"points": {"p1": [0, 0], "p2": [0, 20], "c": [10, 10]},
                         "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"}, {"id": "c1", "type": "circle", "centre": "c", "r": 2}],
                         "constraints": [{"id": "k1", "type": "fixed", "a": "p1"}]},
    "path_closed": {"points": {"p1": [0, 0], "p2": [20, 0], "p3": [0, 20]},
                    "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"}, {"id": "l2", "type": "line", "a": "p2", "b": "p3"},
                                 {"id": "l3", "type": "line", "a": "p3", "b": "p1"}],
                    "constraints": [{"id": "k1", "type": "fixed", "a": "p1"}]},
    "one_outline": {"points": r1p, "entities": r1e, "constraints": [{"id": "k1", "type": "fixed", "a": "p1"}]},
    "two_outlines": {"points": {**r1p, **r2p}, "entities": r1e + r2e, "constraints": [{"id": "k1", "type": "fixed", "a": "p1"}]},
    "outline_with_hole": {"points": {**rect(-20, -20, 40, 40)[0], "c": [0, 0]},
                          "entities": rect(-20, -20, 40, 40)[1] + [{"id": "c1", "type": "circle", "centre": "c", "r": 5}],
                          "constraints": [{"id": "k1", "type": "fixed", "a": "p1"}]},
}
tries = {"path_left": "path", "path_with_circle": "path", "path_closed": "path", "one_outline": "outline",
         "two_outlines": "outline", "outline_with_hole": "outline"}
verdicts = {}
for name, draws in tries.items():
    try:
        sketch.for_step(copy.deepcopy(shapes_[name]), draws=draws)
        verdicts[name] = {"draws": draws, "verdict": "ok"}
    except sketch.SketchError as e:
        verdicts[name] = {"draws": draws, "verdict": e.reason}
voc = schema.vocabulary()["steps"]
fields = {f"{op}.{f['name']}": f for op in ("loft", "sweep", "revolve", "extrude") for f in voc[op]["fields"] if f["kind"] == "sketch"}

out = {
    "fields": fields,
    "shapes": shapes_,
    "verdicts": verdicts,
    "bracket": bracket,
    "bracket_answer": sketch.solve_document(copy.deepcopy(bracket)),
    "wider": wider,
    "wider_answer": sketch.solve_document(copy.deepcopy(wider)),
    "over": over,
    "over_answer": sketch.solve_document(copy.deepcopy(over)),
    "linked_part": linked_part,
    "linked_parsed": parsed,
    "linked_variables": schema.variables_view(parsed),
}
assert verdicts["path_left"]["verdict"] == "ok" and verdicts["one_outline"]["verdict"] == "ok", verdicts
assert all(verdicts[n]["verdict"] != "ok" for n in ("path_with_circle", "path_closed", "two_outlines", "outline_with_hole")), verdicts
assert out["bracket_answer"]["state"] == "exact", out["bracket_answer"]
assert out["wider_answer"]["state"] == "exact", out["wider_answer"]
assert out["over_answer"]["state"] == "over", out["over_answer"]
dest = ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / "cad_sketch_wire.json"
dest.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
print(f"wrote {dest}")
