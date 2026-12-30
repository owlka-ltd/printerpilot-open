"""Ask why: the answer is built from what the hub recorded, the facts are shown, and with none the model is not asked."""
import json
import re
from pathlib import Path

import pytest

from ask_helpers import SeqProvider, install, wire
from printerpilot_hub.ask import why
from printerpilot_hub.llm.errors import ProviderAuthError
from printerpilot_hub.server import CTX
from printerpilot_hub.slicer.schema import SettingDef
from test_slicer_server import body, hub, wait_job            # noqa: F401  (hub is a fixture)


# ------------------------------------------------------------------------------------------------ unit
async def test_with_no_facts_the_model_is_never_asked_and_nothing_is_invented():
    """MUTATION: remove the early return and a general-knowledge answer is produced for a failure nobody recorded."""
    p = SeqProvider()
    a = await why.answer_why(p, "why did it fail?", why.Facts("print", "A print attempt"))
    assert a.answered is False and a.text == why.NOTHING and a.based_on == [] and p.calls == []


async def test_the_model_sees_only_the_facts_and_is_told_to_stay_inside_them():
    f = why.Facts("print", "A print attempt")
    f.add("failure class", "spaghetti")
    f.add("failed at layer", 212)
    p = SeqProvider(text="It failed at layer 212, recorded as spaghetti.")
    a = await why.answer_why(p, "why did it fail?", f)
    assert a.answered and a.text.startswith("It failed at layer 212") and a.based_on == ["failure class", "failed at layer"]
    sent = json.loads(p.calls[0][1])
    assert sent["context"]["risk_findings"][0]["facts"] == f.items and sent["context"]["allowed"] == {}
    assert "ONLY the facts" in sent["question"] and "instead of guessing" in sent["question"]
    assert a.facts["facts"] == f.items                                         # shown back, so it can be checked


async def test_it_can_change_nothing_it_has_no_allowed_set():
    f = why.Facts("slice", "s")
    f.add("x", 1)
    p = SeqProvider(text="ok")
    await why.answer_why(p, "q", f)
    assert [c[0] for c in p.calls] == ["complete"]                              # prose only: never the typed-edit call


async def test_empty_question_is_not_asked():
    f = why.Facts("print", "t")
    f.add("a", 1)
    p = SeqProvider()
    assert (await why.answer_why(p, "  ", f)).answered is False and p.calls == []


async def test_a_blank_model_answer_falls_back_to_showing_the_facts():
    f = why.Facts("print", "t")
    f.add("a", 1)
    a = await why.answer_why(SeqProvider(text="   "), "why?", f)
    assert a.answered is False and a.facts["facts"] == f.items


async def test_huge_facts_are_cut_from_the_end_not_sent_whole():
    f = why.Facts("print", "t")
    f.add("headline", "kept")
    f.add("bulk", "x" * 50_000)
    p = SeqProvider()
    a = await why.answer_why(p, "why?", f)
    assert [i["label"] for i in a.facts["facts"]] == ["headline"]
    assert len(p.calls[0][1]) < why.MAX_FACT_CHARS + 2000


def test_gatherers_keep_what_matters_and_say_when_the_outcome_is_not_recorded():
    f = why.facts_from_attempt({"outcome": None, "started_at": "t", "brand": "Sovol", "interventions": 0, "materials": []})
    d = {i["label"]: i["value"] for i in f.items}
    assert "not recorded" in d["outcome"] and d["brand"] == "Sovol" and "materials" not in d
    f = why.facts_from_attempt({"outcome": "failed", "failure_class": "warp", "failed_at_layer": 40}, {"layer_height": "0.2", "zzz": 1},
                               interesting={"layer_height"})
    assert {i["label"]: i["value"] for i in f.items}["slicer settings used"] == {"layer_height": "0.2"}


def test_check_gatherer_quotes_the_checks_own_sentences():
    f = why.facts_from_checks({"name": "Hook", "summary": "It will not print as it is: too big",
                               "checks": [{"check": "bed", "status": "fail", "sentence": "270 mm bed, part is 300 mm"}],
                               "ai": {"changes": [{"key": "k"}]}})
    d = {i["label"]: i["value"] for i in f.items}
    assert d["checks"][0]["said"] == "270 mm bed, part is 300 mm" and d["what the AI chose"] == [{"key": "k"}]


# ------------------------------------------------------------------------------------------------ the route
ASK = "/v1/ask/why"


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    async def none(store):
        return False
    monkeypatch.setattr("printerpilot_hub.server.autodetect.ensure_default", none)


