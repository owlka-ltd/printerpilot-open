"""The recording loop died and for seven hours nothing logged, retried or told anyone.

Three failures are pinned here, each driven through the REAL Recorder:
  * a CancelledError that arrives from something the loop awaited used to END the loop silently (`except
    CancelledError: raise` cannot tell "I was asked to stop" from "something I awaited was cancelled");
  * one printer's await that never returns used to hold every printer (a Bambu camera dropped and the U1 and
    SV08 stopped being recorded for ~95 s; it did not come back at all);
  * nothing reported either to the person it matters to.
The watchdog is judged by what it SAYS to the phone and what the app is served, not by internal flags.
"""
from __future__ import annotations

import asyncio
import io
from datetime import datetime, timezone

import pytest

from printerpilot_hub import alert_state, paths, print_notices as pn, recorder as rmod
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.push import Sent
from printerpilot_hub.recorder import Recorder, RecordingStore
from printerpilot_hub.state import RECORDING_CONDITION_PREFIX, HubState

from test_print_notices import FakeSender


def jpeg():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (10, 200, 10)).save(out, "JPEG")
    return out.getvalue()


class World:
    def __init__(self, ids=("a1",)):
        self.t = 5_000_000.0
        self.ids = ids
        self.state = "printing"

    def printer(self, pid):
        return {"id": pid, "name": f"Printer {pid}", "state": self.state, "online": True, "alerts": [],
                "cameras": [{"id": f"{pid}-cam"}], "job": {"file": "x.3mf", "layer": 1}}


def make(isolated_dirs, w, snap, **kw):
    store = RecordingStore(min_free_bytes=1)

    async def sources():
        return [w.printer(i) for i in w.ids]
    rec = Recorder(store, sources, snap, clock=lambda: w.t, **kw)
    return rec, store


def frames(store, pid):
    r = store.list_recordings(pid)
    return r[0]["frames"] if r else 0


async def spin(rec, w, n, step=5.0):
    for _ in range(n):
        w.t += step
        await rec.tick()


# ---------------- the loop outlives what killed it ----------------
async def test_a_cancellation_leaking_out_of_a_camera_does_not_end_the_loop(isolated_dirs, monkeypatch):
    monkeypatch.setattr(rmod, "RESTART_BACKOFF_S", (0.01,))
    w = World()
    calls = {"n": 0}

    async def snap(cid):
        calls["n"] += 1
        if calls["n"] == 1:
            raise asyncio.CancelledError()      # NOT the recorder being stopped: something it awaited was cancelled
        return jpeg()
    rec, store = make(isolated_dirs, w, snap)
    task = asyncio.create_task(rec.run(interval=0.01))
    for _ in range(300):
        w.t += 5.0
        await asyncio.sleep(0.01)
        if frames(store, "a1") >= 3:
            break
    alive = not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task                               # a REAL cancel still stops it
    assert alive, "the recorder task finished by itself after a leaked CancelledError"
    assert frames(store, "a1") >= 3, "it kept running but stopped recording"


async def test_run_starts_the_loop_again_if_it_ever_ends(isolated_dirs, monkeypatch):
    monkeypatch.setattr(rmod, "RESTART_BACKOFF_S", (0.01,))
    w = World()

    async def snap(cid):
        return jpeg()
    rec, store = make(isolated_dirs, w, snap)
    real = rec._pass_loop
    boom = {"n": 0}

    async def flaky(interval):
        boom["n"] += 1
        if boom["n"] == 1:
            raise RuntimeError("the loop itself fell over")
        await real(interval)
    rec._pass_loop = flaky
    task = asyncio.create_task(rec.run(interval=0.01))
    for _ in range(300):
        w.t += 5.0
        await asyncio.sleep(0.01)
        if frames(store, "a1") >= 2:
            break
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert rec.restarts == 1 and "fell over" in (rec.last_error or "")
    assert frames(store, "a1") >= 2


async def test_one_printer_that_never_answers_does_not_stop_the_others(isolated_dirs, monkeypatch):
    monkeypatch.setattr(rmod, "SNAPSHOT_TIMEOUT_S", 0.05)
    w = World(ids=("a1", "u1"))

    async def snap(cid):
        if cid == "a1-cam":
            await asyncio.sleep(3600)           # the dropped Bambu camera
        return jpeg()
    rec, store = make(isolated_dirs, w, snap)
    await asyncio.wait_for(spin(rec, w, 4), 5)
    assert frames(store, "u1") == 4, "the healthy printer lost frames to the stuck one"
    assert frames(store, "a1") == 0


