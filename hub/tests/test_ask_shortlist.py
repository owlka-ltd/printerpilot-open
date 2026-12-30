"""AI search: what the model is shown and asked, that it can only pick real candidates, and what happens when it cannot."""
import json

import pytest

from ask_helpers import SeqProvider, install, wire
from search_index_helpers import ITEMS, make_index
from printerpilot_hub.ask import shortlist as sl
from printerpilot_hub.llm.errors import ProviderAuthError
from printerpilot_hub.server import CTX
from test_slicer_server import hub                           # noqa: F401  (hub is a fixture)


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    async def none(store):
        return False
    monkeypatch.setattr("printerpilot_hub.server.autodetect.ensure_default", none)


K = {i.source_id: i.key for i in ITEMS}


def picks(*ids, direction="d"):
    return {"overview": "Two camps.", "question": "", "picks": [{"id": K[i], "reason": f"r{i}", "direction": direction} for i in ids]}


# ------------------------------------------------------------------------------------------------ search terms
async def test_search_terms_are_cleaned_deduplicated_and_capped():
    p = SeqProvider({"terms": ["Articulated dragon!", "articulated  dragon", "flexi dragon", "dragon toy", "a fifth"]})
    assert await sl.search_terms(p, "a dragon") == ["Articulated dragon", "flexi dragon", "dragon toy"]


async def test_no_usable_terms_is_not_curated():
    with pytest.raises(sl.NotCurated):
        await sl.search_terms(SeqProvider({"terms": ["", "  ", 3]}), "a dragon")


# ------------------------------------------------------------------------------------------------ what the model is shown
async def test_the_model_sees_the_figures_and_text_but_no_link_or_image_and_at_most_the_net():
    """MUTATION: put `url` into candidate_view, or drop the [:MAX_NET] cut, and this fails."""
    many = [ITEMS[0].__class__(**{**ITEMS[0].__dict__, "source_id": str(n)}) for n in range(200)]
    p = SeqProvider(picks("1"))
    p.outs = [{"overview": "", "question": "", "picks": [{"id": many[0].key, "reason": "r", "direction": "d"}]}]
    await sl.spread(p, "a dragon", many)
    sent = json.loads(p.calls[0][1])
    assert len(sent["candidates"]) == sl.MAX_NET
    assert set(sent["candidates"][0]) == {"id", "title", "by", "category", "summary", "likes", "downloads", "rating", "published", "print_time"}
    assert "printables.com" not in p.calls[0][1] and "jpg" not in p.calls[0][1]


# ------------------------------------------------------------------------------------------------ it cannot invent a model
async def test_an_invented_or_repeated_id_never_reaches_the_customer():
    """MUTATION: drop the `pid not in by_key` check and 'printables:999' (not in the net) is shown."""
    p = SeqProvider({"overview": "o", "question": "", "picks": [
        {"id": "printables:999", "reason": "invented", "direction": "d"}, {"id": K["4"], "reason": "real", "direction": "static"},
        {"id": K["4"], "reason": "again", "direction": "d"}, {"id": K["1"], "reason": "flexi", "direction": "moves"}]})
    got = await sl.spread(p, "a dragon", ITEMS)
    assert [(x.item.source_id, x.reason, x.direction) for x in got.picks] == [("4", "real", "static"), ("1", "flexi", "moves")]
    assert got.picks[0].item.title == "Low Poly Dragon Bust"                    # the index's title, not the model's


async def test_nothing_valid_is_not_curated_rather_than_an_empty_curated_list():
    with pytest.raises(sl.NotCurated):
        await sl.spread(SeqProvider({"overview": "", "question": "", "picks": [{"id": "ghost", "reason": "x", "direction": "d"}]}), "x", ITEMS)


async def test_an_empty_net_is_not_curated_and_the_model_is_not_asked():
    p = SeqProvider(picks("1"))
    with pytest.raises(sl.NotCurated):
        await sl.spread(p, "x", [])
    assert p.calls == []


