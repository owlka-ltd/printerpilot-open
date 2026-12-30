"""MakerWorld and Printables, natively: the PURE parsers, the description sanitiser and the licence classifier, against
answers recorded from the live sites (tests/fixtures/sites/). No network.

Each test names the MUTATION that must turn it red.
"""
import json
from pathlib import Path

import pytest

from printerpilot_hub.sites import makerworld as mw
from printerpilot_hub.sites import printables as pr
from printerpilot_hub.sites.common import classify_licence, description_blocks, licence_code

F = Path(__file__).parent / "fixtures" / "sites"


def load(name):
    return json.loads((F / name).read_text())


# ---------------------------------------------------------------------------------------------- MakerWorld
def test_makerworld_cards_from_a_recorded_trending_page():
    """MUTATION: drop the 400 px suffix, or read `designCreator.name` as the id -> red."""
    items, cursor, total = mw.cards_from(load("makerworld_search_trending.json"))
    assert len(items) == 6 and total == 771
    c = items[0]
    assert c["site"] == "makerworld" and c["id"] == "3719311" and c["title"].startswith("Sample frame")
    assert c["url"] == "https://makerworld.com/en/models/3719311-koiya-sculpted-scale-octagonal-frame"
    assert c["image"].endswith("?x-oss-process=image/resize,w_400/format,webp")
    assert c["designer"]["id"] == "9000000008" and c["designer"]["name"] == "maker_12"
    assert (c["likes"], c["downloads"], c["prints"]) == (783, 581, 156)
    assert cursor is None                       # 6 hits is less than a page: no next page is claimed


def test_makerworld_cursor_is_the_next_offset_when_the_page_is_full():
    data = {"total": 100, "hits": [{"id": i, "title": f"t{i}"} for i in range(20)]}
    assert mw.cards_from(data, offset=40)[1] == "60"
    assert mw.cards_from({"total": 50, "hits": data["hits"]}, offset=40)[1] is None     # 60 >= 50: nothing beyond


def test_makerworld_model_page_from_a_recorded_design():
    """MUTATION: stop putting the default profile first, or stop reading `otherCompatibility` -> red."""
    p = mw.model_page(load("makerworld_design_148368.json"))
    assert p["title"] == "Sample dragon 02" and p["id"] == "148368"
    assert p["profiles"][0]["id"] == "381359"                         # the design's default instance leads
    first = p["profiles"][0]
    assert first["printer"] == "P1S" and first["nozzle_mm"] == 0.4 and first["seconds"] == 10145 and first["grams"] == 41.0
    assert "A1" in first["also_for"]
    assert first["colours"] == [{"material": "PLA", "colour": "#EFEFEF"}]
    assert all(f["kind"] == "3mf" and f["needs_sign_in"] for f in p["files"])
    assert p["images"][0]["url"].endswith("w_1200/format,webp") and p["images"][0]["thumb"].endswith("w_400/format,webp")
    assert p["description"] == [{"type": "p", "text": "Sample dragon 02, a made-up description."}]
    assert p["stats"]["comments"] == 11899 and p["stats"]["rating"] is None            # no rating invented
    assert p["source"] == {"site": "makerworld", "url": p["url"], "id": "148368"}


def test_makerworld_profile_by_another_publisher_is_credited():
    p = mw.model_page(load("makerworld_design_148368.json"))
    others = [x for x in p["profiles"] if x.get("by")]
    assert others and all(x["by"] != "maker_59" for x in others)


def test_makerworld_profile_photo_is_an_address_not_an_object():
    """938881: `photo` was {url, by}, the app reads a string, and ONE profile with a real-life photo made every iPhone build fail to
    decode the whole page ("wasn't in a shape this app knows"). MUTATION: send the object -> red."""
    p = mw.model_page(load("makerworld_design_148368.json"))
    with_photo = [x for x in p["profiles"] if "photo" in x]
    assert with_photo, "the fixture has a real-life photo on a profile"
    for x in with_photo:
        assert isinstance(x["photo"], str) and x["photo"].startswith("https://makerworld.bblmw.com/")
        assert isinstance(x["photo_by"], str) and x["photo_by"]


