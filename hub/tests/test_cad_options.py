"""Design options: the brief is met AND the options really differ. Pure Python, no kernel."""
import itertools
import math

import pytest

from printerpilot_hub.cad import options as O
from printerpilot_hub.cad import schema

from cad_helpers import DESK_BRIEF

A1 = (256.0, 256.0, 256.0)


def brief(**over):
    return O.parse_brief({**DESK_BRIEF, **over})


# ------------------------------------------------------------------------------------ the brief
@pytest.mark.parametrize("doc,fragment", [
    ({}, "asks for nothing"),
    ({"kind": "teapot", "pen_pot": True}, "desk tidy"),
    ({"pen_pot": {"pens": 0}}, "number of pens must be between 1 and 30"),
    ({"pen_pot": {"pens": 8, "colour": "red"}}, "pen_pot takes pens"),
    ({"note_tray": {"width_mm": 5}}, "note width must be between 20 and 200"),
    ({"document_slot": {"paper": "A0"}}, "I know the paper sizes A4, A5, Letter, not 'A0'"),
    ({"pen_pot": True, "max_print_hours": 0}, "print time limit must be between"),
    ({"pen_pot": True, "count": 9}, "number of options must be between 1 and 5"),
    ({"pen_pot": True, "wobble": 1}, "I do not know what 'wobble' means in a brief"),
    ("nope", "must be an object"),
])
def test_a_bad_brief_is_refused_in_one_plain_sentence(doc, fragment):
    with pytest.raises(O.BriefError, match=fragment):
        O.parse_brief(doc)


def test_the_desk_tidy_brief_parses_with_inches_given_as_millimetres():
    b = brief()
    assert (b.pens, b.pen_diameter_mm, b.note_mm, b.paper, b.sheets, b.count) == (8, 11.0, (50.8, 50.8), "A4", 100, 3)
    assert b.max_print_hours == 24


# ------------------------------------------------------------------------------------ every candidate is a valid part
def test_every_point_in_the_design_space_is_a_valid_part_description():
    b = brief()
    n = 0
    for axes in O.space():
        if not O._relevant(b, axes):
            continue
        doc, est = O.build_doc(b, axes, "t")
        schema.parse(doc)                                  # raises with the reason if the generator ever emits junk
        assert est["volume_mm3"] > 0
        n += 1
    assert n == 3240                                        # 3,888 minus 648 diagonal-with-plinth duplicates


# ------------------------------------------------------------------------------------ the brief is MET
def test_the_options_hold_what_was_asked_with_real_margins():
    b = brief()
    r = O.generate(b, A1)
    assert len(r.candidates) == 3
    for c in r.candidates:
        ops = {o["id"]: o for o in c.doc["ops"]}
        slot, pot, notes = ops["slot"], ops["pot"], ops["notes"]
        wall = slot["wall"]
        assert slot["size"][0] - 2 * wall >= 210 + 2 * O.PAPER_CLEARANCE_MM - 1e-6          # A4 plus clearance
        assert slot["size"][1] - 2 * wall >= 100 * O.SHEET_MM                                 # 100 sheets
        inner = notes["size"][0] - 2 * notes["wall"]
        assert inner == pytest.approx(50.8 + 2 * O.NOTE_CLEARANCE_MM)                         # 2in notes, with room
        n = pot["sides"]
        r_in = pot["outer_diameter"] / 2 - (pot["wall"] if n == 0 else pot["wall"] / math.cos(math.pi / n))
        area = math.pi * r_in ** 2 if n == 0 else 0.5 * n * r_in ** 2 * math.sin(2 * math.pi / n)
        need = 8 * math.pi * (11 / 2) ** 2 / O.PEN_PACKING * (1.15 if "pot_divider" in ops else 1.0)
        assert area >= need * 0.999, "the pot must hold 8 pens"
        assert c.estimate["footprint_mm"][0] <= 256 and c.estimate["footprint_mm"][1] <= 256


