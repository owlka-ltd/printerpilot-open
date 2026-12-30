"""Preparing Busy Gecko 3.0 for the Snapmaker U1 said "Not for your Snapmaker U1. Nothing is loaded on that printer, so I cannot
pick a colour for it." The U1 had four reels in it.

The fixture is the REAL read-only Moonraker answer from that U1 the same day: `print_task_config` says all four heads
hold PLA (black, white, pink, dark pink, all Generic, none official), and `filament_detect` (the RFID reader) says VENDOR
NONE for every head, because none of the reels is a tagged Snapmaker one.

Two things are pinned: (1) the driver reads the loaded filament from `print_task_config`, and the RFID reader is a
bonus, never a precondition; (2) when the colours genuinely cannot be read (the printer was unreachable for that
request) the answer is an editable proposal in the file's order, never "computer says no".
"""
import json
import pathlib

from printerpilot_hub.adapt import materials as mat
from printerpilot_hub.drivers import moonraker as mk

GECKO = ["#00AE42", "#9D2235", "#FFFFFF", "#000000", "#FFFF00"]       # the file's five colours, as read from the 3MF
FIX = pathlib.Path(__file__).parent / "fixtures" / "u1_live_loaded.json"


def live_materials():
    return mk.parse_status(json.loads(FIX.read_text()), printer_id="snapmaker-u1")["materials"]


def test_the_u1_loaded_filament_comes_from_print_task_config_not_from_the_rfid_reader():
    rfid = json.loads(FIX.read_text())["filament_detect"]["info"]
    assert all(r["VENDOR"] == "NONE" for r in rfid), "the fixture must be the untagged-reels case"
    m = live_materials()
    assert [x["colour_hex"] for x in m] == ["#000000", "#FFFFFF", "#F55A7C", "#D81B60"]
    assert [x["type"] for x in m] == ["PLA"] * 4 and [x["slot"] for x in m] == [0, 1, 2, 3]


def test_crazy_gecko_on_the_real_u1_offers_the_merge_first_and_both_offers_work():
    loaded = live_materials()
    cap = mat.capacity(4, loaded, "moonraker")
    refused = mat.map_materials(["PLA"] * 5, GECKO, cap, loaded, painted=True)
    assert refused.refusal and refused.refusal.options == ["merge_colours", "one_colour"]
    assert refused.refusal.measurement["merge_sentence"].startswith("Print in 4 colours: ")
    merged = mat.map_merge(["PLA"] * 5, GECKO, cap, loaded, painted=True)
    assert merged.refusal is None and len({a.target_slot for a in merged.assignments}) == 4 and len(merged.merges) == 1
    taken = mat.map_one_colour(["PLA"] * 5, GECKO, cap, loaded, painted=True)
    assert taken.refusal is None and len(taken.assignments) == 5 and taken.one_colour
    assert "Nothing is loaded" not in " ".join(taken.warnings)


def test_one_colour_with_no_reading_of_the_printer_proposes_tool_1_instead_of_refusing():
    """THE BUG. The hub had no reading of the printer for that request (`loaded` None), and `map_one_colour` answered
    "Nothing is loaded on that printer".
    MUTATION: restore `if not tools: plan.refusal = Refusal("Nothing is loaded ...")` and this fails."""
    for unread in (None, []):
        p = mat.map_one_colour(["PLA"] * 5, GECKO, mat.capacity(4, unread, "moonraker"), unread, painted=True)
        assert p.refusal is None
        assert [a.target_slot for a in p.assignments] == [0] * 5
        assert p.assignments[0].match == "order" and p.assignments[0].target_name == "Tool 1"   # the app prints this name
        assert any("can't see what is loaded" in w and "colour sheet" in w for w in p.warnings)


def test_merge_with_no_reading_folds_the_file_onto_the_four_heads_in_order():
    """MUTATION: restore the "I can't see what is loaded ... can't merge" refusal in `map_merge`."""
    p = mat.map_merge(["PLA"] * 5, GECKO, mat.capacity(4, None, "moonraker"), None)
    assert p.refusal is None
    assert [a.target_slot for a in p.assignments] == [0, 1, 2, 3, 0]
    assert all(a.match == "order" for a in p.assignments) and p.warnings


def test_choosing_by_hand_works_when_the_printer_could_not_be_read():
    p = mat.map_by_hand(["PLA"] * 2, GECKO[:2], mat.capacity(4, None, "moonraker"), None, {1: 2, 2: 3})
    assert p.refusal is None and [a.target_slot for a in p.assignments] == [2, 3]


def test_an_unreachable_bambu_gets_a_file_order_proposal_not_a_request_to_come_back():
    """The A1 offline: whether an AMS is attached is unknown. MUTATION: restore the `cap.kind == "unknown"` refusal."""
    cap = mat.capacity(None, None, "bambu")
    assert cap.kind == "unknown"
    p = mat.map_materials(["PLA"] * 3, GECKO[:3], cap, None)
    assert p.refusal is None and [a.target_slot for a in p.assignments] == [0, 1, 2]
    big = mat.map_materials(["PLA"] * 5, GECKO, cap, None)
    assert big.refusal and big.refusal.options == ["one_colour"]


def test_the_sv08_never_refuses_for_colour_even_though_it_reports_no_filament_at_all():
    """The SV08 Max reports no loaded-reel slots (`loaded` is empty). One extruder: it prints in what is in it."""
    cap = mat.capacity(1, [], "moonraker")
    p = mat.map_materials(["PLA"] * 3, GECKO[:3], cap, [])
    assert p.refusal is None and p.one_colour and [a.target_slot for a in p.assignments] == [0, 0, 0]
    assert any("one extruder" in w for w in p.warnings)
    one = mat.map_materials(["PLA"], GECKO[:1], cap, [])
    assert one.refusal is None
