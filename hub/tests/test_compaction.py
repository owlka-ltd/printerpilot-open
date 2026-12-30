"""Compaction of old finished recordings into HEVC video (compactor.py, video.py).

The tests marked `real` drive the Mac's own AVFoundation through the real child-process encoder and the real verifier,
because a fake encoder can only prove the bookkeeping. They are skipped (and say why) on a machine with no video encoder (a Mac without PyObjC, a Windows without H.264).
"""
import asyncio
import io
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from printerpilot_hub import compactor as C
from printerpilot_hub import paths, video
from printerpilot_hub.recorder import RecordingStore

NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=timezone.utc)
STEP_S = 5
N = 120                       # ten minutes of print at one frame / 5 s
FLAG_AT = 60                  # a pause at frame 60 (300 s in)

real = pytest.mark.skipif(video.unavailable() is not None, reason=f"no video encoder here: {video.unavailable()}")


def picture(k: int, w: int = 320, h: int = 240) -> bytes:
    """A camera-like frame: a fixed scene with a block that moves with k, so distant frames differ visibly."""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (40, 60, 80))
    d = ImageDraw.Draw(im)
    for y in range(0, h, 20):
        d.line([(0, y), (w, y)], fill=(70, 90, 110))
    x = (k * 7) % (w - 60)
    d.rectangle([x, 80, x + 60, 160], fill=(230, 200, 40))
    d.text((10, 10), f"frame {k}", fill=(255, 255, 255))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92)
    return out.getvalue()


def make_store(**kw):
    return RecordingStore(paths.recordings_dir(), paths.recorder_db_path(), min_free_bytes=1,
                          free_fn=lambda: 10 ** 12, **kw)


