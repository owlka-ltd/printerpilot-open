"""The ``loft`` and ``sweep`` steps as the hub checks them, before any kernel: each end of a loft and a sweep's profile must
be exactly ONE closed outline, a sweep's path must be ONE open chain of lines and arcs, a sweep that would fold into itself
is refused in words before the kernel is asked (the kernel hands such a solid back as if it were sound), and variables and
links drive their measurements. Pure Python and numpy, no kernel."""
import copy

import pytest

from cad_helpers import part
from printerpilot_hub.cad import schema, sketch
from printerpilot_hub.cad.schema import PartError, parse


def rect(x0, y0, w, d):
    return schema._rect_sketch(x0, y0, w, d)


def default(op, name):
    return copy.deepcopy(schema.SPECS[op][name].default)


def loft(**kw):
    return {"id": "lo", "op": "loft", "bottom": default("loft", "bottom"), "top": default("loft", "top"), "height": 30, **kw}


def sweep(**kw):
    return {"id": "sw", "op": "sweep", "profile": default("sweep", "profile"), "path": default("sweep", "path"), **kw}


def polyline(*pts, closed=False):
    """A path (or outline) of straight lines through these points, with no rules: built as drawn."""
    names = [f"p{i}" for i in range(len(pts))]
    ents = [{"id": f"l{i}", "type": "line", "a": names[i], "b": names[i + 1]} for i in range(len(pts) - 1)]
    if closed:
        ents.append({"id": f"l{len(pts)}", "type": "line", "a": names[-1], "b": names[0]})
    return {"plane": "flat", "points": dict(zip(names, [list(p) for p in pts])), "entities": ents, "constraints": []}


def circle(r, cx=0.0, cy=0.0, cid="c1"):
    return {"plane": "flat", "points": {f"{cid}c": [cx, cy]}, "entities": [{"id": cid, "type": "circle", "centre": f"{cid}c",
                                                                            "r": r}], "constraints": []}


def reasons(doc) -> str:
    with pytest.raises(PartError) as e:
        parse(doc)
    return e.value.reason


def test_the_defaults_are_completely_defined_so_an_old_app_still_gets_a_buildable_part():
    """An app that shows a sketch as "needs a newer PrinterPilot" adds the step with the hub's defaults. Every sketch must
    solve with nothing free, and the step must parse as it is."""
    for op, name in (("loft", "bottom"), ("loft", "top"), ("sweep", "profile"), ("sweep", "path")):
        f = schema.SPECS[op][name]
        assert f.required and f.default is not None, (op, name)
        assert sketch.solve(sketch.parse_sketch(f.default))["state"] == "exact", (op, name)
    p = parse(part(loft(), sweep(at=[60, 0, 0])))
    assert "ruled" not in p.ops[0] and p.ops[0]["mode"] == "add" and p.ops[1]["mode"] == "add"
    xs = [x for x, _ in p.ops[0]["bottom"]["points"].values()]
    assert max(xs) - min(xs) == pytest.approx(40) and next(e for e in p.ops[1]["profile"]["entities"])["r"] == 3
    m = sketch.sweep_measures(p.ops[1]["profile"], p.ops[1]["path"])
    assert m["length"] == pytest.approx(40 + 5 * 3.141592653589793) and m["reach"] == pytest.approx(3)


# ------------------------------------------------------------------------------------------ one closed outline
@pytest.mark.parametrize("field", ["bottom", "top"])
def test_a_loft_end_with_two_outlines_or_a_hole_is_refused_in_words(field):
    """MUTATION: drop the ``draws == "outline"`` count in for_step -> both parse, and this fails."""
    holed = rect(-20, -20, 40, 40)
    holed["points"]["hc"] = [0.0, 0.0]
    holed["entities"].append({"id": "h", "type": "circle", "centre": "hc", "r": 3})
    why = reasons(part(loft(**{field: holed})))
    assert f"in the {field} sketch, this sketch has 2 outlines" in why and "exactly one closed outline" in why and "'lo'" in why
    two = circle(3, -10, 0, "a")
    two["points"]["bc"] = [10.0, 0.0]
    two["entities"].append({"id": "b", "type": "circle", "centre": "bc", "r": 3})
    assert "exactly one closed outline" in reasons(part(loft(**{field: two})))


def test_a_loft_end_that_is_not_closed_is_refused():
    open_ = polyline((-10, -10), (10, -10), (10, 10))
    why = reasons(part(loft(top=open_)))
    assert "open end" in why and "in the top sketch" in why


