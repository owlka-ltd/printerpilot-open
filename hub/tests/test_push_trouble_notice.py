"""The "notifications are not reaching your phone" notice (after a jam had ended it sat on all four printers and four times in
Alerts, nine hours old, with no way to dismiss it, telling him to update the app for a fault on the Mac)."""
from __future__ import annotations

import asyncio
import socket

import httpx
import pytest

from printerpilot_hub import overview, push
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.models import blank_printer
from printerpilot_hub.state import HubState

NETWORK = "could not reach Apple: ConnectTimeout"


def _state(tmp_path, detail=NETWORK, event="recording_stopped"):
    st = HubState(path=tmp_path / "s.json")
    st.record_push_outcome(False, detail, event)
    return st


class _Printer:
    identity: dict = {}

    def __init__(self, entry):
        self.entry = entry

    async def status(self):
        p = blank_printer(self.entry)
        p.update(online=True, state="idle")
        return p

    def heard_monotonic(self):
        return None

    def cameras(self):
        return []


async def test_one_notice_for_the_hub_not_one_per_printer(tmp_path):
    mgr = Manager(MemoryStore(), config_path=tmp_path / "printers.json", state=_state(tmp_path))
    for pid in ("a", "b", "c", "d"):
        entry = {"id": pid, "name": pid, "family": "moonraker", "brand": "x", "model": "y", "host": "192.0.2.1",
                 "shape": "corexy_enclosed", "colour": "#000000", "options": {}}
        mgr.entries[pid], mgr.drivers[pid] = entry, _Printer(entry)
        mgr.connected.add(pid)
    printers = await mgr.printers()
    shown = [p["id"] for p in printers for a in p["alerts"] if a["id"] == "push-trouble"]
    assert shown == ["a"]
    alone = await mgr.printer("b")
    assert [a for a in alone["alerts"] if a["id"] == "push-trouble"] == []


def test_a_network_failure_is_said_in_plain_words_and_blames_the_mac_not_the_app(tmp_path):
    text = _state(tmp_path).push_trouble()["text"]
    assert "your Mac could not reach Apple" in text
    for wrong in ("ConnectTimeout", "update the app", "Open PrinterPilot", "registers again"):
        assert wrong not in text


def test_an_accepted_live_activity_clears_a_network_failure(tmp_path):
    st = _state(tmp_path)
    st.record_push_sent("liveactivity:progress", recipients=1, statuses=[200], kind="live_activity")
    assert st.push_trouble() is None


def test_an_accepted_live_activity_does_not_clear_a_refused_phone(tmp_path):
    st = _state(tmp_path, "BadDeviceToken", "print_complete")
    st.record_push_sent("liveactivity:progress", recipients=1, statuses=[200], kind="live_activity")
    assert "BadDeviceToken" in st.push_trouble()["text"]


def test_dismiss_removes_it_until_a_new_failure(tmp_path):
    for scope, only in (("live", "push-trouble"), ("all", None), ("live", None)):
        st = _state(tmp_path / f"{scope}{only}")
        assert st.clear_alerts("a", [], scope=scope, only_id=only, carries_notice=True) == 1
        assert st.push_trouble() is None
        st.record_push_outcome(False, NETWORK, "recording_stopped")          # the same notice, tried again
        st.record_push_outcome(False, "could not reach Apple: ConnectError", "recording_stopped")
        assert st.push_trouble() is None
        st.record_push_outcome(False, NETWORK, "print_complete")             # something else failed to reach him
        assert st.push_trouble() is not None


def test_it_returns_for_a_failure_after_one_has_got_through(tmp_path):
    st = _state(tmp_path)
    st.clear_alerts("a", [], only_id="push-trouble")
    st.record_push_outcome(True)
    st.record_push_outcome(False, NETWORK, "recording_stopped")
    assert st.push_trouble() is not None


def test_clearing_something_else_leaves_it(tmp_path):
    st = _state(tmp_path)
    st.clear_alerts("a", [], scope="resolved")
    st.clear_alerts("a", [], only_id="print-error-1")
    assert st.push_trouble() is not None


