"""A lock-screen card must never be left frozen by iOS's eight-hour Live Activity limit.

iOS ends a Live Activity at eight hours. Apple then answers the next update with 410, the token is dropped, and
nothing can end or correct the card left on the lock screen. So the hub ends and dismisses the card itself 15 minutes
before the limit.
"""
from __future__ import annotations

import pytest

from printerpilot_hub import print_notices as pn
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.push import Sent
from printerpilot_hub.state import HubState

from test_print_notices import FakeSender, _provider, printer

T0 = 1_800_000_000.0


@pytest.fixture
def state(tmp_path) -> HubState:
    return HubState(path=tmp_path / "hub_state.json")


def test_a_reposted_token_keeps_its_first_seen_time(state):
    """The app re-posts the SAME token on every relaunch. MUTATION: always write `started_ts = stamp`."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "TOK", now=T0)
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "TOK", now=T0 + 5 * 3600)
    assert [a["started_ts"] for a in state.activities()] == [T0]
    # A NEW token is a new activity, with a new clock.
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "TOK2", now=T0 + 6 * 3600)
    assert [(a["token"], a["started_ts"]) for a in state.activities()] == [("TOK2", T0 + 6 * 3600)]


def test_a_record_with_no_start_time_is_never_retired_on_a_guess(state):
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "OLD", now=T0)
    doc = state._load()
    doc["activities"][0].pop("started_ts")
    state._save(doc)
    assert state.activities_older_than(0, now=T0 + 10 * 3600) == []


async def test_the_card_is_ended_and_dismissed_before_the_eight_hour_limit(state):
    """MUTATION: remove the `_retire_expiring_cards` call from `announce_conditions` -> nothing is ended."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET", now=T0)
    live = [printer(pid="bambu-h3c", name="Bambu H3C", st="printing", progress=0.98)]
    sender = FakeSender(state)
    notices = PrintNotices(state, sender, printers=_provider(live))

    # Seven and a half hours in: still live, nothing sent by the retirement.
    await notices._retire_expiring_cards(now=T0 + 7.5 * 3600)
    assert [a for a in sender.activities if a["ending"]] == []
    assert state.activity_tokens(HubState.FLEET_ACTIVITY_ID) == ["FLEET"]

    # Past the retire point and before iOS's eight hours, through the real per-tick entry point.
    at = T0 + pn.CARD_RETIRE_AFTER_S + 1
    assert at < T0 + 8 * 3600
    await notices.announce_conditions(live[0], now=at)
    ends = [a for a in sender.activities if a["ending"]]
    assert len(ends) == 1
    assert ends[0]["token"] == "FLEET"
    assert ends[0]["dismiss_after_s"] == 0, "the card must go at once, not linger frozen"
    assert ends[0]["alert"] is None, "retiring a card is housekeeping, never a buzz"
    assert state.activity_tokens(HubState.FLEET_ACTIVITY_ID) == []

    # And it is not retired twice.
    await notices._retire_expiring_cards(now=at + 3600)
    assert len([a for a in sender.activities if a["ending"]]) == 1


async def test_a_failed_retirement_keeps_the_token_to_try_again(state):
    """A network failure is not Apple saying the card is gone. MUTATION: drop the token unconditionally."""
    state.register_activity(HubState.FLEET_ACTIVITY_ID, "FLEET", now=T0)
    sender = FakeSender(state, activity_results=[Sent(token="FLEET", ok=False, detail="could not reach Apple")])
    notices = PrintNotices(state, sender, printers=_provider([]))
    await notices._retire_expiring_cards(now=T0 + pn.CARD_RETIRE_AFTER_S + 1)
    assert state.activity_tokens(HubState.FLEET_ACTIVITY_ID) == ["FLEET"]
