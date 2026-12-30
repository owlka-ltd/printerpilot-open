"""The program that runs a GENERATED build123d script. It is COPIED into the work directory and run from there by
``sandbox.py``, inside the operating system's sandbox, so it deliberately imports nothing from this package: the hub's own
modules are neither needed nor reachable.

  python -I sandbox_child.py <script> <work dir> <cpu seconds> <memory MB, unused here> <max file MB>

It writes ``<work dir>/result.json`` and, on success, ``part.step`` and ``part.stl`` beside it. Its exit code carries no
meaning: the host reads result.json, and treats a missing one as a crash.

THREAT MODEL, stated so nobody reviews it against another one: this stops ACCIDENTS in a generated script (a loop that
never ends, a write to the wrong place, an import of something that was never meant to be there, a result that is not a
solid). The operating-system sandbox, not this file, is what makes "cannot write elsewhere, cannot use the network" true;
the restricted builtins and the import guard here exist so a mistake produces a clear sentence instead of a permission
error from deep inside the kernel.
"""
from __future__ import annotations

import builtins
import json
import os
import signal
import sys
import traceback

try:
    import resource
except ImportError:       # Windows has no `resource`: the Job Object around this process applies the memory,
    resource = None         # process-count and CPU limits (cad/winsandbox.py)

ALLOWED_IMPORTS = frozenset({"build123d", "math", "itertools", "functools", "typing", "collections", "dataclasses",
                             "enum", "copy"})
REMOVED_BUILTINS = ("open", "exec", "eval", "compile", "input", "breakpoint", "__import__", "globals", "locals", "vars",
                    "memoryview", "exit", "quit", "help")
USER_MODULE = "__generated__"
SCRIPT_NAME = "part.py"


FILE_LIMIT_HIT = False


def _note_file_limit(signum, frame) -> None:
    global FILE_LIMIT_HIT
    FILE_LIMIT_HIT = True