def test_a_sweep_profile_must_be_one_closed_outline_too():
    two = circle(2, -5, 0, "a")
    two["points"]["bc"] = [5.0, 0.0]
    two["entities"].append({"id": "b", "type": "circle", "centre": "bc", "r": 2})
    assert "exactly one closed outline" in reasons(part(sweep(profile=two)))
    assert "open end" in reasons(part(sweep(profile=polyline((0, 0), (3, 0), (3, 3)))))


# ------------------------------------------------------------------------------------------ one open path
@pytest.mark.parametrize("path, words", [
    (polyline((0, 0), (0, 30), (30, 30), (30, 0), closed=True), "closed: it goes all the way round"),
    (circle(20), "cannot have a whole circle"),
    ({"plane": "flat", "points": {"a": [0, 0], "b": [0, 30], "c": [30, 30], "d": [0, 60]},
      "entities": [{"id": "l1", "type": "line", "a": "a", "b": "b"}, {"id": "l2", "type": "line", "a": "b", "b": "c"},
                   {"id": "l3", "type": "line", "a": "b", "b": "d"}], "constraints": []}, "joins 3 lines and arcs"),
    ({"plane": "flat", "points": {"a": [0, 0], "b": [0, 30], "c": [30, 0], "d": [30, 30]},
      "entities": [{"id": "l1", "type": "line", "a": "a", "b": "b"}, {"id": "l2", "type": "line", "a": "c", "b": "d"}],
      "constraints": []}, "more than one piece"),
    (polyline((0, 0), (0, 40), (20, 40), (20, 20), (-10, 20)), "crosses the line"),
    ({"plane": "flat", "points": {}, "entities": [], "constraints": []}, "path has nothing drawn"),
])
def test_a_path_that_is_not_one_open_line_is_refused_in_words(path, words):
    """MUTATION: build the path with ``walk`` (the closed-outline walker) -> the closed square passes, the others say
    "open end"; drop the closed check in walk_path -> the closed square is accepted."""
    why = reasons(part(sweep(path=path)))
    assert words in why and "'sw'" in why


def test_an_open_path_is_accepted_and_starts_at_the_end_nearer_the_middle():
    """Drawn from the far end, the path still starts at (0, 0): that end is where the profile goes."""
    p = polyline((40, 40), (0, 40), (0, 0))
    ok = parse(part(sweep(path=p))).ops[0]["path"]
    segs = sketch.walk_path(sketch.parse_sketch(ok))
    assert segs[0][1] == (0.0, 0.0) and segs[-1][2] == (40.0, 40.0)
    start, direction = sketch.piece_ends(segs[0])[:2]
    assert start == (0.0, 0.0) and direction == pytest.approx((0.0, 1.0))


# ------------------------------------------------------------------------------------------ a sweep that would fold
def test_a_bend_tighter_than_the_profile_is_refused_before_the_kernel_is_asked():
    """The kernel builds this as a 'valid' solid of the right-looking volume that passes through itself (measured:
    radius 1 bend, radius 3 circle, is_valid True). MUTATION: drop the radius check -> parse accepts it."""
    tight = default("sweep", "path")
    next(c for c in tight["constraints"] if c["id"] == "r1")["value"] = 2.0
    why = reasons(part(sweep(path=tight)))
    assert "bends round a curve of radius 2 mm" in why and "reaches 3 mm" in why and "fold into itself" in why
    parse(part(sweep(path=tight, profile=circle(1.5))))           # a thinner outline goes round the same bend


def test_a_sharp_corner_with_too_little_path_beside_it_is_refused():
    """A mitred right-angle corner eats the profile's reach from each side. MUTATION: drop the corner check -> accepted."""
    short = polyline((0, 0), (0, 2), (30, 2))
    why = reasons(part(sweep(path=short)))
    assert "sharp corners need 3 mm" in why and "is 2 mm" in why
    parse(part(sweep(path=polyline((0, 0), (0, 30), (30, 30)))))  # the same L, long enough: fine


def test_a_corner_that_turns_almost_straight_back_is_refused():
    back = polyline((0, 0), (0, 40), (8, 0))
    assert "turns back by" in reasons(part(sweep(path=back))) and "135" in reasons(part(sweep(path=back)))


def test_a_path_that_comes_back_near_itself_is_refused():
    """A hook-shaped path whose last piece ends 4 mm from its first, swept with a 6 mm wide circle. Every corner is a
    right angle with long pieces either side, so only the "comes back near itself" check sees it. MUTATION: drop that
    check -> accepted."""
    hook = polyline((0, 0), (0, 60), (30, 60), (30, 30), (4, 30))
    why = reasons(part(sweep(path=hook, profile=circle(3))))
    assert "comes back to within 4 mm of itself" in why and "run into itself" in why
    parse(part(sweep(path=polyline((0, 0), (0, 60), (30, 60), (30, 30), (8, 30)), profile=circle(3))))


