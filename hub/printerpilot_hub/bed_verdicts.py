"""What the bed floor and the prime tower check made of a file on a printer, kept so that it is read once and not at every
start.

One entry per (printer, path), good only while the file there is still the same one: the same size, and the same date where
the printer gives one. A verdict also belongs to the rules that reached it (``RULES``). Kept in the hub's data folder;
losing it costs a read, never a check.

THE TOWER (``slicer/tower_shape.py``) IS TOLD, NOT BANNED: a file already on a printer whose prime tower is too
tall for how thin it is is refused ONCE, in words, before anything starts; starting it again within ``TOLD_S`` prints it. A file
the hub sent itself was told about before it was sent (``preflight.check_tower``), so nothing is kept for it.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any

from . import paths

log = logging.getLogger("printerpilot_hub.bed_verdicts")
RULES = 3                     # raise when the answer for the same bytes can change (3: the prime tower is measured too)
TOLD_S = 900.0
KEEP = 500
_lock = threading.Lock()
_told: dict[tuple[str, str], float] = {}


def _file():
    return paths.data_dir() / "bed_verdicts.json"


def _load() -> dict[str, Any]:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def get(printer: str, path: str, size: Any, modified: Any) -> tuple[bool, tuple[str, str] | None]:
    """``(known, why)``: ``why`` is the refusal, None when the file passed."""
    e = _load().get(f"{printer}\n{path}")
    if not e or e.get("rules") != RULES or size is None or e.get("size") != size:
        return False, None
    if e.get("modified") is not None and modified is not None and e["modified"] != modified:
        return False, None
    why = e.get("why")
    return True, (tuple(why) if why else None)


def tower(printer: str, path: str) -> str | None:
    """What is wrong with the prime tower in the file ``get`` has just answered for, or None."""
    return (_load().get(f"{printer}\n{path}") or {}).get("tower")


def tell_once(printer: str, path: str, what: str | None) -> tuple[str, str] | None:
    """The refusal for a too-thin tower, the first time; None when there is nothing to say or it was just said."""
    if what is None or time.monotonic() - _told.get((printer, path), -TOLD_S) < TOLD_S:
        return None
    _told[(printer, path)] = time.monotonic()
    return (f"{what}.", "Prepare it again from the model in PrinterPilot, which makes the tower sturdy enough. To print it "
                        "anyway, start it again within 15 minutes.")


def put(printer: str, path: str, size: Any, modified: Any, why: tuple[str, str] | None, tower: str | None = None) -> None:
    if size is None:
        return
    with _lock:
        d = _load()
        d.pop(f"{printer}\n{path}", None)
        d[f"{printer}\n{path}"] = {"rules": RULES, "size": size, "modified": modified, "why": list(why) if why else None,
                                 "tower": tower}
        while len(d) > KEEP:
            d.pop(next(iter(d)))
        try:
            _file().parent.mkdir(parents=True, exist_ok=True)
            tmp = _file().with_suffix(".tmp")
            tmp.write_text(json.dumps(d), encoding="utf-8")
            os.replace(tmp, _file())
        except OSError as e:
            log.warning("could not keep a bed verdict: %s", type(e).__name__)
