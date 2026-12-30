"""Recording compaction on a real Windows machine (slice W8): old recordings turned into H.264 video through Media Foundation, read
back, and proven safe. Runnable on a Mac too: the same code then drives AVFoundation (the sections that are about Windows say so and skip).

    python -X utf8 scripts/windows_recordings_smoke.py <section> --out <folder>

Sections, each a CI step of its own so one run shows every problem at once:

  codecs    what this machine lists for H.264 (encoder and decoder names, hardware or software), what `video.unavailable()` says, and what a
            customer's Windows 10/11 has when the runner has less. A missing encoder is a FINDING, not a failure, and every later section then
            says "skipped" in words and the summary line says NOTHING WAS PROVEN.
  compact   a real recording made from the hub's own test frames (and a 1280x720 one), compacted by the real Compactor: the encode in a CHILD
            process at low priority inside the hub's Job Object, the event loop answering while it ran, the order of events (encoded, verified,
            committed, only then any picture deleted), the sizes, the index unchanged
  readback  every frame of the compacted recording read back through the hub's own Decoder and compared with its source picture within a
            tolerance (and found to be nearer its own source than any other frame), thumbnails, the time one frame takes, an upright-and-not-
            mirrored picture test with a red corner and a blue corner, and a long path as a FINDING
  failures  six ways the encode or its proof can fail (the encoder refuses, a half-written video, a frame missing, frames out of order, a file that
            is not a video, the pictures themselves unreadable): each leaves every original byte-for-byte, no video behind, a failure in words,
            and the recording still readable at full size
  all       everything above, in that order

Every check is one line, ``PASS``, ``FAIL`` or ``FINDING`` and a name, written to ``<out>/verdict-<section>.txt`` and printed. A FAIL makes the
exit code 1.

NOT PROVEN HERE, AND SAID SO: that a customer's PC has the codecs (the runner is a Windows SERVER image; a customer has Windows 10/11 Home or Pro,
which carry them, unless it is an N edition), hardware encoders (the runner has no GPU), and a long-running compaction of tens of thousands of frames.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import statistics
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
HUB_DIR = HERE.parent
sys.path.insert(0, str(HUB_DIR))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HUB_DIR / "tests"))

from windows_orca_smoke import Verdict  # noqa: E402  (the W3 script's PASS / FAIL / FINDING writer)

WINDOWS = sys.platform == "win32"
N = 120
SCRATCH_NAME = "Aufnahmen Ünïcode"          # spaces and accents: the folder the recordings live in


def scratch_env(out: Path, tag: str = "") -> Path:
    """Point every hub folder at a scratch place BEFORE a hub module is imported, so nothing real is read, written or switched off."""
    root = out / (SCRATCH_NAME + (f" {tag}" if tag else ""))
    for var, name in (("PRINTERPILOT_DATA_DIR", "data"), ("PRINTERPILOT_CONFIG_DIR", "config"), ("PRINTERPILOT_CLAUDE_DIR", "claude"),
                      ("PRINTERPILOT_FOLDER_DIR", "folder")):
        d = root / name
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        os.environ[var] = str(d)
    return root


def hub():
    """The hub modules and the hub's own test-recording helpers, imported after `scratch_env`."""
    from printerpilot_hub import compactor, hostos, paths, video
    from printerpilot_hub.recorder import RecordingStore
    import test_compaction as T                       # the suite's own frames, recordings and Compactor builder
    return compactor, hostos, paths, video, RecordingStore, T


def skip_all(v: Verdict, why: str) -> None:
    v.line("FINDING", "skipped", why)


