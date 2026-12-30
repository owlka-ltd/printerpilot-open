"""The ``extrude`` and ``revolve`` steps as the hub checks them, before any kernel: the sketch is solved in ``parse``, a rule
that cannot hold is refused NAMING the rule and what it does, a sketch with freedom is accepted and stored as solved, and the
vocabulary publishes everything an app needs to build a sketch editor. Pure Python and numpy, no kernel."""
import copy

import pytest

from cad_helpers import part
from printerpilot_hub.cad import schema, sketch
from printerpilot_hub.cad.schema import PartError, parse


def rect(x0=-20.0, y0=-10.0, w=40.0, d=20.0):
    return schema._rect_sketch(x0, y0, w, d)


def ext(sk=None, **kw):
    return {"id": "e", "op": "extrude", "sketch": rect() if sk is None else sk, "height": 10, **kw}


def reasons(doc) -> str:
    with pytest.raises(PartError) as e:
        parse(doc)
    return e.value.reason


def test_the_default_sketches_are_completely_defined_so_an_old_app_still_gets_a_buildable_part():
    """An app that cannot edit a sketch adds the step with the hub's default. It must parse as it is, with nothing free."""
    for op in ("extrude", "revolve"):
        f = schema.SPECS[op]["sketch"]
        assert f.required and f.default is not None
        sk = sketch.parse_sketch(f.default)
        assert sketch.solve(sk)["state"] == "exact", op
        doc = {"id": "s", "op": op, "sketch": copy.deepcopy(f.default)}
        if op == "extrude":
            doc["height"] = 10
        parse(part(doc))
    pts = schema.SPECS["extrude"]["sketch"].default["points"]
    xs, ys = [p[0] for p in pts.values()], [p[1] for p in pts.values()]
    assert (max(xs) - min(xs), max(ys) - min(ys)) == (40, 20)


def test_an_over_constrained_sketch_is_refused_naming_the_rule_and_what_it_does():
    """MUTATION: let for_step accept state "over" -> nothing is refused and this fails."""
    sk = rect()
    sk["constraints"].append({"id": "d9", "type": "distance", "on": "l3", "value": 30})     # l1 is already 40, l3 parallel
    why = reasons(part(ext(sk)))
    assert "'e'" in why and "d9" in why and "makes l3 30 mm long" in why and "cannot be true" in why


def test_two_rules_that_disagree_are_both_named_in_words():
    sk = rect()
    sk["constraints"] += [{"id": "a1", "type": "angle", "a": "l1", "b": "l2", "value": 60}]
    why = reasons(part(ext(sk)))
    assert "a1" in why and "60 degrees" in why


def test_a_sketch_with_freedom_is_accepted_and_stored_as_solved():
    """Not every measurement has to be given. The points that rules move are stored where they moved to; a point nothing
    holds stays where it was drawn, so the part is the one on screen."""
    sk = rect()
    sk["constraints"] = [c for c in sk["constraints"] if c["id"] != "d2"]          # the 20 mm depth is no longer given
    sk["points"]["p2"] = [21.0, -10.5]                                             # drawn a little off, so a rule moves it
    out = parse(part(ext(sk))).ops[0]["sketch"]
    assert sketch.solve(sketch.parse_sketch(sk))["dof"] == 1
    assert out["points"]["p2"] == pytest.approx([20.0, -10.0], abs=1e-7)          # horizontal + 40 mm put it back
    assert out["points"]["p3"] == pytest.approx([20.0, 10.0], abs=1e-7)
    assert sk["points"]["p2"] == [21.0, -10.5], "the caller's document is not changed in place"
    again = parse(part(ext(out))).ops[0]["sketch"]
    assert again == out, "parsing what was stored changes nothing"


def test_a_circle_radius_moved_by_a_rule_is_stored_too():
    sk = rect()
    sk["points"]["c"] = [0.0, 0.0]
    sk["entities"].append({"id": "h", "type": "circle", "centre": "c", "r": 3})
    sk["constraints"].append({"id": "dh", "type": "diameter", "on": "h", "value": 4})
    out = parse(part(ext(sk))).ops[0]["sketch"]
    assert next(e for e in out["entities"] if e["id"] == "h")["r"] == pytest.approx(2.0, abs=1e-7)


