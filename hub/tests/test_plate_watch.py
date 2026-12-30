"""The plate watch: ALERT ONLY, from the camera frames the recorder already writes.

Real footage drove the design (the keyring failure plus four completed prints); these tests pin the behaviour
on synthetic frames so they run anywhere. Each test says which edit makes it fail.
"""
from __future__ import annotations

import asyncio
import io
import time
from datetime import datetime, timezone

import pytest
from PIL import Image, ImageDraw

from printerpilot_hub import plate_watch as pw
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.state import HubState

from fakes import FakeDriver, ManagedFake
from test_print_notices import FakeSender

T0_MS = 1_791_800_000_000
STEP = 5_000


def _jpeg(fill_fraction: float, colour=(230, 70, 70), size=(64, 48)) -> bytes:
    im = Image.new("RGB", size, (110, 110, 112))                 # a grey printer body / bare plate
    h = int(size[1] * fill_fraction)
    if h:
        ImageDraw.Draw(im).rectangle([8, size[1] - h, size[0] - 8, size[1]], fill=colour)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=90)
    return out.getvalue()


OCCUPIED, EMPTY = _jpeg(0.5), _jpeg(0.0)       # ~44% vs 0% of the picture is colourful
FEW = _jpeg(0.04)                              # ~3.5%: under the 5% floor


def feed(w, n, start, frame, *, state="printing", pid="p", job="j", file="a.gcode"):
    """n frames, 5 s apart, starting at sample index `start`. Returns the next index."""
    for i in range(start, start + n):
        w.observe(pid, job, file, T0_MS + i * STEP, state, 10, frame)
    return start + n


# 10 min warm-up + 6 min skipped + 5 min of baseline, and some spare
HEALTHY = 120 + 68 + 120


def test_colour_fraction_sees_colour_and_not_grey():
    assert pw.colour_fraction(OCCUPIED) > 0.3
    assert pw.colour_fraction(EMPTY) < 0.01


