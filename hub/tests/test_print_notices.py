"""The producer: when the phone is told, what it is told, and what happens when the telling fails.

`push.py` is the sender and has its own tests. Nothing here sends: `PushSender` is replaced by a
fake, so every test runs with no Keychain, no network and no Apple.

The one that matters most is `test_a_print_finishing_reaches_the_phone`. Before this module the
hub detected a print finishing (for the print Ledger) and told nobody: registration worked, storage
worked, and `devices()` had no production caller at all.
"""
from __future__ import annotations

import re

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from printerpilot_hub import print_notices as pn
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.push import PushError, Sent
from printerpilot_hub.state import CONDITION_RETRY_GAP_S, CONNECTION_GRACE_S, HubState

REPO = Path(__file__).resolve().parents[2]

# A sentinel for "this print has NO finish time", so it is distinguishable from "use the
# helper's default". They used to be the same value (`None`), which is why `eta=None` read as
# both.
NO_ETA = object()


class FakeSender:
    """Stands in for `PushSender`, with the same contract: one `Sent` per device including
    failures, `[]` for nobody, and `missing_reason()` to explain an empty list."""

    def __init__(self, state, *, devices=("PHONE",), results=None, activity_results=None,
                 missing=None, raises=None):
        self.state = state
        self._devices = list(devices)
        self._results = list(results) if results else None
        self._activity_results = list(activity_results) if activity_results else None
        self._missing = missing
        self._raises = raises
        self.alerts: list[dict] = []
        self.activities: list[dict] = []

    def missing_reason(self):
        return self._missing

    async def send(self, *, event, title, body, data=None, collapse_id=None, category=None):
        if self._raises:
            raise PushError(self._raises)
        if not self.state.push_allowed(event):
            return []
        self.alerts.append({"event": event, "title": title, "body": body, "data": data or {},
                            "collapse_id": collapse_id, "category": category})
        if self._results is not None:
            return self._results
        return [Sent(token=d, ok=True, status=200) for d in self._devices]

    async def send_live_activity(self, *, activity_token, content_state, ending=False,
                                 stale_after_s=None, dismiss_after_s=None, alert=None, urgent=False):
        if self._raises:
            raise PushError(self._raises)
        self.activities.append({"token": activity_token, "content_state": content_state,
                                "ending": ending, "stale_after_s": stale_after_s,
                                "dismiss_after_s": dismiss_after_s, "alert": alert, "urgent": urgent})
        if self._activity_results is not None:
            return self._activity_results.pop(0)
        return Sent(token=activity_token, ok=True, status=200)


@pytest.fixture
def state(tmp_path) -> HubState:
    return HubState(path=tmp_path / "hub_state.json")


def in_hours(h: float) -> str:
    """A finish time `h` hours from NOW, as the driver would report it.

    NOT A FIXED DATE, AND THE DIFFERENCE IS NOT COSMETIC. This helper's default used to be the literal
    `2024-11-15T21:40:00Z`, which was in the future when it was written and is in the past now. The hub
    REFUSES a finish time that has already gone -- the same refusal `EtaInfo.printEta` makes in the app
    -- so a fixture pinned to a date that has passed started exercising the refusal path in every test
    that only wanted an ordinary running print. Three tests changed meaning silently on a calendar
    boundary. Anything that needs a live finish time asks for one relative to the clock.
    """
    return datetime.fromtimestamp(time.time() + h * 3600, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def printer(pid="sv08", name="SV08 Max", st="printing", file="bracket.gcode", progress=0.63,
            eta=None, confidence=0.9, layer=412, total=655):
    job = None
    if file is not None:
        # `eta=None` means "the usual case, a few hours out"; pass `eta=NO_ETA` for a print with no
        # finish time at all, which is a different thing and used to be spelled the same way.
        job = {"file": file, "progress": progress, "layer": layer, "total_layers": total,
               "eta_at": None if eta is NO_ETA else (eta if eta is not None else in_hours(3)),
               "eta_confidence": confidence}
    return {"id": pid, "name": name, "colour": "#F28C2E", "state": st, "job": job}



def _provider(printers):
    """A stand-in for `PrinterManager.printers`."""
    async def _read():
        return list(printers)
    return _read

# ---- the acceptance test -----------------------------------------------------------------------


async def test_a_print_finishing_reaches_the_phone(tmp_path):
    """THE ONE THIS IS JUDGED ON, as far as it can be judged without Apple.

    The BUZZ for a finished print is the recorder's own `_ask_how_it_went` -- the print-finished
    notification with the "how was it?" prompt attached -- so this drives the REAL `_ledger_step`
    and asserts the push was queued for the sender with the right event. What it does NOT prove is
    Apple accepting it, which needs a signing key.
    """
    fired = Fired()
    rec = recorder_with(tmp_path, fired)
    _step(rec, printer(st="printing"))
    _step(rec, printer(st="printing"))
    _step(rec, printer(st="complete"), active=False)

    queued = rec._ask_pushes
    assert queued, "a finished print queued no notification at all"
    assert queued[-1]["event"] == "print_complete"
    # And this producer was told, so it can end the tile.
    assert fired.names[-1] == "print_complete"


async def test_the_words_for_a_finish_name_the_print_and_what_to_do(state):
    """The producer still owns the wording, which the tile uses even when the banner is the
    recorder's. Kept as its own test because it is the customer-facing half."""
    title, body = pn.words(printer(st="complete"), "print_complete")
    assert title == "Print finished"
    assert "bracket.gcode" in body, "which print finished"
    assert "SV08 Max" in body, "which printer"
    assert "Take the plate off" in body, "and what to do about it"


async def test_a_finished_print_gets_ONE_buzz_not_two(state):
    """The recorder's `_ask_how_it_went` already sends the print-finished notification with the
    "how was it?" prompt attached. `recorder.PUSH_EVENT`'s comment is explicit: whoever adds a plain
    "your print finished" push must send ONE notification, not a second beside it. So this producer
    must end the TILE for a terminal event and raise no banner of its own."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.register_activity("sv08", "ACTIVITY")
    sender = FakeSender(state)
    for event in ("print_complete", "print_error", "print_cancelled"):
        await PrintNotices(state, sender).announce(printer(st="complete"), event)
        state.register_activity("sv08", "ACTIVITY")   # a terminal tile drops its own token
    assert sender.alerts == [], f"a second buzz per print: {[a['event'] for a in sender.alerts]}"
    assert len(sender.activities) == 3, "but the tile must still be ended, which nothing else does"
    assert all(a["ending"] for a in sender.activities)


async def test_pause_and_resume_are_ours_alone_and_do_buzz(state):
    """`recorder.PUSH_EVENT` covers only the three terminal states, so nothing else tells the phone
    a print paused -- which is the one a customer most needs to know about mid-print."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    n = PrintNotices(state, sender)
    await n.announce(printer(st="paused"), "print_paused")
    await n.announce(printer(st="printing"), "print_resumed")
    assert [a["event"] for a in sender.alerts] == ["print_paused", "print_resumed"]


async def test_a_switched_off_event_is_not_sent_and_is_not_a_failure(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.set_prefs({"events": {"print_complete": False}})
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce(printer(st="complete"), "print_complete")
    assert sender.alerts == []
    assert state.push_failures() == [], "the customer's own setting is not an incident"


async def test_an_alert_with_nowhere_to_go_is_recorded_as_a_failure(state):
    """Silence here would be indistinguishable from delivery."""
    sender = FakeSender(state, devices=(), results=[],
                        missing="No phone has registered for notifications yet.")
    await PrintNotices(state, sender).announce(printer(st="paused"), "print_paused")
    fails = state.push_failures()
    assert len(fails) == 1
    assert fails[0]["kind"] == "no_recipients"
    assert "registered" in fails[0]["detail"]


async def test_a_refused_send_is_recorded_and_never_counted_as_delivered(state, caplog):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state, results=[Sent(token="PHONE", ok=False, status=503,
                                             detail="ServiceUnavailable")])
    with caplog.at_level("ERROR"):
        await PrintNotices(state, sender).announce(printer(st="paused"), "print_paused")
    fails = state.push_failures()
    assert len(fails) == 1
    assert fails[0]["event"] == "print_paused"
    assert "ServiceUnavailable" in fails[0]["detail"]
    assert "NOT delivered" in caplog.text


async def test_one_phone_failing_while_another_got_it_is_not_logged_as_not_delivered(state, caplog):
    """MUTATION: log.error unconditionally in `_failed`. That is the line: the hub said a finished print
    reached nobody while `push_sent` held a 200 for the live phone. The failure stays LOGGED (warning, and
    in push_failures) but must not claim nobody was told. And when NOBODY got it, it must still be loud."""
    state.register_device("STALE", "com.owlkaltd.printerpilot")
    state.register_device("LIVE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state, results=[Sent(token="STALE", ok=False, status=400, detail="BadDeviceToken"),
                                        Sent(token="LIVE", ok=True, status=200)])
    with caplog.at_level("WARNING"):
        await PrintNotices(state, sender).announce(printer(st="paused"), "print_paused")
    assert "NOT delivered" not in caplog.text
    assert "BadDeviceToken" in caplog.text and len(state.push_failures()) == 1
    assert state.push_trouble() is None
    caplog.clear()
    sender2 = FakeSender(state, results=[Sent(token="STALE", ok=False, status=400, detail="BadDeviceToken"),
                                         Sent(token="LIVE", ok=False, status=503, detail="ServiceUnavailable")])
    with caplog.at_level("WARNING"):
        await PrintNotices(state, sender2).announce(printer(st="paused"), "print_paused")
    assert caplog.text.count("NOT delivered") == 2 and state.push_trouble() is not None


