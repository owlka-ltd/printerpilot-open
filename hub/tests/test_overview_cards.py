"""THE HUB ANSWERS ONCE FOR BOTH APPS (overview.py, redesign approved).

Pinned here, each with the MUTATION that makes its test fail:
  * no card names an action without the button for it (the review's 48 dead ends);
  * The "plate looks empty" card carries Pause and Stop (decision 2a);
  * a run-out pause leads with Load filament, and Stop always asks first, naming what is lost;
  * the verdict: worst first, a switched-off printer is named and not counted, stale beats fine;
  * a printer lost MID-PRINT is flagged; one switched off while idle is not (settled question 2);
  * a heater fault never offers a plain Restart, only Restart anyway behind a confirm;
  * the route serves `heard_at` for every printer and the whole answer in one read, and sends nothing.
"""
from __future__ import annotations

import time

import pytest

from printerpilot_hub import overview as O


def P(pid="sv", name="SV08 Max", state="printing", online=True, alerts=None, heard=None, **kw):
    p = {"id": pid, "name": name, "state": state, "online": online, "alerts": alerts or [], "cameras": [{"id": "c"}],
         "capabilities": ["gcode_console", "resume", "start", "pause", "stop"], "temps": {"bed": {"target": 60}},
         "job": {"elapsed_s": 3 * 3600 + 20 * 60}, "heard_at": heard}
    p.update(kw)
    return p


def now_iso(off=0.0):
    return O._iso(time.time() - off)


def actions(card):
    return [b["action"] for b in card["buttons"]]


def test_no_card_names_an_action_without_its_button():
    """MUTATION: drop "load_filament" from the run-out card, or "restart" from the shutdown card."""
    seen = O.all_card_texts()
    assert len(seen) >= 12
    for text, card in seen:
        low = text.lower()
        have = set(actions(card))
        for words, need in O.ACTION_WORDS.items():
            # A card that says "on the printer: ... then tap Resume" is the way out when the app has no such button
            # (`printer_only`, a Bambu H3C run-out); every other card must still carry the button it names.
            if words in low and not card.get("printer_only"):
                assert have & set(need), f"{card['kind']}: says {words!r} with no button for it: {text!r}"
        assert card["buttons"] or card.get("printer_only"), f"{card['kind']} has no button at all"
        for b in card["buttons"]:
            assert b["action"] in O.ACTIONS


def test_every_card_can_be_closed_or_acted_on():
    for _text, card in O.all_card_texts():
        if card.get("printer_only"):
            continue          # no button here can act: the words send him to the printer (pinned in test_truth_of_state)
        assert any(b["style"] == "primary" for b in card["buttons"]) or any(
            b["action"] in ("dismiss", "dealt_with", "clear", "its_fine") for b in card["buttons"]), card["kind"]


def test_plate_empty_card_has_pause_and_stop():
    """(2a). MUTATION: remove the pause or stop button from the plate_empty card."""
    c = O.cards_for(P(alerts=[{"id": "plate-empty", "level": "error", "text": "The plate looks empty."}]))
    assert [x["kind"] for x in c] == ["plate_empty"]
    a = actions(c[0])
    assert a[:2] == ["pause", "stop"], a
    assert "open_camera" in a and "its_fine" in a
    stop = c[0]["buttons"][1]
    assert stop["style"] == "danger" and "lose 3 h 20 m" in stop["confirm"]
    assert c[0]["severity"] == "check"


def test_runout_pause_leads_with_load_and_says_the_bed_is_holding():
    c = O.cards_for(P(state="paused", pause_reason={"kind": "runout", "text": "Tray 2 ran out."}))
    assert c[0]["kind"] == "paused_runout"
    assert actions(c[0]) == ["load_filament", "resume", "stop"]
    assert "holding at 60" in c[0]["body"]
    assert c[0]["buttons"][2].get("confirm")


def test_any_other_pause_leads_with_resume():
    c = O.cards_for(P(state="paused", pause_reason={"kind": "app", "text": "You paused it from the app."}))
    assert actions(c[0])[0] == "resume" and "stop" in actions(c[0])