def test_makerworld_comments_and_ratings_are_one_list():
    """MUTATION: treat a type-2 rating as a plain comment (lose the stars and is_make) -> red."""
    items, cursor = mw.comments_from(load("makerworld_comments_148368.json"))
    assert len(items) == 10 and cursor == "10"
    rating = next(c for c in items if c["is_make"])
    assert rating["rating"] == 5 and rating["text"] .startswith("Example comment.") and rating["images"]
    comment = next(c for c in items if not c["is_make"])
    assert comment["rating"] is None and comment["author"]["name"] == "maker_57"


def test_makerworld_designer_and_their_models():
    d = mw.designer_from(load("makerworld_profile_9000000015.json"))
    assert d["id"] == "9000000015" and d["name"] == "maker_59" and d["followers"] == 11756 and d["models_count"] == 87
    items, cursor, total = mw.cards_from(load("makerworld_published_9000000015.json"))
    assert total == 86 and items[0]["title"] == "Sample holder 03"     # the translated title


def test_makerworld_category_chips_never_include_laser_and_cut():
    """MUTATION: remove the Laser & Cut exclusion -> red."""
    tree = load("makerworld_category_tree.json")
    tree["children"].append({"id": 3000, "name": "Laser & Cut", "slug": "laser-and-cut", "children": []})
    chips = mw.category_chips(tree)
    titles = [c["title"] for c in chips]
    assert "Laser & Cut" not in titles and "Household" in titles and len(chips) == 11
    # The static chip list the hub serves matches the recorded tree, by id.
    assert {f"category:{cid}" for cid, _, _ in mw.CATEGORIES} == {c["id"] for c in chips}


def test_makerworld_search_config_lists_bambu_printers_only_with_codes():
    codes = {p["name"]: p["code"] for p in mw.bambu_printers()}
    assert codes["A1"] == "N2S" and codes["A1 mini"] == "N1"
    assert not any("Sovol" in n or "Snapmaker" in n for n in codes)


# ---------------------------------------------------------------------------------------------- Printables
def test_printables_search_cards():
    items, cursor, total = pr.cards_from(load("printables_search.json"))
    assert len(items) == 10 and total == 8690
    c = items[0]
    assert c["id"] == "104815" and c["title"] == "Sample planter 14" and c["designer"]["id"] == "9000000054"
    assert c["image"].startswith("https://media.printables.com/") and "/thumbs/inside/640x480/" in c["image"]
    assert c["prints"] is None and c["rating"] == pytest.approx(4.923, abs=0.01)


def test_printables_list_cursor_is_the_sites_own():
    items, cursor, total = pr.cards_from(load("printables_list.json"))
    assert len(items) == 10 and cursor == "NTguNjB8MTg3Mzk3OQ==" and total is None


def test_printables_model_page_lists_every_file_and_each_gcode_as_a_profile():
    """MUTATION: drop the G-code -> profile mapping, or the hours -> seconds conversion -> red."""
    p = pr.model_page(load("printables_detail.json"))
    assert p["title"] == "Sample benchy 01" and p["licence"]["code"] == "CC0" and p["licence"]["commercial_ok"] is True
    kinds = [f["kind"] for f in p["files"]]
    assert "stl" in kinds and "gcode" in kinds
    g = p["profiles"][0]
    assert g["printer"] == "Prusa MK4S" and g["nozzle_mm"] == 0.4 and g["seconds"] == int(0.14 * 3600) and g["grams"] == 6
    assert g["id"].startswith("gcode:")
    assert p["designer"] == {"id": "16", "name": "Prusa Research",
                             "avatar": "https://media.printables.com/media/auth/avatars/example.png",
                             "url": "https://www.printables.com/@Prusa3D"}
    assert all("<" not in (b.get("text") or "") for b in p["description"])


def test_printables_comments_user_categories_licences():
    cs = pr.comments_from(load("printables_comments.json"))
    assert cs[0] == {"id": "4045", "author": {"name": "maker_23", "avatar": None}, "text": "Example comment. It printed well.", "rating": 5,
                     "is_make": False, "images": [], "created": "2019-09-24T06:16:25.958209+00:00"}
    u = pr.designer_from(load("printables_user.json"))
    assert u["followers"] == 25140 and u["models_count"] == 176
    cats = pr.top_categories(load("printables_categories.json"))
    assert cats[0] == {"id": "1", "title": "3D Printers"} and len(cats) == 14
    lic = {x["site_id"]: x["code"] for x in pr.licences_from(load("printables_licenses.json"))}
    assert lic["3"] == "BY-NC" and lic["7"] == "CC0" and lic["13"] == "Standard Digital File License"


