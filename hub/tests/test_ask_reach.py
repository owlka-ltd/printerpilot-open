"""What the assistant can reach (ask/reach.py): the same settings as the All settings screen, from the same schema, with a
short list of safety confirmations and no other limit.

The assistant said it could not change a setting outside "the allowed list" (32 settings) while the screen reached all 637.
These tests pin that the two cannot drift apart and that the confirmations hold at the door that slices, not only where the
assistant proposes."""
import copy

import pytest

from ask_helpers import SeqProvider, edits, install, wire
from printerpilot_hub.ask import capabilities as caps
from printerpilot_hub.ask import slice as ask_slice
from printerpilot_hub.ask.reach import Reach
from printerpilot_hub.llm import AllowedSpec, Context, propose
from printerpilot_hub.llm.evals.fake import ScriptedProvider
from printerpilot_hub.server import CTX
from printerpilot_hub.slicer import intent as intent_mod
from printerpilot_hub.slicer import plan as plan_mod
from printerpilot_hub.slicer import text as text_mod
from printerpilot_hub.slicer.schema import SettingDef, load_schema
from printerpilot_hub.slicer.service import bundled_schema_path
from test_slicer_server import BODY, body, hub, wait_job            # noqa: F401  (hub is a fixture)

IM = intent_mod.load()
SCHEMA = text_mod.apply_labels(load_schema(bundled_schema_path()), {k: IM.entry(k)["label"] for k in IM.keys()})
REACH = Reach(SCHEMA, IM)
EVERY_KEY_HELD = {k: "1" for k in SCHEMA.keys}            # a profile that holds everything: isolates the type rules
COORDINATE = {"coPoint", "coPoints", "coPointsGroups"}


# ----------------------------------------------------------------------------------------- tied to the screen
def screen_set(schema_json: dict) -> set[str]:
    """The settings the APP calls editable, from the JSON it is sent (SettingsCatalog.availability): settable, editable,
    and the presets hold it or the schema names the file it belongs to. Written from the Swift, not from Reach."""
    return {k for k, d in schema_json["keys"].items()
            if d.get("settable") and d.get("editable") and not d.get("readonly")}


async def test_the_assistant_reaches_exactly_what_the_screen_does_less_only_the_coordinate_settings(hub):
    """MUTATION: restore the intent map as the whitelist (`return key in intent.keys()` in `why_not`) and the first
    assertion fails with 32 against 626."""
    served = hub.svc.schema().to_dict()
    screen = screen_set(served)
    mine = set(hub.svc.reach().reachable_keys(EVERY_KEY_HELD))
    coords = {k for k in screen if served["keys"][k]["type"] in COORDINATE}
    assert mine == screen - coords
    # 636 / 626 / 10 on the OrcaSlicer 2.4.2 list; 760 / 750 / 10 on 2.5.1 (the list the hub serves).
    assert len(screen) == 760 and len(mine) == 750 and len(coords) == 10 and len(mine) > 15 * len(IM.keys())


async def test_the_schema_route_and_the_assistant_agree_through_the_wire(hub):
    j = await (await hub.get("/v1/slicer/schema", headers=hub.h)).json()
    mine = set(hub.svc.reach().reachable_keys(EVERY_KEY_HELD))
    assert mine <= screen_set(j) and screen_set(j) - mine == {k for k in j["keys"] if j["keys"][k]["type"] in COORDINATE
                                                              and k in screen_set(j)}


def test_a_new_setting_in_a_new_schema_is_reachable_with_no_edit_here():
    sch = copy.deepcopy(SCHEMA)
    sch.keys["brand_new_setting"] = SettingDef("brand_new_setting", "coFloat", "Brand new", min=0, max=5, scope="process",
                                               owner="init_fff_params", confidence="high")
    r = Reach(sch, IM)
    assert r.why_not("brand_new_setting") is None and r.spec("brand_new_setting") == AllowedSpec("number", 0, 5)
    assert r.check("brand_new_setting", 3).value == "3" and not r.check("brand_new_setting", 9).ok