def test_a_truncated_frame_is_skipped_not_an_error():
    """Real: one of the first control prints had a truncated JPEG. MUTATION: delete the try/except in
    colour_fraction -> OSError 'image file is truncated'."""
    assert pw.colour_fraction(OCCUPIED[: len(OCCUPIED) // 2]) is None
    assert pw.colour_fraction(b"not a jpeg") is None


def test_it_fires_when_the_object_vanishes_while_printing():
    """The keyring failure in miniature. MUTATION: change DROP_FRACTION to 0.0 -> this fails with
    `assert [] == [...]` (no alert)."""
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    assert w.alerts_for("p") == []
    feed(w, pw.RECENT, i, EMPTY)
    [a] = w.alerts_for("p")
    assert a["id"] == pw.PLATE_ALERT_ID and a["level"] == "error"


def test_it_waits_for_forty_seconds_of_evidence():
    """MUTATION: RECENT = 1 -> a single bare frame fires and this fails."""
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    feed(w, 7, i, EMPTY)                  # 7 bare samples is about 35 s: not yet
    assert w.alerts_for("p") == []


def test_one_dark_frame_or_a_toolhead_crossing_does_not_fire():
    """Occasional bad frames inside a healthy print. MUTATION: replace `all(...)` in `_judge` with `any(...)`."""
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    for _ in range(40):
        i = feed(w, 1, i, EMPTY)
        i = feed(w, 5, i, OCCUPIED)
    assert w.alerts_for("p") == []


def test_a_paused_printer_is_never_looked_at():
    """A legitimately paused printer (plate being cleared, filament swapped) is not 'printing'. MUTATION: drop the
    `state != "printing"` guard in `observe`."""
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    feed(w, 60, i, EMPTY, state="paused")
    assert w.alerts_for("p") == []


def test_a_small_or_uncoloured_print_stays_silent():
    """No baseline means no claim: a print under 5% of the picture can't be told from nothing. MUTATION: set
    MIN_BASELINE = 0.0."""
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, FEW)
    feed(w, 40, i, EMPTY)
    assert w.alerts_for("p") == []


def test_the_start_of_a_recording_is_ignored():
    """A bare plate in the first ten minutes is the normal start. MUTATION: WARMUP_S = 0 (the early 'object' frames
    would then become the baseline)."""
    w = pw.PlateWatch(None)
    i = feed(w, 140, 0, OCCUPIED)         # 11.7 minutes of 'object', only 20 samples of it after the warm-up
    feed(w, 200, i, EMPTY)                # then bare: the plate was never really occupied
    assert w.alerts_for("p") == []


def test_it_clears_when_the_object_is_back_and_a_second_loss_is_news_again():
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    i = feed(w, pw.RECENT, i, EMPTY)
    assert w.alerts_for("p")
    i = feed(w, pw.RECENT, i, OCCUPIED)
    assert w.alerts_for("p") == []
    feed(w, 3, i, EMPTY)                  # only 3 low frames: still not enough
    assert w.alerts_for("p") == []


def test_the_baseline_is_frozen_once_fired_so_a_long_empty_spell_does_not_clear_itself():
    """Without the freeze the baseline decays to the empty level after ~46 minutes and the alert would vanish.
    MUTATION: drop the `elif`/frozen branch so the baseline is recomputed after firing."""
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    i = feed(w, 700, i, EMPTY)            # nearly an hour
    assert w.alerts_for("p")


def test_the_episode_belongs_to_one_print():
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    feed(w, pw.RECENT, i, EMPTY)
    assert w.alerts_for("p", "a.gcode")
    assert w.alerts_for("p", "other.gcode") == []
    w.forget("p")
    assert w.alerts_for("p", "a.gcode") == []
    # and a new recording (new job id) starts from nothing
    feed(w, 5, 0, EMPTY, job="j2")
    assert w.alerts_for("p") == []


def test_the_wording_claims_no_more_than_was_seen():
    """'Your print failed' is a claim; 'the plate looks empty' is what the camera showed. MUTATION: reword the
    alert text to say the print failed."""
    t = pw.ALERT_TEXT.lower()
    assert "looks empty" in t and "still says it is printing" in t
    assert "failed" not in t and "died" not in t


def test_the_module_cannot_command_a_printer():
    """ALERT ONLY. The module may not import anything that talks to a printer or an executor."""
    src = open(pw.__file__).read()
    for banned in ("executor", "drivers", "send_gcode", "pause", "cancel", "import requests", "aiohttp"):
        for line in src.splitlines():
            if line.startswith(("import ", "from ")):
                assert banned not in line, line


# ---- with a real recording store: restart, flags ---------------------------------------------------------------

def _store(tmp_path):
    return RecordingStore(tmp_path / "rec", tmp_path / "rec.sqlite", min_free_bytes=1)


def _write(store, job, i, frame, state="printing"):
    store.write_frame(job, "p", datetime.fromtimestamp((T0_MS + i * STEP) / 1000, timezone.utc), 10, state, frame)


def test_firing_writes_a_timeline_flag_and_clearing_writes_another(tmp_path):
    store = _store(tmp_path)
    job = store.start_job("p", "cam", "a.gcode", datetime.fromtimestamp(T0_MS / 1000, timezone.utc))
    w = pw.PlateWatch(store)
    i = feed(w, HEALTHY, 0, OCCUPIED, job=job)
    i = feed(w, pw.RECENT, i, EMPTY, job=job)
    i = feed(w, pw.RECENT, i, OCCUPIED, job=job)
    flags = store.flags_of(job)
    assert [k for _, k, _ in flags] == ["error", "state"]
    assert flags[0][2].startswith(pw.EMPTY_FLAG_PREFIX) and "was 39%" in flags[0][2]
    assert flags[1][2].startswith(pw.BACK_FLAG_PREFIX)


def test_a_restart_rebuilds_its_memory_from_the_recording_and_still_catches_the_loss(tmp_path):
    """The hub restarts about three times a day. MUTATION: make `_seed` a no-op -> a fresh watcher needs 20 minutes
    to learn and misses this loss."""
    store = _store(tmp_path)
    job = store.start_job("p", "cam", "a.gcode", datetime.fromtimestamp(T0_MS / 1000, timezone.utc))
    for i in range(HEALTHY):
        _write(store, job, i, OCCUPIED)
    w = pw.PlateWatch(store)                                     # a freshly started hub
    i = HEALTHY
    for _ in range(pw.RECENT):
        _write(store, job, i, EMPTY)
        w.observe("p", job, "a.gcode", T0_MS + i * STEP, "printing", 10, EMPTY)
        i += 1
    assert w.alerts_for("p")


def test_an_announced_episode_survives_a_restart_without_a_gap(tmp_path):
    """Before its first frame a restarted hub has no samples; the alert must still be there or the lifecycle reads
    it as 'recovered' and the notifier as a new episode. MUTATION: delete `_preload`."""
    store = _store(tmp_path)
    job = store.start_job("p", "cam", "a.gcode", datetime.fromtimestamp(T0_MS / 1000, timezone.utc))
    w = pw.PlateWatch(store)
    i = feed(w, HEALTHY, 0, OCCUPIED, job=job)
    feed(w, pw.RECENT, i, EMPTY, job=job)
    assert w.alerts_for("p")
    again = pw.PlateWatch(store)                                  # restart: nothing observed yet
    assert again.alerts_for("p", "a.gcode")


def test_the_environment_switch_turns_it_off(monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_PLATE_WATCH", "0")
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    feed(w, 50, i, EMPTY)
    assert w.alerts_for("p") == []


# ---- the alert path: list and push ------------------------------------------------------------------------------

def _fired_watch():
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED, pid="sv08-max")
    feed(w, pw.RECENT, i, EMPTY, pid="sv08-max")
    return w


async def _manager(tmp_path, watch, state_name="printing"):
    mgr = Manager(MemoryStore(), store=_store(tmp_path), state=HubState(path=tmp_path / "hs.json"),
                  driver_factory=lambda fam: ManagedFake, plate_watch=watch)
    drv = FakeDriver("sv08-max", state_name)
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker",
                               "host": "fake.local", "brand": "", "model": "", "shape": "corexy_enclosed"}
    mgr.drivers["sv08-max"] = drv
    mgr.connected.add("sv08-max")
    return mgr


