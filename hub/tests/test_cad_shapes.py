"""The shape catalogue as DATA: every entry declared properly, every default valid, nothing that could carry code, and the
step in the part language that uses it. Pure Python, no kernel (test_cad_shapes_build.py builds every entry)."""
import copy
import re

import pytest

from printerpilot_hub.cad import schema
from printerpilot_hub.cad.schema import PartError, parse
from printerpilot_hub.cad.shapes import defs_sketch
from printerpilot_hub.cad.shapes.catalogue import CATALOGUE, CATEGORIES
from printerpilot_hub.cad.shapes.model import KINDS, Catalogue, check_param, check_params

from cad_helpers import part

SHAPES = CATALOGUE.shapes
IDS = [s.id for s in SHAPES]
UNITS = {"mm", "degrees", "%", ""}
FORBIDDEN_TOKENS = {"script", "code", "expr", "expression", "eval", "exec", "python", "shell", "command", "cmd", "path_",
                    "file", "filename", "url", "import", "macro", "gcode"}


def shape_op(kind, params=None, **extra):
    return {"id": "body", "op": "shape", "kind": kind, "params": params if params is not None else {}, **extra}


# ------------------------------------------------------------------------------------------------ the library is big
def test_the_library_is_dozens_of_shapes_in_a_structure_not_a_flat_list():
    assert len(SHAPES) >= 80
    assert len(CATEGORIES) >= 8
    counts = {c.id: sum(1 for s in SHAPES if s.category == c.id) for c in CATEGORIES}
    assert all(n >= 3 for n in counts.values()), counts            # no category is a stub
    assert max(counts.values()) <= 25, counts                      # and none is a long flat list again


def test_every_starting_point_the_brief_names_is_there():
    """Primitives, profiles to extrude or revolve, sketch starts and the common parametric parts."""
    needed = {"box", "cylinder", "sphere", "cone", "torus", "ramp", "pyramid", "prism", "tube", "slot",
              "capsule", "star", "heart", "vase", "bowl", "l_bracket", "flange", "spur_gear",
              "bolt", "nut", "threaded_rod", "project_box", "standoff", "hinge_leaf", "cable_clip", "knob", "tray",
              "draw_outline", "draw_smooth", "draw_stroke", "draw_spin", "ellipse", "dome", "ibeam", "tslot", "dice"}
    assert needed <= set(IDS), sorted(needed - set(IDS))


# ------------------------------------------------------------------------------------------------ declared properly
@pytest.mark.parametrize("shape", SHAPES, ids=IDS)
def test_every_entry_is_declared_in_words_a_customer_understands(shape):
    assert re.fullmatch(r"[a-z][a-z0-9_]{1,31}", shape.id)
    assert shape.name and shape.name[0].isupper() and len(shape.name) <= 40
    assert 15 <= len(shape.blurb) <= 200 and shape.blurb.endswith(".")
    assert shape.keywords == shape.keywords.lower()
    assert shape.params, "a shape with nothing to set is a picture"
    names = [p.name for p in shape.params]
    assert len(names) == len(set(names))
    for p in shape.params:
        assert p.kind in KINDS
        assert p.label and p.label[0].islower() and len(p.label) <= 70, p.label
        assert p.unit in UNITS, (p.name, p.unit)
        assert not {t for t in FORBIDDEN_TOKENS if t.rstrip("_") in p.name.split("_")}, p.name
        if p.kind in ("num", "int"):
            assert p.lo < p.hi and p.lo <= p.default <= p.hi, (shape.id, p.name)
            assert (p.unit != "") or p.kind == "int", (shape.id, p.name, "a number says what it is measured in")
        if p.kind == "int":
            assert float(p.lo).is_integer() and float(p.hi).is_integer() and float(p.default).is_integer()
        if p.kind == "bool":
            assert isinstance(p.default, bool)
        if p.kind == "choice":
            assert p.default in [c[0] for c in p.choices] and len(p.choices) >= 2
        if p.kind == "points":
            assert p.lo <= len(p.default) <= p.hi
        if p.when is not None:
            other = shape.spec(p.when[0])
            assert other is not None and other.kind in ("bool", "choice"), (shape.id, p.name)
            assert p.when[1] in ([True, False] if other.kind == "bool" else [c[0] for c in other.choices])