async def test_a_pass_that_hangs_is_abandoned_not_waited_for(isolated_dirs, monkeypatch):
    # 0.5 s, not 0.05: the healthy printer's own pass must finish well inside the deadline or it is abandoned too. On the
    # Windows runner one real pass (a frame written to disk) took over 50 ms, which made `stalls` 3 instead of 2.
    monkeypatch.setattr(rmod, "PRINTER_DEADLINE_S", 0.5)
    w = World(ids=("a1", "u1"))

    async def snap(cid):
        return jpeg()
    rec, store = make(isolated_dirs, w, snap)

    async def hang(p):                          # a status/filament read that never returns
        if p["id"] == "a1":
            await asyncio.sleep(3600)
    rec._filament = hang
    await asyncio.wait_for(spin(rec, w, 2), 15)
    assert frames(store, "u1") == 2
    assert rec.stalls == 2 and "a1" in rec.last_error


async def test_reading_the_printers_hanging_does_not_hang_the_pass(isolated_dirs, monkeypatch):
    monkeypatch.setattr(rmod, "SOURCES_TIMEOUT_S", 0.05)
    w = World()

    async def snap(cid):
        return jpeg()
    rec, store = make(isolated_dirs, w, snap)

    async def hung():
        await asyncio.sleep(3600)
    rec._sources = hung
    await asyncio.wait_for(rec.tick(), 5)
    assert "reading the printers" in rec.last_error


async def test_an_exception_in_one_printers_pass_no_longer_skips_the_next(isolated_dirs):
    w = World(ids=("a1", "u1"))

    async def snap(cid):
        return jpeg()
    rec, store = make(isolated_dirs, w, snap)
    real = store.start_job

    def bad(printer_id, *a, **k):               # escapes the pass body (nothing inside it catches this one)
        if printer_id == "a1":
            raise ValueError("driver returned nonsense")
        return real(printer_id, *a, **k)
    store.start_job = bad
    await rec.tick()
    assert frames(store, "u1") == 1
    assert "a1" in rec.last_error and "nonsense" in rec.last_error


# ---------------- the watchdog ----------------
class Told:
    def __init__(self):
        self.calls = []

    async def __call__(self, printer, live):
        self.calls.append((printer["id"], [a["text"] for a in live]))


async def started(isolated_dirs, w, told, snap=None):
    async def default(cid):
        return jpeg()
    rec, store = make(isolated_dirs, w, snap or default, on_recording_stopped=told)
    await rec.startup()
    rec._last_tick_done = w.t
    await rec.tick()
    rec._last_tick_done = w.t
    return rec, store


async def test_silence_while_printing_is_reported_and_the_app_is_served_it(isolated_dirs):
    w, told = World(), Told()
    rec, store = await started(isolated_dirs, w, told)
    assert rec.alerts_for("a1") == []
    w.t += rmod.FRAME_SILENCE_S - 1
    rec._last_tick_done = w.t                    # the loop is turning; it is the CAMERA that is silent
    await rec.watch_once()
    assert rec.alerts_for("a1") == [], "reported before the silence had lasted long enough"
    w.t += 2
    rec._last_tick_done = w.t
    await rec.watch_once()
    [alert] = rec.alerts_for("a1")
    assert alert["id"] == RECORDING_CONDITION_PREFIX and alert["level"] == "error"
    assert "camera is not sending" in alert["text"] and "Printer a1" in alert["text"]
    assert told.calls[-1][0] == "a1" and told.calls[-1][1], "the notifier was not handed the alert"


async def test_a_stuck_loop_is_reported_even_though_the_loop_cannot_say_so(isolated_dirs):
    w, told = World(), Told()
    rec, store = await started(isolated_dirs, w, told)
    w.t += rmod.LOOP_STALL_S + 1                 # no pass has FINISHED; nothing refreshes _last_tick_done
    await rec.watch_once()
    [alert] = rec.alerts_for("a1")
    assert "recorder is stuck" in alert["text"]
    assert "__loop__" in rec.health()["faults"]
    assert rec.health()["seconds_since_pass"] > rmod.LOOP_STALL_S


