"""The lock-screen card listens on a BROADCAST CHANNEL the hub owns.

WHAT HAPPENED. The hub started a card at 06:43 and at 18:18 (push-to-start). Each card's own update token can only
reach the hub if iOS wakes the app and the app then reaches the hub; neither card's token ever arrived, and
`CARD_START_PENDING_S` (7 h 45 min) stopped the hub trying again. Separately the hub dated a card from when its token
ARRIVED, not when it began, so iOS's eight-hour limit could end a card before the hub retired it; and every routine
update went at priority 5, which iOS may hold back. The user's lock screen read "Last heard 17:29" at 22:31.

Pinned here: the start carries `input-push-channel` (no token needed); updates go to the channel; the card is retired
on the hub's own clock; the old card is ENDED before any new one starts (never two cards), including the recovery
restart of a card that never reported in; a refused channel falls back to the token route; one update an hour goes
at priority 10; the app's channel routes.
"""
from __future__ import annotations

import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import print_notices as pn
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.push import BROADCAST_HOSTS, CHANNEL_MANAGE_HOSTS, PushError, Sent
from printerpilot_hub.state import HubState

from test_live_activity_push_to_start import StartSender
from test_print_notices import _provider, printer
from test_push import FakeTransport, sender as real_sender

T0 = 1_800_000_000.0
FLEET = HubState.FLEET_ACTIVITY_ID
PROD = "production"


class ChannelSender(StartSender):
    """`StartSender` plus the channel half of `PushSender`, recording the ORDER of everything sent."""

    def __init__(self, state, *, create_raises=None, broadcast_results=None, **kw):
        super().__init__(state, **kw)
        self.created: list[str] = []
        self.broadcasts: list[dict] = []
        self.deleted: list[str] = []
        self.order: list[tuple[str, str]] = []
        self._create_raises = create_raises
        self._broadcast_results = list(broadcast_results) if broadcast_results else None

    async def create_channel(self, environment):
        if self._create_raises:
            raise PushError(self._create_raises, "Switch on Broadcast.")
        cid = f"CHANNEL{len(self.created) + 1:04d}=="
        self.created.append(cid)
        return cid

    async def delete_channel(self, environment, channel_id):
        self.deleted.append(channel_id)
        return True

    async def broadcast_live_activity(self, *, channel_id, environment, content_state, ending=False,
                                      stale_after_s=None, dismiss_after_s=None, alert=None, urgent=False):
        self.broadcasts.append({"channel": channel_id, "env": environment, "ending": ending, "urgent": urgent,
                                "dismiss_after_s": dismiss_after_s, "stale_after_s": stale_after_s,
                                "content_state": content_state, "alert": alert})
        self.order.append(("end" if ending else "update", channel_id))
        if self._broadcast_results:
            return self._broadcast_results.pop(0)
        return Sent(token=channel_id, ok=True, status=200)

    async def start_live_activity(self, **kw):
        sent = await super().start_live_activity(**kw)
        self.order.append(("start", kw.get("channel_id") or ""))
        return sent


@pytest.fixture
def state(tmp_path) -> HubState:
    return HubState(path=tmp_path / "hub_state.json")


def _notices(state, live, **kw):
    sender = ChannelSender(state, **kw)
    return PrintNotices(state, sender, printers=_provider(live)), sender


def _phone(state, *, reports=False):
    state.register_start_token("STARTTOKEN01", device="phone-1", apns_environment=PROD,
                               reports_channel_cards=reports)


# ---- the start -------------------------------------------------------------------------------------------------

async def test_a_new_print_starts_a_card_on_a_new_channel_dated_by_the_hub(state):
    """MUTATION: pass no `channel_id` to `start_live_activity` -> the start has no channel."""
    _phone(state)
    live = [printer(pid="u1", name="U1", st="printing", progress=0.02)]
    notices, sender = _notices(state, live)
    assert await notices.start_card("print_started", now=T0)
    assert sender.created == ["CHANNEL0001=="]
    assert sender.starts[0]["channel"] == "CHANNEL0001=="
    assert sender.starts[0]["content_state"]["channelId"] == "CHANNEL0001=="     # the app learns its channel
    card = state.channel_card(PROD)
    assert card["channel"] == "CHANNEL0001==" and card["started_ts"] == T0 and card["by"] == "hub"
    # No token pending window is opened: the hub does not wait on the phone for anything.
    assert state.start_pending_since() is None