@pytest.mark.parametrize("shape", SHAPES, ids=IDS)
def test_every_default_is_accepted_by_the_entrys_own_checks(shape):
    clean, problems = check_params(shape, {})
    assert not problems, problems
    assert clean == shape.defaults()
    for p in shape.params:                                       # and each one alone, through the single-value check
        assert check_param(p, p.default)[1] is None


def test_no_two_shapes_share_a_name_and_every_category_is_used():
    assert len({s.name for s in SHAPES}) == len(SHAPES)
    assert {s.category for s in SHAPES} == {c.id for c in CATEGORIES}


def test_nothing_in_the_catalogue_can_carry_code_a_path_or_a_command():
    kinds = {p.kind for s in SHAPES for p in s.params}
    assert kinds <= set(KINDS) and "text" not in kinds                # no free-form string anywhere in a shape
    choices = [c[0] for s in SHAPES for p in s.params for c in p.choices]
    assert all(re.fullmatch(r"[a-z0-9_]{1,12}", c) for c in choices), [c for c in choices if not re.fullmatch(r"[a-z0-9_]{1,12}", c)]


def test_the_version_changes_exactly_when_the_catalogue_does():
    v = CATALOGUE.describe()["version"]
    assert CATALOGUE.describe()["version"] == v
    tweaked = copy.deepcopy(SHAPES)
    p0 = tweaked[0].params[0]
    object.__setattr__(p0, "hi", p0.hi + 1)
    assert Catalogue(CATEGORIES, tweaked).describe()["version"] != v
    object.__setattr__(p0, "hi", p0.hi - 1)


def test_describe_is_the_whole_contract_the_app_draws_from():
    d = CATALOGUE.describe()
    assert d["units"] == "millimetres and degrees"
    assert {c["id"] for c in d["categories"]} == {s.category for s in SHAPES}
    assert all(c["count"] > 0 and c["symbol"] and c["name"] for c in d["categories"])
    box = next(s for s in d["shapes"] if s["id"] == "box")
    w = next(p for p in box["params"] if p["name"] == "width")
    assert w["kind"] == "num" and w["unit"] == "mm" and w["min"] == 2 and w["max"] == 300 and w["default"] == 40 and w["step"] > 0
    star = next(s for s in d["shapes"] if s["id"] == "star")
    assert next(p for p in star["params"] if p["name"] == "points")["kind"] == "int"
    pot = next(s for s in d["shapes"] if s["id"] == "pot")
    hole = next(p for p in pot["params"] if p["name"] == "drain_hole")
    assert hole["when"] == {"param": "drain", "equals": True}
    spin = next(s for s in d["shapes"] if s["id"] == "draw_spin")
    assert next(p for p in spin["params"] if p["name"] == "profile")["drawing"] == "profile"
    assert {next(p for p in s["params"] if p["kind"] == "points")["drawing"] for s in d["shapes"] if s["id"].startswith("draw_")} == {
        "closed", "smooth", "open", "profile"}


# ------------------------------------------------------------------------------------------------ ranges are enforced
def test_a_value_out_of_range_is_refused_with_the_number_and_the_limit():
    clean, problems = check_params(CATALOGUE.by_id["box"], {"width": 1})
    assert problems == ["the width (left to right) must be between 2 and 300 mm, not 1."]
    _, problems = check_params(CATALOGUE.by_id["star"], {"points": 2})
    assert problems == ["the number of points must be between 3 and 16, not 2."]
    _, problems = check_params(CATALOGUE.by_id["star"], {"points": 4.5})
    assert problems == ["the number of points must be a whole number."]
    _, problems = check_params(CATALOGUE.by_id["prism"], {"measure": "diagonal"})
    assert "must be one of corners, flats" in problems[0]
    _, problems = check_params(CATALOGUE.by_id["box"], {"width": True})
    assert "must be a number" in problems[0]