def test_the_coordinate_settings_are_refused_in_words_and_pointed_at_the_screen():
    msg = REACH.why_not("printable_area")
    assert msg and "set of positions" in msg and "All settings screen" in msg


@pytest.mark.parametrize("key", ["inherits", "datadir", "print_time_sec", "printhost_password", "print_host"])
def test_things_that_are_not_print_settings_and_how_to_reach_a_printer_are_never_reachable(key):
    assert REACH.why_not(key) is not None and REACH.spec(key) is None


def test_a_schema_from_the_old_generator_does_not_expose_the_print_host_password():
    """The live hub's data dir holds an old-generator schema with no `owner` on any key, where `settable` is True for all
    858 and outranks the bundled file. MUTATION: trust `d.settable` alone and `printhost_password` becomes reachable."""
    old = copy.deepcopy(SCHEMA)
    for d in old.keys.values():
        d.owner, d.nocli = None, False
    r = Reach(old, IM)
    assert r.why_not("printhost_password") is not None and r.why_not("print_host") is not None
    assert r.why_not("datadir") is not None and r.why_not("wall_loops") is None
    assert set(r.reachable_keys(EVERY_KEY_HELD)) == set(REACH.reachable_keys(EVERY_KEY_HELD))


def test_the_prompt_never_carries_a_print_host_value():
    p = SeqProvider(edits())
    cur = {"wall_loops": "2", "printhost_password": "hunter2", "print_host": "10.0.0.7", "printhost_apikey": "k"}
    import asyncio
    asyncio.run(ask_slice.propose_slice_changes(p, REACH, request="stronger", current=cur, locks=set(), printer=None))
    sent = p.calls[0][1]
    assert "hunter2" not in sent and "10.0.0.7" not in sent and "printhost" not in sent


# ----------------------------------------------------------------------------------------- values
@pytest.mark.parametrize("key,val,ok,out", [
    ("wall_loops", 4, True, "4"), ("wall_loops", 2.5, False, None), ("wall_loops", 5000, False, None),
    ("sparse_infill_density", "40%", True, "40%"), ("sparse_infill_density", 40, True, "40%"),
    ("sparse_infill_density", 101, False, None),
    ("enable_support", True, True, "1"), ("enable_support", "off", True, "0"), ("enable_support", "maybe", False, None),
    ("sparse_infill_pattern", "gyroid", True, "gyroid"), ("sparse_infill_pattern", "zig", False, None),
    ("bridge_acceleration", "50%", True, "50%"), ("bridge_acceleration", 1500, True, "1500"),
    ("bridge_acceleration", "abc%", False, None), ("layer_height", "50%", False, None),
    ("brim_width", 101, False, None), ("fan_max_speed", 100, True, "100"), ("fan_max_speed", 101, False, None),
])
def test_values_are_checked_against_the_schemas_own_type_and_limits(key, val, ok, out):
    v = REACH.check(key, val)
    assert v.ok is ok and (v.value == out if ok else v.reason)


def test_a_value_out_of_range_is_pulled_in_only_when_the_caller_asks_for_clamping():
    assert not REACH.check("sparse_infill_density", 150).ok
    assert REACH.check("sparse_infill_density", 150, clamp=True).value == "100%"


def test_text_is_text_with_a_cap_and_no_control_characters():
    assert REACH.check("machine_start_gcode", "G28\nM104 S0").ok
    assert not REACH.check("machine_start_gcode", 5).ok
    assert not REACH.check("machine_start_gcode", "G28\x00").ok
    assert not REACH.check("machine_start_gcode", "G" * 6001).ok


