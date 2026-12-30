"""/v1/ask/design, /v1/ask/design/{id}/discard and /v1/cad/designs/{id}/revert through the real app and the real kernel.

The "model" is a script. What is tested is what the HUB does with what it says: builds and checks it like any design,
shows what it chose, refuses what is not allowed without touching anything, and lets the customer undo."""
import pytest

import cad_helpers as H
from ask_helpers import SeqProvider, catalogue, edits, generated, install, pick, wire
from printerpilot_hub.cad import sandbox
from printerpilot_hub.llm.errors import ProviderAuthError
from test_cad_server import StubKernel, jpost, make_hub

ASK = "/v1/ask/design"


def sized(*items):
    return edits(*[(f"body.params.{k}", v, w) for k, v, w in items])


@pytest.fixture
async def hub(isolated_dirs, monkeypatch):
    H.require_kernel()
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, H.kernel())
    yield c
    await c.ctx.cad.close()
    await svc.close()
    await c.close()
    rec.close()


@pytest.fixture
async def nokernel(isolated_dirs, monkeypatch):
    c, rec, svc = await make_hub(isolated_dirs, monkeypatch, StubKernel())
    yield c
    await svc.close()
    await c.close()
    rec.close()


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    """The route tries to set Claude up on its own when nothing is configured. Never let a test spawn the real one."""
    async def none(store):
        return False
    monkeypatch.setattr("printerpilot_hub.server.autodetect.ensure_default", none)


async def designs(hub):
    return await (await hub.get("/v1/cad/designs", headers=hub.h)).json()


# ----------------------------------------------------------------- the GENERATOR answers this route, not the catalogue
BOX = "from build123d import *\nwith BuildPart() as p:\n    Box(40, 20, 8)\nresult = p.part\n"


@pytest.fixture
def sandboxed():
    ok, why = sandbox.available()
    if not ok:
        pytest.skip(why)


async def test_the_route_reaches_the_real_generator_and_stores_what_it_built(hub, sandboxed):
    """THE WHOLE POINT. Until this was wired, `generate.register_into` had no caller outside its own tests and this
    route always reached the catalogue. MUTATION: in ask/make.make_part, try propose_design first; the design then
    has catalogue `ops` instead of the script that built it, and this fails."""
    p = install(hub.ctx, SeqProvider(generated(BOX, title="Broom hook")))
    r = await jpost(hub, ASK, {"request": "a hook that holds a broom handle"})
    j = await r.json()
    assert r.status == 201 and j["created"] is True and j["route"] == "generated" and j["substituted"] is False
    assert j["part"]["generated"]["script"] == BOX and j["part"]["ops"] == []
    assert j["source"] == "ai" and j["ai"]["route"] == "generated" and j["name"] == "Broom hook"
    assert j["ready"] and j["dimensions_mm"] == [40.0, 20.0, 8.0] and j["files"]["stl"]
    assert len(p.calls) == 1, "one model call: the first script built and passed, so nothing was retried"
    wire("design-generated", j)
    assert len(await designs(hub)) == 1 and hub.drv.sent == []


async def test_the_customers_answers_to_the_ais_questions_reach_the_generator(hub, sandboxed):
    """A context question is only worth asking if the answer gets back in. MUTATION: drop `answers=_answers(body)` in
    ask_design_route."""
    p = install(hub.ctx, SeqProvider(generated(BOX)))
    await jpost(hub, ASK, {"request": "a gear reducer", "answers": "4 to 1, and a 5 mm shaft"})
    assert "4 to 1, and a 5 mm shaft" in p.calls[0][1] and "answers to your earlier questions" in p.calls[0][1]


