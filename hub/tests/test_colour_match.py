"""Proposing which head prints which colour -- against the printer's OWN answer as ground truth.

WHY THIS FILE IS MOSTLY ONE TEST REPEATED TWICE. `fixtures/u1_tool_map_measured.json` holds two read-only
captures of a Snapmaker U1 mid-print on correctly-started multi-colour jobs, each carrying the
`extruder_map_table` the printer itself was using. That table is not an expectation someone wrote down; it is
the right answer, measured. So the proposal can be held to it.

That is what makes the two metric tests below load-bearing rather than decorative: the first
implementation anyone would write -- copy the firmware's own `_weighted_rgb_distance`, pick each
tool's nearest head -- is WRONG on these captures, in two independent ways, and both ways would have
shipped a confident suggestion to print in the wrong colour.
"""
from __future__ import annotations

import itertools
import json
import pathlib

import pytest

from printerpilot_hub import colour_match as cm


# ---- the two measured captures, as (label, wanted colours, head colours, the printer's own map) ----
def _captures(measured):
    def one(blob):
        meta, ptc = blob["file_metadata"], blob["print_task_config"]
        return ([c.strip().upper() for c in meta["filament_colour"].split(";")],
                ["#" + v[:6].upper() for v in ptc["filament_color_rgba"]],
                [t.strip() for t in meta["filament_type"].split(";")],
                ptc.get("filament_type"))

    return [("2026-10-05 two-colour", *one(measured), [3, 1]),
            ("2026-10-11 four-colour", *one(measured["corroboration"]), [3, 0, 2, 1])]


@pytest.fixture
def measured(fixture):
    return fixture("u1_tool_map_measured.json")


@pytest.fixture
def captures(measured):
    return _captures(measured)


# =====================================================================================
# THE POINT OF THE MODULE: the proposal reproduces the printer's own mapping.
# =====================================================================================
def test_the_proposal_reproduces_the_printers_own_mapping_on_both_measured_captures(captures):
    for label, wanted, heads, wanted_types, head_types, truth in captures:
        got = [r["head"] for r in cm.propose(wanted, heads, wanted_types=wanted_types,
                                             head_types=head_types)]
        assert got == truth, f"{label}: proposed {got}, the printer itself used {truth}"


def test_every_tool_in_a_measured_capture_is_proposed_a_one_to_one_head(captures):
    """No two of a file's colours are proposed the same head. Two colours printing from one reel
    would come out as one colour, which is the thing being prevented, not a near miss."""
    for label, wanted, heads, wanted_types, head_types, _ in captures:
        rows = cm.propose(wanted, heads, wanted_types=wanted_types, head_types=head_types)
        chosen = [r["head"] for r in rows]
        assert len(set(chosen)) == len(chosen), f"{label}: {chosen} reuses a head"
        assert all(r["exact"] for r in rows), f"{label}: claimed not to be one-to-one"


# =====================================================================================
# THE TWO WRONG IMPLEMENTATIONS, PINNED SO NOBODY RE-INTRODUCES EITHER
# =====================================================================================
def test_the_firmwares_own_rec601_metric_would_get_the_two_colour_capture_wrong(captures):
    """THE TRAP THAT LOOKS LIKE THE RIGHT ANSWER. Snapmaker's firmware matches colours with Rec. 601
    luma weights (`_weighted_rgb_distance` in `klippy/extras/print_task_config.py`), so copying the
    printer is the obvious move. It is wrong: green is weighted 0.587, so the file's saturated blue
    `#012BF2` reads as DARK rather than as blue and comes out nearer to the black reel than to the
    blue one that was actually serving it.

    This test asserts the defect in the rejected metric, not in ours -- if a future change makes
    Rec. 601 agree with the measurement, this test fails loudly and the comment above needs redoing
    rather than the code.
    """
    def rec601(a, b):
        ra, ga, ba = cm._rgb(a)
        rb, gb, bb = cm._rgb(b)
        return ((0.299 * (ra - rb)) ** 2 + (0.587 * (ga - gb)) ** 2 + (0.114 * (ba - bb)) ** 2) ** 0.5

    label, wanted, heads, _, _, truth = captures[0]
    blue = wanted[1]
    to_black = rec601(blue, heads[0])
    to_blue = rec601(blue, heads[truth[1]])
    assert to_black < to_blue, (
        "Rec. 601 no longer prefers black for the file's blue; re-check the metric choice")

    # ... and CIEDE2000, which we use, gets it right.
    assert cm.delta_e(blue, heads[truth[1]]) < cm.delta_e(blue, heads[0])


