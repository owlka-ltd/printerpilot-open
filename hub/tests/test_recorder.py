import io
import os
from datetime import datetime, timedelta, timezone

import pytest

from printerpilot_hub import paths
from printerpilot_hub.recorder import (BURST_DURATION_S, FRAME_INTERVAL_S, Recorder, RecordingStore,
                                       THUMB_MAX_PX)

from fakes import FakeDriver

T0 = datetime(2025, 8, 29, 12, 0, 0, tzinfo=timezone.utc)


def jpeg(n=4000, colour=(200, 30, 30)):
    from PIL import Image
    im = Image.new("RGB", (64, 48), colour)
    out = io.BytesIO()
    im.save(out, "JPEG")
    data = out.getvalue()
    return data + b"\x00" * max(0, n - len(data))   # valid JPEG padded after the EOI marker


class FakeDisk:
    """Free space = disk size minus the bytes actually on disk under the recordings dir."""

    def __init__(self, root, size):
        self.root, self.size = root, size
        self.extra_used = 0   # something else filling the disk

    def __call__(self):
        used = 0
        for dp, _, files in os.walk(self.root):
            for f in files:
                used += os.path.getsize(os.path.join(dp, f))
        return self.size - used - self.extra_used


def make_store(tmp_path, floor, size, **kw):
    root = paths.recordings_dir()
    disk = FakeDisk(root, size)
    store = RecordingStore(root, paths.recorder_db_path(), min_free_bytes=floor, free_fn=disk, **kw)
    return store, disk


NEED = THUMB_MAX_PX * THUMB_MAX_PX // 4   # per-write allowance the store reserves for the thumbnail


def test_never_writes_below_floor_and_prunes_oldest_first(isolated_dirs):
    floor = 100_000
    # Window holds ~100 frames, well over one prune batch (25), so the ORDER of deletion is observable.
    store, disk = make_store(isolated_dirs, floor, size=floor + 600_000)
    f = jpeg(4000)
    written, jobs = [], []
    for j in range(10):                                   # ten prints of 40 frames; each is finished before the next
        job = store.start_job("a1", "a1-cam", f"p{j}.3mf", T0 + timedelta(hours=j))
        jobs.append(job)
        for i in range(40):
            at = T0 + timedelta(hours=j, seconds=5 * i)
            assert store.write_frame(job, "a1", at, i, "printing", f) is True
            written.append((job, at))
            assert disk() >= floor, f"free dropped below the floor after print {j} frame {i}"
        if j < 9:
            store.end_job(job, "complete", at)
    kept = [(job, e["at"]) for job in jobs for e in store.index(job)]
    remaining = len(kept)
    assert 40 < remaining < 400                           # partial prune; the active print (40 frames) is intact
    assert store.pruned_frames == 400 - remaining
    fmt = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert kept == [(j, fmt(a)) for j, a in written[-remaining:]]    # exactly the newest frames survive
    assert len(store.index(jobs[-1])) == 40
    assert not (paths.recordings_dir() / "a1" / jobs[0]).exists()    # fully pruned print leaves no empty directory
    assert (paths.recordings_dir() / "a1" / jobs[-1]).exists()
    assert store.writing is True


def test_active_print_frames_are_never_pruned(isolated_dirs):
    floor = 100_000
    store, disk = make_store(isolated_dirs, floor, size=floor + 60_000)   # room for only a handful of frames
    old = store.start_job("a1", None, "old", T0)
    for i in range(3):
        store.write_frame(old, "a1", T0 + timedelta(seconds=i), 0, "printing", jpeg())
    store.end_job(old, "complete", T0)
    live = store.start_job("a1", None, "live", T0 + timedelta(hours=1))
    results = [store.write_frame(live, "a1", T0 + timedelta(hours=1, seconds=i), i, "printing", jpeg())
               for i in range(40)]
    assert False in results                                # eventually it has to stop: the disk is that small
    assert store.index(old) == []                          # finished print was pruned to make room
    first_refusal = results.index(False)
    assert len(store.index(live)) == first_refusal         # every frame accepted for the live print is still there
    assert store.writing is False and disk() >= floor