async def test_a_catalogue_shape_substituted_for_a_failed_generation_is_disclosed_not_passed_off(hub, sandboxed):
    """Never present a guess as a result. MUTATION: in make_part, return `d.message` alone for the catalogue route; the customer
    is then handed a hook for "an articulated dragon" with nothing saying so."""
    install(hub.ctx, catalogue(pick("wall_hook"), sized(("arm_length", 40, "x"))))
    j = await (await jpost(hub, ASK, {"request": "an articulated dragon"})).json()
    assert j["created"] is True and j["route"] == "catalogue" and j["substituted"] is True
    assert j["message"].startswith("I could not design that")
    assert "NOT the thing you described" in j["message"] and "wall hook" in j["message"].lower()
    assert j["ai"]["substituted"]["why"] and j["ai"]["substituted"]["shape_name"] == "Wall hook"
    assert j["ai"]["generator"]["attempts"], "the generator's own failures are kept, not hidden"


async def test_when_neither_the_generator_nor_the_catalogue_can_help_both_reasons_are_given(hub, sandboxed):
    install(hub.ctx, catalogue(edits(refused="Nothing in the catalogue is a dragon.")))
    j = await (await jpost(hub, ASK, {"request": "an articulated dragon"})).json()
    assert j["created"] is False and j["ai"]["route"] == "none" and await designs(hub) == []
    assert j["message"].startswith("I could not design that") and "Nothing in the catalogue is a dragon" in j["message"]


async def test_a_part_that_could_not_be_fully_checked_is_not_stored_and_not_called_a_bad_design(hub, sandboxed):
    """With more than one printer and none named, the bed size is unknown, so the FIT was never checked. Saying "I
    could not design that" would be a false reason and handing over a catalogue shape would be a guess. MUTATION: in
    make_part, drop the `g.unfinished` branch; a perfectly good dragon then comes back as a wall hook."""
    hub.ctx.manager.entries["sv08"] = {"name": "SV08", "family": "klipper", "model": "sv08"}
    p = install(hub.ctx, SeqProvider(generated(BOX)))
    r = await jpost(hub, ASK, {"request": "a hook"})
    j = await r.json()
    assert r.status == 200 and j["created"] is False and j["ai"]["route"] == "unfinished"
    assert j["message"].startswith("I designed that, but I will not keep a part I could not finish checking")
    assert "Choose a printer" in j["message"] and "SV08" in j["message"] and "U1" in j["message"]
    assert len(p.calls) == 1, "an unknown bed is not something a second script could fix, so it is not retried"
    assert await designs(hub) == []


async def test_naming_a_printer_is_what_makes_it_checkable(hub, sandboxed):
    hub.ctx.manager.entries["sv08"] = {"name": "SV08", "family": "klipper", "model": "sv08"}
    install(hub.ctx, SeqProvider(generated(BOX)))
    j = await (await jpost(hub, ASK, {"request": "a hook", "printer": "u1"})).json()
    assert j["created"] is True and j["route"] == "generated" and j["printer"] == "u1"


# ----------------------------------------------------------------- 3 to 5 options, then the question
async def test_asking_for_designs_returns_several_checked_options_the_measured_spread_and_the_question(hub, sandboxed):
    """Come back with 3-5 options and ASK whether any is close enough. MUTATION: have ask_design_options store
    the first option as a design; `created` then lies and the customer never chooses."""
    scripts = ["from build123d import *\nresult = Box(60, 40, 6)\n",
               "from build123d import *\nresult = Box(20, 20, 70)\n",
               "from build123d import *\nresult = [Box(20, 20, 10), Pos(40, 0, 0) * Box(20, 20, 10)]\n"]
    install(hub.ctx, SeqProvider({"questions": ["How thick are the sticky notes?"], "approaches": [
        {"title": t, "approach": "One way.", "pieces": pc, "script": s}
        for t, pc, s in zip(("Flat tray", "Upright tower", "Two blocks"), (1, 1, 2), scripts)]}))
    r = await jpost(hub, "/v1/ask/design/options", {"request": "a desk tidy", "count": 3})
    j = await r.json()
    assert r.status == 200 and j["created"] is False and j["kind"] == "generated"
    assert [o["n"] for o in j["options"]] == [1, 2, 3] and all(o["ready"] for o in j["options"])
    assert j["ai"]["question"] and "close enough" in j["ai"]["question"] and j["ai"]["otherwise"]
    assert j["ai"]["questions"] == ["How thick are the sticky notes?"]
    assert j["ai"]["spread"]["closest"]["distance"] > 0 and len(j["ai"]["spread"]["pairs"]) == 3
    assert "Location" not in r.headers, "the set is returned whole; the only route that served it by id is gone"
    assert await designs(hub) == [], "nothing is stored until one is chosen"
    wire("design-options", j)

    # and the one they choose becomes a design, from the bytes that were checked
    r = await jpost(hub, f"/v1/ask/design/options/{j['option_set']}/choose", {"option": 2})
    d = await r.json()
    assert r.status == 201 and d["created"] is True and d["name"] == "Upright tower" and d["ready"]
    assert d["dimensions_mm"] == [20.0, 20.0, 70.0] and d["part"]["generated"]["script"] == scripts[1]
    assert len(await designs(hub)) == 1
    wire("design-option-chosen", d)
    # the rest of the set is gone, and asking for it says so instead of making something up
    assert (await jpost(hub, f"/v1/ask/design/options/{j['option_set']}/choose", {"option": 1})).status == 409


