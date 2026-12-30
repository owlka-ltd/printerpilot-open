"""Ask to change a slice: typed edits to slicer settings, checked against the SCHEMA the settings screen is drawn from.

Unit half: ``propose_slice_changes`` against the REAL bundled schema with a scripted model. Route half: ``/v1/ask/slice``
through the real app and the repo's fake Orca, from the model's words to the plan card.

the assistant used to reach the 32 settings of ``intent_map.json`` and told the customer it could not change anything
else. It now reaches every setting the All settings screen reaches (``ask/reach.py``); the tests below that used to pin
the 32-item list now pin the opposite, and the ones that pin a refusal pin the schema's own refusals."""
import pytest

from ask_helpers import SeqProvider, edits, install
from printerpilot_hub.ask import slice as ask_slice
from printerpilot_hub.ask.reach import Reach
from printerpilot_hub.server import CTX
from printerpilot_hub.slicer import intent as intent_mod
from printerpilot_hub.slicer import text as text_mod
from printerpilot_hub.slicer.schema import load_schema
from printerpilot_hub.slicer.service import bundled_schema_path
from test_slicer_server import BODY, body, hub, wait_job            # noqa: F401  (hub is a fixture)

IM = intent_mod.load()
SCHEMA = text_mod.apply_labels(load_schema(bundled_schema_path()),          # names, as the hub gives the app
                               {k: IM.entry(k)["label"] for k in IM.keys()})
REACH = Reach(SCHEMA, IM)
CURRENT = {"layer_height": "0.2", "wall_loops": "2", "sparse_infill_density": "15%", "outer_wall_speed": "60",
           "brim_width": "0", "nozzle_temperature": ["210"], "nozzle_temperature_range_high": ["230"],
           "machine_start_gcode": "G28\nM190 S60\n"}


async def ask(provider, request="make this stronger", locks=(), current=None, **kw):
    return await ask_slice.propose_slice_changes(
        provider, REACH, request=request, current=current or CURRENT, locks=set(locks), printer={"name": "SV08"},
        printer_class="corexy_enclosed", filament_class="PLA", labels={"wall_loops": "Wall count"}, im=IM, **kw)


# ------------------------------------------------------------------------------------------------ accepted
async def test_good_edits_are_kept_with_what_they_were_and_what_they_become():
    p = SeqProvider(edits(("wall_loops", 4, "more outlines make thin parts stronger"),
                          ("sparse_infill_density", 40, "a denser inside")))
    a = await ask(p)
    assert a.ok and [(c["key"], c["from"], c["to"]) for c in a.changes] == [
        ("wall_loops", 2, "4"), ("sparse_infill_density", 15, "40%")]
    assert a.changes[0]["label"] == "Wall count" and a.changes[0]["why"].startswith("more outlines")
    assert [x.key for x in a.proposals] == ["wall_loops", "sparse_infill_density"] and a.refused_edits == []


async def test_every_change_comes_back_as_a_plain_sentence_in_the_order_the_model_ranked_them():
    a = await ask(SeqProvider(edits(("sparse_infill_density", 40, "a denser inside makes it stronger"),
                                    ("enable_support", True, "the overhang needs holding up"))))
    assert [c["sentence"] for c in a.changes] == [
        "Infill density: 15% to 40%. a denser inside makes it stronger",
        "Supports: set to on. the overhang needs holding up"]
    assert a.info()["undo"]["restores"] == {"sparse_infill_density": 15, "enable_support": None}


async def test_the_model_is_offered_every_setting_the_screen_reaches_not_the_32_in_the_intent_map():
    """MUTATION: build `allowed` from `IM.keys()` again and this fails on the count and on `bridge_acceleration`."""
    p = SeqProvider(edits())
    await ask(p, locks=["wall_loops"])
    allowed = p.sent(0)["context"]["allowed"]
    reachable = set(REACH.reachable_keys(CURRENT))
    assert set(allowed) == reachable - {"wall_loops"}                           # locked: never even offered
    assert len(allowed) > 500 and "bridge_acceleration" in allowed and "bridge_acceleration" not in IM.keys()
    assert allowed["layer_height"] == {"kind": "number", "min": 0.0}            # the SCHEMA's limit, not the map's
    assert p.sent(0)["context"]["settings"]["layer_height"] == 0.2              # what it is now, so "stronger" has a start


async def test_the_intent_maps_ranges_still_reach_the_model_as_the_usual_range_and_nothing_more():
    p = SeqProvider(edits())
    await ask(p)
    (meaning,) = [f for f in p.sent(0)["context"]["risk_findings"] if f["kind"] == "setting_meanings"]
    lh = [s for s in meaning["settings"] if s["key"] == "layer_height"][0]
    assert lh["usual_range"] == {"min": 0.08, "max": 0.4}
    a = await ask(SeqProvider(edits(("layer_height", 0.6, "a much faster rough print"))))
    assert a.ok and a.changes[0]["to"] == "0.6"                                  # outside the usual range: not refused


