"""Wave 3, feature (b): the AMS damp reminder and "finished drying". Thresholds per material, the 6 h dwell, the
hysteresis, the 24 h cap, the push when drying ends, beside a live print, and Dismiss / "I've dried it".

`ams_units` is read from the printer payload only (H1 builds it), with fixtures here, as the spec says."""
from __future__ import annotations

import pytest

from printerpilot_hub import ams_dry, overview
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.state import EVENT_TO_PREF, PREF_EVENTS, HubState

from test_print_notices import FakeSender

H = 3600.0
T0 = 1_791_000_000.0


def h3c(pct=46, *, zones=None, drying=None, state="idle", types=("PETG",), sensor=True, remaining_s=None,
        unverified=False):
    mats = [{"slot": i, "label": f"AMS 1, slot {i + 1}", "ams_unit": 0, "type": t} for i, t in enumerate(types)]
    unit = {"unit": 0, "label": "AMS 1", "kind": "ams_3h" if zones else "ams", "humidity_pct": pct, "temp_c": 27.0,
            "zones": zones, "drying": drying, "sensor": sensor}
    if unverified:
        unit["unverified"] = True
    job = {"file": "hat.gcode.3mf", "started_at": "2026-12-14T00:00:00Z", "remaining_s": remaining_s} \
        if state in ("printing", "paused") else None
    return {"id": "h3c", "name": "H3C", "family": "bambu", "online": True, "state": state, "job": job,
            "materials": mats, "ams_units": [unit], "alerts": []}


def run(printer_seq):
    """Feed (printer, t) pairs through `ams_dry.step`, returning the last state and every push."""
    st, pushes = None, []
    for p, t in printer_seq:
        st, out = ams_dry.step(p, st, t)
        for x in out:
            pushes.append(x)
            if x["kind"] == "damp":
                ams_dry.mark_pushed(st, x["unit"], t)
    return st, pushes


# ---- thresholds --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("types,limit", [(("PLA",), 40), (("PETG",), 40), (("ABS", "ASA"), 40), (("PC",), 40),
                                         (("TPU",), 25), (("PA6-CF",), 25), (("PVA",), 25), (("PET-CF",), 25),
                                         (("PLA", "PETG-GF"), 25), (("PLA", "TPU"), 25), ((), 40)])
def test_the_threshold_is_the_most_sensitive_material_loaded(types, limit):
    assert ams_dry.threshold_for(list(types))[0] == limit


def test_a_sensitive_material_trips_at_30_percent_where_pla_does_not():
    _, pla = run([(h3c(30, types=("PLA",)), T0), (h3c(30, types=("PLA",)), T0 + 7 * H)])
    _, tpu = run([(h3c(30, types=("TPU",)), T0), (h3c(30, types=("TPU",)), T0 + 7 * H)])
    assert pla == [] and [p["kind"] for p in tpu] == ["damp"]


# ---- the 6 hour dwell, hysteresis, cap ----------------------------------------------------------------------------

def test_it_must_stay_over_for_six_hours():
    _, early = run([(h3c(46), T0), (h3c(46), T0 + 5.9 * H)])
    assert early == []
    st, pushes = run([(h3c(46), T0), (h3c(46), T0 + 6 * H)])
    assert [p["kind"] for p in pushes] == ["damp"] and pushes[0]["pct"] == 46
    assert ams_dry.standing(st, T0 + 6 * H)[0]["material"] == "PETG"


def test_a_dip_under_the_threshold_restarts_the_six_hours():
    _, pushes = run([(h3c(46), T0), (h3c(38), T0 + 3 * H), (h3c(46), T0 + 4 * H), (h3c(46), T0 + 9 * H)])
    assert pushes == []


def test_it_clears_only_five_points_under_for_an_hour():
    seq = [(h3c(46), T0), (h3c(46), T0 + 6 * H)]
    st, _ = run(seq + [(h3c(37), T0 + 7 * H), (h3c(37), T0 + 9 * H)])      # 3 under: not enough
    assert ams_dry.standing(st, T0 + 9 * H)
    st, _ = run(seq + [(h3c(35), T0 + 7 * H), (h3c(35), T0 + 7.9 * H)])    # 5 under, 54 min
    assert ams_dry.standing(st, T0 + 7.9 * H)
    st, _ = run(seq + [(h3c(35), T0 + 7 * H), (h3c(35), T0 + 8 * H)])      # 5 under, an hour
    assert ams_dry.standing(st, T0 + 8 * H) == []


