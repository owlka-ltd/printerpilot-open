"""The part description: a fixed vocabulary, every field ranged, nothing executable. Pure Python, no kernel."""
import copy

import pytest

from printerpilot_hub.cad import schema
from printerpilot_hub.cad.schema import PartError, parse

from cad_helpers import TRAY, part

BOX = {"id": "b", "op": "box", "size": [10, 10, 10]}


def problems(doc):
    with pytest.raises(PartError) as e:
        parse(doc)
    return e.value.problems


# ------------------------------------------------------------------------------------ nothing executable
FORBIDDEN_TOKENS = {"script", "code", "expr", "expression", "eval", "exec", "python", "shell", "command", "cmd", "path",
                    "file", "filename", "url", "import", "macro", "gcode"}


def test_no_field_in_the_vocabulary_can_carry_code_a_path_or_a_command():
    """THE safety test of this file. The model never emits code we run, so no step may have a field that could hold
    one. A future field named like that fails here and has to be argued for."""
    names = [f.name for fs in schema.OPS.values() for f in fs]
    assert {"size", "wall", "text", "asset"} <= set(names)            # the walk really ran
    # A sweep's ``path`` is the one exception, and it is a word clash, not a file path: its kind is "sketch" (numbers and
    # ids only, see below), so no string, and so no location, can ever be put in it.
    bad = [f.name for fs in schema.OPS.values() for f in fs
           if FORBIDDEN_TOKENS & set(f.name.lower().split("_")) and f.kind != "sketch"]
    assert not bad, bad
    assert [(op, f.name) for op, fs in schema.OPS.items() for f in fs
            if FORBIDDEN_TOKENS & set(f.name.lower().split("_"))] == [("sweep", "path")]
    kinds = {f.kind for fs in schema.OPS.values() for f in fs}
    # "params" is the shape catalogue's numbers; test_cad_shapes.py walks that catalogue to the same standard
    # "model" is the model a design starts from: like a picture, only ever a content hash of a file stored with the design
    # "sketch" is a constrained sketch (cad/sketch.py): named points as numbers, lines/arcs/circles naming those points, and
    # rules from a FIXED table (sketch.RULES) whose only free values are measurements. parse_sketch refuses any field it does
    # not know, so it is numbers and ids, never text that something runs; test_cad_extrude_schema.py pins that
    assert kinds <= {"num", "int", "bool", "choice", "vec3", "vec2", "text", "profile", "asset", "params", "model", "sketch"}
    assert [op for op, fs in schema.OPS.items() for f in fs if f.kind == "sketch"] == ["extrude", "revolve", "loft", "loft",
                                                                                    "sweep", "sweep"]
    # the free-form strings are lettering and the NAME of the model a design starts from (a label for the step list, which
    # nothing builds from); a picture and a model are only ever content hashes, never locations
    # ...and a logo's ``heads``, which is not free-form: it must match HEADS_RE, "auto" or up to two digits per head
    assert [f.name for fs in schema.OPS.values() for f in fs if f.kind == "text"] == ["text", "name", "heads"]
    assert schema.HEADS_RE.match("2, 1, 4") and schema.HEADS_RE.match("auto")
    assert not schema.HEADS_RE.match("1;rm -rf /") and not schema.HEADS_RE.match("../x")
    assert [f.name for fs in schema.OPS.values() for f in fs if f.kind == "model"] == ["model"]
    assert schema.SHA_RE.match("a" * 64) and not schema.SHA_RE.match("../../etc/passwd")