async def test_a_phone_that_is_gone_is_not_a_lost_alert(state):
    """Apple says the token is dead and the sender has already dropped it. There is no longer
    anyone to deliver to, so this is not a delivery failure."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state, results=[Sent(token="PHONE", ok=False, status=410,
                                             detail="Unregistered", dropped=True)])
    await PrintNotices(state, sender).announce(printer(st="complete"), "print_complete")
    assert state.push_failures() == []


async def test_the_sender_being_unconfigured_is_reported_once_and_not_as_a_crash(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state, raises="Notifications are not set up on this Mac yet.")
    await PrintNotices(state, sender).announce(printer(st="paused"), "print_paused")
    fails = state.push_failures()
    assert fails and "not set up" in fails[0]["detail"]


# ---- the words ---------------------------------------------------------------------------------


@pytest.mark.parametrize("event,title", [("print_complete", "Print finished"),
                                         ("print_error", "Print failed"),
                                         ("print_cancelled", "Print cancelled"),
                                         ("print_paused", "Print paused"),
                                         ("print_resumed", "Print resumed"),
                                         ("print_started", "Print started")])
def test_every_event_has_words_naming_the_file_and_the_printer(event, title):
    t, body = pn.words(printer(), event)
    assert t == title
    assert "bracket.gcode" in body
    assert "SV08 Max" in body


def test_the_words_still_read_properly_with_no_file_name():
    _, body = pn.words(printer(file=None), "print_complete")
    assert body.startswith("SV08 Max is done")
    assert "None" not in body


def test_the_terminal_events_say_what_to_do_about_it():
    for event in ("print_complete", "print_error", "print_cancelled"):
        _, body = pn.words(printer(), event)
        assert body.rstrip().endswith("."), body
        assert len(body.split(".")) >= 3, f"{event} says what happened but not what to do: {body}"


# ---- which switch governs a driver alert -------------------------------------------------------


@pytest.mark.parametrize("alert,event", [
    ({"id": "offline", "level": "warn"}, "connection_lost"),
    ({"id": "driver-error", "level": "error"}, "connection_lost"),
    ({"id": "a-1", "level": "error"}, "print_error"),
    ({"id": "a-1", "level": "warn"}, "alert"),
])
def test_an_alert_is_filed_by_its_id_prefix_not_its_wording(alert, event):
    assert pn.event_for_alert(alert) == event


async def test_an_unknown_event_is_sent_rather_than_dropped(state):
    """`push_allowed` fails towards telling him, and the producer honours that."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    await PrintNotices(state, sender).notify_alert(
        printer(), {"id": "a-9", "level": "warn", "text": "bed levelling needed"})
    assert len(sender.alerts) == 1
    assert sender.alerts[0]["data"]["alert_id"] == "sv08|a-9", (
        "the app de-dupes its own local banner against this")


