"""Where the conversation lives, and what happens when the hub restarts in the middle of one.

WHY ON DISK. Ledger W's worked example is five steps in which each one corrects the one before: the speed
factor was exhausted, then it was not thermal, then not dwell, then feedrates were fine, then the answer was
junction velocity. A conversation that forgets the last measurement cannot run that -- it would reach for
speed again. So the thread is the product, not a cache.

THERE IS NO PROVIDER-SIDE SESSION TO LEAN ON. `claude -p` is one process per call and the HTTP providers are
stateless too, so the transcript has to be replayed into the prompt every turn. That is a cost, and it is
why the transcript is TRIMMED rather than unbounded: tool results are the bulky part and the oldest ones are
summarised down to their first line, while every OBSERVATION survives in full (`facts.py` refs must stay
resolvable, or a later finding citing `o3` gets demoted for a reason that is the hub's fault, not the
model's).

LIFETIME. A thread lives until the customer deletes it, the hub is more than `KEEP_DAYS` past its last turn,
or it falls out of the newest `KEEP_THREADS`. Pruning is by last activity, so an old conversation someone is
still using is not thrown away for being old.

RESTART MID-CONVERSATION, which is the question that has a wrong answer. The thread survives, because it is
flushed after every completed step -- not at the end of a turn. A running JOB does not survive, because a
job is a subprocess and a loop in memory. So a thread reloaded with a turn still marked running is marked
`interrupted` and carries what it had already measured. The customer is told "I was interrupted after X;
ask again and I will carry on from there", which is true, instead of polling a job id that will never
finish. A spinner that never stops is the failure mode this exists to refuse.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from claude_tab.thread import (FULL_TOOL_RESULTS, INTERRUPTED, KEEP_DAYS, KEEP_THREADS, MAX_MESSAGE,  # noqa: F401
                               MAX_TITLE, MAX_TURNS_REPLAYED, PAGE_BYTES, ROLE_ASSISTANT, ROLE_CUSTOMER, ROLE_TOOL,
                               RUNNING, Turn, new_id)
from claude_tab.thread import Thread as _TabThread
from claude_tab.thread import ThreadStore as _TabThreadStore

from claude_tab import osops

from .. import hostos
from .facts import Observation

# The engine's few OS calls go through PrinterPilot's own platform layer (Windows Job Objects and access lists), exactly as
# they did before the engine was shared. Installed here because every chat module imports this one first.
osops.install(make_private=lambda p, created_private=False: hostos.make_private(p, created_private=created_private),
              kill_tree=lambda pid, proc=None: hostos.kill_process_tree(pid, proc=proc),
              run=lambda argv, **kw: hostos.run(argv, **kw))

# THE THREAD ITSELF NOW LIVES IN THE SHARED TAB ENGINE (``hub/claude_tab/thread.py``), so another app's chat keeps its
# conversations exactly as PrinterPilot's does. What is PrinterPilot's own is only this: a measurement read back from disk
# is a ``facts.Observation`` again (``known_refs``), and the store's default folder is the hub's.


class Thread(_TabThread):
    def known_refs(self) -> dict[str, Observation]:
        out: dict[str, Observation] = {}
        for d in self.observations:
            ref = d.get("ref")
            if isinstance(ref, str):
                out[ref] = Observation(ref, str(d.get("what") or ""), d.get("value"),
                                       str(d.get("how") or ""), float(d.get("at") or 0.0),
                                       d.get("watched_for_s"))
        return out


class ThreadStore(_TabThreadStore):
    """One JSON file per thread, under the hub's data directory. Atomic and private, as llm.json is."""

    thread_cls = Thread

    def __init__(self, directory: Path | None = None, clock: Any = None) -> None:
        if directory is None:
            from .. import paths
            directory = paths.data_dir() / "chat"
        if clock is None:
            import time
            clock = time.time
        super().__init__(directory, clock)