def test_the_one_formula_in_a_design_is_top_level_closed_and_never_executed():
    """WHY A FORMULA IS ALLOWED AT ALL (M4-1). This file's rule is that no field carries something we run, and
    "expr"/"expression" stay forbidden as STEP field names: every step field still holds only a number after parse. The
    formulas of ``variables`` and ``links`` are allowed because (1) they are TOP-LEVEL only, never a step field, so the
    walk above still holds; (2) the grammar is closed: numbers, the design's own variable names, + - * / ^, and a fixed
    list of functions, cut by one regular expression (cad/formula.py, fuzzed in test_cad_formula.py); (3) they are never
    executed: our own tree walker does the arithmetic, there is no eval, compile or ast; and (4) parse writes the
    resulting NUMBER into the field before any range check, so the builder never sees one.
    MUTATION: let a link leave its formula in the field instead of the number, and the isinstance check below fails."""
    assert schema._KNOWN_TOP == {"schema", "name", "description", "ops", "variables", "links"}
    assert not [k for k in schema._KNOWN_TOP if FORBIDDEN_TOKENS & set(k.split("_"))]
    d = {**part({**TRAY, "id": "t"}), "variables": [{"name": "wall", "value": 3}], "links": {"t.wall": "wall * 2"}}
    p = parse(d)
    assert p.ops[0]["wall"] == 6.0 and isinstance(p.ops[0]["wall"], float)
    for bad in ("__import__('os').system('x')", "wall.__class__", "open('/etc/passwd')", "'wall'", "lambda: wall"):
        with pytest.raises(PartError) as e:
            parse({**d, "links": {"t.wall": bad}})
        assert e.value.problems[0]["path"] == "links.t.wall"
        with pytest.raises(PartError):
            parse({**d, "variables": [{"name": "wall", "formula": bad}]})


def test_text_that_looks_like_code_is_just_lettering_and_a_picture_cannot_be_a_path():
    d = part(BOX, {"id": "t", "op": "emboss_text", "text": "__import__('os').system('x')", "size": 5, "face": "back"})
    assert parse(d).ops[1]["text"] == "__import__('os').system('x')"          # data, never evaluated
    d = part(BOX, {"id": "p", "op": "emboss_image", "asset": "../../etc/passwd", "width": 20, "face": "back"})
    assert "uploaded to this design" in problems(d)[0]["reason"]


# ------------------------------------------------------------------------------------ refusing what it does not know
def test_unknown_operation_is_refused_in_plain_english_and_names_what_it_can_build():
    p = problems(part(BOX, {"id": "x", "op": "warp", "size": [1, 1, 1]}))
    assert len(p) == 1 and p[0]["path"] == "ops[1].op"
    assert "'x' asks for 'warp', which I do not know how to build" in p[0]["reason"]
    assert "a box" in p[0]["reason"] and "a pot" in p[0]["reason"]


def test_unknown_field_inside_a_known_step_is_refused_not_ignored():
    p = problems(part({**BOX, "tilt": 30}))
    assert "I do not know what 'tilt' means here" in p[0]["reason"] and "size" in p[0]["reason"]


def test_a_part_written_for_another_version_is_refused_not_guessed_at():
    p = problems({**part(BOX), "schema": 2})
    assert "version 2" in p[0]["reason"] and "will not guess" in p[0]["reason"]


def test_unknown_top_level_keys_survive_a_round_trip_verbatim():
    """SPEC-PROJECT-DOCUMENT 2.4: a document from a newer build keeps what this build does not understand."""
    doc = {**part(BOX), "provenance": {"by": "newer build", "n": [1, 2]}, "x_future": True}
    out = parse(doc).to_dict()
    assert out["provenance"] == {"by": "newer build", "n": [1, 2]} and out["x_future"] is True
    assert parse(out).to_dict() == out


# ------------------------------------------------------------------------------------ ranges
@pytest.mark.parametrize("field,value,fragment", [
    ("size", [0.1, 10, 10], "the size must be between 0.4 and 600 mm, not 0.1"),
    ("size", [10, 10, 601], "not 601"),
    ("size", [10, 10], "must be 3 numbers"),
    ("size", [10, 10, True], "must be 3 numbers"),
    ("size", [10, 10, float("nan")], "must be 3 numbers"),
    ("rotate_z", 400, "the turn must be between -360 and 360 degrees"),
    ("corner_radius", -1, "corner rounding must be between 0 and 100"),
    ("mode", "paint", "must be one of add, cut"),
    ("at", [0, 0, 5000], "the position must be between -1000 and 1000"),
])
def test_every_field_is_ranged_and_the_refusal_names_the_number_and_the_limit(field, value, fragment):
    p = problems(part({**BOX, field: value}))
    assert fragment in p[0]["reason"], p
    assert p[0]["reason"].startswith("The step 'b' (a box)")


