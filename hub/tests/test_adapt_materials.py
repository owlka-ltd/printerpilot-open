"""Multi-material mapping and flush volumes (docs/SPEC-ADAPT-FLOW.md section 5)."""
from printerpilot_hub.adapt import materials as mat
from adapt_helpers import loaded_u1

RGBY = ["#FF0000", "#00FF00", "#0000FF", "#FFFF00"]


def tools4():
    return mat.Capacity("tools", 4)


def test_colours_are_matched_to_what_is_loaded_not_to_slot_order():
    loaded = loaded_u1(colours=("#FFFF00", "#0000FF", "#00FF00", "#FF0000"))      # reversed
    p = mat.map_materials(["PLA"] * 4, RGBY, tools4(), loaded)
    assert p.refusal is None
    assert [a.target_slot for a in p.assignments] == [3, 2, 1, 0]
    assert not p.identity_order and all(a.match == "exact" for a in p.assignments)


def test_painted_colours_keep_their_slot_order():
    loaded = loaded_u1(colours=("#FFFF00", "#0000FF", "#00FF00", "#FF0000"))
    p = mat.map_materials(["PLA"] * 4, RGBY, tools4(), loaded, painted=True)
    assert [a.target_slot for a in p.assignments] == [0, 1, 2, 3]
    assert any("painted" in w for w in p.warnings)


def test_painted_colours_refuse_when_tools_1_to_k_are_not_all_loaded():
    loaded = [m for m in loaded_u1() if m["slot"] in (0, 2, 3)]
    p = mat.map_materials(["PLA"] * 3, RGBY[:3], tools4(), loaded, painted=True)
    assert p.refusal and "painted" in p.refusal.reason


def test_a_type_mismatch_is_flagged_not_hidden():
    loaded = loaded_u1(types=("PETG", "PLA", "PLA", "PLA"))
    p = mat.map_materials(["PETG", "PLA"], RGBY[:2], tools4(), loaded)
    assert p.assignments[0].target_type == "PETG"            # type beats colour
    p2 = mat.map_materials(["ABS"], ["#FF0000"], tools4(), loaded)
    assert any("ABS" in w for w in p2.warnings)


def test_a_colour_nothing_loaded_is_close_to_is_called_out():
    loaded = loaded_u1(colours=("#000000",) * 4)
    p = mat.map_materials(["PLA"], ["#FFFFFF"], tools4(), loaded)
    assert p.assignments[0].match == "poor" and any("close" in w for w in p.warnings)


def test_a_single_extruder_never_refuses_four_colours():
    """One extruder, so it prints in what is loaded and says so. It used to refuse and offer one colour."""
    p = mat.map_materials(["PLA"] * 4, RGBY, mat.capacity(1, [loaded_u1()[0]]), [loaded_u1()[0]])
    assert p.refusal is None and p.one_colour and len(p.assignments) == 4
    assert {a.target_slot for a in p.assignments} == {0}


def test_more_colours_than_heads_refuses():
    p = mat.map_materials(["PLA"] * 5, RGBY + ["#FFFFFF"], tools4(), loaded_u1())
    assert p.refusal and "5 colours" in p.refusal.reason and "4" in p.refusal.reason


def test_fewer_spools_loaded_than_needed_refuses_and_says_how_many():
    p = mat.map_materials(["PLA"] * 3, RGBY[:3], tools4(), loaded_u1()[:2])
    assert p.refusal and "only 2" in p.refusal.reason


def test_an_unreachable_toolchanger_is_assigned_in_order_with_a_warning():
    p = mat.map_materials(["PLA"] * 2, RGBY[:2], tools4(), None)
    assert [a.target_slot for a in p.assignments] == [0, 1] and "not reachable" in p.warnings[0]


def test_an_unreachable_bambu_gets_a_file_order_proposal():
    cap = mat.capacity(1, None, "bambu")
    assert cap.kind == "unknown"
    p = mat.map_materials(["PLA"] * 2, RGBY[:2], cap, None)
    assert p.refusal is None and [a.target_slot for a in p.assignments] == [0, 1] and "colour sheet" in p.warnings[0]


