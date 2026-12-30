"""Slice W4: staying awake while a print runs or the relay is in use, and reconnecting the relay after the computer wakes.

Driven through a fake of ``SetThreadExecutionState`` that records WHICH THREAD made each call (the request belongs to the thread that
made it on Windows, so "one dedicated thread, always the same" is the property that matters). That the real call is accepted and later
withdrawn is ``test_windows_lan_real.py`` on the Windows runner; that a PC really stays awake cannot be shown by a runner.

MUTATIONS: make the call from the caller's thread; skip the release when the last reason goes; release on the first of two reasons;
return the "print" request on a failed poll; drop the cancel in ``RelayClient.nudge``; compare the wall gap against the interval
alone (no ``jump``).
"""
import asyncio
import threading
import time

import pytest

from printerpilot_hub import awake, hostos
from printerpilot_hub.awake import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, StayAwake
from platform_marks import WINDOWS


class FakeKernel:
    def __init__(self, result=1):
        self.calls: list[tuple[int, str]] = []
        self.result = result
        self.fail_with: Exception | None = None

    def set_state(self, flags):
        self.calls.append((flags, threading.current_thread().name))
        if self.fail_with:
            raise self.fail_with
        return self.result

    def flags(self):
        return [f for f, _ in self.calls]


HOLD = ES_CONTINUOUS | ES_SYSTEM_REQUIRED


def keeper(api=None, enabled=True):
    return StayAwake(api or FakeKernel(), enabled=enabled)


# ---- the request and its release ------------------------------------------------------------------------------
def test_holding_asks_windows_once_with_continuous_and_system_required_and_releasing_withdraws_it():
    k = FakeKernel()
    s = keeper(k)
    s.hold("print")
    assert s.settle() and k.flags() == [HOLD]
    assert HOLD == 0x80000001, "ES_CONTINUOUS | ES_SYSTEM_REQUIRED, as documented"
    assert s.active()
    s.release("print")
    assert s.settle() and k.flags() == [HOLD, ES_CONTINUOUS], "ES_CONTINUOUS alone takes the request back"
    assert not s.active()
    s.close()


def test_the_display_is_never_kept_on():
    """ES_DISPLAY_REQUIRED (0x2) would keep the screen lit all night. MUTATION: add it to HOLD."""
    assert awake.HOLD & 0x2 == 0


def test_every_call_is_made_by_one_dedicated_thread_not_the_caller_and_not_a_worker():
    """The request belongs to the thread that made it and ends with it. MUTATION: call the api in ``hold``/``release`` directly."""
    k = FakeKernel()
    s = keeper(k)
    done = threading.Event()

    def from_a_worker():
        s.hold("print")
        done.set()
    threading.Thread(target=from_a_worker, name="a-worker-that-will-end").start()
    done.wait(5)
    s.settle()
    s.release("print")
    s.settle()
    s.hold("relay")
    s.settle()
    threads = {t for _, t in k.calls}
    assert threads == {"stay-awake"}, k.calls
    assert threading.current_thread().name not in threads
    s.close()


def test_two_reasons_one_request_and_it_is_kept_until_the_last_is_released():
    k = FakeKernel()
    s = keeper(k)
    s.hold("print")
    s.hold("relay")
    s.hold("relay")                       # holding twice for the same reason is one hold
    s.settle()
    assert k.flags() == [HOLD], "a second reason must not ask Windows again"
    s.release("print")
    s.settle()
    assert k.flags() == [HOLD] and s.held() == {"relay"}, "still wanted by the relay: not withdrawn"
    s.release("print")                    # releasing what is not held changes nothing
    s.release("relay")
    s.settle()
    assert k.flags() == [HOLD, ES_CONTINUOUS]
    s.close()


def test_releasing_something_never_held_never_calls_windows():
    k = FakeKernel()
    s = keeper(k)
    s.release("print")
    s.settle()
    assert k.calls == []
    s.close()


