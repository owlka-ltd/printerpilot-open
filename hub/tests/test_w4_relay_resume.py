"""Slice W4: after the computer wakes from sleep the relay reconnects at once, and the hub wires the Windows watchers together.

``RelayClient.nudge()`` against the stand-in relay that really verifies the handshake (the same rig as test_relay_client.py): a
connected client drops its (dead) socket and says hello again without waiting for a heartbeat to time out; a client waiting out a
60-second back-off stops waiting; the back-off starts again from the shortest wait; and a nudge that arrives while the caller is
cancelling the client does not swallow the cancellation.

MUTATIONS: remove ``t.cancel()`` from ``nudge`` (a connected client never reconnects); remove the ``_wake`` wait from
``_pause_before_retry`` (a backing-off client sleeps its full delay); swallow every CancelledError in ``run``; skip the delay reset.
"""
import asyncio
import logging

from printerpilot_hub import awake, hostos
from printerpilot_hub import hub as hub_mod
from printerpilot_hub.relay_client import BACKOFF_MIN_S, RelayClient
from printerpilot_hub.relay_identity import load_or_create
from printerpilot_hub.relay_peers import PairingStore, PeerStore
from printerpilot_hub.tunnel import Tunnel

from relay_helpers import FakeRelay, close_hub, make_hub
from test_relay_client import rig, wait_for  # noqa: F401,F811  (the stand-in relay and a connected client)


async def test_a_nudge_makes_a_connected_client_hang_up_and_say_hello_again_at_once(rig):
    hellos = rig.relay.hellos
    delays_before = len(rig.delays)
    rig.client.nudge()
    await wait_for(lambda: rig.relay.hellos > hellos and rig.client.connected)
    assert rig.client.connected and rig.client.last_error is None
    assert len(rig.delays) == delays_before, "no back-off wait at all: the reconnect was immediate"


async def test_a_nudged_client_serves_a_phone_afterwards(rig):
    phone = await rig.new_phone()
    await phone.send_frame({"k": "sub", "topic": "printers", "on": True})
    await phone.next_frame("ev")
    hellos = rig.relay.hellos
    rig.client.nudge()
    await wait_for(lambda: rig.relay.hellos > hellos and rig.client.connected)
    await phone.next_frame("ev")                                 # a fresh snapshot, as after any reconnect
    assert (await phone.request("GET", "/v1/printers"))["status"] == 200


async def test_a_nudge_while_the_relay_is_down_ends_the_wait_and_tries_now(isolated_dirs):
    """A hub that slept through an outage is backing off at up to 60 s. MUTATION: ``_pause_before_retry`` sleeps without the wake."""
    http = await make_hub()
    relay = await FakeRelay().start()
    port = int(relay.url.rsplit(":", 1)[1])
    await relay.stop()
    waits = []

    async def long_sleep(d):
        waits.append(d)
        await asyncio.sleep(60)                                  # the real back-off: far longer than this test
    c = RelayClient(relay.url, load_or_create(), PeerStore(), PairingStore(), Tunnel(http.app), http.ctx.manager.printers, sleep=long_sleep)
    t = asyncio.create_task(c.run())
    await wait_for(lambda: len(waits) >= 1)
    relay2 = await FakeRelay().start(port)
    c.nudge()
    await wait_for(lambda: c.connected)
    assert relay2.hellos >= 1 and len(waits) == 1, "connected without the 60 s wait being served"
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    await relay2.stop()
    await close_hub(http)


async def test_after_a_nudge_the_back_off_starts_again_from_the_shortest_wait(isolated_dirs):
    """MUTATION: keep the grown delay. Eight failures have pushed it to the maximum; a resume must start over at about one second."""
    http = await make_hub()
    relay = await FakeRelay().start()
    await relay.stop()
    delays = []

    async def fast_sleep(d):
        delays.append(d)
        await asyncio.sleep(0.01)
    c = RelayClient(relay.url, load_or_create(), PeerStore(), PairingStore(), Tunnel(http.app), http.ctx.manager.printers, sleep=fast_sleep)
    t = asyncio.create_task(c.run())
    await wait_for(lambda: len(delays) >= 8, timeout=60.0)
    assert max(delays) > BACKOFF_MIN_S * 20
    mark = len(delays)
    c.nudge()
    await wait_for(lambda: len(delays) > mark + 1, timeout=60.0)
    assert delays[mark] < BACKOFF_MIN_S * 1.3, delays[mark:]
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)
    await close_hub(http)


async def test_cancelling_the_client_still_cancels_it_when_a_nudge_is_pending(rig):
    """MUTATION: swallow every CancelledError in ``run`` (treat any as a nudge). The hub could then never shut the relay down."""
    rig.client.nudge()
    rig.task.cancel()
    await asyncio.wait_for(asyncio.gather(rig.task, return_exceptions=True), 5)
    assert rig.task.done()