async def test_the_alert_joins_the_printers_alert_list_while_it_is_printing(tmp_path):
    """MUTATION: remove the injection in `Manager.printer`."""
    mgr = await _manager(tmp_path, _fired_watch())
    p = await mgr.printer("sv08-max")
    ids = [a["id"] for a in p["alerts"]]
    assert pw.PLATE_ALERT_ID in ids, ids
    mgr.store.close()


async def test_an_idle_printer_never_carries_it(tmp_path):
    """MUTATION: drop the ACTIVE_STATES test in `Manager.printer`."""
    mgr = await _manager(tmp_path, _fired_watch(), state_name="idle")
    p = await mgr.printer("sv08-max")
    assert pw.PLATE_ALERT_ID not in [a["id"] for a in p["alerts"]]
    mgr.store.close()


async def test_the_phone_is_told_once_per_episode_on_a_name_he_cannot_mute(tmp_path):
    """MUTATION: remove the `_plate_empty` call from `announce_conditions` -> `0 buzzes`."""
    state = HubState(path=tmp_path / "hs.json")
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    state.set_prefs({"events": {"print_error": False}})          # he muted "print errors"; this must still arrive
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    printer = {"id": "sv08-max", "name": "SV08", "state": "printing", "job": {"file": "a.gcode"},
               "alerts": [{"id": pw.PLATE_ALERT_ID, "at": "2025-05-12T21:42:00Z", "level": "error",
                           "text": pw.ALERT_TEXT}]}
    t0 = time.time()
    for k in range(50):
        await notices.announce_conditions(printer, now=t0 + k * 5)
    assert len(sender.alerts) == 1, f"{len(sender.alerts)} buzzes"
    assert sender.alerts[0]["event"] == "plate_empty"
    assert "looks empty" in sender.alerts[0]["body"]