def test_at_most_one_push_per_ams_per_day_and_one_per_episode():
    seq = [(h3c(46), T0), (h3c(46), T0 + 6 * H), (h3c(47), T0 + 10 * H), (h3c(47), T0 + 40 * H)]
    _, pushes = run(seq)
    assert len(pushes) == 1                       # still the same damp episode: not repeated
    # clears, and comes back within the day: no second push until 24 h after the first
    seq += [(h3c(30), T0 + 41 * H), (h3c(30), T0 + 42 * H), (h3c(46), T0 + 42.5 * H)]
    st, pushes = run(seq + [(h3c(46), T0 + 48.6 * H)])
    assert len(pushes) == 2                       # 42.5 h + 6 h = 48.5 h, and 24 h after the first push (6 h)
    _, pushes = run([(h3c(46), T0), (h3c(46), T0 + 6 * H), (h3c(30), T0 + 7 * H), (h3c(30), T0 + 8 * H),
                     (h3c(46), T0 + 8.5 * H), (h3c(46), T0 + 14.5 * H)])
    assert len(pushes) == 1                       # second episode inside 24 h of the first push: card, no push


def test_an_ams_lite_with_no_sensor_never_makes_a_reminder():
    _, pushes = run([(h3c(80, sensor=False), T0), (h3c(80, sensor=False), T0 + 30 * H)])
    assert pushes == []


def test_no_reading_changes_nothing_and_invents_nothing():
    st, pushes = run([(h3c(None), T0), (h3c(None), T0 + 30 * H)])
    assert pushes == [] and ams_dry.standing(st, T0 + 30 * H) == []


# ---- zones (AMS 3H) and drying --------------------------------------------------------------------------------------

def test_an_ams_3h_zone_holding_tpu_trips_on_its_own_threshold():
    zones = [{"zone": 0, "slots": [0], "humidity_pct": 30}, {"zone": 1, "slots": [1], "humidity_pct": 30}]
    p = h3c(30, zones=zones, types=("PLA", "TPU"))
    st, pushes = run([(p, T0), (p, T0 + 6 * H)])
    assert len(pushes) == 1 and pushes[0]["material"] == "TPU" and pushes[0]["threshold"] == 25


def test_drying_clears_the_reminder_and_its_end_is_one_push():
    seq = [(h3c(46), T0), (h3c(46), T0 + 6 * H)]
    drying = {"active": True, "remaining_min": 130, "temp_c": 65, "material": "PETG"}
    st, pushes = run(seq + [(h3c(46, drying=drying), T0 + 7 * H)])
    assert ams_dry.standing(st, T0 + 7 * H) == []
    st, pushes = run(seq + [(h3c(46, drying=drying), T0 + 7 * H), (h3c(20, drying={"active": False}), T0 + 9 * H),
                            (h3c(20), T0 + 10 * H)])
    assert [p["kind"] for p in pushes] == ["damp", "dried"]


# ---- mid-print, the card, its buttons, the switch ------------------------------------------------------------------

def test_mid_print_the_push_waits_unless_more_than_six_hours_are_left():
    p = h3c(46, state="printing", remaining_s=2 * H)
    _, pushes = run([(p, T0), (p, T0 + 6 * H)])
    assert pushes == []
    st, pushes = run([(p, T0), (p, T0 + 6 * H), (h3c(46), T0 + 7 * H)])    # the print ended
    assert len(pushes) == 1
    long = h3c(46, state="printing", remaining_s=7 * H)
    _, pushes = run([(long, T0), (long, T0 + 6 * H)])
    assert len(pushes) == 1


def made(tmp_path):
    state = HubState(path=tmp_path / "hub_state.json")
    sender = FakeSender(state)
    return state, sender, PrintNotices(state, sender)


async def test_the_push_card_and_buttons_end_to_end(tmp_path):
    state, sender, n = made(tmp_path)
    await n.announce_conditions(h3c(46), now=T0)
    await n.announce_conditions(h3c(46), now=T0 + 6 * H)
    damp = [a for a in sender.alerts if a["event"] == "ams_damp"]
    assert len(damp) == 1
    assert damp[0]["title"] == "H3C: AMS 1 is getting damp (46%)"
    assert damp[0]["body"] == ("It holds PETG, which prints best under 40% humidity. Dry it on the printer: AMS > Drying. "
                               "Or swap in a fresh desiccant pack.")
    p = h3c(46)
    cards = [c for c in overview.cards_for(p, extras=n.overview_extras("h3c")) if c["kind"] == "ams_damp"]
    assert len(cards) == 1
    c = cards[0]
    assert c["title"] == "H3C: AMS 1 is getting damp (46%)" and c["placement"] == "replace"
    assert [(b["action"], b["label"], b["args"]["alert_id"]) for b in c["buttons"]] == \
        [("dismiss", "I've dried it", "ams-dried-0"), ("dismiss", "Dismiss", "ams-damp-0")]
    # Dismiss = snooze 24 h, through the existing one-card Clear, touching no stored alert
    assert state.clear_alerts("h3c", [], scope="live", only_id="ams-damp-0") == 1
    assert not [c for c in overview.cards_for(p, extras=n.overview_extras("h3c")) if c["kind"] == "ams_damp"]
    # it survives a hub restart
    n2 = PrintNotices(state, FakeSender(state))
    assert n2.overview_extras("h3c")["ams_damp"] == []