def test_an_ams_is_a_multi_colour_target_sized_by_its_loaded_trays():
    trays = [{"slot": i, "tool": 0, "colour_hex": c, "type": "PLA", "name": "PLA"} for i, c in enumerate(RGBY[:3])]
    cap = mat.capacity(1, trays, "bambu")
    assert (cap.kind, cap.slots) == ("ams", 3)
    assert mat.map_materials(["PLA"] * 3, RGBY[:3], cap, trays).refusal is None


def test_single_colour_on_single_extruder_uses_the_loaded_spool_and_warns_on_type():
    ext = [{"slot": 0, "tool": 0, "colour_hex": "#FF0000", "type": "PETG", "name": "PETG"}]
    p = mat.map_materials(["PLA"], ["#FF0000"], mat.capacity(1, ext), ext)
    assert p.refusal is None and p.assignments[0].target_type == "PETG" and p.warnings


# ------------------------------------------------------------------------------------------ flush matrix
def test_a_dual_nozzle_matrix_keeps_the_first_nozzles_block():
    vals = [str(i) for i in range(32)]                    # 2 x 4 x 4
    block, why = mat.source_flush_block(vals, 4)
    assert block == [float(i) for i in range(16)] and "dual-nozzle" in why and "first nozzle" in why


def test_a_matrix_that_fits_no_colour_count_is_refused_not_guessed():
    block, why = mat.source_flush_block(["1", "2", "3"], 4)
    assert block is None and "3 values" in why


def test_target_matrix_is_target_sized_and_never_purges_less_than_the_target_default():
    asg = [mat.Assignment(1, "#f00", "PLA", 0), mat.Assignment(2, "#0f0", "PLA", 2)]
    src = ["0", "400", "50", "0"]                          # 2 x 2: 1->2 is 400, 2->1 is 50
    out, info = mat.target_flush_matrix(4, None, src, 2, asg)
    assert len(out) == 16 and info["base"].startswith("default")
    assert out[0 * 4 + 2] == "400"                         # source asked for more: kept
    assert out[2 * 4 + 0] == "280"                         # source asked for less: the target default stays
    assert out[0] == "0" and info["source_values_used"] == 1


# ---------------------------------------------------------------- the option the refusal offers

def test_one_colour_is_an_offer_the_engine_can_actually_take():
    """MUTATION: delete `map_one_colour`, or stop threading `option` into `prepare`.

    The refusal says "I can print it in one colour instead". Before this, `adapt()` had
    no `option` parameter, so that sentence was a promise nothing could keep — the exact
    shape the review bar blocks: a message asserting something the code does not do.
    """
    from printerpilot_hub.adapt import materials as mat
    cap = mat.Capacity(kind="single", slots=1, state_limited=True)      # a Bambu: its count is what is LOADED
    loaded = [{"slot": 0, "type": "PLA", "colour": "#101010", "name": "Black PLA", "loaded": True}]
    types = ["PLA", "PLA", "PLA", "PLA"]
    colours = ["#101010", "#d01010", "#10d010", "#1010d0"]

    # without the option: an honest refusal that offers exactly one thing
    refused = mat.map_materials(types, colours, cap, loaded)
    assert refused.refusal is not None
    assert refused.refusal.options == ["one_colour"]

    # with it: every colour lands on the one loaded tool, and nothing is invented
    plan = mat.map_one_colour(types, colours, cap, loaded)
    assert plan.refusal is None, "taking the offered option must not itself refuse"
    assert plan.one_colour is True
    assert len(plan.assignments) == 4, "every source filament must be assigned, not just the first"
    assert {a.target_slot for a in plan.assignments} == {0}, "all four must land on the single loaded tool"
    assert all(a.target_slot is not None for a in plan.assignments), "a None slot would silently become slot 1"
    assert any("one" in w.lower() for w in plan.warnings), "the customer must be told it is now one colour"


def test_one_colour_with_nothing_readable_proposes_tool_one_and_says_so():
    """No longer a refusal. It does not invent a SPOOL: the target has no colour or type, only a slot."""
    from printerpilot_hub.adapt import materials as mat
    cap = mat.Capacity(kind="single", slots=1)
    plan = mat.map_one_colour(["PLA"], ["#fff"], cap, [])
    assert plan.refusal is None and plan.assignments[0].target_colour is None and plan.assignments[0].match == "order"