def ai(hub, text="Answer from the facts.", **kw):
    return install(hub.server.app[CTX], SeqProvider(text=text, **kw))


async def why_post(hub, subject, question="why did this fail?"):
    return await hub.post(ASK, headers=hub.h, json={"question": question, "subject": subject})


def attempt(hub, outcome="failed"):
    lg = hub.server.app[CTX].ledger
    aid = lg.start_attempt("sv08-max", brand="Sovol", model="SV08 Max", settings={"layer_height": "0.2", "wall_loops": "2"},
                           materials=[{"slot": 0, "type": "PLA", "brand": "X", "colour": "#888", "spool_id": None}])
    if outcome:
        lg.finish_attempt(aid, outcome, failure_class="warp", failed_at_layer=40)
    return aid


async def test_why_a_print_failed_is_answered_from_the_ledger_row_and_shows_it(hub):
    p = ai(hub, "It warped at layer 40.")
    j = await (await why_post(hub, {"kind": "print", "id": attempt(hub)})).json()
    assert j["answered"] is True and j["answer"] == "It warped at layer 40."
    facts = {i["label"]: i["value"] for i in j["facts"]["facts"]}
    assert facts["failure class"] == "warp" and facts["failed at layer"] == 40 and facts["outcome"] == "failed"
    assert facts["slicer settings used"] == {"layer_height": "0.2", "wall_loops": "2"}
    assert "failure class" in j["based_on"]
    wire("why-answered", j)
    sent = json.loads(p.calls[0][1])["context"]["risk_findings"][0]
    assert sent["kind"] == "hub_facts" and {i["label"] for i in sent["facts"]} == set(facts)


async def test_a_print_with_no_recorded_outcome_says_that_to_the_model(hub):
    p = ai(hub)
    j = await (await why_post(hub, {"kind": "print", "id": attempt(hub, outcome=None)})).json()
    d = {i["label"]: i["value"] for i in j["facts"]["facts"]}
    assert "not recorded" in d["outcome"] and "failure class" not in d


async def test_an_unknown_print_is_a_404_and_the_model_is_not_asked(hub):
    p = ai(hub)
    r = await why_post(hub, {"kind": "print", "id": "01ARZ3NDEKTSV4RRFFQ69G5FAV"})
    assert r.status == 404 and p.calls == []


async def test_why_a_slice_changed_comes_from_the_plan_card(hub):
    j = await (await hub.post("/v1/slicer/slice", headers=hub.h, json=body(
        hub, proposals=[{"key": "wall_loops", "value": 4, "why": "thin arms"}]))).json()
    await wait_job(hub, j["job_id"])
    p = ai(hub, "Wall count went from 2 to 4.")
    a = await (await why_post(hub, {"kind": "slice", "id": j["job_id"]}, "what changed?")).json()
    d = {i["label"]: i["value"] for i in a["facts"]["facts"]}
    assert d["settings that changed"][0]["setting"] and d["settings that changed"][0]["why"] == "thin arms"
    assert "time, filament and layers, before and after" in d and a["answered"]
    assert (await why_post(hub, {"kind": "slice", "id": "nope"})).status == 404


async def test_why_a_design_check_failed_quotes_the_checks(hub, monkeypatch):
    view = {"name": "Big box", "summary": "It will not print as it is: too wide.", "dimensions_mm": [300, 300, 20],
            "checks": [{"check": "bed", "status": "fail", "sentence": "It is 300 mm wide; the bed is 270 mm."}], "intent": "a huge box"}
    from printerpilot_hub.cad.service import CadService
    monkeypatch.setattr(CadService, "get_revision", lambda self, d, r, e=None: view)
    ai(hub, "It is wider than the bed.")
    j = await (await why_post(hub, {"kind": "check", "id": "any-design"}, "why will it not print?")).json()
    d = {i["label"]: i["value"] for i in j["facts"]["facts"]}
    assert d["checks"][0]["said"] == "It is 300 mm wide; the bed is 270 mm." and j["answered"]


async def test_a_setting_is_explained_from_the_slicers_own_description(hub, monkeypatch):
    class S:
        keys = {"wall_loops": SettingDef("wall_loops", "coInt", "Wall loops", tooltip="Number of walls per layer",
                                         category="Strength", min=1, max=1000, confidence="high")}
    monkeypatch.setattr(hub.svc, "schema", lambda: S())
    p = ai(hub, "It is how many outlines are printed.")
    j = await (await why_post(hub, {"kind": "setting", "key": "wall_loops"}, "what is this?")).json()
    d = {i["label"]: i["value"] for i in j["facts"]["facts"]}
    assert d["what the slicer says it does"] == "Number of walls per layer" and d["allowed range"] == {"min": 1, "max": 1000}
    assert (await why_post(hub, {"kind": "setting", "key": "no_such"})).status == 404