def test_heater_fault_offers_restart_anyway_behind_a_confirm_never_a_plain_restart():
    """MUTATION: let the heater branch fall through to `printer_shutdown` (Restart and reheat)."""
    p = P(state="error", alerts=[{"id": "klippy-shutdown", "level": "error",
                                  "text": "Shut down: a heater was not warming up the way it should."}])
    c = O.cards_for(p, heater_fault=lambda raw: "heater fault" if "heater" in raw else None)
    assert c[0]["kind"] == "heater_fault"
    assert "restart" not in actions(c[0]) and "restart_and_reheat" not in actions(c[0])
    anyway = next(b for b in c[0]["buttons"] if b["action"] == "restart_anyway")
    assert anyway["confirm"] and anyway["style"] == "danger"
    assert "NOT restarted" in c[0]["body"]


def test_shutdown_mid_print_leads_with_restart_and_reheat():
    p = P(state="error", alerts=[{"id": "shutdown-incident", "kind": "printer_shutdown", "level": "error",
                                  "text": "SV08 Max shut down at layer 187."}])
    assert actions(O.cards_for(p)[0])[0] == "restart_and_reheat"


def test_the_hub_restarted_it_card():
    """The card comes from the shutdown-incident's "restarted for you" alert, whatever the incident's state.
    MUTATION: tie it back to `incident["state"] == "open"` and the idle printer has no card."""
    n = {"id": "auto-recovered-17", "kind": "auto_restarted", "level": "warn", "at": now_iso(),
         "text": "SV08 Max shut down and was restarted for you", "body": "The bed is being held at 60°C."}
    c = O.cards_for(P(state="idle", alerts=[n]), incident={"state": "closed"})
    assert c[0]["kind"] == "auto_restarted" and "held at 60°C" in c[0]["body"] and c[0]["alert_id"] == n["id"]
    assert actions(c[0])[0] == "plan_resume" and "dismiss" in actions(c[0])
    assert [b for b in c[0]["buttons"] if b["action"] == "dismiss"][0]["args"] == {"alert_id": n["id"]}
    assert O.cards_for(P(state="idle", alerts=[{**n, "live": False}])) == []      # dismissed: gone


def test_lost_mid_print_is_flagged_but_an_idle_printer_switched_off_is_not():
    """Settled question 2. MUTATION: make `Tracker.lost_mid_print` return True for any offline printer."""
    t = O.Tracker()
    old = now_iso(500)
    printing = P(pid="a", name="A", heard=now_iso(1))
    idle = P(pid="b", name="B", state="idle", heard=now_iso(1))
    O.build([printing, idle], now=time.time(), tracker=t)
    gone_a = P(pid="a", name="A", state="offline", online=False, heard=old)
    gone_b = P(pid="b", name="B", state="offline", online=False, heard=old)
    out = O.build([gone_a, gone_b], now=time.time(), tracker=t)
    rows = {r["id"]: r for r in out["printers"]}
    assert rows["a"]["group"] == "needs_you" and rows["a"]["cards"][0]["kind"] == "lost_mid_print"
    assert actions(rows["a"]["cards"][0])[0] == "find_again"
    assert rows["b"]["group"] == "off" and rows["b"]["cards"] == []
    assert out["verdict"]["headline"].startswith("1 needs you: A lost contact")
    assert "B is off." in out["verdict"]["detail"]


def test_verdict_sentences():
    n = time.time()
    fresh = now_iso(1)
    three = [P(pid="a", name="A", heard=fresh), P(pid="b", name="B", state="idle", heard=fresh),
             P(pid="c", name="C", state="idle", heard=fresh)]
    assert O.build(three, now=n)["verdict"]["headline"] == "All 3 printers are fine"
    assert O.build(three[:2], now=n)["verdict"]["headline"] == "Both printers are fine"
    assert O.build(three[:1], now=n)["verdict"]["headline"] == "Your printer is fine"
    off = P(pid="u", name="Snapmaker U1", state="offline", online=False, heard=None)
    paused = P(pid="h", name="Bambu H3C", state="paused", pause_reason={"kind": "runout", "text": "x"}, heard=fresh)
    v = O.build([paused, *three[:2]], now=n)["verdict"]
    assert v["headline"] == "1 needs you: Bambu H3C paused, filament ran out"
    assert v["detail"] == "The other 2 are fine." and v["first_printer"] == "h" and v["tone"] == "needs"
    # Two sentences, each with its full stop (the Mac showed "The other 4 are fine Prusa MK4 (shed) is off.").
    v = O.build([paused, *three[:2], off], now=n)["verdict"]
    assert v["detail"] == "The other 2 are fine. Snapmaker U1 is off."
    v = O.build([*three[:2], off], now=n)["verdict"]
    assert v["headline"] == "Both printers are fine" and v["detail"] == "Snapmaker U1 is off."