async def test_stage_one_returns_at_most_eight_and_stage_two_at_most_six():
    """MUTATION: remove either `limit` break."""
    many = [ITEMS[0].__class__(**{**ITEMS[0].__dict__, "source_id": str(n)}) for n in range(20)]
    all_ids = [{"id": i.key, "reason": "r", "direction": "d"} for i in many]
    one = await sl.spread(SeqProvider({"overview": "", "question": "", "picks": all_ids}), "x", many)
    two = await sl.closest(SeqProvider({"overview": "", "picks": all_ids}), "x", ITEMS[0], many)
    assert len(one.picks) == sl.MAX_SPREAD and len(two.picks) == sl.MAX_CLOSE


# ------------------------------------------------------------------------------------------------ the two stages ask for opposite things
async def test_stage_one_is_asked_for_variety_and_stage_two_for_closeness_and_not_each_others():
    """The two jobs are opposite; if one prompt picks up the other's instruction this fails."""
    p1, p2 = SeqProvider(picks("1")), SeqProvider({"overview": "", "picks": [{"id": K["2"], "reason": "r"}]})
    await sl.spread(p1, "a dragon", ITEMS)
    await sl.closest(p2, "a dragon", ITEMS[0], ITEMS)
    s1, s2 = _system(sl._SPREAD_SYSTEM), _system(sl._CLOSE_SYSTEM)
    assert "DIFFERENT directions" in s1 and "VARIETY" in s1 and "CLOSE" not in s1
    assert "PRETTY CLOSE" in s2 and "OPPOSITE" in s2 and "VARIETY" not in s2 and "DIFFERENT directions" not in s2


def _system(t):
    return t.format(n=8)


async def test_the_model_is_told_to_say_how_they_differ_and_may_ask_one_question():
    s1 = _system(sl._SPREAD_SYSTEM)
    assert "'direction'" in s1 and "'overview'" in s1 and "'question'" in s1 and "ambiguous" in s1


async def test_stage_one_passes_the_overview_and_the_clarifying_question_through():
    p = SeqProvider({"overview": "Moving wyverns and still ones.", "question": "Do you want it to move?",
                     "picks": [{"id": K["1"], "reason": "r", "direction": "moves"}]})
    got = await sl.spread(p, "a dragon", ITEMS)
    assert (got.overview, got.question) == ("Moving wyverns and still ones.", "Do you want it to move?")


async def test_stage_two_shows_the_chosen_one_never_offers_it_back_and_excludes_it_from_the_net():
    """MUTATION: change `net = [i for i in net if i.key != chosen.key]` to keep it and the chosen one is offered to the model and comes back."""
    p = SeqProvider({"overview": "Same maker, same style.", "picks": [{"id": K["1"], "reason": "itself"}, {"id": K["2"], "reason": "smaller"}]})
    got = await sl.closest(p, "a dragon", ITEMS[0], ITEMS)
    sent = json.loads(p.calls[0][1])
    assert sent["chosen"]["id"] == K["1"] and K["1"] not in [c["id"] for c in sent["candidates"]]
    assert [x.item.source_id for x in got.picks] == ["2"] and got.overview == "Same maker, same style."


# ------------------------------------------------------------------------------------------------ routes
def ai(hub, *outs, **kw):
    return install(hub.server.app[CTX], SeqProvider(*outs, **kw))


def with_index(hub, tmp_path, items=ITEMS):
    hub.server.app[CTX].search_index = make_index(tmp_path, items)


async def stage1(hub, desc="a bendy dragon"):
    return await hub.post("/v1/ask/ai-search", headers=hub.h, json={"description": desc})


async def test_stage_one_route_returns_the_indexs_own_data_and_the_reasons(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"terms": ["flexi dragon"]}, picks("1", "4"))
    r = await stage1(hub)
    j = await r.json()
    assert r.status == 200 and j["curated"] is True and j["stage"] == 1 and j["terms"] == ["flexi dragon"]
    assert [p["id"] for p in j["picks"]] == [K["1"], K["4"]]
    assert j["picks"][0]["title"] == "Flexi Dragon" and j["picks"][0]["url"].startswith("https://www.printables.com/model/1")
    assert j["picks"][0]["reason"] == "r1" and j["picks"][0]["direction"] == "d" and j["index"]["items"] == len(ITEMS)
    wire("ai-search-spread", j)           # the Mac app decodes this exact answer too (desktop/src-tauri/src/assistant/tests.rs)


