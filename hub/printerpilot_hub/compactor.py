"""Turns old finished recordings into compact HEVC video (cap + compaction, option (a)).

A recording that ended more than COMPACT_AFTER_S ago has its frames encoded into one video (video.py), about 10x
smaller. Kept as full-quality JPEGs: every frame within a minute of a problem flag, and the first and last frame (the
last is the end-of-print photo). The index keeps a row per frame, so every reader is unchanged.

THE ORDER IS THE SAFETY. Nothing is deleted until the video has been PROVEN: encoded in a child process to a temporary
file, its frames counted from the file itself (must equal the frames sent), several frames decoded back and compared
with their originals, and checked to be genuinely smaller. Only then is it moved into place and the index pointed at it
in one transaction, and only after THAT commit are the JPEGs removed. Any failure deletes the temporary video and leaves
every JPEG exactly where it was; a recording that fails MAX_TRIES times is left as JPEGs for good (the cap still bounds
it). A hub that stops at any point resumes on its next pass: an uncommitted video is thrown away and redone, and JPEGs
of a committed video that were not yet removed are removed then.

QUIET BY DESIGN: it waits STARTUP_DELAY_S after the hub starts, runs every PASS_EVERY_S, encodes at background priority
(`taskpolicy -b`, and `nice` in the child), one recording at a time, and never while a printer is in its 1 fps burst
after a pause or error -- a burst starting mid-encode stops the encode, which is redone later and is not a failure. It
sends nothing to any printer. The kill switch stops it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import hostos, paths, video

log = logging.getLogger("printerpilot.compactor")

COMPACT_AFTER_S = 3 * 86400
STARTUP_DELAY_S = 120.0
PASS_EVERY_S = 600.0
MAX_TRIES = 3
MIN_FRAMES = video.GOP            # fewer frames than one keyframe interval are not worth a video
MIN_SAVING = 2.0                  # the video must be at most half the bytes of the JPEGs it replaces
VERIFY_SAMPLES = 6
VERIFY_LIMIT = 10.0               # mean grey difference (0-255) a decoded frame may have from its original
ENCODE_TIMEOUT_S = 3600.0
TMP_SUFFIX = ".compacting.mp4"
VIDEO_NAME = "compact.mp4"


class Interrupted(Exception):
    """A burst began, or the kill switch: stop now, try again later. Not a failure."""


class Compactor:
    def __init__(self, store: Any, *, busy: Callable[[], bool] = lambda: False,
                 kill: Callable[[], bool] = paths.kill_switch_active, clock: Callable[[], float] = time.time,
                 after_s: float = COMPACT_AFTER_S,
                 encode: Callable[[list[str], str, int], Awaitable[dict[str, Any]]] | None = None,
                 check: Callable[[str, list[dict[str, Any]]], tuple[bool, str]] | None = None,
                 unavailable: Callable[[], str | None] = video.unavailable):
        self.store = store
        self._busy = busy
        self._kill = kill
        self._clock = clock
        self.after_s = after_s
        self._encode = encode or self._encode_in_child
        self._check = check or check_video
        self._unavailable = unavailable
        self.unavailable: str | None = None
        self.last_error: str | None = None
        self.running: str | None = None
        self.done = self.failed = self.interrupted = 0
        self.last_pass: float | None = None

    def health(self) -> dict[str, Any]:
        return {"available": self.unavailable is None, "why_not": self.unavailable, "running": self.running,
                "compacted_this_run": self.done, "failed_this_run": self.failed, "last_error": self.last_error,
                "seconds_since_pass": round(self._clock() - self.last_pass, 1) if self.last_pass else None}

    async def run(self) -> None:
        await asyncio.sleep(STARTUP_DELAY_S)
        while True:
            try:
                await self.pass_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:             # a bad pass must never end compaction for the life of the hub
                self.last_error = f"{type(e).__name__}: {e}"
                log.exception("compaction pass failed")
            await asyncio.sleep(PASS_EVERY_S)

    async def pass_once(self) -> dict[str, int]:
        """One pass: finish any interrupted deletes, then compact every due recording, oldest first, until done or a
        burst starts. Returns counts by outcome."""
        out: dict[str, int] = {}
        self.unavailable = self._unavailable()
        if self.unavailable or self._kill():
            return out
        await asyncio.to_thread(self.store.finish_compaction_deletes)
        await asyncio.to_thread(self._sweep_temporaries)
        cutoff = datetime.fromtimestamp(self._clock(), timezone.utc) - timedelta(seconds=self.after_s)
        for jid in await asyncio.to_thread(self.store.compaction_candidates, cutoff, MAX_TRIES):
            if self._busy() or self._kill():
                out["interrupted"] = out.get("interrupted", 0) + 1
                break
            r = await self.compact(jid)
            out[r] = out.get(r, 0) + 1
            if r == "interrupted":
                break
        self.last_pass = self._clock()
        return out

    def _sweep_temporaries(self) -> None:
        """Temporary videos left by an encode that never finished (the hub stopped mid-way). Never a committed one."""
        for p in self.store.root.glob(f"*/*/*{TMP_SUFFIX}"):
            try:
                self.store.unlink_own(p)
            except OSError:
                pass

    def _fail(self, jid: str, why: str) -> str:
        self.failed += 1
        self.last_error = f"{jid}: {why}"
        log.warning("compaction of %s failed, every picture kept: %s", jid, why)
        self.store.note_compaction(jid, "failed", why)
        return "failed"

    async def compact(self, jid: str) -> str:
        """Compact one recording. Returns 'done', 'skipped', 'failed', 'interrupted' or 'gone'."""
        plan = await asyncio.to_thread(self.store.compaction_plan, jid)
        if plan is None:
            return "gone"
        enc = plan["encode"]
        if len(enc) < MIN_FRAMES:
            await asyncio.to_thread(self.store.note_compaction, jid, "skipped",
                                    f"only {len(enc)} frames to encode; kept as pictures")
            return "skipped"
        d = Path(plan["dir"])
        tmp = d / f".{os.getpid()}{TMP_SUFFIX}"
        final = d / VIDEO_NAME
        self.running = jid
        self.store.busy_jobs.add(jid)
        try:
            bitrate = video.bitrate_for(sum(e["bytes"] for e in enc), len(enc))
            try:
                res = await self._encode([e["path"] for e in enc], str(tmp), bitrate)
            except Interrupted:
                self.interrupted += 1
                return "interrupted"
            except Exception as e:
                return await asyncio.to_thread(self._fail, jid, f"encode: {type(e).__name__}: {e}")
            if not res.get("ok"):
                return await asyncio.to_thread(self._fail, jid, f"encode: {res.get('error') or 'no result'}")
            idx = res.get("encoded") or []
            if not idx or any(not isinstance(i, int) or not 0 <= i < len(enc) for i in idx) or idx != sorted(set(idx)):
                return await asyncio.to_thread(self._fail, jid, "the encoder reported an impossible frame list")
            used = [enc[i] for i in idx]
            if not tmp.exists():
                return await asyncio.to_thread(self._fail, jid, "the encoder wrote no file")
            vbytes = tmp.stat().st_size
            replaced = sum(e["bytes"] for e in used)
            if vbytes * MIN_SAVING > replaced:
                return await asyncio.to_thread(self._fail, jid, f"the video ({vbytes} bytes) saves too little against "
                                                                f"{replaced} bytes of pictures")
            ok, why = await asyncio.to_thread(self._check, str(tmp), used)
            if not ok:
                return await asyncio.to_thread(self._fail, jid, f"verify: {why}")
            await asyncio.to_thread(hostos.replace, tmp, final)
            committed = await asyncio.to_thread(self.store.commit_compaction, jid, str(final), vbytes,
                                                [(e["id"], k) for k, e in enumerate(used)], replaced)
            if not committed:                          # the recording changed under us: nothing pointed at the video
                await asyncio.to_thread(self.store.unlink_own, final, missing_ok=True)
                return "gone"
            await asyncio.to_thread(self.store.finish_compaction_deletes, jid)
            self.done += 1
            log.info("compacted %s: %d frames, %.1f MB of pictures -> %.1f MB of video (%d kept as pictures)",
                     jid, len(used), replaced / 1e6, vbytes / 1e6, plan["keep"])
            return "done"
        finally:
            self.store.busy_jobs.discard(jid)
            self.running = None
            try:
                await asyncio.to_thread(self.store.unlink_own, tmp)
            except OSError:
                pass

    async def _encode_in_child(self, frame_paths: list[str], out: str, bitrate: int) -> dict[str, Any]:
        """Run video.encode in a background-priority child process; kill it if a burst starts or the kill switch
        trips (Interrupted), or after ENCODE_TIMEOUT_S."""
        with tempfile.TemporaryDirectory(prefix="pp-compact-") as td:
            spec, result = Path(td) / "spec.json", Path(td) / "result.json"
            spec.write_text(json.dumps({"paths": frame_paths, "out": out, "bitrate": bitrate}))
            cmd = [sys.executable, "-m", "printerpilot_hub.video", "encode", str(spec), str(result)]
            cmd = hostos.background_prefix() + cmd
            pkg_parent = str(Path(__file__).resolve().parent.parent)
            env = dict(os.environ)
            env["PYTHONPATH"] = pkg_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            proc = await hostos.spawn(*cmd, group=False, background=True, cwd=pkg_parent, env=env,
                                      stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            started = time.monotonic()
            try:
                while True:
                    # Asked BEFORE each wait, so a burst is noticed however quickly the encode would have finished.
                    if self._busy() or self._kill():
                        raise Interrupted()
                    if time.monotonic() - started > ENCODE_TIMEOUT_S:
                        raise RuntimeError(f"the encode took longer than {ENCODE_TIMEOUT_S:.0f} s")
                    try:
                        await asyncio.wait_for(proc.wait(), 1.0)
                        break
                    except asyncio.TimeoutError:
                        pass
            finally:
                if proc.returncode is None:
                    hostos.kill_child(proc)
                    await proc.wait()
                hostos.release(proc)
            err = (await proc.stderr.read()).decode(errors="replace")[-500:] if proc.stderr else ""
            if not result.exists():
                return {"ok": False, "error": f"the encoder exited {proc.returncode} with no result. {err}".strip()}
            return json.loads(result.read_text())


def check_video(path: str, used: list[dict[str, Any]]) -> tuple[bool, str]:
    """Prove a video before any picture it replaces is deleted: the file holds exactly len(used) frames, and sampled
    frames decoded from it look like their originals (`video.looks_alike`). (ok, why-not)."""
    try:
        info = video.probe(path)
    except Exception as e:
        return False, f"the video cannot be read back ({type(e).__name__}: {e})"
    if info["frames"] != len(used):
        return False, f"the video holds {info['frames']} frames, {len(used)} were sent"
    n = len(used)
    picks = sorted({0, n - 1, *(round(i * (n - 1) / (VERIFY_SAMPLES - 1)) for i in range(VERIFY_SAMPLES))})
    dec = video.Decoder(cache_bytes=0)
    for k in picks:
        got = dec.frame(path, k)
        if got is None:
            return False, f"frame {k} of the video does not decode"
        try:
            original = Path(used[k]["path"]).read_bytes()
        except OSError as e:
            return False, f"the original of frame {k} cannot be read to compare ({e})"
        same, diff = video.looks_alike(got, original, VERIFY_LIMIT)
        if not same:
            return False, f"frame {k} decoded does not match its picture (difference {diff:.1f})"
    return True, ""