async def test_an_offline_alert_rides_on_the_connection_switch(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.set_prefs({"events": {"connection": False}})
    sender = FakeSender(state)
    await PrintNotices(state, sender).notify_alert(
        printer(), {"id": "offline", "level": "warn", "text": "not answering"})
    assert sender.alerts == []


# ---- the lock-screen tile ----------------------------------------------------------------------


async def test_the_tile_goes_to_the_activity_token_and_not_the_device_token(state):
    """USING THE DEVICE TOKEN GIVES A TILE THAT NEVER UPDATES AND NO ERROR ANYWHERE."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.register_activity("sv08", "ACTIVITY")
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce(printer(), "print_paused")
    assert len(sender.activities) == 1
    assert sender.activities[0]["token"] == "ACTIVITY"


async def test_an_update_passes_a_real_stale_window_so_the_tile_can_look_stale(state):
    """Past `stale_after_s` iOS dims the tile. For a print ETA that is the whole difference between
    honest and confidently wrong, and it is passed rather than defaulted."""
    state.register_activity("sv08", "ACTIVITY")
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce(printer(), "print_paused")
    assert sender.activities[0]["stale_after_s"] == pn.STALE_AFTER_S
    assert sender.activities[0]["ending"] is False
    assert sender.activities[0]["dismiss_after_s"] is None


async def test_a_terminal_event_ends_the_tile_lets_it_linger_and_drops_the_token(state):
    state.register_activity("sv08", "ACTIVITY")
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce(printer(st="complete"), "print_complete")
    act = sender.activities[0]
    assert act["ending"] is True
    assert act["dismiss_after_s"] == pn.LINGER_AFTER_S
    assert act["stale_after_s"] is None, "an ended card must not also be dimmed"
    assert act["alert"] is not None, "a finished print is worth a banner on the card"
    assert state.activity_tokens("sv08") == [], "the token dies with the activity"


async def test_no_activity_running_is_not_a_failure(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce(printer(), "print_paused")
    assert sender.activities == []
    assert state.push_failures() == [], "no card on the lock screen is not an incident"


async def test_a_new_print_replaces_the_old_activity_token(state):
    state.register_activity("sv08", "FIRST")
    state.register_activity("sv08", "SECOND")
    assert state.activity_tokens("sv08") == ["SECOND"]
    state.register_activity("u1", "OTHER")
    assert state.activity_tokens("sv08") == ["SECOND"], "one printer must not evict another's"


# ---- the contract with the app -----------------------------------------------------------------


def _swift(*names: str) -> str:
    return "".join((REPO / "PrinterPilot" / "Shared" / n).read_text(encoding="utf-8") for n in names)


def test_dates_in_the_content_state_are_numbers_not_iso_strings():
    """ActivityKit decodes `content-state` expecting a numeric Date. An ISO string makes the whole
    update fail to decode ON THE PHONE, with nothing said on the hub -- it looks like it worked."""
    encoded = pn.content_state(printer(), now=1_767_000_000)
    assert isinstance(encoded["updatedAt"], (int, float))
    assert isinstance(encoded["prints"][0]["eta"]["at"], (int, float))
    assert "T" not in json.dumps(encoded), f"an ISO date survived: {encoded}"
    # And a datetime handed in directly is converted too, not stringified.
    assert isinstance(pn._encode({"d": datetime(2024, 11, 14, tzinfo=timezone.utc)})["d"], float)


def test_pushed_dates_are_counted_from_2001_as_the_phones_decoder_reads_them():
    """THE LOCK SCREEN SAID "done Sun 09:17" FOR A PRINT ENDING WED 09:16.

    ActivityKit decodes `content-state` with a plain `JSONDecoder`, whose default `Date` strategy reads
    a number as seconds since 2001-01-01. The hub sent seconds since 1970, so every pushed finish time
    landed 31 years late -- same clock time, different weekday. `PrintIslandTests` decodes this very
    shape with the Swift decoder and checks it gets the hub's instant back.

    MUTATION: `_apple_seconds` -> `return epoch_s` (the old encoding)."""
    # In the future relative to the real clock, or the past-finish refusal drops it.
    eta = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(hours=12)
    now = 1_792_528_219.0
    reference = datetime(2001, 1, 1, tzinfo=timezone.utc).timestamp()
    for encoded in (pn.content_state(printer(eta=eta), now=now),
                    pn.fleet_content_state([printer(eta=eta)], now=now)):
        assert encoded["prints"][0]["eta"]["at"] == eta.timestamp() - reference
        assert encoded["updatedAt"] == now - reference
    assert pn.APPLE_REFERENCE_OFFSET_S == reference, "Foundation's 1970-to-2001 interval"


def test_the_pushed_content_state_matches_the_swift_type():
    """One wrong key and the update is dropped on the phone with no error to find, so the Python
    payload's keys are checked against the Swift source that has to decode them."""
    swift = _swift("PrintSnapshot.swift", "PrintActivityAttributes.swift")
    state_doc = pn.content_state(printer())
    for key in state_doc:
        assert f"var {key}:" in swift, f"ContentState has no `{key}` -- the update would be dropped"
    for key in state_doc["prints"][0]:
        assert f"var {key}:" in swift, f"PrintSnapshot has no `{key}` -- the update would be dropped"
    for key in state_doc["prints"][0]["eta"]:
        assert f"var {key}:" in swift, f"PrintEta has no `{key}`"


def test_every_enum_string_the_hub_sends_is_a_case_the_app_has():
    swift = _swift("PrintSnapshot.swift")
    for quality in ("exact", "rough", "estimating", "finishing"):
        assert f"case {quality}" in swift, f"PrintEtaQuality has no `{quality}`"
    for outcome in pn.OUTCOME_FOR_EVENT.values():
        assert f"case {outcome}" in swift, f"PrintActivityOutcome has no `{outcome}`"
    labels = (REPO / "PrinterPilot" / "Hub" / "HubModels.swift").read_text(encoding="utf-8")
    body = labels[labels.index("var label: String {", labels.index("enum PrinterState")):]
    body = body[:body.index("\n    }\n")]
    app = {}
    for cases, word in re.findall(r"case ([.\w, ]+): return \"([^\"]+)\"", body):
        for c in cases.split(","):
            app[c.strip().lstrip(".")] = word
    # The hub's word for each state is the app's word for it, per state, not merely some word the app has.
    # "Done"/"Idle"/"Cancelled" became one "Ready" in #384 (56e7c697); the hub kept the old words until this pin.
    assert set(app) == {"idle", "printing", "paused", "complete", "cancelled", "error", "offline", "unknown"}, app
    for st, word in app.items():
        assert pn.state_label({"state": st}) == word, f"the hub labels {st!r} {pn.state_label({'state': st})!r}, the app {word!r}"


def test_the_confidence_threshold_is_the_apps_own():
    app = (REPO / "PrinterPilot" / "Features" / "Shared" / "StatusLogic.swift").read_text(encoding="utf-8")
    assert "n >= 0.75" in app, "the app's high-confidence threshold moved; move the hub's with it"
    assert pn.eta_quality({"eta_confidence": 0.75}) == "exact"
    assert pn.eta_quality({"eta_confidence": 0.74}) == "rough"
    assert pn.eta_quality({"eta_confidence": "high"}) == "exact"
    assert pn.eta_quality({}) == "rough", "unknown quality must not read as high quality"


def test_the_stale_and_linger_windows_match_the_apps():
    """Two different numbers would mean a tile behaved differently depending on whether the app
    happened to be running when the print changed."""
    board = (REPO / "PrinterPilot" / "Shared" / "PrintBoard.swift").read_text(encoding="utf-8")
    controller = (REPO / "PrinterPilot" / "Hub" / "PrintActivityController.swift").read_text(encoding="utf-8")
    assert "staleAfter: TimeInterval = 15 * 60" in board
    assert "terminalLinger: TimeInterval = 30 * 60" in controller
    assert pn.STALE_AFTER_S == 15 * 60
    assert pn.LINGER_AFTER_S == 30 * 60


def test_a_terminal_card_drops_the_eta_and_pins_the_progress_like_the_app_does():
    done = pn.content_state(printer(st="complete", progress=0.97), "print_complete")
    assert done["prints"][0]["progress"] == 1.0
    assert done["prints"][0]["eta"]["at"] is None, "a dead print has no finish time"
    assert done["prints"][0]["eta"]["quality"] == "estimating"
    assert done["prints"][0]["outcome"] == "finished"

    failed = pn.content_state(printer(st="error", progress=0.34), "print_error")
    assert failed["prints"][0]["progress"] == 0.34, "'failed at 100%' is wrong"
    assert failed["prints"][0]["outcome"] == "failed"


def test_a_print_with_no_estimate_carries_no_number():
    """So a push can never put a finish time in the past on a tile -- the bug the user caught."""
    s = pn.content_state(printer(eta=NO_ETA))
    assert s["prints"][0]["eta"] == {"quality": "estimating", "at": None}


def test_a_finish_time_that_has_already_gone_is_refused_and_carries_no_number():
    """THE DOCSTRING ABOVE WAS ONLY TRUE OF A TERMINAL PUSH UNTIL.

    A routine update carried `eta_at` straight through, so a print past its estimate pushed a clock time
    that had already gone -- the fault the user caught once before, the U1 showing a finish time eleven
    minutes ago at 0.5 % done. It got worse with the fleet tile, because rows are sorted by finish time: a
    past estimate sorts FIRST and became the print the compact pair named.

    Same two answers as `EtaInfo.printEta`, same threshold: nearly done means finishing, early means
    estimating, and neither carries a number.

    MUTATION: drop the `past` branch in `_snapshot`."""
    early = pn.content_state(printer(eta=in_hours(-1), progress=0.05))
    assert early["prints"][0]["eta"] == {"quality": "estimating", "at": None}

    nearly = pn.content_state(printer(eta=in_hours(-1), progress=0.99))
    assert nearly["prints"][0]["eta"] == {"quality": "finishing", "at": None}


async def test_a_print_past_its_estimate_does_not_sort_to_the_front_of_the_fleet(state):
    """It has the earliest timestamp, so a raw sort puts it first -- and then the Dynamic Island
    names it and shows a time the row itself has refused to print.

    MUTATION: `_finish_ts` -> `_epoch(job["eta_at"])` with no past check."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    fleet = [printer(pid="stale", eta=in_hours(-2), progress=0.4),
             printer(pid="sv08", eta=in_hours(3))]
    sender = FakeSender(state)
    await PrintNotices(state, sender, printers=_provider(fleet)).announce(fleet[1], "print_paused")
    cs = _fleet_only(sender)[0]["content_state"]
    assert [p["printerId"] for p in cs["prints"]] == ["sv08", "stale"]
    assert cs["prints"][1]["eta"]["at"] is None, "the stale time must not be carried either"


# ---- the recorder hook -------------------------------------------------------------------------


def test_the_hook_does_not_block_the_tick_and_does_not_raise_without_a_loop(state):
    """`Recorder._ledger_step` is synchronous and must not wait on Apple."""
    notices = PrintNotices(state, FakeSender(state))
    notices.on_print_event(printer(st="complete"), "print_complete")   # no running loop
    assert state.push_failures() == []


async def test_the_hook_schedules_the_send_and_keeps_a_reference_to_it(state):
    """A task with no strong reference can be collected mid-flight and the push would vanish with
    no error -- the exact silent loss this subsystem exists to prevent."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    notices.on_print_event(printer(st="paused"), "print_paused")
    assert notices._inflight, "the task was not held"
    await asyncio.gather(*list(notices._inflight))
    assert len(sender.alerts) == 1
    assert not notices._inflight, "a finished task must be released"


def test_the_recorder_accepts_the_hook():
    import inspect

    from printerpilot_hub.recorder import Recorder
    assert "on_print_event" in inspect.signature(Recorder.__init__).parameters


# ---- health ------------------------------------------------------------------------------------


def test_health_says_plainly_when_pushes_are_not_set_up(state):
    sender = FakeSender(state, missing="Notifications are not set up on this Mac yet.")
    h = PrintNotices(state, sender).health()
    assert h["configured"] is False
    assert "not set up" in h["detail"]


def test_health_reports_the_last_failure_and_the_counts(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.register_activity("sv08", "ACTIVITY")
    state.record_push_failure("alert", "APNs 503 ServiceUnavailable", event="print_complete")
    h = PrintNotices(state, FakeSender(state)).health()
    assert h["configured"] is True
    assert h["devices"] == 1
    assert h["live_activities"] == 1
    assert h["recent_failures"] == 1
    assert h["last_failure"]["event"] == "print_complete"


def test_the_failure_record_is_bounded(state):
    for i in range(60):
        state.record_push_failure("alert", f"failure {i}")
    assert len(state.push_failures()) == 20


# ---- the transitions, driving the REAL recorder -------------------------------------------------
#
# These call `_ledger_step` directly, which is the method the tick calls and the only place the
# transitions are detected. A mock of the recorder would prove nothing about the thing that fires.


class Fired:
    """Collects what the recorder announced."""

    def __init__(self):
        self.events: list[tuple[str, str]] = []

    def __call__(self, printer, event):
        self.events.append((printer.get("id"), event))

    @property
    def names(self):
        return [e for _, e in self.events]


def recorder_with(tmp_path, fired):
    from printerpilot_hub.ledger import Ledger
    from printerpilot_hub.recorder import Recorder, RecordingStore

    tmp_path.mkdir(parents=True, exist_ok=True)
    store = RecordingStore(root=tmp_path / "rec", db_path=tmp_path / "rec.db")

    async def sources():
        return []

    async def snap(cid):
        return b""

    # `asks` is REAL, not a stub: the print-finished buzz is queued by `_ask_how_it_went`, which
    # returns early without an AskStore, so a stub would make the acceptance test vacuous.
    from printerpilot_hub.howwasit import AskStore
    return Recorder(store, sources, snap, ledger=Ledger(tmp_path / "ledger.db"),
                    on_print_event=fired, asks=AskStore(tmp_path / "asks.db"))


def _step(rec, p, *, active=None, now=None, observed_from="start"):
    from datetime import datetime, timezone
    active = (p["state"] in ("printing", "paused")) if active is None else active
    rec._ledger_step(p, active, None, now or datetime(2025, 8, 17, 20, 0, tzinfo=timezone.utc),
                     observed_from=observed_from)


async def test_a_print_starting_and_finishing_is_announced_once_each(tmp_path):
    fired = Fired()
    rec = recorder_with(tmp_path, fired)
    _step(rec, printer(st="printing"))
    _step(rec, printer(st="printing"))
    _step(rec, printer(st="complete"))
    assert fired.names == ["print_started", "print_complete"]


async def test_a_printer_going_offline_mid_print_is_not_announced_as_a_failure(tmp_path):
    """THE REVIEWER CAUGHT THIS. A Wi-Fi blip or a printer reboot reaches the end branch with `st`
    of "offline" or "idle", because `active` is false -- and the print is usually still running.
    It was announced as "Print failed ... stopped", the lock-screen tile was ended with outcome
    `failed` and its push token dropped, while the printer carried on printing. The
    `connection_lost` alert fires on the same tick, so the owner got two pushes that contradicted
    each other."""
    for dead_state in ("offline", "idle", "unknown"):
        fired = Fired()
        rec = recorder_with(tmp_path / dead_state, fired)
        _step(rec, printer(st="printing"))
        _step(rec, printer(st=dead_state), active=False)
        assert fired.names == ["print_started"], (
            f"{dead_state} announced {fired.names[1:]}; an end the hub cannot vouch for must be unsaid")


async def test_a_back_to_back_print_is_not_announced_as_a_failure(tmp_path):
    """A second print beginning on the same tick reaches the end branch with `st == "printing"`,
    because the NEW print's state is what is in the payload. The default of `print_error` turned a
    clean finish into a failure."""
    fired = Fired()
    rec = recorder_with(tmp_path, fired)
    _step(rec, printer(st="printing", file="first.gcode"))
    _step(rec, printer(st="printing", file="second.gcode"))
    # The exact list, not just the absence of a failure: the first print's end is announced as
    # NOTHING (its state is the new print's "printing", which the hub cannot vouch for as an end)
    # and the new print's start still fires. Quiet is the right trade against a false "Print failed".
    assert fired.names == ["print_started", "print_started"], fired.names


@pytest.mark.parametrize("st,event", [("complete", "print_complete"), ("error", "print_error"),
                                      ("cancelled", "print_cancelled")])
async def test_every_state_the_printer_itself_reports_is_announced(tmp_path, st, event):
    fired = Fired()
    rec = recorder_with(tmp_path / st, fired)
    _step(rec, printer(st="printing"))
    _step(rec, printer(st=st), active=False)
    assert fired.names == ["print_started", event]


async def test_a_long_pause_is_one_banner_not_one_per_tick(tmp_path):
    fired = Fired()
    rec = recorder_with(tmp_path, fired)
    _step(rec, printer(st="printing"))
    _step(rec, printer(st="printing"))
    for _ in range(10):
        _step(rec, printer(st="paused"))
    _step(rec, printer(st="printing"))
    assert fired.names == ["print_started", "print_paused", "print_resumed"]


async def test_a_hub_restart_mid_print_announces_nothing(tmp_path):
    """`observed_from` is "mid_print" when the hub joined a print already running, which is every
    restart during a print. "Print started" for a print begun hours ago is a lie with a timestamp
    on it, and the pause check had no previous observation so it announced a pause as well."""
    fired = Fired()
    rec = recorder_with(tmp_path, fired)
    _step(rec, printer(st="paused"), observed_from="mid_print")
    assert fired.names == [], f"a restart announced {fired.names}"


async def test_a_print_that_ends_while_paused_does_not_announce_a_resume(tmp_path):
    fired = Fired()
    rec = recorder_with(tmp_path, fired)
    _step(rec, printer(st="printing"))
    _step(rec, printer(st="printing"))
    _step(rec, printer(st="paused"))
    _step(rec, printer(st="cancelled"), active=False)
    assert fired.names == ["print_started", "print_paused", "print_cancelled"]
    assert "print_resumed" not in fired.names


async def test_a_listener_that_throws_does_not_stop_the_recorder(tmp_path):
    """Same contract as `_ledger_step` itself: a push problem must not touch recording or printing."""
    def boom(printer, event):
        raise RuntimeError("listener is broken")

    rec = recorder_with(tmp_path, boom)
    _step(rec, printer(st="printing"))          # must not raise
    _step(rec, printer(st="complete"), active=False)
    assert rec.ledger.live_attempt("sv08") is None, "the ledger still finished the attempt"


# ---- the FLEET tile ----------------------------------------------------------------------------
#
# The app runs ONE Live Activity carrying every running print, because iOS draws the Dynamic Island's compact
# presentation only when a single activity is active -- with one per print the user's three prints could never
# produce it, which is what he reported. The hub's half of that is here: a push that carried ONE print would
# overwrite the tile with a single row on the first state change, putting the bug straight back, and doing it
# only when the app was closed.


def _fleet_only(sender):
    """The pushes that went to the fleet token."""
    return [a for a in sender.activities if a["token"] == "FLEET"]


async def test_the_fleet_tile_is_pushed_every_running_print_not_just_the_one_that_changed(state):
    """MUTATION: `_tile` -> send `content_state(printer, ...)` to the fleet token."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    fleet = [printer(pid="sv08", eta=in_hours(4)),
             printer(pid="u1", name="Snapmaker U1", eta=in_hours(2)),
             printer(pid="a1", name="Bambu A1", st="idle", file=None)]
    sender = FakeSender(state)
    await PrintNotices(state, sender, printers=_provider(fleet)).announce(fleet[0], "print_paused")

    pushes = _fleet_only(sender)
    assert len(pushes) == 1
    cs = pushes[0]["content_state"]
    assert [p["printerId"] for p in cs["prints"]] == ["u1", "sv08"], "soonest finish first"
    assert cs["runningCount"] == 2
    assert cs["printerCount"] == 3, "every printer he has, so the Island can say 2/3"


async def test_a_print_with_no_finish_time_is_carried_last_and_never_dropped(state):
    """Dropping one would hide a running printer; putting it first would claim it is imminent."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    fleet = [printer(pid="noeta", eta=NO_ETA, confidence=None),
             printer(pid="sv08", eta=in_hours(4))]
    sender = FakeSender(state)
    await PrintNotices(state, sender, printers=_provider(fleet)).announce(fleet[1], "print_paused")
    cs = _fleet_only(sender)[0]["content_state"]
    assert [p["printerId"] for p in cs["prints"]] == ["sv08", "noeta"]
    assert cs["runningCount"] == 2


async def test_the_row_cap_does_not_cap_the_count(state):
    """'8/10' while ten are running is a wrong count, and a wrong count is worse than none."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    fleet = [printer(pid=f"p{i}", eta=in_hours(i + 1)) for i in range(10)]
    sender = FakeSender(state)
    await PrintNotices(state, sender, printers=_provider(fleet)).announce(fleet[0], "print_paused")
    cs = _fleet_only(sender)[0]["content_state"]
    assert len(cs["prints"]) == pn.FLEET_ROW_LIMIT
    assert cs["runningCount"] == 10
    # Eight full rows must stay inside APNs' 4 KB payload limit, with room for the `aps` envelope.
    assert len(json.dumps(cs).encode()) < 3_500, len(json.dumps(cs).encode())


async def test_one_print_finishing_does_not_end_a_fleet_tile_that_still_has_prints_on_it(state):
    """THE EXPENSIVE ONE. Ending the tile takes the still-running prints off his lock screen AND
    drops the push token with them, so the tile cannot come back until the app is opened.

    MUTATION: pass the caller's `ending` to the fleet push instead of `fleet_ending`."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    done = printer(pid="sv08", st="complete")
    fleet = [done, printer(pid="u1", name="Snapmaker U1", eta=in_hours(5))]
    sender = FakeSender(state)
    await PrintNotices(state, sender, printers=_provider(fleet)).announce(done, "print_complete")

    push = _fleet_only(sender)[0]
    assert push["ending"] is False, "a finish is not the end of the tile while another print runs"
    assert state.activity_tokens(HubState.FLEET_ACTIVITY_ID) == ["FLEET"], "the token was dropped"
    # The finished print keeps its row for this one push, carrying its outcome, so it does not
    # simply vanish on the very push that announces it.
    rows = {p["printerId"]: p for p in push["content_state"]["prints"]}
    # The ended print has a ROW but is not counted as running: "2/2" above a row reading "Done"
    # would be a count contradicting the thing beside it, and with the app closed the next
    # transition could be hours away.
    assert push["content_state"]["runningCount"] == 1
    assert rows["sv08"]["outcome"] == "finished"
    assert rows["sv08"]["progress"] == 1.0
    assert rows["u1"]["outcome"] is None, "the other print keeps its live figures"


async def test_the_last_print_finishing_does_end_the_fleet_tile(state):
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    done = printer(pid="sv08", st="complete")
    fleet = [done, printer(pid="u1", st="idle", file=None)]
    sender = FakeSender(state)
    await PrintNotices(state, sender, printers=_provider(fleet)).announce(done, "print_complete")

    push = _fleet_only(sender)[0]
    assert push["ending"] is True
    assert push["dismiss_after_s"] == pn.LINGER_AFTER_S
    assert state.activity_tokens(HubState.FLEET_ACTIVITY_ID) == [], "a dead token guarantees a 410"


async def test_with_no_printer_source_the_fleet_tile_is_left_alone_rather_than_collapsed(state):
    """A ONE-PRINT PAYLOAD IS WORSE THAN A MISSED UPDATE. The tile's figures are an absolute clock
    time, so a missed update is late rather than wrong; one print replacing three rows is the bug.

    MUTATION: fall back to `content_state(printer, ...)` when `_printers` is None."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce(printer(), "print_paused")
    assert _fleet_only(sender) == []


async def test_a_printer_source_that_throws_does_not_collapse_the_tile_either(state):
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")

    async def boom():
        raise RuntimeError("hub is restarting")

    sender = FakeSender(state)
    await PrintNotices(state, sender, printers=boom).announce(printer(), "print_paused")
    assert _fleet_only(sender) == []


async def test_a_per_print_tile_still_works_beside_the_fleet_one(state):
    """A phone upgrading mid-print can briefly hold a token of each kind, and the app keeps the
    per-print shape for a single printer. A token whose activity is gone is answered 410 and
    forgotten, which is how this registry has always worked."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET")
    state.register_activity("sv08", "PERPRINT")
    fleet = [printer(pid="sv08")]
    sender = FakeSender(state)
    await PrintNotices(state, sender, printers=_provider(fleet)).announce(fleet[0], "print_paused")

    tokens = [a["token"] for a in sender.activities]
    assert sorted(tokens) == ["FLEET", "PERPRINT"]
    per = [a for a in sender.activities if a["token"] == "PERPRINT"][0]
    assert len(per["content_state"]["prints"]) == 1
    assert per["content_state"]["printerCount"] == 1