async def test_a_setting_the_old_list_never_had_can_now_be_changed():
    a = await ask(SeqProvider(edits(("bridge_acceleration", 1500, "gentler on the bridges so they sag less"))))
    assert a.ok and a.changes[0]["key"] == "bridge_acceleration" and a.changes[0]["to"] == "1500"


# ------------------------------------------------------------------------------------------------ refused
async def test_a_setting_that_is_not_in_the_schema_is_refused():
    a = await ask(SeqProvider(edits(("not_a_real_setting", 1, "an invented one"), ("wall_loops", 3, "a bit stronger"))))
    assert [x.key for x in a.proposals] == ["wall_loops"]
    (r,) = a.refused_edits
    assert r["key"] == "not_a_real_setting" and "not a setting" in r["reason"]


@pytest.mark.parametrize("key,val,why", [
    ("sparse_infill_density", 150, "outside the allowed range"),   # the schema says 0 to 100: refused, not pulled down
    ("sparse_infill_density", -5, "outside the allowed range"),
    ("skirt_loops", 99, "outside the allowed range"),
    ("wall_loops", 2.5, "whole number"),
    ("wall_loops", "many", "number"),
    ("layer_height", True, "number"),
])
async def test_out_of_range_and_wrong_type_values_are_refused_and_never_clamped(key, val, why):
    a = await ask(SeqProvider(edits((key, val, "a reason people can read"))))
    assert not a.ok and a.proposals == [] and a.changes == []
    assert a.refused_edits and why in a.refused_edits[0]["reason"]
    assert "Nothing was changed" in a.message


async def test_a_locked_setting_is_never_offered_and_is_refused_if_named_anyway():
    p = SeqProvider(edits(("wall_loops", 4, "a bit stronger now")))
    a = await ask(p, locks=["wall_loops"])
    assert "wall_loops" not in p.sent(0)["context"]["allowed"]
    assert not a.ok and a.refused_edits[0]["reason"].startswith("not a setting that may be changed")
    out = ask_slice.validate([ask_slice.plan_mod.Proposal("wall_loops", 4, "a bit stronger now")], REACH,
                             current=CURRENT, locks={"wall_loops"})
    assert "locked" in out.refused_edits[0]["reason"]


@pytest.mark.parametrize("why", ["", "x", "ok", "   "])
async def test_an_edit_whose_reason_is_blank_or_a_stand_in_is_refused(why):
    a = await ask(SeqProvider(edits(("wall_loops", 4, why))))
    assert not a.ok and a.refused_edits[0]["reason"].startswith("No reason was given")


async def test_a_change_to_the_value_it_already_has_is_refused_as_no_change():
    a = await ask(SeqProvider(edits(("wall_loops", 2, "keep it as it is"), ("layer_height", 0.2, "keep it as it is"))))
    assert not a.ok and all("already" in r["reason"] for r in a.refused_edits) and len(a.refused_edits) == 2


async def test_a_mix_keeps_the_good_edit_and_lists_each_refusal():
    a = await ask(SeqProvider(edits(("wall_loops", 4, "a bit stronger now"), ("sparse_infill_density", 900, "way denser"),
                                    ("bogus", 1, "not a thing"))))
    assert [p.key for p in a.proposals] == ["wall_loops"]
    assert {r["key"] for r in a.refused_edits} == {"sparse_infill_density", "bogus"}


async def test_the_model_declining_says_so_and_changes_nothing():
    a = await ask(SeqProvider(edits(refused="A different printer would be needed for that, not a setting.")),
                  request="make it print in metal")
    assert not a.ok and a.refused.startswith("A different printer") and a.message.endswith("Nothing was changed.")


async def test_a_declining_model_that_also_sent_edits_changes_nothing():
    a = await ask(SeqProvider(edits(("wall_loops", 4, "a bit stronger now"), refused="no")))
    assert not a.ok and a.proposals == []


async def test_an_empty_request_never_reaches_the_model():
    p = SeqProvider(edits(("wall_loops", 4, "a bit stronger now")))
    a = await ask(p, request="  ")
    assert not a.ok and p.calls == []


async def test_with_no_schema_on_the_install_nothing_is_changed_and_the_model_is_not_asked():
    p = SeqProvider(edits(("wall_loops", 4, "a bit stronger now")))
    a = await ask_slice.propose_slice_changes(p, Reach(None, IM), request="stronger", current=CURRENT, locks=set(),
                                              printer=None)
    assert not a.ok and "list of slicer settings is missing" in a.message and p.calls == []


# ------------------------------------------------------------------------------------------------ the routes
ASK = "/v1/ask/slice"


async def post(hub, **kw):
    return await hub.post(ASK, headers=hub.h, json=body(hub, **kw))


@pytest.fixture(autouse=True)
def no_real_claude(monkeypatch):
    async def none(store):
        return False
    monkeypatch.setattr("printerpilot_hub.server.autodetect.ensure_default", none)