async def test_the_seam_takes_text_only_for_a_setting_marked_text_and_percent_only_where_offered():
    ctx = Context(allowed={"script": AllowedSpec("text", maximum=10), "long": AllowedSpec("text", maximum=10),
                           "n": AllowedSpec("number", 0, 10), "p": AllowedSpec("number_or_percent", 0, 500),
                           "q": AllowedSpec("number_or_percent", 0, 500)})
    out = {"edits": [{"key": "script", "value": "G28", "why": "a"}, {"key": "long", "value": "G" * 11, "why": "a"},
                     {"key": "n", "value": "G28", "why": "a"}, {"key": "p", "value": "50%", "why": "a"},
                     {"key": "q", "value": "fifty", "why": "a"}], "rationale": "r", "confidence": 1, "refused": None}
    r = await propose(ctx, "go", provider=ScriptedProvider(json_out=out))
    assert [(e.key, e.value) for e in r.edits] == [("script", "G28"), ("p", "50%")]
    assert {d.reason for d in r.dropped} >= {"longer than the 10 characters allowed", "expected a number",
                                            "expected a number or a percentage like 150%"}


# ----------------------------------------------------------------------------------------- the confirmations
EXPECTED_GATED = {
    "before_layer_change_gcode", "change_extrusion_role_gcode", "change_filament_gcode",
    "filament_change_extrusion_role_gcode", "filament_end_gcode", "filament_start_gcode", "file_start_gcode",
    "layer_change_gcode", "machine_end_gcode", "machine_pause_gcode", "machine_start_gcode", "printing_by_object_gcode",
    "process_change_extrusion_role_gcode", "template_custom_gcode", "time_lapse_gcode", "wrapping_detection_gcode",
    "post_process"}
HOT = {"nozzle_temperature": ["210"], "nozzle_temperature_range_high": ["230"]}
BEEP1 = "G28\nM300 S440 P200\n"
BEEP2 = "G28\nM300 S880 P900\n"


def test_a_nozzle_temperature_is_not_gated_at_any_value():
    """CUT: a burnt filament is undone by changing the filament, so it fails the card bar (irreversible AND plausibly a
    mistake). MUTATION: put a branch back that gates a nozzle above the filament's range and this fails."""
    for key in ("nozzle_temperature", "nozzle_temperature_initial_layer"):
        for v in ("200", "235", "999"):
            assert REACH.gate(key, v, HOT) is None, (key, v)


def test_there_is_no_gate_on_the_things_that_were_checked_and_are_stopped_elsewhere():
    """Each of these was considered (see GATES in reach.py) and is stopped by limits.py or the firmware, or only spoils a
    print. If one is added to the gate list this test names it, so the reason is written down with it."""
    cur = {**HOT, "nozzle_temperature_range_high": ["230"]}
    for key, val in [("hot_plate_temp", "110"), ("chamber_temperature", "80"), ("outer_wall_speed", "500"),
                     ("default_acceleration", "20000"), ("machine_max_speed_x", "1000"), ("printable_height", "1000"),
                     ("nozzle_diameter", "2"), ("nozzle_temperature", "999"), ("z_offset", "-5"), ("filament_max_volumetric_speed", "80")]:
        assert REACH.gate(key, val, cur) is None, key


def test_every_script_setting_and_the_program_setting_is_gated_and_nothing_else_that_is_text():
    """The gate is derived from the schema (a text setting with `gcode` in its key), so this lists what the rule found.
    A schema bump that adds or removes a script setting changes the list and names it."""
    gated = {k for k, d in SCHEMA.keys.items() if REACH.why_not(k) is None and REACH.gate(k, "x", {}) is not None}
    assert gated == EXPECTED_GATED and len(gated) == 17
    for k in ("notes", "printer_notes", "filament_notes", "filename_format", "thumbnails", "filament_type"):
        assert REACH.why_not(k) is None and REACH.gate(k, "x", {}) is None, k
    assert REACH.gate("post_process", "x", {}).kind == "host_commands"
    assert REACH.gate("machine_start_gcode", "x", {}).kind == "printer_commands"