def test_options_that_cannot_fit_the_bed_are_never_offered_and_the_reason_is_given():
    r = O.generate(brief(), (150.0, 150.0, 200.0))          # even corner to corner the A4 slot is ~170 across
    assert r.candidates == [] and "fit your printer's bed" in r.notes[0]
    short = O.generate(brief(), (256.0, 256.0, 70.0))       # the shortest pen pot is 80 mm tall
    assert short.candidates == []
    # and when only some arrangements fit, only those are offered: a 200 mm bed takes the diagonal one alone
    tight = O.generate(brief(), (200.0, 200.0, 200.0))
    assert tight.candidates and {c.axes["layout"] for c in tight.candidates} == {"diagonal"}


def test_a_bigger_bed_and_an_unknown_bed_both_still_give_options():
    assert len(O.generate(brief(), (500.0, 500.0, 500.0)).candidates) == 3
    assert len(O.generate(brief(), None).candidates) == 3


def test_the_same_brief_gives_the_same_options():
    a = O.generate(brief(), A1)
    b = O.generate(brief(), A1)
    assert [c.doc for c in a.candidates] == [c.doc for c in b.candidates]


# ------------------------------------------------------------------------------------ VARIETY is a property
def visible_differences(a, b):
    return sum(a.axes[k] != b.axes[k] for k in O.AXES)


def doc_key(doc):
    import json
    return json.dumps(doc["ops"], sort_keys=True)


def test_no_two_points_in_the_space_draw_the_same_part():
    """MUTATION: remove the diagonal-plinth rule in _relevant. build_doc ignores a base plate under the diagonal layout,
    so 648 points were exact copies of others, and the distance still counted the plinth axis as a difference (two picks
    that read as 2.53 apart were really 2.03, below MIN_DISTANCE)."""
    for doc_ in (DESK_BRIEF, {"pen_pot": {"pens": 3, "pen_diameter_mm": 8}, "note_tray": {"width_mm": 76, "depth_mm": 76}},
                 {"pen_pot": {"pens": 8}, "document_slot": {"paper": "A4"}}):
        b = O.parse_brief(doc_)
        keys = [doc_key(O.build_doc(b, a, "t")[0]) for a in O.space() if O._relevant(b, a)]
        assert len(keys) == len(set(keys)), f"{len(keys) - len(set(keys))} points draw a part another point already draws"


def rendered_differences(a, b):
    """Fields that differ in the DRAWN parts (what a person would see), not in the names of the axes behind them."""
    da = {(o["id"], k): v for o in a.doc["ops"] for k, v in o.items() if k != "id"}
    db = {(o["id"], k): v for o in b.doc["ops"] for k, v in o.items() if k != "id"}
    return {k for k in set(da) | set(db) if da.get(k) != db.get(k)}


def test_on_a_bed_where_only_one_arrangement_fits_the_options_still_differ_in_what_is_drawn():
    r = O.generate(brief(), (200.0, 200.0, 200.0))
    assert {c.axes["layout"] for c in r.candidates} == {"diagonal"} and len(r.candidates) == 3
    for a, b in itertools.combinations(r.candidates, 2):
        assert O.distance(a, b) >= O.MIN_DISTANCE
        assert len({f for _, f in rendered_differences(a, b)}) >= 3, (a.axes, b.axes)


def test_designs_already_built_and_found_unprintable_are_never_picked_again():
    b = brief()
    first = O.generate(b, A1)
    banned = {O.axes_key(first.candidates[1].axes)}
    again = O.generate(b, A1, banned)
    assert len(again.candidates) == 3 and banned.isdisjoint({O.axes_key(c.axes) for c in again.candidates})
    assert O.axes_key(first.candidates[0].axes) == O.axes_key(again.candidates[0].axes)


def test_the_notes_line_agrees_in_number():
    one = O.generate(O.parse_brief({"document_slot": {"paper": "A5", "sheets": 50}, "count": 3}), A1)
    assert len(one.candidates) == 1 and "only find 1 design that is really different" in one.notes[0]