async def test_the_reserved_fleet_id_is_the_same_string_the_app_sends():
    """A mismatch 404s the token handover, and then the hub has nothing to push to and the tile
    stops updating with the app closed -- invisible from either side.

    MUTATION: change `FLEET_ACTIVITY_ID`."""
    swift = (REPO / "PrinterPilot/Shared/PrintActivityAttributes.swift").read_text()
    assert f'fleetActivityId = "{HubState.FLEET_ACTIVITY_ID}"' in swift


async def test_the_row_cap_matches_the_apps():
    swift = (REPO / "PrinterPilot/Shared/PrintActivityAttributes.swift").read_text()
    assert f"fleetRowLimit = {pn.FLEET_ROW_LIMIT}" in swift


async def test_the_two_counts_are_keys_the_swift_content_state_actually_has():
    """The key names are a contract; a wrong one is invisible from here and fails the decode on the
    phone, silently, leaving the card on its old contents."""
    swift = (REPO / "PrinterPilot/Shared/PrintActivityAttributes.swift").read_text()
    cs = pn.fleet_content_state([printer()], lead=printer(), event="update")
    for key in ("printerCount", "runningCount", "prints", "updatedAt"):
        assert f"var {key}" in swift, f"the app has no `{key}` on its ContentState"
        assert key in cs