async def test_the_options_route_refuses_a_count_outside_three_to_five(hub):
    install(hub.ctx, SeqProvider({"questions": [], "approaches": []}))
    for count in (0, 2, 6, "three", 3.5, True):
        r = await jpost(hub, "/v1/ask/design/options", {"request": "a desk tidy", "count": count})
        assert r.status == 422, count
        assert "3 to 5" in (await r.json())["fix"]


async def test_the_options_route_needs_the_token_and_a_brief(hub):
    assert (await hub.request("POST", "/v1/ask/design/options")).status == 401
    assert (await hub.request("POST", "/v1/ask/design/options/x/choose")).status == 401
    install(hub.ctx, SeqProvider({"questions": [], "approaches": []}))
    assert (await jpost(hub, "/v1/ask/design/options", {})).status == 422
    assert (await jpost(hub, "/v1/ask/design/options/os-0000000000/choose", {"option": 1})).status == 404


async def test_when_no_option_survives_the_checks_nothing_is_offered_and_the_reason_is_given(hub, sandboxed):
    thin = "from build123d import *\nresult = Box(100, 100, 0.3)\n"
    install(hub.ctx, SeqProvider({"questions": [], "approaches": [
        {"title": f"Thin {i}", "approach": "", "pieces": 1, "script": thin} for i in range(3)]}))
    r = await jpost(hub, "/v1/ask/design/options", {"request": "a desk tidy", "printer": "u1"})
    j = await r.json()
    assert r.status == 200 and j["created"] is False and "could not get a printable design" in j["message"]
    assert "options" not in j and await designs(hub) == []


# ------------------------------------------------------------------------------------------------ creating
async def test_a_request_becomes_a_built_checked_design_that_says_what_the_ai_chose(hub):
    install(hub.ctx, catalogue(pick("wall_hook"), sized(("arm_length", 40, "room for a handle"))))
    r = await jpost(hub, ASK, {"request": "a hook that holds a broom handle"})
    j = await r.json()
    assert r.status == 201 and j["created"] is True and j["can_undo"] is True
    wire("design-created", j)
    assert j["source"] == "ai" and j["intent"] == "a hook that holds a broom handle"
    assert j["part"]["ops"][0]["kind"] == "wall_hook" and j["part"]["ops"][0]["params"]["arm_length"] == 40
    assert j["ai"]["shape"] == "wall_hook" and j["ai"]["changes"][0]["why"] == "room for a handle"
    # the SAME checks a hand-made design gets, on the built geometry
    assert {c["check"] for c in j["checks"]} >= {"solid", "one_piece", "watertight", "bed", "walls", "base", "overhang"}
    assert j["dimensions_mm"] and j["files"]["stl"]
    assert r.headers["Location"] == f"/v1/cad/designs/{j['design']}"
    assert len(await designs(hub)) == 1
    assert hub.drv.sent == []                                              # nothing went near the printer


