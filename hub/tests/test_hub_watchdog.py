"""watchdog.py and pools.py: a hub that is alive but no longer doing its job ends itself, with the evidence, and not in a loop."""
from __future__ import annotations

import asyncio
import json
import threading
from concurrent.futures import Future, ThreadPoolExecutor

import pytest

from printerpilot_hub import pools, watchdog
from printerpilot_hub.manager import Manager


class Exited(BaseException):
    pass


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Pool:
    """A thread pool that runs what it is given only while `alive`."""

    def __init__(self):
        self.alive = True

    def submit(self, fn):
        f: Future = Future()
        if self.alive:
            f.set_result(fn())
        return f


class Loop:
    def __init__(self):
        self.alive = True

    def call_soon_threadsafe(self, fn):
        if self.alive:
            fn()


def make(tmp_path, **kw):
    clock = kw.pop("clock", Clock())
    exits: list[int] = []

    def process_ends(code):          # `os._exit` never returns: nor does this
        exits.append(code)
        raise Exited

    opts = dict(progress=watchdog.ReadProgress(clock), directory=tmp_path / "wd", supervised=True, exit_process=process_ends,
                clock=clock, wall=clock)
    opts.update(kw)
    dog = watchdog.Watchdog(opts.pop("loop", Loop()), opts.pop("executors", {"default": Pool()}), **opts)
    return dog, clock, exits


def run(dog, clock, seconds, each=None):
    for _ in range(int(seconds / dog.check_every_s)):
        if each:
            each()
        try:
            dog.step()
        except Exited:
            return
        clock.t += dog.check_every_s


def test_a_healthy_hub_is_left_alone(tmp_path):
    dog, clock, exits = make(tmp_path)

    def reads():
        dog.progress.started()
        dog.progress.finished()

    run(dog, clock, 3600, reads)
    assert exits == [] and not (tmp_path / "wd").exists()


def test_a_hub_nobody_is_asking_anything_is_left_alone(tmp_path):
    dog, clock, exits = make(tmp_path)
    run(dog, clock, 3600)
    assert exits == []


def test_reads_that_never_finish_end_the_hub_with_the_stacks(tmp_path):
    dog, clock, exits = make(tmp_path)
    run(dog, clock, watchdog.LIMIT_S - 15, dog.progress.started)
    assert exits == []
    run(dog, clock, 60, dog.progress.started)
    assert exits == [watchdog.EXIT_CODE]
    [dump] = (tmp_path / "wd").glob("stall-*.txt")
    text = dump.read_text()
    assert "no printer read has finished" in text and "test_hub_watchdog.py" in text


def test_a_pool_that_runs_nothing_ends_the_hub(tmp_path):
    pool = Pool()
    pool.alive = False
    dog, clock, exits = make(tmp_path, executors={"names": pool})
    run(dog, clock, watchdog.LIMIT_S + 60)
    assert exits == [watchdog.EXIT_CODE]
    assert "the names thread pool has run nothing" in next((tmp_path / "wd").glob("stall-*.txt")).read_text()


def test_a_real_pool_with_every_thread_held_is_noticed(tmp_path):
    release = threading.Event()
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        for _ in range(2):
            pool.submit(release.wait)
        dog, clock, exits = make(tmp_path, executors={"default": pool})
        run(dog, clock, watchdog.LIMIT_S + 60)
        assert exits == [watchdog.EXIT_CODE]
    finally:
        release.set()
        pool.shutdown()


def test_a_dead_event_loop_ends_the_hub(tmp_path):
    loop = Loop()
    loop.alive = False
    dog, clock, exits = make(tmp_path, loop=loop)
    run(dog, clock, watchdog.LIMIT_S + 60)
    assert exits == [watchdog.EXIT_CODE]


def test_a_mac_that_slept_is_not_a_stuck_hub(tmp_path):
    pool = Pool()
    pool.alive = False
    dog, clock, exits = make(tmp_path, executors={"default": pool})
    dog.progress.started()
    dog.step()
    clock.t += 8 * 3600
    dog.step()
    assert exits == []


