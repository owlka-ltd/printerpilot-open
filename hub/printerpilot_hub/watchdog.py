"""Restart the hub when it has stopped doing its job while still looking alive.

The hub answered HTTP in 3 ms for nine hours while no printer read finished and no push reached Apple. launchd only
restarts a process that EXITS, so this notices that state, writes every thread's and every task's stack to a file (the
evidence that was missing that day), and exits.

It is a plain thread: it needs neither the event loop nor any thread pool to run. It sends nothing to any printer, and
nothing to anywhere else; the only thing it does is end this process.

It trips when any of these has lasted `LIMIT_S`:
* printer reads were started and none finished;
* a no-op handed to a thread pool (default, names, reads, links) has not run;
* the event loop has not run a callback handed to it.

It cannot loop: at most `MAX_RESTARTS` restarts in `WINDOW_S`, counted on disk; after that it dumps and stays up. It only
exits where something will start the hub again (launchd, on a Mac).
"""
from __future__ import annotations

import asyncio
import faulthandler
import json
import logging
import os
import sys
import threading
import time
from concurrent.futures import Executor, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from . import paths, pools

log = logging.getLogger("printerpilot.watchdog")

LIMIT_S = 300.0
CHECK_EVERY_S = 15.0
MAX_RESTARTS = 3
WINDOW_S = 3600.0
EXIT_CODE = 70
DUMPS_KEPT = 5
DUMP_DEADLINE_S = 30.0