async def test_an_empty_index_says_so_and_the_model_is_never_asked(hub, tmp_path):
    p = ai(hub, {"terms": ["x"]})
    hub.server.app[CTX].search_index = make_index(tmp_path, [])
    j = await (await stage1(hub)).json()
    assert j["curated"] is False and "not been built" in j["reason"] and j["picks"] == [] and p.calls == []


async def test_nothing_in_the_index_matching_the_words_is_not_curated(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"terms": ["zeppelin"]}, picks("1"))
    j = await (await stage1(hub)).json()
    # Changed: "a bendy dragon" has wyverns in the index, so the reason is about the AI's words only.
    assert j["curated"] is False and "found nothing in the index" in j["reason"] and j["picks"]


async def test_no_ai_is_a_plain_refusal_and_not_a_curated_answer(hub, tmp_path):
    with_index(hub, tmp_path)
    r = await stage1(hub)
    j = await r.json()
    # Changed: this was a 422 and the phone pasted the sentence into the sites. It is now the index, with the reason.
    assert r.status == 200 and "No AI is set up" in j["reason"] and j["curated"] is False and j["keyword"] is True


async def test_a_failing_provider_is_a_502_with_its_own_words(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"terms": ["dragon"]}, error=ProviderAuthError("Claude is not signed in on this Mac.", "Sign in."))
    r = await stage1(hub)
    j = await r.json()
    # Changed: was a bare 502; now the same keyword answer, still carrying the provider's own words.
    assert r.status == 200 and "not signed in" in j["reason"] and j["curated"] is False and j["keyword"] is True


async def test_stage_two_route_returns_a_tight_set_without_the_chosen_one(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"overview": "Same maker.", "picks": [{"id": K["2"], "reason": "A smaller one by the same maker."}]})
    r = await hub.post("/v1/ask/ai-search/similar", headers=hub.h, json={"description": "a bendy dragon", "id": K["1"]})
    j = await r.json()
    assert r.status == 200 and j["stage"] == 2 and j["curated"] is True and j["overview"] == "Same maker."
    assert [p["id"] for p in j["picks"]] == [K["2"]]
    wire("ai-search-similar", j)


async def test_stage_two_for_an_id_not_in_the_index_is_a_plain_404(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"overview": "", "picks": []})
    r = await hub.post("/v1/ask/ai-search/similar", headers=hub.h, json={"description": "x", "id": "printables:424242"})
    assert r.status == 404


async def test_stage_two_that_finds_nothing_close_says_so(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"overview": "", "picks": [{"id": "ghost", "reason": "x"}]})
    j = await (await hub.post("/v1/ask/ai-search/similar", headers=hub.h, json={"description": "x", "id": K["1"]})).json()
    assert j["curated"] is False and j["picks"] == [] and j["reason"]


async def test_empty_description_is_refused(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"terms": ["x"]})
    assert (await stage1(hub, "  ")).status == 422


# ------------------------------------------------------------------------------------------------ print time: shown, never a filter
async def test_the_model_always_sees_a_print_time_field_even_when_none_is_listed_and_is_told_never_to_exclude_on_it():
    """MUTATION: drop print_time from candidate_view, or the NEVER sentence from the prompts, and this fails."""
    from search_index_helpers import item
    timed, untimed = item("t", "Timed", listed_hours=12.0, listed_for="P1S"), item("u", "Untimed")
    p = SeqProvider({"overview": "", "question": "", "picks": [{"id": untimed.key, "reason": "r", "direction": "d"}]})
    await sl.spread(p, "five hour print", [timed, untimed], ["Snapmaker U1"])
    sent = json.loads(p.calls[0][1])
    by_id = {c["id"]: c for c in sent["candidates"]}
    assert "12.0 h for P1S" in by_id[timed.key]["print_time"] and "No print time listed" in by_id[untimed.key]["print_time"]
    assert sent["printers"] == ["Snapmaker U1"]
    for prompt in (sl._SPREAD_SYSTEM, sl._CLOSE_SYSTEM):
        assert "NEVER leave a candidate out" in prompt and "tool changer" in prompt and "DESIGNER's figure" in prompt


