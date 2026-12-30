"""Keep the computer awake while the hub has work that must not be missed (slice W4), and notice when it has woken up.

WHY. A PC that goes to sleep overnight in the middle of a print stops watching that print, and a phone away from home gets
no answer. The Mac Mini the hub grew up on never sleeps; a customer's PC will. Windows lets a program say "do not sleep on
my account" with ``SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)``, and take the request back with
``ES_CONTINUOUS`` alone. That stops the IDLE sleep timer; it does not stop the customer closing the lid or choosing Sleep, and
it never keeps the screen on (``ES_DISPLAY_REQUIRED`` is deliberately not used).

THE CALL IS PER THREAD. Windows ties the request to the thread that made it and drops it when that thread ends. A call from a
``asyncio.to_thread`` worker would vanish with the worker, and a call from the event loop would be undone by a release made
anywhere else. So ONE dedicated thread, started the first time something asks, makes every call, and holds the request for as
long as any REASON for it is held ("print", "relay"). The process ending ends the thread, which ends the request: a crashed
hub cannot leave the PC awake for ever.

Everything off Windows is a no-op that still keeps the books (so a Mac test can pin when it WOULD ask).
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Awaitable, Callable

from . import hostos
from .models import ACTIVE_STATES

log = logging.getLogger("printerpilot.awake")

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
HOLD = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
RELEASE = ES_CONTINUOUS


class _Kernel:
    """``SetThreadExecutionState``. Returns the PREVIOUS state; 0 means Windows refused. A thread that never asked before can have no
    state at all, which also comes back as 0 -- told apart by the last-error code, and answered as ES_CONTINUOUS (what it effectively had)."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ct = ctypes
        self._f = ctypes.WinDLL("kernel32", use_last_error=True).SetThreadExecutionState
        self._f.argtypes, self._f.restype = [wintypes.DWORD], wintypes.DWORD

    def set_state(self, flags: int) -> int:
        self._ct.set_last_error(0)
        prev = int(self._f(flags & 0xFFFFFFFF))
        if prev == 0:
            code = self._ct.get_last_error()
            if code == 0:
                return ES_CONTINUOUS
            raise OSError(code, f"SetThreadExecutionState failed (Windows error {code})")
        return prev


class StayAwake:
    def __init__(self, api: Any = None, *, enabled: bool | None = None):
        self._api = api
        self._enabled = hostos._on_windows() if enabled is None else enabled
        self._reasons: set[str] = set()
        self._cv = threading.Condition()
        self._applied = False             # Windows has been asked to stay awake and said yes
        self._dirty = False               # something changed (or reassert()) since the keeper last looked
        self._force = False               # ask again even if the answer would be the same
        self._busy = False                # the keeper is in the middle of a call
        self._closed = False
        self._thread: threading.Thread | None = None
        self.last_error: str | None = None

    # ---- what callers use -----------------------------------------------------------------------------------
    def hold(self, reason: str) -> None:
        with self._cv:
            if reason in self._reasons:
                return
            self._reasons.add(reason)
            log.info("staying awake: %s", reason)
            self._wake_locked()

    def release(self, reason: str) -> None:
        with self._cv:
            if reason not in self._reasons:
                return
            self._reasons.discard(reason)
            log.info("no longer staying awake for: %s", reason)
            self._wake_locked()

    def set(self, reason: str, wanted: bool) -> None:
        (self.hold if wanted else self.release)(reason)

    def reassert(self) -> None:
        """After a resume from sleep: make the request again if one is wanted. Harmless when it is already in force."""
        with self._cv:
            self._force = True
            self._wake_locked()

    def held(self) -> frozenset[str]:
        with self._cv:
            return frozenset(self._reasons)

    def active(self) -> bool:
        """Whether Windows has actually accepted a request to stay awake (always False off Windows)."""
        with self._cv:
            return self._applied

    def settle(self, timeout: float = 5.0) -> bool:
        """Wait until the keeper thread has made the calls for everything asked so far. For tests and for shutdown."""
        with self._cv:
            return self._cv.wait_for(lambda: (not self._enabled) or (not self._dirty and not self._busy), timeout)

    def close(self) -> None:
        """Take the request back and end the keeper thread."""
        with self._cv:
            self._reasons.clear()
            self._closed = True
            self._cv.notify_all()
        t = self._thread
        if t is not None:
            t.join(5.0)

    # ---- the keeper thread ----------------------------------------------------------------------------------
    def _wake_locked(self) -> None:
        if not self._enabled:
            return
        self._dirty = True
        if self._thread is None:
            self._thread = threading.Thread(target=self._keep, name="stay-awake", daemon=True)
            self._thread.start()
        self._cv.notify_all()

    def _call(self, api: Any, flags: int) -> bool:
        """One call, made WITHOUT the lock (a slow system call must not stop callers recording a reason). True if Windows accepted."""
        self._cv.release()
        try:
            try:
                return bool(api.set_state(flags))              # 0 = refused
            except Exception as e:                               # noqa: BLE001
                self.last_error = f"{type(e).__name__}: {e}"
                return False
        finally:
            self._cv.acquire()

    def _keep(self) -> None:
        try:
            api = self._api or _Kernel()
        except Exception as e:                                       # noqa: BLE001
            with self._cv:
                self.last_error = f"{type(e).__name__}: {e}"
                log.warning("cannot ask Windows to stay awake: %s", self.last_error)
                self._enabled = False
                self._cv.notify_all()
            return
        with self._cv:
            while True:
                if self._closed:
                    if self._applied:
                        self._busy = True
                        self._call(api, RELEASE)
                        self._applied, self._busy = False, False
                        self._cv.notify_all()
                    return
                if not self._dirty:
                    self._cv.wait()
                    continue
                self._dirty = False
                want, force, self._force = bool(self._reasons), self._force, False
                # Ask when the answer differs from what is in force, after a resume, or when the last ask was refused (a change
                # in what is wanted is the retry; there is no timer, so a refusal is never a busy loop).
                if want != self._applied or force or (want and self.last_error):
                    self._busy = True
                    self.last_error = None
                    ok = self._call(api, HOLD if want else RELEASE)
                    if not ok:
                        self.last_error = self.last_error or "SetThreadExecutionState failed"
                        log.warning("Windows refused the request to stay awake (%s)", self.last_error)
                    self._applied = want and ok
                    self._busy = False
                    self._cv.notify_all()
                else:
                    self._cv.notify_all()