def test_disk_full_of_other_things_stops_writing_and_deletes_nothing(isolated_dirs):
    floor = 100_000
    store, disk = make_store(isolated_dirs, floor, size=floor + 600_000)
    done = store.start_job("a1", None, "done", T0)
    for i in range(20):
        store.write_frame(done, "a1", T0 + timedelta(seconds=i), 1, "printing", jpeg())
    store.end_job(done, "complete", T0)
    live = store.start_job("a1", None, "live", T0 + timedelta(hours=1))
    assert store.write_frame(live, "a1", T0 + timedelta(hours=1), 1, "printing", jpeg()) is True
    files_before = sorted(str(p) for p in paths.recordings_dir().rglob("*.jpg"))
    disk.extra_used = 10 ** 9                              # something ELSE eats the disk: pruning everything cannot help
    assert store.write_frame(live, "a1", T0 + timedelta(hours=1, seconds=5), 2, "printing", jpeg()) is False
    assert store.writing is False
    assert sorted(str(p) for p in paths.recordings_dir().rglob("*.jpg")) == files_before   # nothing deleted
    assert len(store.index(done)) == 20 and len(store.index(live)) == 1
    assert store.pruned_frames == 0
    disk.extra_used = 0                                    # space returns
    assert store.write_frame(live, "a1", T0 + timedelta(hours=1, seconds=10), 3, "printing", jpeg()) is True
    assert store.writing is True


def test_orphaned_open_jobs_are_closed_so_they_can_be_pruned(isolated_dirs):
    store, disk = make_store(isolated_dirs, 1, 10 ** 9)
    j = store.start_job("a1", None, "crashed", T0)
    store.write_frame(j, "a1", T0, 1, "printing", jpeg())
    assert store.prunable_bytes() == 0                     # open job: protected
    assert store.end_orphans(T0 + timedelta(hours=1)) == 1
    assert store.prunable_bytes() > 0
    assert store.list_recordings("a1")[0]["outcome"] == "unknown"


def test_check_happens_before_every_write(isolated_dirs):
    calls = []
    root = paths.recordings_dir()
    store = RecordingStore(root, paths.recorder_db_path(), min_free_bytes=10,
                           free_fn=lambda: calls.append(1) or 10 ** 9)
    job = store.start_job("a1", None, "x", T0)
    for i in range(5):
        before = len(calls)
        store.write_frame(job, "a1", T0 + timedelta(seconds=i), 0, "printing", jpeg())
        assert len(calls) > before


def test_plenty_of_space_and_under_the_cap_nothing_is_pruned(isolated_dirs):
    store, disk = make_store(isolated_dirs, floor=1, size=10 ** 9)
    job = store.start_job("a1", None, "x", T0)
    for i in range(60):
        assert store.write_frame(job, "a1", T0 + timedelta(seconds=i), i, "printing", jpeg(4000))
    store.end_job(job, "complete", T0 + timedelta(minutes=2))
    assert store.apply_cap(T0 + timedelta(days=30)) == {"deleted_prints": 0, "stripped_prints": 0, "freed_bytes": 0}
    assert len(store.index(job)) == 60 and store.pruned_frames == 0


def _job_with_frame(store, printer, start, n_frames=1, end=True):
    job = store.start_job(printer, None, "f", start)
    for k in range(n_frames):
        store.write_frame(job, printer, start + timedelta(seconds=k), 1, "printing", jpeg())
    if end:
        store.end_job(job, "complete", start + timedelta(seconds=n_frames))
    return job