async def test_updates_reach_the_channel_card_with_no_token_from_the_phone(state):
    """THE BUG. MUTATION: drop `_send_channel_tile` from `_tile` -> nothing reaches the card."""
    _phone(state)
    live = [printer(pid="u1", name="U1", st="printing", progress=0.16, layer=9, total=49)]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    assert state.activities() == []                 # the phone never reported a token...
    live[0] = printer(pid="u1", name="U1", st="printing", progress=0.87, layer=36, total=49)
    await notices._tile(live[0], "update", now=T0 + 4 * 3600)
    ups = [b for b in sender.broadcasts if not b["ending"]]
    assert ups and ups[-1]["channel"] == "CHANNEL0001=="     # ...and the card is still updated
    assert ups[-1]["content_state"]["prints"][0]["progress"] == 0.87
    assert ups[-1]["stale_after_s"] == pn.STALE_AFTER_S


async def test_never_a_second_card_while_one_is_listening(state):
    """MUTATION: drop the `card is not None ... continue` guard in `start_card` -> a second start."""
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    assert not await notices.start_card("print_started", now=T0 + 60)
    assert len(sender.starts) == 1 and len(sender.created) == 1


async def test_two_starts_at_the_same_moment_make_one_card(state):
    """Review of #623. MUTATION: drop `_card_lock` from `start_card` -> two channels, two starts, two cards."""
    import asyncio
    _phone(state)
    live = [printer(pid="u1", st="printing"), printer(pid="a1", st="printing")]
    notices, sender = _notices(state, live)
    real_create = sender.create_channel

    async def slow_create(env):
        await asyncio.sleep(0.01)
        return await real_create(env)
    sender.create_channel = slow_create
    await asyncio.gather(notices.start_card("print_started", now=T0), notices.start_card("print_started", now=T0))
    assert len(sender.starts) == 1 and len(sender.created) == 1


async def test_a_token_card_from_an_older_app_is_not_doubled_by_a_channel_card(state):
    _phone(state)
    state.register_activity(FLEET, "APPTOKEN0001", activity_id="act-1", now=T0)
    notices, sender = _notices(state, [printer(pid="u1", st="printing")])
    assert not await notices.start_card("print_started", now=T0)
    assert sender.starts == [] and sender.created == []


# ---- retiring on the hub's own clock ---------------------------------------------------------------------------

async def test_the_card_is_retired_by_the_hubs_clock_old_card_ended_before_the_new_one_starts(state):
    """MUTATION: start the new card before ending the old one in `start_card` -> the order assertion fails.
    MUTATION: date the card from anything but the start push -> not retired at 7h45m."""
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S - 120)
    assert len(sender.starts) == 1                   # not yet
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S + 1)
    assert sender.order[-2:] == [("end", "CHANNEL0001=="), ("start", "CHANNEL0002==")]
    end = [b for b in sender.broadcasts if b["ending"]][-1]
    assert end["dismiss_after_s"] == 0 and end["alert"] is None
    card = state.channel_card(PROD)
    assert card["channel"] == "CHANNEL0002==" and card["started_ts"] == T0 + pn.CARD_RETIRE_AFTER_S + 1


async def test_an_end_that_apple_did_not_accept_means_no_new_card(state):
    """Two cards is worse than a late one. MUTATION: ignore `_end_channel`'s False -> a second card starts."""
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live,
                               broadcast_results=[Sent(token="x", ok=False, status=500, detail="InternalServerError")])
    await notices.start_card("print_started", now=T0)
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S + 1)
    assert len(sender.starts) == 1
    assert state.channel_card(PROD)["channel"] == "CHANNEL0001=="      # kept, tried again on the next walk


async def test_a_retired_card_with_nothing_running_is_ended_and_not_restarted(state):
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    live[0] = printer(pid="u1", st="complete", file=None)
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S + 1)
    assert sender.order[-1] == ("end", "CHANNEL0001==") and len(sender.starts) == 1
    assert state.channel_card(PROD) is None


async def test_the_last_print_finishing_ends_the_channel_card_and_lets_it_linger(state):
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    done = printer(pid="u1", st="complete", progress=1.0)
    live[0] = done
    await notices._tile(done, "print_complete", now=T0 + 3600)
    end = sender.broadcasts[-1]
    assert end["ending"] and end["dismiss_after_s"] == pn.LINGER_AFTER_S and end["alert"]
    assert state.channel_card(PROD) is None


# ---- never blind: recovery ---------------------------------------------------------------------------------------