class ReadProgress:
    """Since when printer reads have been asked for with none finishing. A cancelled read has not finished."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._since: float | None = None

    def started(self) -> None:
        if self._since is None:
            self._since = self._clock()

    def finished(self) -> None:
        self._since = None

    def pending_s(self, now: float | None = None) -> float:
        since = self._since
        return 0.0 if since is None else (self._clock() if now is None else now) - since


READS = ReadProgress()


class Watchdog:
    def __init__(self, loop: asyncio.AbstractEventLoop, executors: dict[str, Executor], *,
                 progress: ReadProgress = READS, directory: Path | None = None, supervised: bool | None = None,
                 exit_process: Callable[[int], None] = os._exit, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, limit_s: float = LIMIT_S,
                 check_every_s: float = CHECK_EVERY_S) -> None:
        self.loop, self.executors, self.progress = loop, executors, progress
        self.directory = directory or paths.data_dir() / "watchdog"
        self.supervised = _supervised() if supervised is None else supervised
        self._exit, self._clock, self._wall = exit_process, clock, wall
        self.limit_s, self.check_every_s = limit_s, check_every_s
        self._probes: dict[str, tuple[Any, float]] = {}      # pool name -> (future, handed over at)
        self._beat: tuple[threading.Event, float] | None = None
        self._last_check: float | None = None
        self._held = False              # a stall already reported and not restarted: say it once
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- noticing ----------------------------------------------------------------------------------------------
    def check(self) -> str | None:
        """One look. The reason the hub is stuck, or None."""
        now = self._clock()
        # This process was not running (the Mac slept, or it was suspended): nothing it was waiting for was late.
        slept = self._last_check is not None and now - self._last_check > self.check_every_s * 4
        self._last_check = now
        if slept:
            self._probes.clear()
            self._beat = None
            self.progress.finished()
        reasons = []
        pending = self.progress.pending_s(now)
        if pending > self.limit_s:
            reasons.append(f"no printer read has finished for {pending:.0f} s")
        for name, pool in self.executors.items():
            probe = self._probes.get(name)
            if probe is not None and probe[0].done():
                probe = None
            if probe is None:
                try:
                    self._probes[name] = (pool.submit(_nothing), now)
                except RuntimeError:         # shut down: the hub is on its way out
                    self._probes.pop(name, None)
            elif now - probe[1] > self.limit_s:
                reasons.append(f"the {name} thread pool has run nothing for {now - probe[1]:.0f} s")
        if self._beat is not None and self._beat[0].is_set():
            self._beat = None
        if self._beat is None:
            ran = threading.Event()
            try:
                self.loop.call_soon_threadsafe(ran.set)
                self._beat = (ran, now)
            except RuntimeError:             # the loop is closed
                pass
        elif now - self._beat[1] > self.limit_s:
            reasons.append(f"the event loop has run nothing for {now - self._beat[1]:.0f} s")
        return "; ".join(reasons) or None

    # ---- acting ------------------------------------------------------------------------------------------------
    def step(self) -> None:
        reason = self.check()
        if reason is None:
            self._held = False
            return
        # Whether it may restart is asked again on EVERY look: a hub held back by the hourly limit is still stuck when
        # the hour has passed. `_held` only stops the same stall being dumped and logged every few seconds.
        recent = self._recent_restarts()
        restart = self.supervised and recent is not None and len(recent) < MAX_RESTARTS
        if restart:
            restart = self._record_restart([*recent, self._wall()])
        if not restart and self._held:
            return
        bail: threading.Timer | None = None
        if restart:
            # Armed FIRST: a dump or a log line that itself hangs must not keep a stuck hub up.
            bail = threading.Timer(DUMP_DEADLINE_S, self._exit, (EXIT_CODE,))
            bail.daemon = True
            bail.start()
        try:
            dump = self.dump(reason)
        except Exception:                    # noqa: BLE001 - no evidence is better than no restart
            log.exception("watchdog: could not write the stack dump")
            dump = None
        if restart:
            log.critical("watchdog: the hub is stuck (%s). Stacks are in %s. Exiting so it is started again.", reason, dump)
            try:
                self._exit(EXIT_CODE)
            finally:
                if bail is not None:
                    bail.cancel()            # only reached where `exit_process` is a test's
        else:
            why = ("nothing would start it again" if not self.supervised
                   else "the restart count cannot be read or saved" if recent is None or len(recent) < MAX_RESTARTS
                   else f"it has already been restarted {len(recent)} times in the last hour")
            log.critical("watchdog: the hub is stuck (%s). Stacks are in %s. NOT restarting: %s.", reason, dump, why)
        self._held = True

    def _recent_restarts(self) -> list[float] | None:
        """Restart times within the window; None when they cannot be known (then there is no restart: it could loop)."""
        try:
            path = self.directory / "restarts.json"
            if not path.exists():
                return []
            now = self._wall()
            return [t for t in json.loads(path.read_text()) if now - WINDOW_S < t <= now + 60]
        except (OSError, ValueError, TypeError):
            return None

    def _record_restart(self, times: list[float]) -> bool:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            tmp = self.directory / "restarts.json.tmp"
            tmp.write_text(json.dumps(times))
            os.replace(tmp, self.directory / "restarts.json")
            return True
        except OSError:
            if not self._held:
                log.exception("watchdog: could not save the restart count")
            return False

    def dump(self, reason: str) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"stall-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(self._wall()))}.txt"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"{reason}\n\n")
            for name, pool in self.executors.items():
                queue = getattr(pool, "_work_queue", None)
                fh.write(f"pool {name}: {len(getattr(pool, '_threads', ()))} threads, "
                         f"{queue.qsize() if queue is not None else '?'} waiting\n")
            fh.write("\n=== threads ===\n")
            fh.flush()
            faulthandler.dump_traceback(file=fh, all_threads=True)
            fh.write("\n=== asyncio tasks (what each is waiting on) ===\n")
            try:                             # read from another thread: best effort, after the part that is safe
                for task in list(asyncio.all_tasks(self.loop)):
                    task.print_stack(file=fh)
            except Exception as e:           # noqa: BLE001
                fh.write(f"could not list the tasks: {type(e).__name__}\n")
        for old in sorted(self.directory.glob("stall-*.txt"))[:-DUMPS_KEPT]:
            old.unlink(missing_ok=True)
        return path

    # ---- lifecycle ---------------------------------------------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="hub-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.check_every_s):
            try:
                self.step()
            except Exception:                # noqa: BLE001 - the watchdog must outlive a bad look
                log.exception("watchdog check failed")


def _nothing() -> None:
    return None


def _supervised() -> bool:
    """Whether something starts the hub again when it exits: launchd is its parent."""
    return sys.platform == "darwin" and os.getppid() == 1


def install(loop: asyncio.AbstractEventLoop, **options: Any) -> Watchdog:
    """What `hub.serve` does first: give name lookups their own pool, own the default pool, and start watching."""
    default = pools.Pool(thread_name_prefix="asyncio")
    loop.set_default_executor(default)
    pools.install_resolver(loop)
    READS.finished()
    dog = Watchdog(loop, {"default": default, "names": pools.NAMES, "reads": pools.READS,
                          "links": pools.LINKS}, **options)
    dog.start()
    return dog