def test_a_held_change_is_listed_with_its_lines_and_is_not_applied_until_confirmed():
    cand = [plan_mod.Proposal("machine_start_gcode", "G28\nM190 S60\nM300 S440 P200\n", "beep when the bed is warm"),
            plan_mod.Proposal("wall_loops", 3, "a bit stronger now")]
    cur = {"machine_start_gcode": "G28\nM190 S60\n", "wall_loops": "2"}
    out = ask_slice.validate(cand, REACH, current=cur, locks=set(), im=IM)
    assert [p.key for p in out.proposals] == ["wall_loops"]                       # the ordinary one goes ahead
    (h,) = out.held
    assert h["key"] == "machine_start_gcode" and h["gate"]["kind"] == "printer_commands"
    assert h["diff"] == {"added": ["M300 S440 P200"], "removed": []}
    assert h["edit"] == {"key": "machine_start_gcode", "value": "G28\nM190 S60\nM300 S440 P200\n",
                         "why": "beep when the bed is warm"}
    assert h["sentence"].startswith("G-code at the start of the print") or "line(s) added" in h["sentence"]
    done = ask_slice.validate(cand, REACH, current=cur, locks=set(), im=IM, confirmed={("machine_start_gcode", "G28\nM190 S60\nM300 S440 P200\n")})
    assert [p.key for p in done.proposals] == ["machine_start_gcode", "wall_loops"] and done.held == []


def test_a_script_too_long_to_show_in_full_is_not_offered_to_be_replaced():
    import asyncio
    p = SeqProvider(edits())
    cur = {"wall_loops": "2", "machine_start_gcode": "G1 X1\n" * 2000, "machine_end_gcode": "M84\n"}
    asyncio.run(ask_slice.propose_slice_changes(p, REACH, request="x y", current=cur, locks=set(), printer=None))
    allowed = p.sent(0)["context"]["allowed"]
    assert "machine_start_gcode" not in allowed and "machine_end_gcode" in allowed


async def test_the_assistant_route_holds_a_script_and_says_it_is_a_safety_check(hub):
    ai = install(hub.server.app[CTX], SeqProvider(edits(("machine_start_gcode", BEEP1, "beep once when the print begins"),
                                                        ("wall_loops", 4, "thin arms need more outlines"))))
    r = await hub.post("/v1/ask/slice", headers=hub.h, json=body(hub, request="beep at the start and stronger"))
    j = await r.json()
    assert r.status == 202 and [c["key"] for c in j["changes"]] == ["wall_loops"]
    (h,) = j["ai"]["needs_confirmation"]
    assert h["key"] == "machine_start_gcode" and h["gate"]["kind"] == "printer_commands"
    assert "not a limit" in h["gate"]["reason"] and h["diff"]["added"] == ["G28", "M300 S440 P200"]
    assert h["confirm"] == {"key": "machine_start_gcode", "value": BEEP1}
    assert "1 more needs your yes first" in j["message"]
    assert "machine_start_gcode" not in j["job"]["request"]["overrides"]            # held means NOT in the slice
    wire("slice-ask-held", j)          # the phone decodes this exact answer (SlicerWireTests.testAskAnswer...)
    await wait_job(hub, j["job"]["job_id"])


async def test_with_the_yes_the_same_change_goes_through(hub):
    install(hub.server.app[CTX], SeqProvider(edits(("machine_start_gcode", BEEP1, "beep once when the print begins"))))
    r = await hub.post("/v1/ask/slice", headers=hub.h,
                       json=body(hub, request="beep", confirmed=[{"key": "machine_start_gcode", "value": BEEP1}]))
    j = await r.json()
    assert r.status == 202 and j["job"]["request"]["overrides"]["machine_start_gcode"] == BEEP1
    await wait_job(hub, j["job"]["job_id"])


async def test_only_held_changes_means_nothing_is_sliced_and_the_answer_says_why(hub):
    install(hub.server.app[CTX], SeqProvider(edits(("machine_start_gcode", BEEP1, "beep once when the print begins"))))
    r = await hub.post("/v1/ask/slice", headers=hub.h, json=body(hub, request="beep"))
    j = await r.json()
    assert r.status == 200 and j["started"] is False and hub.svc.jobs == {}
    assert "needs your yes first, so nothing has been changed yet" in j["message"]
    assert j["ai"]["needs_confirmation"][0]["edit"]["value"] == BEEP1