def test_a_shape_the_parsers_do_not_know_is_none_not_an_empty_page():
    """An error answer must not render as "no models": the service turns None into a sentence."""
    assert pr.cards_from({"errors": [{"message": "Invalid input."}], "data": None}) is None
    assert mw.cards_from({"code": 1, "error": "x"}) is None
    assert pr.model_page({"data": {"print": None}}) is None
    assert mw.model_page("Just a moment...") is None


# ---------------------------------------------------------------------------------------------- the sanitiser
HOSTILE = """<h2>Print <b>settings</b></h2><p onclick="steal()">Use <a href="javascript:alert(1)">PLA</a> &amp; 0.2&nbsp;mm.</p>
<script>alert('x')</script><iframe src="https://evil.example/x"></iframe><style>p{}</style>
<ul><li>No supports</li><li>Brim optional</li></ul>
<img src="https://makerworld.bblmw.com/a.jpg" onerror="x()"><img src="https://evil.example/b.jpg"><img src="javascript:alert(2)">
<svg><script>bad()</script><text>svgtext</text></svg><p>after</p>"""


def test_description_keeps_words_and_drops_every_piece_of_markup():
    """MUTATION: pass the HTML through, or stop dropping <script>/<iframe>, or allow any image host -> red."""
    blocks = description_blocks(HOSTILE, mw.IMAGE_HOSTS)
    assert blocks[0] == {"type": "h", "text": "Print settings"}
    assert blocks[1] == {"type": "p", "text": "Use PLA & 0.2 mm."}
    assert {"type": "li", "text": "No supports"} in blocks and {"type": "li", "text": "Brim optional"} in blocks
    assert [b["url"] for b in blocks if b["type"] == "img"] == ["https://makerworld.bblmw.com/a.jpg"]
    flat = json.dumps(blocks)
    for bad in ("<", ">", "script", "alert", "iframe", "evil.example", "javascript:", "onclick", "onerror", "steal", "svgtext", "p{}"):
        assert bad not in flat, bad
    assert blocks[-1] == {"type": "p", "text": "after"}          # a dropped element does not swallow what follows it


def test_description_survives_unclosed_and_empty_input():
    assert description_blocks("", mw.IMAGE_HOSTS) == []
    assert description_blocks(None, mw.IMAGE_HOSTS) == []
    assert description_blocks("<p>open <b>never closed", mw.IMAGE_HOSTS) == [{"type": "p", "text": "open never closed"}]
    assert description_blocks("<script>never closed <p>hidden", mw.IMAGE_HOSTS) == []


# ---------------------------------------------------------------------------------------------- licences
@pytest.mark.parametrize("raw,code,commercial,remix", [
    ("BY-NC", "BY-NC", False, True),                      # MakerWorld's code
    ("CC-BY-NC-SA", "BY-NC-SA", False, True),             # Printables' abbreviation
    ("Creative Commons — Attribution  — Noncommercial  —  NoDerivatives", "BY-NC-ND", False, False),
    ("BY", "BY", True, True),
    ("BY-ND", "BY-ND", True, False),
    ("CC0", "CC0", True, True),
    ("Standard Digital File License", "Standard Digital File License", False, False),
    ("GPL 3.0", "GPL", True, True),
    ("Commercial Use", "COMMERCIAL", True, False),
])
def test_licence_classifier(raw, code, commercial, remix):
    """MUTATION: drop the NC check (an NC model would read commercial_ok=True) -> red."""
    c = classify_licence(raw)
    assert (c["code"], c["commercial_ok"], c["remix_ok"]) == (code, commercial, remix)
    if not commercial:
        assert "Not for commercial use." in c["note"]


def test_printables_exclude_commercial_switch_overrides_a_permissive_licence():
    c = classify_licence("CC-BY", exclude_commercial=True)
    assert c["code"] == "BY" and c["commercial_ok"] is False and "Not for commercial use." in c["note"]
    assert classify_licence("CC-BY", disallow_remixing=True)["remix_ok"] is False


def test_an_unknown_licence_is_never_treated_as_permissive():
    c = classify_licence("OCL v1.1 + GAtt v1")
    assert c["code"] is None and c["commercial_ok"] is False and c["remix_ok"] is False and "Read it" in c["note"]
    assert licence_code("") is None and licence_code("Standby") is None
