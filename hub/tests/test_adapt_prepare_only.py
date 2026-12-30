"""Prepare without slicing, then slice on request. Through the real routes against the fake Orca; no OrcaSlicer, no printer."""
from pathlib import Path

from adapt_helpers import four_colour_cfg, make_3mf
from test_adapt_server import hub, post, settle   # noqa: F401  (the fixture is the point)


async def prepare(hub, name="p1.3mf", printer="u1"):
    f = make_3mf(hub.tmp / name, four_colour_cfg())
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": printer, "slice": False})
    assert r.status == 202
    return await settle(hub, (await r.json())["job_id"])


async def test_preparing_runs_no_slice_and_invents_no_numbers(hub):
    done = await prepare(hub)
    res = done["result"]
    assert done["state"] == "done" and res["ok"] and res["status"] == "prepared"
    assert hub.ctx.slicer.jobs == {}, "the slicer must not have been asked for anything"
    assert res["numbers"] is None and res["gcode_path"] is None and res["slice_job_id"] is None
    assert Path(res["adapted_path"]).is_file(), "the converted project is written so it can be looked at"
    assert res["changes"], "what was changed is still explained"
    assert "slice" not in [s["step"] for s in done["steps"]]


async def test_a_prepared_result_carries_the_setup_the_app_seeds_the_settings_with(hub):
    res = (await prepare(hub))["result"]
    s = res["slice_setup"]
    assert s["machine"] and s["process"] and len(s["filament"]) == 4
    assert isinstance(s["overrides"], list) and all(set(o) == {"key", "value"} for o in s["overrides"])


async def test_the_default_still_slices_so_older_clients_keep_their_numbers(hub):
    f = make_3mf(hub.tmp / "p2.3mf", four_colour_cfg())
    j = await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})).json()
    done = await settle(hub, j["job_id"])
    assert done["result"]["status"] == "ready" and done["result"]["numbers"]["time_s"] == 3723


async def test_slice_must_be_a_boolean(hub):
    f = make_3mf(hub.tmp / "p3.3mf", four_colour_cfg())
    assert (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "slice": "no"})).status == 422


async def test_a_prepared_file_cannot_reach_the_queue_without_being_sliced(hub):
    done = await prepare(hub)
    r = await post(hub, "/v1/queue", {"adapt_job": done["job_id"]})
    assert r.status == 404, "a prepared job has no G-code, so it is not a queueable file"
    cands = await (await hub.get("/v1/queue/candidates", headers=hub.h)).json()
    assert done["job_id"] not in [c["adapt_job"] for c in cands]


async def test_slicing_a_prepared_file_uses_exactly_what_was_prepared_and_then_queues(hub):
    done = await prepare(hub)
    setup = done["result"]["slice_setup"]
    r = await post(hub, f"/v1/adapt/jobs/{done['job_id']}/slice", {})
    assert r.status == 202
    sliced = await settle(hub, (await r.json())["job_id"])
    res = sliced["result"]
    assert sliced["job_id"] != done["job_id"] and res["status"] == "ready" and res["numbers"]["time_s"] == 3723
    assert len(hub.ctx.slicer.jobs) == 1
    summary = next(iter(hub.ctx.slicer.jobs.values())).summary
    assert summary["machine"] == setup["machine"] and summary["process"] == setup["process"]
    assert summary["filament"] == setup["filament"]
    assert res["warnings"].count(res["warnings"][0]) == 1 if res["warnings"] else True
    q = await post(hub, "/v1/queue", {"adapt_job": sliced["job_id"]})
    assert q.status == 201, await q.text()


async def test_slicing_something_that_was_not_prepared_is_a_404(hub):
    assert (await post(hub, "/v1/adapt/jobs/nope/slice", {})).status == 404
    f = make_3mf(hub.tmp / "p4.3mf", four_colour_cfg())
    j = await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})).json()
    ready = await settle(hub, j["job_id"])
    assert (await post(hub, f"/v1/adapt/jobs/{ready['job_id']}/slice", {})).status == 404


# ------------------------------------------------------------------------------------------ the colour question
from adapt_helpers import a1_settings, loaded_u1   # noqa: E402


async def inspect_by(hub, f):
    return {p["id"]: p for p in (await (await post(hub, "/v1/adapt/inspect", {"path": str(f)})).json())["printers"]}


async def test_a_multicolour_file_on_a_multicolour_printer_gets_the_colour_question_with_a_reason_per_colour(hub):
    by = await inspect_by(hub, make_3mf(hub.tmp / "c1.3mf", four_colour_cfg()))
    cm = by["u1"]["colour_mapping"]
    assert len(cm["sources"]) == 4 and len(cm["targets"]) == 4
    assert cm["suggested"] == {"1": 0, "2": 1, "3": 2, "4": 3}
    assert set(cm["reasons"]) == {"1", "2", "3", "4"} and all(cm["reasons"].values())
    assert "exactly" in cm["reasons"]["1"]