def test_the_alert_id_and_the_state_prefix_are_one_spelling():
    """The detector names the alert; `state` and `print_notices` recognise it by prefix. MUTATION: change either."""
    from printerpilot_hub.state import PLATE_CONDITION_PREFIX
    assert pw.PLATE_ALERT_ID.startswith(PLATE_CONDITION_PREFIX)


# ---- through the real recorder tick ----------------------------------------------------------------------------

class _Clock:
    def __init__(self):
        self.t = T0_MS / 1000

    def __call__(self):
        return self.t


def _printer():
    return {"id": "p", "state": "printing", "online": True, "alerts": [], "cameras": [{"id": "cam"}],
            "job": {"file": "a.gcode", "layer": 10}}


async def test_frames_the_recorder_writes_reach_the_watch_and_an_empty_plate_is_caught(tmp_path):
    """The wiring, not the maths. MUTATION: delete the `_look` task in `Recorder._capture` -> no alert."""
    from printerpilot_hub.recorder import Recorder
    store = _store(tmp_path)
    watch = pw.PlateWatch(store)
    clock = _Clock()
    frame = {"b": OCCUPIED}

    async def sources():
        return [_printer()]

    async def snap(cid):
        return frame["b"]
    rec = Recorder(store, sources, snap, clock=clock, plate_watch=watch)
    for i in range(HEALTHY + pw.RECENT + 2):
        if i == HEALTHY:
            frame["b"] = EMPTY
        await rec.tick()
        await asyncio.gather(*list(rec._look_tasks))
        clock.t += 5
    assert watch.alerts_for("p"), rec.last_error
    kinds = [k for r in store.list_recordings("p") for k in (f["kind"] for f in r["flags"])]
    assert "error" in kinds


async def test_a_slow_look_never_holds_up_the_camera(tmp_path):
    """The camera pipeline's timing is not ours to change. MUTATION: `await` the observe call in `_capture` instead of
    running it as a task -> the tick takes ~0.5 s."""
    from printerpilot_hub.recorder import Recorder
    store = _store(tmp_path)

    class Slow:
        def observe(self, *a, **k):
            time.sleep(0.5)

        def forget(self, pid):
            pass
    clock = _Clock()

    async def sources():
        return [_printer()]

    async def snap(cid):
        return OCCUPIED
    rec = Recorder(store, sources, snap, clock=clock, plate_watch=Slow())
    t = time.monotonic()
    await rec.tick()
    assert time.monotonic() - t < 0.3
    await asyncio.gather(*list(rec._look_tasks))


# ---- review round 2 -----------------------------------------------------------------------------------------------

def _plate_alert():
    return {"id": pw.PLATE_ALERT_ID, "at": "2025-05-12T21:42:00Z", "level": "error", "text": pw.ALERT_TEXT}


def _alerts_text(state, **kw):
    return " | ".join(a["text"] for a in state.merge_alerts("p", [], **kw))


@pytest.mark.parametrize("end_state", ["cancelled", "complete", "idle", "error"])
def test_a_plate_alert_never_resolves_as_fixed_itself_when_the_print_ends(tmp_path, end_state):
    """Plate empties, alert fires, he cancels: the generic lifecycle said 'Fixed itself just now, nothing to do.' MUTATION:
    delete the plate branch in `alert_state.advance` -> the text starts 'Fixed itself just now, nothing to do.'"""
    state = HubState(path=tmp_path / "hs.json")
    job = {"file": "a.gcode", "started_at": "t"}
    live = state.merge_alerts("p", [_plate_alert()], printer_state="printing", job=job, now=1000.0)
    state.mark_alerts_surfaced("p", [a["id"] for a in live], now=1001.0)
    shown = state.merge_alerts("p", [], printer_state=end_state, job=None, now=1100.0)
    assert shown, "he has not been told the resolved form yet, so it must still be there"
    text = shown[0]["text"].lower()
    assert "fixed itself" not in text and "nothing to do" not in text, text
    # an `error` end keeps the printer's own existing verdict ("This stopped your print"); every other end is ours
    assert ("this stopped your print" if end_state == "error" else "the print has ended") in text, text
    assert "looks empty" in text, text


