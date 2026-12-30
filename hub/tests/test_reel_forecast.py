"""When will each reel run out? (wave 3 feature d: reel_forecast.py, FilamentService forecasts, Manager `runs_out`).

Numbers are worked by hand, not by calling the code under test. PETG is 3.0547 g/m (1.75 mm, 1.27 g/cm3), so 100 m is
305.47 g. Each test names the MUTATION that must make it fail.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from printerpilot_hub import filament as fil
from printerpilot_hub import reel_forecast as rf
from printerpilot_hub.drivers.base import Unsupported
from printerpilot_hub.manager import Manager

from filament_helpers import BEFORE, HistDriver, Rig

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc).timestamp()
DAY = 86400.0


def iso_ago(days: float) -> str:
    return datetime.fromtimestamp(NOW - days * DAY, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def live(materials, *, progress=0.2, remaining_s=8000, tools=(1, 2), file="two.gcode", tray_mapping=None,
         state="printing"):
    return {"id": "u1", "state": state, "online": True, "alerts": [], "materials": materials,
            "job": {"file": file, "started_at": iso_ago(0.05), "progress": progress, "remaining_s": remaining_s,
                    "tools_used": list(tools), "tray_mapping": tray_mapping}}


def u1_rig(tmp_path, w1=500.0, w2=100.0):
    """A U1 with a weighed reel in head 1 (w1 g) and head 2 (w2 g); the file needs 100 m from each."""
    rig = Rig(tmp_path)
    rig.svc._now = lambda: NOW
    rig.materials = [rig.mat(1, "PETG"), rig.mat(2, "PETG", "#FF0000")]
    for slot, w in ((1, w1), (2, w2)):
        rig.svc.create_reel({"material": "PETG", "printer_id": "u1", "slot": slot, "remaining_g": w},
                            rig.materials[slot - 1])
    rig.drv.estimates["two.gcode"] = {"total_mm": 200000.0, "weight_g": None, "per_filament_mm": [100000.0, 100000.0]}
    return rig


# ---------------------------------------------------------------------------------------------- this print
async def test_a_u1_two_tool_job_where_only_head_2_runs_short(tmp_path):
    """Head 1: 500 g, the file needs 305.47 g from it: fine. Head 2: 100 g weighed, 305.47 g needed. At 20% progress the
    print has used 61.09 g of it, so 38.91 g is left and it runs out at 0.2 + 38.91/305.47 = 0.327; the time is
    8000 s * (0.327 - 0.2) / 0.8 = 1270 s on. MUTATION: charge the whole plan instead of the rest of it (drop the
    `* (1 - progress)` in judge_this_print) and head 1 is no longer 'fine' or the percentage moves."""
    rig = u1_rig(tmp_path)
    view = await rig.svc.printer_view("u1", live(rig.materials))
    h1, h2 = (s["forecast"]["this_print"] for s in view["slots"])
    assert h1["verdict"] == "fine" and h1["at"] is None and h1["at_progress"] is None
    assert h2["verdict"] == "will_run_out"
    assert h2["at_progress"] == pytest.approx(0.327, abs=0.001)
    assert h2["grams_short"] == pytest.approx(305.47 * 0.8 - 38.91, abs=0.2)
    at = datetime.fromisoformat(h2["at"].replace("Z", "+00:00")).timestamp()
    assert at - NOW == pytest.approx(1270, abs=15)
    assert "slicer" in h2["basis"] and "counted" in h2["basis"]


async def test_runs_out_rides_on_the_printer_payload_only_for_the_reel_that_runs_out(tmp_path):
    """The whole path a status request takes: first reading starts the plan fetch and says nothing (it never waits for a
    printer); the next reading carries `runs_out` on head 2 only. MUTATION: delete the `reel_runs_out` block in
    `Manager.printer`, or make `runs_out_for` await the fetch."""
    rig = u1_rig(tmp_path)

    class Fake:
        async def status(self_):
            return live(rig.materials)
    m = Manager(None)
    m.entries, m.drivers, m.connected = {"u1": {"host": "h"}}, {"u1": Fake()}, {"u1"}
    m.reel_runs_out = rig.svc.runs_out_for
    p = await m.printer("u1")
    assert [x["runs_out"] for x in p["materials"]] == [None, None]          # nothing yet, and it did not wait
    await rig.drain()
    p = await m.printer("u1")
    assert p["materials"][0]["runs_out"] is None
    ro = p["materials"][1]["runs_out"]
    assert ro["verdict"] == "will_run_out" and ro["during_this_print"] is True and ro["at"]
    assert ro["at_progress"] == pytest.approx(0.327, abs=0.001)


async def test_a_printer_that_is_not_printing_has_no_this_print_forecast(tmp_path):
    """MUTATION: drop the ACTIVE_STATES check in `_this_print`."""
    rig = u1_rig(tmp_path)
    done = {**live(rig.materials), "state": "complete"}          # a finished print still reports its job
    view = await rig.svc.printer_view("u1", done)
    assert [s["forecast"]["this_print"] for s in view["slots"]] == [None, None]
    assert rig.svc.runs_out_for("u1", done) == {}


class BambuDriver(HistDriver):
    """A Bambu: no filament estimate; the project the hub sliced knows the grams of each filament."""

    def _project_for(self, name):
        return {"filaments": [{"id": 1, "used_g": 300.0}]} if name == "plate.3mf" else None


async def test_a_bambu_rfid_reel_uses_the_printers_percentage_and_tray_weight(tmp_path):
    """An RFID reel that started at 1000 g (the tag's own weight) and reads 10%: 100 g left, margin 5% of 1000 = 50 g.
    The plan is 300 g; at 40% the rest needs 180 g. 178.2 > 150 so it WILL run out, at 0.4 + 100/300 = 0.733.
    At 15% (150 g, up to 200) the margins overlap: tight. MUTATION: use `reel_numbers` grams (a stale stored
    percentage) instead of the live `remaining_pct`, or drop `remaining_known`."""
    rig = Rig(tmp_path)
    rig.svc._now = lambda: NOW
    rig.drv = BambuDriver("a1")
    rig.svc._driver = lambda p: rig.drv
    mat = {**rig.mat(0, "PLA"), "remaining_pct": 90, "remaining_known": True, "spool_id": "TAG1",
           "nominal_weight_g": 1000.0, "ams_unit": 0, "ams_tray": 0, "label": "AMS 1, slot 1"}
    r = rig.svc.create_reel({"material": "PLA", "printer_id": "u1", "slot": 0}, mat)
    assert r["source"] == "printer"
    mapping = [{"filament": 1, "slot": 0, "label": "AMS 1, slot 1"}]
    for pct, verdict in ((10, "will_run_out"), (15, "tight"), (60, "fine")):
        m = {**mat, "remaining_pct": pct}
        view = await rig.svc.printer_view("u1", live([m], progress=0.4, tools=(), file="plate.3mf",
                                                     tray_mapping=mapping))
        tp = view["slots"][0]["forecast"]["this_print"]
        assert tp["verdict"] == verdict, pct
        assert "percentage the printer reports" in tp["basis"]
        if verdict == "will_run_out":
            assert tp["at_progress"] == pytest.approx(0.733, abs=0.001)


async def test_an_untagged_reel_with_no_hub_record_gives_nothing(tmp_path):
    """No reel in the slot: no forecast and no `runs_out`, whatever the plan says. MUTATION: build a reel on the fly in
    `_forecast` (or fall back to the printer's percentage) and the first assert fails."""
    rig = Rig(tmp_path)
    rig.svc._now = lambda: NOW
    rig.materials = [rig.mat(1, "PETG")]
    rig.drv.estimates["two.gcode"] = {"total_mm": 100000.0, "weight_g": None, "per_filament_mm": [100000.0]}
    p = live(rig.materials, tools=(1,))
    view = await rig.svc.printer_view("u1", p)
    assert view["slots"][0]["reel"] is None and view["slots"][0]["forecast"] is None
    await rig.svc._plan_for("u1", p)
    assert rig.svc.runs_out_for("u1", p) == {}


async def test_a_printer_that_cannot_give_a_plan_says_nothing_and_is_not_asked_again_at_once(tmp_path):
    """No estimate for the file: `this_print` is None, and the second reading does not ask the printer again inside
    the retry window. MUTATION: cache only successes."""
    rig = u1_rig(tmp_path)
    calls = []
    orig = rig.drv.filament_estimate

    async def counting(path):
        calls.append(path)
        raise Unsupported("filament estimate", "no")
    rig.drv.filament_estimate = counting
    p = live(rig.materials, file="unknown.gcode")
    for _ in range(3):
        view = await rig.svc.printer_view("u1", p)
        assert [s["forecast"]["this_print"] for s in view["slots"]] == [None, None]
    assert len(calls) == 1
    rig.drv.filament_estimate = orig


def test_the_margins_overlap_gives_tight_not_a_confident_answer():
    """Left 100 g +/- 20 (80-120), the rest of the print needs 100 g (+/- 1%): 101 > 80.. no, 101 <= 120 and 99 <= 120:
    neither 'fine' nor 'will run out'. MUTATION: drop the margin from either test."""
    r = rf.judge_this_print(left_now_g=100.0, margin_g=20.0, plan_g=200.0, progress=0.5, remaining_s=1000, now_ts=NOW)
    assert r["verdict"] == "tight" and r["grams_short"] == 0.0
    assert rf.judge_this_print(left_now_g=130.0, margin_g=20.0, plan_g=200.0, progress=0.5, remaining_s=1000,
                               now_ts=NOW)["verdict"] == "fine"
    assert rf.judge_this_print(left_now_g=60.0, margin_g=20.0, plan_g=200.0, progress=0.5, remaining_s=1000,
                               now_ts=NOW)["verdict"] == "will_run_out"


def test_a_missing_figure_or_a_finished_print_is_unknown_never_a_guess():
    ok = dict(left_now_g=50.0, margin_g=5.0, plan_g=200.0, progress=0.5, remaining_s=1000, now_ts=NOW)
    assert rf.judge_this_print(**ok)["verdict"] == "will_run_out"
    for bad in ({"left_now_g": None}, {"margin_g": None}, {"plan_g": 0}, {"progress": None}, {"progress": 0.999}):
        assert rf.judge_this_print(**{**ok, **bad})["verdict"] == "unknown", bad
    # no time left to scale: the percentage is still given, the clock time is not
    r = rf.judge_this_print(**{**ok, "remaining_s": None})
    assert r["at_progress"] == 0.75 and r["at"] is None


def test_the_progress_fraction_maps_to_a_time():
    """Left 50 g of a 200 g plan at 50%: out at 0.75. Of the 1000 s left, (0.75-0.5)/(1-0.5) = half: 500 s on.
    MUTATION: scale by the whole print instead of by what remains."""
    r = rf.judge_this_print(left_now_g=50.0, margin_g=1.0, plan_g=200.0, progress=0.5, remaining_s=1000, now_ts=NOW)
    assert r["at_progress"] == 0.75
    assert datetime.fromisoformat(r["at"].replace("Z", "+00:00")).timestamp() - NOW == pytest.approx(500, abs=1)


def test_runs_out_short_form_only_for_a_reel_that_runs_out_or_might():
    assert rf.runs_out_of({"verdict": "fine", "at": None}) is None
    assert rf.runs_out_of({"verdict": "unknown"}) is None and rf.runs_out_of(None) is None
    t = rf.runs_out_of({"verdict": "tight", "at": "X", "at_progress": 0.5})
    assert t == {"during_this_print": False, "at": "X", "verdict": "tight", "at_progress": 0.5}
    assert rf.runs_out_of({"verdict": "will_run_out", "at": "Y", "at_progress": 0.7})["during_this_print"] is True
    assert "at_progress" not in rf.runs_out_of({"verdict": "tight", "at": None, "at_progress": None})   # omitted when unknown


def test_the_two_need_margins_stay_in_step():
    assert rf.NEED_MARGIN_FRAC == fil.NEED_MARGIN_FRAC


# ---------------------------------------------------------------------------------------------- the usual rate
def draws(*days_ago, grams=50.0):
    return [{"state": "applied", "grams": grams, "started_at": iso_ago(d)} for d in days_ago]


def test_the_usual_rate_is_null_under_three_prints_or_seven_days():
    kw = dict(anchor_at=iso_ago(60), grams_left=400.0, now_ts=NOW)
    assert rf.usual_from_draws(draws(10, 3), **kw) is None                  # two prints
    assert rf.usual_from_draws(draws(6.5, 3, 1), **kw) is None              # three prints but under 7 days
    assert rf.usual_from_draws([], **kw) is None
    u = rf.usual_from_draws(draws(10, 5, 1), **kw)
    # 150 g over 10 days = 15 g/day: 400 g lasts 26.7 days
    assert u["prints"] == 3 and u["per_day_g"] == 15.0 and u["days"] == 27
    assert u["since"] == iso_ago(10) and "3 prints" in u["basis"]


def test_the_usual_rate_ignores_old_prints_and_held_ones_and_never_says_zero_days():
    kw = dict(anchor_at=iso_ago(90), grams_left=400.0, now_ts=NOW)
    old = draws(80, 70, 60) + draws(10, 5, 1)
    assert rf.usual_from_draws(old, **kw)["prints"] == 3                     # the three 60+ days ago are out of the window
    held = draws(10, 5, 1)
    held[0]["state"] = "held"
    assert rf.usual_from_draws(held, **kw) is None
    # a reel that would be gone tomorrow still says 1 day, and an empty reel says nothing at all
    assert rf.usual_from_draws(draws(10, 5, 1, grams=3000), **kw)["days"] == 1
    assert rf.usual_from_draws(draws(10, 5, 1), **{**kw, "grams_left": 0.0}) is None
    assert rf.usual_from_draws(draws(10, 5, 1), **{**kw, "grams_left": None}) is None
    # a rate that means more than a year is noise, not a forecast
    assert rf.usual_from_draws(draws(10, 5, 1, grams=1.0), **kw) is None


def test_draws_from_before_the_reel_was_set_do_not_count():
    """MUTATION: drop the anchor floor and the three old prints count against the new reel."""
    kw = dict(anchor_at=iso_ago(8), grams_left=400.0, now_ts=NOW)
    assert rf.usual_from_draws(draws(20, 15, 12, 1), **kw) is None           # only one print since the reel was set


async def test_a_klipper_reel_shows_its_usual_rate_on_its_slot(tmp_path):
    rig = u1_rig(tmp_path)
    doc_reel = rig.store.read()["reels"][0]

    def go(doc):
        doc["reels"][0]["draws"] = draws(10, 5, 1)
        doc["reels"][0]["anchor"]["at"] = iso_ago(60)
    rig.store.mutate(go)
    view = await rig.svc.printer_view("u1", {**live(rig.materials), "state": "idle", "job": None})
    u = view["slots"][0]["forecast"]["usual"]
    assert u["prints"] == 3 and u["days"] > 0
    assert view["slots"][1]["forecast"]["usual"] is None                      # head 2 has no history
    assert doc_reel["id"]


# ---------------------------------------------------------------------------------------------- the sample store
def put(store, day, pct, *, spool="TAG1", reel="R1", job=None):
    return store.record("a1", 0, spool_id=spool, reel_id=reel, pct=pct, job_key=job, now_ts=NOW - day * DAY)


def test_one_sample_per_slot_per_day_and_it_survives_a_restart(tmp_path):
    s = rf.ReelSamples(tmp_path / "reel_samples.json")
    assert put(s, 3, 80) is True
    assert put(s, 3, 80) is False                                             # same day, same reading: nothing written
    assert put(s, 3, 79) is True and len(s.get("a1", 0)["samples"]) == 1      # the day's latest reading wins
    assert put(s, 2, 75) is True
    again = rf.ReelSamples(tmp_path / "reel_samples.json")
    assert [x["pct"] for x in again.get("a1", 0)["samples"]] == [79, 75]


def test_the_samples_reset_on_a_new_spool_id(tmp_path):
    """A new reel never inherits the old reel's pace. MUTATION: drop the spool_id comparison in `record`."""
    s = rf.ReelSamples(tmp_path / "reel_samples.json")
    for d, p in ((20, 90), (10, 70), (1, 50)):
        put(s, d, p, job=f"j{d}")
    assert len(s.get("a1", 0)["samples"]) == 3 and len(s.get("a1", 0)["jobs"]) == 3
    put(s, 0, 100, spool="TAG2")
    rec = s.get("a1", 0)
    assert rec["spool_id"] == "TAG2" and [x["pct"] for x in rec["samples"]] == [100] and rec["jobs"] == []
    put(s, -1, 95, spool="TAG2", reel="R2")                                   # a new reel record also resets
    assert [x["pct"] for x in s.get("a1", 0)["samples"]] == [95]


def test_the_usual_rate_from_samples_needs_three_prints_and_seven_days(tmp_path):
    s = rf.ReelSamples(tmp_path / "reel_samples.json")
    for d, p, j in ((10, 90, "a"), (5, 70, "b"), (1, 50, "c")):
        put(s, d, p, job=j)
    # 40% of 1000 g over 9 days = 44.4 g/day; 500 g left lasts 11.25 days
    u = rf.usual_from_samples(s.get("a1", 0), start_g=1000.0, grams_left=500.0, now_ts=NOW)
    assert u["prints"] == 3 and u["per_day_g"] == pytest.approx(44.4, abs=0.05) and u["days"] == 11
    assert rf.usual_from_samples(s.get("a1", 0), start_g=None, grams_left=500.0, now_ts=NOW) is None
    t = rf.ReelSamples(tmp_path / "two.json")
    for d, p, j in ((10, 90, "a"), (5, 70, "b")):
        put(t, d, p, job=j)
    assert rf.usual_from_samples(t.get("a1", 0), start_g=1000.0, grams_left=700.0, now_ts=NOW) is None   # two prints
    w = rf.ReelSamples(tmp_path / "week.json")
    for d, p, j in ((6, 90, "a"), (3, 70, "b"), (1, 50, "c")):
        put(w, d, p, job=j)
    assert rf.usual_from_samples(w.get("a1", 0), start_g=1000.0, grams_left=500.0, now_ts=NOW) is None   # under 7 days


def test_a_percentage_that_went_up_cuts_the_history_there(tmp_path):
    """A refill or a swapped reel: only the falling run after it counts. MUTATION: use the first sample, not the run."""
    s = rf.ReelSamples(tmp_path / "reel_samples.json")
    for d, p, j in ((20, 20, "x"), (12, 100, "a"), (6, 80, "b"), (1, 60, "c")):
        put(s, d, p, job=j)
    u = rf.usual_from_samples(s.get("a1", 0), start_g=1000.0, grams_left=600.0, now_ts=NOW)
    assert u["per_day_g"] == pytest.approx(400 / 11, abs=0.1)                 # 40% of 1000 g over 11 days


def test_a_damaged_sample_file_is_left_alone_and_answers_no_history(tmp_path):
    p = tmp_path / "reel_samples.json"
    p.write_text("{not json")
    s = rf.ReelSamples(p)
    assert s.get("a1", 0) is None
    put(s, 1, 50)
    assert p.read_text() == "{not json"                                      # never overwritten


async def test_observing_a_bambu_reel_samples_it_once_a_day(tmp_path):
    """The recorder's per-tick `observe` is what fills the store. MUTATION: delete the `_sample_slots` call in `_observe`."""
    rig = Rig(tmp_path)
    t = [NOW]
    rig.svc._now = lambda: t[0]
    mat = {**rig.mat(0, "PLA"), "remaining_pct": 90, "remaining_known": True, "spool_id": "TAG1",
           "nominal_weight_g": 1000.0, "active": True}
    rig.svc.create_reel({"material": "PLA", "printer_id": "u1", "slot": 0}, mat)
    p = {"id": "u1", "state": "printing", "online": True, "alerts": [], "materials": [mat],
         "job": {"file": "a.3mf", "started_at": iso_ago(0.1), "tools_used": [0]}}
    await rig.svc.observe(p)
    await rig.svc.observe(p)
    rec = rig.svc.samples.get("u1", 0)
    assert [x["pct"] for x in rec["samples"]] == [90] and len(rec["jobs"]) == 1 and rec["spool_id"] == "TAG1"
    t[0] += DAY
    await rig.svc.observe({**p, "materials": [{**mat, "remaining_pct": 88}]})
    assert [x["pct"] for x in rig.svc.samples.get("u1", 0)["samples"]] == [90, 88]


# ---------------------------------------------------------------------------------------------- wave 3a, hub-only colour
async def sv08_rig(tmp_path):
    """An SV08 Max: one head, no slots reported. Its reel is in slot 0 and the printer has nothing to say about it."""
    rig = Rig(tmp_path, pid="sv08")
    rig.materials = []
    rig.svc.create_reel({"material": "PLA", "printer_id": "sv08", "slot": 0, "colour": "Green"})
    return rig


async def test_an_sv08_reel_colour_is_saved_on_the_hub_record_and_nothing_is_sent(tmp_path):
    """MUTATION: make `set_slot_colour` skip the store write, or call the driver (the FakeDriver records `sent`)."""
    rig = await sv08_rig(tmp_path)
    view = await rig.svc.printer_view("sv08", await rig._live("sv08"))
    row = view["slots"][0]
    assert row["colour_settable"] is True and row["colour_not_settable_why"] is None
    assert row["colour_note"] == "Saved in PrinterPilot. The printer does not store colours."
    v = await rig.svc.set_slot_colour("sv08", 0, "1e90ff")
    assert v["colour_hex"] == "#1E90FF"
    assert rig.store.read()["reels"][0]["colour_hex"] == "#1E90FF"
    assert rig.drv.sent == []


async def test_a_bad_colour_or_an_empty_slot_is_refused(tmp_path):
    rig = await sv08_rig(tmp_path)
    for bad in ("blue", "#12345", None, "#GGGGGG"):
        with pytest.raises(fil.FilamentError) as e:
            await rig.svc.set_slot_colour("sv08", 0, bad)
        assert e.value.status == 422
    with pytest.raises(fil.FilamentError) as e:
        await rig.svc.set_slot_colour("sv08", 3, "#112233")
    assert e.value.status == 409


async def test_a_printer_that_stores_the_colour_is_never_saved_to_the_hub_record(tmp_path):
    """A Bambu tray carries `colour_settable`: the colour lives in the printer, so the hub record is not changed (and the
    row passes the printer's own flag through). MUTATION: drop the `_printer_stores_colour` refusal, or the passthrough."""
    rig = u1_rig(tmp_path)
    rig.materials = [{**m, "colour_settable": False, "colour_not_settable_why": "Colour read from the reel's tag."}
                     for m in rig.materials]
    view = await rig.svc.printer_view("u1", await rig._live("u1"))
    assert view["slots"][0]["colour_settable"] is False
    assert view["slots"][0]["colour_not_settable_why"] == "Colour read from the reel's tag."
    assert view["slots"][0]["colour_note"] is None
    with pytest.raises(fil.FilamentError) as e:
        await rig.svc.set_slot_colour("u1", 1, "#112233")
    assert e.value.status == 422 and "keeps the colour itself" in e.value.reason
    assert rig.store.read()["reels"][0]["colour_hex"] != "#112233"


async def test_an_unreadable_printer_is_not_assumed_to_keep_no_colours(tmp_path):
    """A Bambu that is offline reports no slots; that must not look like an SV08. MUTATION: drop `not unread`."""
    rig = await sv08_rig(tmp_path)
    view = await rig.svc.printer_view("sv08", None)
    assert view["slots"][0]["colour_settable"] is False

    async def gone(pid):
        return None
    rig.svc._live = gone
    with pytest.raises(fil.FilamentError) as e:
        await rig.svc.set_slot_colour("sv08", 0, "#112233")
    assert e.value.status == 409


async def test_the_put_route_saves_a_colour_on_a_printer_with_no_slots(isolated_dirs):
    """`PUT /v1/printers/{id}/filament/{slot}` with `colour_hex` and no `reel_id`. MUTATION: drop the `colour_hex` branch in
    `filament_assign` (it then answers 422 'reel_id is required')."""
    import time
    from aiohttp.test_utils import TestClient, TestServer
    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.camera import CameraHub
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.executor import Executor
    from printerpilot_hub.filament import FilamentService, FilamentStore
    from printerpilot_hub.recorder import RecordingStore
    from printerpilot_hub.server import Context, build_app
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    drv = HistDriver("sv08")
    mgr.entries["sv08"] = {"id": "sv08", "name": "SV08", "colour": "#fff", "family": "moonraker", "host": "fake.local",
                           "brand": "Sovol", "model": "SV08 Max", "shape": "corexy_enclosed"}
    mgr.drivers["sv08"] = drv
    mgr.connected.add("sv08")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    ctx.filament = FilamentService(FilamentStore(), mgr.get_driver, mgr.printer)
    h = {"Authorization": f"Bearer {ctx.tokens.create('test')}"}
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    try:
        r = await c.post("/v1/filament/reels", json={"material": "PLA", "colour": "Green", "printer_id": "sv08",
                                                     "slot": 0}, headers=h)
        assert r.status == 201
        r = await c.put("/v1/printers/sv08/filament/0", json={"colour_hex": "#1E90FF"}, headers=h)
        assert r.status == 200 and (await r.json())["colour_hex"] == "#1E90FF"
        assert drv.sent == []
        bad = await c.put("/v1/printers/sv08/filament/0", json={"colour_hex": "blue"}, headers=h)
        assert bad.status == 422
    finally:
        await ctx.cameras.close()
        await c.close()
        store.close()