async def test_a_long_listed_time_and_a_missing_one_both_still_reach_the_customer(hub, tmp_path):
    from search_index_helpers import item
    long_ = item("1", "Twelve Hour Dragon", summary="dragon", listed_hours=12.0, listed_for="P1S")
    none_ = item("2", "Dragon With No Time", summary="dragon")
    hub.server.app[CTX].search_index = make_index(tmp_path, [long_, none_])
    ai(hub, {"terms": ["dragon"]}, {"overview": "", "question": "", "picks": [
        {"id": long_.key, "reason": "r", "direction": "d"}, {"id": none_.key, "reason": "r", "direction": "d"}]})
    j = await (await stage1(hub, "a dragon that prints in five hours")).json()
    notes = {p["title"]: p["time_note"] for p in j["picks"]}
    assert set(notes) == {"Twelve Hour Dragon", "Dragon With No Time"}
    assert "12.0 h for P1S" in notes["Twelve Hour Dragon"] and "No print time listed" in notes["Dragon With No Time"]
    assert j["picks"][0]["listed_hours"] == 12.0 and j["picks"][1]["listed_hours"] is None


# ------------------------------------------------------------------------------------------------ profiles are the unit
def mw_item():
    from printerpilot_hub.search_index import Profile
    from search_index_helpers import item
    return item("7", "Owl Sign", source="makerworld", profiles=(
        Profile("11", "AMS version", 26425, 97.0, "X1 Carbon", 0.4, True, 3, 2),
        Profile("12", "1 COLOR", 12318, 44.0, "A1", 0.4, False, 1, 1),
        Profile("13", "No time")))


async def test_the_model_sees_each_profile_with_its_own_time_and_printer():
    """MUTATION: drop the profiles block from candidate_view and the model cannot tell AMS from non-AMS."""
    it = mw_item()
    p = SeqProvider({"overview": "", "question": "", "picks": [{"id": it.key, "reason": "r", "direction": "d"}]})
    await sl.spread(p, "owl sign", [it], ["Snapmaker U1"])
    prof = json.loads(p.calls[0][1])["candidates"][0]["profiles"]
    assert [x["pid"] for x in prof] == ["11", "12", "13"]
    assert prof[0]["printer"] == "X1 Carbon" and prof[0]["hours"] == 7.3 and prof[0]["needs_ams"] is True
    assert prof[2]["hours"] is None and "No print time listed" in prof[2]["note"]


async def test_the_model_can_name_a_real_profile_but_not_invent_one():
    """MUTATION: return `wanted` unchecked instead of item.profile(wanted) and an invented pid reaches the customer."""
    it = mw_item()
    ok = await sl.spread(SeqProvider({"overview": "", "question": "", "picks": [{"id": it.key, "reason": "r", "direction": "d", "profile": "12"}]}), "x", [it])
    bad = await sl.spread(SeqProvider({"overview": "", "question": "", "picks": [{"id": it.key, "reason": "r", "direction": "d", "profile": "999"}]}), "x", [it])
    assert ok.picks[0].profile.printer == "A1" and bad.picks[0].profile is None


async def test_the_route_uses_the_chosen_profiles_own_time_and_lists_all_of_them(hub, tmp_path):
    it = mw_item()
    hub.server.app[CTX].search_index = make_index(tmp_path, [it])
    ai(hub, {"terms": ["owl"]}, {"overview": "", "question": "", "picks": [{"id": it.key, "reason": "r", "direction": "d", "profile": "12"}]})
    j = await (await stage1(hub, "an owl sign")).json()
    pick = j["picks"][0]
    assert pick["profile"] == "12" and pick["time_note"].startswith("Listed as 3.4 h for A1 (44 g, 1 colour).")
    assert [p["pid"] for p in pick["profiles"]] == ["11", "12", "13"] and pick["profiles"][2]["hours"] is None


