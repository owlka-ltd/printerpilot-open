"""One small file-lock API for the two places the hub takes an exclusive lock (``ownership.py``, ``cad/store.py``).

``fcntl.flock`` on Mac and Linux; ``msvcrt.locking`` on Windows. ``msvcrt`` is imported INSIDE the Windows branch,
because the module does not exist anywhere else, and ``fcntl`` is imported only outside it for the same reason in the
other direction. Nothing here imports either at module top.

The lock is advisory on POSIX and a one-byte region lock on Windows. On Windows the byte is taken far past the end of
the file, so the bytes a caller writes into the lock file (``cad/store.py`` writes its pid) are never inside the locked
region and stay readable by anyone. A lock dies with the handle on both systems, so a crashed hub never leaves one
behind.

Callers pass an open file object or a file descriptor.
"""
from __future__ import annotations

import os
import sys
import time

_WINDOWS = sys.platform == "win32"
_BYTE_OFFSET = 0x40000000          # Windows only: where the one locked byte lives (1 GiB, well past any lock file)
_POLL_S = 0.05


def _fd(f) -> int:
    return f if isinstance(f, int) else f.fileno()


if _WINDOWS:
    def _win_lock(fd: int, mode_name: str) -> None:
        import msvcrt                                       # Windows only: the module does not exist elsewhere
        here = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            os.lseek(fd, _BYTE_OFFSET, os.SEEK_SET)
            msvcrt.locking(fd, getattr(msvcrt, mode_name), 1)
        finally:
            os.lseek(fd, here, os.SEEK_SET)

    def try_lock(f) -> bool:
        """Take the exclusive lock if nobody holds it. True if it is now ours. Never waits."""
        try:
            _win_lock(_fd(f), "LK_NBLCK")
            return True
        except OSError:
            return False

    def unlock(f) -> None:
        try:
            _win_lock(_fd(f), "LK_UNLCK")
        except OSError:
            pass                                            # not locked, or the handle is closing: nothing to undo
else:
    import fcntl

    def try_lock(f) -> bool:
        try:
            fcntl.flock(_fd(f), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def unlock(f) -> None:
        fcntl.flock(_fd(f), fcntl.LOCK_UN)


def lock(f) -> None:
    """Take the exclusive lock, waiting as long as it takes (what ``flock(LOCK_EX)`` does)."""
    if not _WINDOWS:
        import fcntl
        fcntl.flock(_fd(f), fcntl.LOCK_EX)
        return
    while not try_lock(f):
        time.sleep(_POLL_S)
