"""A worker that misses its wake-up must not stop the pool (seen on a running hub: every worker idle, work
queuing up, restarted by the watchdog after five minutes)."""
from __future__ import annotations

import asyncio
import queue
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import pytest

from printerpilot_hub import pools, watchdog


class DeafQueue:
    """A SimpleQueue whose wake-ups are lost: an endless wait never ends, a timed one ends on time and finds nothing;
    only a look that starts after the work arrived sees it."""

    def __init__(self):
        self.items, self.asleep = deque(), threading.Event()
        self.over = threading.Event()

    def put(self, item):
        self.items.append(item)

    def qsize(self):
        return len(self.items)

    def empty(self):
        return not self.items

    def get_nowait(self):
        return self.get(False)

    def get(self, block=True, timeout=None):
        try:
            return self.items.popleft()
        except IndexError:
            if not block:
                raise queue.Empty from None
        self.asleep.set()
        self.over.wait(timeout)
        if timeout is None:
            return None                 # the test is over: let the thread go
        raise queue.Empty


def idle_worker(pool, deaf):
    """One worker, asleep on the deaf queue."""
    pool.submit(int).result(5)
    assert deaf.asleep.wait(5)


def test_a_missed_wake_up_costs_a_moment_not_the_pool(monkeypatch):
    monkeypatch.setattr(pools, "LOOK_AGAIN_S", 0.05)
    deaf, pool = DeafQueue(), pools.Pool(max_workers=1)
    pool._work_queue._q = deaf
    idle_worker(pool, deaf)
    assert [pool.submit(pow, 2, n).result(5) for n in range(5)] == [1, 2, 4, 8, 16]
    pool.shutdown(wait=True)


def test_the_stand_in_really_stops_an_ordinary_pool():
    deaf, pool = DeafQueue(), ThreadPoolExecutor(max_workers=1)
    pool._work_queue = deaf
    idle_worker(pool, deaf)
    late = pool.submit(int)
    time.sleep(0.3)
    assert not late.done() and deaf.qsize() == 1
    deaf.items.clear()
    deaf.over.set()
    pool.shutdown(wait=False)


@pytest.mark.parametrize("pool", [pools.NAMES, pools.READS, pools.LINKS])
def test_the_hubs_own_pools_look_again(pool):
    assert isinstance(pool, pools.Pool) and isinstance(pool._work_queue, pools._Queue)


def test_the_default_pool_looks_again_too(tmp_path):
    async def go():
        loop = asyncio.get_running_loop()
        dog = watchdog.install(loop, directory=tmp_path, supervised=False)
        try:
            assert isinstance(dog.executors["default"], pools.Pool)
            assert await asyncio.to_thread(lambda: 7) == 7
        finally:
            dog.stop()
    asyncio.run(go())


def test_work_still_starts_at_once_and_shutdown_ends_the_workers():
    pool = pools.Pool(max_workers=4)
    list(pool.map(int, range(4)))
    time.sleep(0.05)
    t = time.monotonic()
    pool.submit(int).result(5)
    assert time.monotonic() - t < pools.LOOK_AGAIN_S / 2
    threads = list(pool._threads)
    pool.shutdown(wait=True)
    assert not any(x.is_alive() for x in threads)
