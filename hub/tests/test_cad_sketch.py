"""Constrained sketches (cad/sketch.py) and POST /v1/cad/sketch/solve.

Every geometric check here is computed from the solved coordinates with plain arithmetic, never by calling the solver's
own residuals, so a broken residual cannot mark its own homework."""
import math
import time
from pathlib import Path

import pytest

from printerpilot_hub.cad import sketch as S
from printerpilot_hub.cad.shapes.defs_sketch import outline_problem

RECT = [[0, 0], [50, 0], [50, 30], [0, 30]]


def rect(drop_height=False, extra=(), points=None):
    pts = points or {"p1": [0, 0], "p2": [48, 1], "p3": [52, 33], "p4": [-1, 29]}
    cons = [{"id": "f", "type": "fixed", "a": "p1"},
            {"id": "h1", "type": "horizontal", "on": "l1"}, {"id": "h3", "type": "horizontal", "on": "l3"},
            {"id": "v2", "type": "vertical", "on": "l2"}, {"id": "v4", "type": "vertical", "a": "p4", "b": "p1"},
            {"id": "w", "type": "distance", "on": "l1", "value": 50}]
    if not drop_height:
        cons.append({"id": "hgt", "type": "distance", "a": "p2", "b": "p3", "value": 30})
    return {"plane": "flat", "points": pts,
            "entities": [{"id": f"l{i + 1}", "type": "line", "a": f"p{i + 1}", "b": f"p{(i + 1) % 4 + 1}"} for i in range(4)],
            "constraints": cons + list(extra)}


def close(p, q, tol=1e-6):
    return math.dist(p, q) < tol


# ---------------------------------------------------------------------------------------------------- the rectangle
def test_rectangle_fully_defined_lands_on_exact_corners():
    out = S.solve_document(rect())
    assert out["state"] == "exact" and out["dof"] == 0 and out["free"] == [] and out["conflicts"] == []
    for pid, want in zip(("p1", "p2", "p3", "p4"), RECT):
        assert close(out["points"][pid], want, 1e-7), (pid, out["points"][pid])
    assert "completely defined" in out["words"]


def test_rectangle_missing_one_measurement_has_one_freedom_and_names_what_moves():
    out = S.solve_document(rect(drop_height=True))
    assert out["state"] == "under" and out["dof"] == 1
    assert out["free"] == ["p3", "p4"]                       # the top edge can slide up and down; p1, p2 cannot move
    assert out["words"].startswith("1 more measurement or rule would fix this sketch completely.")
    assert "p3, p4" in out["words"]
    p = out["points"]
    assert abs(p["p3"][1] - p["p4"][1]) < 1e-7 and close(p["p2"], [50, 0], 1e-7)


def test_two_missing_measurements_count_two():
    doc = rect(drop_height=True)
    doc["constraints"] = [c for c in doc["constraints"] if c["id"] != "w"]
    out = S.solve_document(doc)
    assert out["state"] == "under" and out["dof"] == 2
    assert out["words"].startswith("2 more measurements or rules would fix this sketch completely.")


def test_a_conflicting_extra_distance_is_over_and_named():
    solved = S.solve_document(rect())["points"]              # as the app sends it: the last solved positions
    out = S.solve_document(rect(points=solved, extra=[{"id": "bad", "type": "distance", "on": "l3", "value": 60}]))
    assert out["state"] == "over"
    assert "bad" in out["conflicts"]
    assert "bad" in out["words"]
    assert out["points"] == solved                           # a compromise is never handed back as the drawing


def test_a_redundant_but_consistent_rule_is_not_over():
    out = S.solve_document(rect(extra=[{"id": "same", "type": "distance", "on": "l3", "value": 50}]))
    assert out["state"] == "exact" and out["dof"] == 0


def test_an_untouched_point_stays_exactly_where_it_was_drawn():
    doc = rect()
    doc["points"]["lonely"] = [12.345, -6.789]
    out = S.solve_document(doc)
    assert out["points"]["lonely"] == [12.345, -6.789]
    assert out["dof"] == 2 and out["free"] == ["lonely"]


# ---------------------------------------------------------------------------------------------------- every rule
def _line_dir(p, a, b):
    return (p[b][0] - p[a][0], p[b][1] - p[a][1])