def test_a_plate_alert_that_goes_quiet_while_still_printing_says_so_without_claiming_a_fix(tmp_path):
    state = HubState(path=tmp_path / "hs.json")
    job = {"file": "a.gcode", "started_at": "t"}
    live = state.merge_alerts("p", [_plate_alert()], printer_state="printing", job=job, now=1000.0)
    state.mark_alerts_surfaced("p", [a["id"] for a in live], now=1001.0)
    text = state.merge_alerts("p", [], printer_state="printing", job=job, now=1100.0)[0]["text"].lower()
    assert "fixed itself" not in text and "something on the plate again" in text, text


def test_the_plate_prefix_is_one_spelling_in_both_modules():
    from printerpilot_hub import alert_state
    from printerpilot_hub.state import PLATE_CONDITION_PREFIX
    assert alert_state.PLATE_ALERT_PREFIX == PLATE_CONDITION_PREFIX == pw.PLATE_ALERT_ID


def _printer_dict(state="printing", online=True, alerts=None):
    return {"id": "sv08-max", "name": "SV08", "state": state, "online": online, "job": {"file": "a.gcode"},
            "alerts": alerts if alerts is not None else [_plate_alert()]}


async def test_an_offline_blip_in_the_middle_of_an_episode_is_not_a_second_buzz(tmp_path):
    """Hub start and every Wi-Fi blip serve the printer `offline` with no plate alert. MUTATION: delete the
    `offline` early return in `PrintNotices._plate_empty` -> 2 buzzes."""
    state = HubState(path=tmp_path / "hs.json")
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    t = time.time()
    await notices.announce_conditions(_printer_dict(), now=t)
    await notices.announce_conditions(_printer_dict("offline", False, [{"id": "offline", "at": "x", "level": "warn",
                                                                       "text": "trying"}]), now=t + 5)
    await notices.announce_conditions(_printer_dict(), now=t + 10)
    plate = [a for a in sender.alerts if a["event"] == "plate_empty"]
    assert len(plate) == 1, f"{len(plate)} buzzes for one episode"


async def test_a_real_end_does_end_the_episode_so_the_next_print_can_buzz(tmp_path):
    """The other side of the hold: reachable and quiet DOES forget. MUTATION: make `_plate_empty` return for every
    non-printing state."""
    state = HubState(path=tmp_path / "hs.json")
    state.register_device("PHONE", "com.owlkaltd.printerpilot")
    sender = FakeSender(state)
    notices = PrintNotices(state, sender)
    t = time.time()
    await notices.announce_conditions(_printer_dict(), now=t)
    await notices.announce_conditions(_printer_dict("complete", True, []), now=t + 5)
    await notices.announce_conditions(_printer_dict(), now=t + 10)
    assert len([a for a in sender.alerts if a["event"] == "plate_empty"]) == 2


async def test_a_preloaded_episode_nobody_confirms_is_dropped_when_the_printer_is_seen_idle(tmp_path):
    """After a restart the recorder's own track has no job, so nothing calls `forget`. MUTATION: delete the
    `forget` call in `Recorder.tick`."""
    from printerpilot_hub.recorder import Recorder
    store = _store(tmp_path)
    job = store.start_job("p", "cam", "a.gcode", datetime.fromtimestamp(T0_MS / 1000, timezone.utc))
    w = pw.PlateWatch(store)
    i = feed(w, HEALTHY, 0, OCCUPIED, job=job)
    feed(w, pw.RECENT, i, EMPTY, job=job)
    restarted = pw.PlateWatch(store)
    assert restarted.alerts_for("p", "a.gcode")
    mode = {"p": {**_printer(), "state": "idle", "online": False, "job": {}}}

    async def sources():
        return [mode["p"]]

    async def snap(cid):
        return OCCUPIED
    rec = Recorder(store, sources, snap, clock=_Clock(), plate_watch=restarted)
    await rec.tick()                                             # unreachable: says nothing about the print
    assert restarted.alerts_for("p", "a.gcode")
    mode["p"] = {**_printer(), "state": "idle", "online": True, "job": {}}
    await rec.tick()
    assert restarted.alerts_for("p", "a.gcode") == []