def test_after_a_resume_the_request_is_made_again_even_though_nothing_changed():
    k = FakeKernel()
    s = keeper(k)
    s.hold("print")
    s.settle()
    s.reassert()
    s.settle()
    assert k.flags() == [HOLD, HOLD]
    s.release("print")
    s.settle()
    s.reassert()                          # nothing wanted: the "again" is a release, harmless, and not a hold
    s.settle()
    assert k.flags()[-1] == ES_CONTINUOUS
    s.close()


def test_a_reassert_with_nothing_held_does_not_hold():
    k = FakeKernel()
    s = keeper(k)
    s.reassert()
    s.settle()
    assert HOLD not in k.flags()
    s.close()


def test_closing_gives_the_request_back():
    k = FakeKernel()
    s = keeper(k)
    s.hold("print")
    s.settle()
    s.close()
    assert k.flags() == [HOLD, ES_CONTINUOUS] and not s.active()


def test_a_refusal_from_windows_is_recorded_not_retried_in_a_loop_and_not_claimed():
    k = FakeKernel(result=0)              # SetThreadExecutionState returns 0 on failure
    s = keeper(k)
    s.hold("print")
    assert s.settle()
    time.sleep(0.1)
    assert k.flags() == [HOLD], "one try, not a busy loop"
    assert s.last_error and not s.active(), "and the books must not say it is awake"
    s.close()


def test_a_call_that_raises_does_not_kill_the_keeper():
    k = FakeKernel()
    k.fail_with = OSError("boom")
    s = keeper(k)
    s.hold("print")
    s.settle()
    assert "OSError" in (s.last_error or "")
    k.fail_with = None
    s.release("print")
    s.hold("relay")
    assert s.settle() and k.flags()[-1] == HOLD and s.active()
    s.close()


def test_off_windows_nothing_is_called_and_no_thread_is_started(monkeypatch):
    monkeypatch.setattr(hostos, "platform_name", lambda: "darwin")
    k = FakeKernel()
    s = StayAwake(k)
    before = threading.active_count()
    s.hold("print")
    assert s.settle() and k.calls == [] and threading.active_count() == before
    assert s.held() == {"print"} and not s.active()
    s.close()


@pytest.mark.skipif(WINDOWS, reason="on Windows the real wrapper IS built; test_windows_lan_real.py exercises it")
def test_the_real_kernel_wrapper_is_not_built_off_windows():
    """No ctypes.WinDLL on a Mac: building it must fail loudly into last_error, never crash the hub."""
    s = StayAwake(None, enabled=True)
    s.hold("print")
    s.settle()
    assert s.last_error or s.active() is False
    s.close()


# ---- who asks: printers and the relay ---------------------------------------------------------------------------
class Script:
    """printers() returns the next scripted answer; sleep() advances the script and ends the loop when it runs out."""

    def __init__(self, answers, relay=None):
        self.answers, self.relay, self.i = answers, relay or [], 0
        self.sleeps = 0

    async def printers(self):
        a = self.answers[min(self.i, len(self.answers) - 1)]
        if isinstance(a, Exception):
            raise a
        return a

    def in_use(self):
        return self.relay[min(self.i, len(self.relay) - 1)] if self.relay else False

    async def sleep(self, s):
        self.i += 1
        self.sleeps += 1
        if self.i >= len(self.answers):
            raise asyncio.CancelledError


class Recorder:
    def __init__(self):
        self.log = []
        self._held = set()

    def set(self, reason, wanted):
        (self._held.add if wanted else self._held.discard)(reason)
        self.log.append((reason, wanted, frozenset(self._held)))

    def release(self, reason):
        self._held.discard(reason)
        self.log.append((reason, "released", frozenset(self._held)))


def P(state):
    return [{"id": "a", "state": state}]


async def test_a_print_holds_the_pc_awake_and_the_end_of_it_lets_go():
    r, sc = Recorder(), Script([P("idle"), P("printing"), P("printing"), P("paused"), P("idle")])
    with pytest.raises(asyncio.CancelledError):
        await awake.watch(r, sc.printers, None, sleep=sc.sleep)
    wanted = [w for (reason, w, _) in r.log if reason == "print" and w in (True, False)]
    assert wanted == [False, True, True, True, False], "idle, printing, printing, paused (still a print), idle"