async def test_the_slicing_door_itself_refuses_an_unconfirmed_gated_change_whoever_calls_it(hub):
    """MUTATION: remove the `needs` block in SlicerService.submit and this answers 202 with the script in the slice."""
    b = body(hub, proposals=[{"key": "machine_start_gcode", "value": BEEP1, "why": "beep once when the print begins"}])
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=b)
    j = await r.json()
    assert r.status == 422 and hub.svc.jobs == {}
    assert j["needs_confirmation"][0]["key"] == "machine_start_gcode" and j["needs_confirmation"][0]["gate"]["kind"] == "printer_commands"
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**b, "confirmed": [{"key": "machine_start_gcode", "value": BEEP1}]})
    assert r.status == 202
    await wait_job(hub, (await r.json())["job_id"])


async def test_the_slicing_door_takes_any_reachable_setting_as_a_proposal(hub):
    b = body(hub, proposals=[{"key": "bridge_acceleration", "value": 1500, "why": "gentler on the bridges"}])
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json=b)
    assert r.status == 202
    await wait_job(hub, (await r.json())["job_id"])
    r = await hub.post("/v1/slicer/slice", headers=hub.h,
                       json=body(hub, proposals=[{"key": "printhost_password", "value": "x", "why": "to be tidy"}]))
    assert r.status == 422 and (await r.json())["rejected"][0]["kind"] == "not_allowed"


async def test_a_hot_nozzle_asked_for_goes_straight_into_the_slice_and_is_listed_in_words(hub):
    install(hub.server.app[CTX], SeqProvider(edits(("nozzle_temperature", 245, "the layers bond better when hotter"))))
    r = await hub.post("/v1/ask/slice", headers=hub.h,
                       json=body(hub, request="hotter", overrides={"nozzle_temperature_range_high": 230}))
    j = await r.json()
    assert r.status == 202 and j["ai"]["needs_confirmation"] == []
    assert j["changes"][0]["sentence"].startswith("Nozzle temperature") or "245" in j["changes"][0]["sentence"]
    await wait_job(hub, j["job"]["job_id"])


# ----------------------------------------------------------------------------------------- choosing a different preset
PRESETS = {"filament": {"current": "Sov PLA", "choices": ["Sov PLA", "Sov PETG", "Sov ABS"]},
           "process": {"current": "0.20 Std @SV08", "choices": ["0.20 Std @SV08", "0.12 Fine @SV08"]}}


async def test_the_model_can_choose_a_different_filament_from_the_listed_ones_and_it_is_shown_as_a_change():
    p = SeqProvider(edits(("preset:filament", "Sov PETG", "PETG is tougher and takes a knock better")))
    a = await ask_slice.propose_slice_changes(p, REACH, request="make it tougher", current=CUR, locks=set(),
                                              printer=None, presets=PRESETS, im=IM)
    assert a.ok and a.preset_choices == {"filament": "Sov PETG"} and a.proposals == []
    (c,) = a.changes
    assert (c["key"], c["from"], c["to"], c["kind"]) == ("preset:filament", "Sov PLA", "Sov PETG", "preset")
    assert c["sentence"] == "Filament: Sov PLA to Sov PETG. PETG is tougher and takes a knock better"
    offered = p.sent(0)["context"]["allowed"]["preset:filament"]
    assert offered == {"kind": "choice", "choices": ["Sov PLA", "Sov PETG", "Sov ABS"]}


async def test_a_preset_not_listed_for_the_printer_is_refused_and_so_is_a_locked_or_unchanged_one():
    for name, locks, want in [("Bambu PLA", set(), "not a filament that is listed"),
                              ("Sov PLA", set(), "already Sov PLA"),
                              ("Sov PETG", {"preset:filament"}, "locked")]:
        out = ask_slice.validate([plan_mod.Proposal("preset:filament", name, "a reason people can read")], REACH,
                                 current=CUR, locks=locks, presets=PRESETS)
        assert out.preset_choices == {} and want in out.refused_edits[0]["reason"], name


