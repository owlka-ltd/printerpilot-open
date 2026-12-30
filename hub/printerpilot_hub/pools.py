"""The thread pools that printer reads and name lookups run on, apart from everything else.

The hub's one default pool stopped completing work for nine hours. Every `asyncio.to_thread` and every name lookup
(`loop.getaddrinfo` runs on that same pool) waited forever, so no printer read finished and every push to Apple
failed with a connect timeout. WHY the pool stopped is not known. So the things the hub cannot live without now have
pools of their own, and recording, compaction and everything else stay on the default one:

* NAMES -- `loop.getaddrinfo` / `getnameinfo` (`install_resolver`), used by every outbound connection by name.
* READS -- the thread hops inside a printer's status read (`reads`).
* LINKS -- opening, restarting and closing a printer's long-lived connection (`links`; Bambu's MQTT). Apart from
  READS so a printer that is slow to answer a connect cannot queue reads behind it.

`watchdog.py` probes all four and restarts the hub when one stops running work.

WHY A POOL STOPS. The watchdog's stacks from several stalls all show the same thing: every worker of
the default pool idle, waiting for work, with work waiting (hundreds of pieces). That is a missed wake-up: a worker
asleep in `SimpleQueue.get()` was signalled and did not wake, and the queue does not signal again until one does, so no
later work wakes anybody either. What loses the signal (a very busy Mac each time) is not proved. So no worker here
waits without end: it looks again every `LOOK_AGAIN_S`, and a missed wake-up costs that long instead of the hub.
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import queue
import socket
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

LOOK_AGAIN_S = 1.0


class _Queue:
    """The queue a ThreadPoolExecutor's workers wait on, with a wait that ends and starts again."""

    def __init__(self) -> None:
        self._q: Any = queue.SimpleQueue()

    def put(self, item: Any) -> None:
        self._q.put(item)

    def get_nowait(self) -> Any:
        return self._q.get_nowait()

    def qsize(self) -> int:
        return self._q.qsize()

    def empty(self) -> bool:
        return self._q.empty()

    def get(self, block: bool = True, timeout: float | None = None) -> Any:
        if not block or timeout is not None:
            return self._q.get(block, timeout)
        while True:
            try:
                return self._q.get(timeout=LOOK_AGAIN_S)
            except queue.Empty:
                continue


class Pool(ThreadPoolExecutor):
    """A ThreadPoolExecutor that a missed wake-up cannot stop (see the module's note)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._work_queue = _Queue()         # type: ignore[assignment]    before any worker starts


NAMES = Pool(max_workers=8, thread_name_prefix="pp-names")
READS = Pool(max_workers=8, thread_name_prefix="pp-reads")
LINKS = Pool(max_workers=4, thread_name_prefix="pp-links")


async def _on(pool: ThreadPoolExecutor, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """`asyncio.to_thread`, on a pool of its own."""
    ctx = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(pool, functools.partial(ctx.run, fn, *args, **kwargs))


async def reads(fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    return await _on(READS, fn, *args, **kwargs)


async def links(fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    return await _on(LINKS, fn, *args, **kwargs)


def install_resolver(loop: asyncio.AbstractEventLoop) -> None:
    """Every name lookup this loop makes (asyncio, aiohttp, httpx through anyio) runs on NAMES."""

    async def getaddrinfo(host, port, *, family=0, type=0, proto=0, flags=0):
        return await loop.run_in_executor(NAMES, socket.getaddrinfo, host, port, family, type, proto, flags)

    async def getnameinfo(sockaddr, flags=0):
        return await loop.run_in_executor(NAMES, socket.getnameinfo, sockaddr, flags)

    loop.getaddrinfo = getaddrinfo          # type: ignore[method-assign]
    loop.getnameinfo = getnameinfo          # type: ignore[method-assign]
