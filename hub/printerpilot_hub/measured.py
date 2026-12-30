"""What a model file measures, kept per FILE VERSION and worked out OUTSIDE the hub's own process.

WHY THIS EXISTS (measured on the live hub, the user's 41 MB "Busy Gecko 3.0" 3MF):

* ``source.read_extents`` took **15.3 s** and ``layout.object_footprints`` **16.3 s**. Both walk every vertex of every
  ``.model`` part in pure Python, and nothing kept the answer.
* ``POST /v1/adapt/inspect`` ("Checking what this was prepared for...") read the extents once, then once more PER
  PRINTER inside ``engine.prepare``: four full reads with three printers, **47-75 s** for one screen.
* ``POST /v1/adapt/fits`` ("Counting how many fit...") kept its footprints in a 16-entry MEMORY cache, which every hub
  restart throws away: **15.8 s** cold on the Gecko, 9.1 s on the 16 MB Borealis after a restart.
* Worst of all, the walk ran on a thread INSIDE the hub, and a long pure-Python parse holds the interpreter lock. While
  one inspect ran, a trivial ``GET /v1/llm/providers`` (normally 14-22 ms) went to p90 0.84 s and max 2.7 s; during a
  fits, a median of 0.64 s. So the camera, the AI helpers, the bed mesh and every picture stalled behind it, which is why
  the user saw everything slow at once.

WHAT THIS DOES:

1. **One answer per file version** (resolved path + size + mtime_ns), in memory and on disk under
   ``data_dir()/measured``, so it survives a restart. An edited file is a new key and is measured again.
2. **A big file is measured in a CHILD PROCESS** (``python -m printerpilot_hub.measured``), so the hub's event loop never
   waits on the parse. A small file (under ``CHILD_MIN_BYTES``) is measured in-process: it costs well under a second
   and a child would cost more than it saves. If the child cannot run, the file is measured in-process as before:
   slower, never wrong.
3. **Measured when the file arrives** (``prewarm_loop``): the customer's folder is looked at every ``PREWARM_EVERY_S``,
   and any model not yet measured is measured, one at a time, at low priority, together with its two 3D preview sizes
   (``preview3mf``'s own disk cache). The first open of a new file is then a lookup.

WHAT IT DOES NOT DO: change any answer. The stored value is the same function's result for the same bytes; a value
that cannot be decoded is treated as missing and measured again.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import hostos

log = logging.getLogger("printerpilot.measured")

VERSION = 1                                   # bump when an encoding or a measuring function's answer changes
MODEL_SUFFIXES = (".3mf", ".stl")
CHILD_MIN_BYTES = 4 * 1024 * 1024             # below this, measuring in-process is quicker than starting a child
CHILD_TIMEOUT_S = 900.0
MEM_MAX = 64
DISK_MAX_BYTES = 50 * 1024 * 1024             # entries are a few KB (hulls of at most a few thousand points)

PREWARM_EVERY_S = 20.0
PREWARM_FIRST_DELAY_S = 20.0
PREWARM_MAX_FILES = 5000
PREWARM_MAX_DEPTH = 6

_MISSING = object()


# ---------------------------------------------------------------------------------------------- the measurements
def _extents_compute(p: Path) -> Any:
    from .adapt import source
    return source.measure_extents(p)


def _extents_encode(v: Any) -> Any:
    if v is None:
        return None
    return {"objects": v.objects, "tallest_mm": v.tallest_mm, "widest_mm": v.widest_mm,
            "footprints": [[list(pt) for pt in hull] for hull in v.footprints]}


def _extents_decode(d: Any) -> Any:
    from .adapt.source import Extents
    if d is None:
        return None
    return Extents(int(d["objects"]), float(d["tallest_mm"]),
                   [[(float(x), float(y)) for x, y in hull] for hull in d["footprints"]], float(d["widest_mm"]))


def _footprints_compute(p: Path) -> Any:
    from .adapt import layout
    return layout.measure_footprints(p)


def _footprints_encode(v: Any) -> Any:
    if v is None:
        return None
    hulls, plates = v
    return {"hulls": [[list(pt) for pt in h] for h in hulls], "plates": plates}


def _footprints_decode(d: Any) -> Any:
    if d is None:
        return None
    return [[(float(x), float(y)) for x, y in h] for h in d["hulls"]], int(d["plates"])


KINDS: dict[str, tuple[Callable[[Path], Any], Callable[[Any], Any], Callable[[Any], Any], tuple[str, ...]]] = {
    "extents": (_extents_compute, _extents_encode, _extents_decode, (".3mf", ".stl")),
    "footprints": (_footprints_compute, _footprints_encode, _footprints_decode, (".3mf",)),
}

# Observable in tests: how many times each kind was actually WORKED OUT (in this process or by a child it started).
measure_counts: dict[str, int] = {k: 0 for k in KINDS}


# ---------------------------------------------------------------------------------------------- keys and storage
def file_key(path: str | Path) -> tuple[str, int, int] | None:
    try:
        p = Path(path)
        st = p.stat()
        return str(p.resolve()), st.st_size, st.st_mtime_ns
    except OSError:
        return None


def _dir() -> Path:
    from .paths import data_dir
    return data_dir() / "measured"


_PKG = Path(__file__).resolve().parent
_fingerprints: dict[tuple[str, ...], str] = {}


def code_fingerprint(*rel: str) -> str:
    """A hash of the SOURCE of the modules that work an answer out, so a hub update that changes how something is
    measured never serves an answer the old code worked out (review: a version constant is a promise to remember,
    and the packing is being changed by other work the same week). Read once per process."""
    if rel not in _fingerprints:
        h = hashlib.sha256()
        for r in rel:
            try:
                h.update((_PKG / r).read_bytes())
            except OSError:
                h.update(r.encode())
        _fingerprints[rel] = h.hexdigest()[:16]
    return _fingerprints[rel]


MEASURING_CODE = ("measured.py", "adapt/source.py", "adapt/layout.py")


def _disk_file(kind: str, key: tuple[str, int, int]) -> Path:
    h = hashlib.sha256(json.dumps([VERSION, code_fingerprint(*MEASURING_CODE), kind, *key]).encode()).hexdigest()[:32]
    return _dir() / f"{kind}-{h}.json"


def _disk_get(kind: str, key: tuple[str, int, int]) -> Any:
    f = _disk_file(kind, key)
    try:
        raw = json.loads(f.read_bytes())
        return KINDS[kind][2](raw["value"])
    except FileNotFoundError:
        return _MISSING
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.warning("measured entry %s unreadable (%s); measuring again", f.name, e)
        return _MISSING


def _disk_put(kind: str, key: tuple[str, int, int], value: Any) -> None:
    d = _dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        dest = _disk_file(kind, key)
        tmp = d / f".{dest.name}.{os.getpid()}.{threading.get_ident()}.part"
        tmp.write_text(json.dumps({"path": key[0], "value": KINDS[kind][1](value)}, separators=(",", ":")))
        hostos.replace(tmp, dest)
        entries = sorted(d.glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True)
        total = 0
        for q in entries:
            total += q.stat().st_size
            if total > DISK_MAX_BYTES and q != dest:
                hostos.unlink(q, missing_ok=True)
    except OSError as e:
        # A full disk costs the next open its seconds again; it must never cost the customer the answer.
        log.warning("could not keep a %s measurement on disk (%s)", kind, e)


def on_disk(kind: str, path: str | Path) -> bool:
    key = file_key(path)
    return key is not None and _disk_file(kind, key).exists()


# ---------------------------------------------------------------------------------------------- the one entry point
_mem: "OrderedDict[tuple[str, str, int, int], Any]" = OrderedDict()
_mem_lock = threading.Lock()
_key_locks: dict[tuple[str, str, int, int], threading.Lock] = {}


def _remember(mk: tuple[str, str, int, int], value: Any) -> None:
    with _mem_lock:
        _mem[mk] = value
        _mem.move_to_end(mk)
        while len(_mem) > MEM_MAX:
            _mem.popitem(last=False)


def get(kind: str, path: str | Path) -> Any:
    """The measurement ``kind`` of the file at ``path``, from memory, disk, a child process, or (last) in-process.
    Blocking; call from a thread, as every caller already does. Same answer as calling the measuring function."""
    compute = KINDS[kind][0]
    p = Path(path)
    key = file_key(p)
    if key is None:
        return compute(p)                              # unreadable: let the measuring function say so its own way
    mk = (kind, *key)
    with _mem_lock:
        if mk in _mem:
            _mem.move_to_end(mk)
            return _mem[mk]
        lock = _key_locks.setdefault(mk, threading.Lock())
    with lock:                                         # one measurement per file version at a time; the rest wait
        with _mem_lock:
            if mk in _mem:
                return _mem[mk]
        got = _disk_get(kind, key)
        if got is _MISSING and key[1] >= CHILD_MIN_BYTES and _measure_in_child(p, [kind]):
            got = _disk_get(kind, key)
        if got is _MISSING:
            measure_counts[kind] += 1
            got = compute(p)
            _disk_put(kind, key, got)
        _remember(mk, got)
    with _mem_lock:
        if _key_locks.get(mk) is lock and not lock.locked():
            del _key_locks[mk]
    return got


def _child_cmd(path: Path, kinds: list[str], targets: list[int] | None = None, plate: int | None = None,
               foreground: bool = False, born: bool = False) -> list[str]:
    cmd = [sys.executable, "-m", "printerpilot_hub.measured", str(path), "--kinds", ",".join(kinds)]
    if targets:
        cmd += ["--targets", ",".join(str(t) for t in targets)]
    if plate is not None:
        cmd += ["--plate", str(plate)]
    return cmd + (["--foreground"] if foreground else []) + (["--born"] if born else [])


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def _measure_in_child(path: Path, kinds: list[str]) -> bool:
    """Run the measurement in a separate process so the hub's event loop is never held by the parse. True when the
    child finished; the caller then reads its answer from disk."""
    started = time.monotonic()
    try:
        r = hostos.run(_child_cmd(path, kinds), background=True, env=_child_env(), capture_output=True,
                       timeout=CHILD_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("could not measure %s in a separate process (%s); measuring it here", path.name, e)
        return False
    if r.returncode != 0:
        log.warning("measuring %s in a separate process failed (exit %s): %s", path.name, r.returncode,
                    r.stderr.decode("utf-8", "replace")[-400:])
        return False
    for k in kinds:
        measure_counts[k] += 1
    log.info("measured %s (%s) in %.1f s, outside the hub", path.name, ",".join(kinds), time.monotonic() - started)
    return True


# ---- previews: read and simplified outside the hub ---------------------------------------------------------------
REFUSED_EXIT = 3                              # the child read the file and refuses it: the reason is its last line
_ahead: "dict[str, subprocess.Popen]" = {}    # resolved path -> the head start now building that file's previews
_ahead_lock = threading.Lock()


def _stop_head_start(path: Path) -> None:
    """Someone is waiting for this file: a head start on it (lowest priority, maybe minutes from done on a busy machine)
    is ended, so the file is never held in memory twice and the customer is not queued behind spare CPU."""
    with _ahead_lock:
        proc = _ahead.pop(str(path.resolve()), None)
    if proc is not None and proc.poll() is None:
        hostos.kill_process_tree(proc.pid, hostos.SIGKILL, proc)


def previews_in_child(path: Path, targets: list[int], plate: int | None = None, *, ahead: bool = False) -> bool:
    """Build ``path``'s previews in a child process, which keeps them on disk. ``ahead`` (nobody is waiting) runs it at
    the lowest priority and lets a later request end it. True when the child finished; raises ``PreviewError`` when it
    read the file and refused it."""
    from .preview3mf import PreviewError
    started = time.monotonic()
    cmd = _child_cmd(path, [], targets, plate, foreground=not ahead, born=ahead)
    if not ahead:
        _stop_head_start(path)
    try:
        proc = hostos.popen(cmd, background=ahead, env=_child_env(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except OSError as e:
        log.warning("could not start a process for the preview of %s (%s)", path.name, e)
        return False
    if ahead:
        with _ahead_lock:
            _ahead[str(path.resolve())] = proc
    try:
        _out, err = proc.communicate(timeout=CHILD_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        hostos.kill_process_tree(proc.pid, hostos.SIGKILL, proc)
        proc.communicate()
        log.warning("the preview of %s was not built in time (%s)", path.name, e)
        return False
    finally:
        hostos.release(proc)
        if ahead:
            with _ahead_lock:
                if _ahead.get(str(path.resolve())) is proc:
                    del _ahead[str(path.resolve())]
    text = (err or b"").decode("utf-8", "replace")
    if proc.returncode == REFUSED_EXIT:
        try:
            said = json.loads(text.strip().splitlines()[-1])
            raise PreviewError(said["reason"], said.get("fix", ""))
        except (ValueError, KeyError, IndexError, TypeError):
            return False
    if proc.returncode != 0:
        log.warning("building the preview of %s in a separate process failed (exit %s): %s", path.name, proc.returncode,
                    text[-400:])
        return False
    if text.strip():
        # It worked, but not the usual way (the fast reader missing, or a rougher simplification): only its own output says so.
        log.warning("building the preview of %s: %s", path.name, text.strip()[-400:])
    log.info("previews of %s built in %.1f s, outside the hub", path.name, time.monotonic() - started)
    return True


# ---------------------------------------------------------------------------------------------- measured on arrival
def wanted_kinds(p: Path) -> list[str]:
    return [k for k, spec in KINDS.items() if p.suffix.lower() in spec[3]]


def preview_targets() -> tuple[int, ...]:
    """What is prepared ahead: the detail the viewer SHOWS first, then the small ones (thumbnails, older apps)."""
    from . import preview3mf
    return (preview3mf.FULL_DETAIL_TRIANGLES, preview3mf.PREVIEW_TARGET_TRIANGLES, preview3mf.RELAY_TARGET_TRIANGLES)


def _previews_missing(p: Path) -> bool:
    from . import preview3mf
    return not all(preview3mf.has_preview(p, t) for t in preview_targets()) and preview3mf.worth_preparing(p)


def needs_measuring(p: Path, measure: bool = True) -> tuple[list[str], bool]:
    """(kinds not yet on disk, whether a preview is missing). A small file is quick to read when asked, so previews are
    only prepared for big ones."""
    kinds = [k for k in wanted_kinds(p) if not on_disk(k, p)] if measure else []
    try:
        big = p.stat().st_size >= CHILD_MIN_BYTES
    except OSError:
        return [], False
    return kinds, big and _previews_missing(p)


def unmeasured(root: Path, attempted: set[tuple[str, int, int]],
               extra: list[Path] | None = None) -> list[tuple[Path, list[str], bool]]:
    """Models under ``root`` with something not yet measured, newest first, then the ``extra`` ones kept elsewhere (Library
    files, kept print files, freshly adapted models), which only want their previews. Blocking; bounded walk."""
    out = []
    under = models_under(root)
    seen = {file_key(p) for p in under}
    others = []
    for p in extra or []:
        k = file_key(p)
        if k is not None and k not in seen and p.suffix.lower() in MODEL_SUFFIXES:
            seen.add(k)
            others.append((k[2], p))
    others = [p for _m, p in sorted(others, key=lambda t: t[0], reverse=True)]
    for p, measure in [*((p, True) for p in under), *((p, False) for p in others)]:
        k = file_key(p)
        if k is None or k in attempted:
            continue
        kinds, previews = needs_measuring(p, measure)
        if kinds or previews:
            out.append((p, kinds, previews))
    return out


def models_under(root: Path) -> list[Path]:
    """Every 3MF and STL under ``root``, newest first. Blocking; bounded walk; hidden folders and files skipped."""
    found: list[tuple[float, Path]] = []
    seen = 0
    stack = [(root, 0)]
    while stack:
        folder, depth = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            seen += 1
            if seen > PREWARM_MAX_FILES:
                break
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < PREWARM_MAX_DEPTH:
                        stack.append((Path(e.path), depth + 1))
                    continue
                if not e.is_file(follow_symlinks=False) or not e.name.lower().endswith(MODEL_SUFFIXES):
                    continue
                found.append((e.stat().st_mtime, Path(e.path)))
            except OSError:
                continue
    found.sort(key=lambda t: t[0], reverse=True)
    return [p for _m, p in found]


async def prewarm_once(root: Path, attempted: set[tuple[str, int, int]], extra: list[Path] | None = None) -> int:
    """Measure every model under ``root`` that is not yet measured, one at a time, each in a child process at the
    lowest priority, so it takes only CPU nothing else wants. Returns how many were measured.

    NOT SKIPPED WHEN THE MACHINE IS BUSY, deliberately. A load-average gate was tried and measured against a Mac mini:
    its 1-minute load was 146 on 10 cores that morning, so any sensible threshold meant the head start never ran on the one
    machine it was written for. A customer's Mac is busy for reasons that are none of our business; nice 15 and one file at a
    time is how this stays out of the way."""
    done = 0
    for p, kinds, previews in await asyncio.to_thread(unmeasured, root, attempted, extra):
        key = file_key(p)
        if key is not None:
            # Tried once per file version, whatever the outcome: a file that fails, or a model too small to be
            # simplified (so its preview is never kept on disk), must not be re-measured every pass.
            attempted.add(key)
        worked = bool(kinds) and await asyncio.to_thread(_measure_in_child, p, kinds)
        if previews and await asyncio.to_thread(_prepare_ahead, p):
            worked = True
        if worked:
            done += 1
    return done


def _prepare_ahead(p: Path) -> bool:
    from .preview3mf import PreviewError
    try:
        return previews_in_child(p, list(preview_targets()), ahead=True)
    except PreviewError as e:
        log.info("no preview prepared for %s: %s", p.name, e.reason)       # the viewer says why when it is opened
        return False


AFTER_EVERY_S = 15 * 60.0                     # the per-printer pass re-runs at most this often unless a file changed


async def prewarm_loop(root_fn: Callable[[], Any], *, every_s: float = PREWARM_EVERY_S,
                       first_delay_s: float = PREWARM_FIRST_DELAY_S,
                       after: Callable[[list[Path]], Awaitable[None]] | None = None,
                       extra_fn: Callable[[], list[Path]] | None = None) -> None:
    """Runs for the life of the hub; only ever ends by being cancelled. A pass that fails is logged and the next one
    still happens: this is a head start, and must never take anything else down.

    ``after`` (the server's per-printer head start, which asks each printer for its fitted nozzle) is given every model
    under the folder, but only when the set of file versions changed since it last ran or ``AFTER_EVERY_S`` passed, so
    the printers are not asked every few seconds."""
    attempted: set[tuple[str, int, int]] = set()
    last_seen: frozenset = frozenset()
    last_after = 0.0
    await asyncio.sleep(first_delay_s)
    while True:
        try:
            root = Path(root_fn())
            extra = await asyncio.to_thread(extra_fn) if extra_fn is not None else None
            n = await prewarm_once(root, attempted, extra)
            if n:
                log.info("measured %d model(s) ahead of being asked", n)
            if after is not None:
                models = await asyncio.to_thread(models_under, root)
                seen = frozenset(k for k in map(file_key, models) if k is not None)
                if seen != last_seen or time.monotonic() - last_after > AFTER_EVERY_S:
                    await after(models)
                    last_seen, last_after = seen, time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception:                                                 # noqa: BLE001
            log.exception("measuring models ahead of time failed; will try again")
        await asyncio.sleep(every_s)


# ---------------------------------------------------------------------------------------------- the child process
def _child_main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="printerpilot_hub.measured")
    ap.add_argument("path")
    ap.add_argument("--kinds", default="")
    ap.add_argument("--targets", default="")
    ap.add_argument("--plate", type=int, default=None)
    ap.add_argument("--born", action="store_true")                   # prepared ahead: kept only as long as the file's age says
    ap.add_argument("--foreground", action="store_true")             # somebody is waiting for this one
    a = ap.parse_args(argv)
    if not a.foreground:
        hostos.lower_own_priority(15)                                # a head start must never compete with the hub itself
    p = Path(a.path)
    key = file_key(p)
    if key is None:
        print(f"cannot read {p}", file=sys.stderr)
        return 2
    for kind in [k for k in a.kinds.split(",") if k]:
        if kind not in KINDS:
            print(f"unknown kind {kind}", file=sys.stderr)
            return 2
        if _disk_get(kind, key) is _MISSING:
            _disk_put(kind, key, KINDS[kind][0](p))
    if a.targets:
        from . import preview3mf
        try:
            preview3mf.prepare(p, [int(t) for t in a.targets.split(",")], a.plate, born=key[2] / 1e9 if a.born else None)
        except preview3mf.PreviewError as e:
            print(json.dumps({"reason": e.reason, "fix": e.fix}), file=sys.stderr)
            return REFUSED_EXIT
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.exit(_child_main(sys.argv[1:]))
