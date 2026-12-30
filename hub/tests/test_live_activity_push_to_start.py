"""The hub STARTS the lock-screen card itself for a new print (ActivityKit push-to-start).

Before this a new print, or a print that outlasted the 7h45m retirement, only got a card when the user opened the app. Now the
app posts its push-to-start token and the hub sends one `start` push. Pinned: a start goes on a new print; never twice (a
registered card, or a start still waiting for its card's token); never for a print that is no longer running; again after a
retirement while a print is still going; a 410 drops the start token; the payload is the contract the app decodes; and the
card's age survives a token reissued mid-card.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from printerpilot_hub import print_notices as pn
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.push import Sent
from printerpilot_hub.state import HubState

from test_print_notices import FakeSender, _provider, printer
from test_push import FakeTransport

T0 = 1_800_000_000.0
FLEET = HubState.FLEET_ACTIVITY_ID
ROOT = Path(__file__).resolve().parents[2]


class StartSender(FakeSender):
    def __init__(self, state, *, start_results=None, **kw):
        super().__init__(state, **kw)
        self.starts: list[dict] = []
        self._start_results = list(start_results) if start_results else None

    async def start_live_activity(self, *, start_token, apns_environment, attributes_type, attributes,
                                  content_state, stale_after_s, alert, channel_id=None):
        self.starts.append({"token": start_token, "env": apns_environment, "type": attributes_type,
                            "attributes": attributes, "content_state": content_state, "alert": alert,
                            "channel": channel_id})
        if self._start_results:
            return self._start_results.pop(0)
        return Sent(token=start_token, ok=True, status=200)


@pytest.fixture
def state(tmp_path) -> HubState:
    return HubState(path=tmp_path / "hub_state.json")


def _notices(state, live, **kw):
    sender = StartSender(state, **kw)
    return PrintNotices(state, sender, printers=_provider(live)), sender


async def test_a_new_print_starts_a_card_when_none_is_registered(state):
    """MUTATION: drop the `start_card` call from `announce` -> no start."""
    state.register_start_token("STARTTOK", device="phone-1", apns_environment="sandbox")
    live = [printer(pid="a1", name="A1", st="printing", progress=0.01)]
    notices, sender = _notices(state, live)
    await notices.announce(live[0], "print_started")
    assert len(sender.starts) == 1
    s = sender.starts[0]
    assert s["token"] == "STARTTOK" and s["env"] == "sandbox"
    assert s["type"] == "PrintActivityAttributes"
    assert s["attributes"] == {"shape": "fleet", "printerId": ""}
    assert [r["printerId"] for r in s["content_state"]["prints"]] == ["a1"]
    assert s["content_state"]["runningCount"] == 1


async def test_never_a_second_card(state):
    """A registered card gets the row by update; a start waiting for its card's token is not repeated.
    MUTATION: remove the pending check -> the second print sends a second start (two cards)."""
    state.register_start_token("STARTTOK")
    live = [printer(pid="a1", st="printing"), printer(pid="u1", st="printing")]
    notices, sender = _notices(state, live)
    await notices.start_card("print_started", now=T0)
    await notices.start_card("print_started", now=T0 + 60)          # second print, card not yet reported in
    assert len(sender.starts) == 1
    # Survives a hub restart inside the window (the pending mark is saved).
    notices2, sender2 = _notices(state, live)
    await notices2.start_card("print_started", now=T0 + 120)
    assert sender2.starts == []
    # The phone posts the card's token: from now on it is updates, never a start.
    state.register_activity(FLEET, "CARDTOK", activity_id="ACT-1", now=T0 + 30)
    await notices2.start_card("print_started", now=T0 + pn.CARD_START_PENDING_S + 1)
    assert sender2.starts == []


async def test_a_finished_or_cancelled_job_never_gets_a_card(state):
    """The printers are re-read when the start is decided. MUTATION: skip the `running` check -> a start."""
    state.register_start_token("STARTTOK")
    ended = printer(pid="a1", st="cancelled")
    notices, sender = _notices(state, [ended, printer(pid="u1", st="complete")])
    await notices.announce(printer(pid="a1", st="printing"), "print_started")   # the event said started; it is over
    assert sender.starts == []
    assert state.start_pending_since() is None


async def test_no_start_token_does_nothing_and_says_so_once(state, caplog):
    live = [printer(pid="a1", st="printing")]
    notices, sender = _notices(state, live)
    caplog.set_level("INFO", logger="printerpilot.notices")
    await notices.start_card("print_started", now=T0)
    await notices.start_card("print_started", now=T0 + 1)
    assert sender.starts == []
    assert sum("push-to-start token" in r.getMessage() for r in caplog.records) == 1


async def test_a_retired_card_is_restarted_while_the_print_is_still_running(state):
    """MUTATION: drop the `start_card` call from `_retire_expiring_cards` -> a long print loses its card."""
    state.register_start_token("STARTTOK")
    state.register_activity(FLEET, "OLDCARD", activity_id="ACT-1", now=T0)
    live = [printer(pid="h3c", name="Bambu H3C", st="printing", progress=0.6)]
    notices, sender = _notices(state, live)
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S + 1)
    assert [a["token"] for a in sender.activities if a["ending"]] == ["OLDCARD"]
    assert len(sender.starts) == 1
    assert "still printing" in sender.starts[0]["alert"][1]


async def test_a_retired_card_with_nothing_running_is_not_restarted(state):
    state.register_start_token("STARTTOK")
    state.register_activity(FLEET, "OLDCARD", now=T0)
    notices, sender = _notices(state, [printer(pid="h3c", st="complete")])
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S + 1)
    assert sender.starts == []


async def test_a_start_that_reached_no_phone_can_be_tried_again(state):
    state.register_start_token("STARTTOK")
    live = [printer(pid="a1", st="printing")]
    notices, sender = _notices(state, live,
                               start_results=[Sent(token="STARTTOK", ok=False, detail="could not reach Apple")])
    await notices.start_card("print_started", now=T0)
    assert state.start_pending_since() is None
    await notices.start_card("print_started", now=T0 + 5)
    assert len(sender.starts) == 2


def test_start_tokens_are_one_per_phone_and_dropped_on_request(state):
    state.register_start_token("AAAA1111", device="phone-1")
    state.register_start_token("BBBB2222", device="phone-1")          # reissued on the same phone
    state.register_start_token("CCCC3333", device="phone-2")
    assert [t["token"] for t in state.start_tokens()] == ["BBBB2222", "CCCC3333"]
    assert state.drop_start_token("BBBB2222")
    assert [t["token"] for t in state.start_tokens()] == ["CCCC3333"]


# ---- the sender: the payload and the 410 ---------------------------------------------------------------------------

def _sender(state, answers):
    from test_push import sender
    return sender(state, transport=FakeTransport(*answers))[0]


async def test_the_start_push_is_the_shape_apple_and_the_app_expect(state):
    sender = _sender(state, [(200, "")])
    sent = await sender.start_live_activity(start_token="STARTTOK", apns_environment="sandbox",
                                            attributes_type="PrintActivityAttributes",
                                            attributes={"shape": "fleet", "printerId": ""},
                                            content_state={"prints": [], "updatedAt": 1.0},
                                            stale_after_s=900, alert=("Print started", "x has begun."))
    assert sent.ok
    post = sender._transport.calls[0]
    assert "sandbox" in post["url"] and post["url"].endswith("/STARTTOK")
    assert post["headers"]["apns-push-type"] == "liveactivity"
    assert post["headers"]["apns-topic"].endswith(".push-type.liveactivity")
    aps = post["payload"]["aps"]
    assert aps["event"] == "start"
    assert aps["attributes-type"] == "PrintActivityAttributes"
    assert aps["attributes"] == {"shape": "fleet", "printerId": ""}
    assert aps["content-state"] == {"prints": [], "updatedAt": 1.0}
    assert aps["alert"] == {"title": "Print started", "body": "x has begun."}
    assert aps["stale-date"] == aps["timestamp"] + 900


async def test_a_410_drops_the_start_token(state):
    """MUTATION: `forget="drop_activity"` in `start_live_activity` -> the dead start token is kept for ever."""
    state.register_start_token("STARTTOK")
    sender = _sender(state, [(410, '{"reason":"ExpiredToken"}')])
    sent = await sender.start_live_activity(start_token="STARTTOK", apns_environment=None,
                                            attributes_type="PrintActivityAttributes", attributes={},
                                            content_state={}, stale_after_s=None, alert=("a", "b"))
    assert not sent.ok and sent.dropped
    assert state.start_tokens() == []


def test_the_attributes_match_the_swift_declaration():
    """`attributes-type` and the static keys are a contract with the app: a wrong one and iOS drops the start."""
    src = (ROOT / "PrinterPilot/Shared/PrintActivityAttributes.swift").read_text()
    assert f"struct {pn.ATTRIBUTES_TYPE}: ActivityAttributes" in src
    block = src[src.index("struct PrintActivityAttributes: ActivityAttributes {"):]
    static = re.findall(r"^    var (\w+): ", block, re.M)      # four-space indent: the static half, not ContentState
    assert static == ["shape", "printerId"], f"the static half of PrintActivityAttributes is now {static}"
    assert set(pn.FLEET_ATTRIBUTES) == {"shape", "printerId"}
    assert 'case fleet' in src and pn.FLEET_ATTRIBUTES["shape"] == "fleet"


# ---- the #606 review nit: the card's age, not the token's ----------------------------------------------------------

def test_a_reissued_token_for_the_same_card_keeps_the_cards_age(state):
    """MUTATION: match only on `token` in `register_activity` -> the reissue resets the clock to T0+3h."""
    state.register_activity(FLEET, "TOK1", activity_id="ACT-1", now=T0)
    state.register_activity(FLEET, "TOK2", activity_id="ACT-1", now=T0 + 3 * 3600)
    assert [(a["token"], a["started_ts"]) for a in state.activities()] == [("TOK2", T0)]
    # A different card is a new clock.
    state.register_activity(FLEET, "TOK3", activity_id="ACT-2", now=T0 + 4 * 3600)
    assert [(a["token"], a["started_ts"]) for a in state.activities()] == [("TOK3", T0 + 4 * 3600)]


def test_a_hub_started_card_is_dated_from_the_start_push(state):
    """The phone may post the new card's token late; the card's age counts from the start push (the safe side)."""
    state.mark_start_sent(now=T0)
    state.register_activity(FLEET, "NEWCARD", activity_id="ACT-9", now=T0 + 120)
    assert state.activities()[0]["started_ts"] == T0
    assert state.start_pending_since() is None
