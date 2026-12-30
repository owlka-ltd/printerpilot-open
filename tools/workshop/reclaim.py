#!/usr/bin/env python3
"""Find and kill workshop leftovers by the out dir they were started for (PP_WORKSHOP_OUT in their environment).

    reclaim.py --kill-out DIR      kill every process (and descendants) whose PP_WORKSHOP_OUT is DIR
Also imported by madeup_workshop.py to reclaim a port held by an earlier workshop's hub.
Needs psutil (the hub's interpreter has it). Never touches the caller or its ancestors.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time


def owned_by(proc, out: str) -> bool:
    try:
        return os.path.realpath(proc.environ().get("PP_WORKSHOP_OUT", "\0")) == os.path.realpath(out)
    except Exception:  # noqa: BLE001  (gone, or not ours to read: not ours to kill)
        return False


def listeners(port: int) -> list[int]:
    r = subprocess.run(["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True)
    return [int(x) for x in r.stdout.split()]


def kill_tree(pid: int) -> None:
    import psutil
    try:
        root = psutil.Process(pid)
        procs = [root, *root.children(recursive=True)]
    except psutil.NoSuchProcess:
        return
    for p in procs:
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
    _gone, alive = psutil.wait_procs(procs, timeout=5)
    for p in alive:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass


def kill_out(out: str) -> list[int]:
    import psutil
    me = {os.getpid(), *(p.pid for p in psutil.Process().parents())}
    victims = [p.pid for p in psutil.process_iter() if p.pid not in me and owned_by(p, out)]
    for pid in victims:
        kill_tree(pid)
    return victims


def orphaned_hub(proc) -> bool:
    """`proc` belongs to a workshop hub whose workshop is DEAD: the topmost process of its tree that still carries a
    PP_WORKSHOP_OUT is `tools/workshop/hub_runner.py` and has been re-parented to launchd (ppid 1). Only a workshop starts a
    hub_runner, and it never lets go of one while it lives, so this is a leftover whatever out dir it was started for.

    Seen: every `tools/run_mac_sweep.sh` run SIGKILLed its workshop one second after SIGTERM, while the workshop was still
    stopping its hub (which it gives ~10 s). The hub, in its own session, survived on the port, and the next run (a NEW out
    dir, so not "its own") failed "the workshop did not come up". A live hub of another run is never touched: its parent is
    that run's workshop, not launchd."""
    try:
        top = proc
        while True:
            parent = top.parent()
            if parent is None or parent.pid <= 1 or "PP_WORKSHOP_OUT" not in parent.environ():
                break
            top = parent
        return (top.ppid() == 1 and "PP_WORKSHOP_OUT" in top.environ()
                and any(os.path.basename(a) == "hub_runner.py" for a in top.cmdline()))
    except Exception:  # noqa: BLE001  (gone, or not ours to read: not ours to kill)
        return False


def reclaim_port(port: int, out: str) -> None:
    """Free `port` if an earlier workshop for the same out dir holds it, or an ORPHANED workshop hub of any out dir does
    (`orphaned_hub`); refuse, naming the process, if anything else does."""
    import psutil
    for pid in listeners(port):
        p = psutil.Process(pid)
        if not owned_by(p, out) and orphaned_hub(p):
            print(f"reclaim: port {port} was held by an orphaned workshop hub (pid {pid}, started for "
                  f"{p.environ().get('PP_WORKSHOP_OUT')}); stopping it", file=sys.stderr, flush=True)
        if owned_by(p, out) or orphaned_hub(p):
            kill_tree(pid)
            for _ in range(50):
                if not listeners(port):
                    break
                time.sleep(0.1)
        else:
            raise SystemExit(f"port {port} is held by pid {pid} ({' '.join(p.cmdline())[:200]}), which is not a workshop for "
                             f"{out}; stop it or set PP_PORT_OFFSET to another value")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--kill-out":
        kill_out(sys.argv[2])
    else:
        raise SystemExit(__doc__)