def test_a_boolean_is_not_a_number_and_a_float_is_not_a_whole_number():
    assert "must be a number" in problems(part({"id": "c", "op": "cylinder", "diameter": True, "height": 5}))[0]["reason"]
    pot = {"id": "p", "op": "pot", "outer_diameter": 40, "height": 50, "wall": 2, "sides": 6.5}
    assert "whole number" in problems(part(pot))[0]["reason"]


def test_every_problem_is_reported_not_just_the_first():
    d = part({"id": "a", "op": "box", "size": [0, 0, 0]}, {"id": "a", "op": "box", "size": [5, 5, 5]},
             {"id": "c", "op": "spiral"}, {"id": "d", "op": "cylinder", "diameter": 5})
    reasons = [p["reason"] for p in problems(d)]
    assert len(reasons) >= 4
    assert any("both called 'a'" in r for r in reasons) and any("spiral" in r for r in reasons)
    assert any("height is missing" in r for r in reasons)


def test_cross_field_sense_is_checked_with_the_measurement():
    tray = {**TRAY, "size": [20, 20, 30], "wall": 11}
    assert "two walls of 11 mm leave no room inside a 20 x 20 mm tray" in problems(part(tray))[0]["reason"]
    pot = {"id": "p", "op": "pot", "outer_diameter": 20, "height": 30, "wall": 10, "floor": 2}
    assert "leave no hole in a 20 mm pot" in problems(part(pot))[0]["reason"]
    pot = {"id": "p", "op": "pot", "outer_diameter": 40, "height": 5, "wall": 2, "floor": 5}
    assert "floor (5 mm) is as thick as the pot is tall (5 mm)" in problems(part(pot))[0]["reason"]
    pot = {"id": "p", "op": "pot", "outer_diameter": 40, "height": 50, "wall": 2, "sides": 2}
    assert "0 (round) or between 3 and 12 sides" in problems(part(pot))[0]["reason"]


def test_the_first_step_must_make_something():
    assert "has to make something solid" in problems(part({"id": "f", "op": "fillet", "edges": "top", "radius": 1}))[0]["reason"]
    assert "has to make something solid" in problems(part({**BOX, "mode": "cut"}))[0]["reason"]


def test_ids_names_and_counts():
    assert "needs an id" in problems(part({**BOX, "id": "Bad Id"}))[0]["reason"]
    assert "needs a name" in problems({"schema": 1, "name": "", "ops": [BOX]})[0]["reason"]
    assert "no steps" in problems({"schema": 1, "name": "x", "ops": []})[0]["reason"]
    many = [{**BOX, "id": f"b{i}"} for i in range(schema.MAX_STEPS + 1)]
    assert f"the most I will build is {schema.MAX_STEPS}" in problems(part(*many))[0]["reason"]
    assert "must be an object" in problems("a string")[0]["reason"] or "object" in problems("a string")[0]["reason"]


def test_lettering_rules():
    def t(text, **kw):
        return part(BOX, {"id": "t", "op": "emboss_text", "text": text, "size": 6, "face": "back", **kw})
    assert "cannot be empty" in problems(t("   "))[0]["reason"]
    assert "the most I can put on a part is 60" in problems(t("x" * 61))[0]["reason"]
    assert "cannot be printed" in problems(t("a\x00b"))[0]["reason"]
    assert "one of front, back, left, right, top" in problems(t("ok", face="bottom"))[0]["reason"]
    assert parse(t("Sample Meadow")).ops[1]["depth"] == 0.8             # default filled


def test_prism_outlines():
    ok = part({"id": "s", "op": "prism", "profile": {"kind": "polygon", "points": [[0, 0], [10, 0], [5, 8]]}, "height": 4})
    assert parse(ok).ops[0]["profile"]["points"][2] == [5.0, 8.0]
    for prof, frag in (({"kind": "polygon", "points": [[0, 0], [1, 1]]}, "between 3 and 64"),
                       ({"kind": "polygon", "points": [[0, 0], [5, 5], [10, 10]]}, "enclose no area"),
                       ({"kind": "regular_polygon", "sides": 2, "diameter": 10}, "number of sides must be between 3 and 12"),
                       ({"kind": "rounded_rect", "width": 10, "depth": 10, "radius": 9}, "too big"),
                       ({"kind": "blob"}, "must be one of"),
                       ({"kind": "regular_polygon", "sides": 5, "diameter": 10, "spin": 1}, "'spin'")):
        assert frag in problems(part({"id": "s", "op": "prism", "profile": prof, "height": 4}))[0]["reason"], prof