async def test_a_first_frame_that_fails_does_not_read_as_decades_of_silence(isolated_dirs):
    """Review finding 1: began_at was never set, so with no frame yet the silence was measured from the epoch."""
    w, told = World(), Told()
    calls = {"n": 0}

    async def snap(cid):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("camera slow to wake")
        return jpeg()
    rec, store = await started(isolated_dirs, w, told, snap)
    assert frames(store, "a1") == 0
    w.t += 16
    rec._last_tick_done = w.t
    await rec.watch_once()
    assert rec.alerts_for("a1") == [] and not any(c[1] for c in told.calls)
    w.t += rmod.FRAME_SILENCE_S
    rec._last_tick_done = w.t
    await rec.watch_once()
    assert rec.alerts_for("a1"), "but a camera that never produces a frame must still be reported, from when the print began"
    import re
    assert int(re.search(r"about (\d+) min", rec.alerts_for("a1")[0]["text"]).group(1)) <= 10


async def test_the_next_print_does_not_inherit_the_last_prints_frame_time(isolated_dirs):
    w, told = World(), Told()
    rec, store = await started(isolated_dirs, w, told)
    assert rec._tracks["a1"].last_wrote > 0
    w.state = "complete"
    await rec.tick()
    w.state = "printing"
    w.t += 3600                                    # an hour later a new print starts and its first frame fails
    rec._snapshot = _raising
    await rec.tick()
    rec._last_tick_done = w.t
    assert rec._tracks["a1"].last_wrote == 0.0 and rec._tracks["a1"].began_at == w.t
    await rec.watch_once()
    assert rec.alerts_for("a1") == []


async def _raising(cid):
    raise OSError("no frame")


async def test_a_real_shutdown_cancel_is_not_swallowed_by_a_finishing_pass(isolated_dirs):
    """Review finding 3 (Python 3.11 wait_for can return normally when the cancel races the inner task finishing)."""
    w = World()

    async def snap(cid):
        return jpeg()
    rec, store = make(isolated_dirs, w, snap)
    task = asyncio.create_task(rec._pass_loop(0.0))
    await asyncio.sleep(0.05)
    real_tick = rec.tick

    async def tick_then_be_cancelled():
        await real_tick()
        task.cancel()                              # the cancel lands as this pass is completing
    rec.tick = tick_then_be_cancelled
    rec.tick = tick_then_be_cancelled
    done, _ = await asyncio.wait({task}, timeout=3)
    if not done:                                   # leave nothing spinning behind a failure
        rec.tick = real_tick
        for _ in range(5):
            task.cancel()
            await asyncio.sleep(0.01)
    assert done, "the pass loop swallowed a real shutdown cancel and kept running"