def test_the_old_age_rule_is_retired_old_prints_survive_under_the_cap(isolated_dirs):
    """72 h / last-20 used to delete these. Under the user's cap they stay: compaction keeps them small instead."""
    store, disk = make_store(isolated_dirs, 1, 10 ** 9)
    old = [_job_with_frame(store, "a", T0 + timedelta(hours=i)) for i in range(25)]
    store.apply_cap(T0 + timedelta(days=30))
    assert [len(store.index(j)) for j in old] == [1] * 25
    assert not hasattr(store, "apply_retention")


def test_cap_deletes_whole_oldest_prints_first_and_never_the_live_or_newest(isolated_dirs):
    store, disk = make_store(isolated_dirs, 1, 10 ** 9)
    # printer a: 6 finished prints, 10 frames each, one hour apart; printer b: one finished print, older than all of a's
    a = [_job_with_frame(store, "a", T0 + timedelta(hours=i + 1), 10) for i in range(6)]
    b_only = _job_with_frame(store, "b", T0, 10)
    # printer c: an old finished print, then one still recording, which is also its newest
    c_old = _job_with_frame(store, "c", T0 + timedelta(minutes=30), 10)
    live = _job_with_frame(store, "c", T0 + timedelta(hours=20), 10, end=False)
    per = store.used_bytes() // 9
    store.cap_bytes = store.used_bytes() - 2 * per        # two prints' worth over
    r = store.apply_cap(T0 + timedelta(days=30))
    assert r["deleted_prints"] == 2 and r["stripped_prints"] == 0
    assert store.used_bytes() <= store.cap_bytes
    # The two oldest outside each printer's three newest: a[0] and a[1]. b_only is OLDER but it is b's newest print;
    # c_old is older too but is one of c's three newest, so it is only cut down after every older print has gone.
    assert not store.job_exists(a[0]) and not store.job_exists(a[1])
    assert store.job_exists(b_only) and store.job_exists(live) and store.job_exists(c_old)
    assert all(store.job_exists(j) for j in a[2:])
    assert not (paths.recordings_dir() / "a" / a[0]).exists()       # files and directory gone with the row
    # Squeeze to nothing: the live print and every printer's newest print survive whatever the cap says.
    store.cap_bytes = 0
    store.apply_cap(T0 + timedelta(days=30))
    assert store.job_exists(live) and len(store.index(live)) == 10
    assert store.job_exists(b_only) and len(store.index(b_only)) == 10
    assert store.job_exists(a[-1]) and len(store.index(a[-1])) == 10
    assert store.cap_short and "newest or live" in store.cap_short


def test_cap_cuts_the_recent_three_to_problem_frames_before_deleting_them(isolated_dirs):
    store, disk = make_store(isolated_dirs, 1, 10 ** 9)
    old = _job_with_frame(store, "p", T0, 20)
    mid = store.start_job("p", None, "f", T0 + timedelta(hours=1))
    for k in range(40):                                    # 40 frames, 5 s apart; a pause flag at frame 20
        store.write_frame(mid, "p", T0 + timedelta(hours=1, seconds=5 * k), 1, "printing", jpeg())
    store.add_flag(mid, T0 + timedelta(hours=1, seconds=100), 1, "pause", "printing -> paused")
    store.add_flag(mid, T0 + timedelta(hours=1, seconds=10), 1, "state", "offline -> printing")   # not a problem
    store.end_job(mid, "complete", T0 + timedelta(hours=1, seconds=200))
    newer = _job_with_frame(store, "p", T0 + timedelta(hours=2), 20)
    newest = _job_with_frame(store, "p", T0 + timedelta(hours=3), 20)
    store.cap_bytes = store.used_bytes() - 25 * len(jpeg())      # deleting `old` (20 frames) is not enough
    r = store.apply_cap(T0 + timedelta(days=30))
    assert not store.job_exists(old)
    assert r["deleted_prints"] == 1 and r["stripped_prints"] == 1
    kept = [e["at"] for e in store.index(mid)]
    # within 60 s of the pause (t=100 s): frames at 40..160 s = 25 frames, plus the last frame (195 s)
    assert len(kept) == 26
    assert kept[-1] == "2025-08-29T13:03:15Z"
    assert store.compaction_state(mid)["state"] == "stripped"
    assert len(store.index(newer)) == 20 and len(store.index(newest)) == 20