def _dist_to_line(q, a, b):
    d = (b[0] - a[0], b[1] - a[1])
    return abs(d[0] * (q[1] - a[1]) - d[1] * (q[0] - a[0])) / math.hypot(*d)


def test_tangent_line_and_arc_meeting_at_a_point():
    doc = {"points": {"p1": [0, 0], "p2": [40, 1], "c": [41, 12], "p3": [52, 10]},
           "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"},
                        {"id": "a1", "type": "arc", "centre": "c", "a": "p2", "b": "p3"}],
           "constraints": [{"id": "f", "type": "fixed", "a": "p1"}, {"id": "h", "type": "horizontal", "on": "l1"},
                           {"id": "t", "type": "tangent", "a": "l1", "b": "a1"},
                           {"id": "r", "type": "radius", "on": "a1", "value": 10},
                           {"id": "len", "type": "distance", "on": "l1", "value": 40}]}
    out = S.solve_document(doc)
    p = out["points"]
    assert out["state"] == "under" and out["dof"] == 1 and out["free"] == ["p3"]   # p3 may slide round the arc
    assert abs(_dist_to_line(p["c"], p["p1"], p["p2"]) - 10) < 1e-6                # centre one radius off the line
    assert abs(math.dist(p["c"], p["p2"]) - 10) < 1e-6 and abs(math.dist(p["c"], p["p3"]) - 10) < 1e-6
    assert close(p["c"], [40, 10])                                                 # touching AT p2, not crossing


def test_tangent_line_and_circle_not_sharing_a_point():
    doc = {"points": {"p1": [0, 0], "p2": [60, 2], "c": [30, 14]},
           "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"},
                        {"id": "c1", "type": "circle", "centre": "c", "r": 9}],
           "constraints": [{"id": "f1", "type": "fixed", "a": "p1"}, {"id": "f2", "type": "fixed", "a": "p2"},
                           {"id": "t", "type": "tangent", "a": "c1", "b": "l1"},
                           {"id": "d", "type": "diameter", "on": "c1", "value": 20}]}
    out = S.solve_document(doc)
    p = out["points"]
    assert out["radii"]["c1"] == pytest.approx(10, abs=1e-9)
    assert abs(_dist_to_line(p["c"], p["p1"], p["p2"]) - 10) < 1e-6
    assert out["state"] == "under" and out["free"] == ["c"]                         # it can roll along the line


