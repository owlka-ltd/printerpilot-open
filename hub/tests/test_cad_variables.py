"""Variables and links (M4-1): one number drives the part. Pure Python (the sketch solver is numpy), no kernel."""
import copy

import pytest

from printerpilot_hub.cad import ai as cad_ai
from printerpilot_hub.cad import schema
from printerpilot_hub.cad.schema import PartError, parse
from printerpilot_hub.cad.service import CadService

PEN_TRAY = {
    "schema": 1, "name": "Pen tray",
    "variables": [{"name": "wall", "value": 2}, {"name": "pen_d", "value": 10},
                  {"name": "width", "formula": "pen_d*3 + 2*wall"}, {"name": "depth", "value": 40}],
    "links": {"tray1.wall": "wall", "tray1.size.0": "width", "tray1.size.1": "depth", "base.sketch.d1": "width/2",
              "base.at.2": "-3"},
    "ops": [{"id": "tray1", "op": "tray", "size": [1, 1, 20], "wall": 9, "floor": 2},
            {"id": "base", "op": "extrude", "height": 3}],
}


def problems(doc):
    with pytest.raises(PartError) as e:
        parse(doc)
    return e.value.problems


def with_var(doc, name, value):
    d = copy.deepcopy(doc)
    v = next(v for v in d["variables"] if v["name"] == name)
    v.pop("formula", None)
    v["value"] = value
    return d


def test_changing_width_moves_every_number_that_follows_it_tray_and_sketch():
    """MUTATION: skip _apply_links in parse and the tray keeps its literal 1 x 1 size (refused, a 1 mm tray)."""
    p = parse(PEN_TRAY)
    assert p.ops[0]["size"] == [34.0, 40.0, 20.0] and p.ops[0]["wall"] == 2.0
    d1 = next(c for c in p.ops[1]["sketch"]["constraints"] if c["id"] == "d1")
    assert d1["value"] == 17.0
    xs = [x for x, _ in p.ops[1]["sketch"]["points"].values()]
    assert max(xs) - min(xs) == pytest.approx(17.0, abs=1e-6)          # the sketch re-solved to the new measurement
    assert p.ops[1]["at"] == [0.0, 0.0, -3.0]

    q = parse(with_var(PEN_TRAY, "pen_d", 20))                            # width = 20*3 + 4 = 64
    assert q.ops[0]["size"][0] == 64.0
    xs = [x for x, _ in q.ops[1]["sketch"]["points"].values()]
    assert max(xs) - min(xs) == pytest.approx(32.0, abs=1e-6)
    assert next(v for v in q.variables if v["name"] == "width")["value"] == 64.0


def test_a_linked_number_out_of_range_names_the_variable_it_came_from():
    p = problems(with_var(PEN_TRAY, "wall", 0.3))
    assert p[0]["path"] == "ops[0].wall"
    assert "the wall thickness (from 'wall' = 0.3) must be between 0.4 and 30 mm" in p[0]["reason"]
    p = problems(with_var(PEN_TRAY, "pen_d", 300))
    assert "(from 'width' = 904) must be between 4 and 600" in p[0]["reason"]
    view = schema.variables_view(with_var(PEN_TRAY, "wall", 0.3), problems(with_var(PEN_TRAY, "wall", 0.3)))
    assert next(v for v in view if v["name"] == "wall")["problem"].endswith("not 0.3.")


def test_a_sketch_link_that_breaks_the_sketch_says_which_link():
    d = copy.deepcopy(PEN_TRAY)
    d["links"]["base.sketch.d1"] = "width*100"
    p = problems(d)
    assert p[0]["path"] == "ops[1].sketch" and "(Linked: 'd1' from 'width*100' = 3400.)" in p[0]["reason"]


@pytest.mark.parametrize("key,text,fragment", [
    ("tray1.colour", "1", "names 'colour', which the step 'tray1' does not have"),
    ("nope.wall", "1", "names a step 'nope' that this part does not have"),
    ("base.sketch.k2", "3", "has no measurement, so it cannot follow a formula"),
    ("base.sketch.zz", "3", "'zz', which is not a rule in that sketch"),
    ("tray1.size.3", "3", "only a number can follow a formula"),
    ("tray1.size", "3", "only a number can follow a formula"),
    ("tray1.floor", "wall/0", "The formula for 'tray1.floor' (wall/0): it divides by zero."),
    ("tray1.floor", "ghost", "'ghost' is not a variable"),
    ("tray1.floor", "__import__('os')", "cannot be used in a formula"),
])
def test_a_bad_link_is_refused_in_words(key, text, fragment):
    d = copy.deepcopy(PEN_TRAY)
    d["links"][key] = text
    p = problems(d)
    assert any(fragment in x["reason"] and x["path"] == f"links.{key}" for x in p), p


def test_links_must_be_a_mapping_and_a_step_cannot_be_called_var():
    assert "links must say" in problems({**PEN_TRAY, "links": ["wall"]})[0]["reason"]
    d = copy.deepcopy(PEN_TRAY)
    d["ops"][1]["id"] = "var"
    d["links"] = {"tray1.wall": "wall"}
    assert any("cannot be called 'var'" in x["reason"] for x in problems(d))


def test_a_cycle_in_a_part_is_refused_and_nothing_is_built():
    d = copy.deepcopy(PEN_TRAY)
    d["variables"][0] = {"name": "wall", "formula": "width / 10"}
    p = problems(d)
    assert "'wall' depends on 'width', which depends on 'wall'" in p[0]["reason"] and p[0]["path"] == "variables.wall"