@pytest.mark.parametrize("change, words", [
    (lambda s: (s["entities"].pop(), s.update(constraints=[c for c in s["constraints"] if c["id"] != "k5"])), "open end"),
    (lambda s: s.update(entities=[], constraints=[]), "nothing drawn"),
    (lambda s: s["constraints"].append({"id": "k9", "type": "sideways", "on": "l1"}), "does not know"),
    (lambda s: (s["points"].update(c=[19.0, 0.0]), s["entities"].append({"id": "h", "type": "circle", "centre": "c", "r": 3})),
     "touch or cross"),
    (lambda s: (s["points"].update({"p2": [700.0, -10.0], "p3": [700.0, 10.0]}),
                s.update(constraints=[c for c in s["constraints"] if c["id"] != "d1"])), "600 mm"),
])
def test_a_sketch_that_cannot_be_a_solid_is_refused_in_words(change, words):
    sk = rect()
    change(sk)
    why = reasons(part(ext(sk)))
    assert words in why and "in the sketch" in why


def test_a_revolve_sketch_must_stay_right_of_the_middle_line():
    left = rect(-5.0, 0.0, 10.0, 20.0)
    why = reasons(part({"id": "r", "op": "revolve", "sketch": left}))
    assert "left of the middle line" in why
    parse(part({"id": "r", "op": "revolve", "sketch": rect(0.0, 0.0, 10.0, 20.0), "angle": 90}))
    assert "between 30 and 360" in reasons(part({"id": "r", "op": "revolve", "sketch": rect(0.0, 0.0, 10.0, 20.0), "angle": 10}))


def test_extrude_and_revolve_add_or_cut_and_can_be_repeated():
    ok = parse(part(ext(), {"id": "c", "op": "extrude", "sketch": rect(-5, -5, 10, 10), "height": 4, "mode": "cut"},
                    {"id": "row", "op": "repeat_row", "copies": 3, "step": [12, 0, 0]}))
    assert [o["mode"] for o in ok.ops[:2]] == ["add", "cut"]
    assert "extrude" in schema.REPEATABLE and "revolve" in schema.REPEATABLE
    assert "first step has to make something solid" in reasons(part(ext(mode="cut")))


def test_the_vocabulary_publishes_everything_a_sketch_editor_needs():
    """The apps build the editor from this alone, so the operand names must be the solver's own: fixed takes ``a``,
    horizontal and vertical take ``on`` (or two points), and only measurements carry a value. MUTATION: rename an operand in
    sketch.RULES without the vocabulary following -> the parse below of an editor-built rule fails."""
    v = schema.vocabulary()["steps"]
    f = next(x for x in v["extrude"]["fields"] if x["name"] == "sketch")
    assert f["kind"] == "sketch" and f["required"] and f["default"]["entities"]
    doc = f["sketch"]
    assert doc["drawn_on"] == "flat"
    assert next(x for x in v["revolve"]["fields"] if x["name"] == "sketch")["sketch"]["drawn_on"] == "side"
    rules = {r["type"]: r for r in doc["constraints"]}
    assert set(rules) == set(sketch.RULES)
    assert rules["fixed"]["takes"] == [{"a": "point"}]
    assert {"on": "line"} in rules["horizontal"]["takes"] and {"on": "line"} in rules["vertical"]["takes"]
    assert rules["distance"]["value"] and not rules["parallel"]["value"]
    assert (rules["angle"]["min"], rules["angle"]["max"], rules["angle"]["unit"]) == (0.0, 180.0, "degrees")
    assert all(r["what"] for r in doc["constraints"])
    assert [e["type"] for e in doc["entities"]] == list(sketch.ENTITY_TYPES)
    assert doc["limits"]["points"] == sketch.MAX_POINTS and doc["limits"]["extent"] == 600
    # an editor that knows only the vocabulary: a rule built from each published form is accepted by the hub
    for r in doc["constraints"]:
        for form in r["takes"]:
            sk = rect()
            sk["points"]["c"] = [0.0, 0.0]
            sk["entities"].append({"id": "h", "type": "circle", "centre": "c", "r": 3})
            pick = {"point": "p1", "line": "l1", "curve": "h", "line|curve": "l1"}
            con = {"id": "zz", "type": r["type"], **{k: pick[kind] for k, kind in form.items()}}
            if "b" in form and form["b"] == form.get("a"):
                con["b"] = {"point": "p3", "line": "l3", "curve": "h"}[form["b"]]
                if con["b"] == "h" and con["a"] == "h":
                    continue
            if r["value"]:
                con["value"] = 1.0
            sketch.parse_sketch({**sk, "constraints": [con]})


def test_a_sketch_document_cannot_carry_anything_but_numbers_and_ids():
    sk = rect()
    sk["script"] = "import os"
    assert "does not know" in reasons(part(ext(sk)))
    sk = rect()
    sk["entities"][0]["note"] = "x"
    assert "does not take" in reasons(part(ext(sk)))