def test_the_profile_and_path_are_checked_after_both_are_solved():
    """The fold check runs on the SOLVED sketches, so a measurement that moves the bend is what is judged."""
    loose = default("sweep", "path")
    next(c for c in loose["constraints"] if c["id"] == "r1")["value"] = 4.0
    loose["points"]["pc"] = [10.0, 20.0]                            # drawn at radius 10; the rule makes it 4
    parse(part(sweep(path=loose)))
    next(c for c in loose["constraints"] if c["id"] == "r1")["value"] = 2.5
    assert "radius 2.5 mm" in reasons(part(sweep(path=loose)))


# ------------------------------------------------------------------------------------------ the rest of the step
def test_loft_and_sweep_add_or_cut_and_can_be_repeated():
    ok = parse(part({"id": "b", "op": "box", "size": [80, 80, 10]}, loft(mode="cut", height=5, at=[0, 0, 6]),
                    {"id": "row", "op": "repeat_row", "copies": 2, "step": [0, 0, 1]}))
    assert ok.ops[1]["mode"] == "cut"
    assert "loft" in schema.REPEATABLE and "sweep" in schema.REPEATABLE
    assert "first step has to make something solid" in reasons(part(sweep(mode="cut")))
    assert "the height must be between 0.4 and 600 mm" in reasons(part(loft(height=0.1)))
    assert "I do not know what 'ruled' means" in reasons(part(loft(ruled=True)))
    assert "I do not know what 'rotate_z' means" in reasons(part(sweep(rotate_z=10)))


def test_the_vocabulary_says_what_each_sketch_field_holds():
    v = schema.vocabulary()["steps"]
    fields = {(op, f["name"]): f for op in ("loft", "sweep", "extrude") for f in v[op]["fields"]}
    for key in (("loft", "bottom"), ("loft", "top"), ("sweep", "profile")):
        doc = fields[key]["sketch"]
        assert doc["draws"] == "outline" and "exactly one closed outline" in doc["one"] and "holes" not in doc, key
    path = fields[("sweep", "path")]["sketch"]
    assert path["draws"] == "path" and path["drawn_on"] == "side" and "open" in path["path"] and "two free ends" in path["path"]
    assert "seen from the front" in path["axes"] and "back is up" in path["axes"]
    assert fields[("sweep", "profile")]["sketch"]["drawn_on"] == "across"
    assert fields[("extrude", "sketch")]["sketch"]["draws"] == "outlines" and "holes" in fields[("extrude", "sketch")]["sketch"]
    assert [f["name"] for f in v["loft"]["fields"]] == ["bottom", "top", "height", "at", "rotate_z", "mode"]
    assert [f["name"] for f in v["sweep"]["fields"]] == ["profile", "path", "at", "mode"]


# ------------------------------------------------------------------------------------------ variables and links
def test_variables_drive_a_loft_ends_and_a_sweeps_path():
    """The #372 machinery, by field name: <step>.bottom.d1, <step>.top.d2, <step>.path.d1, <step>.profile.r1, and plain
    numbers like <step>.height. MUTATION: hard-code the sketch field name back to "sketch" in _target -> refused."""
    doc = part(loft(), sweep(at=[80, 0, 0]))
    doc["variables"] = [{"name": "w", "value": 50}, {"name": "grip", "value": 2.5}]
    doc["links"] = {"lo.bottom.d1": "w", "lo.bottom.d2": "w", "lo.top.d1": "w/2", "lo.height": "w*0.8",
                    "sw.path.d1": "w/2", "sw.profile.r1": "grip"}
    p = parse(doc)
    xs = [x for x, _ in p.ops[0]["bottom"]["points"].values()]
    assert max(xs) - min(xs) == pytest.approx(50, abs=1e-6)
    assert p.ops[0]["height"] == 40
    top_xs = [x for x, _ in p.ops[0]["top"]["points"].values()]
    assert max(top_xs) - min(top_xs) == pytest.approx(25, abs=1e-6)
    m = sketch.sweep_measures(p.ops[1]["profile"], p.ops[1]["path"])
    assert m["reach"] == pytest.approx(2.5, abs=1e-6) and m["length"] == pytest.approx(25 + 20 + 5 * 3.141592653589793)


def test_a_link_that_makes_the_sweep_fold_names_the_link():
    doc = part(sweep())
    doc["variables"] = [{"name": "grip", "value": 12}]
    doc["links"] = {"sw.profile.r1": "grip"}
    with pytest.raises(PartError) as e:
        parse(doc)
    why = e.value.problems[0]["reason"]
    assert "bends round a curve of radius 10 mm" in why and "(Linked: 'r1' from 'grip' = 12.)" in why