def test_every_rule_holds_after_a_solve():
    doc = {"points": {"a": [0, 0], "b": [41, 2], "c": [39, 29], "d": [2, 31], "m": [20, 3], "s1": [10, 40],
                      "s2": [30, 42], "e": [60, 0], "f": [70, 35], "o": [100, 10], "q": [113, 12], "u": [80, 60],
                      "v": [81, 60]},
           "entities": [{"id": "ab", "type": "line", "a": "a", "b": "b"}, {"id": "bc", "type": "line", "a": "b", "b": "c"},
                        {"id": "cd", "type": "line", "a": "c", "b": "d"}, {"id": "ef", "type": "line", "a": "e", "b": "f"},
                        {"id": "circ", "type": "circle", "centre": "o", "r": 11}],
           "constraints": [
               {"id": "k1", "type": "fixed", "a": "a"},
               {"id": "k2", "type": "horizontal", "on": "ab"},
               {"id": "k3", "type": "perpendicular", "a": "ab", "b": "bc"},
               {"id": "k4", "type": "parallel", "a": "cd", "b": "ab"},
               {"id": "k5", "type": "equal", "a": "ab", "b": "bc"},
               {"id": "k6", "type": "midpoint", "a": "m", "on": "ab"},
               {"id": "k7", "type": "symmetric", "a": "s1", "b": "s2", "on": "bc"},
               {"id": "k8", "type": "angle", "a": "ab", "b": "ef", "value": 70},
               {"id": "k9", "type": "point_on", "a": "q", "on": "circ"},
               {"id": "k10", "type": "diameter", "on": "circ", "value": 26},
               {"id": "k11", "type": "distance_x", "a": "a", "b": "e", "value": 60},
               {"id": "k12", "type": "distance_y", "a": "a", "b": "e", "value": -1.5},
               {"id": "k13", "type": "coincident", "a": "u", "b": "v"},
               {"id": "k14", "type": "distance", "a": "a", "b": "b", "value": 40},
               {"id": "k15", "type": "vertical", "a": "c", "b": "b"},
               {"id": "k16", "type": "point_on", "a": "d", "on": "cd"},
               {"id": "k17", "type": "distance", "on": "ef", "value": 25},
           ]}
    out = S.solve_document(doc)
    assert out["state"] in ("under", "exact"), out
    p, r = out["points"], out["radii"]
    ab, bc, cd, ef = (_line_dir(p, *x) for x in (("a", "b"), ("b", "c"), ("c", "d"), ("e", "f")))
    cross = lambda u, v: u[0] * v[1] - u[1] * v[0]                     # noqa: E731
    dot = lambda u, v: u[0] * v[0] + u[1] * v[1]                       # noqa: E731
    assert close(p["a"], [0, 0])
    assert abs(ab[1]) < 1e-7 and abs(math.hypot(*ab) - 40) < 1e-6
    assert abs(dot(ab, bc)) < 1e-6 and abs(cross(cd, ab)) < 1e-6
    assert abs(math.hypot(*ab) - math.hypot(*bc)) < 1e-6
    assert close(p["m"], [(p["a"][0] + p["b"][0]) / 2, (p["a"][1] + p["b"][1]) / 2])
    mid = [(p["s1"][0] + p["s2"][0]) / 2, (p["s1"][1] + p["s2"][1]) / 2]
    assert _dist_to_line(mid, p["b"], p["c"]) < 1e-6 and abs(dot(_line_dir(p, "s1", "s2"), bc)) < 1e-6
    ang = math.degrees(math.acos(abs(dot(ab, ef)) / (math.hypot(*ab) * math.hypot(*ef))))
    assert abs(ang - 70) < 1e-6
    # ...and on the side it was drawn (ef leans up and right from a horizontal ab), not its mirror image at 110
    assert abs(math.degrees(math.atan2(cross(ab, ef), dot(ab, ef))) % 180 - 70) < 1e-6
    assert r["circ"] == pytest.approx(13, abs=1e-9) and abs(math.dist(p["o"], p["q"]) - 13) < 1e-6
    assert abs(p["e"][0] - p["a"][0] - 60) < 1e-7 and abs(p["e"][1] - p["a"][1] + 1.5) < 1e-7
    assert close(p["u"], p["v"])
    assert abs(p["c"][0] - p["b"][0]) < 1e-7
    assert abs(math.hypot(*ef) - 25) < 1e-6


# ---------------------------------------------------------------------------------------------------- 64 points
def comb(n_teeth=15):
    pts = []
    for t in range(n_teeth):
        x0 = t * 10
        pts += [(x0, 30), (x0 + 5, 30), (x0 + 5, 10), (x0 + 10, 10)]
    pts += [(150, 30), (155, 30), (155, -10), (0, -10)]
    drawn = {f"p{i}": [x + 0.9 * math.sin(i * 1.7), y + 0.9 * math.cos(i * 2.3)] for i, (x, y) in enumerate(pts)}
    drawn["p0"] = list(pts[0])                               # the fixed corner is held where it is drawn
    ents = [{"id": f"l{i}", "type": "line", "a": f"p{i}", "b": f"p{(i + 1) % len(pts)}"} for i in range(len(pts))]
    cons = [{"id": "fix", "type": "fixed", "a": "p0"}]
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        cons.append({"id": f"o{i}", "type": "horizontal" if a[1] == b[1] else "vertical", "on": f"l{i}"})
        if i < len(pts) - 1:
            cons.append({"id": f"d{i}", "type": "distance", "on": f"l{i}", "value": math.dist(a, b)})
    return {"points": drawn, "entities": ents, "constraints": cons}, pts