def test_a_bambu_with_one_spool_is_not_told_it_has_one_colour_of_hardware():
    """MUTATION: set `state_limited=False` for the single/bambu case in `capacity`.
    A1 with one spool in a four-tray AMS lite: the driver lists occupied trays only, so the 1 is what is LOADED."""
    one = [loaded_u1()[0]]
    cap = mat.capacity(1, one, "bambu")
    assert cap.kind == "single" and cap.state_limited
    r = mat.map_materials(["PLA"] * 4, RGBY, cap, one).refusal
    assert r.reason.startswith("This uses 4 colours and your printer has one loaded.")
    assert r.measurement["colours_are_loaded"] is True
    sv = mat.map_materials(["PLA"] * 4, RGBY, mat.capacity(1, one, "klipper"), one)
    assert sv.refusal is None and sv.one_colour, "a Klipper one-extruder printer has nothing to choose: never a refusal"
    ams = mat.capacity(1, [{"slot": 0}, {"slot": 1}], "bambu")
    assert ams.state_limited and mat.capacity(4, None, "").state_limited is False


# ------------------------------------------------------------------------------------------ merge and by hand
def two_loaded():
    return [{"slot": 0, "tool": 0, "colour_hex": "#FF0000", "type": "PLA", "name": "Red"},
            {"slot": 2, "tool": 2, "colour_hex": "#0000FF", "type": "PLA", "name": "Blue"}]


def test_a_merge_sends_each_colour_to_the_nearest_loaded_one():
    """MUTATION: pick `tools[0]` for every colour in `map_merge` (that is just `one_colour`)."""
    p = mat.map_merge(["PLA"] * 4, ["#FF0000", "#FF8800", "#0000FF", "#2222FF"], tools4(), two_loaded())
    assert p.refusal is None
    assert [a.target_slot for a in p.assignments] == [0, 0, 2, 2]
    assert p.one_colour is False and any("Merged" in w and "share tool" in w for w in p.warnings)


def test_a_merge_prefers_the_same_material_over_a_closer_colour():
    loaded = two_loaded()
    loaded[1]["type"] = "PETG"
    p = mat.map_merge(["PETG"], ["#FF0000"], tools4(), loaded)
    assert p.assignments[0].target_slot == 2, "type beats colour, as everywhere else in this module"


def test_a_painted_file_is_merged_too_because_the_paint_travels_with_the_parts():
    """Was refused ("merging works on whole parts") until `rewrite.remap_paint_bytes` existed. MUTATION: restore the
    `if painted:` refusal in `map_merge` and this goes red."""
    p = mat.map_merge(["PLA"] * 4, RGBY, tools4(), two_loaded(), painted=True)
    assert p.refusal is None and len(p.assignments) == 4 and p.merges
    h = mat.map_by_hand(["PLA"] * 4, RGBY, tools4(), two_loaded(), {1: 0, 2: 0, 3: 2, 4: 2}, painted=True)
    assert h.refusal is None


def test_the_closest_two_colours_are_the_ones_merged_and_they_are_named():
    """With five colours and four heads, merge the two CLOSEST colours and say which.
    MUTATION: make `merge_groups` merge the two FARTHEST colours (or `max` for `min`) and this goes red."""
    cols = ["#2E8B2E", "#7CD97C", "#FF0000", "#0000FF", "#FFFF00"]            # dark green, light green, red, blue, yellow
    loaded = [{"slot": i, "colour_hex": c, "type": "PLA", "name": "x"} for i, c in enumerate(["#FF0000", "#0000FF", "#FFFF00", "#228B22"])]
    p = mat.map_merge(["PLA"] * 5, cols, mat.capacity(4, loaded, "moonraker"), loaded)
    assert p.merges == [{"sources": [1, 2], "head": 3, "names": "green + light green", "sentence": "green + light green share tool 4"}]
    assert [a.target_slot for a in p.assignments] == [3, 3, 0, 1, 2] and p.assignments[1].match == "merged"
    assert len({a.target_slot for a in p.assignments}) == 4, "five colours become four heads, one head each"


