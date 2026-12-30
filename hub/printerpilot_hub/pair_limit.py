"""Counts failed sign-in attempts so a public route cannot be hammered. In memory: a hub restart clears it."""
from __future__ import annotations

import time
from collections import deque
from typing import Callable

class FailureLimiter:
    """Counts failed sign-ins. `per_caller` wrong tries in `window_s` locks that caller out; `overall` locks
    everyone, so a spread-out guesser is stopped too. In memory: a hub restart clears it, which is fine
   ."""

    def __init__(self, per_caller: int = 5, overall: int = 30, window_s: float = 300.0,
                 clock: Callable[[], float] = time.monotonic):
        self.per_caller, self.overall, self.window_s, self._clock = per_caller, overall, window_s, clock
        self._by_caller: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def _trim(self, q: deque[float]) -> None:
        now = self._clock()
        while q and now - q[0] >= self.window_s:
            q.popleft()

    def blocked(self, caller: str) -> bool:
        self._trim(self._all)
        q = self._by_caller.get(caller)
        if q is not None:
            self._trim(q)
            if not q:
                del self._by_caller[caller]
        return len(self._all) >= self.overall or (q is not None and len(q) >= self.per_caller)

    def record_failure(self, caller: str) -> None:
        now = self._clock()
        self._all.append(now)
        self._by_caller.setdefault(caller, deque()).append(now)
