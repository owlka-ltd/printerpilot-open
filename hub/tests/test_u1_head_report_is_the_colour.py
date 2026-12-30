"""THE U1's OWN HEAD REPORT IS THE COLOUR (real-maker check; private tooling printer-safety "FILE COLOURS MUST MATCH" HARD:
the printer's head report is the truth).

Make called the U1's white head 2 "colour not known" and then said "Both colours are loaded" while red went to it. Two
fixes, both pinned here:

* A slot that carries the U1's own per-head record (`official`, from `print_task_config`) reports its colour, white
  included. An untagged white with no such record is still "not known" (the blank-spool rule elsewhere is unchanged).
* A hand-made colour map says, per colour, when it lands on a head of a clearly different colour; it says nothing when
  they match (it used to say "Colours assigned the way you chose: 2 onto 2." whatever was chosen).
"""
from printerpilot_hub import prepared_maps
from printerpilot_hub.adapt import materials as m

U1 = [{"slot": 0, "colour_hex": "#7CB342", "type": "PLA", "official": False},
      {"slot": 1, "colour_hex": "#FFFFFF", "type": "PLA", "official": False},
      {"slot": 2, "colour_hex": "#000000", "type": "PLA", "official": False},
      {"slot": 3, "colour_hex": "#FB8C00", "type": "PLA", "official": False}]


def test_a_u1_heads_white_is_reported_and_a_blank_spools_white_is_not():
    assert m.colour_reported(U1[1]) is True                       # MUTATION: drop the `official` branch -> red
    assert m.colour_reported({"colour_hex": "#FFFFFF", "type": "PLA"}) is False
    assert m.colour_reported({"colour_hex": "#FFFFFF", "spool_id": "00B95002"}) is True
    assert m.colour_reported({"colour_hex": "#C62828"}) is True
    assert m.colour_reported({"official": False}) is False         # no colour at all is never white


def test_the_start_sheet_treats_the_u1s_white_as_known():
    assert prepared_maps._unknown(U1[1]) is False
    assert prepared_maps._unknown({"colour_hex": "#FFFFFF"}) is True


def test_red_on_the_white_head_is_said_and_a_matching_map_says_nothing():
    cap = m.Capacity("tools", 4)
    wrong = m.map_by_hand(["PLA", "PLA"], ["#2E7D32", "#C62828"], cap, U1, {1: 0, 2: 1})
    assert wrong.warnings == ["Red prints from head 2, which holds white PLA. Change it in Settings if that is not "
                              "what you want."]
    right = m.map_by_hand(["PLA", "PLA"], ["#2E7D32", "#000000"], cap, U1, {1: 0, 2: 2})
    assert right.warnings == []
    assert not any("assigned the way you chose" in w for w in wrong.warnings + right.warnings)