def test_picking_each_tools_nearest_head_independently_is_wrong_on_the_four_colour_capture(captures):
    """THE SECOND TRAP. Greedy per-tool matching steals a head that another tool needs exactly: the
    file's light purple `#D4B1DD` is nearer to the WHITE reel than to the purple one, so greedy puts
    it on white and the tool that wants pure white has to go somewhere else. Minimising the total
    over a one-to-one assignment is what agrees with the printer."""
    label, wanted, heads, wanted_types, head_types, truth = captures[1]
    greedy = [min(range(len(heads)), key=lambda h: cm.delta_e(w, heads[h]) or 1e9) for w in wanted]
    assert greedy != truth, "greedy now agrees with the measurement; re-check the assignment choice"
    assert [r["head"] for r in cm.propose(wanted, heads, wanted_types=wanted_types,
                                          head_types=head_types)] == truth


def test_the_assignment_is_the_true_minimum_not_a_lucky_order(captures):
    """The proposal's total cost is the best of every one-to-one option, checked by brute force. A search
    that happened to be right on two captures by visiting them first would pass the tests above and fail
    on the third file the user slices."""
    for label, wanted, heads, wanted_types, head_types, _ in captures:
        rows = cm.propose(wanted, heads, wanted_types=wanted_types, head_types=head_types)
        mine = sum(cm.delta_e(wanted[t], heads[rows[t]["head"]]) for t in range(len(wanted)))
        best = min(sum(cm.delta_e(wanted[t], heads[p[t]]) for t in range(len(wanted)))
                   for p in itertools.permutations(range(len(heads)), len(wanted)))
        assert mine == pytest.approx(best), f"{label}: {mine} is not the minimum {best}"


# =====================================================================================
# NO BAND SAYS "WRONG" -- because two of the printer's OWN choices are far apart
# =====================================================================================
def test_no_measured_correct_mapping_lands_in_the_worst_band(captures):
    """THE FALSE-ALARM GUARD, and the reason the bands are what they are. The light-purple pair sits
    at dE2000 38.8 and the blue pair at 28.7 -- both CORRECT, both chosen by the printer. A screen
    that called those wrong would cry wolf on two real prints out of six tools, which is how a
    customer learns to ignore the one that matters."""
    for label, wanted, heads, _, _, truth in captures:
        for t, head in enumerate(truth):
            near = cm.nearness(cm.delta_e(wanted[t], heads[head]))
            assert near["band"] != "look", (
                f"{label} T{t}: a correct mapping was banded {near['band']!r} at dE {near['delta_e']}")


def test_the_worst_band_only_ever_asks_for_a_look(captures):
    """Even the worst wording is not a verdict. The hub does not know what the user wants printed in what; it
    knows two swatches differ."""
    phrase = cm.nearness(170.0)["phrase"]
    assert "worth a look" in phrase
    assert "wrong" not in phrase.lower()


def test_the_measured_yellow_pair_is_not_called_a_mismatch(measured):
    """The original false-alarm case, kept by name. The slicer asks for `#FCEF01`; the reel correctly
    serving it is `#F8F81C`. An `==` would have flagged it."""
    near = cm.nearness(cm.delta_e("#FCEF01", "#F8F81C"))
    assert near["band"] in ("identical", "same", "same_shade")
    assert near["delta_e"] < cm.SAME_SHADE


# =====================================================================================
# AN EMPTY HEAD, AND THE OTHER WAYS A HEAD IS NOT USABLE
# =====================================================================================
def test_an_empty_head_is_never_proposed(captures):
    """A suggestion that cannot be carried out is worse than no suggestion."""
    _, wanted, heads, wanted_types, head_types, truth = captures[0]
    # head 3 is the one the printer chose for T0; take it out of service
    rows = cm.propose(wanted, heads, wanted_types=wanted_types, head_types=head_types,
                      eligible_heads=[h for h in range(len(heads)) if h != 3])
    assert all(r["head"] != 3 for r in rows)
    assert all(r["head"] is not None for r in rows)