_shared: StayAwake | None = None
_shared_lock = threading.Lock()


def shared() -> StayAwake:
    """The hub's one StayAwake."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = StayAwake()
        return _shared


async def watch(awake: StayAwake, printers: Callable[[], Awaitable[list[dict[str, Any]]]],
                relay_in_use: Callable[[], bool] | None = None, *, interval: float = 20.0,
                sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
    """Hold "print" while any printer is printing or paused, and "relay" while the relay is in use. Runs until cancelled.
    A poll that FAILS leaves the print reason as it was: an unreachable printer must not let the PC sleep through a print."""
    try:
        while True:
            try:
                rows = await printers()
                awake.set("print", any(isinstance(p, dict) and p.get("state") in ACTIVE_STATES for p in rows))
            except asyncio.CancelledError:
                raise
            except Exception as e:                                   # noqa: BLE001
                log.info("stay-awake: could not read the printers (%s); leaving the print request as it was", type(e).__name__)
            if relay_in_use is not None:
                try:
                    awake.set("relay", bool(relay_in_use()))
                except Exception as e:                               # noqa: BLE001
                    log.info("stay-awake: could not read the relay (%s)", type(e).__name__)
            await sleep(interval)
    finally:
        awake.release("print")
        awake.release("relay")


async def watch_for_resume(on_resume: Callable[[float], Any], *, interval: float = 5.0, jump: float = 30.0,
                           wall: Callable[[], float] | None = None,
                           sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
    """Call ``on_resume(seconds_asleep)`` when the wall clock has moved on by much more than the loop slept for.

    The WALL clock on purpose: whether the monotonic clock counts the time a PC spent asleep differs by Windows version and by
    kind of sleep, and the wall clock always does. A clock set forwards by hand looks the same and costs one needless
    reconnect. A clock set backwards is ignored."""
    import time
    wall = wall or time.time
    last = wall()
    while True:
        await sleep(interval)
        now = wall()
        gap, last = now - last, now
        if gap > interval + jump:
            log.info("the computer was asleep or stopped for about %.0f s; reconnecting", gap)
            try:
                res = on_resume(gap)
                if asyncio.iscoroutine(res):
                    await res
            except asyncio.CancelledError:
                raise
            except Exception:                                        # noqa: BLE001
                log.exception("the resume handler failed")
