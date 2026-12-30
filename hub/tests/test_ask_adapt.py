"""Ask for a change on the adapt result (the screen the app has): `request` is asked of the AI, `asked` replays earlier
accepted edits with no model call. Through the real app and the fake Orca; the "model" is a script."""
import pytest

from ask_helpers import SeqProvider, edits, install, wire
from adapt_helpers import four_colour_cfg, make_3mf
from printerpilot_hub.llm.errors import ProviderAuthError
from test_adapt_server import hub, post, settle                    # noqa: F401  (hub is a fixture)

APPLY = "/v1/adapt/apply"


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    async def none(store):
        return False
    monkeypatch.setattr("printerpilot_hub.server.autodetect.ensure_default", none)


def body(hub, **kw):
    f = make_3mf(hub.tmp / "a1.3mf", four_colour_cfg())
    return {"path": str(f), "printer": "u1", **kw}


async def run(hub, **kw):
    r = await post(hub, APPLY, body(hub, **kw))
    assert r.status == 202, await r.text()
    return await settle(hub, (await r.json())["job_id"])


def ai(hub, *outs, **kw):
    return install(hub.ctx, SeqProvider(*outs, **kw))


def applied(hub, done, key):
    job = hub.ctx.slicer.jobs[done["result"]["slice_job_id"]]
    return job.result.override_effects[key]["applied"], job.summary["overrides"].get(key)


async def test_a_request_becomes_typed_edits_in_the_slice_and_the_result_says_what_changed(hub):
    p = ai(hub, edits(("wall_loops", 7, "more outlines make thin parts stronger")))
    done = await run(hub, request="make this stronger")
    r = done["result"]
    assert done["state"] == "done" and r["ok"]
    asked = r["ai"]["asked"]
    assert asked["request"] == "make this stronger" and asked["refused_edits"] == []
    (c,) = asked["changes"]
    assert c["key"] == "wall_loops" and c["to"] == "7" and c["why"].startswith("more outlines") and c["from"] is not None
    assert asked["edits"] == [{"key": "wall_loops", "value": "7", "why": c["why"]}]
    assert any(x["kind"] == "asked" and "as you asked" in x["text"] for x in r["changes"])
    assert not any(x["kind"] == "intent" and "wall count" in x["text"] for x in r["changes"])   # not mislabelled as the designer's
    assert applied(hub, done, "wall_loops") == (True, "7")
    wire("adapt-asked", done)
    assert [c[0] for c in p.calls].count("complete_json") == 1               # the ask only: no automatic departures this run


async def test_replaying_the_edits_needs_no_ai_and_gives_the_same_slice(hub):
    ai(hub, edits(("wall_loops", 7, "a bit stronger now")))
    first = await run(hub, request="a bit stronger now")
    hub.ctx.llm = type(hub.ctx.llm)(keys=hub.ctx.llm.keys)                  # now there is NO AI at all
    again = await run(hub, asked=first["result"]["ai"]["asked"]["edits"])
    assert again["state"] == "done" and applied(hub, again, "wall_loops") == (True, "7")
    assert again["result"]["ai"]["asked"]["changes"][0]["to"] == "7"
    assert again["result"]["numbers"] == first["result"]["numbers"]


async def test_undo_is_replaying_without_the_edit(hub):
    ai(hub, edits(("wall_loops", 7, "a bit stronger now")), edits())                  # then the automatic pass has nothing to add
    first = await run(hub, request="a bit stronger now")
    undone = await run(hub, asked=[])
    assert undone["state"] == "done"
    assert not any(x["kind"] == "asked" for x in undone["result"]["changes"])
    assert undone["result"]["ai"]["asked"] is None
    assert hub.ctx.slicer.jobs[undone["result"]["slice_job_id"]].summary["overrides"].get("wall_loops") != "7"


async def test_a_second_ask_adds_to_the_first_and_a_new_edit_to_the_same_setting_replaces_it(hub):
    ai(hub, edits(("wall_loops", 7, "a bit stronger now")), edits(("wall_loops", 8, "even stronger than that"), ("sparse_infill_density", 40, "a denser inside")))
    first = await run(hub, request="a bit stronger now")
    # the client sends back what it accepted; a model that sees the current state adds to it
    second = await run(hub, request="even stronger", asked=first["result"]["ai"]["asked"]["edits"])
    a = second["result"]["ai"]["asked"]
    assert {e["key"]: e["value"] for e in a["edits"]} == {"wall_loops": "8", "sparse_infill_density": "40%"}
    assert [c["key"] for c in a["changes"]].count("wall_loops") == 1