async def test_the_ai_design_is_checked_against_the_bed_like_any_other(hub):
    """MUTATION: build the AI design without `entry` and the bed check disappears. A part too big for the bed must say so."""
    install(hub.ctx, catalogue(pick("box"), sized(("width", 300, "big"), ("depth", 300, "big"))))
    j = await (await jpost(hub, ASK, {"request": "a huge box", "printer": "u1"})).json()
    assert j["created"] is True and j["ready"] is False
    bed = next(c for c in j["checks"] if c["check"] == "bed")
    assert bed["status"] == "fail" and "270" in bed["sentence"]


async def test_a_refused_request_creates_nothing_and_says_so(hub):
    install(hub.ctx, catalogue(edits(refused="I can only build one shape at a time, and a clock needs many.")))
    r = await jpost(hub, ASK, {"request": "a working clock"})
    j = await r.json()
    assert r.status == 200 and j["created"] is False and "one shape at a time" in j["message"]
    wire("design-refused", j)
    assert j["message"].endswith("Nothing was made.") and await designs(hub) == []


@pytest.mark.parametrize("second", [
    sized(("arm_length", 5000, "x")),                      # outside its range
    sized(("arm_length", "forty", "x")),                   # wrong type
    sized(("nope", 1, "x")),                               # not a setting
    edits(("body.at.2", 50, "x")),                         # a real part field the AI may not touch
])
async def test_a_bad_proposal_creates_nothing(hub, second):
    install(hub.ctx, catalogue(pick("wall_hook"), second))
    j = await (await jpost(hub, ASK, {"request": "a hook"})).json()
    assert j["created"] is False and j["message"].endswith("Nothing was made.")
    assert await designs(hub) == []
    assert not list((hub.tmp / "cad").glob("*.printerpilot"))             # and no half-made folder is left behind


async def test_a_shape_the_catalogue_lacks_creates_nothing(hub):
    install(hub.ctx, catalogue(pick("rocket")))
    j = await (await jpost(hub, ASK, {"request": "a rocket"})).json()
    assert j["created"] is False and await designs(hub) == []


# ------------------------------------------------------------------------------------------------ the hub's own sentences
async def test_with_no_ai_the_hub_says_so_and_points_at_the_menus(hub):
    r = await jpost(hub, ASK, {"request": "a hook"})
    j = await r.json()
    assert r.status == 422 and "No AI is set up" in j["reason"] and "menus" in j["fix"]
    assert await designs(hub) == []


async def test_a_provider_that_cannot_answer_is_reported_in_its_own_words(hub):
    err = ProviderAuthError("Claude is not signed in on this Mac.", "Open Claude Code on the Mac and sign in.")
    install(hub.ctx, catalogue(pick("coaster"), error=err))
    r = await jpost(hub, ASK, {"request": "a coaster"})
    j = await r.json()
    assert r.status == 502 and j["reason"] == "Claude is not signed in on this Mac." and "sign in" in j["fix"]
    assert await designs(hub) == []


async def test_an_unexpected_error_is_a_plain_sentence_not_a_traceback(hub):
    install(hub.ctx, catalogue(pick("coaster"), error=RuntimeError("boom /Users/secret/path")))
    r = await jpost(hub, ASK, {"request": "a coaster"})
    j = await r.json()
    assert r.status == 502 and "did not answer" in j["reason"] and "secret" not in str(j)


async def test_bad_input_has_the_standard_error_shape(hub):
    install(hub.ctx, catalogue(pick("coaster")))
    assert (await hub.post(ASK, data="nope", headers=hub.h)).status == 400
    r = await jpost(hub, ASK, {})
    assert r.status == 422 and (await r.json())["fix"]
    assert (await jpost(hub, ASK, {"request": "a hook", "printer": "nope"})).status == 404


async def test_every_ask_route_needs_the_token(hub):
    for method, path in (("GET", "/v1/ask"), ("POST", ASK), ("POST", "/v1/ask/design/x/discard"),
                         ("POST", "/v1/ask/slice"), ("POST", "/v1/ask/why"), ("POST", "/v1/cad/designs/x/revert")):
        assert (await hub.request(method, path)).status == 401, path