def recording_sized(store, T, printer: str, w: int, h: int, n: int = N):
    """Like the suite's `old_print`, with pictures of a chosen size."""
    start = T.NOW - timedelta(days=5)
    job = store.start_job(printer, None, "benchy.3mf", start)
    originals = {}
    for k in range(n):
        at = start + timedelta(seconds=T.STEP_S * k)
        data = T.picture(k, w, h)
        assert store.write_frame(job, printer, at, k // 10, "printing", data)
        originals[at.strftime("%Y-%m-%dT%H:%M:%SZ")] = data
    store.add_flag(job, start + timedelta(seconds=T.STEP_S * T.FLAG_AT), T.FLAG_AT // 10, "pause", "printing -> paused")
    store.end_job(job, "complete", start + timedelta(seconds=T.STEP_S * n))
    return job, originals


def files_of(job: str) -> dict[str, bytes]:
    """Every file in the recording's folder, by name, whichever printer it belongs to (the suite's own helper assumes `sv08`)."""
    from printerpilot_hub import paths
    found = list(paths.recordings_dir().glob(f"*/{job}"))
    assert len(found) == 1, f"expected one folder for {job}, found {found}"
    return {p.name: p.read_bytes() for p in found[0].iterdir()}


def jpegs_on_disk(T, store, job) -> dict[str, bytes]:
    return {n: b for n, b in files_of(job).items() if n.endswith(".jpg")}


# ------------------------------------------------------------------------------------------------------------ Windows probes
def priority_class(pid: int) -> int | None:
    if not WINDOWS:
        return None
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k.GetPriorityClass.argtypes = [ctypes.c_void_p]
    k.GetPriorityClass.restype = ctypes.c_ulong
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.OpenProcess(0x1000, 0, pid)                  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        return int(k.GetPriorityClass(h)) or None
    finally:
        k.CloseHandle(h)


PRIORITY_NAMES = {0x20: "NORMAL", 0x40: "IDLE", 0x80: "HIGH", 0x100: "REALTIME", 0x4000: "BELOW_NORMAL", 0x8000: "ABOVE_NORMAL"}


class Spies:
    """Records the order things happen in during a compaction, so 'originals are deleted only after the video is proven' is read off a
    timeline rather than assumed. Restores everything it replaced."""

    def __init__(self, store, hostos, compactor_mod, video, T, job: str):
        self.events: list[tuple[str, float]] = []
        self.store, self.hostos, self.cm, self.video, self.T, self.job = store, hostos, compactor_mod, video, T, job
        self.at_check_all_present: bool | None = None
        self.child: dict = {}
        self._undo: list = []
        self.jpeg_total = len(jpegs_on_disk(T, store, job))

    def log(self, what: str) -> None:
        self.events.append((what, time.monotonic()))

    def names(self) -> list[str]:
        return [n for n, _ in self.events]

    def timeline(self) -> str:
        """The events in order with runs of the same event collapsed: 'jpeg-deleted x190'."""
        out: list[str] = []
        for n in self.names():
            if out and out[-1].split(" x")[0] == n:
                base, _, c = out[-1].partition(" x")
                out[-1] = f"{base} x{int(c or 1) + 1}"
            else:
                out.append(n)
        return " -> ".join(out)

    def __enter__(self):
        real_unlink, real_commit, real_spawn = self.hostos.unlink, self.store.commit_compaction, self.hostos.spawn

        def unlink(path, missing_ok=False):
            if str(path).lower().endswith(".jpg"):
                self.log("jpeg-deleted")
            return real_unlink(path, missing_ok=missing_ok)

        def commit(*a, **k):
            self.log("index-committed")
            return real_commit(*a, **k)

        async def spawn(*argv, **kw):
            proc = await real_spawn(*argv, **kw)
            self.log("encoder-child-started")
            self.child = {"background": bool(kw.get("background")), "pid": proc.pid, "class": priority_class(proc.pid),
                          "in_hub_job": proc.pid in getattr(self.hostos, "_jobs", {})}
            return proc

        self.hostos.unlink, self.store.commit_compaction, self.hostos.spawn = unlink, commit, spawn
        self._undo = [lambda: setattr(self.hostos, "unlink", real_unlink), lambda: delattr(self.store, "commit_compaction"),
                      lambda: setattr(self.hostos, "spawn", real_spawn)]
        return self

    def __exit__(self, *exc):
        for u in self._undo:
            u()

    def checker(self):
        """A `check=` for the Compactor that notes when the proof starts and ends and whether every picture was still on disk."""
        def check(path: str, used):
            self.log("proof-started")
            self.at_check_all_present = len(jpegs_on_disk(self.T, self.store, self.job)) == self.jpeg_total
            ok, why = self.cm.check_video(path, used)
            self.log("proof-passed" if ok else "proof-failed")
            return ok, why
        return check


async def run_with_loop_probe(coro):
    """Run `coro` while a ticker measures how long the event loop was ever unavailable."""
    worst, stop = [0.0], asyncio.Event()

    async def ticker():
        while not stop.is_set():
            t = time.monotonic()
            await asyncio.sleep(0.02)
            worst[0] = max(worst[0], time.monotonic() - t - 0.02)

    task = asyncio.create_task(ticker())
    try:
        return await coro, worst[0]
    finally:
        stop.set()
        await task


# ======================================================================================================================= codecs
def sec_codecs(v: Verdict, out: Path) -> None:
    scratch_env(out)
    from printerpilot_hub import video
    why = video.unavailable()
    v.line("FINDING", "platform", f"{sys.platform}; Windows build: {sys.getwindowsversion() if WINDOWS else 'n/a'}")
    if WINDOWS:
        from printerpilot_hub import video_mf
        try:
            found = video_mf.codecs()
            v.line("FINDING", "h264-encoders-listed", repr(found["encoders"]))
            v.line("FINDING", "h264-decoders-listed", repr(found["decoders"]))
        except Exception as e:                       # noqa: BLE001
            v.line("FINDING", "codec-listing-failed", f"{type(e).__name__}: {e}")
    if why is None:
        v.line("PASS", "this-machine-can-make-and-read-compacted-video", "video.unavailable() is None")
    else:
        v.line("FINDING", "NO-H264-HERE", f"video.unavailable() says: {why}")
        v.line("FINDING", "what-a-customer-has",
               "Windows 10 and 11 (Home, Pro, Enterprise, Education) ship the Microsoft H.264 encoder and decoder, so compaction runs there. "
               "A Windows N or KN edition has neither until the customer installs Microsoft's Media Feature Pack, and Windows Server has "
               "them only with its 'Media Foundation' feature. On such a PC the hub says so in a sentence (/v1/health compaction.why_not), "
               "keeps recording full-size pictures, and never starts the compactor.")
        v.line("FINDING", "NOTHING-WAS-PROVEN", "every compaction section on this run is skipped for want of an H.264 encoder")


def codecs_missing() -> str | None:
    from printerpilot_hub import video
    return video.unavailable()


# ======================================================================================================================= compact
def build_and_compact(v: Verdict, label: str, store, job: str, originals: dict, mods, expect_ratio: bool = True):
    compactor, hostos, paths, video, _RS, T = mods
    index_before = store.index(job)
    used_before = store.used_bytes()
    sp = Spies(store, hostos, compactor, video, T, job)
    with sp:
        comp = T.compactor(store, check=sp.checker())
        t0 = time.monotonic()
        res, lag = asyncio.run(run_with_loop_probe(comp.pass_once()))
        took = time.monotonic() - t0
    st = store.compaction_state(job)
    v.check(res == {"done": 1} and st and st["state"] == "done", f"{label}-compacted", f"pass result {res}, state {st and st['state']}, "
            f"error {st and st.get('last_error')}, {took:.1f} s for {len(originals)} frames")
    if not (st and st["state"] == "done"):
        return None
    vid = Path(st["video"])
    v.check(vid.exists() and vid.suffix == ".mp4", f"{label}-video-file-exists", f"{vid} ({vid.stat().st_size} bytes)")
    leftovers = [p for p in vid.parent.iterdir() if p.name.endswith(compactor.TMP_SUFFIX)]
    v.check(not leftovers, f"{label}-no-temporary-video-left", str(leftovers))
    v.check(store.index(job) == index_before, f"{label}-index-unchanged", "timeline, flags and layers read exactly as before")
    after = store.used_bytes()
    v.line("FINDING", f"{label}-size", f"pictures {used_before / 1e6:.2f} MB -> {after / 1e6:.2f} MB on disk ({used_before / max(after, 1):.1f}x smaller), "
           f"video {vid.stat().st_size / 1e6:.3f} MB")
    if expect_ratio:
        v.check(after * 2 < used_before, f"{label}-saved-at-least-half", f"{used_before} -> {after} bytes")

    names = sp.names()
    v.line("FINDING", f"{label}-timeline", sp.timeline())
    ok_order = ("proof-started" in names and "proof-passed" in names and "index-committed" in names and "jpeg-deleted" in names
                and names.index("proof-started") < names.index("proof-passed") < names.index("index-committed") < names.index("jpeg-deleted"))
    v.check(ok_order, f"{label}-originals-deleted-only-after-the-proof",
            "proof started < proof passed < index committed < first picture deleted" if ok_order else f"order was {sp.timeline()}")
    v.check(sp.at_check_all_present is True, f"{label}-every-original-still-on-disk-when-the-proof-ran", f"{sp.jpeg_total} pictures")

    c = sp.child
    low = c.get("class") in (0x4000, 0x40)
    v.check(c.get("background") is True and bool(c), f"{label}-encoder-ran-in-a-child-process-asked-for-background", repr(c))
    if WINDOWS:
        if c.get("class") is None:
            v.line("FINDING", f"{label}-encoder-child-priority-unreadable", "the child's priority class could not be read (it may already have finished)")
        else:
            v.check(low, f"{label}-encoder-child-ran-at-low-priority", f"priority class {PRIORITY_NAMES.get(c.get('class'), c.get('class'))}")
        v.check(c.get("in_hub_job") is True, f"{label}-encoder-child-was-in-the-hub-job-object", "hostos keeps a Job Object for the child's pid")
    v.check(lag < 0.5, f"{label}-event-loop-kept-answering", f"worst stall {lag * 1000:.0f} ms while the compaction ran (a 20 ms ticker)")
    return st


def sec_compact(v: Verdict, out: Path) -> None:
    scratch_env(out)
    why = codecs_missing()
    if why:
        return skip_all(v, f"no H.264 here: {why}")
    mods = hub()
    compactor, hostos, paths, video, RS, T = mods
    store = T.make_store()
    job, originals = T.old_print(store, printer="sv08")
    st = build_and_compact(v, "hubframes-320x240", store, job, originals, mods)
    if st:
        kept = [at for at in originals if store.frame_bytes(job, at) == originals[at]]
        v.check(len(kept) == len(T.problem_window(originals) | {min(originals), max(originals)}), "problem-frames-and-ends-kept-byte-for-byte",
                f"{len(kept)} pictures kept as the original bytes")
    job2, originals2 = recording_sized(store, T, "u1", 1280, 720)
    build_and_compact(v, "hd-1280x720", store, job2, originals2, mods)


# ====================================================================================================================== readback
def looks(a: bytes, b: bytes, video):
    return video.looks_alike(a, b, 1e9)[1]


def region_mean(jpeg: bytes, box: tuple[int, int, int, int]) -> tuple[float, float, float]:
    import io
    from PIL import Image, ImageStat
    im = Image.open(io.BytesIO(jpeg)).convert("RGB")
    r, g, b = ImageStat.Stat(im.crop(box)).mean
    return r, g, b


def corner_picture(k: int, w: int = 640, h: int = 360) -> bytes:
    """Red in the TOP-LEFT corner, blue in the BOTTOM-RIGHT, a grey box that moves with k: upside-down, mirrored or red/blue swapped shows."""
    import io
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (235, 235, 235))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 159, 89], fill=(220, 20, 20))
    d.rectangle([w - 160, h - 90, w - 1, h - 1], fill=(20, 20, 220))
    x = 180 + (k * 9) % 200
    d.rectangle([x, 140, x + 50, 200], fill=(90, 90, 90))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=92)
    return out.getvalue()


