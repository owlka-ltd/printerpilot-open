"""Wave 3, feature (d): the `reel_runs_out` card and push. Beside the print, once per job per slot, under the pause
switch, past tense once the print ends.

The forecast itself (`materials[].runs_out`) is H3's; it is read from the printer payload only, with fixtures here."""
from __future__ import annotations

from datetime import datetime, timezone

from printerpilot_hub import overview
from printerpilot_hub.print_notices import RUNS_OUT_PAST_S, PrintNotices
from printerpilot_hub.state import EVENT_TO_PREF, HubState

from test_print_notices import FakeSender

T0 = 1_791_000_000.0
AT = datetime.fromtimestamp(T0 + 3 * 3600, timezone.utc).isoformat().replace("+00:00", "Z")


def u1(state="printing", short=True, file="egg.gcode", started="2026-12-14T00:00:00Z", verdict="will_run_out"):
    heads = [{"slot": 0, "label": "Head 1", "type": "PLA", "colour_hex": "#FF0000", "runs_out": None},
             {"slot": 1, "label": "Head 2", "type": "PLA", "colour_hex": "#0000FF",
              "runs_out": {"during_this_print": short, "at": AT, "verdict": verdict, "at_progress": 0.74}}]
    job = {"file": file, "started_at": started, "progress": 0.4} if state in ("printing", "paused") else None
    return {"id": "u1", "name": "U1", "online": True, "state": state, "job": job, "materials": heads, "alerts": []}


def made(tmp_path):
    state = HubState(path=tmp_path / "hub_state.json")
    sender = FakeSender(state)
    return state, sender, PrintNotices(state, sender)


def runs_out_cards(p, n):
    return [c for c in overview.cards_for(p, extras=n.overview_extras("u1"), now=T0) if c["kind"] == "reel_runs_out"]


async def test_the_card_sits_beside_the_print_with_its_words(tmp_path):
    state, sender, n = made(tmp_path)
    p = u1()
    await n.announce_conditions(p, now=T0)
    cards = runs_out_cards(p, n)
    assert len(cards) == 1
    c = cards[0]
    clock = datetime.fromtimestamp(T0 + 3 * 3600).strftime("%H:%M")
    assert c["title"] == f"U1: Head 2 runs out at about 74% (around {clock})"
    assert c["body"] == "Load a fresh reel before then, or the printer will pause for it."
    assert c["placement"] == "beside" and c["alert_id"] == "reel-runs-out-1"
    assert [(b["action"], b["label"]) for b in c["buttons"]] == [("dismiss", "Dismiss")]
    # the print's own card / progress are never replaced: it is an extra card, and a printing printer has no other
    assert [x["kind"] for x in overview.cards_for(p, extras=n.overview_extras("u1"), now=T0)] == ["reel_runs_out"]


async def test_a_tight_forecast_says_may(tmp_path):
    _, _, n = made(tmp_path)
    p = u1(verdict="tight")
    assert runs_out_cards(p, n)[0]["title"].startswith("U1: Head 2 may run out at about 74%")


async def test_no_card_when_it_will_finish_with_room_or_when_idle(tmp_path):
    _, _, n = made(tmp_path)
    assert runs_out_cards(u1(short=False), n) == []
    assert runs_out_cards(u1(state="idle"), n) == []


async def test_one_push_per_job_per_slot_under_the_pause_switch(tmp_path):
    assert EVENT_TO_PREF["reel_runs_out"] == "print_paused"
    state, sender, n = made(tmp_path)
    for i in range(4):
        await n.announce_conditions(u1(), now=T0 + i)
    pushes = [a for a in sender.alerts if a["event"] == "reel_runs_out"]
    assert len(pushes) == 1
    assert pushes[0]["title"].startswith("U1: Head 2 runs out at about 74%")
    assert pushes[0]["collapse_id"] == "u1:runs-out-1"
    # a hub restart in the same job does not push it again
    n2 = PrintNotices(state, sender)
    await n2.announce_conditions(u1(), now=T0 + 10)
    assert len([a for a in sender.alerts if a["event"] == "reel_runs_out"]) == 1
    # the next job is news again
    await n2.announce_conditions(u1(state="idle"), now=T0 + 20)
    await n2.announce_conditions(u1(file="egg2.gcode", started="2026-12-14T09:00:00Z"), now=T0 + 30)
    assert len([a for a in sender.alerts if a["event"] == "reel_runs_out"]) == 2