async def test_one_failing_write_does_not_starve_other_printers(isolated_dirs):
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    w1, w2 = World(), World()
    w1.cam = FakeDriver("p1")
    w2.cam = FakeDriver("p2")

    def printer(pid, w):
        return {"id": pid, "state": "printing", "online": True, "alerts": [], "cameras": w.cam.cameras(),
                "job": {"file": "x", "layer": 1}}

    async def sources():
        return [printer("p1", w1), printer("p2", w2)]

    async def snap(cid):
        return jpeg()
    real = store.write_frame

    def flaky(job_id, printer_id, *a, **k):
        if printer_id == "p1":
            raise OSError("disk hiccup")
        return real(job_id, printer_id, *a, **k)
    store.write_frame = flaky
    rec = Recorder(store, sources, snap, clock=lambda: w1.t)
    await rec.tick()
    assert "p1" in (rec.last_error or "") and "disk hiccup" in rec.last_error
    assert len(store.list_recordings("p2")) == 1 and store.list_recordings("p2")[0]["frames"] == 1


def test_cap_runs_from_the_recorder_loop(isolated_dirs):
    import asyncio
    store, disk = make_store(isolated_dirs, 1, 10 ** 9)
    old = _job_with_frame(store, "a", T0)
    for i in range(1, 5):
        _job_with_frame(store, "a", T0 + timedelta(hours=i))
    store.cap_bytes = store.used_bytes() - 1
    now = (T0 + timedelta(days=30)).timestamp()

    async def sources():
        return []

    async def snap(cid):
        return jpeg()
    rec = Recorder(store, sources, snap, clock=lambda: now)
    asyncio.run(rec.tick())
    assert not store.job_exists(old)


def test_stats_and_playback_reads(isolated_dirs):
    store, disk = make_store(isolated_dirs, 1, 10 ** 9)
    job = store.start_job("a1", "a1-cam", "benchy.3mf", T0)
    store.write_frame(job, "a1", T0, 5, "printing", jpeg(colour=(1, 2, 3)))
    store.add_flag(job, T0, 5, "pause", "printing -> paused")
    store.end_job(job, "complete", T0 + timedelta(minutes=3))
    s = store.stats()
    assert s["writing"] is True and s["free_gb"] >= 0 and s["used_gb"] >= 0
    rec = store.list_recordings("a1")[0]
    assert rec["job_id"] == job and rec["outcome"] == "complete" and rec["frames"] == 1
    assert rec["flags"][0]["kind"] == "pause" and rec["has_video"] is False
    at = store.index(job)[0]["at"]
    assert store.frame_path(job, at).read_bytes()[:2] == b"\xff\xd8"
    assert store.frame_path(job, at, thumb=True).name.endswith(".t.jpg")
    assert store.frame_path(job, "2030-01-01T00:00:00Z") is None
    assert store.frame_bytes(job, at) == store.frame_path(job, at).read_bytes()
    assert store.frame_bytes(job, at, thumb=True) == store.frame_path(job, at, thumb=True).read_bytes()
    assert store.frame_bytes(job, "2030-01-01T00:00:00Z") is None
    assert store.delete_printer("a1") == {"recordings": 1, "frames": 1}
    assert store.list_recordings("a1") == []


# ---------------- Recorder cadence ----------------
class World:
    def __init__(self):
        self.t = 5_000_000.0
        self.state = "printing"
        self.layer = 1
        self.alerts = []
        self.cam = FakeDriver("a1", persistent=True)
        self.acquired, self.released = [], []

    def printer(self):
        return {"id": "a1", "state": self.state, "online": True, "alerts": self.alerts,
                "cameras": self.cam.cameras(),
                "job": {"file": "x.3mf", "layer": self.layer} if self.state != "idle" else None}