def old_print(store, printer="sv08", start=None, n=N, flag=True, end=True):
    start = start or NOW - timedelta(days=5)
    job = store.start_job(printer, None, "benchy.3mf", start)
    originals = {}
    for k in range(n):
        at = start + timedelta(seconds=STEP_S * k)
        data = picture(k)
        assert store.write_frame(job, printer, at, k // 10, "printing", data)
        originals[at.strftime("%Y-%m-%dT%H:%M:%SZ")] = data
    if flag:
        store.add_flag(job, start + timedelta(seconds=STEP_S * FLAG_AT), FLAG_AT // 10, "pause", "printing -> paused")
        store.add_flag(job, start + timedelta(seconds=STEP_S * 5), 0, "state", "offline -> printing")
    if end:
        store.end_job(job, "complete", start + timedelta(seconds=STEP_S * n))
    return job, originals


def compactor(store, **kw):
    kw.setdefault("clock", lambda: NOW.timestamp())
    kw.setdefault("kill", lambda: False)
    if "unavailable" not in kw and video.unavailable() is not None:
        kw["unavailable"] = lambda: None          # bookkeeping tests with a fake encoder run anywhere
    return C.Compactor(store, **kw)


def files_of(store, job):
    d = paths.recordings_dir() / "sv08" / job
    return {p.name: p.read_bytes() for p in d.iterdir()} if d.exists() else {}


def problem_window(job_originals):
    ats = sorted(job_originals)
    return {ats[k] for k in range(N) if abs(k - FLAG_AT) * STEP_S <= 60}


# ------------------------------------------------------------------------------------------------- the real thing
@real
def test_compaction_keeps_problem_frames_and_every_scrub_still_answers(isolated_dirs):
    store = make_store()
    job, originals = old_print(store)
    index_before = store.index(job)
    prints_before = store.list_prints("sv08", NOW)
    end_photo_before = store.last_frame_url([job])
    used_before = store.used_bytes()

    out = asyncio.run(compactor(store).pass_once())
    assert out == {"done": 1}
    st = store.compaction_state(job)
    assert st["state"] == "done" and Path(st["video"]).exists()

    # THE INDEX IS UNCHANGED: timeline, Jump to layer, First problem and the flags read exactly as before.
    assert store.index(job) == index_before
    assert store.index(job, max_frames=10) == [index_before[round(i * (N - 1) / 9)] for i in range(10)]
    after = store.list_prints("sv08", NOW)
    assert [(p["frames"], p["flags"], p["state"]) for p in after] == \
           [(p["frames"], p["flags"], p["state"]) for p in prints_before]
    assert after[0]["segments"][0]["frames"] == N

    # Problem frames (within 60 s of the pause), the first and the last stay as the ORIGINAL JPEG bytes.
    keep = problem_window(originals) | {min(originals), max(originals)}
    assert len(keep) == 25 + 2
    for at in keep:
        assert store.frame_bytes(job, at) == originals[at], at
    on_disk = [n for n in files_of(store, job) if n.endswith(".jpg") and not n.endswith(".t.jpg")]
    assert len(on_disk) == len(keep)                                   # every other JPEG is gone
    assert store.used_bytes() * 3 < used_before                        # and that saved real space

    # Every other frame is DECODED from the video, and it is the right picture.
    for at, data in originals.items():
        got = store.frame_bytes(job, at)
        assert got[:2] == b"\xff\xd8"
        assert video.looks_alike(got, data, 10)[0], at
        assert store.frame_bytes(job, at, thumb=True)[:2] == b"\xff\xd8"
    # A scrub between frames gets the nearest one, as it always did.
    ats = sorted(originals)
    mid = datetime.fromisoformat(ats[30].replace("Z", "+00:00")) + timedelta(seconds=2)
    assert store.frame_bytes(job, mid.strftime("%Y-%m-%dT%H:%M:%SZ")) == store.frame_bytes(job, ats[30])
    # The end-of-print photo ("How did it come out") is still the same full-quality last frame.
    assert store.last_frame_url([job]) == end_photo_before
    assert store.last_frame_file([job], False).read_bytes() == originals[max(originals)]
    assert store.list_recordings("sv08")[0]["compacted"] is True


@real
def test_a_video_whose_frames_are_out_of_order_is_refused_and_every_jpeg_kept(isolated_dirs):
    """The REAL verifier, against a real but wrong video: frames encoded backwards."""
    store = make_store()
    job, originals = old_print(store)
    before = files_of(store, job)

    async def backwards(frame_paths, out, bitrate):
        res = await asyncio.to_thread(video.encode, list(reversed(frame_paths)), out, bitrate)
        return {"ok": True, **res}
    c = compactor(store, encode=backwards)
    assert asyncio.run(c.pass_once()) == {"failed": 1}
    assert "does not match" in store.compaction_state(job)["last_error"]
    assert files_of(store, job) == before                              # byte for byte, nothing gone
    assert not any(n.endswith(".mp4") for n in files_of(store, job))
    assert all(store.frame_bytes(job, at) == data for at, data in originals.items())


@real
def test_a_burst_stops_the_encode_and_it_is_redone_later_not_failed(isolated_dirs):
    store = make_store()
    job, _ = old_print(store)
    before = files_of(store, job)
    calls = {"n": 0}

    def busy():
        calls["n"] += 1
        return calls["n"] >= 2                   # free when the pass starts, a burst once the encode is running
    assert asyncio.run(compactor(store, busy=busy).pass_once()) == {"interrupted": 1}
    assert store.compaction_state(job) is None and files_of(store, job) == before
    assert asyncio.run(compactor(store).pass_once()) == {"done": 1}


# ------------------------------------------------------------------------------------------------- failures keep JPEGs
@pytest.mark.parametrize("how", ["raises", "not_ok", "no_file", "too_big", "verify_fails", "bad_list"])
def test_any_failure_leaves_every_jpeg_and_the_index_untouched(isolated_dirs, how):
    store = make_store()
    job, originals = old_print(store)
    before = files_of(store, job)
    index_before = store.index(job)

    async def encode(frame_paths, out, bitrate):
        if how == "raises":
            raise RuntimeError("encoder crashed")
        if how == "not_ok":
            return {"ok": False, "error": "VideoToolbox said no"}
        if how != "no_file":
            Path(out).write_bytes(b"x" * (10 ** 7 if how == "too_big" else 1000))
        enc = list(range(len(frame_paths)))
        return {"ok": True, "encoded": enc[::-1] if how == "bad_list" else enc}

    def check(path, used):
        return (how != "verify_fails"), "frame 3 does not decode"
    c = compactor(store, encode=encode, check=check)
    assert asyncio.run(c.pass_once()) == {"failed": 1}
    assert files_of(store, job) == before
    assert store.index(job) == index_before
    assert all(store.frame_bytes(job, at) == d for at, d in originals.items())
    assert store.compaction_state(job)["state"] == "failed" and store.compaction_state(job)["tries"] == 1
    assert store._db.execute("SELECT COUNT(*) FROM frames WHERE vidx IS NOT NULL").fetchone()[0] == 0


def test_a_recording_that_keeps_failing_is_given_up_on_and_stays_as_pictures(isolated_dirs):
    store = make_store()
    job, _ = old_print(store)

    async def encode(frame_paths, out, bitrate):
        return {"ok": False, "error": "no"}
    for _ in range(C.MAX_TRIES):
        asyncio.run(compactor(store, encode=encode).pass_once())
    assert store.compaction_state(job)["tries"] == C.MAX_TRIES
    assert asyncio.run(compactor(store, encode=encode).pass_once()) == {}
    assert len(store.index(job)) == N


# ------------------------------------------------------------------------------------------------- what is due
def test_only_finished_prints_older_than_three_days_are_compacted(isolated_dirs):
    store = make_store()
    old, _ = old_print(store, "sv08", NOW - timedelta(days=5))
    fresh, _ = old_print(store, "u1", NOW - timedelta(days=2))
    live, _ = old_print(store, "a1", NOW - timedelta(days=6), end=False)
    tiny, _ = old_print(store, "x1", NOW - timedelta(days=9), n=C.MIN_FRAMES // 2 + 2)
    seen = []

    async def encode(frame_paths, out, bitrate):
        seen.append(out)
        return {"ok": False, "error": "stop here"}
    asyncio.run(compactor(store, encode=encode).pass_once())
    assert [Path(p).parent.name for p in seen] == [old]
    assert store.compaction_state(tiny)["state"] == "skipped"
    assert store.compaction_state(fresh) is None and store.compaction_state(live) is None


def test_nothing_runs_without_an_encoder_or_under_the_kill_switch(isolated_dirs):
    store = make_store()
    job, _ = old_print(store)

    async def encode(frame_paths, out, bitrate):
        raise AssertionError("must not encode")
    c = compactor(store, encode=encode, unavailable=lambda: "no PyObjC")
    assert asyncio.run(c.pass_once()) == {} and c.health()["why_not"] == "no PyObjC"
    assert asyncio.run(compactor(store, encode=encode, kill=lambda: True).pass_once()) == {}
    assert store.compaction_state(job) is None


# ------------------------------------------------------------------------------------------------- restart / resume
@real
def test_a_restart_between_commit_and_delete_finishes_the_deletes(isolated_dirs, monkeypatch):
    store = make_store()
    job, originals = old_print(store)
    monkeypatch.setattr(store, "finish_compaction_deletes", lambda job_id=None: 0)   # the hub "dies" here
    assert asyncio.run(compactor(store).pass_once()) == {"done": 1}
    assert len([n for n in files_of(store, job) if n.endswith(".jpg") and ".t." not in n]) == N   # all still there
    store.close()

    store2 = make_store()                                               # the hub starts again
    assert asyncio.run(compactor(store2).pass_once()) == {}             # nothing to re-encode...
    jpgs = [n for n in files_of(store2, job) if n.endswith(".jpg") and ".t." not in n]
    assert len(jpgs) == 27                                              # ...and the leftover JPEGs are now gone
    assert all(video.looks_alike(store2.frame_bytes(job, at), d, 10)[0] for at, d in originals.items())


@real
def test_a_restart_mid_encode_throws_the_half_video_away_and_redoes_it(isolated_dirs):
    store = make_store()
    job, _ = old_print(store)
    half = paths.recordings_dir() / "sv08" / job / f".99999{C.TMP_SUFFIX}"
    half.write_bytes(b"half a video")
    assert asyncio.run(compactor(store).pass_once()) == {"done": 1}
    assert not half.exists()
    assert len(store.index(job)) == N


def test_a_print_deleted_while_it_was_being_encoded_is_left_alone(isolated_dirs):
    store = make_store()
    job, _ = old_print(store)

    async def encode(frame_paths, out, bitrate):
        assert job in store.busy_jobs                       # the cap is told to keep its hands off
        store._db.execute("DELETE FROM frames WHERE job_id=? AND at_ms=(SELECT MAX(at_ms) FROM frames "
                          "WHERE job_id=? AND id IN (SELECT id FROM frames WHERE job_id=? ORDER BY at_ms LIMIT 3))",
                          (job, job, job))
        store._db.commit()
        Path(out).write_bytes(b"v" * 100)
        return {"ok": True, "encoded": list(range(len(frame_paths)))}
    c = compactor(store, encode=encode, check=lambda p, u: (True, ""))
    assert asyncio.run(c.compact(job)) == "gone"
    assert not (paths.recordings_dir() / "sv08" / job / C.VIDEO_NAME).exists()
    assert store._db.execute("SELECT COUNT(*) FROM frames WHERE vidx IS NOT NULL").fetchone()[0] == 0
    assert job not in store.busy_jobs


# ------------------------------------------------------------------------------------------------- the cap and videos
@real
def test_the_cap_deletes_a_compacted_print_with_its_video_and_counts_the_video(isolated_dirs):
    store = make_store()
    old, _ = old_print(store, start=NOW - timedelta(days=9))
    for d in (8, 7, 6, 5):
        old_print(store, start=NOW - timedelta(days=d))
    asyncio.run(compactor(store).pass_once())
    v = store.video_of(old)
    assert v and Path(v).exists()
    vbytes = Path(v).stat().st_size
    jpeg_bytes = store._db.execute("SELECT SUM(bytes) FROM frames").fetchone()[0]
    videos = sum(Path(store.video_of(j)).stat().st_size for (j,) in store._db.execute(
        "SELECT job_id FROM compaction WHERE state='done'"))
    assert store.used_bytes() == jpeg_bytes + videos and videos >= vbytes     # a video counts against the cap
    store.cap_bytes = store.used_bytes() - 1
    store.apply_cap(NOW)
    assert not store.job_exists(old) and not Path(v).exists()
    assert not (paths.recordings_dir() / "sv08" / old).exists()


@real
def test_the_disk_floor_can_still_free_a_compacted_video(isolated_dirs):
    store = make_store()
    old, _ = old_print(store)
    asyncio.run(compactor(store).pass_once())
    v = store.video_of(old)
    assert store.prunable_bytes() >= Path(v).stat().st_size
    store.prune_until(lambda: False)                         # prune everything prunable
    assert not Path(v).exists() and store.used_bytes() == 0


# ------------------------------------------------------------------------------------------------- the route
@real
async def test_the_frame_route_serves_a_compacted_frame(isolated_dirs):
    import time as _time
    from aiohttp.test_utils import TestClient, TestServer
    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.camera import CameraHub
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.executor import Executor
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.server import Context, build_app
    store = make_store()
    job, originals = old_print(store)
    await compactor(store).pass_once()
    mgr = Manager(MemoryStore(), store=store)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=_time.time(), compactor=compactor(store))
    tok = ctx.tokens.create("t")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    try:
        h = {"Authorization": f"Bearer {tok}"}
        at = sorted(originals)[20]                             # outside the problem window: from the video
        for kind in ("frame", "thumb"):
            r = await client.get(f"/v1/recordings/{job}/{kind}/{at}", headers=h)
            assert r.status == 200 and r.content_type == "image/jpeg"
            assert (await r.read())[:2] == b"\xff\xd8"
        r = await client.get("/v1/health", headers=h)
        body = await r.json()
        assert body["recorder"]["cap_gb"] == 25 and body["recorder"]["compacted_recordings"] == 1
        assert body["compaction"]["available"] is True
    finally:
        await ctx.cameras.close()
        await client.close()


@real
def test_a_video_missing_a_frame_is_refused(isolated_dirs):
    """The encoder claims every frame but the file holds one fewer: the count is read from the FILE, so it is caught."""
    store = make_store()
    job, _ = old_print(store)
    before = files_of(store, job)

    async def short(frame_paths, out, bitrate):
        await asyncio.to_thread(video.encode, frame_paths[:-1], out, bitrate)
        return {"ok": True, "encoded": list(range(len(frame_paths)))}
    assert asyncio.run(compactor(store, encode=short).pass_once()) == {"failed": 1}
    assert "frames" in store.compaction_state(job)["last_error"]
    assert files_of(store, job) == before


def test_the_cap_leaves_a_print_being_encoded_alone(isolated_dirs):
    store = make_store()
    jobs = [old_print(store, start=NOW - timedelta(days=9 - d), n=30, flag=False)[0] for d in range(5)]
    store.busy_jobs.add(jobs[0])
    store.cap_bytes = store.used_bytes() - 1
    r = store.apply_cap(NOW)
    assert r["deleted_prints"] == 1
    assert store.job_exists(jobs[0]) and not store.job_exists(jobs[1])
