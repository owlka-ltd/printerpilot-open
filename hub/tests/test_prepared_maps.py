"""prepared_maps.py: the record, and the order the start sheet's suggestion trusts what is known. Pure; no printer."""
from printerpilot_hub import prepared_maps as pm
from printerpilot_hub.prepared_maps import PreparedMaps, apply_known


def answer(heads, rows, suggested=None):
    """A `file_tools` answer: `heads` as (colour, empty, sku) and rows as (tool, wanted colour)."""
    return {"needs_mapping": True,
            "heads": [{"head": i, "colour_hex": c, "empty": e, **({"sku": s} if s else {})}
                      for i, (c, e, s) in enumerate(heads)],
            "tools": [{"tool": t, "needs_colour_hex": w, "needs_type": "PLA",
                       "suggested_head": (suggested or [None] * len(rows))[i], "suggestion_match": None,
                       "suggestion_exact": True, "heads": [{"head": h, "match": {"word": f"m{h}"}} for h in range(len(heads))]}
                      for i, (t, w) in enumerate(rows)]}


WHITE = ("#FFFFFF", False, None)


def test_his_answer_wins_and_says_so():
    out = apply_known(answer([WHITE] * 4, [(1, "#0000FF"), (3, "#FF0000")], [0, 1]), prior={1: 1, 3: 3})
    assert [r["suggested_head"] for r in out["tools"]] == [1, 3] and out["suggestion_basis"] == "your_answer"
    assert out["tools"][0]["suggestion_match"] == {"word": "m1"}, "the match shown is for the head now suggested"


def test_an_answer_naming_an_empty_head_or_missing_a_colour_is_not_used():
    heads = [WHITE, ("#FFFFFF", True, None), WHITE, WHITE]
    out = apply_known(answer(heads, [(1, "#0000FF"), (3, "#FF0000")], [0, 2]), prior={1: 1, 3: 3})
    assert out.get("suggestion_basis") != "your_answer"
    out = apply_known(answer([WHITE] * 4, [(1, "#0000FF"), (3, "#FF0000")], [0, 1]), prior={1: 1})
    assert out.get("suggestion_basis") != "your_answer"


def test_colours_he_told_us_stand_in_for_untagged_white_and_are_matched():
    out = apply_known(answer([WHITE] * 4, [(0, "#FF0000"), (1, "#0000FF")], [0, 1]),
                      told={2: "#0000FF", 3: "#FF0000"})
    assert [r["suggested_head"] for r in out["tools"]] == [3, 2] and out["suggestion_basis"] == "you_said"
    assert out["tools"][0]["suggestion_note"] == pm.YOU_SAID


def test_nothing_known_about_any_head_keeps_the_files_own_order_not_a_positional_tie():
    out = apply_known(answer([WHITE] * 4, [(1, "#0000FF"), (3, "#FF0000")], [0, 1]))
    assert [r["suggested_head"] for r in out["tools"]] == [1, 3] and out["suggestion_basis"] == "file_order"
    assert out["tools"][0]["suggestion_exact"] is False, "never presented as a match"


def test_a_printer_that_knows_its_colours_keeps_its_own_suggestion():
    heads = [("#000000", False, None), ("#1E88E5", False, None), ("#E72F1D", False, "900002"), ("#F8F81C", False, None)]
    out = apply_known(answer(heads, [(0, "#E72F1D"), (1, "#1E88E5")], [2, 1]))
    assert [r["suggested_head"] for r in out["tools"]] == [2, 1] and "suggestion_basis" not in out


def test_a_file_that_needs_no_mapping_is_untouched():
    a = {"needs_mapping": False, "tools": [], "heads": []}
    assert apply_known(dict(a), prior={0: 1}) == a


def test_the_record_follows_the_content_not_the_name(tmp_path):
    store = PreparedMaps(tmp_path / "maps.json")
    f = tmp_path / "a.gcode"
    f.write_bytes(b"G1 X1\n" * 1000)
    assert store.remember_file(f, "u1", {1: 1, 3: 3})
    copy = tmp_path / "queue copy.gcode"
    copy.write_bytes(f.read_bytes())
    assert store.for_file(copy, "u1") == {1: 1, 3: 3}
    assert store.for_file(copy, "max") is None, "an answer for one printer is not used on another"
    f.write_bytes(b"G1 X2\n" * 1000)
    assert store.for_file(f, "u1") is None, "a different file is not the one he answered for"
    store.remember_on_printer("u1", "a (2).gcode", {1: 1, 3: 3})
    assert PreparedMaps(tmp_path / "maps.json").on_printer("u1", "a (2).gcode") == {1: 1, 3: 3}


def test_an_unreadable_record_file_is_kept_aside_not_overwritten(tmp_path):
    p = tmp_path / "maps.json"
    p.write_text("{not json")
    f = tmp_path / "a.gcode"
    f.write_bytes(b"x" * 10)
    PreparedMaps(p).remember_file(f, "u1", {0: 0})
    assert (tmp_path / "maps.unreadable").read_text() == "{not json"


def test_a_different_file_later_stored_under_the_same_name_does_not_inherit_the_answer(tmp_path):
    """Independent review: the printer-side record is keyed by name, and a name is not an identity."""
    store = PreparedMaps(tmp_path / "maps.json")
    store.remember_on_printer("u1", "two.gcode", {1: 1, 3: 3}, 2048)
    assert store.on_printer("u1", "two.gcode", 2048) == {1: 1, 3: 3}
    assert store.on_printer("u1", "two.gcode", 4096) is None
    assert store.on_printer("u1", "two.gcode", None) is None, "a size nobody could read is not a match"