async def test_a_setting_with_no_settings_list_says_so_and_does_not_guess(hub, monkeypatch):
    monkeypatch.setattr(hub.svc, "schema", lambda: None)
    p = ai(hub)
    r = await why_post(hub, {"kind": "setting", "key": "wall_loops"})
    assert r.status == 404 and "list of slicer settings is missing" in (await r.json())["reason"] and p.calls == []


@pytest.mark.parametrize("subject", [None, "print", {}, {"kind": "weather"}, {"kind": ["print"]}, 7])
async def test_a_subject_that_is_not_one_of_the_four_is_refused(hub, subject):
    p = ai(hub)
    r = await hub.post(ASK, headers=hub.h, json={"question": "why?", "subject": subject})
    assert r.status == 422 and (await r.json())["fix"] and p.calls == []


async def test_input_errors_and_no_ai_use_the_standard_shape(hub):
    assert (await hub.post(ASK, headers=hub.h, data="x")).status == 400
    r = await hub.post(ASK, headers=hub.h, json={"subject": {"kind": "print", "id": "x"}})
    assert r.status == 422 and "question" in (await r.json())["fix"]
    r = await why_post(hub, {"kind": "print", "id": attempt(hub)})                 # facts exist, but no AI is set up
    j = await r.json()
    assert r.status == 422 and "No AI is set up" in j["reason"]


async def test_a_provider_failure_is_reported_in_its_own_words(hub):
    ai(hub, error=ProviderAuthError("Claude is not signed in on this Mac.", "Sign in, then try again."))
    r = await why_post(hub, {"kind": "print", "id": attempt(hub)})
    j = await r.json()
    assert r.status == 502 and j["reason"] == "Claude is not signed in on this Mac." and j["fix"] == "Sign in, then try again."


async def test_nothing_recorded_is_answered_without_the_model_and_has_the_same_wire_shape(hub, monkeypatch):
    """A setting whose description is empty still has a name; the pure case (no facts at all) is the unit test above. Here: the
    wire shape of the 'nothing recorded' answer, which the phone must also decode."""
    ans = await why.answer_why(SeqProvider(), "why?", why.Facts("print", "t"))
    wire("why-nothing", {**ans.to_dict()})


# ------------------------------------------------------------------------------------------------ "what does this setting do"
# The one place the model may answer from general knowledge (see the why.py docstring). Everything else stays strict.
def _setting_facts(key="layer_height", current=None, **kw):
    return why.facts_from_setting(SettingDef(key, "coFloat", None, category="Quality", min=0.0, confidence="high", **kw), current)


@pytest.mark.parametrize("q", ["what does this setting do?", "What is this?", "explain this setting", "What does layer_height do",
                               "what's this for", "how does this work", "What is this setting for?", "What does layer height do?",
                               "what does it do"])
def test_the_what_does_it_do_shape_is_recognised(q):
    assert why.asks_what_it_does(q, "layer_height", "Layer height")


@pytest.mark.parametrize("q", [
    # first person and advice, as before
    "why is my layer height 0.2?", "what should I set it to?", "what does this do for my print?", "why did this fail?",
    "what is the best value", "should I increase it", "what is the current value", "what does this do on my printer",
    "", "tell me a joke",
    # the review's seven, which a deny-list let through: a NAMED printer, material or number
    "What does this setting do for the A1?", "what does the setting do on the U1", "What does this do to PETG?",
    "what does it mean when it is 0.2", "what does this mean for the filament", "explain ironing for the sv08",
    "What does the printer do with this setting?",
    # and the four the coordinator named
    "what does this do for the A1", "what does it do to PETG", "what does it mean when it is 0.2", "what does this do on the U1",
    # too long, even if every word is harmless
    "what does this setting do and what does it do and what is it for really",
    "what does this setting do what does this setting do what is this setting"])      # every word allowed, only the length rules it out
def test_a_question_about_their_setup_or_any_unrecognised_word_is_not_the_general_shape(q):
    """MUTATION: put the old deny-list back, or let a leftover word through, and the named printer / material / number cases go general."""
    assert not why.asks_what_it_does(q, "ironing_type", "Ironing type")
    assert not why.asks_what_it_does(q, "layer_height", "Layer height")