def test_a_tool_with_no_eligible_head_is_a_gap_in_place_never_a_dropped_row():
    """POSITION IS THE MEANING. A tool dropped from the list slides every later tool up one and hands
    the screen a mapping that is wrong rather than incomplete."""
    rows = cm.propose(["#FF0000", "#00FF00"], ["#FF0000", "#00FF00"], eligible_heads=[])
    assert [r["tool"] for r in rows] == [0, 1]
    assert [r["head"] for r in rows] == [None, None]
    assert all(r["match"] is None for r in rows)


def test_more_tools_than_heads_still_proposes_something_and_says_it_is_not_one_to_one():
    """A five-colour file on a four-head printer HAS to reuse a head. That is not a refusal, it is a
    suggestion the screen must label as a starting point."""
    rows = cm.propose(["#FF0000", "#FE0000", "#00FF00", "#0000FF", "#FFFFFF"],
                      ["#FF0000", "#00FF00", "#0000FF", "#FFFFFF"])
    assert all(r["head"] is not None for r in rows)
    assert all(not r["exact"] for r in rows)
    assert rows[0]["head"] == rows[1]["head"] == 0   # both reds land on the red reel


def test_a_material_mismatch_is_pushed_to_the_back_but_never_made_impossible():
    """It is their printer: PETG in a PLA file's head is a thing to SHOW, not to refuse over. With a
    PLA head available the PLA head wins even though the PETG one is the exact colour."""
    rows = cm.propose(["#FF0000"], ["#FF0000", "#EE0000"],
                      wanted_types=["PLA"], head_types=["PETG", "PLA"])
    assert rows[0]["head"] == 1
    # and with no PLA head at all, a suggestion still exists
    only = cm.propose(["#FF0000"], ["#FF0000"], wanted_types=["PLA"], head_types=["PETG"])
    assert only[0]["head"] == 0


def test_head_state_says_empty_and_wrong_material_in_words():
    empty = cm.head_state(present=False, head_type="PLA", wanted_type="PLA")
    assert empty["empty"] is True and "empty" in empty["note"].lower()
    differs = cm.head_state(present=True, head_type="PETG", wanted_type="PLA")
    assert differs["material_differs"] is True
    assert "PETG" in differs["note"] and "PLA" in differs["note"]


def test_a_head_the_printer_said_nothing_about_is_unknown_not_fine():
    """`None` must not render as a tick. A head nobody can vouch for is not a head with a reel in
    it."""
    out = cm.head_state(present=None, head_type=None, wanted_type="PLA")
    assert out["empty"] is None and out["material_differs"] is None and out["note"] is None


# =====================================================================================
# COLOURS NOBODY CAN READ
# =====================================================================================
def test_an_unreadable_colour_gives_no_verdict_rather_than_a_flattering_one():
    """None is "cannot say". Collapsing it to 0 would read as a perfect match -- which is how an
    unparseable reel colour becomes a confident go-ahead."""
    assert cm.delta_e(None, "#000000") is None
    assert cm.delta_e("#000000", "nonsense") is None
    assert cm.delta_e("", "#000000") is None
    assert cm.nearness(None) is None


def test_an_unknown_colour_never_wins_an_assignment_against_a_known_one():
    """A head whose colour the printer did not state must not out-rank a head that genuinely matches.

    THE KNOWN HEAD IS DELIBERATELY NOT AN EXACT MATCH. Against an exact match (distance 0) an
    unknown colour scored at 0 would merely TIE, and the tie breaks the right way by accident of
    iteration order -- so the test would pass even with the guard removed. `#EE0000` sits a few
    units away, which is what makes "unknown scores 0" actually lose here.
    """
    assert cm.delta_e("#FF0000", "#EE0000") > 0
    rows = cm.propose(["#FF0000"], ["#EE0000", None])
    assert rows[0]["head"] == 0
    # and the unknown head is still USED when it is the only one -- better than no suggestion
    assert cm.propose(["#FF0000"], [None])[0]["head"] == 0


def test_alpha_is_discarded_not_composited():
    """The U1 reports every reel as `...FF`, so there is no transparency to honour, and inventing a
    backdrop to blend against would move the colour being matched on."""
    assert cm.delta_e("F8F81CFF", "#F8F81C") == pytest.approx(0.0)
    assert cm.delta_e("F8F81C00", "#F8F81C") == pytest.approx(0.0)