def test_the_environment_switch_is_read_at_use_not_only_at_start(monkeypatch):
    w = pw.PlateWatch(None)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    feed(w, pw.RECENT, i, EMPTY)
    assert w.alerts_for("p")
    monkeypatch.setenv("PRINTERPILOT_PLATE_WATCH", "0")
    assert w.alerts_for("p") == []


# ---- the phone's per-printer "AI failure check" switch (Off/On; 0 = Off, anything else = On at the 5 s cadence) ----

def _state_with(tmp_path, ivs):
    st = HubState(path=tmp_path / "hs.json")
    if ivs:
        st.set_prefs({"ai_check_interval_s": ivs})
    return st


def test_off_takes_no_samples_and_raises_no_alert(tmp_path):
    """MUTATION: make PlateWatch._on_for return True always -> an alert appears and this fails."""
    w = pw.PlateWatch(None, state=_state_with(tmp_path, {"p": 0}))
    i = feed(w, HEALTHY, 0, OCCUPIED)
    feed(w, 50, i, EMPTY)
    assert "p" not in w._tracks                      # no samples taken at all (checked BEFORE alerts_for tidies up)
    assert w.alerts_for("p") == []


def test_turning_it_off_clears_a_raised_alert_and_on_again_does_not_resurrect_it(tmp_path):
    """MUTATION: drop the `_on_for` check in alerts_for -> the alert stays after Off."""
    st = _state_with(tmp_path, None)
    w = pw.PlateWatch(None, state=st)
    i = feed(w, HEALTHY, 0, OCCUPIED)
    feed(w, pw.RECENT, i, EMPTY)
    assert len(w.alerts_for("p")) == 1
    st.set_ai_check("p", 0)
    assert w.alerts_for("p") == []
    st.set_ai_check("p", 300)
    assert w.alerts_for("p") == []                   # the episode ended when it was switched off


@pytest.mark.parametrize("ivs", [None, {"other": 0}, {"p": 60}, {"p": 300}, {"p": 900}, {"p": 3600}])
def test_absent_and_non_zero_values_behave_exactly_as_before(tmp_path, ivs):
    """Any non-zero value is On at the same cadence and thresholds. MUTATION: treat `!= 300` as on -> fails."""
    w = pw.PlateWatch(None, state=_state_with(tmp_path, ivs))
    i = feed(w, HEALTHY, 0, OCCUPIED)
    assert w.alerts_for("p") == []
    feed(w, pw.RECENT, i, EMPTY)
    assert len(w.alerts_for("p")) == 1


def test_a_change_applies_live_without_a_restart(tmp_path):
    """Off then On, on one PlateWatch and one state object. MUTATION: cache the setting forever -> fails."""
    st = _state_with(tmp_path, {"p": 0})
    w = pw.PlateWatch(None, state=st)
    i = feed(w, HEALTHY, 0, OCCUPIED)                # off: nothing sampled
    st.set_ai_check("p", 300)
    i = feed(w, HEALTHY, i, OCCUPIED)                # on: samples now
    feed(w, pw.RECENT, i, EMPTY)
    assert len(w.alerts_for("p")) == 1
    st.set_ai_check("p", 0)
    assert w.alerts_for("p") == []


def test_the_setting_is_per_printer(tmp_path):
    st = _state_with(tmp_path, {"a": 0})
    w = pw.PlateWatch(None, state=st)
    for pid in ("a", "b"):
        i = feed(w, HEALTHY, 0, OCCUPIED, pid=pid)
        feed(w, pw.RECENT, i, EMPTY, pid=pid)
    assert w.alerts_for("a") == [] and len(w.alerts_for("b")) == 1