# ---- a printer that stops answering: the notification nothing ever sent ------------------------
#
# `notify_alert` above was written to send a driver's alerts and had NO PRODUCTION CALLER -- only
# this file. So from the day it was written until then, a printer that stopped answering notified the
# customer of nothing: no push, no buzz, and with the app closed no lock-screen card either. The hub
# knew, and `/v1/printers` said so. These tests are the wiring.
#
# THE HOLD IS DRIVEN BY AN EXPLICIT CLOCK, not by patching `time.time`. `announce_conditions` takes
# `now` for exactly this reason: a test that waits three minutes is a test nobody runs, and a test
# that monkeypatches the clock passes when the code stops reading it.

T0 = 1_792_136_550.0          # 2025-08-24 19:32:30 UTC, a restart


def _offline(pid="sv08", name="SV08 Max", text="The hub cannot reach this printer.", aid="offline",
             level="warn"):
    """A printer exactly as `manager._printer_raw` serves it while a driver is not connected."""
    return {"id": pid, "name": name, "colour": "#F28C2E", "state": "offline", "online": False,
            "job": None,
            "alerts": [{"id": aid, "at": "2025-08-24T19:32:30Z", "level": level, "text": text}]}


async def test_a_printer_that_stops_answering_is_announced_exactly_once_after_the_hold(state):
    """THE ONE THAT MATTERS. One push per outage, and not until the hold has passed.
    MUTATION: delete the `announce_conditions` body, or the `told` flag in `due_conditions`.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    # The hub has just restarted: every printer reads offline for a few seconds.
    await notices.announce_conditions(_offline(), now=T0)
    await notices.announce_conditions(_offline(), now=T0 + 5)
    assert sender.alerts == [], "a five-second hub restart must not say a printer stopped"
    # Still not answering when the hold expires: told, once.
    await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    assert len(sender.alerts) == 1, "a printer that really stopped must be reported"
    assert sender.alerts[0]["event"] == "connection_lost"
    assert sender.alerts[0]["title"] == "SV08 Max"
    assert "cannot reach" in sender.alerts[0]["body"]
    # And every poll after it says nothing more. Thirty polls is ten minutes of an outage.
    for i in range(30):
        await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 2 + i * 20)
    assert len(sender.alerts) == 1, "an outage is one piece of news, not one per poll"


async def test_the_hold_delays_the_news_and_never_swallows_it(state):
    """The grace is a DELAY. There is no instant at which a standing outage stops being announced.
    MUTATION: `return []` from `due_conditions` when the grace has passed.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    await notices.announce_conditions(_offline(), now=T0)
    for s in (1, 30, 60, 120, CONNECTION_GRACE_S - 1):
        await notices.announce_conditions(_offline(), now=T0 + s)
        assert sender.alerts == [], f"announced after only {s}s"
    await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S)
    assert len(sender.alerts) == 1