async def test_ive_dried_it_clears_until_the_next_six_hour_breach(tmp_path):
    state, sender, n = made(tmp_path)
    await n.announce_conditions(h3c(46), now=T0)
    await n.announce_conditions(h3c(46), now=T0 + 6 * H)
    assert state.clear_alerts("h3c", [], scope="live", only_id="ams-dried-0") == 1
    assert n.overview_extras("h3c")["ams_damp"] == []
    await n.announce_conditions(h3c(46), now=T0 + 7 * H)
    assert n._ams["h3c"] and ams_dry.standing(n._ams["h3c"], T0 + 7 * H) == []
    await n.announce_conditions(h3c(46), now=T0 + 13.1 * H)
    assert ams_dry.standing(n._ams["h3c"], T0 + 13.1 * H)


async def test_beside_a_live_print_never_in_its_place(tmp_path):
    state, sender, n = made(tmp_path)
    p = h3c(46, state="printing", remaining_s=10 * H)
    await n.announce_conditions(p, now=T0)
    await n.announce_conditions(p, now=T0 + 6 * H)
    c = [c for c in overview.cards_for(p, extras=n.overview_extras("h3c")) if c["kind"] == "ams_damp"][0]
    assert c["placement"] == "beside" and c["severity"] == "info"
    body = overview.build([{**p, "heard_at": None}], now=T0, extras_of=n.overview_extras)
    assert body["printers"][0]["group"] == "on_track"          # an info card never makes a printing printer "needs you"


async def test_the_switch_governs_both_pushes(tmp_path):
    assert "ams_humidity" in PREF_EVENTS
    assert EVENT_TO_PREF["ams_damp"] == EVENT_TO_PREF["ams_dried"] == "ams_humidity"
    state, sender, n = made(tmp_path)
    assert state.prefs()["events"]["ams_humidity"] is True
    state.set_prefs({"events": {"ams_humidity": False}})
    await n.announce_conditions(h3c(46), now=T0)
    await n.announce_conditions(h3c(46), now=T0 + 6 * H)
    await n.announce_conditions(h3c(46, drying={"active": True}), now=T0 + 7 * H)
    await n.announce_conditions(h3c(20, drying={"active": False}), now=T0 + 8 * H)
    assert sender.alerts == []


async def test_drying_done_push_words(tmp_path):
    state, sender, n = made(tmp_path)
    await n.announce_conditions(h3c(46, drying={"active": True}), now=T0)
    await n.announce_conditions(h3c(20, drying={"active": False}), now=T0 + H)
    assert [(a["event"], a["title"]) for a in sender.alerts] == [("ams_dried", "H3C: AMS 1 finished drying")]


async def test_an_unverified_ams_3h_says_so_on_the_card(tmp_path):
    state, sender, n = made(tmp_path)
    p = h3c(46, unverified=True)
    await n.announce_conditions(p, now=T0)
    await n.announce_conditions(p, now=T0 + 6 * H)
    c = [c for c in overview.cards_for(p, extras=n.overview_extras("h3c")) if c["kind"] == "ams_damp"][0]
    assert c["body"].endswith("(Not yet checked against your printer.)")


async def test_a_printer_without_ams_units_is_untouched(tmp_path):
    state, sender, n = made(tmp_path)
    p = {"id": "a1", "name": "A1", "online": True, "state": "idle", "job": None, "alerts": []}
    await n.announce_conditions(p, now=T0)
    assert state.notice_get("ams_dry:a1") is None and sender.alerts == []


def test_the_damp_flag_for_the_apps_uses_the_same_thresholds():
    unit = lambda p: h3c(**p)["ams_units"][0]
    mats = lambda p: h3c(**p)["materials"]
    for kw, want in [({"pct": 41}, True), ({"pct": 40}, False), ({"pct": 30, "types": ("TPU",)}, True),
                     ({"pct": None}, None), ({"pct": 80, "sensor": False}, None)]:
        assert ams_dry.unit_damp(unit(kw), mats(kw)) is want, kw
    zones = [{"zone": 0, "slots": [0], "humidity_pct": 30}, {"zone": 1, "slots": [1], "humidity_pct": 30}]
    kw = {"pct": 30, "zones": zones, "types": ("PLA", "TPU")}
    assert ams_dry.unit_damp(unit(kw), mats(kw)) is True