async def test_there_is_no_colour_question_when_there_is_no_decision_to_make(hub):
    # one colour in the file
    one = make_3mf(hub.tmp / "c2.3mf", a1_settings(filament_type=["PLA"], filament_colour=["#FF0000"],
                                                   filament_settings_id=["Bambu PLA 0"]))
    assert (await inspect_by(hub, one))["u1"].get("colour_mapping") is None
    # a one-extruder printer (it has its own merge / one colour question) and a printer that is offline
    by = await inspect_by(hub, make_3mf(hub.tmp / "c3.3mf", four_colour_cfg()))
    assert by["max"].get("colour_mapping") is None
    hub.drv["u1"].state = "offline"
    assert (await inspect_by(hub, make_3mf(hub.tmp / "c4.3mf", four_colour_cfg())))["u1"].get("colour_mapping") is None


# ------------------------------------------------------------------------------------------ what is known per tool
def white_unknown(hub, pid="u1"):
    """What an untagged spool looks like to the hub: opaque white, no identity."""
    for m in hub.drv[pid].materials:
        m["colour_hex"], m["spool_id"] = "#FFFFFF", None


async def test_when_the_printer_cannot_say_whats_loaded_the_suggestion_is_the_file_order_and_says_so(hub):
    white_unknown(hub)
    cm = (await inspect_by(hub, make_3mf(hub.tmp / "k1.3mf", four_colour_cfg())))["u1"]["colour_mapping"]
    assert cm["basis"] == "file_order" and "can't tell what is loaded" in cm["basis_sentence"]
    assert {t["source"] for t in cm["targets"]} == {"unknown"} and all(t["colour"] is None for t in cm["targets"])
    assert cm["suggested"] == {"1": 0, "2": 1, "3": 2, "4": 3}
    assert all("don't know what is in it" in r for r in cm["reasons"].values()), "never presented as a match"


async def test_a_tagged_spool_is_known_and_a_white_untagged_one_is_not_read_as_white_pla(hub):
    white_unknown(hub)
    hub.drv["u1"].materials[1].update(spool_id="0185B002", colour_hex="#FFFFFF")      # a real tag that says white
    cm = (await inspect_by(hub, make_3mf(hub.tmp / "k2.3mf", four_colour_cfg())))["u1"]["colour_mapping"]
    src = {t["slot"]: t["source"] for t in cm["targets"]}
    assert src == {0: "unknown", 1: "tag", 2: "unknown", 3: "unknown"}


async def test_colours_set_on_the_printer_count_as_known_and_everything_known_is_matched(hub):
    cm = (await inspect_by(hub, make_3mf(hub.tmp / "k3.3mf", four_colour_cfg())))["u1"]["colour_mapping"]
    assert cm["basis"] == "matched" and {t["source"] for t in cm["targets"]} == {"printer"}


async def test_a_map_made_by_hand_is_remembered_for_unknown_tools_only_and_labelled_as_what_he_said(hub):
    white_unknown(hub)
    hub.drv["u1"].materials[3].update(colour_hex="#123456")                          # set on the printer: it outranks him
    f = make_3mf(hub.tmp / "k4.3mf", four_colour_cfg())
    swap = {"1": 1, "2": 0, "3": 2, "4": 3}
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "slice": False, "colour_map": swap,
                                            "colour_map_told": True})
    assert (await settle(hub, (await r.json())["job_id"]))["result"]["status"] == "prepared"
    cm = (await inspect_by(hub, f))["u1"]["colour_mapping"]
    by = {t["slot"]: t for t in cm["targets"]}
    assert (by[1]["source"], by[1]["colour"]) == ("you_said", "#FF0000") and by[0]["colour"] == "#00FF00"
    assert by[1]["told_at"] and by[3]["source"] == "printer" and by[3]["colour"] == "#123456"
    from printerpilot_hub.adapt.slot_memory import SlotMemory
    assert 3 not in SlotMemory().slots("u1"), "a colour the printer reported is never overwritten by what he said"


async def test_a_map_he_merely_accepted_is_not_remembered_as_if_he_had_told_us(hub):
    white_unknown(hub)
    f = make_3mf(hub.tmp / "k5.3mf", four_colour_cfg())
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "slice": False,
                                            "colour_map": {"1": 0, "2": 1, "3": 2, "4": 3}})
    await settle(hub, (await r.json())["job_id"])
    cm = (await inspect_by(hub, f))["u1"]["colour_mapping"]
    assert {t["source"] for t in cm["targets"]} == {"unknown"}


# The Mac's model page Cancel: the adapt job names the SLICER job it is waiting on, so Cancel can stop the real slicer
# through POST /v1/slicer/jobs/{id}/cancel. MUTATION: drop the `slicer_job` note in adapt/engine.py -> red.
async def test_slicing_a_prepared_file_names_the_slicer_job_so_cancel_can_reach_it(hub):
    done = await prepare(hub, name="named.3mf")
    r = await post(hub, f"/v1/adapt/jobs/{done['job_id']}/slice", {})
    sliced = await settle(hub, (await r.json())["job_id"])
    named = [s["detail"] for s in sliced["steps"] if s["step"] == "slicer_job"]
    assert named and named[-1] in hub.ctx.slicer.jobs, sliced["steps"]
    c = await post(hub, f"/v1/slicer/jobs/{named[-1]}/cancel", {})
    assert c.status == 409, "a finished slice is not something to stop, and the route knows the job"