async def test_without_the_kernel_nothing_half_made_is_left(nokernel):
    install(nokernel.ctx, catalogue(pick("coaster"), sized()))
    r = await jpost(nokernel, ASK, {"request": "a coaster"})
    assert r.status == 503 and (await r.json())["reason"]
    assert not list((nokernel.tmp / "cad").glob("*.printerpilot"))


async def test_the_capabilities_route_names_what_can_and_cannot_be_asked(hub):
    j = await (await hub.get("/v1/ask", headers=hub.h)).json()
    assert j["ai_ready"] is False and "menus" in j["ai_note"] and j["menus_still_complete"] is True
    wire("capabilities", j)
    assert j["design"]["cannot"] and j["slice"]["cannot"] and j["why"]["subjects"] == ["print", "check", "slice", "setting", "printer"]
    install(hub.ctx, catalogue(pick("coaster")))
    assert (await (await hub.get("/v1/ask", headers=hub.h)).json())["ai_ready"] is True


# ------------------------------------------------------------------------------------------------ undo
async def test_discard_removes_an_untouched_ai_design(hub):
    install(hub.ctx, catalogue(pick("coaster"), sized()))
    j = await (await jpost(hub, ASK, {"request": "a coaster"})).json()
    r = await jpost(hub, f"/v1/ask/design/{j['design']}/discard", {})
    assert r.status == 200 and (await r.json()) == {"discarded": j["design"]}
    assert await designs(hub) == [] and (await hub.get(f"/v1/cad/designs/{j['design']}", headers=hub.h)).status == 404


async def test_discard_refuses_once_the_customer_has_changed_it_and_keeps_it(hub):
    """MUTATION: drop the source/revision-count guard and this deletes the customer's own work."""
    install(hub.ctx, catalogue(pick("coaster"), sized()))
    j = await (await jpost(hub, ASK, {"request": "a coaster"})).json()
    r = await jpost(hub, f"/v1/cad/designs/{j['design']}/revisions",
                    {"change": {"type": "set", "values": {"body.params.thickness": 5}}})
    assert r.status == 201
    r = await jpost(hub, f"/v1/ask/design/{j['design']}/discard", {})
    assert r.status == 409 and "Library" in (await r.json())["fix"]
    assert len(await designs(hub)) == 1


async def test_discard_refuses_a_design_the_customer_made_themselves(hub):
    from cad_helpers import TRAY, part
    d = await (await jpost(hub, "/v1/cad/designs", {"part": part(TRAY)})).json()
    r = await jpost(hub, f"/v1/ask/design/{d['design']}/discard", {})
    assert r.status == 409 and len(await designs(hub)) == 1
    assert (await jpost(hub, "/v1/ask/design/nothing/discard", {})).status == 404


async def test_revert_makes_a_new_revision_with_the_old_steps_and_keeps_history(hub):
    install(hub.ctx, catalogue(pick("coaster"), sized()))
    d1 = await (await jpost(hub, ASK, {"request": "a coaster"})).json()
    base = d1["part"]["ops"][0]["params"]["thickness"]
    d2 = await (await jpost(hub, f"/v1/cad/designs/{d1['design']}/revisions",
                            {"change": {"type": "set", "values": {"body.params.thickness": base + 3}}})).json()
    assert d2["part"]["ops"][0]["params"]["thickness"] == base + 3
    r = await jpost(hub, f"/v1/cad/designs/{d1['design']}/revert", {"to": d1["revision"]})
    j = await r.json()
    assert r.status == 201 and j["part"]["ops"][0]["params"]["thickness"] == base and j["seq"] == 3
    wire("design-reverted", j)
    assert j["parent"] == d2["revision"] and j["intent"] == "Went back to an earlier version."
    full = await (await hub.get(f"/v1/cad/designs/{d1['design']}", headers=hub.h)).json()
    assert len(full["revisions"]) == 3                                    # nothing was deleted
    # and the undo can itself be undone
    r = await jpost(hub, f"/v1/cad/designs/{d1['design']}/revert", {"to": d2["revision"]})
    assert (await r.json())["part"]["ops"][0]["params"]["thickness"] == base + 3


