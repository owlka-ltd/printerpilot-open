"""THE OPEN MODEL PAGE, KEPT ON THE HUB (redesign).

"The open model page: which model, which step, every setting you changed, colour choices, copies -- on the hub, per
model, so the Mac can pick up where the phone left off." Both apps PUT the page's state here as they change it and GET
it when the page opens. The hub stores it and nothing else: it never slices, never starts anything, and never reads the
state to make a decision. A confirmation ("this printer, these colours") is stored as the app sent it; each app clears
it itself when the printer or its reported colours change (the white-newts rule), so a stale one cannot reach a slice.

One JSON file per model key under the hub's data dir. A page untouched for `KEEP_S` (7 days, the design's "a finished
slice you have not printed is kept until you change a setting or 7 days pass") is forgotten on the next read.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from . import paths

KEEP_S = 7 * 86_400.0
MAX_BYTES = 64 * 1024          # a page's state is choices, not files; anything bigger is a client bug
STEPS = ("model", "settings", "preview")


class ModelPageError(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


class ModelPages:
    def __init__(self, root: Path | None = None, clock=time.time):
        self._root = root
        self._clock = clock
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return self._root or (paths.data_dir() / "model_pages")

    def _file(self, key: str) -> Path:
        if not key or len(key) > 512:
            raise ModelPageError("That model could not be named.", "Open the model again.")
        return self.root / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")

    def get(self, key: str) -> dict[str, Any] | None:
        f = self._file(key)
        with self._lock:
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            if self._clock() - float(doc.get("updated_ts") or 0) > KEEP_S:
                try:
                    f.unlink()
                except OSError:
                    pass
                return None
            return doc

    def put(self, key: str, state: Any) -> dict[str, Any]:
        if not isinstance(state, dict):
            raise ModelPageError("The page's state must be an object.", "Update the app.")
        step = state.get("step")
        if step is not None and step not in STEPS:
            raise ModelPageError(f"Unknown step {step!r}.", "Use model, settings or preview.")
        raw = json.dumps(state, separators=(",", ":"))
        if len(raw.encode()) > MAX_BYTES:
            raise ModelPageError("The page's state is too large to keep.", "Close the model page and open it again.")
        now = self._clock()
        doc = {"key": key, "state": state, "updated_ts": now,
               "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))}
        f = self._file(key)
        with self._lock:
            f.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=".mp-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as h:
                    json.dump(doc, h)
                os.replace(tmp, f)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        return doc

    def delete(self, key: str) -> bool:
        f = self._file(key)
        with self._lock:
            try:
                f.unlink()
                return True
            except FileNotFoundError:
                return False
