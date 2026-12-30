"""Wave 3, feature (c): "A1: first layer down", once per job, never after a restart or a resume, and its own switch."""
from __future__ import annotations

from datetime import datetime, timezone

from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.state import EVENT_TO_PREF, PREF_EVENTS, HubState

from test_print_notices import FakeSender

T0 = 1_791_000_000.0
STARTED = datetime.fromtimestamp(T0 - 60, timezone.utc).isoformat().replace("+00:00", "Z")


def a1(layer=None, progress=0.0, state="printing", file="cube.3mf", started=STARTED):
    job = {"file": file, "started_at": started, "progress": progress}
    if layer is not None:
        job["layer"] = layer
    return {"id": "a1", "name": "A1", "state": state, "online": True, "job": job, "alerts": []}


def made(tmp_path, **kw):
    state = HubState(path=tmp_path / "hub_state.json")
    sender = FakeSender(state, **kw)
    return state, sender, PrintNotices(state, sender)


def firsts(sender):
    return [a for a in sender.alerts if a["event"] == "first_layer_done"]


async def test_it_fires_once_when_layer_2_is_reached(tmp_path):
    state, sender, n = made(tmp_path)
    for layer in (0, 1, 2, 3, 4):
        await n.announce_conditions(a1(layer=layer), now=T0 + layer)
    got = firsts(sender)
    assert len(got) == 1
    assert got[0]["title"] == "A1: first layer down"
    assert got[0]["body"] == "Have a look before you leave it."
    assert got[0]["category"] == "PP_PRINTER"
    assert got[0]["data"] == {"printerId": "a1", "event": "first_layer_done"}


async def test_not_before_layer_2(tmp_path):
    _, sender, n = made(tmp_path)
    await n.announce_conditions(a1(layer=0), now=T0)
    await n.announce_conditions(a1(layer=1), now=T0 + 1)
    assert firsts(sender) == []


async def test_it_does_not_fire_after_a_hub_restart_mid_job(tmp_path):
    state, sender, n = made(tmp_path)
    await n.announce_conditions(a1(layer=1), now=T0)
    await n.announce_conditions(a1(layer=2), now=T0 + 1)
    assert len(firsts(sender)) == 1
    # a new hub process: same state file, nothing in memory
    sender2 = FakeSender(state)
    n2 = PrintNotices(state, sender2)
    await n2.announce_conditions(a1(layer=5), now=T0 + 100)
    await n2.announce_conditions(a1(layer=6), now=T0 + 101)
    assert firsts(sender2) == []


async def test_it_does_not_fire_for_a_job_first_seen_already_past_its_first_layer(tmp_path):
    """A resumed job (or a hub started mid-print that had never sent it): the moment has passed, so it is not news."""
    _, sender, n = made(tmp_path)
    await n.announce_conditions(a1(layer=40), now=T0)
    await n.announce_conditions(a1(layer=41), now=T0 + 1)
    assert firsts(sender) == []


async def test_a_pause_and_resume_in_the_same_job_does_not_fire_it_again(tmp_path):
    _, sender, n = made(tmp_path)
    await n.announce_conditions(a1(layer=1), now=T0)
    await n.announce_conditions(a1(layer=2), now=T0 + 1)
    await n.announce_conditions(a1(layer=3, state="paused"), now=T0 + 2)
    await n.announce_conditions(a1(layer=3), now=T0 + 3)
    assert len(firsts(sender)) == 1


async def test_the_next_job_fires_again(tmp_path):
    _, sender, n = made(tmp_path)
    await n.announce_conditions(a1(layer=1), now=T0)
    await n.announce_conditions(a1(layer=2), now=T0 + 1)
    await n.announce_conditions({"id": "a1", "name": "A1", "state": "idle", "online": True, "job": None}, now=T0 + 2)
    later = datetime.fromtimestamp(T0 + 3600, timezone.utc).isoformat().replace("+00:00", "Z")
    await n.announce_conditions(a1(layer=0, file="other.3mf", started=later), now=T0 + 3601)
    await n.announce_conditions(a1(layer=2, file="other.3mf", started=later), now=T0 + 3700)
    assert len(firsts(sender)) == 2


async def test_with_no_layer_it_fires_at_2_percent_and_3_minutes(tmp_path):
    _, sender, n = made(tmp_path)
    await n.announce_conditions(a1(progress=0.0), now=T0)
    await n.announce_conditions(a1(progress=0.05), now=T0 + 60)        # 2 min since start: not yet
    assert firsts(sender) == []
    await n.announce_conditions(a1(progress=0.01), now=T0 + 200)       # 3 min, but under 2 %
    assert firsts(sender) == []
    await n.announce_conditions(a1(progress=0.02), now=T0 + 200)
    assert len(firsts(sender)) == 1


async def test_it_follows_its_switch_and_is_on_by_default(tmp_path):
    assert "first_layer_done" in PREF_EVENTS and EVENT_TO_PREF["first_layer_done"] == "first_layer_done"
    state, sender, n = made(tmp_path)
    assert state.prefs()["events"]["first_layer_done"] is True
    state.set_prefs({"events": {"first_layer_done": False}})
    await n.announce_conditions(a1(layer=1), now=T0)
    await n.announce_conditions(a1(layer=2), now=T0 + 1)
    assert firsts(sender) == []
    # switched off is the customer's choice, not a failure: it is not retried when switched back on later in the job
    state.set_prefs({"events": {"first_layer_done": True}})
    await n.announce_conditions(a1(layer=3), now=T0 + 120)
    assert firsts(sender) == []


async def test_a_failed_send_is_tried_again_not_lost(tmp_path):
    from printerpilot_hub.push import Sent
    state, sender, n = made(tmp_path, results=[Sent(token="P", ok=False, status=500, detail="InternalServerError")])
    await n.announce_conditions(a1(layer=1), now=T0)
    await n.announce_conditions(a1(layer=2), now=T0 + 1)
    assert len(firsts(sender)) == 1
    await n.announce_conditions(a1(layer=3), now=T0 + 10)               # inside the retry gap
    assert len(firsts(sender)) == 1
    sender._results = None                                              # Apple is back
    await n.announce_conditions(a1(layer=4), now=T0 + 70)
    await n.announce_conditions(a1(layer=5), now=T0 + 140)
    assert len(firsts(sender)) == 2


async def test_a_wobbling_klipper_start_time_is_still_one_job(tmp_path):
    """Moonraker's `started_at` moves by a second on every read (alert_state.JOB_DRIFT_S)."""
    _, sender, n = made(tmp_path)
    for i, layer in enumerate((1, 2, 3)):
        started = datetime.fromtimestamp(T0 - 60 + i, timezone.utc).isoformat().replace("+00:00", "Z")
        await n.announce_conditions(a1(layer=layer, started=started), now=T0 + i)
    n2 = PrintNotices(n.state, sender)
    started = datetime.fromtimestamp(T0 - 57, timezone.utc).isoformat().replace("+00:00", "Z")
    await n2.announce_conditions(a1(layer=1, started=started), now=T0 + 5)
    await n2.announce_conditions(a1(layer=4, started=started), now=T0 + 6)
    assert len(firsts(sender)) == 1