async def test_a_card_that_never_reports_in_is_ended_and_started_again_once(state):
    """MUTATION: drop `recover` from `_tend_channel_cards` -> no restart after 15 min."""
    _phone(state, reports=True)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + pn.CHANNEL_CARD_CONFIRM_S - 30)
    assert len(sender.starts) == 1
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + pn.CHANNEL_CARD_CONFIRM_S + 1)
    assert sender.order[-2:] == [("end", "CHANNEL0001=="), ("start", "CHANNEL0002==")]
    # ONCE: the restarted card is marked, so silence after it is not answered with a flickering card.
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + 3 * pn.CHANNEL_CARD_CONFIRM_S)
    assert len(sender.starts) == 2


async def test_a_confirmed_card_and_an_older_apps_card_are_never_restarted_on_silence(state):
    for reports, confirm in ((True, True), (False, False)):
        st = HubState(path=state.path.parent / f"s-{reports}.json")
        _phone(st, reports=reports)
        notices, sender = _notices(st, [printer(pid="u1", st="printing")])
        await notices.start_card("print_started", now=T0)
        if confirm:
            assert st.report_channel_card(PROD, "CHANNEL0001==", now=T0 + 30)
        notices._retire_checked_at = 0
        await notices._retire_expiring_cards(now=T0 + 2 * pn.CHANNEL_CARD_CONFIRM_S)
        assert len(sender.starts) == 1, (reports, confirm)


async def test_a_channel_start_that_reached_no_phone_is_tried_again_later(state):
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live, start_results=[Sent(token="t", ok=False, status=500, detail="x")])
    assert not await notices.start_card("print_started", now=T0)
    assert state.channel_card(PROD) is None
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + pn.CHANNEL_START_RETRY_S + 1)
    assert len(sender.starts) == 2 and state.channel_card(PROD) is not None


# ---- fallback --------------------------------------------------------------------------------------------------

async def test_a_refused_channel_falls_back_to_the_token_route_and_is_not_asked_again_at_once(state, caplog):
    """Broadcast not switched on in Apple's portal: the hub behaves exactly as before, and says why once."""
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live, create_raises="Apple refused to create a channel (403)")
    assert await notices.start_card("print_started", now=T0)
    assert sender.starts[0]["channel"] is None and state.start_pending_since() == T0
    assert "per-card" in caplog.text or "own token" in caplog.text
    assert await notices.channel_for_app(PROD, now=T0 + 60) is None
    assert state.channel_failed(PROD) is not None


# ---- priority --------------------------------------------------------------------------------------------------

async def test_one_update_an_hour_goes_at_priority_10(state):
    """MUTATION: never pass `urgent` -> no update ever goes at 10; drop the hour gate -> every one does."""
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    for t in (T0 + 300, T0 + 600, T0 + 300 + pn.URGENT_TILE_EVERY_S):
        await notices._tile(live[0], "update", now=t)
    assert [b["urgent"] for b in sender.broadcasts if not b["ending"]] == [True, False, True]


# ---- what the app reports --------------------------------------------------------------------------------------

def test_the_app_can_confirm_only_the_current_channel_and_an_app_card_keeps_its_older_start(state):
    state.set_channel_current(PROD, "OLDCHANNEL==", now=T0)
    state.set_channel_current(PROD, "NEWCHANNEL==", now=T0 + 10)
    assert not state.report_channel_card(PROD, "OLDCHANNEL==", now=T0 + 20)
    assert state.report_channel_card(PROD, "NEWCHANNEL==", started_ts=T0 + 5, now=T0 + 20)
    card = state.channel_card(PROD)
    assert card["by"] == "app" and card["confirmed"] and card["started_ts"] == T0 + 5


async def test_finished_channels_are_deleted_at_apple_after_the_stored_end_has_expired(state):
    _phone(state)
    live = [printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S + 1)
    notices._retire_checked_at = 0
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S + pn.CHANNEL_DELETE_AFTER_S + 2)
    assert sender.deleted == ["CHANNEL0001=="]
    assert ("production", "CHANNEL0001==") not in state.channels_to_delete(0, now=T0 + 10**6)


# ---- the real sender's requests --------------------------------------------------------------------------------

class ChannelTransport(FakeTransport):
    def __init__(self, *answers, request_answer=(201, "", {"apns-channel-id": "Q2hhbm5lbA=="})):
        super().__init__(*answers)
        self.request_answer = request_answer
        self.requests: list[dict] = []

    async def request(self, method, url, *, headers, body):
        self.requests.append({"method": method, "url": url, "headers": headers,
                              "body": json.loads(body) if body else None})
        return self.request_answer