async def test_a_printer_that_comes_back_and_goes_again_is_a_second_piece_of_news(state):
    """A cleared condition is forgotten, so the NEXT outage is news. Without this he is told about
    the first outage of the hub's life and never again.
    MUTATION: stop deleting ids that are no longer live in `due_conditions`.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    await notices.announce_conditions(_offline(), now=T0)
    await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    assert len(sender.alerts) == 1
    # It answers again: nothing to say, and the episode is over.
    await notices.announce_conditions(printer(), now=T0 + CONNECTION_GRACE_S + 2)
    assert len(sender.alerts) == 1
    # A fresh outage a day later. Held again, then told again.
    t1 = T0 + 86_400
    await notices.announce_conditions(_offline(), now=t1)
    assert len(sender.alerts) == 1, "the second outage must serve its own hold"
    await notices.announce_conditions(_offline(), now=t1 + CONNECTION_GRACE_S + 1)
    assert len(sender.alerts) == 2


async def test_a_hub_restart_during_an_outage_does_not_announce_it_again(tmp_path):
    """The record is ON DISK. A hub that restarts mid-outage must not tell him about an outage he already
    knows about -- the lesson, where one verdict repeated 135 times across twelve branches filled a
    digest with 1,620 identical lines.
    MUTATION: keep `conditions` in memory instead of in `hub_state.json`.
    """
    path = tmp_path / "hub_state.json"
    first = HubState(path=path)
    first.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(first)
    await PrintNotices(first, sender).announce_conditions(_offline(), now=T0)
    await PrintNotices(first, sender).announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    assert len(sender.alerts) == 1
    # A brand-new hub process, same state file, same outage still standing. The polls run WELL past
    # another whole grace period: a hub that had forgotten would simply start a fresh hold and then
    # announce, and stopping before that point would make this test pass either way. (It did, until
    # the revert-check caught it.)
    second = HubState(path=path)
    sender2 = FakeSender(second)
    for i in range(20):
        await PrintNotices(second, sender2).announce_conditions(
            _offline(), now=T0 + CONNECTION_GRACE_S + 60 + i * 30)
    assert sender2.alerts == [], "the restart re-announced an outage he had already been told about"


async def test_a_driver_error_is_its_own_condition_with_its_own_hold(state):
    """`driver-error` means the driver THREW, not that it has not connected yet. Same class, same
    channel, counted separately so one cannot mask the other."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    p = _offline(aid="driver-error", level="error", text="Status failed: TimeoutError")
    await notices.announce_conditions(p, now=T0)
    assert sender.alerts == []
    await notices.announce_conditions(p, now=T0 + CONNECTION_GRACE_S + 1)
    assert [a["event"] for a in sender.alerts] == ["connection_lost"]


async def test_the_customers_connection_switch_still_silences_it(state):
    """It is a notification like any other, so his switch wins -- `notify_alert` asks `push_allowed`."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.set_prefs({"events": {"connection": False}})
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    assert sender.alerts == []


async def test_a_persisted_print_error_is_not_announced_as_a_connection_problem(state):
    """ONLY THE TWO CONDITIONS, DELIBERATELY. An HMS code or a `print-error-XXXX` is an EVENT with its own
    stamp, and it is persisted until the customer clears it -- so announcing those here would buzz him once
    for every alert already sitting in `hub_state.json` the first time this ran. The user has one of those
    today. That is a separate decision with its own flood risk.
    MUTATION: drop the `TRANSIENT_ALERT_PREFIXES` filter in `due_conditions`.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    p = printer()
    p["alerts"] = [{"id": "print-error-0300400C", "at": "2025-08-24T19:13:55Z", "level": "error",
                    "text": "The printer reported error code 0300400C."}]
    for s in (0, CONNECTION_GRACE_S + 1, CONNECTION_GRACE_S * 10):
        await PrintNotices(state, sender).announce_conditions(p, now=T0 + s)
    assert sender.alerts == []