def make_recorder(isolated_dirs):
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    w = World()

    async def sources():
        return [w.printer()]

    async def snap(cid):
        return jpeg()
    rec = Recorder(store, sources, snap, acquire=w.acquired.append, release=w.released.append,
                   persistent=lambda cid: True, clock=lambda: w.t, kill_switch=paths.kill_switch_active)
    return rec, store, w


async def advance(rec, w, seconds, step=1.0):
    n = int(seconds / step)
    for _ in range(n):
        w.t += step
        await rec.tick()


async def test_one_frame_every_5s_while_printing(isolated_dirs):
    rec, store, w = make_recorder(isolated_dirs)
    await rec.tick()
    await advance(rec, w, 60)
    job = store.list_recordings("a1")[0]
    assert job["outcome"] is None and job["ended_at"] is None
    assert 12 <= job["frames"] <= 13                      # 60 s / 5 s (+ the first)
    assert w.acquired == ["a1-cam"]                       # persistent camera held for the print


async def test_burst_at_1fps_for_60s_after_a_pause_then_back_to_5s(isolated_dirs):
    rec, store, w = make_recorder(isolated_dirs)
    await rec.tick()
    await advance(rec, w, 30)
    base = store.list_recordings("a1")[0]["frames"]
    w.state = "paused"
    await advance(rec, w, BURST_DURATION_S - 1)           # inside the burst window: 1 fps
    in_burst = store.list_recordings("a1")[0]["frames"] - base
    assert in_burst >= 55
    await advance(rec, w, 30)                             # burst over by now
    mid = store.list_recordings("a1")[0]["frames"]
    await advance(rec, w, 30)
    after = store.list_recordings("a1")[0]["frames"] - mid
    assert 5 <= after <= 7                                # back to 1 / 5 s
    flags = store.list_recordings("a1")[0]["flags"]
    assert any(f["kind"] == "pause" for f in flags)


async def test_error_alert_flags_and_bursts(isolated_dirs):
    rec, store, w = make_recorder(isolated_dirs)
    await rec.tick()
    await advance(rec, w, 10)
    w.alerts = [{"id": "e1", "at": "x", "level": "error", "text": "Nozzle clog detected"}]
    await advance(rec, w, 10)
    flags = store.list_recordings("a1")[0]["flags"]
    assert any(f["kind"] == "error" and "clog" in f["text"] for f in flags)


async def test_job_ends_with_outcome_and_camera_released(isolated_dirs):
    rec, store, w = make_recorder(isolated_dirs)
    await rec.tick()
    await advance(rec, w, 20)
    w.state = "complete"
    await advance(rec, w, 2)
    job = store.list_recordings("a1")[0]
    assert job["outcome"] == "complete" and job["ended_at"]
    assert w.released == ["a1-cam"]
    n = job["frames"]
    await advance(rec, w, 30)                             # idle after the print: nothing more written
    assert store.list_recordings("a1")[0]["frames"] == n


async def test_kill_switch_stops_the_recorder(isolated_dirs):
    rec, store, w = make_recorder(isolated_dirs)
    await rec.tick()
    await advance(rec, w, 10)
    n = store.list_recordings("a1")[0]["frames"]
    (paths.claude_dir() / "kill_switch_printerpilot").touch()
    await advance(rec, w, 30)
    assert store.list_recordings("a1")[0]["frames"] == n
    assert store.writing is False
    (paths.claude_dir() / "kill_switch_printerpilot").unlink()
    await advance(rec, w, 10)
    assert store.list_recordings("a1")[0]["frames"] > n