CUR = {"wall_loops": "2", "layer_height": "0.2"}


async def test_the_route_slices_with_the_chosen_filament(hub):
    from printerpilot_hub.slicer.profiles import ProfileStore
    root = hub.tmp / "profiles"
    import json
    idx = json.loads((root / "Sovol.json").read_text())
    idx["filament_list"].append({"name": "Sov PETG", "sub_path": "filament/Sov PETG.json"})
    (root / "Sovol.json").write_text(json.dumps(idx))
    (root / "Sovol" / "filament" / "Sov PETG.json").write_text(json.dumps({
        "type": "filament", "name": "Sov PETG", "from": "system", "instantiation": "true", "inherits": "Generic PLA",
        "compatible_printers": ["Sovol SV08 MAX 0.4 nozzle"], "filament_type": ["PETG"]}))
    hub.server.app[CTX].manager.entries["sv08-max"].update({"brand": "Sovol", "model": "SV08 MAX"})
    hub.svc._profiles = ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})
    ai = install(hub.server.app[CTX], SeqProvider(edits(("preset:filament", "Sov PETG", "PETG is tougher and takes a knock"))))
    r = await hub.post("/v1/ask/slice", headers=hub.h, json=body(hub, request="tougher"))
    j = await r.json()
    assert r.status == 202, j
    assert j["job"]["request"]["filament"] in ("Sov PETG", ["Sov PETG"]) and j["ai"]["presets"] == {"filament": "Sov PETG"}
    assert j["changes"][0]["kind"] == "preset"
    assert "Sov PETG" in ai.sent(0)["context"]["allowed"]["preset:filament"]["choices"]
    await wait_job(hub, j["job"]["job_id"])


# ----------------------------------------------------------------------------------------- seeing it and undoing it
def test_the_plan_card_lists_what_was_asked_for_first_in_the_order_it_was_ranked_then_what_else_moved():
    """MUTATION: remove the sort in build_plan_card and the order is alphabetical (bridge_flow first)."""
    from printerpilot_hub.slicer.runner import SliceResult
    import test_slicer_plan as T

    def res(settings):
        return SliceResult(ok=True, gcode_path="x", resolved_settings=settings, predicted_time_s=1, filament_g=1.0,
                           layer_count=1)
    base = res({"bridge_flow": "1", "wall_loops": "2", "sparse_infill_density": "15%", "top_shell_layers": "3"})
    cand = res({"bridge_flow": "0.9", "wall_loops": "4", "sparse_infill_density": "40%", "top_shell_layers": "5"})
    props = [plan_mod.Proposal("wall_loops", 4, "more outlines"), plan_mod.Proposal("sparse_infill_density", 40, "denser")]
    card = plan_mod.build_plan_card(base, cand, props)
    assert [c["key"] for c in card["changes"]] == ["wall_loops", "sparse_infill_density", "bridge_flow", "top_shell_layers"]
    assert [c["unexplained"] for c in card["changes"]] == [False, False, True, True]


def test_undo_says_what_every_changed_setting_was_so_each_can_be_put_back():
    a = ask_slice.validate([plan_mod.Proposal("wall_loops", 4, "thin arms need more"),
                            plan_mod.Proposal("sparse_infill_density", 40, "denser inside")], REACH,
                           current={"wall_loops": "2", "sparse_infill_density": "15%"}, locks=set(), im=IM)
    info = a.info()
    assert info["undo"]["restores"] == {"wall_loops": 2, "sparse_infill_density": 15}
    assert "Nothing is saved" in info["undo"]["how"]
    assert [e["key"] for e in info["edits"]] == ["wall_loops", "sparse_infill_density"]       # replay with one removed = undo one