async def test_a_printer_with_nothing_wrong_is_never_announced(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    for s in (0, CONNECTION_GRACE_S + 1):
        await PrintNotices(state, sender).announce_conditions(printer(), now=T0 + s)
    assert sender.alerts == []


async def test_two_printers_out_at_once_are_two_separate_pieces_of_news(state):
    """The bookkeeping is per printer. One printer's outage must not consume another's hold."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    await notices.announce_conditions(_offline("sv08", "SV08 Max"), now=T0)
    await notices.announce_conditions(_offline("u1", "Snapmaker U1"), now=T0 + 60)
    await notices.announce_conditions(_offline("sv08", "SV08 Max"), now=T0 + CONNECTION_GRACE_S + 1)
    assert [a["title"] for a in sender.alerts] == ["SV08 Max"], "the U1's hold has not expired yet"
    await notices.announce_conditions(_offline("u1", "Snapmaker U1"), now=T0 + 60 + CONNECTION_GRACE_S + 1)
    assert [a["title"] for a in sender.alerts] == ["SV08 Max", "Snapmaker U1"]


async def test_the_recorder_asks_about_every_printer_including_the_unreachable_ones(tmp_path):
    """THE WIRING, and why it hangs off the tick and not off the Ledger step: a printer the hub
    cannot reach has no print and no camera, so every `active` gate after it skips it. It is the one
    printer that most needs someone to speak for it.
    MUTATION: move the `_on_conditions` call below the `if not active` branch, or delete it.
    """
    asked: list[str] = []

    async def seen(p):
        asked.append(p["id"])

    rec = recorder_with(tmp_path, None)
    rec._on_conditions = seen
    rec._sources = _provider([_offline("sv08"), _offline("u1", "Snapmaker U1"), printer("a1", "Bambu A1")])
    await rec.tick()
    assert asked == ["sv08", "u1", "a1"]


async def test_a_condition_listener_that_throws_never_stops_the_recorder(tmp_path):
    """Telling him must never touch recording or printing."""
    async def boom(p):
        raise RuntimeError("no network")

    rec = recorder_with(tmp_path, None)
    rec._on_conditions = boom
    rec._sources = _provider([_offline()])
    await rec.tick()                      # must not raise
    assert "conditions sv08" in (rec.last_error or "")


async def test_the_hub_waits_exactly_as_long_as_the_app_before_calling_a_printer_stopped():
    """TWO CHANNELS, ONE NUMBER. The app's `PrintWatch.lostTrackGrace` draws the lock-screen card and
    this hold sends the notification; both answer "is this the hub being away, or the printer having
    stopped?" on the same phone. Two different numbers would mean the card and the buzz disagreed,
    and the shorter one would reintroduce the false alarm the longer one exists to remove.
    MUTATION: change either constant.
    """
    swift = (REPO / "PrinterPilot/Features/Printers/PrintWatch.swift").read_text()
    assert f"lostTrackGrace: TimeInterval = {CONNECTION_GRACE_S}" in swift, (
        f"the app and the hub disagree about the hold; the hub says {CONNECTION_GRACE_S}s")


# ---- the three ways the news could still have been lost (review) -------------------


async def test_a_failed_send_does_not_lose_the_outage(state):
    """A condition is marked told BEFORE the push is attempted -- it has to be, or two overlapping
    ticks would both send. So a transient APNs error at the 180 s mark used to lose that outage FOR
    GOOD: told on disk, never delivered, and never retried.
    MUTATION: delete the `untell_condition` call in `announce_conditions`.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    dead = FakeSender(state, raises="apns said no")
    await PrintNotices(state, dead).announce_conditions(_offline(), now=T0)
    await PrintNotices(state, dead).announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    assert dead.alerts == []
    assert state.push_failures(), "the failure is visible in /health"
    # The very next tick tries again, and this time it goes.
    live = FakeSender(state)
    after = T0 + CONNECTION_GRACE_S + 1 + CONDITION_RETRY_GAP_S + 1
    await PrintNotices(state, live).announce_conditions(_offline(), now=after)
    assert len(live.alerts) == 1, "the outage was never retried after the send failed"
    # And having gone, it is still only told once.
    await PrintNotices(state, live).announce_conditions(_offline(), now=after + 20)
    assert len(live.alerts) == 1


async def test_a_push_that_reached_nobody_is_retried(state):
    """`send` returns `[]` both for a switched-off event and for "there is nobody to send to". The
    second is a failure: with no device registered when the hold expires, the outage must wait for a
    phone rather than be counted as delivered."""
    nobody = FakeSender(state, devices=(), missing="no device is registered")
    await PrintNotices(state, nobody).announce_conditions(_offline(), now=T0)
    await PrintNotices(state, nobody).announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    now_there = FakeSender(state)
    await PrintNotices(state, now_there).announce_conditions(
        _offline(), now=T0 + CONNECTION_GRACE_S + 1 + CONDITION_RETRY_GAP_S + 1)
    assert len(now_there.alerts) == 1, "the outage was dropped because no phone was registered yet"


async def test_the_customers_switch_is_not_a_failure_to_retry(state):
    """His setting is not a lost notification. Retrying it every tick for the length of an outage
    would be a loop, not a notification.
    MUTATION: `return False` from `notify_alert` when `push_allowed` is false.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.set_prefs({"events": {"connection": False}})
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    await notices.announce_conditions(_offline(), now=T0)
    await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    # He turns it back on mid-outage. The episode has already been accounted for, so he is not
    # buzzed about something that started while the switch was off.
    state.set_prefs({"events": {"connection": True}})
    for i in range(10):
        await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 20 + i * 20)
    assert sender.alerts == []


async def test_a_state_file_it_cannot_write_does_not_silence_a_stopped_printer(tmp_path, monkeypatch):
    """A FULL DISK MUST NOT BE ABLE TO SILENCE THIS. `_save` raises on `OSError`, and when the clock
    lived only in the file an unwritable file meant `first` was never recorded, every poll restarted
    the three minutes, and the printer was never announced at all. Memory decides; disk only
    remembers across a restart.
    MUTATION: make `_conditions_locked` re-read the file on every call.
    """
    st = HubState(path=tmp_path / "hub_state.json")
    st.register_device("PHONE", "com.owlkaltd.printerpilot")

    def no_room(doc):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(st, "_save", no_room)
    sender = FakeSender(st)
    notices = PrintNotices(st, sender)
    await notices.announce_conditions(_offline(), now=T0)
    assert sender.alerts == [], "still inside the hold"
    await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    assert len(sender.alerts) == 1, "an unwritable file silenced a printer that had stopped"
    # And it is still only told once, because memory is what decides.
    for i in range(10):
        await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 20 + i * 20)
    assert len(sender.alerts) == 1


async def test_removing_a_printer_takes_its_outage_with_it(state):
    """A row left behind outlives the printer: removed mid-outage, re-added still unreachable, and he
    is told nothing until it answers once. `Manager.remove` calls this."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    await notices.announce_conditions(_offline(), now=T0)
    await notices.announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    assert len(sender.alerts) == 1
    state.forget_conditions("sv08")
    # Re-added, still unreachable: a new printer as far as this is concerned, so a new hold and then
    # a new notification.
    await notices.announce_conditions(_offline(), now=T0 + 600)
    assert len(sender.alerts) == 1
    await notices.announce_conditions(_offline(), now=T0 + 600 + CONNECTION_GRACE_S + 1)
    assert len(sender.alerts) == 2


async def test_the_manager_forgets_a_removed_printers_conditions(tmp_path):
    """The wiring for the test above. `remove` is where a printer stops existing.
    MUTATION: delete the `forget_conditions` call from `Manager.remove`.
    """
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.manager import Manager
    st = HubState(path=tmp_path / "hub_state.json")
    forgotten: list[str] = []
    st.forget_conditions = lambda pid: forgotten.append(pid)        # type: ignore[assignment]
    mgr = Manager(MemoryStore(), config_path=tmp_path / "printers.json", state=st)
    mgr.entries["sv08"] = {"id": "sv08", "name": "SV08", "family": "moonraker", "host": "127.0.0.1"}
    await mgr.remove("sv08")
    assert forgotten == ["sv08"]


async def test_one_stale_token_does_not_count_an_outage_as_delivered(state):
    """DELIVERED MEANS ONE PHONE GOT IT. With a stale phone and a live phone whose send failed at
    that moment, counting the stale one's 410 as delivery loses the outage.
    MUTATION: `any(ok or dropped or status == 410 ...)`.
    """
    state.register_device("STALE", "com.owlkaltd.printerpilot")
    state.register_device("LIVE", "com.owlkaltd.printerpilot")
    mixed = FakeSender(state, devices=("STALE", "LIVE"), results=[
        Sent(token="STALE", ok=False, status=410, dropped=True),
        Sent(token="LIVE", ok=False, status=503, detail="service unavailable"),
    ])
    await PrintNotices(state, mixed).announce_conditions(_offline(), now=T0)
    await PrintNotices(state, mixed).announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    # It was attempted, and it did not land.
    assert len(mixed.alerts) == 1
    good = FakeSender(state, devices=("LIVE",))
    await PrintNotices(state, good).announce_conditions(
        _offline(), now=T0 + CONNECTION_GRACE_S + 1 + CONDITION_RETRY_GAP_S + 1)
    assert len(good.alerts) == 1, "the live phone's transient failure was masked by the stale one"


async def test_only_stale_tokens_counts_as_delivered(state):
    """The other half: if every phone is gone, there is nobody to tell and `PushSender` has already
    forgotten them. Retrying for ever would be a loop."""
    state.register_device("STALE", "com.owlkaltd.printerpilot")
    gone = FakeSender(state, devices=("STALE",),
                      results=[Sent(token="STALE", ok=False, status=410, dropped=True)])
    await PrintNotices(state, gone).announce_conditions(_offline(), now=T0)
    await PrintNotices(state, gone).announce_conditions(_offline(), now=T0 + CONNECTION_GRACE_S + 1)
    assert len(gone.alerts) == 1
    for i in range(10):
        await PrintNotices(state, gone).announce_conditions(
            _offline(), now=T0 + CONNECTION_GRACE_S + 100 + i * CONDITION_RETRY_GAP_S * 2)
    assert len(gone.alerts) == 1, "a dead registry was retried for ever"


async def test_a_standing_failure_is_not_retried_on_every_tick(state):
    """A hub with no Apple key raises on EVERY send. Without a floor each tick wrote two state-file
    records and a log line, for ever, per offline printer.
    MUTATION: delete the `retry_at` check in `due_conditions`.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    dead = FakeSender(state, raises="no notification key in the Keychain")
    notices = PrintNotices(state, dead)
    await notices.announce_conditions(_offline(), now=T0)
    start = T0 + CONNECTION_GRACE_S + 1
    attempts = 0
    for i in range(60):                      # two minutes of a two-second tick
        before = len(state.push_failures())
        await notices.announce_conditions(_offline(), now=start + i * 2)
        if len(state.push_failures()) > before:
            attempts += 1
    assert attempts <= 3, f"{attempts} attempts in two minutes; the gap is {CONDITION_RETRY_GAP_S}s"
    assert attempts >= 1, "it must still try"


# ---- a pause nobody is coming back to: one buzz, and a card that stays -------------------------
#
# A pause gets ONE buzz when it looks abandoned, plus a lock-screen card that persists. Not a ladder of repeats: four buzzes
# about one fact is noise. Not silence either: a U1 once stood paused 4.59 hours with the
# heaters off (ledger `attempt_events` 01:09:14 -> 05:44:40 UTC, layer 57) and nothing told
# anyone. The axis is ATTENDED versus ABANDONED, and the evidence is the heaters, not a clock.


def _paused(pid="sv08", name="SV08 Max", nozzle_target=0.0, bed_target=0.0, file="dragon.gcode",
            layer=57, total=109, state="paused"):
    return {"id": pid, "name": name, "colour": "#F28C2E", "state": state, "online": True,
            "job": {"file": file, "progress": 0.588, "layer": layer, "total_layers": total,
                    "eta_at": None, "eta_confidence": 0.5},
            "alerts": [],
            "temps": {"nozzles": [{"id": "extruder", "current": 24.0, "target": nozzle_target}],
                      "bed": {"current": 25.0, "target": bed_target}, "chamber": None}}


def test_a_planned_filament_change_is_attended_and_must_never_buzz():
    """THE CASE THAT MUST NOT FIRE, and it is live tomorrow: the dragon print carries a deliberate
    `M600` and he may take a while getting to it.

    Checked against the SV08's own config, not assumed: `m600` is `PAUSE STATE=filament_change`, and the
    `pause` macro contains `M104 S{printer.extruder.target}` with no `M140`, no `M104 S0` and no
    `TURN_OFF_HEATERS`. Both targets stay where the print had them, so a planned swap cannot look
    abandoned however long he takes.
    MUTATION: drop the `all(t == 0 ...)` test, or gate on elapsed time instead of the heaters.
    """
    assert pn.pause_looks_abandoned(_paused(nozzle_target=240.0, bed_target=60.0)) is False
    # Even a swap where only the bed is still warm is attended: something is being kept hot.
    assert pn.pause_looks_abandoned(_paused(nozzle_target=0.0, bed_target=60.0)) is False
    assert pn.pause_looks_abandoned(_paused(nozzle_target=240.0, bed_target=0.0)) is False


def test_a_pause_with_every_heater_off_is_abandoned():
    """The 10-05 shape. Klipper's own `idle_timeout` runs `TURN_OFF_HEATERS`, so this is the printer
    declaring the pause dead rather than the hub guessing."""
    assert pn.pause_looks_abandoned(_paused()) is True


def test_only_a_paused_printer_can_look_abandoned():
    """MUTATION: drop the `state == "paused"` test."""
    for st in ("printing", "idle", "complete", "cancelled", "error", "offline"):
        assert pn.pause_looks_abandoned(_paused(state=st)) is False, st


def test_a_printer_that_reports_no_heater_targets_claims_nothing():
    """"The printer did not say" is not "the printer said off".
    MUTATION: `return all(t == 0 for t in targets)` without the `bool(targets)` guard.
    """
    assert pn.pause_looks_abandoned({"state": "paused"}) is False
    assert pn.pause_looks_abandoned({"state": "paused", "temps": {}}) is False
    assert pn.pause_looks_abandoned(
        {"state": "paused", "temps": {"nozzles": [{"id": "e", "current": 24.0}], "bed": {}}}) is False


def test_the_buzz_names_the_file_and_where_it_stopped():
    """"A print is paused" sends him to the app to find out which one."""
    text = pn.pause_words(_paused(file="dragon.gcode", layer=57, total=109))
    assert "dragon.gcode" in text and "layer 57 of 109" in text and "heaters" in text


async def test_an_abandoned_pause_buzzes_exactly_once_however_long_it_lasts(state):
    """ONE buzz, not a ladder. 4.6 hours of polling must produce one notification.
    MUTATION: delete the `_abandoned_pause` call, or its `due_conditions` bookkeeping.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    # 4.6 hours at one tick every 20 seconds.
    for i in range(830):
        await notices.announce_conditions(_paused(), now=T0 + i * 20)
    assert len(sender.alerts) == 1, f"{len(sender.alerts)} buzzes about one pause"
    assert sender.alerts[0]["event"] == "print_paused", "it rides on his pause switch, not a new one"
    assert "heaters" in sender.alerts[0]["body"]


async def test_the_swap_he_is_standing_at_buzzes_not_at_all(state):
    """The other direction, over the same four and a half hours."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    for i in range(830):
        await notices.announce_conditions(_paused(nozzle_target=240.0, bed_target=60.0), now=T0 + i * 20)
    assert sender.alerts == []


async def test_picking_the_print_up_and_losing_it_again_is_a_second_piece_of_news(state):
    """A resumed print ends the episode, so a later abandonment is news again."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    await notices.announce_conditions(_paused(), now=T0)
    assert len(sender.alerts) == 1
    await notices.announce_conditions(_paused(state="printing"), now=T0 + 60)
    await notices.announce_conditions(_paused(), now=T0 + 7200)
    assert len(sender.alerts) == 2


async def test_his_pause_switch_silences_the_abandoned_buzz_too(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.set_prefs({"events": {"print_paused": False}})
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce_conditions(_paused(), now=T0)
    assert sender.alerts == []


async def test_an_outage_and_an_abandoned_pause_do_not_wipe_each_others_episode(state):
    """Both callers share one book in `hub_state.json` and each sees only its own prefixes as live.
    Pruning everything absent would make each delete the other's row, so the two would re-announce
    one another for ever -- the flood, arriving by a side door.
    MUTATION: prune every id not live in `due_conditions`, ignoring `prefixes`.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    both = _paused()
    both["alerts"] = [{"id": "offline", "at": "2025-08-24T19:32:30Z", "level": "warn",
                       "text": "The hub cannot reach this printer."}]
    await notices.announce_conditions(both, now=T0)                       # pause buzzes, outage held
    await notices.announce_conditions(both, now=T0 + CONNECTION_GRACE_S + 1)   # outage buzzes
    assert len(sender.alerts) == 2
    for i in range(50):
        await notices.announce_conditions(both, now=T0 + CONNECTION_GRACE_S + 60 + i * 20)
    assert len(sender.alerts) == 2, "the two conditions re-announced each other"


async def test_the_paused_card_is_kept_alive_without_a_single_buzz(state):
    """THE OTHER HALF OF THE DECISION. The card already shows amber; what it lacked was freshness,
    because the hub pushes on transitions and `STALE_AFTER_S` is fifteen minutes -- so iOS dimmed it
    and it read "last heard 15 minutes ago" for the remaining four hours.
    MUTATION: delete the `_keep_paused_card_alive` call, or make it push every tick.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.register_activity("sv08", "ACTIVITY")
    sender = FakeSender(state, devices=("PHONE",))
    notices = PrintNotices(state, sender, printers=_provider([_paused()]))
    for i in range(830):                                   # 4.6 hours at a 20-second tick
        await notices.announce_conditions(_paused(), now=T0 + i * 20)
    refreshes = [a for a in sender.activities if not a["ending"]]
    assert 20 <= len(refreshes) <= 40, f"{len(refreshes)} refreshes over 4.6 h"
    assert all(a["alert"] is None for a in sender.activities), "a card refresh must be silent"
    assert all(a["stale_after_s"] == pn.STALE_AFTER_S for a in refreshes), (
        "each refresh must reset the stale window or the card dims anyway")


async def test_the_card_is_not_kept_alive_once_the_print_is_running_again(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.register_activity("sv08", "ACTIVITY")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender, printers=_provider([_paused(state="printing")]))
    for i in range(100):
        await notices.announce_conditions(_paused(state="printing"), now=T0 + i * 20)
    assert sender.activities == []


# ---- the blindness: a push that went left no trace at all --------------------------------------


async def test_a_delivered_push_is_written_down(state):
    """Before this, the ONLY trace of a successful push was the absence of a failure -- which is
    indistinguishable from never having tried, and is why a 4.59-hour silence could not be explained.
    MUTATION: delete the `record_push_sent` call in `_account`.
    """
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    await PrintNotices(state, sender).announce(printer(), "print_paused")
    sends = state.pushes_sent()
    assert sends, "a push that went left no record"
    row = next(r for r in sends if r["event"] == "print_paused")
    assert row["recipients"] == 1 and row["statuses"] == [200] and row["at"]


async def test_the_record_carries_no_token(state):
    """`push.py` is explicit that a token must never reach a log or a repr. A count and a status
    explain a silence; neither identifies a device."""
    state.register_device("SECRET-TOKEN-VALUE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state, devices=("SECRET-TOKEN-VALUE",))
    await PrintNotices(state, sender).announce(printer(), "print_paused")
    assert "SECRET-TOKEN-VALUE" not in json.dumps(state.pushes_sent())


async def test_a_failed_push_is_not_recorded_as_delivered(state):
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state, results=[Sent(token="PHONE", ok=False, status=503, detail="busy")])
    await PrintNotices(state, sender).announce(printer(), "print_paused")
    assert [r for r in state.pushes_sent() if r["event"] == "print_paused"] == []
    assert state.push_failures()


async def test_the_success_record_is_bounded(state):
    """It must not grow without limit on a hub that runs for months."""
    from printerpilot_hub.state import MAX_PUSH_SENT
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    for _ in range(MAX_PUSH_SENT + 25):
        await notices.announce(printer(), "print_paused")
    assert len(state.pushes_sent()) == MAX_PUSH_SENT


async def test_health_reports_what_went_as_well_as_what_failed(state):
    """`/health` counted failures only, so a hub that had never delivered anything looked identical
    to one that had delivered everything."""
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    assert notices.health()["recent_sends"] == 0
    await notices.announce(printer(), "print_paused")
    h = notices.health()
    assert h["recent_sends"] >= 1 and h["last_send"]["event"] == "print_paused"