def test_undo_brings_a_dismissed_notice_back(tmp_path):
    st = _state(tmp_path)
    st.clear_alerts("a", [], only_id="push-trouble")
    assert st.restore_alert("a", "push-trouble") is True
    assert st.push_trouble() is not None


def test_the_card_has_a_dismiss_button(tmp_path):
    p = {"id": "a", "name": "A", "online": True, "state": "idle", "capabilities": [],
         "alerts": [_state(tmp_path).push_trouble()]}
    [card] = overview.cards_for(p)
    assert [(b["action"], (b.get("args") or {}).get("alert_id")) for b in card["buttons"]] == [
        ("check_notifications", None), ("dismiss", "push-trouble")]


async def _watch(st, answers):
    asked = []

    async def reachable():
        asked.append(1)
        return answers.pop(0) if answers else False

    task = asyncio.create_task(push.watch_apple(st, reachable=reachable, every_s=0.01))
    await asyncio.sleep(0.15)
    task.cancel()
    return asked


async def test_it_clears_itself_once_apple_can_be_reached_again(tmp_path):
    st = _state(tmp_path)
    await _watch(st, [False, False, True])
    assert st.push_trouble() is None


async def test_it_stays_while_apple_cannot_be_reached(tmp_path):
    st = _state(tmp_path)
    assert await _watch(st, [])
    assert st.push_trouble() is not None


async def test_apple_is_only_tried_when_there_is_a_network_failure_to_clear(tmp_path):
    assert await _watch(HubState(path=tmp_path / "quiet.json"), [True]) == []
    st = _state(tmp_path, "BadDeviceToken", "print_complete")
    assert await _watch(st, [True]) == []
    assert st.push_trouble() is not None


def test_the_hub_runs_that_watch():
    import inspect

    from printerpilot_hub import hub
    assert "watch_apple(ctx.state)" in inspect.getsource(hub.serve)
    assert callable(hub.watch_apple)


async def _sent_detail(error):
    from test_push import sender

    class Raises:
        async def post(self, url, *, headers, body):
            raise error

    out = await sender(transport=Raises())[0].send(event="print_complete", title="t", body="b")
    return out[0].detail


@pytest.mark.parametrize("error", [httpx.ConnectError("x"), httpx.ConnectTimeout("x"), socket.gaierror(8, "x"),
                                   ConnectionRefusedError()])
async def test_a_connect_or_name_failure_is_cleared_by_reaching_apple(tmp_path, error):
    st = _state(tmp_path, await _sent_detail(error), "print_complete")
    await _watch(st, [True])
    assert st.push_trouble() is None


@pytest.mark.parametrize("error", [httpx.ReadTimeout("x"), httpx.RemoteProtocolError("x"), httpx.PoolTimeout("x"),
                                   RuntimeError("x")])
async def test_any_other_send_failure_needs_an_accepted_push(tmp_path, error):
    st = _state(tmp_path, await _sent_detail(error), "print_complete")
    assert await _watch(st, [True]) == []
    text = st.push_trouble()["text"]
    assert "did not go through" in text
    for wrong in (type(error).__name__, "update the app", "Open PrinterPilot", "could not reach"):
        assert wrong not in text
    st.record_push_sent("liveactivity:progress", recipients=1, statuses=[200], kind="live_activity")
    assert st.push_trouble() is None


def test_a_network_failure_does_not_replace_one_that_reaching_apple_cannot_end(tmp_path):
    st = _state(tmp_path, "BadDeviceToken", "print_complete")
    st.record_push_outcome(False, NETWORK, "print_paused")
    st.clear_network_push_trouble()
    assert "BadDeviceToken" in st.push_trouble()["text"]


@pytest.mark.parametrize("scope", ["all", "live"])
def test_clear_on_a_printer_that_does_not_show_it_leaves_it(tmp_path, scope):
    st = _state(tmp_path)
    assert st.clear_alerts("b", [], scope=scope) == 0
    assert st.push_trouble() is not None


def test_a_full_disk_does_not_raise_out_of_a_delivered_push(tmp_path, monkeypatch):
    st = _state(tmp_path)

    def full(doc):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(st, "_save", full)
    st.record_push_sent("print_complete", recipients=1, statuses=[200])