# ------------------------------------------------------------------------------------ editing numbers
def test_editable_values_exclude_words_and_pictures_and_set_in_changes_one_number():
    d = part({"id": "base", "op": "box", "size": [10, 20, 30]},
             {"id": "t", "op": "emboss_text", "text": "Hi", "size": 6, "face": "back"})
    ev = schema.editable_values(parse(d))
    assert ev["base.size.1"] == 20.0 and ev["t.size"] == 6 and "t.text" not in ev and "base.mode" not in ev
    doc = parse(d).to_dict()
    schema.set_in(doc, "base.size.1", 25)
    assert doc["ops"][0]["size"] == [10.0, 25, 30.0]
    for bad in ("nothing.size", "base.nothing", "base.id"):
        with pytest.raises(PartError):
            schema.set_in(doc, bad, 1)


def test_parse_is_pure_and_does_not_mutate_its_input():
    d = part(copy.deepcopy(TRAY))
    snapshot = copy.deepcopy(d)
    parse(d)
    assert d == snapshot


def test_vocabulary_is_plain_english_and_covers_every_step():
    v = schema.vocabulary()
    assert set(v["steps"]) == set(schema.OPS)
    assert v["steps"]["pot"]["what"] == "a pot"
    assert "front" in v["conventions"] and "Z is up" in v["conventions"]["axes"]


# ------------------------------------------------------------------------------------ starting from a model you already have
MESH = {"id": "model", "op": "mesh", "model": "a" * 64, "name": "Owl sign"}


def test_a_design_can_start_from_a_model_and_its_placement_is_filled_in():
    p = parse(part(MESH, {"id": "hole", "op": "cylinder", "diameter": 5, "height": 30, "mode": "cut"}))
    assert p.ops[0] == {**MESH, "at": [0.0, 0.0, 0.0], "rotate_z": 0.0, "scale": 1.0}
    assert parse(part({**MESH, "scale": 2.5, "at": [10, 0, 0]})).ops[0]["scale"] == 2.5


def test_the_model_step_is_first_only_and_a_hash_never_a_path():
    """MUTATION: drop the first-only rule -> a second model is accepted; accept any string as the model -> a path gets in."""
    assert "FIRST step" in problems(part(BOX, MESH))[0]["reason"]
    assert "uploaded to this design" in problems(part({**MESH, "model": "/Users/alex/Documents/x.stl"}))[0]["reason"]
    assert "between 0.05 and 20" in problems(part({**MESH, "scale": 0}))[0]["reason"]


def test_rounding_bevelling_and_hollowing_after_a_model_are_refused_in_words():
    for op in ({"id": "r", "op": "fillet", "edges": "top", "radius": 1}, {"id": "c", "op": "chamfer", "edges": "all", "length": 1},
               {"id": "h", "op": "hollow", "wall": 2, "open_side": "top"}):
        why = problems(part(MESH, op))[0]["reason"]
        assert "no edges or faces to pick" in why and "Holes, added shapes, lettering" in why
    # the same steps after a shape made here are still fine
    parse(part(BOX, {"id": "r", "op": "fillet", "edges": "top", "radius": 1}))


def test_the_vocabulary_says_which_step_starts_from_a_model():
    v = schema.vocabulary()["steps"]
    assert v["mesh"]["starts_from_model"] is True and v["mesh"]["first_only"] is True
    assert sorted(v["mesh"]["not_after"]) == ["chamfer", "fillet", "hollow"]
    assert [f["kind"] for f in v["mesh"]["fields"]][:2] == ["model", "text"]
    assert not any("starts_from_model" in s for k, s in v.items() if k != "mesh")