def ring():
    n = 63
    pts = {f"p{i}": [50 * math.cos(2 * math.pi * i / n) + 2 * math.sin(i), 50 * math.sin(2 * math.pi * i / n) + 2 * math.cos(3 * i)]
           for i in range(n)}
    pts["pc"] = [0.5, -0.3]
    ents = [{"id": f"l{i}", "type": "line", "a": f"p{i}", "b": f"p{(i + 1) % n}"} for i in range(n)]
    ents.append({"id": "c1", "type": "circle", "centre": "pc", "r": 48})
    cons = [{"id": "fc", "type": "fixed", "a": "pc"}, {"id": "rad", "type": "radius", "on": "c1", "value": 50},
            {"id": "h0", "type": "horizontal", "on": "l0"}]
    cons += [{"id": f"on{i}", "type": "point_on", "a": f"p{i}", "on": "c1"} for i in range(n)]
    cons += [{"id": f"eq{i}", "type": "equal", "a": "l0", "b": f"l{i}"} for i in range(1, n)]
    return {"points": pts, "entities": ents, "constraints": cons}


# Measured on the Mac mini: comb ~15 ms, ring ~150 ms. The bound is ten times the slower one so a busy box does not
# fail it, and still far below anything a customer would notice as a stall.
TIME_BOUND_S = 1.5


def test_a_64_point_outline_solves_exactly_and_quickly():
    doc, want = comb()
    assert len(doc["points"]) == S.MAX_POINTS and len(doc["entities"]) == S.MAX_ENTITIES
    t = time.perf_counter()
    out = S.solve_document(doc)
    took = time.perf_counter() - t
    assert out["state"] == "exact" and out["dof"] == 0
    for i, xy in enumerate(want):
        assert close(out["points"][f"p{i}"], xy, 1e-6)
    assert took < TIME_BOUND_S, f"{took:.3f} s"
    loops = S.profiles(S.parse_sketch(doc), out["points"])
    assert len(loops) == 1 and len(loops[0]) == 64


def test_a_hard_64_point_polygon_on_a_circle_solves_within_the_bound():
    doc = ring()
    t = time.perf_counter()
    out = S.solve_document(doc)
    took = time.perf_counter() - t
    assert out["state"] == "exact" and out["dof"] == 0
    p = out["points"]
    sides = [math.dist(p[f"p{i}"], p[f"p{(i + 1) % 63}"]) for i in range(63)]
    assert max(sides) - min(sides) < 1e-6 and all(abs(math.dist(p["pc"], p[f"p{i}"]) - 50) < 1e-6 for i in range(63))
    assert took < TIME_BOUND_S, f"{took:.3f} s"


def test_the_search_for_a_conflict_is_bounded():
    doc = ring()
    doc["constraints"].append({"id": "bad", "type": "distance", "on": "l5", "value": 30})
    t = time.perf_counter()
    out = S.solve_document(doc)                              # drawn, not solved: every rule is untrue, the worst case
    assert out["state"] == "over" and "bad" in out["conflicts"]
    assert time.perf_counter() - t < S.CONFLICT_SEARCH_S + TIME_BOUND_S


# ---------------------------------------------------------------------------------------------------- profiles
def test_profiles_flatten_an_arc_into_a_closed_outline():
    doc = {"points": {"p1": [0, 0], "p2": [20, 0], "c": [20, 10], "p3": [20, 20], "p4": [0, 20]},
           "entities": [{"id": "l1", "type": "line", "a": "p1", "b": "p2"},
                        {"id": "a1", "type": "arc", "centre": "c", "a": "p2", "b": "p3"},
                        {"id": "l2", "type": "line", "a": "p3", "b": "p4"},
                        {"id": "l3", "type": "line", "a": "p4", "b": "p1"}], "constraints": []}
    loops = S.profiles(S.parse_sketch(doc))
    assert len(loops) == 1
    loop = loops[0]
    assert outline_problem(loop) is None
    bulge = [q for q in loop if q[0] > 20.5]
    assert bulge and all(abs(math.dist(q, [20, 10]) - 10) < 1e-9 for q in bulge)
    assert max(q[0] for q in loop) == pytest.approx(30, abs=0.1)


def test_profiles_keep_the_sketch_pads_crossing_words():
    pts = {"p1": [0, 0], "p2": [20, 20], "p3": [20, 0], "p4": [0, 20]}             # a bow tie
    doc = {"points": pts, "constraints": [],
           "entities": [{"id": f"l{i}", "type": "line", "a": f"p{i}", "b": f"p{i % 4 + 1}"} for i in range(1, 5)]}
    with pytest.raises(S.SketchError) as e:
        S.profiles(S.parse_sketch(doc))
    assert e.value.reason == outline_problem([pts[k] for k in ("p1", "p2", "p3", "p4")])
    assert "crosses the line" in e.value.reason