def test_an_unknown_setting_is_refused_not_ignored():
    _, problems = check_params(CATALOGUE.by_id["box"], {"colour": 3})
    assert "I do not know what 'colour' means" in problems[0] and "width" in problems[0]
    _, problems = check_params(CATALOGUE.by_id["box"], "wide")
    assert problems


def test_a_combination_the_shape_cannot_take_is_refused_in_plain_english():
    _, p = check_params(CATALOGUE.by_id["spur_gear"], {"module": 1, "teeth": 8, "bore": 20})
    assert "leaves too little gear" in p[0]
    _, p = check_params(CATALOGUE.by_id["box"], {"width": 10, "depth": 10, "corner_radius": 8})
    assert "too big" in p[0]
    _, p = check_params(CATALOGUE.by_id["tray"], {"columns": 10, "rows": 10, "width": 40, "depth": 40})
    assert "compartments" in p[0]
    _, p = check_params(CATALOGUE.by_id["spur_gear"], {"module": 5, "teeth": 80})
    assert "would not fit any printer" in p[0]
    _, p = check_params(CATALOGUE.by_id["bolt"], {"diameter": 5, "length": 50, "pitch": 0.7})
    assert "more than I can build" in p[0]


# ------------------------------------------------------------------------------------------------ drawn points
def test_a_drawn_outline_that_crosses_itself_is_refused_before_the_kernel_is_asked():
    bowtie = [[-20, -20], [20, 20], [20, -20], [-20, 20]]
    _, p = check_params(CATALOGUE.by_id["draw_outline"], {"outline": bowtie})
    assert "crosses the line" in p[0] and "does not cross itself" in p[0]
    ok, p = check_params(CATALOGUE.by_id["draw_outline"], {"outline": [[0, 0], [10, 0], [0, 10]]})
    assert not p and ok["outline"] == [[0, 0], [10, 0], [0, 10]]


def test_drawn_points_are_counted_ranged_and_must_be_pairs():
    s = CATALOGUE.by_id["draw_outline"]
    assert "between 3 and 64 points" in check_params(s, {"outline": [[0, 0], [1, 1]]})[1][0]
    assert "two numbers" in check_params(s, {"outline": [[0, 0], [1, 1, 1], [2, 2]]})[1][0]
    assert "within 300 mm" in check_params(s, {"outline": [[0, 0], [1000, 1], [2, 2]]})[1][0]
    assert "enclose almost no area" in check_params(s, {"outline": [[0, 0], [10, 0], [20, 0]]})[1][0]
    assert "same place" in check_params(s, {"outline": [[0, 0], [0, 0.05], [5, 5]]})[1][0]


def test_a_profile_to_spin_must_stay_on_one_side_of_the_middle():
    s = CATALOGUE.by_id["draw_spin"]
    assert "on the right of the middle line" in check_params(s, {"profile": [[-5, 0], [5, 0], [5, 9]]})[1][0]
    assert "nothing to spin" in check_params(s, {"profile": [[0, 0], [0.5, 0], [0, 9]]})[1][0]


def test_segment_crossing_is_exact_about_touching_and_parallel():
    c = defs_sketch.segments_cross
    assert c((0, 0), (10, 10), (0, 10), (10, 0))
    assert not c((0, 0), (10, 0), (0, 5), (10, 5))
    assert c((0, 0), (10, 0), (5, 0), (15, 0))                       # collinear overlap
    assert c((0, 0), (10, 0), (10, 0), (10, 10))                     # touching at an end
    assert not c((0, 0), (1, 1), (2, 2), (3, 3))                     # collinear, apart


# ------------------------------------------------------------------------------------------------ the step in the language
def test_a_shape_step_parses_fills_defaults_and_round_trips():
    p = parse(part(shape_op("spur_gear", {"teeth": 24})))
    o = p.ops[0]
    assert o["kind"] == "spur_gear" and o["params"]["teeth"] == 24 and o["params"]["module"] == 2 and o["at"] == [0, 0, 0]
    assert parse(p.to_dict()).to_dict() == p.to_dict()
    assert parse(part(shape_op("box"))).ops[0]["params"]["height"] == 20          # no params at all is all defaults