async def test_recovery_ends_the_episode_so_the_next_stoppage_is_news_again(isolated_dirs):
    w, told = World(), Told()
    rec, store = await started(isolated_dirs, w, told)
    w.t += rmod.FRAME_SILENCE_S + 5
    rec._last_tick_done = w.t
    await rec.watch_once()
    assert rec.alerts_for("a1")
    await rec.tick()                             # the camera is back: a frame is written
    await rec.watch_once()
    assert rec.alerts_for("a1"), "one picture is not a recovery (camera alert just once)"
    for _ in range(int(rmod.RECOVERED_AFTER_S // 5) + 3):   # pictures keep flowing for the whole recovery window
        w.t += 5.0
        await rec.tick()
        rec._last_tick_done = w.t
        await rec.watch_once()
    assert rec.alerts_for("a1") == []
    assert told.calls[-1] == ("a1", []), "recovery was not passed on, so the episode would never end"


async def test_nothing_is_reported_for_a_printer_that_is_not_printing(isolated_dirs):
    w, told = World(), Told()
    rec, store = await started(isolated_dirs, w, told)
    w.state = "idle"
    await rec.tick()
    w.t += 3600
    rec._last_tick_done = w.t
    await rec.watch_once()
    assert rec.alerts_for("a1") == [] and not any(c[1] for c in told.calls)


async def test_the_kill_switch_is_not_a_fault(isolated_dirs):
    w, told = World(), Told()
    rec, store = await started(isolated_dirs, w, told)
    rec._kill = lambda: True
    w.t += 3600
    await rec.watch_once()
    assert rec.alerts_for("a1") == [] and rec.health()["faults"] == {}


async def test_a_full_disk_says_so_instead_of_blaming_the_camera(isolated_dirs):
    w, told = World(), Told()
    rec, store = await started(isolated_dirs, w, told)
    store.writing = False
    w.t += rmod.FRAME_SILENCE_S + 5
    rec._last_tick_done = w.t
    await rec.watch_once()
    assert "disk space" in rec.alerts_for("a1")[0]["text"]


async def test_the_watchdog_survives_its_own_notifier_failing(isolated_dirs):
    w = World()

    async def explode(printer, live):
        raise RuntimeError("push exploded")
    rec, store = await started(isolated_dirs, w, explode)
    w.t += rmod.FRAME_SILENCE_S + 5
    rec._last_tick_done = w.t
    await rec.watch_once()                       # must not raise
    assert rec.alerts_for("a1"), "the on-screen alert depends on the push working"


async def test_run_restarts_a_watchdog_that_has_died(isolated_dirs, monkeypatch):
    w = World()

    async def snap(cid):
        return jpeg()
    rec, store = make(isolated_dirs, w, snap)
    task = asyncio.create_task(rec.run(interval=0.01))
    await asyncio.sleep(0.05)
    first = rec._watch_task
    first.cancel()
    await asyncio.sleep(0.1)
    assert rec._watch_task is not first and not rec._watch_task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert rec._watch_task.done(), "the watchdog outlived the recorder it belongs to"


# ---------------- what reaches the phone and the screen ----------------
@pytest.fixture
def state(tmp_path):
    return HubState(path=tmp_path / "hub_state.json")


async def test_the_phone_is_told_once_per_episode_and_not_muted_by_other_switches(state):
    sender = FakeSender(state)
    n = PrintNotices(state, sender)
    state.set_prefs({"events": {e: False for e in ("print_error", "connection", "print_paused", "print_started",
                                                   "print_complete", "print_cancelled", "custom_watches", "ai_failure")}})
    printer = {"id": "a1", "name": "Bambu A1", "state": "printing"}
    alert = {"id": RECORDING_CONDITION_PREFIX, "at": "2026-10-15T19:00:00Z", "level": "error", "text": "Recording has stopped on Bambu A1."}
    await n.announce_recording_stopped(printer, [alert], now=1000.0)
    await n.announce_recording_stopped(printer, [alert], now=1030.0)
    assert [a["body"] for a in sender.alerts] == ["Recording has stopped on Bambu A1."], "once, not once per pass"
    assert sender.alerts[0]["title"] == "Bambu A1"
    await n.announce_recording_stopped(printer, [], now=1060.0)          # recording came back
    await n.announce_recording_stopped(printer, [alert], now=1090.0)     # ...and stopped again
    assert len(sender.alerts) == 2, "a second stoppage was swallowed as 'already told'"


async def test_a_failed_send_is_retried(state):
    sender = FakeSender(state, raises="apns down")
    n = PrintNotices(state, sender)
    printer = {"id": "a1", "name": "Bambu A1", "state": "printing"}
    alert = {"id": RECORDING_CONDITION_PREFIX, "at": "x", "level": "error", "text": "t"}
    await n.announce_recording_stopped(printer, [alert], now=1000.0)
    sender._raises = None
    await n.announce_recording_stopped(printer, [alert], now=1000.0 + 61)
    assert len(sender.alerts) == 1


def test_the_prefixes_agree_across_modules():
    assert RECORDING_CONDITION_PREFIX == alert_state.RECORDING_ALERT_PREFIX == rmod.RECORDING_ALERT_ID
    assert pn.event_for_alert({"id": RECORDING_CONDITION_PREFIX}) == "recording_stopped"


def test_a_recovered_recording_alert_is_not_reported_as_a_failed_print():
    row = {"id": "recording-stopped", "level": "error", "text": "Recording has stopped on A1.", "at": "2026-10-15T19:00:00Z",
           "live": True, "last_state": "error"}
    alert_state.advance(row, present=False, current_job=None, printer_state="printing", now=1000.0)
    assert row["resolution"] == "recording_back"
    assert alert_state.served(row, now=1010.0)["text"].startswith("Recording is working again")


async def test_hub_wiring_serves_the_alert_to_the_app_and_notifies(isolated_dirs):
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.hub import build_context
    ctx = build_context(creds=MemoryStore())
    try:
        assert ctx.manager.recording_alerts == ctx.recorder.alerts_for
        assert ctx.recorder._on_recording_stopped == ctx.notices.announce_recording_stopped
        ctx.manager.entries = {"a1": {"id": "a1", "name": "A1", "host": "h", "family": "bambu"}}
        ctx.recorder.faults["a1"] = {"since": 1000.0, "text": "Recording has stopped on A1."}
        p = await ctx.manager.printer("a1")
        assert any(a["id"] == "recording-stopped" and "Recording has stopped" in a["text"] for a in p["alerts"]), p["alerts"]
    finally:
        ctx.store.close()
        ctx.ledger.close()
        ctx.eta_history.close()
        if ctx.tune_history is not None:
            ctx.tune_history.close()
