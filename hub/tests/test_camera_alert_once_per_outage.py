"""ONE camera alert per outage, not one every few minutes.

The H3C's camera stopped answering at 08:30 that morning and the hub pushed "recording has stopped" at 08:43, 08:50 and
on. The episode kept ENDING: a stray picture got through now and then, the printer dropped off the network for a moment,
or the self-repair attempt count cycled back under its threshold ("still mending", so no alert). Each of those removed
the alert, which ends the episode in `state.due_conditions`, so three minutes later the same dead camera was news again.

Driven through the REAL Recorder, the REAL PrintNotices and the REAL HubState condition book, counting the pushes that
reach the sender, which is what reaches his phone.
"""
from __future__ import annotations

import io

import pytest

from printerpilot_hub import recorder as rmod
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.recorder import Recorder, RecordingStore
from printerpilot_hub.state import HubState

from test_print_notices import FakeSender


def jpeg():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 200, 10)).save(out, "JPEG")
    return out.getvalue()


class World:
    """One printer, one camera. The camera's health and the printer's reachability are set by the test."""

    def __init__(self):
        self.t = 5_000_000.0
        self.state = "printing"
        self.online = True
        self.camera_ok = True
        self.one_picture = False         # the next snapshot succeeds once, then the camera is dead again
        self.attempts = rmod.RECOVERY_ATTEMPTS_BEFORE_ASKING   # what the self-repair reports: it has tried, and failed

    def printer(self):
        if not self.online:
            return {"id": "h3c", "name": "Bambu H3C", "state": "offline", "online": False,
                    "alerts": [{"id": "offline", "at": "x", "level": "warn", "text": "The hub cannot reach this printer."}],
                    "cameras": [{"id": "h3c-cam"}], "job": None}
        return {"id": "h3c", "name": "Bambu H3C", "state": self.state, "online": True, "alerts": [],
                "cameras": [{"id": "h3c-cam"}], "job": {"file": "dragon.3mf", "layer": 40}}

    async def snap(self, cid):
        if self.camera_ok:
            return jpeg()
        if self.one_picture:
            self.one_picture = False
            return jpeg()
        raise OSError("rtsp 192.168.50.15:322 did not answer")

    def recovery(self, cid):
        return {"attempts": self.attempts, "last_problem": "The camera could not be reached.",
                "tried": [{"action": "reopened the camera", "outcome": "no answer"}]}


@pytest.fixture
async def rig(isolated_dirs, tmp_path):
    w = World()
    state = HubState(path=tmp_path / "hub_state.json")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    store = RecordingStore(min_free_bytes=1)

    async def sources():
        return [w.printer()]
    rec = Recorder(store, sources, w.snap, clock=lambda: w.t, on_recording_stopped=notices.announce_recording_stopped,
                   camera_recovery=w.recovery)
    await rec.startup()
    rec._last_tick_done = w.t
    await rec.tick()
    rec._last_tick_done = w.t
    return w, rec, sender, state


async def run_for(w, rec, seconds, *, every=None):
    """Advance the clock in 5 s passes (the recorder's cadence) and look with the watchdog every 15 s, exactly as
    production interleaves them. `every(elapsed)` lets the test change the world as time passes."""
    elapsed = 0.0
    while elapsed < seconds:
        w.t += 5.0
        elapsed += 5.0
        if every is not None:
            every(elapsed)
        await rec.tick()
        rec._last_tick_done = w.t
        if int(elapsed) % 15 == 0:
            await rec.watch_once()


def recording_pushes(sender):
    return [a for a in sender.alerts if a["event"] == "recording_stopped"]