async def test_revert_to_a_revision_that_does_not_exist_changes_nothing(hub):
    install(hub.ctx, catalogue(pick("coaster"), sized()))
    d = await (await jpost(hub, ASK, {"request": "a coaster"})).json()
    for to in ("01ARZ3NDEKTSV4RRFFQ69G5FAV", "nope", None, 7, ["x"]):
        r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revert", {"to": to})
        assert r.status == 404, to
    assert len((await (await hub.get(f"/v1/cad/designs/{d['design']}", headers=hub.h)).json())["revisions"]) == 1


async def test_asking_to_change_an_existing_design_is_undoable_with_revert(hub):
    """The existing 'instruction' route is the ask-to-edit door; its result names the previous revision and revert undoes it."""
    install(hub.ctx, catalogue(pick("wall_hook"), sized(("arm_length", 40, "x")), sized(("arm_length", 60, "longer"))))
    d1 = await (await jpost(hub, ASK, {"request": "a hook"})).json()
    r = await jpost(hub, f"/v1/cad/designs/{d1['design']}/revisions", {"instruction": "make the arm longer"})
    d2 = await r.json()
    assert r.status == 201 and d2["source"] == "ai" and d2["previous"] == d1["revision"]
    assert d2["part"]["ops"][0]["params"]["arm_length"] == 60
    (c,) = d2["ai"]["changes"]                         # what changed, in the customer's words, computed from the part
    assert (c["label"], c["from"], c["to"], c["why"]) == ("how far the hook sticks out", 40, 60, "longer")
    wire("revise-changed", d2)
    d3 = await (await jpost(hub, f"/v1/cad/designs/{d1['design']}/revert", {"to": d2["previous"]})).json()
    assert d3["part"]["ops"][0]["params"]["arm_length"] == 40


async def test_an_instruction_the_ai_cannot_act_on_changes_nothing_and_says_why(hub):
    install(hub.ctx, catalogue(pick("wall_hook"), sized(("arm_length", 40, "x")), edits(refused="That needs a new part, not a new size.")))
    d1 = await (await jpost(hub, ASK, {"request": "a hook"})).json()
    r = await jpost(hub, f"/v1/cad/designs/{d1['design']}/revisions", {"instruction": "add a clip"})
    j = await r.json()
    assert r.status == 200 and j["changed"] is False and "new part" in j["message"] and j["message"].endswith("Nothing was changed.")
    wire("revise-unchanged", j)
    assert len((await (await hub.get(f"/v1/cad/designs/{d1['design']}", headers=hub.h)).json())["revisions"]) == 1


async def test_the_edit_by_sentence_door_sets_claude_up_like_every_other_ask(hub, monkeypatch):
    """MUTATION: put the old configured_count() gate back in cad_revise. 'Describe a design' would work on a fresh hub and
    'make it taller' on the same design would say no AI is set up."""
    from cad_helpers import TRAY, part
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.llm.config import LLMStore
    d = await (await jpost(hub, "/v1/cad/designs", {"part": part(TRAY)})).json()
    provider = SeqProvider(edits(("base.wall", 3.0, "thicker")))
    store = LLMStore(keys=MemoryStore(), provider_factory=lambda **kw: provider)
    hub.ctx.llm = store                                    # nothing configured yet: a fresh hub
    calls = []

    async def setup(s):                                    # what the real auto-setup does: configure the store in place
        calls.append(1)
        s.put("claude", {"kind": "openai_compatible", "base_url": "http://localhost:1/v1", "model": "m", "default": True})
        return True
    monkeypatch.setattr("printerpilot_hub.server.autodetect.ensure_default", setup)
    r = await jpost(hub, f"/v1/cad/designs/{d['design']}/revisions", {"instruction": "thicker walls"})
    j = await r.json()
    assert r.status == 201 and calls == [1] and j["source"] == "ai", j
