"""The index itself (a broad net, nothing clever)."""
import pytest

from search_index_helpers import ITEMS, NOW, item, make_index
from printerpilot_hub.search_index import LocalIndex, printables as pr


def test_a_missing_index_answers_empty_not_an_error(tmp_path):
    idx = LocalIndex(tmp_path / "nope.sqlite")
    assert idx.query(["dragon"], 10) == [] and idx.get("printables:1") is None
    assert idx.status().items == 0 and idx.status().updated_at is None


def test_query_is_a_broad_net_any_word_of_any_term(tmp_path):
    idx = make_index(tmp_path)
    got = {i.source_id for i in idx.query(["flexi dragon", "vase"], 50)}
    assert {"1", "2", "3", "4", "5", "7"} <= got and "6" not in got


def test_query_is_not_ranked_by_popularity(tmp_path):
    """MUTATION: add `- log(downloads)` to the ORDER BY and the 10-million-download weak match comes first."""
    idx = make_index(tmp_path, [item("b", "Gear", summary="gear", downloads=1),
                                item("c", "Large decorative wall panel with many other words and one gear", downloads=10_000_000)])
    assert [i.source_id for i in idx.query(["gear"], 10)] == ["b", "c"]


def test_around_returns_title_words_category_and_designer_but_never_the_pick(tmp_path):
    idx = make_index(tmp_path)
    pick = idx.get("printables:1")
    near = {i.source_id for i in idx.around(pick, 50)}
    assert "1" not in near
    assert {"2", "3", "4", "5"} <= near                       # title word "dragon" / "flexi"
    assert "7" not in near


def test_status_reports_count_newest_and_sources(tmp_path):
    st = make_index(tmp_path).status()
    assert (st.items, st.updated_at, st.sources) == (len(ITEMS), NOW, ("printables",))


def test_upsert_replaces_not_duplicates(tmp_path):
    idx = make_index(tmp_path)
    idx.upsert([item("1", "Flexi Dragon Renamed", summary="Entirely new words")])
    assert idx.status().items == len(ITEMS)
    assert [i.title for i in idx.query(["renamed"], 5)] == ["Flexi Dragon Renamed"]
    assert idx.query(["articulated"], 5) == []              # the old text is gone from the search too


# ---------------------------------------------------------------------------------------------------- the crawler


def test_a_request_names_itself_and_is_not_a_browser():
    assert pr.USER_AGENT.startswith("PrinterPilot/") and "Mozilla" not in pr.USER_AGENT


# ---------------------------------------------------------------------------------------------------- detail pass


def test_no_listed_time_is_never_a_blank_that_reads_as_fast(tmp_path):
    """MUTATION: make time_note return "" when listed_hours is None and this fails."""
    no = item("n", "No Time")
    yes = item("y", "Has Time", listed_hours=9.8, listed_for="MK3S")
    assert "No print time listed" in no.time_note and "known once sliced" in no.time_note
    assert "9.8 h for MK3S" in yes.time_note and "may differ" in yes.time_note
    assert "printer not stated" in item("z", "x", listed_hours=3.0).time_note


# ---------------------------------------------------------------------------------------------------- images
def test_the_thumbnail_is_the_small_variant_the_site_itself_uses_never_the_original():
    """MUTATION: return the original path and the 57 KB image becomes a 1.6 MB one."""
    u = pr.thumb_variant("media/prints/538160/images/5335973_aa_bb/picture_c20978.png")
    assert u == "https://media.printables.com/media/prints/538160/images/5335973_aa_bb/thumbs/inside/640x480/png/picture_c20978.webp"
    assert pr.thumb_variant("") == "" and pr.thumb_variant("media/avatars/picture_2d7116.png") == ""


# ---------------------------------------------------------------------------------------------------- dropping on request
def test_dropping_a_designer_removes_their_items_and_keeps_them_out(tmp_path):
    """MUTATION: remove the blocks insert/check and a later upsert brings alice's items back."""
    idx = make_index(tmp_path)
    n = idx.drop(designer="alice")
    assert n == 2 and idx.get("printables:1") is None and idx.query(["flexi"], 10) == []
    idx.upsert([item("1", "Flexi Dragon", designer="alice"), item("99", "Fresh", designer="zed")])
    assert idx.get("printables:1") is None and idx.get("printables:99") is not None


def test_dropping_needs_to_be_told_what():
    import tempfile, pathlib
    with pytest.raises(ValueError):
        LocalIndex(pathlib.Path(tempfile.mkdtemp()) / "i.sqlite").drop()