def test_the_questions_the_app_suggests_pass_the_shape_check_for_every_setting():
    """The suggestions are in the Swift file (SettingAsk.suggestions); a tightening here must not exclude them."""
    swift = (Path(__file__).resolve().parents[2] / "PrinterPilot" / "Features" / "Make" / "Slice" / "SlicerSettingsView.swift").read_text()
    m = re.search(r"enum SettingAsk \{\s*static let suggestions = \[(.*?)\]", swift, re.S)
    assert m, "the app has no SettingAsk.suggestions"
    qs = re.findall(r'"([^"]+)"', m.group(1))
    assert len(qs) >= 2
    for q in qs:
        for key, label in (("layer_height", "Layer height"), ("mstpp", "Mstpp"), ("x", "X"), ("gcode_flavor", "G-code flavor")):
            assert why.asks_what_it_does(q, key, label), (q, key)


async def test_a_what_does_it_do_question_may_use_general_knowledge_in_a_labelled_half():
    """MUTATION: drop the general branch and the model is told to answer from recorded facts only, so it says 'not recorded'."""
    f = _setting_facts(current="0.2")
    p = SeqProvider(text="In general: it sets how thick each layer is.\nOn your setup: it is currently 0.2.")
    a = await why.answer_why(p, "what does this setting do?", f)
    sent = json.loads(p.calls[0][1])
    assert a.answered and a.based_on[0] == why.GENERAL_SOURCE and "current value" in a.based_on
    q = sent["question"]
    assert "In general:" in q and "On your setup:" in q and "layer_height" in q
    assert "NEVER about this customer" in q and "ONLY the facts" in q       # the two halves must not blur
    assert sent["context"]["risk_findings"][0]["facts"] == f.items          # the model is given no explanation to quote
    assert not any(i["label"] == "what the slicer says it does" for i in f.items)


async def test_the_model_may_say_it_does_not_know_and_is_told_to_rather_than_guess():
    """mstpp is one of the two keys with no knowable meaning. MUTATION: remove the IDK clause and the model is pushed to produce a sentence."""
    f = _setting_facts("mstpp")
    p = SeqProvider(text="In general: " + why.IDK + "\nOn your setup: Nothing is recorded about your setup for this setting.")
    a = await why.answer_why(p, "what does this setting do?", f)
    q = json.loads(p.calls[0][1])["question"]
    assert a.answered and why.IDK in a.text                                  # an honest "I do not know" is a real answer
    assert "mstpp" in q and why.IDK in q and "Do not guess" in q and "abbreviation" in q


@pytest.mark.parametrize("kind,title", [("print", "A print attempt"), ("check", "Printability checks"), ("slice", "A slice result")])
async def test_every_other_subject_keeps_the_recorded_facts_only_rule_even_for_that_question(kind, title):
    """MUTATION: drop the subject test and a print/check/slice may be 'explained' from general knowledge."""
    f = why.Facts(kind, title)
    f.add("name in the slicer", "layer_height")                              # even with a key in the facts
    p = SeqProvider(text="ok")
    a = await why.answer_why(p, "what does this do?", f)
    q = json.loads(p.calls[0][1])["question"]
    assert "ONLY the facts" in q and "In general:" not in q and why.GENERAL_SOURCE not in a.based_on


async def test_a_setting_question_about_their_own_value_keeps_the_strict_rule():
    """MUTATION: drop the shape test and 'why is MY value this' is answered from general knowledge."""
    f = _setting_facts(current="0.2")
    p = SeqProvider(text="ok")
    a = await why.answer_why(p, "why is my layer height this?", f)
    q = json.loads(p.calls[0][1])["question"]
    assert "ONLY the facts" in q and "In general:" not in q and why.GENERAL_SOURCE not in a.based_on


async def test_the_route_answers_what_a_bundled_setting_does_with_the_general_half_marked(hub):
    p = ai(hub, "In general: " + why.IDK + "\nOn your setup: Nothing is recorded about your setup for this setting.")
    j = await (await why_post(hub, {"kind": "setting", "key": "mstpp"}, "what does this setting do?")).json()
    assert j["answered"] and j["based_on"][0] == why.GENERAL_SOURCE and why.IDK in j["answer"]
    assert "mstpp" in json.loads(p.calls[0][1])["question"]
    assert all(i["label"] != "what the slicer says it does" for i in j["facts"]["facts"])
