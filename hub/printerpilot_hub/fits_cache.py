"""The "how many fit" answer, kept per exact question and worked out OUTSIDE the hub's process.

MEASURED on the live hub: ``POST /v1/adapt/fits`` for the user's 41 MB Gecko took 15.8 s cold and still 3.3 s warm, because
the packing (``packing.pack``, pure Python) runs on every request. On a thread inside the hub that work holds the interpreter
lock, so every other request (camera, pictures, AI helpers) stalled behind it: a trivial GET went from ~20 ms to a median of
0.64 s while one fits ran.

So the answer is:

* **kept** in memory and on disk, keyed by EVERYTHING it is worked out from: the file version (resolved path, size,
  mtime_ns), each printer's id, name and usable plate (its ``repr``: polygon, keep-outs, notes), the project settings
  passed in, gap, scale, and the kept prints used as evidence (each with its own file version). Any change to any of
  those is a different question and is worked out afresh. Nothing about the answer itself changes.
* **worked out in a child process** (``python -m printerpilot_hub.fits_cache``), the inputs handed over as a pickle on
  stdin and the answer read back as JSON. If the child cannot run, it is worked out in-process exactly as before.
* **worked out ahead of time** for every printer when a model arrives (``server.start_measure_prewarm``).

A refusal (``copies.CopiesError``: several plates, nothing to copy) is kept too and raised again, identically.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import pickle
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import hostos, measured
from .adapt import copies as copies_mod
from .adapt import fits as fits_mod

log = logging.getLogger("printerpilot.fits_cache")

VERSION = 2                       # bump when fits.answer's output changes shape or meaning
# The source of everything the answer is worked out by: a hub update that changes any of it asks again.
FITS_CODE = ("fits_cache.py", "measured.py", "adapt/fits.py", "adapt/copies.py", "adapt/packing.py", "adapt/tower.py",
             "adapt/layout.py", "adapt/source.py", "adapt/rewrite.py")
MEM_MAX = 64
CHILD_TIMEOUT_S = 600.0
computed = {"n": 0}               # observable in tests: answers actually worked out (not looked up)

_mem: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_lock = threading.Lock()
_key_locks: dict[str, threading.Lock] = {}


def question_key(path: Path, targets: list[fits_mod.Target], cfg: dict[str, Any] | None, gap_mm: float | None,
                 scale: float, kept_list: list[dict[str, Any]]) -> str | None:
    fk = measured.file_key(path)
    if fk is None:
        return None
    kept = [[k.get("printer_id"), k.get("path"), measured.file_key(k["path"]) if k.get("path") else None]
            for k in kept_list]
    try:
        cfg_s = json.dumps(cfg, sort_keys=True, default=repr)
    except (TypeError, ValueError):
        return None
    code = measured.code_fingerprint(*FITS_CODE)
    parts = [VERSION, code, list(fk), [repr(t) for t in targets], cfg_s, gap_mm, scale, kept]
    return hashlib.sha256(json.dumps(parts, default=repr).encode()).hexdigest()[:40]


def _disk_file(key: str) -> Path:
    from .paths import data_dir
    return data_dir() / "measured" / f"fits-{key}.json"


def _disk_get(key: str) -> dict[str, Any] | None:
    try:
        d = json.loads(_disk_file(key).read_bytes())
        return d if isinstance(d, dict) and ("answer" in d or "refusal" in d) else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        log.warning("kept fits answer unreadable (%s); working it out again", e)
        return None


def _disk_put(key: str, entry: dict[str, Any]) -> None:
    f = _disk_file(key)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.parent / f".{f.name}.{os.getpid()}.{threading.get_ident()}.part"
        tmp.write_text(json.dumps(entry, separators=(",", ":")))
        hostos.replace(tmp, f)
    except OSError as e:
        log.warning("could not keep a fits answer on disk (%s)", e)


def _unpack(entry: dict[str, Any]) -> dict[str, Any]:
    if "refusal" in entry:
        r = entry["refusal"]
        raise copies_mod.CopiesError(r.get("reason", ""), r.get("fix", ""), **(r.get("extra") or {}))
    return entry["answer"]


def _work_out(path: Path, targets: list[fits_mod.Target], cfg: dict[str, Any] | None, gap_mm: float | None,
              scale: float, kept_list: list[dict[str, Any]]) -> dict[str, Any]:
    """{answer} or {refusal}, from the real ``fits.answer``. Runs in the child, or here as the fallback."""
    try:
        return {"answer": fits_mod.answer(path, targets, cfg=cfg, gap_mm=gap_mm, scale=scale,
                                          kept=(lambda: kept_list) if kept_list else None)}
    except copies_mod.CopiesError as e:
        return {"refusal": {"reason": e.reason, "fix": e.fix, "extra": e.extra}}


def _in_child(args: tuple) -> dict[str, Any] | None:
    started = time.monotonic()
    try:
        r = hostos.run([sys.executable, "-m", "printerpilot_hub.fits_cache"], input=pickle.dumps(args), background=True,
                       env=measured._child_env(), capture_output=True, timeout=CHILD_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("could not count copies in a separate process (%s); counting here", e)
        return None
    if r.returncode != 0:
        log.warning("counting copies in a separate process failed (exit %s): %s", r.returncode,
                    r.stderr.decode("utf-8", "replace")[-400:])
        return None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        return None
    log.info("counted copies of %s in %.1f s, outside the hub", Path(args[0]).name, time.monotonic() - started)
    return out if isinstance(out, dict) and ("answer" in out or "refusal" in out) else None


def answer(path: Path, targets: list[fits_mod.Target], *, cfg: dict[str, Any] | None = None,
           gap_mm: float | None = None, scale: float = 1.0, kept_list: list[dict[str, Any]] | None = None,
           child: bool = True) -> dict[str, Any]:
    """Same result as ``fits.answer`` (and the same ``CopiesError``), looked up when this exact question was asked
    before. Blocking; call from a thread."""
    kept_list = kept_list or []
    key = question_key(path, targets, cfg, gap_mm, scale, kept_list)
    if key is None:
        computed["n"] += 1
        return _unpack(_work_out(path, targets, cfg, gap_mm, scale, kept_list))
    with _lock:
        if key in _mem:
            _mem.move_to_end(key)
            return _unpack(_mem[key])
        lk = _key_locks.setdefault(key, threading.Lock())
    with lk:
        with _lock:
            entry = _mem.get(key)
        if entry is None:
            entry = _disk_get(key)
        if entry is None:
            computed["n"] += 1
            entry = (_in_child((str(path), targets, cfg, gap_mm, scale, kept_list)) if child else None) \
                or _work_out(path, targets, cfg, gap_mm, scale, kept_list)
            _disk_put(key, entry)
        with _lock:
            _mem[key] = entry
            _mem.move_to_end(key)
            while len(_mem) > MEM_MAX:
                _mem.popitem(last=False)
    with _lock:
        if _key_locks.get(key) is lk and not lk.locked():
            del _key_locks[key]
    return _unpack(entry)


def known(path: Path, targets: list[fits_mod.Target], *, cfg: dict[str, Any] | None = None,
          gap_mm: float | None = None, scale: float = 1.0, kept_list: list[dict[str, Any]] | None = None) -> bool:
    key = question_key(path, targets, cfg, gap_mm, scale, kept_list or [])
    return key is not None and (key in _mem or _disk_file(key).exists())


def _child_main() -> int:
    hostos.lower_own_priority(15)
    path, targets, cfg, gap_mm, scale, kept_list = pickle.loads(sys.stdin.buffer.read())
    sys.stdout.write(json.dumps(_work_out(Path(path), targets, cfg, gap_mm, scale, kept_list),
                                separators=(",", ":")))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.exit(_child_main())