def test_worst_first_in_a_several_need_you_verdict():
    """MUTATION: sort needs by input order instead of `rank`."""
    fresh = now_iso(1)
    check = P(pid="s", name="SV08 Max", heard=fresh,
              alerts=[{"id": "plate-empty", "level": "error", "text": "The plate looks empty."}])
    paused = P(pid="h", name="H3C", state="paused", pause_reason={"kind": "runout", "text": "x"}, heard=fresh)
    v = O.build([check, paused], now=time.time())["verdict"]
    assert v["headline"] == "2 need you: H3C paused, filament ran out, SV08 Max check needed"


def test_stale_wins_over_fine_and_greys_only_that_printer():
    """MUTATION: drop the stale branch in `verdict` -- a printer unheard for a minute would read "fine"."""
    out = O.build([P(pid="a", name="A", heard=now_iso(45)), P(pid="b", name="B", state="idle", heard=now_iso(2))],
                  now=time.time())
    assert out["verdict"]["tone"] == "unknown"
    assert out["verdict"]["headline"] == "A isn't connecting"
    rows = {r["id"]: r for r in out["printers"]}
    assert rows["a"]["stale"] is True and rows["b"]["stale"] is False
    assert out["thresholds"] == {"amber_s": 20, "stale_s": 20, "lost_s": 120}


def four(*ages, **kw):
    names = ["Sovol SV08 Max", "Snapmaker U1", "Bambu H3C", "Bambu A1"]
    return [P(pid=n, name=n, state="idle", heard=now_iso(a), **kw) for n, a in zip(names, ages)]


def said(printers):
    v = O.build(printers, now=time.time())["verdict"]
    return v["headline"], v["detail"]


def test_under_twenty_seconds_is_fine_and_over_it_the_printer_is_named():
    """MUTATION: the old 30 s line (a 25 s printer reads "All 4 printers are fine"), or one under 19 s."""
    assert said(four(19, 1, 1, 1))[0] == "All 4 printers are fine"
    assert said(four(35.4, 1, 1, 1)) == ("SV08 Max isn't connecting", "Last heard 35 s ago. U1, H3C and A1 are up to date.")
    assert said(four(25.4, 1, 1, 1))[0] == "SV08 Max isn't connecting"
    assert said(four(35.4, 1, 1, 1)[:2]) == ("SV08 Max isn't connecting", "Last heard 35 s ago. U1 is up to date.")


def test_two_out_give_the_oldest_age_and_all_out_say_none():
    """MUTATION: name only the first, give the newest age, or name all four when all are out."""
    assert said(four(35.4, 1, 1, 50.4)) == ("SV08 Max and A1 aren't connecting",
                                            "Last heard 50 s ago. U1 and H3C are up to date.")
    assert said(four(35.4, 40.4, 45.4, 50.4)) == ("None of your printers are connecting", "Last heard 50 s ago.")
    # ONE printer in total is named, never "None of your printers". MUTATION: drop `len(counted) > 1`.
    one = [P(pid="h", name="Bambu H3C", state="idle", heard=now_iso(35.4))]
    assert said(one) == ("Bambu H3C isn't connecting", "Last heard 35 s ago.")


def test_needs_you_keeps_its_headline_and_names_who_is_not_connecting():
    """MUTATION: the needs branch ignores `stale` (and counts a silent printer among "fine" ones)."""
    printers = four(35.4, 1, 1, 1)
    printers[2] = P(pid="h", name="Bambu H3C", state="paused", pause_reason={"kind": "runout", "text": "x"}, heard=now_iso(1))
    assert said(printers) == ("1 needs you: Bambu H3C paused, filament ran out",
                              "The other 2 are fine. SV08 Max isn't connecting.")


def test_a_switched_off_printer_is_not_named_and_a_brief_drop_mid_print_is_not_either():
    """MUTATION: count group "off"; or drop the age test from `quiet_mid_print`."""
    printers = four(1, 1, 1)
    printers.append(P(pid="u", name="Bambu A1", state="offline", online=False, heard=now_iso(400)))
    assert said(printers)[0] == "All 3 printers are fine"
    t = O.Tracker()
    O.build([P(pid="a", name="A", heard=now_iso(1))], now=time.time(), tracker=t)
    out = O.build([P(pid="a", name="A", state="offline", online=False, heard=now_iso(8))], now=time.time(), tracker=t)
    assert out["printers"][0]["stale"] is False and out["verdict"]["tone"] == "fine"


