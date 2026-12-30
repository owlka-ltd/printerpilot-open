"""A CAMERA THAT CANNOT BE REACHED IS REMEMBERED FOR A WHILE, SO NOBODY ASKS IT SIX TIMES A SECOND.

THE STORM. The hub log held about 59,000 `503` answers a day to `GET /v1/cameras/bambu-h3c-cam/live`: roughly 350 a
minute, in bursts of four at the same instant, round the clock. Every one made the hub try the printer's camera for about
17 seconds (an 8 s snapshot, then a 12 s wait on the stream) before answering 503. The caller is the Mac app on this
machine (`printerpilot-desktop`, holding 28 connections to the hub): it re-asks the moment it is refused, with no pause.
The access log records no user agent, so the client was found from the socket table (`lsof`), not from the log.

WHAT THIS DOES. The first failure for a camera is remembered. Until `retry_in` seconds have passed every further ask is
answered AT ONCE with `503` and a `Retry-After`, without touching the printer. The wait doubles on each fresh failure
(2 s, 4 s ... 60 s) and one success forgets it. A camera that is back is noticed within one wait.

WHAT THIS CANNOT DO. It cannot make the app stop asking; that is the app's back-off (workstream C). It makes each ask cost
the hub almost nothing and tells the app, in the standard header, how long to wait.
THREAT MODEL: accidents (a client that retries in a loop), not a hostile caller.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

#: The first wait after a failure, the most it grows to, and the factor each further failure multiplies it by.
FIRST_WAIT_S = 2.0
MAX_WAIT_S = 60.0


class CameraBackoff:
    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        #: camera id -> (when to try again, the wait that was just served)
        self._down: dict[str, tuple[float, float]] = {}

    def retry_in(self, cid: str) -> int | None:
        """Whole seconds (at least 1) until this camera may be tried again, or None when it may be tried now."""
        with self._lock:
            hit = self._down.get(cid)
            if hit is None:
                return None
            left = hit[0] - self._clock()
            return max(1, int(left + 0.999)) if left > 0 else None

    def failed(self, cid: str) -> int:
        """Remember a failure; returns the seconds the next callers are told to wait. A failure while the wait is still
        running (a request already in flight) does not lengthen it: only a fresh failure after the wait doubles it."""
        with self._lock:
            now = self._clock()
            hit = self._down.get(cid)
            if hit is not None and hit[0] > now:
                return max(1, int(hit[0] - now + 0.999))
            # A failure long after the last one is a new episode, not a continuation of the old one's growing wait.
            fresh = hit is None or now - hit[0] > 2 * MAX_WAIT_S
            wait = FIRST_WAIT_S if fresh else min(MAX_WAIT_S, hit[1] * 2)
            self._down[cid] = (now + wait, wait)
            return max(1, int(wait))

    def worked(self, cid: str) -> None:
        with self._lock:
            self._down.pop(cid, None)