def test_profiles_refuse_an_open_outline_in_words():
    doc = rect()
    doc["entities"].pop()
    with pytest.raises(S.SketchError) as e:
        S.profiles(S.parse_sketch(doc))
    assert "open end" in e.value.reason


# ---------------------------------------------------------------------------------------------------- refusals
@pytest.mark.parametrize("mutate, words", [
    (lambda d: d["points"].update({f"x{i}": [i, i] for i in range(61)}), "at most 64"),
    (lambda d: d["entities"].extend({"id": f"e{i}", "type": "line", "a": "p1", "b": "p2"} for i in range(61)), "at most 64"),
    (lambda d: d["constraints"].extend({"id": f"k{i}", "type": "fixed", "a": "p1"} for i in range(194)), "at most 200"),
    (lambda d: d["constraints"].append({"id": "z", "type": "distance", "a": "p1", "b": "nowhere", "value": 3}), "not in the sketch"),
    (lambda d: d["constraints"].append({"id": "z", "type": "parallel", "a": "l1", "b": "p2"}), "must be a line"),
    (lambda d: d["constraints"].append({"id": "z", "type": "glue", "a": "p1"}), "does not know"),
    (lambda d: d["constraints"].append({"id": "w", "type": "fixed", "a": "p2"}), "called w"),
    (lambda d: d["constraints"].append({"id": "z", "type": "radius", "on": "l1", "value": 3}), "an arc or a circle"),
    (lambda d: d["constraints"].append({"id": "z", "type": "angle", "a": "l1", "b": "l2", "value": 200}), "between 0 and 180"),
    (lambda d: d["constraints"].append({"id": "z", "type": "horizontal", "on": "l1", "value": 3}), "takes no value"),
    (lambda d: d["entities"].append({"id": "l9", "type": "spline", "a": "p1", "b": "p2"}), "only hold"),
    (lambda d: d["points"].update({"p1": [0, "x"]}), "two numbers"),
    (lambda d: d.update({"plane": "top"}), "Only flat"),
])
def test_bad_documents_are_refused_in_plain_sentences(mutate, words):
    doc = rect()
    mutate(doc)
    with pytest.raises(S.SketchError) as e:
        S.parse_sketch(doc)
    assert words in e.value.reason


def test_the_solver_uses_no_gpl_or_kernel_only_library():
    src = Path(S.__file__).read_text()
    for banned in ("scipy", "solvespace", "slvs", "build123d"):
        assert f"import {banned}" not in src and f"from {banned}" not in src


# ---------------------------------------------------------------------------------------------------- the route
@pytest.fixture
async def hub(isolated_dirs, monkeypatch):
    from test_cad_server import StubKernel, make_hub
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, StubKernel())     # no kernel: the route must not need one
    yield c
    await svc.close()
    await c.close()
    rec.close()


async def test_route_reply_shape(hub):
    r = await hub.post("/v1/cad/sketch/solve", json={"sketch": rect(drop_height=True)}, headers=hub.h)
    assert r.status == 200
    body = await r.json()
    assert set(body) == {"points", "radii", "dof", "state", "free", "conflicts", "words"}
    assert body["state"] == "under" and body["dof"] == 1 and body["free"] == ["p3", "p4"] and body["conflicts"] == []
    assert set(body["points"]) == {"p1", "p2", "p3", "p4"} and all(len(v) == 2 for v in body["points"].values())
    assert body["words"].startswith("1 more measurement or rule")


async def test_route_refuses_a_bad_sketch_in_words_and_needs_sign_in(hub):
    bad = rect()
    bad["constraints"].append({"id": "z", "type": "distance", "a": "p1", "b": "ghost", "value": 3})
    r = await hub.post("/v1/cad/sketch/solve", json={"sketch": bad}, headers=hub.h)
    assert r.status == 422
    body = await r.json()
    assert "ghost" in body["reason"] and body["fix"]
    r = await hub.post("/v1/cad/sketch/solve", json={}, headers=hub.h)
    assert r.status == 422
    r = await hub.post("/v1/cad/sketch/solve", json={"sketch": rect()})
    assert r.status == 401
