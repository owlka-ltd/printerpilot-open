"""The few operating-system calls the tab engine makes, as a seam.

The defaults are plain POSIX (a Mac): chmod 0600, signal the process group, `ps` for a process's children, and `subprocess.run`. A product
that runs elsewhere installs its own once at import (PrinterPilot installs ``printerpilot_hub.hostos``, which knows Windows
Job Objects and access lists), so the engine itself stays free of any one product's platform layer.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import Any, Callable

_ops: dict[str, Callable[..., Any]] = {}


def _make_private(path: Any, *, created_private: bool = False) -> bool:
    if not created_private:
        os.chmod(path, 0o600)
    return True


def _kill_tree(pid: int, proc: Any = None) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (OSError, ProcessLookupError, AttributeError):
        pass


def _run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess:
    return subprocess.run(argv, **kw)


def install(*, make_private: Callable[..., Any] | None = None, kill_tree: Callable[..., Any] | None = None,
            run: Callable[..., Any] | None = None) -> None:
    for k, v in (("make_private", make_private), ("kill_tree", kill_tree), ("run", run)):
        if v is not None:
            _ops[k] = v


def make_private(path: Any, *, created_private: bool = False) -> bool:
    return _ops.get("make_private", _make_private)(path, created_private=created_private)


def kill_tree(pid: int, proc: Any = None) -> None:
    _ops.get("kill_tree", _kill_tree)(pid, proc=proc)


def run(argv: list[str], **kw: Any) -> subprocess.CompletedProcess:
    return _ops.get("run", _run)(argv, **kw)


def children(pid: int | None) -> list[tuple[int, str]] | None:
    """The live processes whose PARENT is ``pid``, as (pid, command line). ``None``: cannot tell (``ps`` failed)."""
    if pid is None or sys.platform == "win32":
        return []
    try:
        out = run(["ps", "-A", "-o", "pid=,ppid=,stat=,command="], capture_output=True, timeout=5)
    except Exception:                                # noqa: BLE001
        return None
    if getattr(out, "returncode", 0) not in (0, None):
        return None
    kids: list[tuple[int, str]] = []
    for line in out.stdout.decode(errors="replace").splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit() or parts[2].startswith("Z"):
            continue                                 # a zombie has finished: nothing left to kill
        if int(parts[1]) == pid and int(parts[0]) != pid:
            kids.append((int(parts[0]), parts[3] if len(parts) > 3 else ""))
    return kids


def has_children(pid: int | None, not_work: Callable[[int, str], bool] | None = None) -> bool:
    """Background work a session started (a `run_in_background` shell, a server): closing it would kill that work.
    Cannot tell: assume there is, never kill work.

    Counts the session's CHILD processes, less those ``not_work(pid, command)`` names as its own plumbing (its stdio MCP
    servers, which live as long as it does). NOT its process group: Claude Code starts every Bash command in a group of
    its own, so the group only ever held the MCP servers, and was never empty (measured on a live tab: memory,
    Gmail, Drive, Calendar and link fetch in the group, the tab's own shell in another group)."""
    if pid is None or sys.platform == "win32":
        return False
    kids = children(pid)
    if kids is None:
        return True
    return any(not (not_work and not_work(k, cmd)) for k, cmd in kids)


def processes() -> dict[int, tuple[int, str]] | None:
    """Every live process as ``pid -> (process group, full command line)``. ``None``: cannot tell (``ps`` failed, or
    Windows, which has no process groups to read here). ``-ww``: the command line is never cut to a terminal's width."""
    if sys.platform == "win32":
        return None
    try:
        out = run(["ps", "-A", "-ww", "-o", "pid=,pgid=,stat=,command="], capture_output=True, timeout=5)
    except Exception:                                # noqa: BLE001
        return None
    if getattr(out, "returncode", 0) not in (0, None):
        return None
    table: dict[int, tuple[int, str]] = {}
    for line in out.stdout.decode(errors="replace").splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit() or parts[2].startswith("Z"):
            continue
        table[int(parts[0])] = (int(parts[1]), parts[3] if len(parts) > 3 else "")
    return table


def wait_gone(pid: int, timeout: float = 5.0) -> bool:
    """True once ``pid`` no longer exists (or is a zombie), within ``timeout``."""
    import time
    end = time.monotonic() + timeout
    while True:
        t = processes()
        if t is not None and pid not in t:
            return True
        if t is None:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except OSError:
                pass
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