async def test_creating_a_channel_is_the_request_apple_documents():
    t = ChannelTransport()
    s, _ = real_sender(transport=t)
    assert await s.create_channel(PROD) == "Q2hhbm5lbA=="
    r = t.requests[0]
    assert r["method"] == "POST"
    assert r["url"] == f"https://{CHANNEL_MANAGE_HOSTS[PROD]}/1/apps/com.owlkaltd.printerpilot/channels"
    assert r["body"] == {"message-storage-policy": 1, "push-type": "LiveActivity"}
    assert r["headers"]["authorization"].startswith("bearer ")


async def test_a_refused_channel_raises_a_plain_reason_and_never_quotes_the_key():
    t = ChannelTransport(request_answer=(403, '{"reason":"Forbidden"}', {}))
    s, _ = real_sender(transport=t)
    with pytest.raises(PushError) as e:
        await s.create_channel(PROD)
    assert "Forbidden" in e.value.reason and "BEGIN" not in e.value.reason


async def test_a_broadcast_is_the_request_apple_documents():
    t = ChannelTransport()
    s, _ = real_sender(transport=t)
    sent = await s.broadcast_live_activity(channel_id="Q2hhbm5lbA==", environment=PROD,
                                           content_state={"prints": []}, stale_after_s=900)
    assert sent.ok and "Q2hhbm5lbA==" not in repr(sent)
    call = t.calls[0]
    assert call["url"] == f"https://{BROADCAST_HOSTS[PROD]}/4/broadcasts/apps/com.owlkaltd.printerpilot"
    h = call["headers"]
    assert h["apns-channel-id"] == "Q2hhbm5lbA==" and h["apns-push-type"] == "liveactivity"
    assert h["apns-priority"] == "5" and int(h["apns-expiration"]) > 0
    assert call["payload"]["aps"]["event"] == "update" and "stale-date" in call["payload"]["aps"]
    await s.broadcast_live_activity(channel_id="Q2hhbm5lbA==", environment=PROD, content_state={}, urgent=True)
    assert t.calls[1]["headers"]["apns-priority"] == "10"


async def test_a_start_on_a_channel_asks_for_no_token():
    t = ChannelTransport()
    s, _ = real_sender(transport=t)
    await s.start_live_activity(start_token="STARTTOKEN01", apns_environment=PROD, attributes_type="A",
                                attributes={}, content_state={}, stale_after_s=900, alert=("t", "b"),
                                channel_id="Q2hhbm5lbA==")
    aps = t.calls[0]["payload"]["aps"]
    assert aps["input-push-channel"] == "Q2hhbm5lbA==" and "input-push-token" not in aps
    await s.start_live_activity(start_token="STARTTOKEN01", apns_environment=PROD, attributes_type="A",
                                attributes={}, content_state={}, stale_after_s=900, alert=("t", "b"))
    assert t.calls[1]["payload"]["aps"]["input-push-token"] == 1


# ---- the app's routes ------------------------------------------------------------------------------------------

@pytest.fixture
async def hub(isolated_dirs):
    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.camera import CameraHub
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.executor import Executor
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.recorder import RecordingStore
    from printerpilot_hub.server import Context, build_app
    from fakes import ManagedFake

    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    st = HubState(path=isolated_dirs / "hub_state.json")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec, tokens=TokenStore(),
                  started=time.time(), state=st,
                  notices=PrintNotices(st, ChannelSender(st), printers=mgr.printers))
    auth = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.session.headers["Authorization"] = f"Bearer {auth}"
    yield client, ctx
    await client.close()


async def test_the_app_gets_the_current_channel_and_can_confirm_its_card(hub):
    client, ctx = hub
    r = await client.post("/v1/live-activity-channel", json={"apns_environment": PROD})
    assert r.status == 200
    channel = (await r.json())["channel_id"]
    assert channel == ctx.state.channel_current(PROD)
    r = await client.post("/v1/live-activity-channel-card",
                          json={"channel_id": channel, "apns_environment": PROD, "started_at": time.time() - 5})
    assert (await r.json())["ok"] is True and ctx.state.channel_card(PROD)["confirmed"]
    r = await client.post("/v1/live-activity-channel-card", json={"channel_id": "NOTCURRENT==", "apns_environment": PROD})
    assert (await r.json())["ok"] is False


async def test_the_start_token_route_records_that_the_app_confirms_its_cards(hub):
    client, ctx = hub
    r = await client.post("/v1/live-activity-start-token",
                          json={"token": "abcdef0123456789", "apns_environment": PROD, "reports_channel_cards": True})
    assert r.status == 200
    assert ctx.state.start_tokens()[0]["reports_channel_cards"] is True
