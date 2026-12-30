"""A small file the event loop asks for over and over, read again only when it has changed.

Every open, read and close gives up the interpreter, and with a busy thread beside it (the slicer's presets, fitting
copies on a plate) the event loop waits its turn to get it back, about 5 ms per busy thread each time. Reading the state
file twice for every printer on every request added up to seconds (measured). Asking when it last changed is one such step
instead of about six.
"""
from __future__ import annotations

import os
from pathlib import Path


class KeptText:
    """`read(path)` is `path.read_text()`, kept while the file is the same one. Raises what reading would raise."""

    def __init__(self) -> None:
        self._kept: tuple[tuple[str, int, int, int], str] | None = None

    def read(self, path: Path) -> str:
        # Looked at BEFORE reading: a file replaced in between is kept under the old mark, so the next call reads it again.
        st = os.stat(path)
        mark = (str(path), st.st_ino, st.st_mtime_ns, st.st_size)
        kept = self._kept
        if kept is not None and kept[0] == mark:
            return kept[1]
        text = Path(path).read_text(encoding="utf-8")
        self._kept = (mark, text)
        return text