async def test_recorder_honours_disk_floor_end_to_end(isolated_dirs):
    store, disk = make_store(isolated_dirs, 100_000, 100_000 + 60_000)
    w = World()

    async def sources():
        return [w.printer()]

    async def snap(cid):
        return jpeg()
    rec = Recorder(store, sources, snap, clock=lambda: w.t)
    await rec.tick()
    for _ in range(300):
        w.t += 5
        await rec.tick()
        assert disk() >= 100_000


# ---- the index can be asked for a thinned answer (File details) ---------------------------------------
def _fill(store, n):
    f = jpeg(1000)
    job = store.start_job("a1", "a1-cam", "big.3mf", T0)
    for i in range(n):
        assert store.write_frame(job, "a1", T0 + timedelta(seconds=5 * i), i, "printing", f) is True
    return job


def test_index_max_thins_evenly_and_keeps_first_and_last(isolated_dirs):
    store, _ = make_store(isolated_dirs, 1000, size=10_000_000)
    job = _fill(store, 500)
    full = store.index(job)
    assert len(full) == 500                                     # no cap: every frame, exactly as before
    thin = store.index(job, max_frames=50)
    assert len(thin) == 50
    assert thin[0] == full[0] and thin[-1] == full[-1]          # the start and the finished plate are never dropped
    assert [e["at"] for e in thin] == sorted(e["at"] for e in thin)
    assert len({e["at"] for e in thin}) == 50                   # no frame twice
    assert store.index(job, max_frames=900) == full             # a cap above the count changes nothing


def test_index_max_applies_after_the_time_range(isolated_dirs):
    store, _ = make_store(isolated_dirs, 1000, size=10_000_000)
    job = _fill(store, 200)
    lo = (T0 + timedelta(seconds=5 * 100)).strftime("%Y-%m-%dT%H:%M:%SZ")
    got = store.index(job, frm=lo, max_frames=10)
    assert len(got) == 10 and got[0]["at"] == lo


# ---- the index can be walked in pages (a long print cannot cross the relay in one answer) --------------
def test_index_limit_returns_the_first_pages_and_walking_from_the_last_at_covers_everything(isolated_dirs):
    store, _ = make_store(isolated_dirs, 1000, size=10_000_000)
    job = _fill(store, 95)
    full = store.index(job)
    assert store.index(job, limit=10) == full[:10]
    got, frm = [], None
    for _ in range(50):
        page = store.index(job, frm=frm, limit=10)
        fresh = [e for e in page if not got or e["at"] > got[-1]["at"]]
        if not fresh:
            break
        got += fresh
        if len(page) < 10:
            break
        frm = got[-1]["at"]
    assert got == full                                          # no gap, no repeat (frames here are 5 s apart; two frames in one second cut by a page would lose the second, harmless: the hub names frames to the second)
    assert store.index(job, limit=None) == full                 # no limit: every frame, exactly as before


async def test_plate_empty_error_is_closed_once_the_alert_is_gone(isolated_dirs):
    """A camera 'plate looks empty' ERROR the printer has since disproved is closed with an 'occupied again' flag, so the
    app can show it as cleared rather than a live red error. MUTATION: drop the _close_plate_episode call: red."""
    from printerpilot_hub import plate_watch as pw
    rec, store, w = make_recorder(isolated_dirs)
    await rec.tick()
    w.alerts = [{"id": pw.PLATE_ALERT_ID, "at": "x", "level": "error", "text": pw.ALERT_TEXT}]
    await advance(rec, w, 10)
    flags = store.list_recordings("a1")[0]["flags"]
    assert not any(f["text"].startswith(pw.BACK_FLAG_PREFIX) for f in flags)      # still alerting: not closed
    w.alerts = []
    await advance(rec, w, 20)
    flags = store.list_recordings("a1")[0]["flags"]
    backs = [f for f in flags if f["text"].startswith(pw.BACK_FLAG_PREFIX)]
    assert len(backs) == 1                                                          # closed, and only once
    assert flags.index(backs[0]) > max(i for i, f in enumerate(flags) if f["text"] == pw.ALERT_TEXT)