def test_kill_switch_card_says_how_and_is_not_a_switch():
    out = O.build([], now=time.time(), kill_switch=True)
    assert out["cards"][0]["kind"] == "kill_switch"
    assert actions(out["cards"][0]) == ["kill_switch_help"]


def test_resolved_notes_and_info_never_make_a_card():
    p = P(alerts=[{"id": "x", "level": "info", "text": "M117 hello"},
                  {"id": "y", "level": "warn", "text": "old", "resolved_at": "2026-11-15T00:00:00Z", "live": False}])
    assert O.cards_for(p) == []
    assert O.group_of(p, []) == "on_track"


# ---------------------------------------------------------------------------------------------------- the route
async def test_overview_route_serves_heard_at_and_cards_and_sends_nothing(hub_client):
    c, drivers = hub_client
    r = await c.get("/v1/overview", headers=c.h)
    assert r.status == 200, await r.text()
    body = await r.json()
    assert set(body) >= {"at", "thresholds", "verdict", "printers", "cards"}
    assert body["printers"], body
    for row in body["printers"]:
        assert row["heard_at"], row
    ps = await (await c.get("/v1/printers", headers=c.h)).json()
    assert all(p.get("heard_at") for p in ps if p.get("online"))
    assert all(not getattr(d, "sent", []) for d in drivers.values()), "an overview read must send nothing"


@pytest.fixture
async def hub_client(hub):
    yield hub, hub.drv


from test_queue import hub  # noqa: E402,F401 - the fixture is used by name


def test_a_printer_gone_quiet_mid_print_is_stale_not_off_for_the_first_two_minutes():
    """Independent review. MUTATION: drop `quiet_mid_print` -> "A is off." while it was printing."""
    t = O.Tracker()
    O.build([P(pid="a", name="A", heard=now_iso(1))], now=time.time(), tracker=t)
    out = O.build([P(pid="a", name="A", state="offline", online=False, heard=now_iso(50))], now=time.time(), tracker=t)
    row = out["printers"][0]
    assert row["group"] != "off" and row["stale"] is True and row["cards"] == []
    assert out["verdict"]["tone"] == "unknown" and "is off" not in (out["verdict"]["detail"] or "")


def test_a_card_time_is_iso_text_even_when_the_pause_reason_has_an_epoch():
    """`pause_reason.at` is an epoch number and went out as the card's `at` unchanged, which failed the Mac's
    whole overview read. MUTATION: send `at` as given in `_card`."""
    for kind in ("runout", "pause_command"):
        c = O.cards_for(P(state="paused", pause_reason={"kind": kind, "text": "x", "at": 1794909600}))
        assert c[0]["at"] == "2026-11-17T10:00:00Z", c[0]["at"]
    c = O.cards_for(P(state="paused", pause_reason={"kind": "app", "text": "x", "at": "2026-11-17T09:00:00Z"}))
    assert c[0]["at"] == "2026-11-17T09:00:00Z"
    c = O.cards_for(P(state="paused", pause_reason={"kind": "app", "text": "x", "at": None}))
    assert c[0]["at"] is None


def test_an_error_card_never_speaks_for_the_notifications_condition():
    """Mac sweep: the A1's error cleared, its card then read "stopped with an error" with the hub's "notifications are
    not reaching your phone" text as the reason and a Clear for it. MUTATION: drop the push-trouble filter in the
    error branch of `cards_for`."""
    push = {"id": "push-trouble", "level": "warn", "text": "Print notifications are not reaching your phone"}
    p = P(pid="a1", name="Bambu A1", state="error", capabilities=[], alerts=[push])
    c = O.cards_for(p)
    assert [x["kind"] for x in c] == ["error"]
    assert c[0]["body"] is None and c[0]["alert_id"] is None
    assert "clear" not in actions(c[0]) and "dealt_with" in actions(c[0])
    err = {"id": "print-error-0500C010", "level": "error", "text": "The printer reported an error."}
    c = O.cards_for(P(pid="a1", name="Bambu A1", state="error", capabilities=[], alerts=[push, err]))
    assert c[0]["alert_id"] == "print-error-0500C010" and "clear" in actions(c[0])