async def test_the_pause_switch_off_means_no_push_but_the_card_stays(tmp_path):
    state, sender, n = made(tmp_path)
    state.set_prefs({"events": {"print_paused": False}})
    await n.announce_conditions(u1(), now=T0)
    assert sender.alerts == [] and len(runs_out_cards(u1(), n)) == 1


async def test_dismiss_hides_it_for_this_print(tmp_path):
    state, sender, n = made(tmp_path)
    await n.announce_conditions(u1(), now=T0)
    assert state.clear_alerts("u1", [], scope="live", only_id="reel-runs-out-1") == 1
    assert runs_out_cards(u1(), n) == []


async def test_past_tense_once_the_print_ends_then_it_ends_itself(tmp_path):
    state, sender, n = made(tmp_path)
    await n.announce_conditions(u1(), now=T0)
    await n.announce_conditions(u1(state="idle"), now=T0 + 100)
    cards = runs_out_cards(u1(state="idle"), n)
    assert len(cards) == 1
    c = cards[0]
    assert c["title"] == "U1: Head 2 was due to run out during the last print"
    assert c["body"] == "Check how much is left on Head 2 before the next print."
    assert c["severity"] == "info" and c["placement"] == "replace"
    # it lapses on its own
    await n.announce_conditions(u1(state="idle"), now=T0 + 100 + RUNS_OUT_PAST_S + 1)
    assert runs_out_cards(u1(state="idle"), n) == []


async def test_a_forecast_that_went_away_before_the_end_is_not_reported_after(tmp_path):
    """He loaded a fresh reel mid-print: the forecast cleared, so nothing "was due to run out"."""
    _, _, n = made(tmp_path)
    await n.announce_conditions(u1(), now=T0)
    await n.announce_conditions(u1(short=False), now=T0 + 50)
    await n.announce_conditions(u1(state="idle"), now=T0 + 100)
    assert runs_out_cards(u1(state="idle"), n) == []


async def test_an_offline_blip_does_not_end_the_print(tmp_path):
    _, _, n = made(tmp_path)
    await n.announce_conditions(u1(), now=T0)
    await n.announce_conditions({"id": "u1", "name": "U1", "online": False, "state": "offline", "job": None},
                                now=T0 + 10)
    assert n._runs_out["u1"]["ended_at"] is None


def test_a_bambu_with_the_same_reel_elsewhere_says_it_should_take_over():
    p = {"id": "h3c", "name": "H3C", "family": "bambu", "online": True, "state": "printing", "job": {"file": "x"},
         "materials": [{"slot": 2, "label": "AMS 1, slot 3", "type": "PLA", "colour_hex": "#000000",
                        "runs_out": {"during_this_print": True, "verdict": "will_run_out", "at_progress": 0.5}},
                       {"slot": 3, "label": "AMS 1, slot 4", "type": "PLA", "colour_hex": "#000000"}]}
    c = [c for c in overview.cards_for(p, extras={}) if c["kind"] == "reel_runs_out"]
    assert c == []                     # empty extras is falsy: no wave 3 cards, exactly as before
    c = [c for c in overview.cards_for(p, extras={"ams_damp": []}) if c["kind"] == "reel_runs_out"][0]
    assert c["body"] == ("Load a fresh reel before then, or the printer will pause for it. "
                         "AMS 1, slot 4 has the same filament and should take over.")


def test_an_old_hub_payload_without_runs_out_makes_no_card():
    p = u1()
    for m in p["materials"]:
        m.pop("runs_out", None)
    assert [c for c in overview.cards_for(p, extras={"ams_damp": []}) if c["kind"] == "reel_runs_out"] == []
