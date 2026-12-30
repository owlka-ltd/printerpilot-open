"""A print finishing must reach his phone, and when it cannot, he must be told.

Written after this change, when a U1 finished a print, Apple answered BadDeviceToken, and the only trace was one
WARNING line: the recorder threw away the result of the send, so `push_failures`, `push_sent` and `/health` all said
nothing, and a stale Live Activity token was "forgotten" in the log but kept in the file. Each test names the
MUTATION that must turn it red.
"""
from __future__ import annotations

import json

from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.push import SANDBOX_HOST, PROD_HOST, PushSender, Sent
from printerpilot_hub.recorder import Recorder
from printerpilot_hub.state import HubState

from test_push import FakeKeychain, FakeTransport, p8_pem


def make_sender(state, transport):
    row = {"key_id": "ABC123DEFG", "team_id": "YOURTEAMID", "key_p8": p8_pem()}
    return PushSender(state, credentials=FakeKeychain(row), transport=transport,
                      bundle_id="com.owlkaltd.printerpilot", clock=lambda: 1_791_000_000.0)


async def test_each_phone_is_sent_to_the_apple_server_its_token_belongs_to(tmp_path):
    """MUTATION: make `host_for` return `self.host`. A Debug install's token then goes to production and Apple
    answers BadDeviceToken, while a TestFlight one (no field, or 'production') must keep going to production."""
    st = HubState(path=tmp_path / "s.json")
    st.register_device("D" * 40, "com.owlkaltd.printerpilot", "sandbox")
    st.register_device("P" * 40, "com.owlkaltd.printerpilot", "production")
    st.register_device("O" * 40, "com.owlkaltd.printerpilot")          # registered before the field existed
    t = FakeTransport()
    await make_sender(st, t).send(event="print_complete", title="t", body="b")
    hosts = {c["url"].split("/3/device/")[1][0]: c["url"].split("/")[2] for c in t.calls}
    assert hosts == {"D": SANDBOX_HOST, "P": PROD_HOST, "O": PROD_HOST}


async def test_a_dead_live_activity_token_is_actually_dropped_from_the_file(tmp_path):
    """MUTATION: pass no `forget=` in `send_live_activity` (back to `forget_device`). The log says 'forgotten',
    the token stays in hub_state.json and is pushed to every ten minutes for ever: 14 times."""
    st = HubState(path=tmp_path / "s.json")
    st.register_activity("a1", "ACTIVITYTOKEN000000001")
    t = FakeTransport((410, '{"reason":"Unregistered"}'))
    out = await make_sender(st, t).send_live_activity(activity_token="ACTIVITYTOKEN000000001", content_state={})
    assert out.status == 410 and out.dropped is True
    assert st.activities() == []


class _Sender:
    def __init__(self, results=None, devices=1):
        self._r, self._d = results, devices
    def missing_reason(self):
        return None if self._d else "No phone has registered for notifications yet, so there is nowhere to send one."


def _recorder_with(st, results):
    class Push:
        async def send(self, **msg):
            if isinstance(results, Exception):
                raise results
            return results
        def missing_reason(self):
            return None
    n = PrintNotices(st, Push())
    rec = Recorder.__new__(Recorder)
    rec._push, rec._push_account = Push(), n
    rec._ask_pushes = [{"event": "print_complete", "title": "t", "body": "b"}]
    return rec


async def test_the_print_finished_buzz_that_fails_is_recorded_and_shown(tmp_path):
    """THE BUG. MUTATION: in `Recorder._send_ask_pushes` go back to `await self._push.send(**msg)` with the result
    thrown away. Then nothing is recorded and `push_trouble()` stays None however many finishes fail."""
    st = HubState(path=tmp_path / "s.json")
    rec = _recorder_with(st, [Sent(token="T" * 20, ok=False, status=400, detail="BadDeviceToken")])
    await rec._send_ask_pushes()
    trouble = st.push_trouble()
    assert trouble and trouble["id"] == "push-trouble" and "BadDeviceToken" in trouble["text"]
    assert st.push_failures()[-1]["detail"] == "BadDeviceToken"


async def test_a_buzz_that_reaches_one_phone_is_not_trouble_even_if_another_token_is_dead(tmp_path):
    """MUTATION: pass `outcome=True` unconditionally from `_account`. One stale token beside his live phone would
    then put a false 'not reaching your phone' notice on every printer."""
    st = HubState(path=tmp_path / "s.json")
    rec = _recorder_with(st, [Sent(token="G" * 20, ok=True, status=200),
                              Sent(token="B" * 20, ok=False, status=400, detail="BadDeviceToken")])
    await rec._send_ask_pushes()
    assert st.push_trouble() is None
    assert st.push_failures(), "the dead token is still ledgered"


async def test_a_push_he_switched_off_is_not_trouble(tmp_path):
    """MUTATION: drop the `missing_reason() is None` guard in `account_send`. Turning a kind of notification off
    would then raise a 'not reaching your phone' notice."""
    st = HubState(path=tmp_path / "s.json")
    rec = _recorder_with(st, [])
    await rec._send_ask_pushes()
    assert st.push_trouble() is None


async def test_a_send_that_raises_is_trouble_too(tmp_path):
    """No Apple key, no HTTP/2 library: raised, not returned. MUTATION: remove the `account_error` call."""
    from printerpilot_hub.push import PushError
    st = HubState(path=tmp_path / "s.json")
    rec = _recorder_with(st, PushError("Notifications are not set up on this Mac yet."))
    await rec._send_ask_pushes()
    assert "not set up" in st.push_trouble()["text"]


def test_opening_the_app_does_not_clear_the_notice_but_a_new_token_does(tmp_path):
    """The app re-registers on every launch, and the notice is shown IN the app. MUTATION: clear the outcome on
    every `register_device`; the notice would vanish the moment he opened the app to read it."""
    st = HubState(path=tmp_path / "s.json")
    st.register_device("A" * 40, "b")
    st.record_push_outcome(False, "BadDeviceToken", "print_complete")
    st.register_device("A" * 40, "b")
    assert st.push_trouble() is not None
    st.register_device("N" * 40, "b")
    assert st.push_trouble() is None


def test_a_detail_that_is_already_a_sentence_does_not_end_in_two_full_stops(tmp_path):
    """Seen in the Mac sweep's bell: "...before it can push anything. Open PrinterPilot". MUTATION: drop the `rstrip`
    in `HubState.push_trouble`."""
    st = HubState(path=tmp_path / "s.json")
    st.record_push_outcome(False, "Notifications are not set up on this Mac yet.")
    text = st.push_trouble()["text"]
    assert ".." not in text and "set up on this Mac yet. Open PrinterPilot" in text