@pytest.mark.parametrize("bad,why", [
    ({"key": "skirt_loops", "value": 99, "why": "a reason people can read"}, "outside"),
    ({"key": "wall_loops", "value": "many", "why": "a reason people can read"}, "number"),
    ({"key": "not_a_real_setting", "value": "G28", "why": "a reason people can read"}, "not a setting"),
    ({"key": "wall_loops", "value": 5, "why": ""}, "No reason"),
])
async def test_a_tampered_replay_is_refused_edit_by_edit_and_nothing_is_applied(hub, bad, why):
    """The replay path is a way in that skips the model, so it must go through the same checks."""
    done = await run(hub, asked=[bad])
    a = done["result"]["ai"]["asked"]
    assert done["state"] == "done" and a["edits"] == [] and a["changes"] == []
    assert why in a["refused_edits"][0]["reason"]
    assert hub.ctx.slicer.jobs[done["result"]["slice_job_id"]].summary["overrides"].get(bad["key"]) in (None, "4", "3", "2")
    assert not any(x["kind"] == "asked" for x in done["result"]["changes"])


async def test_a_locked_setting_cannot_be_asked_for(hub):
    ai(hub, edits(("wall_loops", 7, "a bit stronger now")))
    done = await run(hub, request="stronger", locks=["wall_loops"])
    a = done["result"]["ai"]["asked"]
    assert a["edits"] == [] and a["refused_edits"] and "Nothing was changed" in a["message"]


async def test_a_declined_ask_is_a_finished_slice_with_the_models_reason(hub):
    ai(hub, edits(refused="That needs a different printer, not a setting."))
    done = await run(hub, request="print it in metal")
    a = done["result"]["ai"]["asked"]
    assert done["state"] == "done" and a["refused"].startswith("That needs a different printer") and a["edits"] == []


async def test_a_request_with_no_ai_says_so_and_starts_nothing(hub):
    r = await post(hub, APPLY, body(hub, request="a bit stronger now"))
    j = await r.json()
    assert r.status == 422 and "No AI is set up" in j["reason"]
    assert hub.ctx.adapt is None or hub.ctx.adapt.jobs == {}


async def test_an_ai_that_cannot_answer_fails_the_job_in_its_own_words(hub):
    ai(hub, edits(), error=ProviderAuthError("Claude is not signed in on this Mac.", "Sign in, then try again."))
    done = await run(hub, request="a bit stronger now")
    assert done["state"] == "failed"
    assert done["result"]["reason"] == "Claude is not signed in on this Mac. Sign in, then try again. Nothing was changed."


@pytest.mark.parametrize("extra", [{"request": ""}, {"request": 5}, {"asked": "x"}, {"asked": [1]}, {"asked": {"a": 1}}])
async def test_bad_ask_input_is_a_422(hub, extra):
    ai(hub, edits())
    r = await post(hub, APPLY, body(hub, **extra))
    assert r.status == 422 and (await r.json())["fix"]


async def test_a_setting_the_chosen_profile_does_not_carry_is_refused_not_invented(hub):
    """MUTATION: drop has_setting and an override is sent for a key the profile has no value for."""
    ai(hub, edits(("top_shell_layers", 9, "lid")))                          # the synthetic U1 profile has no such key
    done = await run(hub, request="thicker lid")
    a = done["result"]["ai"]["asked"]
    assert a["edits"] == [] and "not a setting that may be changed" in a["refused_edits"][0]["reason"]   # not even offered to the model


async def test_a_filament_setting_he_changed_is_applied_not_refused_as_missing(hub):
    """The model page sends his changed settings as `asked`. A filament setting (nozzle temperature) lives in the filament
    profile, not the process or machine one, and was refused as "no such setting", so the slice silently ignored it
    (Mac UX sweep). MUTATION: drop the filaments from `has_setting` in AdaptEngine."""
    done = await run(hub, asked=[{"key": "nozzle_temperature", "value": "230", "why": "you asked for it"}])
    a = done["result"]["ai"]["asked"]
    assert done["state"] == "done" and a["refused_edits"] == [], a["refused_edits"]
    assert [c["key"] for c in a["changes"]] == ["nozzle_temperature"]
    applied_now, value = applied(hub, done, "nozzle_temperature")
    assert applied_now and "230" in str(value)