async def test_a_camera_dead_for_25_minutes_with_everything_that_used_to_end_the_episode_buzzes_once(rig):
    """MUTATION (each goes red on its own): end the episode on a single picture; on the printer going offline; or on
    `_silent_camera_text` returning None while still mending (all three were the code before this change)."""
    w, rec, sender, _state = rig
    w.camera_ok = False

    def world(elapsed):
        w.attempts = int(elapsed // 60) % (rmod.RECOVERY_ATTEMPTS_BEFORE_ASKING + 1)   # 0,1,2,3,0,... a cycling repair
        if int(elapsed) % 360 == 0:
            w.one_picture = True                                  # a stray picture every six minutes, as at 08:46
        w.online = not (600 <= elapsed < 660)                     # a minute where the printer itself drops off

    texts = set()
    for i in range(25 * 4):                                       # 25 min, looking at the words as they change
        await run_for(w, rec, 15, every=lambda e, base=i * 15: world(base + e))
        for a in rec.alerts_for("h3c"):
            texts.add(a["text"])
    assert len(texts) >= 2, "the words never changed, so this did not exercise changing text"
    assert len(recording_pushes(sender)) == 1, [a["body"] for a in recording_pushes(sender)]
    assert rec.alerts_for("h3c"), "the alert must stay in his list while the camera is still dead"


async def test_the_words_may_change_but_only_the_first_reaches_his_phone(rig):
    w, rec, sender, _state = rig
    w.camera_ok = False
    await run_for(w, rec, 20 * 60)
    seen = {a["text"] for a in rec.alerts_for("h3c")}
    assert len(recording_pushes(sender)) == 1
    assert any("about 20 min" in t or "about 19 min" in t for t in seen), seen   # the list is current, silently


async def test_one_stray_picture_does_not_end_the_outage(rig):
    """MUTATION: drop the RECOVERED_AFTER_S hold (clear the fault the moment quiet <= FRAME_SILENCE_S) and this goes
    red: the stray picture ends the episode and the next silence pushes again."""
    w, rec, sender, _state = rig
    w.camera_ok = False
    await run_for(w, rec, rmod.FRAME_SILENCE_S + 30)
    assert len(recording_pushes(sender)) == 1
    w.one_picture = True
    await run_for(w, rec, 10 * 60)
    assert len(recording_pushes(sender)) == 1
    assert rec.alerts_for("h3c")


async def test_the_printer_dropping_off_the_network_does_not_end_the_outage(rig):
    """MUTATION: return None instead of `prev` for an unreachable printer in `_outage_still_open` and this goes red."""
    w, rec, sender, _state = rig
    w.camera_ok = False
    await run_for(w, rec, rmod.FRAME_SILENCE_S + 30)
    w.online = False
    await run_for(w, rec, 90)
    assert rec.alerts_for("h3c"), "a blip must hold the alert, not withdraw it"
    w.online = True
    await run_for(w, rec, 10 * 60)
    assert len(recording_pushes(sender)) == 1


async def test_still_mending_does_not_withdraw_an_alert_that_already_stands(rig):
    """MUTATION: drop the `elif prev is not None` keep-branch after `_silent_camera_text` and this goes red."""
    w, rec, sender, _state = rig
    w.camera_ok = False
    w.attempts = rmod.RECOVERY_ATTEMPTS_BEFORE_ASKING
    await run_for(w, rec, rmod.FRAME_SILENCE_S + 30)
    assert len(recording_pushes(sender)) == 1
    w.attempts = 0                                    # the repair loop starts its count again
    await run_for(w, rec, 60)
    assert rec.alerts_for("h3c")
    w.attempts = rmod.RECOVERY_ATTEMPTS_BEFORE_ASKING
    await run_for(w, rec, 5 * 60)
    assert len(recording_pushes(sender)) == 1


async def test_a_genuine_recovery_then_a_new_failure_is_news_again(rig):
    """MUTATION: never clear a standing fault while the print is live and this goes red (the second push never
    comes); the 'stray picture' test above pins the other direction."""
    w, rec, sender, _state = rig
    w.camera_ok = False
    await run_for(w, rec, rmod.FRAME_SILENCE_S + 30)
    assert len(recording_pushes(sender)) == 1
    w.camera_ok = True
    await run_for(w, rec, rmod.RECOVERED_AFTER_S - 30)
    assert rec.alerts_for("h3c"), "cleared before pictures had flowed for long enough"
    await run_for(w, rec, 60)
    assert rec.alerts_for("h3c") == [], "pictures have flowed for over five minutes: the outage is over"
    w.camera_ok = False
    await run_for(w, rec, rmod.FRAME_SILENCE_S + 30)
    assert len(recording_pushes(sender)) == 2, "a real second outage was swallowed as 'already told'"


async def test_the_print_ending_ends_the_outage(rig):
    w, rec, sender, _state = rig
    w.camera_ok = False
    await run_for(w, rec, rmod.FRAME_SILENCE_S + 30)
    w.state = "complete"
    await run_for(w, rec, 30)
    assert rec.alerts_for("h3c") == []
    assert "h3c" not in (_state._conditions_locked() or {}), "the episode outlived its print"


async def test_a_told_record_left_by_a_previous_run_does_not_swallow_the_next_outage(isolated_dirs, tmp_path):
    """The 'already told' record is on disk so a deploy mid-outage does not push again. If the camera healed while the
    hub was down, the first look at a printer that is not printing clears it, once.
    MUTATION: delete the `_book_checked` branch in `_tell` and the second push never comes."""
    state = HubState(path=tmp_path / "hub_state.json")
    state.due_conditions("h3c", [{"id": rmod.RECORDING_ALERT_ID, "at": "x", "level": "error", "text": "old"}],
                         now=1.0, grace_s=0.0, prefixes=(rmod.RECORDING_ALERT_ID,))
    w = World()
    w.state = "idle"
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)

    async def sources():
        return [w.printer()]
    rec = Recorder(RecordingStore(min_free_bytes=1), sources, w.snap, clock=lambda: w.t,
                   on_recording_stopped=notices.announce_recording_stopped)
    await rec.startup()
    await run_for(w, rec, 30)
    w.state = "printing"
    w.camera_ok = False
    await run_for(w, rec, rmod.FRAME_SILENCE_S + 30)
    assert len(recording_pushes(sender)) == 1


async def test_a_deploy_mid_outage_does_not_push_again(isolated_dirs, tmp_path):
    """The other half of the record above: a restart while the camera is STILL dead must stay quiet."""
    path = tmp_path / "hub_state.json"
    w = World()
    w.camera_ok = False
    for run in range(2):
        state = HubState(path=path)
        sender = FakeSender(state)
        notices = PrintNotices(state, sender)

        async def sources():
            return [w.printer()]
        rec = Recorder(RecordingStore(min_free_bytes=1), sources, w.snap, clock=lambda: w.t,
                       on_recording_stopped=notices.announce_recording_stopped)
        await rec.startup()
        rec._last_tick_done = w.t
        await run_for(w, rec, rmod.FRAME_SILENCE_S + 60)
        assert len(recording_pushes(sender)) == (1 if run == 0 else 0), f"run {run}"