# ----------------------------------------------------------------------------------------- what it says about itself
def test_the_capability_wording_no_longer_claims_the_old_limits_and_names_the_real_ones():
    s = caps.describe(ai_ready=True)["slice"]
    said = " ".join([s["can"], *s["cannot"]])
    assert "allowed list" not in said and "Change printer or filament choices" not in said
    assert "All settings screen" in s["can"] and "printer profile" in s["can"] and "filament" in s["can"]
    assert any("safety checks" in c and "script of commands" in c and "program to run on your computer" in c
               and "hotter" not in c for c in s["cannot"])          # the nozzle gate was cut, so it is not claimed
    assert any("set of positions" in c for c in s["cannot"])


def test_the_wording_does_not_hard_code_a_count_that_the_schema_can_change():
    s = caps.describe(ai_ready=True)["slice"]
    assert not any(ch.isdigit() for ch in s["can"])


async def test_the_adapt_flows_replay_holds_a_gated_edit_instead_of_applying_it():
    """run_ask is also the adapt flow's door; there is no way to say yes there, so a gated edit is listed and not applied."""
    out = await ask_slice.run_ask(None, REACH, request=None, locks=set(), printer=None, im=IM,
                                  current={"machine_start_gcode": "G28\n", "wall_loops": "2"},
                                  prior=[{"key": "machine_start_gcode", "value": BEEP1, "why": "beep once when it begins"},
                                         {"key": "wall_loops", "value": 4, "why": "thin arms need more"}])
    assert [p.key for p in out.proposals] == ["wall_loops"]
    assert [h["key"] for h in out.info()["needs_confirmation"]] == ["machine_start_gcode"]
    assert "left out here. Ask for it on the Ask screen" in out.message          # a dead end must say so


async def test_a_yes_to_one_script_does_not_cover_another_when_the_ask_is_run_again(hub):
    """THE LOOPHOLE (reviewer, round 1): `confirmed` named a key, so a yes to one value cleared any value the model
    proposed next. MUTATION: compare on the key alone in `Reach.is_confirmed` and this answers 202 with the second script."""
    install(hub.server.app[CTX], SeqProvider(edits(("machine_start_gcode", BEEP2, "a louder beep at the start"))))
    r = await hub.post("/v1/ask/slice", headers=hub.h,
                       json=body(hub, request="louder", confirmed=[{"key": "machine_start_gcode", "value": BEEP1}]))
    j = await r.json()
    assert r.status == 200 and j["started"] is False and hub.svc.jobs == {}
    (h,) = j["ai"]["needs_confirmation"]
    assert h["confirm"] == {"key": "machine_start_gcode", "value": BEEP2}


async def test_the_slicing_door_does_not_take_a_yes_to_a_different_value_or_to_a_bare_key(hub):
    b = body(hub, proposals=[{"key": "machine_start_gcode", "value": BEEP2, "why": "a louder beep at the start"}])
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**b, "confirmed": [{"key": "machine_start_gcode", "value": BEEP1}]})
    assert r.status == 422 and (await r.json())["needs_confirmation"][0]["to"] == BEEP2
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**b, "confirmed": ["machine_start_gcode"]})
    j = await r.json()
    assert r.status == 422 and "{key, value}" in j["reason"] and hub.svc.jobs == {}
    r = await hub.post("/v1/slicer/slice", headers=hub.h, json={**b, "confirmed": [{"key": "machine_start_gcode", "value": BEEP2}]})
    assert r.status == 202
    await wait_job(hub, (await r.json())["job_id"])


def test_a_yes_binds_to_the_normalised_value():
    c = REACH.normalise_confirmations([{"key": "machine_start_gcode", "value": BEEP1.replace("\n", "\r\n")}])
    assert REACH.is_confirmed(c, "machine_start_gcode", BEEP1) and not REACH.is_confirmed(c, "machine_start_gcode", BEEP2)
    assert not REACH.is_confirmed(c, "machine_end_gcode", BEEP1) and not REACH.is_confirmed(None, "x", 1)