def _limit(cpu_s: int, file_mb: int) -> None:
    if resource is None:
        return
    """The limits the kernel really applies on macOS: processor time (SIGXCPU/SIGKILL) and file size (SIGXFSZ, noted above).
    RLIMIT_AS is DELIBERATELY NOT SET: ``setrlimit`` accepts it on macOS and ``getrlimit`` still reads unlimited, so it
    does nothing. The only memory guard is the host's resident-size watch in ``sandbox.py``."""
    for which, value in ((resource.RLIMIT_CPU, cpu_s), (resource.RLIMIT_FSIZE, file_mb * 1024 * 1024),
                         (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(which, (value, value))
        if resource.getrlimit(which)[0] != value:
            raise RuntimeError(f"the operating system did not apply the {which} limit")   # a limit that is not there is an error


def _write(work: str, doc: dict) -> None:
    tmp = os.path.join(work, "result.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    os.replace(tmp, os.path.join(work, "result.json"))


def _fail(work: str, kind: str, reason: str, **extra) -> None:
    _write(work, {"ok": False, "kind": kind, "reason": reason, **extra})


def _guarded_import(real_import):
    def guard(name, globals=None, locals=None, fromlist=(), level=0):
        # Only the generated script is held to the list; build123d's own imports (numpy, OCP, ...) are not.
        if globals is not None and globals.get("__name__") == USER_MODULE:
            top = name.split(".")[0]
            if level != 0 or top not in ALLOWED_IMPORTS:
                raise ImportError(f"importing {name!r} is not allowed here (allowed: {', '.join(sorted(ALLOWED_IMPORTS))})")
        return real_import(name, globals, locals, fromlist, level)
    return guard


def _user_builtins(real_import) -> dict:
    safe = {k: v for k, v in vars(builtins).items() if k not in REMOVED_BUILTINS}
    safe["__import__"] = _guarded_import(real_import)
    return safe


def _line_of(exc: BaseException) -> int | None:
    line = None
    for fr in traceback.extract_tb(exc.__traceback__):
        if fr.filename == SCRIPT_NAME:
            line = fr.lineno
    return line


def _normalise(result):
    from build123d import Compound, Shape
    if hasattr(result, "part") and not isinstance(result, Shape):      # a BuildPart context
        result = result.part
    if isinstance(result, (list, tuple)):
        items = [getattr(r, "part", r) for r in result]
        if not items or not all(isinstance(i, Shape) for i in items):
            return None
        return Compound(children=items)
    return result if isinstance(result, Shape) else None


def main(argv: list[str]) -> int:
    script, work = argv[1], argv[2]
    cpu_s, mem_mb, file_mb = int(argv[3]), int(argv[4]), int(argv[5])
    # The kernel's own file-size signal would end the process silently. Noting it instead lets the failed write be reported
    # as what it was; the write itself still fails, which is the limit doing its job.
    if hasattr(signal, "SIGXFSZ"):
        signal.signal(signal.SIGXFSZ, _note_file_limit)
    try:
        _limit(cpu_s, file_mb)
    except (RuntimeError, ValueError, OSError) as e:
        _fail(work, "unavailable", f"The limits that contain a generated script could not be applied, so it was not run: {e}")
        return 0
    os.chdir(work)
    try:
        with open(script, encoding="utf-8") as f:
            source = f.read()
        code = compile(source, SCRIPT_NAME, "exec")
    except SyntaxError as e:
        _fail(work, "script_error", f"The script is not valid Python: {e.msg}.", line=e.lineno)
        return 0
    real_import = builtins.__import__
    ns = {"__name__": USER_MODULE, "__builtins__": _user_builtins(real_import)}
    try:
        import build123d                                        # noqa: F401  (the kernel loads before the script runs)
    except ImportError as e:
        _fail(work, "unavailable", "The design engine is not installed on this hub.", detail=str(e)[:200])
        return 0
    try:
        exec(code, ns)
    except MemoryError:
        _fail(work, "memory", "The script ran out of memory.", line=None)
        return 0
    except ImportError as e:
        _fail(work, "script_error", f"The script tried to use something that is not allowed: {e}", line=_line_of(e))
        return 0
    except BaseException as e:                                  # noqa: BLE001  every failure of the script is reported
        _fail(work, "script_error", f"The script stopped with an error: {type(e).__name__}: {e}"[:400],
              line=_line_of(e), detail="".join(traceback.format_exception_only(type(e), e))[:600])
        return 0
    if "result" not in ns:
        _fail(work, "no_result", "The script ran but did not leave its finished part in a variable called result.")
        return 0
    try:
        from build123d import export_step, export_stl
        shape = _normalise(ns["result"])
        if shape is None:
            _fail(work, "bad_result", "The script's result is not a solid shape (or a list of them).")
            return 0
        # Sit it on the bed: centred on the origin, lowest point at Z=0. The printability checks measure what touches the bed,
        # and a generated script has no reason to know where "the bed" is.
        from build123d import Pos
        _b = shape.bounding_box()
        shift = [-(_b.min.X + _b.max.X) / 2, -(_b.min.Y + _b.max.Y) / 2, -_b.min.Z]
        shape = Pos(*shift) * shape
        solids = shape.solids()
        volume = float(shape.volume)
        if not solids or not volume > 0:
            _fail(work, "bad_result", "The script's result has no solid volume: it is empty, flat or open.")
            return 0
        if not shape.is_valid:
            _fail(work, "bad_result", "The script's result is not a valid solid (the kernel found it self-intersecting or open).")
            return 0
        step, stl = os.path.join(work, "part.step"), os.path.join(work, "part.stl")
        ok1, ok2 = export_step(shape, step), export_stl(shape, stl)
        if not (ok1 and ok2 and os.path.getsize(step) > 0 and os.path.getsize(stl) > 0):
            if FILE_LIMIT_HIT:
                _fail(work, "output_too_big", f"The finished part is too detailed to write out: its file would be bigger "
                                              f"than {file_mb} MB. Use fewer or simpler features.")
                return 0
            _fail(work, "bad_result", "The result could not be written out as a printable file.")
            return 0
        bb = shape.bounding_box()
        _write(work, {"ok": True, "info": {"size_mm": [round(bb.size.X, 3), round(bb.size.Y, 3), round(bb.size.Z, 3)],
                                           "volume_mm3": round(volume, 2), "solids": len(solids),
                                           "shift_mm": [round(v, 4) for v in shift]},
                      "files": {"step": step, "stl": stl}})
    except MemoryError:
        _fail(work, "memory", "The script ran out of memory.")
    except BaseException as e:                                  # noqa: BLE001
        # The kernel swallows the write failure and reports a generic one; the signal handler above knows the real cause.
        if FILE_LIMIT_HIT:
            _fail(work, "output_too_big", f"The finished part is too detailed to write out: its file would be bigger "
                                          f"than {file_mb} MB. Use fewer or simpler features.")
            return 0
        _fail(work, "bad_result", f"The result could not be measured or written: {type(e).__name__}: {e}"[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