async def test_with_no_profile_chosen_the_designs_note_stands_and_a_design_with_none_says_so(hub, tmp_path):
    it = mw_item()
    from search_index_helpers import item
    bare = item("8", "Bare", source="makerworld")
    hub.server.app[CTX].search_index = make_index(tmp_path, [it, bare])
    ai(hub, {"terms": ["owl", "bare"]}, {"overview": "", "question": "", "picks": [
        {"id": it.key, "reason": "r", "direction": "d"}, {"id": bare.key, "reason": "r", "direction": "d"}]})
    notes = {p["title"]: p["time_note"] for p in (await (await stage1(hub, "owl")).json())["picks"]}
    assert notes["Owl Sign"].startswith("Listed as 7.3 h for X1 Carbon") and "2 profiles are listed, 3.4 to 7.3 h" in notes["Owl Sign"]
    assert "No print time listed" in notes["Bare"]


# ------------------------------------------------------------------------------------------------ no AI: the index, not the websites
from printerpilot_hub.ask.keywords import keywords

SAMPLE = "I want to find small things we can see at a glance"


def test_a_sentence_becomes_its_subject_words_and_not_the_sentence():
    """MUTATION: return text.split() and 'want', 'find', 'we' come back and Printables finds nothing again."""
    assert keywords(SAMPLE) == ["small", "glance"]
    assert keywords("a bendy dragon for my desk, a DRAGON") == ["bendy", "dragon", "desk"]
    assert keywords("  the of and ") == [] and keywords("") == []


async def test_no_ai_searches_the_local_index_by_keyword_and_says_what_it_is(hub, tmp_path):
    """MUTATION: make _keyword_answer return picks=[] (or skip idx.query) and the wyverns vanish."""
    with_index(hub, tmp_path)
    j = await (await stage1(hub, "I want a bendy dragon for my desk")).json()
    assert j["curated"] is False and j["keyword"] is True and "No AI is set up" in j["reason"]
    assert j["terms"] == ["bendy", "dragon", "desk"]
    assert K["1"] in [p["id"] for p in j["picks"]] and all("reason" not in p for p in j["picks"])
    assert j["searched"] == ["printables"]                   # the sites the index HOLDS, nothing it does not
    wire("ai-search-keyword", j)


async def test_the_fallback_names_only_the_sites_the_index_holds(hub, tmp_path):
    from search_index_helpers import item
    with_index(hub, tmp_path, [item("9", "Tiny Dragon", source="makerworld")])
    j = await (await stage1(hub, "tiny dragon")).json()
    assert j["searched"] == ["makerworld"] and [p["site"] for p in j["picks"]] == ["makerworld"]


async def test_a_model_that_picks_nothing_valid_also_falls_to_the_index(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"terms": ["dragon"]}, {"overview": "", "question": "", "picks": [{"id": "ghost", "reason": "x", "direction": "d"}]})
    j = await (await stage1(hub, "a dragon")).json()
    assert j["curated"] is False and j["keyword"] is True and j["picks"] and "did not find anything" in j["reason"]


async def test_nothing_in_the_index_for_those_words_returns_no_picks_and_still_flags_keyword(hub, tmp_path):
    with_index(hub, tmp_path)
    j = await (await stage1(hub, "I want a zeppelin")).json()
    assert j["keyword"] is True and j["picks"] == [] and j["terms"] == ["zeppelin"]


async def test_a_curated_answer_is_not_marked_keyword(hub, tmp_path):
    with_index(hub, tmp_path)
    ai(hub, {"terms": ["flexi dragon"]}, picks("1"))
    j = await (await stage1(hub)).json()
    assert j["curated"] is True and "keyword" not in j
