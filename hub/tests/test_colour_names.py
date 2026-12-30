"""Colours reach the customer as WORDS ("lilac"), never as hex codes (the prepare screen's "worth knowing" card said
"Nothing loaded is close to colour 1 (#D4B1DD)")."""
import json
import re

import pytest

from printerpilot_hub import colour_names as cn
from printerpilot_hub.adapt import materials as mat
from adapt_helpers import loaded_u1

HEX = re.compile(r"#[0-9A-Fa-f]{6}")


@pytest.mark.parametrize("hexstr,name", [
    ("#D4B1DD", "lilac"),            # the file's light purple that was shown as a code
    ("#8E24AA", "purple"),
    ("#F55A7C", "pink"),
    ("#D81B60", "dark pink"),
    ("#8B0000", "dark red"),
    ("#000000", "black"),
    ("#FFFFFF", "white"),
    ("#808080", "grey"),             # an exact palette hit must win (distance 0.0 is not "unknown")
    ("#2E8B2E", "green"),
    ("#7CD97C", "light green"),
    ("#012BF2", "bright blue"),
    ("#1E88E5", "blue"),
    ("#FCEF01", "yellow"),
    ("d4b1dd", "lilac"),             # no hash, lower case
    ("#D4B1DDFF", "lilac"),          # with alpha
])
def test_known_hexes_get_their_plain_name(hexstr, name):
    assert cn.colour_name(hexstr) == name


@pytest.mark.parametrize("bad", [None, "", "zz", "#12", "red"])
def test_an_unreadable_colour_is_said_not_guessed(bad):
    assert cn.colour_name(bad) == "an unknown colour"


def test_normalise_hex_is_what_a_dot_is_drawn_from():
    assert cn.normalise_hex("d4b1dd") == "#D4B1DD"
    assert cn.normalise_hex("#d4b1ddff") == "#D4B1DD"
    assert cn.normalise_hex("nope") is None


def test_the_poor_match_warning_names_colours_and_carries_the_dots():
    # Real shape: the live U1 (fixture) holds black, white, pink, dark pink. A teal file colour matches none of them.
    live = json.load(open("tests/fixtures/u1_live_loaded.json"))["print_task_config"]["filament_color_rgba"]
    loaded = loaded_u1(colours=tuple("#" + c[:6] for c in live))
    p = mat.map_materials(["PLA"], ["#1AA39A"], mat.Capacity("tools", 4), loaded)
    poor = [w for w in p.warnings if "Nothing loaded is close" in w]
    assert poor, p.warnings
    assert not HEX.search(poor[0]), poor[0]
    assert "teal" in poor[0] and "colour 1" in poor[0]
    assert p.warning_colours and p.warning_colours[0]["text"] == poor[0]
    assert p.warning_colours[0]["colours"][0] == "#1AA39A"
    assert len(p.warning_colours[0]["colours"]) == 2


def test_the_files_light_purple_is_called_lilac_in_the_warning():
    loaded = loaded_u1(colours=("#000000", "#D81B60", "#000000", "#D81B60"))
    p = mat.map_materials(["PLA"], ["#D4B1DD"], mat.Capacity("tools", 4), loaded)
    poor = [w for w in p.warnings if "Nothing loaded is close" in w]
    assert poor and "colour 1 (lilac)" in poor[0] and not HEX.search(poor[0])
    assert p.to_dict()["warning_colours"] == p.warning_colours


def test_two_merged_colours_with_one_name_are_told_apart_in_words_not_hex():
    cols = ["#C8A2D6", "#D4B1DD", "#FF0000", "#0000FF"]
    p = mat.map_merge(["PLA"] * 4, cols, mat.Capacity("tools", 3), loaded_u1()[:3])
    text = " ".join(m["sentence"] for m in p.merges)
    assert not HEX.search(text), text