def test_a_shape_step_refuses_in_the_steps_own_words():
    with pytest.raises(PartError) as e:
        parse(part(shape_op("spur_gear", {"teeth": 3})))
    r = e.value.problems[0]
    assert r["path"] == "ops[0].params" and "the spur gear" in r["reason"] and "between 8 and 80" in r["reason"]
    with pytest.raises(PartError) as e:
        parse(part(shape_op("flux_capacitor")))
    assert "must be one of" in e.value.reason
    with pytest.raises(PartError) as e:
        parse(part({"id": "body", "op": "shape", "params": {}}))
    assert "kind of shape is missing" in e.value.reason
    with pytest.raises(PartError) as e:
        parse(part(shape_op("box", {"width": 10, "depth": 10, "corner_radius": 8})))
    assert "corner rounding" in e.value.reason


def test_the_first_step_may_be_a_shape_but_not_a_cut():
    with pytest.raises(PartError):
        parse(part(shape_op("cylinder", mode="cut")))
    parse(part(shape_op("box", {"width": 60}), {**shape_op("cylinder", {"diameter": 10}), "id": "hole", "mode": "cut"}))


def test_shape_numbers_are_editable_by_name_and_the_shape_itself_is_not():
    p = parse(part(shape_op("spur_gear")))
    ev = schema.editable_values(p)
    assert ev["body.params.teeth"] == 20 and ev["body.params.module"] == 2 and "body.kind" not in ev and "body.mode" not in ev
    doc = p.to_dict()
    schema.set_in(doc, "body.params.teeth", 30)
    assert parse(doc).ops[0]["params"]["teeth"] == 30
    for bad in ("body.params.nothing", "nothing.params.teeth", "body.kind"):
        with pytest.raises(PartError):
            schema.set_in(doc, bad, 1)
    doc2 = parse(part(shape_op("draw_outline"))).to_dict()
    assert not any(k.startswith("body.params.outline") for k in schema.editable_values(parse(doc2)))   # drawn points are the customer's


def test_the_ai_may_change_a_shapes_numbers_within_their_ranges_and_never_the_shape():
    from printerpilot_hub.cad import ai
    specs = ai.allowed_specs(parse(part(shape_op("spur_gear"))))
    assert "body.params.teeth" in specs and specs["body.params.teeth"].minimum == 8 and specs["body.params.teeth"].maximum == 80
    assert "body.kind" not in specs and "body.mode" not in specs
    flange = ai.allowed_specs(parse(part(shape_op("standoff"))))
    assert flange["body.params.shape"].choices == ("round", "hex")


def test_the_vocabulary_lists_the_step_without_listing_every_shape_inside_it():
    v = schema.vocabulary()
    assert v["steps"]["shape"]["what"] == "a ready-made shape"
    fields = {f["name"]: f for f in v["steps"]["shape"]["fields"]}
    assert set(fields["kind"]["choices"]) == set(IDS) and fields["params"]["kind"] == "params"


# ------------------------------------------------------------------------------------------------ the app's copy
def test_the_apps_test_copy_of_the_catalogue_is_the_current_one():
    """PrinterPilotTests decodes this very file, so the phone's decoder is tested against what the hub really serves. If
    this fails, the catalogue changed: run `cd hub && .venv/bin/python3 scripts/export_shape_catalogue.py` and commit it."""
    import json
    from pathlib import Path
    fixture = Path(__file__).resolve().parents[2] / "PrinterPilotTests" / "Fixtures" / "shape-catalogue.json"
    assert fixture.is_file(), "run hub/scripts/export_shape_catalogue.py"
    assert json.loads(fixture.read_text(encoding="utf-8")) == json.loads(json.dumps(CATALOGUE.describe())), (
        "the catalogue changed: run hub/scripts/export_shape_catalogue.py")
