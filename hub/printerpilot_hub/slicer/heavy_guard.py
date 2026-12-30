"""ONE HEAVY SLICE AT A TIME, AND NEVER INTO A MEMORY CRASH.

WHY (the Mac mini). Three Bambu Studio colour-mixing slices ran at once (5 + 4 + 3 GB resident, each writing several GB of
G-code). Memory ran out and the Mac kernel-panicked and rebooted at 01:10. A mixed slice of a full bust is that heavy on its
own: every layer is printed as several thin layers of several filaments, so the G-code is many times an ordinary slice's.
The hub's own slices did not go through any guard, so this module is that guard for the hub.

WHAT IT DOES, for every slice of a Bambu Studio colour-mixing job (``service._engine_kw`` hands it in; ``bambu_cli.slice``
uses it):

* ONE AT A TIME. An in-process lock, plus an exclusive ``flock`` on ``<data dir>/slicer/heavy_slice.lock`` so two hub
  processes on one computer also take turns. The ``flock`` is held on an open file, so the operating system releases it
  when the hub exits for any reason, a kill included: it can never be left stuck.
* ENOUGH MEMORY FIRST. It waits until at least ``START_MIN_PCT`` (30%) of memory is free before starting. If memory
  cannot be read at all it does not start: it will not run a heavy slice blind.
* STOPPED BEFORE THE COMPUTER RUNS OUT. While the slice runs, free memory is read every ``POLL_S`` seconds. Below
  ``STOP_BELOW_PCT`` (15%), or after ``UNREADABLE_LIMIT`` unreadable readings in a row, the slice is stopped (its whole
  process group) and the job fails with a plain-English reason. A stopped slice keeps no file.
* WAITING IS BOUNDED. Waiting for the other slice or for memory gives up after ``WAIT_S`` (30 minutes) and says why.

The numbers are the ones the user approved for the launcher Claude's own sessions use on that Mac (private tooling #594).

Free memory: macOS ``memory_pressure`` ("System-wide memory free percentage"), else ``vm_stat`` (free + inactive +
speculative + purgeable pages over ``hw.memsize``); Linux ``MemAvailable`` over ``MemTotal``; Windows
``GlobalMemoryStatusEx``. Bambu Studio slicing runs on a Mac today; the others are there so the guard never refuses a
platform for want of a reader.

Off switch: ``PRINTERPILOT_HEAVY_SLICE_GUARD=off`` in the hub's environment (the guard then does nothing).

THREAT MODEL: accidents (two big slices queued together, a model far heavier than it looks, another program using the
memory). Not a defence against something deliberately starting slicers outside the hub.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

from .. import paths

log = logging.getLogger(__name__)

START_MIN_PCT = 30
STOP_BELOW_PCT = 15
POLL_S = 2.0
WAIT_S = 1800.0
UNREADABLE_LIMIT = 5
START_UNREADABLE_LIMIT = 3


class GuardRefused(Exception):
    """The slice was not started, or was stopped, to protect the computer. ``kind``: ``busy``, ``memory_low`` or
    ``memory_unreadable``."""

    def __init__(self, kind: str, reason: str, fix: str = ""):
        super().__init__(reason)
        self.kind, self.reason, self.fix = kind, reason, fix


def _run(cmd: list[str]) -> str | None:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 else None


def free_percent() -> int | None:
    """Free memory as a whole percentage, or None when it cannot be read."""
    if sys.platform == "darwin":
        out = _run(["/usr/bin/memory_pressure"]) or _run(["memory_pressure"])
        if out:
            m = re.search(r"System-wide memory free percentage:\s*(\d+)\s*%", out)
            if m:
                return int(m.group(1))
        vm, mem = _run(["/usr/bin/vm_stat"]), _run(["/usr/sbin/sysctl", "-n", "hw.memsize"])
        if vm and mem:
            try:
                page = int(re.search(r"page size of (\d+) bytes", vm).group(1))  # type: ignore[union-attr]
                pages = sum(int(m.group(1)) for k in ("free", "inactive", "speculative", "purgeable")
                            for m in [re.search(rf"Pages {k}:\s+(\d+)", vm)] if m)
                return max(0, min(100, int(pages * page * 100 / int(mem.strip()))))
            except (AttributeError, ValueError, ZeroDivisionError):
                return None
        return None
    if sys.platform.startswith("linux"):
        try:
            text = Path("/proc/meminfo").read_text()
            total = int(re.search(r"MemTotal:\s+(\d+)", text).group(1))  # type: ignore[union-attr]
            avail = int(re.search(r"MemAvailable:\s+(\d+)", text).group(1))  # type: ignore[union-attr]
            return max(0, min(100, avail * 100 // total))
        except (OSError, AttributeError, ValueError, ZeroDivisionError):
            return None
    if sys.platform == "win32":
        try:
            import ctypes

            class _MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("t", "a", "tp", "ap", "tv", "av", "ae")]
            ms = _MS()
            ms.dwLength = ctypes.sizeof(_MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):  # type: ignore[attr-defined]
                return 100 - int(ms.dwMemoryLoad)
        except (OSError, AttributeError, ValueError):
            return None
    return None


def enabled() -> bool:
    return os.environ.get("PRINTERPILOT_HEAVY_SLICE_GUARD", "").strip().lower() not in ("off", "0", "false", "no")


class HeavyGuard:
    """Shared by every slice of one hub (``SlicerService.heavy_guard``). ``reader``/``sleep``/``clock`` are test seams."""

    def __init__(self, *, reader: Callable[[], int | None] = free_percent, lock_path: Path | None = None,
                 start_min: int = START_MIN_PCT, stop_below: int = STOP_BELOW_PCT, poll_s: float = POLL_S,
                 wait_s: float = WAIT_S, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.reader, self._lock_path = reader, lock_path
        self.start_min, self.stop_below, self.poll_s, self.wait_s = start_min, stop_below, poll_s, wait_s
        self.sleep, self.clock = sleep, clock
        self._lock = asyncio.Lock()

    def lock_path(self) -> Path:
        return self._lock_path or (paths.data_dir() / "slicer" / "heavy_slice.lock")

    async def _read(self) -> int | None:
        try:
            return await asyncio.to_thread(self.reader)
        except Exception:                                   # noqa: BLE001 -- unreadable, and counted as such
            log.exception("free memory could not be read")
            return None

    def _try_flock(self) -> Any:
        """-> an open file holding the lock, None when another process holds it. Where ``fcntl`` does not exist
        (Windows) the in-process lock is the only one, and an object standing for "held" is returned."""
        try:
            import fcntl
        except ImportError:
            return object()
        p = self.lock_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        fh = open(p, "a+")                                  # noqa: SIM115 -- held for the slice's lifetime
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            return None
        except OSError:
            fh.close()
            raise
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(f"{os.getpid()}\t{time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
            fh.flush()
        except OSError:
            pass
        return fh

    @asynccontextmanager
    async def hold(self, on_wait: Callable[[str], Awaitable[None]] | None = None) -> AsyncIterator[None]:
        """Wait for the turn and for enough free memory, then hold the turn for the body. Raises ``GuardRefused``."""
        if not enabled():
            yield
            return
        t0 = self.clock()

        async def say(msg: str) -> None:
            if on_wait is not None:
                await on_wait(msg)

        async with self._lock:
            fh = None
            told = False
            while True:
                fh = await asyncio.to_thread(self._try_flock)
                if fh is not None:
                    break
                if self.clock() - t0 >= self.wait_s:
                    raise GuardRefused("busy", "Another big colour-mixing slice was still running after "
                                       f"{int(self.wait_s // 60)} minutes, so this one was not started.",
                                       "Slice it again once the other one has finished.")
                if not told:
                    await say("waiting for another big slice to finish")
                    told = True
                await self.sleep(self.poll_s)
            try:
                unreadable = 0
                told = False
                while True:
                    free = await self._read()
                    if free is not None and free >= self.start_min:
                        break
                    unreadable = unreadable + 1 if free is None else 0
                    if unreadable >= START_UNREADABLE_LIMIT:
                        raise GuardRefused("memory_unreadable", "PrinterPilot could not read how much memory is free, "
                                           "so it did not start this big colour-mixing slice: running it blind could "
                                           "make the computer run out of memory.", "Try again in a minute.")
                    if self.clock() - t0 >= self.wait_s:
                        raise GuardRefused("memory_low", f"Only {free}% of this computer's memory was free after "
                                           f"waiting {int(self.wait_s // 60)} minutes, and a colour-mixing slice needs "
                                           f"at least {self.start_min}% to start safely, so it was not started.",
                                           "Close other programs or slices, then slice it again.")
                    if not told and free is not None:
                        await say(f"waiting for memory: {free}% free, {self.start_min}% needed to start")
                        told = True
                    await self.sleep(self.poll_s)
                log.info("heavy slice starting with %s%% memory free", free)
                yield
            finally:
                if fh is not None and hasattr(fh, "close"):
                    try:
                        fh.close()                          # closing the file releases the flock
                    except OSError:
                        pass

    async def watch(self) -> GuardRefused:
        """Run beside the slice. Returns (never raises) the reason to stop it once free memory falls below
        ``stop_below`` or cannot be read ``UNREADABLE_LIMIT`` times in a row; the caller cancels this when the slice
        ends first."""
        unreadable = 0
        while True:
            await self.sleep(self.poll_s)
            free = await self._read() if enabled() else 100
            if free is None:
                unreadable += 1
                if unreadable >= UNREADABLE_LIMIT:
                    return GuardRefused("memory_unreadable", "PrinterPilot stopped this colour-mixing slice because it "
                                        "could no longer read how much memory was free, and running it blind could "
                                        "crash the computer. Nothing was kept.", "Slice it again.")
                continue
            unreadable = 0
            if free < self.stop_below:
                log.warning("heavy slice stopped: %s%% memory free", free)
                return GuardRefused("memory_low", f"PrinterPilot stopped this colour-mixing slice because only {free}% "
                                    "of the computer's memory was left, before it could run out and crash. Nothing "
                                    "was kept.", "Close other programs, or slice a smaller model or a thicker layer.")
