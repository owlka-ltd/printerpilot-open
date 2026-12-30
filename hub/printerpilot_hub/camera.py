"""Shared camera upstreams: ONE connection per camera, fanned out to every viewer and the recorder."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable

from .drivers.base import Driver, DriverError

log = logging.getLogger("printerpilot.camera")
FRESH_S = 4.0


@dataclass
class _Upstream:
    task: asyncio.Task | None = None
    latest: bytes | None = None
    latest_at: float = 0.0
    kept: tuple[bytes, float] | None = None    # the last picture this camera gave by any road, and when (epoch seconds)
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    holders: int = 0           # recorder holds (persistent cameras)
    connections: int = 0       # how many upstream connections were opened (observable in tests)


class CameraHub:
    def __init__(self, resolve: Callable[[str], Driver | None]):
        self._resolve = resolve
        self._ups: dict[str, _Upstream] = {}

    def _up(self, cid: str) -> _Upstream:
        return self._ups.setdefault(cid, _Upstream())

    def is_persistent(self, cid: str) -> bool:
        d = self._resolve(cid)
        return bool(d and d.persistent_camera)

    # ---- upstream lifecycle ---------------------------------------------------------------
    def _ensure(self, cid: str) -> _Upstream:
        up = self._up(cid)
        if up.task is None or up.task.done():
            up.task = asyncio.create_task(self._pump(cid, up), name=f"camera-{cid}")
        return up

    def _wanted(self, up: _Upstream) -> bool:
        return bool(up.subscribers) or up.holders > 0

    async def _pump(self, cid: str, up: _Upstream) -> None:
        backoff = 1.0
        while self._wanted(up):
            # Re-resolved on EVERY attempt: a holder that opened a remembered-offline own camera must pick up the real driver
            # when the printer reconnects, with no release and re-acquire.
            drv = self._resolve(cid)
            if not drv:
                return
            try:
                up.connections += 1
                async for frame in drv.camera_stream(cid):
                    backoff = 1.0
                    up.latest, up.latest_at = frame, time.monotonic()
                    up.kept = (frame, time.time())
                    for q in list(up.subscribers):
                        if q.full():
                            try:
                                q.get_nowait()  # slow viewer: drop its oldest frame
                            except asyncio.QueueEmpty:
                                pass
                        q.put_nowait(frame)
                    if not self._wanted(up):
                        return
            except asyncio.CancelledError:
                raise
            except DriverError as e:
                log.info("camera %s upstream: %s", cid, e.reason)
            except Exception:
                log.exception("camera %s upstream crashed", cid)
            if not self._wanted(up):
                return
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 15.0)

    async def _stop_if_idle(self, cid: str) -> None:
        up = self._up(cid)
        if not self._wanted(up) and up.task and not up.task.done():
            up.task.cancel()
            try:
                await up.task
            except (asyncio.CancelledError, Exception):
                pass
            up.task = None

    # ---- viewers ------------------------------------------------------------------------------
    async def subscribe(self, cid: str) -> AsyncIterator[bytes]:
        up = self._up(cid)
        q: asyncio.Queue = asyncio.Queue(maxsize=2)
        up.subscribers.add(q)
        self._ensure(cid)
        try:
            if up.latest is not None and time.monotonic() - up.latest_at < FRESH_S:
                q.put_nowait(up.latest)
            while True:
                yield await q.get()
        finally:
            up.subscribers.discard(q)
            await self._stop_if_idle(cid)

    def acquire(self, cid: str) -> None:
        self._up(cid).holders += 1
        self._ensure(cid)

    def release(self, cid: str) -> None:
        up = self._up(cid)
        up.holders = max(0, up.holders - 1)
        if not self._wanted(up):
            asyncio.get_running_loop().create_task(self._stop_if_idle(cid))

    async def snapshot(self, cid: str) -> bytes:
        up = self._up(cid)
        if up.latest is not None and time.monotonic() - up.latest_at < FRESH_S and self._wanted(up):
            return up.latest
        drv = self._resolve(cid)
        if drv is None:
            raise DriverError("unknown camera")
        body = await drv.camera_snapshot(cid)
        up.kept = (body, time.time())
        return body

    def last_picture(self, cid: str) -> tuple[bytes, float] | None:
        """The last picture this camera gave since the hub started, however old, and when. Never asks the camera."""
        up = self._ups.get(cid)
        return up.kept if up else None

    def recovery(self, cid: str) -> dict | None:
        drv = self._resolve(cid)
        return drv.camera_recovery(cid) if drv else None

    def viewer_count(self, cid: str) -> int:
        return len(self._up(cid).subscribers)

    async def close(self) -> None:
        for cid in list(self._ups):
            up = self._ups[cid]
            up.subscribers.clear()
            up.holders = 0
            await self._stop_if_idle(cid)