async def test_cancelling_the_client_while_connected_ends_it(rig):
    rig.task.cancel()
    await asyncio.wait_for(asyncio.gather(rig.task, return_exceptions=True), 5)
    assert rig.task.cancelled() or rig.task.done()
    assert rig.client.connected is False


async def test_in_use_means_connected_and_a_paired_phone(rig):
    assert rig.client.connected and rig.client.in_use() is False, "connected but nobody paired: nothing to keep awake for"
    await rig.new_phone()
    assert rig.client.in_use() is True
    rig.client.connected = False
    assert rig.client.in_use() is False


# ---- the hub wires the three jobs together --------------------------------------------------------------------------------
class FakeKeeper:
    def __init__(self):
        self.events = []

    def reassert(self):
        self.events.append("reassert")

    def set(self, reason, wanted):
        self.events.append((reason, wanted))

    def release(self, reason):
        self.events.append(("release", reason))


class FakeRelayClient:
    def __init__(self):
        self.nudges = 0
        self.connected = True

    def nudge(self):
        self.nudges += 1

    def in_use(self):
        return True


class Ctx:
    class manager:
        @staticmethod
        async def printers():
            return []


async def test_on_a_mac_nothing_is_started(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    assert hub_mod.start_windows_lan(Ctx, FakeRelayClient()) == []


async def test_on_windows_a_resume_reasserts_the_sleep_request_and_nudges_the_relay(monkeypatch):
    """MUTATION: drop either line in ``on_resume``."""
    keeper, client, captured = FakeKeeper(), FakeRelayClient(), {}

    async def fake_resume(on_resume, **kw):
        captured["on_resume"] = on_resume
        await asyncio.sleep(3600)

    async def idle(*a, **k):
        await asyncio.sleep(3600)
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(awake, "shared", lambda: keeper)
    monkeypatch.setattr(awake, "watch_for_resume", fake_resume)
    monkeypatch.setattr(awake, "watch", idle)
    monkeypatch.setattr(hub_mod.firewall, "watch", idle)
    tasks = hub_mod.start_windows_lan(Ctx, client)
    try:
        await asyncio.sleep(0.05)
        assert sorted(t.get_name() for t in tasks) == ["firewall-check", "resume-watch", "stay-awake"]
        captured["on_resume"](3600.0)
        assert client.nudges == 1 and keeper.events == ["reassert"]
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_the_switches_turn_the_firewall_check_and_stay_awake_off(monkeypatch):
    async def idle(*a, **k):
        await asyncio.sleep(3600)
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(awake, "shared", lambda: FakeKeeper())
    monkeypatch.setattr(awake, "watch_for_resume", idle)
    monkeypatch.setenv("PRINTERPILOT_NO_FIREWALL_CHECK", "1")
    monkeypatch.setenv("PRINTERPILOT_NO_STAY_AWAKE", "1")
    tasks = hub_mod.start_windows_lan(Ctx, None)
    try:
        assert [t.get_name() for t in tasks] == ["resume-watch"]
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def test_a_failure_while_starting_the_watchers_never_stops_the_hub(monkeypatch, caplog):
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(awake, "shared", lambda: (_ for _ in ()).throw(RuntimeError("no kernel32")))
    caplog.set_level(logging.ERROR)
    tasks = hub_mod.start_windows_lan(Ctx, None)
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert tasks is not None and "carries on without them" in caplog.text


async def test_the_hub_gives_the_sleep_request_back_when_it_exits(monkeypatch):
    """MUTATION: drop ``awake.shared().close()`` from ``stop_windows_lan``, or stop calling it in ``serve``. A hub that exits without it
    leaves the keeper thread's request to end only with the process."""
    keeper = FakeKeeper()
    keeper.closed = 0
    keeper.close = lambda: setattr(keeper, "closed", keeper.closed + 1)

    async def idle(*a, **k):
        await asyncio.sleep(3600)
    monkeypatch.setattr(hostos, "platform_name", lambda: "win32")
    monkeypatch.setattr(awake, "shared", lambda: keeper)
    monkeypatch.setattr(awake, "watch", idle)
    monkeypatch.setattr(awake, "watch_for_resume", idle)
    monkeypatch.setattr(hub_mod.firewall, "watch", idle)
    tasks = hub_mod.start_windows_lan(Ctx, None)
    assert tasks
    hub_mod.stop_windows_lan(tasks)
    await asyncio.gather(*tasks, return_exceptions=True)
    assert keeper.closed == 1 and all(t.cancelled() for t in tasks)
    hub_mod.stop_windows_lan([])                          # nothing was started (a Mac): nothing is closed
    assert keeper.closed == 1


def test_serve_calls_it_on_the_way_out_after_the_stop_signal():
    import inspect
    src = inspect.getsource(hub_mod.serve)
    assert "lan_tasks = start_windows_lan(" in src
    assert src.index("await stop.wait()") < src.index("stop_windows_lan(lan_tasks)") < src.rindex("await ctx.manager.stop()")