def ai(hub, *outs):
    return install(hub.server.app[CTX], SeqProvider(*outs))


async def test_ask_slice_runs_a_baseline_and_a_candidate_and_returns_the_plan_card_of_what_changed(hub):
    p = ai(hub, edits(("wall_loops", 4, "thin arms need more outlines")))
    r = await post(hub, request="make this stronger")
    j = await r.json()
    assert r.status == 202 and j["started"] is True and r.headers["Location"] == f"/v1/slicer/jobs/{j['job']['job_id']}"
    (c,) = j["changes"]
    assert (c["key"], c["from"], c["to"], c["why"]) == ("wall_loops", 2, "4", "thin arms need more outlines")
    done = await wait_job(hub, j["job"]["job_id"])
    assert done["state"] == "done" and done["has_plan"]
    card = (await (await hub.get(f"/v1/slicer/jobs/{done['job_id']}/plan", headers=hub.h)).json())["plan"]
    (ch,) = [c for c in card["changes"] if c["key"] == "wall_loops"]
    assert ch["new"] == "4" and ch["why"] == "thin arms need more outlines"      # the diff the customer sees
    assert set(card["deltas"]) == {"time_s", "grams", "cost", "layers"}
    assert hub.drv.sent == []
    assert len(p.calls) == 1


async def test_a_locked_setting_cannot_be_changed_by_asking(hub):
    ai(hub, edits(("wall_loops", 4, "a bit stronger now")))
    r = await post(hub, request="stronger", locks=["wall_loops"])
    j = await r.json()
    assert r.status == 200 and j["started"] is False and hub.svc.jobs == {}
    assert "Nothing was changed" in j["message"]


async def test_nothing_is_sliced_when_every_proposal_is_refused(hub):
    ai(hub, edits(("layer_height", 9, "x"), ("not_a_setting", 1, "x")))
    r = await post(hub, request="faster")
    j = await r.json()
    assert r.status == 200 and j["started"] is False and j["changes"] == [] and hub.svc.jobs == {}
    assert {x["key"] for x in j["ai"]["refused_edits"]} == {"layer_height", "not_a_setting"}


async def test_the_customers_own_overrides_survive_and_ai_changes_are_listed_separately(hub):
    ai(hub, edits(("wall_loops", 4, "a bit stronger now")))
    j = await (await post(hub, request="stronger", overrides={"outer_wall_speed": 40})).json()
    assert j["job"]["request"]["overrides"] == {"outer_wall_speed": 40, "wall_loops": "4"}
    assert [c["key"] for c in j["changes"]] == ["wall_loops"]               # only the AI's own edit is attributed to it
    await wait_job(hub, j["job"]["job_id"])


async def test_ask_slice_without_an_ai_says_so_and_slices_nothing(hub):
    r = await post(hub, request="stronger")
    j = await r.json()
    assert r.status == 422 and "No AI is set up" in j["reason"] and hub.svc.jobs == {}


async def test_ask_slice_input_errors_use_the_standard_shape(hub):
    ai(hub, edits())
    assert (await hub.post(ASK, headers=hub.h, data="x")).status == 400
    r = await hub.post(ASK, headers=hub.h, json=body(hub))
    assert r.status == 422 and (await r.json())["fix"]
    assert (await hub.post(ASK, headers=hub.h, json=body(hub, request="x", printer="nope"))).status == 404
    p = hub.server.app[CTX].llm.default_provider()
    r = await hub.post(ASK, headers=hub.h, json={**BODY, "request": "x", "model_path": "/nope.stl"})
    assert r.status == 422 and p.calls == []                         # refused before the model was asked anything


async def test_a_setting_no_preset_holds_but_the_schema_files_is_written_into_the_right_preset_and_sliced(hub):
    """The profile does not mention brim_width; the schema says it belongs to the print preset, exactly as the screen
    decides. MUTATION: refuse on `key not in current` alone (the old `has_setting`) and this answers 200, nothing sliced."""
    ai(hub, edits(("brim_width", 5, "so the tall part stays stuck to the bed")))
    r = await post(hub, request="stick better")
    j = await r.json()
    assert r.status == 202 and j["started"] is True and j["changes"][0]["key"] == "brim_width"
    assert j["job"]["request"]["overrides"] == {"brim_width": "5"}
    await wait_job(hub, j["job"]["job_id"])


def test_a_setting_nothing_holds_and_no_preset_file_owns_is_refused_with_the_profile_named():
    """`retraction_length` has no preset scope in the schema, so unless the chosen profile holds it nothing can carry it."""
    out = ask_slice.validate([ask_slice.plan_mod.Proposal("retraction_length", 1, "less stringing on thin parts")],
                             REACH, current=CURRENT, locks=set())
    assert out.proposals == [] and "profile has no retraction length setting" in out.refused_edits[0]["reason"].lower()