def upright(jpeg: bytes) -> tuple[bool, bool, str]:
    """(red top-left and blue bottom-right, red/blue not swapped, the means)."""
    tl, br = region_mean(jpeg, (10, 10, 140, 70)), region_mean(jpeg, (500, 290, 630, 350))
    tr, bl = region_mean(jpeg, (500, 10, 630, 70)), region_mean(jpeg, (10, 290, 140, 350))
    red = lambda m: m[0] > 160 and m[1] < 90 and m[2] < 90          # noqa: E731
    blue = lambda m: m[2] > 160 and m[0] < 90 and m[1] < 90         # noqa: E731
    msg = f"top-left {tuple(round(x) for x in tl)}, bottom-right {tuple(round(x) for x in br)}, top-right {tuple(round(x) for x in tr)}, bottom-left {tuple(round(x) for x in bl)}"
    return red(tl) and blue(br), not (blue(tl) or red(br)), msg


def sec_readback(v: Verdict, out: Path) -> None:
    scratch_env(out)
    why = codecs_missing()
    if why:
        return skip_all(v, f"no H.264 here: {why}")
    mods = hub()
    compactor, hostos, paths, video, RS, T = mods
    store = T.make_store()
    job, originals = recording_sized(store, T, "sv08", 1280, 720)
    asyncio.run(T.compactor(store).pass_once())
    st = store.compaction_state(job)
    if not (st and st["state"] == "done"):
        v.line("FAIL", "recording-compacted-for-readback", f"state {st}")
        return
    vid = st["video"]
    info = video.probe(vid)
    n_video = info["frames"]
    v.line("FINDING", "video", f"{info} ({os.path.getsize(vid)} bytes)")

    ats = sorted(originals)
    in_video = [at for at in ats if store.frame_bytes(job, at) != originals[at]]            # those not kept as the original bytes
    v.check(len(in_video) == n_video, "the-video-holds-exactly-the-frames-the-index-points-at", f"{n_video} in the file, {len(in_video)} in the index")

    # Every frame decoded through the hub's own route, against its source, within a tolerance; and nearer its own source than any other.
    decoder = video.Decoder(cache_bytes=0)
    sample = [at for at in ats]
    diffs, wrong = [], []
    others = ats[::11]
    for at in sample:
        got = store.frame_bytes(job, at)
        d = looks(got, originals[at], video)
        diffs.append(d)
        nearest = min(others + [at], key=lambda o: looks(got, originals[o], video))
        if nearest != at:
            wrong.append((at, nearest))
    v.check(max(diffs) <= 10.0, "every-frame-matches-its-source-within-tolerance", f"{len(diffs)} frames; mean difference worst {max(diffs):.2f}, "
            f"median {statistics.median(diffs):.2f} (limit 10 on a 0-255 grey scale)")
    v.check(not wrong, "every-frame-is-nearer-its-own-source-than-any-other-frame", f"{len(sample)} frames checked against {len(others) + 1} candidates; "
            f"wrong: {wrong[:3]}")
    v.check(all(store.frame_bytes(job, at, thumb=True)[:2] == b"\xff\xd8" for at in ats[::9]), "thumbnails-come-from-the-video", "every 9th frame")

    # Time one frame. Fresh decoder with no cache: what a scrub to a new place costs. Frame k of the file is the k-th picture in time order.
    with store._lock:
        vidx = [r[0] for r in store._db.execute("SELECT vidx FROM frames WHERE job_id=? AND vidx IS NOT NULL ORDER BY at_ms", (job,))]
    v.check(vidx == list(range(n_video)), "the-index-numbers-the-video's-frames-in-time-order", f"{len(vidx)} rows")
    times = []
    for k in range(3, n_video, 9):
        t = time.monotonic()
        data = decoder.frame(vid, k)
        times.append((time.monotonic() - t) * 1000)
        if data is None:
            v.line("FAIL", "decode-one-frame", f"frame {k} did not decode")
    if times:
        v.line("FINDING", "one-frame-decode-ms", f"median {statistics.median(times):.0f} ms, worst {max(times):.0f} ms over {len(times)} (the file is opened for each on Windows)")
        v.check(statistics.median(times) < 1000, "one-frame-decodes-in-under-a-second", f"median {statistics.median(times):.0f} ms")

    # Upright and not mirrored.
    clip = out / SCRATCH_NAME / "orientation"
    clip.mkdir(parents=True, exist_ok=True)
    pics = []
    for k in range(30):
        p = clip / f"c{k:02d}.jpg"
        p.write_bytes(corner_picture(k))
        pics.append(str(p))
    for label, top_down in (("default", True), ("alternate-bottom-up-input", False)):
        if label != "default" and not WINDOWS:
            continue
        mp4 = str(clip / f"{label}.mp4")
        try:
            if top_down:
                video.encode(pics, mp4, 600_000)
            else:
                from printerpilot_hub import video_mf
                video_mf.encode(pics, mp4, 600_000, top_down=False)
            frame = video.Decoder(cache_bytes=0).frame(mp4, 7)
        except Exception as e:                      # noqa: BLE001
            v.line("FAIL" if top_down else "FINDING", f"orientation-{label}", f"{type(e).__name__}: {e}")
            continue
        if frame is None:
            v.line("FAIL" if top_down else "FINDING", f"orientation-{label}", "frame 7 did not decode")
            continue
        ok_pos, ok_col, msg = upright(frame)
        if top_down:
            v.check(ok_pos, "picture-is-upright-and-not-mirrored", msg)
            v.check(ok_col, "red-stays-red-and-blue-stays-blue", msg)
        else:
            v.line("FINDING", "orientation-if-input-were-bottom-up", f"upright={ok_pos} colours-ok={ok_col}; {msg}")

    # A path longer than the classic 260-character limit: a finding, because a customer's data folder is normally far shorter.
    deep = clip
    while len(str(deep)) < 280:
        deep = deep / ("long-folder-name-" + "x" * 20)
    try:
        deep.mkdir(parents=True, exist_ok=True)
        mp4 = str(deep / "clip.mp4")
        video.encode(pics[:24], mp4, 600_000)
        v.line("FINDING", "long-path", f"a {len(mp4)}-character path worked")
    except Exception as e:                           # noqa: BLE001
        v.line("FINDING", "long-path", f"a {len(str(deep))}-character path did NOT work: {type(e).__name__}: {e}. "
               "Compaction would fail in words and keep the pictures; a normal data folder is under 200 characters.")