def test_the_three_options_differ_on_at_least_three_visible_axes_pairwise():
    """The three options must be visibly different from one another: that is the principle of offering three."""
    r = O.generate(brief(), A1)
    for a, b in itertools.combinations(r.candidates, 2):
        assert visible_differences(a, b) >= 3, (a.axes, b.axes)
        assert O.distance(a, b) >= O.MIN_DISTANCE
    assert len({c.axes["layout"] for c in r.candidates}) >= 2          # not one arrangement three times
    foot = sorted(c.estimate["footprint_mm"][0] * c.estimate["footprint_mm"][1] for c in r.candidates)
    assert foot[-1] / foot[0] > 1.15, "the footprints must actually differ, not just the labels"


def test_without_the_variety_rule_the_best_three_by_match_are_near_copies():
    """The sensitivity half. Picking the top three purely by match gives lookalikes, which is what the generator is
    built to avoid. If this stopped being true the test above would be proving nothing."""
    b = brief()
    cands = O.score([O.Candidate(a, *O.build_doc(b, a, "t")) for a in O.space() if O._relevant(b, a)], b, A1)
    naive = O.pick(cands, 3, w_distance=0.0, w_match=1.0, min_distance=0.0)
    assert min(O.distance(x, y) for x, y in itertools.combinations(naive, 2)) < O.MIN_DISTANCE
    assert max(visible_differences(x, y) for x, y in itertools.combinations(naive, 2)) <= 2
    smart = O.pick(cands, 3)
    assert min(O.distance(x, y) for x, y in itertools.combinations(smart, 2)) >= O.MIN_DISTANCE


def test_the_first_option_is_the_best_match_and_the_others_are_not_poor_matches():
    b = brief()
    cands = O.score([O.Candidate(a, *O.build_doc(b, a, "t")) for a in O.space() if O._relevant(b, a)], b, A1)
    chosen = O.pick(cands, 3)
    best = max(c.quality for c in cands)
    assert chosen[0].quality == best
    assert all(c.quality >= best - O.MATCH_FLOOR for c in chosen)


def test_when_few_designs_are_really_different_it_returns_fewer_and_says_so():
    """It never pads with lookalikes. One thing asked for, five options wanted: only so many differ."""
    r = O.generate(O.parse_brief({"note_tray": {"width_mm": 50.8}, "count": 5}), A1)
    assert len(r.candidates) < 5
    for a, b in itertools.combinations(r.candidates, 2):
        assert O.distance(a, b) >= O.MIN_DISTANCE
    assert r.notes and "really different" in r.notes[0]


def test_the_arrangements_really_have_different_shapes():
    b = brief()
    shapes = {}
    for lay in O.LAYOUTS:
        axes = next(a for a in O.space() if O._relevant(b, a) and a["layout"] == lay and a["wall"] == "standard"
                    and a["pot_shape"] == "round" and not a["plinth"] and a["mirror"] == "left")
        shapes[lay] = O.build_doc(b, axes, "t")[1]["footprint_mm"]
    assert len({tuple(v) for v in shapes.values()}) == 3
    assert shapes["diagonal"][0] < shapes["row"][0] * 0.85             # corner to corner is the compact one


def test_titles_and_pieces_are_plain_english():
    r = O.generate(brief(), A1)
    for c in r.candidates:
        t = c.doc["name"]
        assert t and "_" not in t and not any(tok in t for tok in ("diagonal", "hex", "axes"))
        assert t[0].isupper()
    assert any("pen pot" in c.doc["name"] for c in r.candidates)


def test_a_pot_only_brief_and_a_paper_only_brief_work():
    pot = O.generate(O.parse_brief({"pen_pot": {"pens": 12}, "count": 3}), A1)
    assert pot.candidates and all({o["id"] for o in c.doc["ops"]} <= {"pot", "pot_divider"} for c in pot.candidates)
    paper = O.generate(O.parse_brief({"document_slot": {"paper": "A5", "sheets": 50}}), A1)
    assert paper.candidates and all(c.doc["ops"][0]["id"] == "slot" for c in paper.candidates)