def test_identical_colours_are_identical_and_opposites_are_not():
    assert cm.nearness(cm.delta_e("#FFFFFF", "#FFFFFF"))["band"] == "identical"
    assert cm.nearness(cm.delta_e("#FFFFFF", "#000000"))["band"] == "look"


def test_no_tool_means_no_rows():
    assert cm.propose([], ["#FFFFFF"]) == []


# =====================================================================================
# THE TWELVE-TOOL FILE: declared tools are not used tools, and position is not identity
# =====================================================================================
def test_the_twelve_tool_capture_is_matched_on_its_three_used_tools(measured):
    """THE THIRD GROUND TRUTH, captured off a live print. `Blocky Paddle_PLA_5h35m.gcode` declares
    twelve tools and extrudes through three (1, 4 and 8). The printer's own mapping for those three
    is 1 -> 1, 4 -> 3, 8 -> 2, and the proposal has to reproduce it while asking about three rows
    rather than twelve."""
    from printerpilot_hub import tool_map

    cap = measured["third_capture"]
    meta, ptc = cap["file_metadata"], cap["print_task_config"]
    truth = {int(k): v for k, v in cap["the_printers_own_mapping_for_the_used_tools"].items()}

    used = tool_map.file_tools_in_use(meta)
    assert tool_map.file_tool_count(meta) == 12
    assert used == [1, 4, 8], "a twelve-colour palette is not a twelve-colour print"

    wanted = tool_map.file_tool_colours(meta)
    heads = tool_map.head_colours(ptc)
    rows = cm.propose([wanted[t] for t in used], heads,
                      wanted_types=["PLA"] * len(used), head_types=["PLA"] * len(heads))
    assert [r["head"] for r in rows] == [truth[t] for t in used]
    assert all(r["exact"] for r in rows), (
        "three tools on four heads IS one-to-one; only counting all twelve made it look otherwise")


def test_the_proposal_reproduces_a_mapping_the_owner_made_by_hand_after_moving_a_reel(measured):
    """THE STRONGEST EVIDENCE IN THIS CHANGE, and the only ground truth no machine produced.

    Minutes after the third capture, the user cleared a filament-load fault on head 2 by MOVING THE BLUE REEL
    to head 0 and re-mapping `T8` from head 2 to head 0 by hand. `propose` reproduces his answer exactly, from
    the colours alone, having been told nothing about the fault, the move or his intent
    -- and it leaves the now-empty head 2 out of the suggestion while the printer still reports a
    stale white colour for it.
    """
    from printerpilot_hub import tool_map

    third, fourth = measured["third_capture"], measured["fourth_capture"]
    meta, ptc = third["file_metadata"], fourth["print_task_config"]
    by_hand = {int(k): v for k, v in fourth["the_mapping_the_owner_made_by_hand"].items()}

    used = tool_map.file_tools_in_use(meta)
    wanted = tool_map.file_tool_colours(meta)
    heads = tool_map.head_colours(ptc)
    exist = ptc["filament_exist"]
    rows = cm.propose([wanted[t] for t in used], heads,
                      wanted_types=["PLA"] * len(used), head_types=ptc["filament_type"],
                      eligible_heads=[h for h, e in enumerate(exist) if e])

    assert [r["head"] for r in rows] == [by_hand[t] for t in used]
    assert all(r["head"] != 2 for r in rows), "the empty head was suggested anyway"
    # The reel moved and so did the suggestion: the third capture put the cyan tool on head 2.
    third_truth = {int(k): v for k, v in
                   third["the_printers_own_mapping_for_the_used_tools"].items()}
    assert third_truth[8] == 2 and by_hand[8] == 0, "fixture no longer records the reel move"


def test_the_twelve_tool_captures_correct_pairs_are_not_badged_wrong(measured):
    """Two more correct mappings in the `same_family` band -- dE2000 26.3 and 39.8. Three captures
    now agree that a threshold tight enough to call these wrong would cry wolf on real prints."""
    from printerpilot_hub import tool_map

    cap = measured["third_capture"]
    wanted = tool_map.file_tool_colours(cap["file_metadata"])
    heads = tool_map.head_colours(cap["print_task_config"])
    truth = {int(k): v for k, v in cap["the_printers_own_mapping_for_the_used_tools"].items()}
    for tool, head in truth.items():
        near = cm.nearness(cm.delta_e(wanted[tool], heads[head]))
        assert near["band"] != "look", f"T{tool} -> head {head} banded {near['band']!r}"