def test_to_dict_round_trips_variables_and_links_and_step_fields_hold_numbers():
    """MUTATION: drop variables/links from Part.to_dict and a saved design loses them on its first save."""
    out = parse(PEN_TRAY).to_dict()
    assert out["links"] == PEN_TRAY["links"]
    assert out["variables"][2] == {"name": "width", "formula": "pen_d*3 + 2*wall", "value": 34.0}
    assert parse(out).to_dict() == out
    assert out["ops"][0]["size"] == [34.0, 40.0, 20.0]                     # an old app reads numbers, as today
    # a document from a NEWER build keeps unknown top-level keys beside the variables
    assert parse({**PEN_TRAY, "x_future": 1}).to_dict()["x_future"] == 1


def test_a_part_without_variables_is_exactly_what_it_was():
    plain = {k: v for k, v in PEN_TRAY.items() if k not in ("variables", "links")}
    plain["ops"] = [{"id": "tray1", "op": "tray", "size": [34, 40, 20], "wall": 2, "floor": 2}]
    out = parse(plain).to_dict()
    assert "variables" not in out and "links" not in out


def test_editable_values_name_each_variable_and_set_in_sets_it():
    p = parse(PEN_TRAY)
    ev = schema.editable_values(p)
    assert ev["var.width"] == 34.0 and ev["var.wall"] == 2.0 and ev["tray1.wall"] == 2.0
    doc = p.to_dict()
    schema.set_in(doc, "var.wall", 3)
    q = parse(doc)
    assert q.ops[0]["wall"] == 3.0 and q.ops[0]["size"][0] == 36.0
    schema.set_in(doc, "var.width", 50)                                   # a number replaces the formula
    assert next(v for v in doc["variables"] if v["name"] == "width") == {"name": "width", "value": 50}
    with pytest.raises(PartError, match="no variable called 'nope'"):
        schema.set_in(doc, "var.nope", 1)


def test_the_chat_can_change_a_variable_and_everything_follows():
    p = parse(PEN_TRAY)
    assert "var.pen_d" in cad_ai.allowed_specs(p) and cad_ai._labels(p)["var.width"][0].startswith("the variable 'width'")
    q = cad_ai.apply_edits(p, {"var.pen_d": 12})
    assert q.ops[0]["size"][0] == 40.0 and q.links == p.links


# ------------------------------------------------------------------------------------ an older app's edit
def test_an_old_app_setting_a_linked_number_drops_the_link_and_says_so():
    """MUTATION: skip release_overridden_links in revise and the variable silently puts 2 back over the customer's 3."""
    p = parse(PEN_TRAY)
    doc, sentence = CadService.apply_change(p, {"type": "set", "values": {"tray1.wall": 3}})
    released = schema.release_overridden_links(p, doc)
    assert released == ["the wall thickness of 'tray1' no longer follows 'wall'"]
    q = parse(doc)
    assert q.ops[0]["wall"] == 3.0 and "tray1.wall" not in q.links and q.links["tray1.size.0"] == "width"


def test_an_old_app_replacing_the_steps_with_a_changed_linked_number_drops_only_that_link():
    p = parse(PEN_TRAY)
    ops = copy.deepcopy(p.to_dict()["ops"])                       # what an old editor sends back: numbers, no links
    ops[0]["size"][1] = 55
    doc, _ = CadService.apply_change(p, {"type": "replace", "ops": ops})
    assert schema.release_overridden_links(p, doc) == ["the outer size (back) of 'tray1' no longer follows 'depth'"]
    q = parse(doc)
    assert q.ops[0]["size"] == [34.0, 55.0, 20.0] and set(q.links) == set(PEN_TRAY["links"]) - {"tray1.size.1"}


def test_an_unchanged_or_formula_consistent_number_keeps_its_link():
    p = parse(PEN_TRAY)
    doc, _ = CadService.apply_change(p, {"type": "replace", "ops": copy.deepcopy(p.to_dict()["ops"])})
    assert schema.release_overridden_links(p, doc) == []
    doc, _ = CadService.apply_change(p, {"type": "set", "values": {"var.wall": 3, "tray1.wall": 3}})
    assert schema.release_overridden_links(p, doc) == []           # a newer app wrote the formula's own new number


def test_removing_a_linked_step_drops_its_links_rather_than_refusing_the_change():
    p = parse(PEN_TRAY)
    doc, _ = CadService.apply_change(p, {"type": "remove", "ids": ["base"]})
    words = schema.release_overridden_links(p, doc)
    assert words == ["'base.sketch.d1' no longer follows 'width/2', because its step was removed",
                     "'base.at.2' no longer follows '-3', because its step was removed"]
    assert set(parse(doc).links) == {"tray1.wall", "tray1.size.0", "tray1.size.1"}


def test_the_vocabulary_publishes_the_grammar_and_its_limits():
    v = schema.vocabulary()["variables"]
    assert v["functions"] == ["min", "max", "abs", "round", "floor", "ceil", "sqrt", "sin", "cos", "tan"]
    assert v["limits"] == {"characters": 120, "depth": 20, "variables": 40, "links": 200, "largest": 100000.0}


def test_a_newer_editor_replaces_the_variables_and_links_with_the_steps():
    p = parse(PEN_TRAY)
    d = p.to_dict()
    links = {**d["links"], "tray1.floor": "wall"}
    doc, sentence = CadService.apply_change(p, {"type": "replace", "ops": d["ops"], "links": links,
                                                "variables": [*d["variables"][:3], {"name": "depth", "value": 50}]})
    assert "changed the variables" in sentence.lower() and "changed the links" in sentence.lower()
    assert schema.release_overridden_links(p, doc) == []
    q = parse(doc)
    assert q.ops[0]["floor"] == 2.0 and q.ops[0]["size"][1] == 50.0 and q.links["tray1.floor"] == "wall"