def test_it_restarts_at_most_three_times_an_hour(tmp_path):
    clock = Clock()
    exits: list[int] = []

    def hub_that_is_stuck_from_the_start():
        dog, _, got = make(tmp_path, clock=clock)
        run(dog, clock, watchdog.LIMIT_S + 60, dog.progress.started)
        exits.extend(got)

    for _ in range(6):
        hub_that_is_stuck_from_the_start()
    assert exits == [watchdog.EXIT_CODE] * watchdog.MAX_RESTARTS
    clock.t += watchdog.WINDOW_S
    hub_that_is_stuck_from_the_start()
    assert len(exits) == watchdog.MAX_RESTARTS + 1


def test_the_hub_that_was_held_back_restarts_once_the_hour_has_passed(tmp_path):
    """The SAME instance: the fourth stuck hub is not exited, stays stuck, and must not stay up for good."""
    clock = Clock()
    (tmp_path / "wd").mkdir()
    (tmp_path / "wd" / "restarts.json").write_text(json.dumps([clock.t - 10] * watchdog.MAX_RESTARTS))
    dog, _, exits = make(tmp_path, clock=clock)
    run(dog, clock, watchdog.LIMIT_S + 600, dog.progress.started)
    assert exits == [] and len(list((tmp_path / "wd").glob("stall-*.txt"))) == 1          # said and dumped once
    run(dog, clock, watchdog.WINDOW_S, dog.progress.started)
    assert exits == [watchdog.EXIT_CODE]


def test_no_restart_when_the_count_cannot_be_read(tmp_path):
    (tmp_path / "wd").mkdir()
    (tmp_path / "wd" / "restarts.json").write_text("not json")
    dog, clock, exits = make(tmp_path)
    run(dog, clock, watchdog.LIMIT_S + 60, dog.progress.started)
    assert exits == [] and list((tmp_path / "wd").glob("stall-*.txt"))


def test_no_exit_where_nothing_would_start_the_hub_again(tmp_path):
    dog, clock, exits = make(tmp_path, supervised=False)
    run(dog, clock, watchdog.LIMIT_S * 3, dog.progress.started)
    assert exits == [] and len(list((tmp_path / "wd").glob("stall-*.txt"))) == 1
    assert not (tmp_path / "wd" / "restarts.json").exists()


def test_a_dump_that_fails_still_restarts(tmp_path, monkeypatch):
    dog, clock, exits = make(tmp_path)
    monkeypatch.setattr(dog, "dump", lambda reason: (_ for _ in ()).throw(OSError("full")))
    run(dog, clock, watchdog.LIMIT_S + 60, dog.progress.started)
    assert exits == [watchdog.EXIT_CODE]
    assert json.loads((tmp_path / "wd" / "restarts.json").read_text())


async def test_a_cancelled_read_counts_as_unfinished_and_a_finished_one_clears_it(monkeypatch, tmp_path):
    progress = watchdog.ReadProgress()
    monkeypatch.setattr(watchdog, "READS", progress)
    mgr = Manager.__new__(Manager)
    mgr.entries = {"a": {"id": "a"}}
    gate = asyncio.Event()

    async def read(pid, e, *, surfaced):
        await gate.wait()
        return {"id": pid}

    mgr._read_printer = read
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(mgr.printer("a"), 0.05)
    assert progress.pending_s() > 0
    gate.set()
    await mgr.printer("a")
    assert progress.pending_s() == 0


async def test_name_lookups_run_while_the_default_pool_is_stuck(tmp_path):
    loop = asyncio.get_running_loop()
    dog = watchdog.install(loop, directory=tmp_path, check_every_s=3600)
    release = threading.Event()
    try:
        for _ in range(64):
            loop.run_in_executor(None, release.wait)
        assert await asyncio.wait_for(loop.getaddrinfo("localhost", 80), 5)
        assert await asyncio.wait_for(pools.reads(lambda: 7), 5) == 7
    finally:
        release.set()
        dog.stop()


async def test_the_hub_installs_the_watchdog_before_it_connects_anywhere():
    import inspect

    from printerpilot_hub import hub
    source = inspect.getsource(hub.serve)
    assert source.index("watchdog.install(") < source.index("manager.start()")