def test_a_count_refusal_leads_with_the_merge_and_says_it_in_words():
    loaded = [{"slot": i, "colour_hex": c, "type": "PLA", "name": "x"} for i, c in enumerate(["#FF0000", "#0000FF", "#FFFF00", "#228B22"])]
    cols = ["#2E8B2E", "#7CD97C", "#FF0000", "#0000FF", "#FFFF00"]
    r = mat.map_materials(["PLA"] * 5, cols, mat.capacity(4, loaded, "moonraker"), loaded, painted=True).refusal
    assert r.options == ["merge_colours", "one_colour"]
    assert r.measurement["merge_sentence"] == "Print in 4 colours: green + light green share tool 4"
    assert r.measurement["merges"][0]["sources"] == [1, 2] and r.measurement["suggested"]["2"] == 3


def test_a_hand_assignment_is_honoured_and_checked():
    """MUTATION: ignore `colour_map` in `map_by_hand` and use the nearest colour (the first assertion fails)."""
    p = mat.map_by_hand(["PLA"] * 4, RGBY, tools4(), two_loaded(), {1: 2, 2: 2, 3: 0, 4: 0})
    assert p.refusal is None and [a.target_slot for a in p.assignments] == [2, 2, 0, 0]
    short = mat.map_by_hand(["PLA"] * 4, RGBY, tools4(), two_loaded(), {1: 0, 2: 0})
    assert short.refusal and "3, 4 have no filament chosen" in short.refusal.reason
    wrong = mat.map_by_hand(["PLA"] * 4, RGBY, tools4(), two_loaded(), {1: 0, 2: 0, 3: 0, 4: 7})
    assert wrong.refusal and "not loaded" in wrong.refusal.reason


def test_a_count_refusal_carries_what_the_app_needs_to_sort_the_colours():
    """MUTATION: drop `fit_detail` from the refusal: the app has no colours to show and no suggestion."""
    r = mat.map_materials(["PLA"] * 4, RGBY, mat.capacity(1, two_loaded(), "bambu"), two_loaded()).refusal
    assert r.options == ["merge_colours", "one_colour"]
    m = r.measurement
    assert [t["slot"] for t in m["targets"]] == [0, 2] and len(m["sources"]) == 4 and m["painted"] is False
    assert set(m["suggested"]) == {"1", "2", "3", "4"} and m["suggested"]["1"] == 0 and m["suggested"]["3"] == 2
    one = [two_loaded()[0]]
    only = mat.map_materials(["PLA"] * 4, RGBY, mat.capacity(1, one, "bambu"), one).refusal
    assert only.options == ["one_colour"], "a merge onto one colour is just one colour"
    painted = mat.map_materials(["PLA"] * 4, RGBY, mat.capacity(1, two_loaded(), "bambu"), two_loaded(), painted=True).refusal
    assert painted.options == ["merge_colours", "one_colour"] and painted.measurement["painted"] is True


def test_one_colour_on_a_painted_file_no_longer_claims_the_painted_colours_stay():
    """The paint is remapped with the parts now, so the old "may still print in more than one colour" warning would be a
    claim the code does not support. MUTATION: put that warning back and this goes red."""
    one = [two_loaded()[0]]
    p = mat.map_one_colour(["PLA"] * 4, RGBY, mat.capacity(1, one, "klipper"), one, painted=True)
    assert p.refusal is None and p.one_colour
    assert not any("painted" in w for w in p.warnings)

def test_one_colour_on_a_one_nozzle_printer_that_reports_nothing_loaded_still_prints():
    """A plain STL (no colours known) or a one-colour 3MF for an SV08 Max that reports nothing loaded used to be refused,
    "I could not decide which loaded filament": there is one nozzle and nothing to decide (Mac UX sweep).
    MUTATION: drop the `not ext and not cap.state_limited` branch in `map_materials`."""
    cap = mat.Capacity(kind="single", slots=1)
    for types, cols in (([], []), (["PLA"], ["#2E7D32"])):
        plan = mat.map_materials(types, cols, cap, [], painted=False)
        assert plan.refusal is None and [a.target_slot for a in plan.assignments] == [0]
        assert any("whatever is in it" in w for w in plan.warnings)
    # A Bambu's single spool count IS what is loaded: with nothing loaded it is not quietly assumed.
    bambu = mat.map_materials(["PLA"], ["#2E7D32"], mat.Capacity(kind="single", slots=1, state_limited=True), [], painted=False)
    assert [a.target_slot for a in bambu.assignments] == [None]
