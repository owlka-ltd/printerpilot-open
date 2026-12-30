"""The plan card's check of the finished file (thin tall walls, overhangs, small feet, long bridges), run in its OWN
low-priority process. The check before a send (``preflight.py``) asks here too, so no G-code's shape is ever read in the hub.

MEASURED: on a 20 MB file ``plan.analyze_gcode`` is about 15 s of pure Python. On a thread inside the hub it held
the interpreter lock, and other requests (``/v1/queue``) waited up to 5.4 s behind it.

* **Its own process** (``python -m printerpilot_hub.slicer.plan_check``), started and ended through ``hostos`` as every other
  child of the hub is, one at a time, for at most ``TIMEOUT_S``.
* **Never here instead.** If the process cannot start, fails, is killed, runs too long or answers nonsense, the answer says the
  check could not run. The sentence is carried as an entry in ``flags`` because that is the list every app already shows: an
  empty list looks like a file with nothing wrong.
* **Never left behind.** Cancelling the slice or stopping the hub kills it. If the hub itself is killed outright, the pipe the
  hub holds open to the child closes, and the child ends itself.
* **Once per finished file**, kept by its contents, because the queue holds its own copy of what was sliced. A changed file is
  checked again; a check that could not run, or that did not get through the whole file, is not kept.
* **A send only waits a little** (``wait_s``). The check then goes on by itself, so the answer is there for the next ask, and
  gives way at once to a check of another file. Only one ask is answered with a part-way result left like that.
* **It finishes.** ``analyze_gcode``'s own limits were seconds because it held up the hub. Here they are minutes, and exist only
  so that a check that would otherwise be killed at ``TIMEOUT_S`` can hand over what it found and say how far it got.

This is ADVICE on a card. It starts nothing, uploads nothing and gates nothing.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
import threading
import time
import weakref
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import hostos, measured
from . import plan

log = logging.getLogger("printerpilot.plan_check")

TIMEOUT_S = 900.0
STAGE_S = 420.0                    # reading the file, then looking for overhangs: together under TIMEOUT_S
KEEP_MAX = 64
COULD_NOT_RUN = ("The check for thin walls, overhangs and long bridges could not run, so nobody has looked for them in this "
                 "file.")
DID_NOT_FINISH = "The check for thin walls, overhangs and long bridges only got part way, so there may be more than is listed here"


def _note(kind: str, message: str) -> dict[str, Any]:
    return plan.RiskFlag(kind, "", 0, 0.0, {}, message).to_dict()


def could_not_run(why: str) -> dict[str, Any]:
    """The answer when there is no answer. ``flag_count`` is null, never 0: nothing was counted."""
    return {"flags": [_note("check_failed", COULD_NOT_RUN)], "flag_count": None, "complete": False, "layers": None,
            "objects": [], "error": why}


def _part_way(not_checked: list[str]) -> str:
    more = f"; and {len(not_checked) - 3} more" if len(not_checked) > 3 else ""
    return f"{DID_NOT_FINISH}: {'; '.join(not_checked[:3])}{more}."


def _child_cmd() -> list[str]:
    return [sys.executable, "-m", "printerpilot_hub.slicer.plan_check"]


def _contents(path: str | Path) -> str | None:
    """What the file holds, as a digest (blocking, but it lets the hub's other threads run), or None if it cannot be read."""
    try:
        with open(path, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()
    except OSError:
        return None


@dataclass
class _Running:
    task: "asyncio.Task[dict[str, Any]]"
    waiting: int = 0                     # how many are waiting for it now


class PlanChecks:
    """One for the whole hub (``shared``). ``ran`` counts the processes started (seen by tests)."""

    def __init__(self, timeout_s: float = TIMEOUT_S) -> None:
        self.timeout_s = timeout_s
        self.ran = 0
        self._one = asyncio.Lock()
        self._kept: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        self._running: dict[str, _Running] = {}

    async def check(self, path: str | Path, wait_s: float | None = None) -> dict[str, Any] | None:
        """``plan.analyze_gcode``'s answer for this file, or ``could_not_run``. None only when ``wait_s`` ran out: the check then
        goes on without the caller. Raises only when cancelled, which ends the check if nobody else is waiting for it."""
        until = None if wait_s is None else time.monotonic() + wait_s
        stamp = measured.file_key(path)
        key = await asyncio.to_thread(_contents, path)
        if stamp is None or key is None:
            return could_not_run("the finished file could not be read")
        if key in self._kept:
            self._kept.move_to_end(key)
            return self._kept[key]
        job = self._running.get(key)
        if job is None or (job.task.done() and job.task.result().get("error")):      # one that could not run is tried again
            for k in [k for k, other in self._running.items() if not other.waiting]:
                self._running.pop(k).task.cancel()                       # nobody is waiting for that one: it gives way
            job = self._running[key] = _Running(asyncio.create_task(self._run(path, stamp, key), name="shape-check"))
        job.waiting += 1
        gave_up = False
        try:
            return await asyncio.wait_for(asyncio.shield(job.task),
                                          None if until is None else max(0.0, until - time.monotonic()))
        except asyncio.TimeoutError:
            gave_up = True
            return None
        finally:
            job.waiting -= 1
            if not job.waiting and not job.task.done() and not gave_up:
                self._forget(key, job)
                job.task.cancel()
                await asyncio.gather(job.task, return_exceptions=True)
            elif job.task.done():
                self._forget(key, job)

    def _forget(self, key: str, job: _Running) -> None:
        if self._running.get(key) is job:
            del self._running[key]

    async def _run(self, path: str | Path, stamp: tuple[str, int, int], key: str) -> dict[str, Any]:
        async with self._one:
            started = time.monotonic()
            try:
                out = await self._in_child(Path(path))
            except Exception as e:                       # noqa: BLE001 - said on the card, never worked out in the hub instead
                log.warning("the plan card's check of %s could not run: %s", path, e)
                return could_not_run(str(e) or type(e).__name__)
            if measured.file_key(path) != stamp:
                return could_not_run("the file changed while it was being checked")
            log.info("checked %s for the plan card in %.1f s, outside the hub", Path(path).name, time.monotonic() - started)
            if not out["complete"]:
                out["flags"].append(_note("check_incomplete", _part_way(out["not_checked"])))
                return out
            self._kept[key] = out
            while len(self._kept) > KEEP_MAX:
                self._kept.popitem(last=False)
            return out

    # ---- the process itself
    async def _in_child(self, path: Path) -> dict[str, Any]:
        self.ran += 1
        pipe = asyncio.subprocess.PIPE
        proc = await hostos.spawn(*_child_cmd(), background=True, stdin=pipe, stdout=pipe, stderr=pipe,
                                  env=measured._child_env())
        try:
            try:
                # The pipe is then left OPEN on purpose (so not communicate()): its closing tells the child the hub has gone.
                proc.stdin.write(json.dumps(str(path)).encode() + b"\n")
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass                                     # it ended at once; its exit code below says so
            try:
                stdout, stderr, code = await asyncio.wait_for(
                    asyncio.gather(proc.stdout.read(), proc.stderr.read(), proc.wait()), self.timeout_s)
            except asyncio.TimeoutError:
                raise RuntimeError(f"it was stopped after {int(self.timeout_s)} s") from None
        finally:
            if proc.returncode is None:
                hostos.kill_process_tree(proc.pid, hostos.SIGKILL, proc)
                await proc.wait()
            proc.stdin.close()
            hostos.release(proc)
        if code != 0:
            raise RuntimeError(f"it ended with exit code {code}: {stderr.decode('utf-8', 'replace')[-400:]}".rstrip(": "))
        out = json.loads(stdout)
        if not (isinstance(out, dict) and isinstance(out.get("flags"), list) and isinstance(out.get("flag_count"), int)
                and isinstance(out.get("complete"), bool) and isinstance(out.get("not_checked"), list)):
            raise RuntimeError("its answer could not be read")
        if not out.get("objects"):
            raise RuntimeError("no printed object could be made out in the file, so nothing was looked at")
        return out


_SHARED: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, PlanChecks]" = weakref.WeakKeyDictionary()


def shared() -> PlanChecks:
    """The hub's one ``PlanChecks``: the plan card and the check before a send share its queue and its answers."""
    return _SHARED.setdefault(asyncio.get_running_loop(), PlanChecks())


def _end_with_the_hub() -> None:
    """Wait for the hub's end of the pipe to close, which only happens before the answer if the hub has gone."""
    try:
        while os.read(0, 1024):
            pass
    except OSError:
        pass
    os._exit(3)


def _child_main() -> int:                 # only ever returns when the hub went before it asked
    hostos.lower_own_priority(15)
    asked = b""
    while not asked.endswith(b"\n"):
        got = os.read(0, 65536)
        if not got:
            return 3
        asked += got
    threading.Thread(target=_end_with_the_hub, daemon=True).start()
    out = plan.analyze_gcode(Path(json.loads(asked)), plan.RiskConfig(budget_s=STAGE_S))
    sys.stdout.write(json.dumps(out, separators=(",", ":")))
    sys.stdout.flush()
    os._exit(0)                      # not a tidy exit: a thread is still waiting on the pipe


if __name__ == "__main__":
    sys.exit(_child_main())