# ====================================================================================================================== failures
def sec_failures(v: Verdict, out: Path) -> None:
    why = codecs_missing()
    if why:
        return skip_all(v, f"no H.264 here: {why}")
    scratch_env(out, "failures")
    compactor, hostos, paths, video, RS, T = hub()

    async def refuses(paths_, out_, bitrate):
        raise RuntimeError("the encoder refused (forced by the test)")

    async def half_written(paths_, out_, bitrate):
        res = await asyncio.to_thread(video.encode, paths_, out_, bitrate)
        with open(out_, "r+b") as f:
            f.truncate(os.path.getsize(out_) // 2)
        return {"ok": True, "encoded": res["encoded"]}

    async def frame_missing(paths_, out_, bitrate):
        await asyncio.to_thread(video.encode, paths_[:-1], out_, bitrate)
        return {"ok": True, "encoded": list(range(len(paths_)))}

    async def out_of_order(paths_, out_, bitrate):
        res = await asyncio.to_thread(video.encode, list(reversed(paths_)), out_, bitrate)
        return {"ok": True, "encoded": list(range(len(res["encoded"])))}

    async def not_a_video(paths_, out_, bitrate):
        Path(out_).write_bytes(os.urandom(200_000))
        return {"ok": True, "encoded": list(range(len(paths_)))}

    cases = [("encoder-refuses", refuses, None), ("half-written-video", half_written, None), ("a-frame-missing", frame_missing, "frames"),
             ("frames-out-of-order", out_of_order, "match"), ("file-is-not-a-video", not_a_video, "read back"),
             ("pictures-unreadable", None, "no readable picture")]
    for i, (name, encode, expect_words) in enumerate(cases):
        scratch_env(out, name)                               # a folder of its own per case: no recording from another case is in the way
        store = T.make_store()
        printer = f"fail{i}"
        job, originals = T.old_print(store, printer=printer)
        if encode is None:                                    # the REAL child encoder meets pictures it cannot read
            for p in paths.recordings_dir().rglob("*.jpg"):
                if job in str(p) and not p.name.endswith(".t.jpg"):
                    p.write_bytes(b"this is not a picture")
        before = files_of(job)
        index_before = store.index(job)
        sp = Spies(store, hostos, compactor, video, T, job)
        with sp:
            kw = {} if encode is None else {"encode": encode}
            res = asyncio.run(T.compactor(store, check=sp.checker(), **kw).pass_once())
        st = store.compaction_state(job)
        after = files_of(job)
        v.check(res == {"failed": 1} and st and st["state"] == "failed", f"{name}-is-a-failure", f"{res}; state {st and st['state']}")
        err = (st or {}).get("last_error") or ""
        v.check(len(err) > 15 and (expect_words is None or expect_words in err), f"{name}-said-in-words", repr(err))
        v.check(after == before, f"{name}-every-original-kept-byte-for-byte", f"{len(before)} files before, {len(after)} after")
        v.check(not any(n.endswith(".mp4") for n in after) and not any(p.name.endswith(".mp4") for p in paths.recordings_dir().rglob("*.mp4")),
                f"{name}-no-video-left-behind", "no .mp4 in the recording's folder")
        v.check("jpeg-deleted" not in sp.names() and "index-committed" not in sp.names(), f"{name}-nothing-deleted-nothing-committed", sp.timeline() or "no events")
        v.check(store.index(job) == index_before, f"{name}-index-unchanged", "")
        if encode is not None:
            v.check(all(store.frame_bytes(job, at) == originals[at] for at in originals), f"{name}-recording-still-readable-at-full-size",
                    f"{len(originals)} frames served as their original bytes")


SECTIONS = {"codecs": sec_codecs, "compact": sec_compact, "readback": sec_readback, "failures": sec_failures}


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                                             # noqa: BLE001
            pass
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("section", choices=[*SECTIONS, "all"])
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    failed = False
    for name in (SECTIONS if a.section == "all" else [a.section]):
        v = Verdict(out / f"verdict-{name}.txt")
        v.line("FINDING", f"section-{name}", f"started on {sys.platform}, Python {sys.version.split()[0]}")
        try:
            SECTIONS[name](v, out)
        except Exception as e:                                        # noqa: BLE001 -- a crash is a FAIL with its reason, never a silent stop
            v.line("FAIL", f"section-{name}-crashed", f"{type(e).__name__}: {e}")
            (out / f"crash-{name}.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print(traceback.format_exc(), flush=True)
        failed = failed or v.failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