async def test_a_poll_that_fails_leaves_the_print_request_as_it_was():
    """MUTATION: ``awake.set("print", False)`` in the except branch. A printer that stops answering mid-print is exactly when the PC
    must not be allowed to sleep."""
    r, sc = Recorder(), Script([P("printing"), OSError("printer offline"), OSError("still offline"), P("idle")])
    with pytest.raises(asyncio.CancelledError):
        await awake.watch(r, sc.printers, None, sleep=sc.sleep)
    states = [w for (reason, w, _) in r.log if reason == "print" and w in (True, False)]
    assert states == [True, False], "the failed polls changed nothing; only the later idle answer released it"


async def test_the_relay_in_use_holds_and_not_in_use_lets_go():
    r = Recorder()
    sc = Script([P("idle")] * 4, relay=[False, True, True, False])
    with pytest.raises(asyncio.CancelledError):
        await awake.watch(r, sc.printers, sc.in_use, sleep=sc.sleep)
    relay = [w for (reason, w, _) in r.log if reason == "relay" and w in (True, False)]
    assert relay == [False, True, True, False]


async def test_cancelling_the_watcher_releases_everything():
    r, sc = Recorder(), Script([P("printing")], relay=[True])
    with pytest.raises(asyncio.CancelledError):
        await awake.watch(r, sc.printers, sc.in_use, sleep=sc.sleep)
    assert r._held == set(), "a stopped hub must not leave the PC awake"


async def test_idle_printers_and_rows_of_the_wrong_shape_hold_nothing():
    r, sc = Recorder(), Script([[{"id": "a", "state": "idle"}, "junk", None, {"id": "b"}]])
    with pytest.raises(asyncio.CancelledError):
        await awake.watch(r, sc.printers, None, sleep=sc.sleep)
    assert not any(w is True for (_, w, _) in r.log)


# ---- noticing a resume ----------------------------------------------------------------------------------------------
async def run_resume(clock_steps, interval=5.0, jump=30.0):
    """Feed ``watch_for_resume`` a wall clock that reads the given values, one per wake-up."""
    it = iter(clock_steps)
    seen = []

    async def sleep(s):
        pass

    def wall():
        try:
            return next(it)
        except StopIteration:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await awake.watch_for_resume(seen.append, interval=interval, jump=jump, wall=wall, sleep=sleep)
    return seen


async def test_a_long_gap_in_the_wall_clock_is_a_resume_and_reports_how_long():
    seen = await run_resume([0, 5, 10, 3610, 3615])
    assert seen == [3600]


async def test_ordinary_ticks_and_a_slow_machine_are_not_a_resume():
    """MUTATION: drop ``+ jump`` from the comparison: a loop that merely ran late (a busy PC, 12 s for a 5 s sleep) reconnects."""
    assert await run_resume([0, 5, 10, 22, 27]) == []


async def test_a_clock_set_backwards_is_ignored():
    assert await run_resume([1000, 1005, 500, 505]) == []


async def test_two_sleeps_are_two_resumes():
    assert await run_resume([0, 5, 400, 405, 1000, 1005]) == [395, 595]


async def test_a_resume_handler_that_raises_does_not_stop_the_watcher(caplog):
    it = iter([0, 100, 105, 300, 305])
    calls = []

    def handler(gap):
        calls.append(gap)
        raise RuntimeError("relay gone")

    async def sleep(s):
        pass

    def wall():
        try:
            return next(it)
        except StopIteration:
            raise asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await awake.watch_for_resume(handler, interval=5.0, jump=30.0, wall=wall, sleep=sleep)
    assert calls == [100, 195]


async def test_an_async_resume_handler_is_awaited():
    done = []

    async def handler(gap):
        done.append(gap)
    it = iter([0, 100, 105])

    async def sleep(s):
        pass

    def wall():
        try:
            return next(it)
        except StopIteration:
            raise asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await awake.watch_for_resume(handler, interval=5.0, jump=30.0, wall=wall, sleep=sleep)
    assert done == [100]
