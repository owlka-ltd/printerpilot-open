"""Run a script a MODEL WROTE, contained, and say plainly what happened.

This is the executor for generated designs ("a gear train", "an articulated dragon"): the model writes build123d code, this
runs it, and what comes out is a STEP and an STL that the existing builder/checks then measure. Nothing here judges the
design; it only runs the script and reports.

THE THREAT MODEL IS ACCIDENTS. A generated script that loops for ever, allocates without end, writes to the wrong place or
imports something it should not is the realistic failure. This is not built to stop a script that is deliberately hostile
(that is the model vendor's problem, not ours), and it does not claim to be. Within that model the containment is real,
not conventional:

  LAYER 1, the operating system (macOS ``sandbox-exec``), which is what makes these true whatever the script does:
      * no network at all;
      * writes only inside ONE fresh temporary directory (``/dev/null`` aside);
      * no reading of the user's home or other volumes, so no keys, tokens or other designs;
      * the only programs it may start are the interpreter itself.
  LAYER 2, limits and a watch from outside: a wall-clock limit, a CPU limit and a cap on file size (both applied by the
      kernel and checked after setting, not assumed), and a memory watch that kills the whole process group when its resident
      size passes the cap. A script that outlives any of them is killed, not asked.
      MEMORY HAS ONE GUARD ON macOS, THE WATCH. ``RLIMIT_AS`` is accepted by ``setrlimit`` there and does nothing, so it is
      not used. The watch polls every ``WATCH_EVERY_S``, so a single allocation larger than the headroom can pass the cap
      inside one poll before it is seen; that is a known limit of this design, not a bug to be found.
  LAYER 3, courtesy for the model: a static check (imports from a short allowlist, no ``open``/``exec``/``eval``, no dunder
      tricks) and restricted builtins, so a mistake comes back as one clear sentence with a line number the model can fix
      instead of an opaque permission error. Layer 3 is a LINT; do not rely on it for safety.

If layer 1 is not available (not macOS or Windows, ``sandbox-exec`` is gone, or on Windows the AppContainer could not be set up
for this run) this REFUSES to run anything. It does not fall back to an uncontained run: a guard that quietly stops guarding is
the failure this exists to avoid.

ON WINDOWS (slice W7) layer 1 is an AppContainer with no capabilities plus a Job Object, in ``winsandbox.py``. Same promises (no
network, writes only in the one work folder, no reading of the user's files), a different mechanism. Layer 2 differs in two ways
that are NOT hidden: memory is capped by the Job Object (committed memory, so the watch and the cap read a slightly larger number
than the Mac's resident size) and the file-size cap, which Windows has no per-process limit for, is a watch on the work folder's
size. The CPU cap is the job's per-process user-time limit.

The child is a separate program (``sandbox_child.py``) copied into the work directory and started with ``python -I``, with a
scrubbed environment (no inherited credentials, HOME pointing at the work directory), in its own process group.
"""
from __future__ import annotations

import ast
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import hostos
from . import interpreter as _interp
from . import winsandbox

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
CHILD_SRC = Path(__file__).with_name("sandbox_child.py")

ALLOWED_IMPORTS = frozenset({"build123d", "math", "itertools", "functools", "typing", "collections", "dataclasses",
                             "enum", "copy"})
FORBIDDEN_NAMES = frozenset({"open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "globals", "locals",
                             "vars", "memoryview", "exit", "quit", "help"})
MAX_SCRIPT_BYTES = 100_000

# THE CAPS ARE SET FROM MEASUREMENT, not guessed (Mac mini M-series, build123d 0.13, real model output through
# ``scripts/measure_generation.py``; raw rows in the commit message of the change that set them). Scripts the model really
# wrote: a 3-gear train, a 3-stage compound gear reducer, a hinged snap-fit box and a 13-piece articulated dragon ran 2.4
# to 7.1 s and peaked at 640 to 900 MB resident, including the attempts that then failed a check. A deliberately heavy
# plate of 400 drilled holes took 7.7 s and 2.4 GB; one of 1,600 holes passed 3 GB. So:
#   wall 60 s and CPU 60 s are about 8x the slowest real script and about 8x the 400-hole plate;
#   memory 3 GB is 3x the heaviest real design and leaves the 400-hole plate room, while stopping the 1,600-hole one;
#   the file cap 256 MB is far above the largest file seen (a 10 MB STL for the 400-hole plate).
# They are caps on ACCIDENTS, so generous against what works. If real use ever needs more, change them with a measurement.
DEFAULT_WALL_S = 60.0
DEFAULT_CPU_S = 60
DEFAULT_MEM_MB = 3072
DEFAULT_FILE_MB = 256
WATCH_EVERY_S = 0.1
LOG_TAIL_BYTES = 4000

PROFILE = """(version 1)
(deny default)
(import "bsd.sb")
(allow process-exec* (subpath (param "PREFIX")) (subpath (param "BASE")))
(allow file-read*)
(deny file-read* (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp") (subpath "/private/var"))
(allow file-read* (subpath (param "PREFIX")) (subpath (param "BASE")) (subpath (param "WORK"))
       (subpath "/private/var/db") (subpath "/private/var/select") (literal "/private/var/run/resolv.conf"))
(allow file-write* (subpath (param "WORK")) (literal "/dev/null") (literal "/dev/dtracehelper"))
"""


@dataclass
class SandboxResult:
    ok: bool
    kind: str = ""              # "" when ok; else rejected | unavailable | timeout | memory | crash | script_error |
                                # no_result | bad_result | output_too_big
    reason: str = ""            # one plain sentence, written to be handed straight back to the model or the customer
    line: int | None = None     # the line of the generated script it concerns, when there is one
    detail: str = ""
    info: dict[str, Any] = field(default_factory=dict)      # size_mm, volume_mm3, solids
    files: dict[str, str] = field(default_factory=dict)     # step, stl: paths inside ``work_dir``
    log: str = ""               # the tail of whatever the script printed
    seconds: float = 0.0
    peak_mb: float = 0.0
    work_dir: str = ""          # the caller owns it from here; ``cleanup()`` removes it

    def cleanup(self) -> None:
        if self.work_dir:
            hostos.rmtree(self.work_dir, ignore_errors=True)


def _windows() -> bool:
    """Is the OS layer the Windows one? Behind a function so a test on a Mac can ask what the Windows branch would do (with a
    FAKE Windows API in ``winsandbox``; nothing real runs)."""
    return sys.platform == "win32"


def available() -> tuple[bool, str]:
    if _windows():
        return winsandbox.available()
    if sys.platform != "darwin" or not os.access(SANDBOX_EXEC, os.X_OK):
        return False, ("Designs the AI writes need the macOS sandbox, which is not available on this machine, so they "
                       "are not run at all.")
    return True, ""


# ------------------------------------------------------------------------------------------------ layer 3: the lint
def lint(source: str) -> tuple[str, int | None] | None:
    """-> (plain sentence, line) for the first thing wrong, or None. A lint for mistakes, not a security boundary."""
    if len(source.encode("utf-8", "replace")) > MAX_SCRIPT_BYTES:
        return f"The script is longer than {MAX_SCRIPT_BYTES // 1000} KB; write a shorter one.", None
    try:
        tree = ast.parse(source, filename="part.py")
    except SyntaxError as e:
        return f"The script is not valid Python: {e.msg}.", e.lineno
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    return _not_allowed_import(a.name), node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in ALLOWED_IMPORTS:
                return _not_allowed_import(node.module or "."), node.lineno
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            return f"The script uses {node.id!r}, which is not available to generated designs.", node.lineno
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__") and node.attr.endswith("__"):
            return f"The script reaches into {node.attr!r}, which is not available to generated designs.", node.lineno
    return None


def _not_allowed_import(name: str) -> str:
    return f"The script imports {name!r}. Only {', '.join(sorted(ALLOWED_IMPORTS))} may be imported."


# ------------------------------------------------------------------------------------------------ layer 1 and 2
def _interpreter() -> str:
    return _interp.interpreter()


def _prefixes(python: str) -> tuple[str, str]:
    out = subprocess.run([python, "-I", "-c", "import sys;print(sys.prefix);print(sys.base_prefix)"],
                         capture_output=True, text=True, timeout=30, check=True).stdout.splitlines()   # a path may hold a space
    return os.path.realpath(out[0]), os.path.realpath(out[1])


def sandboxed_argv(python: str, work: str, inner: list[str]) -> list[str]:
    """The command line that runs ``python inner...`` under the profile. Exposed so a test can drive ANY program through
    exactly the same containment and prove what the operating system itself refuses, whatever the lint says."""
    prefix, base = _prefixes(python)
    return [SANDBOX_EXEC, "-D", f"PREFIX={prefix}", "-D", f"BASE={base}", "-D", f"WORK={os.path.realpath(work)}",
            "-p", PROFILE, python, "-I", "-B", *inner]   # -B: `-I` ignores PYTHONDONTWRITEBYTECODE, so say it here


def _windows_env(work: str) -> dict[str, str]:
    """The scrubbed environment of a Windows child: nothing inherited, every "home" the work folder."""
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return {"SystemRoot": root, "windir": root, "PATH": f"{root}\\System32;{root}", "TEMP": work, "TMP": work,
            "USERPROFILE": work, "HOME": work, "APPDATA": work, "LOCALAPPDATA": work, "XDG_CACHE_HOME": work,
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1"}


def open_windows_box(python: str, work: str) -> winsandbox.Box:
    """The AppContainer for one run, opened to the interpreter's own folders and to ``work`` alone. Raises
    ``winsandbox.SandboxUnavailable`` (and nothing has run) if any part of it cannot be set up. Call before putting files in ``work``."""
    prefix, base = _prefixes(python)
    return winsandbox.open_box(work, [prefix, base])


def start_windows_child(box: winsandbox.Box, python: str, inner: list[str], log: Any, *, cpu_s: int, mem_mb: int) -> Any:
    """The Windows twin of ``hostos.popen(sandboxed_argv(...))``: ``python -I -B inner...`` in the box, in its Job Object. Exposed
    so a test can drive ANY program through exactly the same containment and prove what the OS itself refuses."""
    return box.start(python, inner, _windows_env(box.work), log, mem_mb=mem_mb, cpu_s=cpu_s)


def _peak_mb(proc: Any) -> float:
    peak = getattr(proc, "peak_mb", None)
    return float(peak()) if peak is not None else _rss_mb(proc.pid)


def _dir_mb(path: str) -> float:
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    return total / (1024.0 * 1024.0)


def _rss_mb(pid: int) -> float:
    try:
        out = subprocess.run(["/bin/ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
        return int(out.strip() or 0) / 1024.0
    except Exception:
        return 0.0


def _kill_group(proc: subprocess.Popen) -> None:
    hostos.kill_process_tree(proc.pid, hostos.SIGKILL, proc)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _tail(path: Path) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - LOG_TAIL_BYTES))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def run_script(source: str, *, work_root: str | os.PathLike[str] | None = None, wall_s: float = DEFAULT_WALL_S,
               cpu_s: int = DEFAULT_CPU_S, mem_mb: int = DEFAULT_MEM_MB, file_mb: int = DEFAULT_FILE_MB,
               python: str | None = None) -> SandboxResult:
    """Run one generated script. Always returns a ``SandboxResult``: nothing the script does, and no failure to set up or read
    back (a work directory that cannot be made, an interpreter that is not there, a damaged result file), escapes as an
    exception.

    On success the STEP and STL are inside ``result.work_dir``, which the caller must ``cleanup()`` once it has read
    them. On failure the directory is already removed."""
    ok, why = available()
    if not ok:
        return SandboxResult(False, "unavailable", why)
    bad = lint(source)
    if bad:
        return SandboxResult(False, "rejected", bad[0], line=bad[1])
    if python is None:
        from . import kernel_pack
        gone = kernel_pack.unavailable()                 # none installed: say why in plain words
        if gone is not None:
            return SandboxResult(False, "unavailable", gone.reason)
    python = python or _interpreter()
    try:
        if work_root is not None:
            Path(work_root).mkdir(parents=True, exist_ok=True)
        work = os.path.realpath(tempfile.mkdtemp(prefix="gen-", dir=str(work_root) if work_root else None))
    except OSError as e:
        return SandboxResult(False, "crash", "The design sandbox could not make a place to work.",
                             detail=f"{type(e).__name__}: {e}"[:300])
    res = SandboxResult(False, work_dir=work)
    win = _windows()
    try:
        box = None
        if win:
            try:
                box = open_windows_box(python, work)        # BEFORE any file is put in `work`; a failure here means nothing ran
            except winsandbox.SandboxUnavailable as e:
                hostos.rmtree(work, ignore_errors=True)
                return SandboxResult(False, "unavailable", e.reason, detail=e.detail)
        shutil.copyfile(CHILD_SRC, os.path.join(work, "sandbox_child.py"))
        Path(work, "part.py").write_text(source, encoding="utf-8")
        inner = [os.path.join(work, "sandbox_child.py"), os.path.join(work, "part.py"), work,
                 str(int(cpu_s)), str(int(mem_mb)), str(int(file_mb))]
        if not win:
            argv = sandboxed_argv(python, work, inner)
            env = {"PATH": "/usr/bin:/bin", "HOME": work, "TMPDIR": work, "XDG_CACHE_HOME": work,
                   "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "LANG": "en_US.UTF-8"}
        t0 = time.monotonic()
        verdict = ""
        cpu_used = 0.0
        with open(os.path.join(work, "out.log"), "wb") as log:
            try:
                if win:
                    proc = start_windows_child(box, python, inner, log, cpu_s=int(cpu_s), mem_mb=int(mem_mb))
                else:
                    proc = hostos.popen(argv, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            except winsandbox.SandboxUnavailable as e:          # the process was never created, so nothing ran
                log.close()
                hostos.rmtree(work, ignore_errors=True)
                return SandboxResult(False, "unavailable", e.reason, detail=e.detail)
            try:
                last_size_check = t0
                while proc.poll() is None:
                    time.sleep(WATCH_EVERY_S)
                    elapsed = time.monotonic() - t0
                    res.peak_mb = max(res.peak_mb, _peak_mb(proc))
                    if elapsed > wall_s:
                        verdict = "timeout"
                    elif res.peak_mb > mem_mb:
                        verdict = "memory"
                    elif win and time.monotonic() - last_size_check >= 1.0:       # Windows has no per-process file-size limit
                        last_size_check = time.monotonic()
                        if _dir_mb(work) > file_mb * 2:        # the Mac caps each file at file_mb; a design writes two (STEP and STL)
                            verdict = "output"
                    if verdict:
                        _kill_group(proc)
                        break
                cpu_used = getattr(proc, "cpu_seconds", lambda: 0.0)()     # Windows: read while the job is still open
            finally:
                if proc.poll() is None:              # the host was interrupted: the child must not outlive it
                    _kill_group(proc)
                hostos.release(proc)
            res.seconds = round(time.monotonic() - t0, 2)
            code = proc.returncode
        res.log = _tail(Path(work, "out.log"))
        rj = Path(work, "result.json")
        doc = json.loads(rj.read_text(encoding="utf-8")) if rj.is_file() else None
        if verdict == "timeout":
            res.kind, res.reason = "timeout", (f"The script was still running after {wall_s:g} seconds, so it was "
                                               "stopped. It probably loops without end, or builds something far too complex.")
        elif verdict == "memory":
            res.kind, res.reason = "memory", (f"The script grew past {mem_mb} MB of memory, so it was stopped. "
                                              "Build something simpler or with fewer parts.")
        elif verdict == "output":
            res.kind, res.reason = "output_too_big", (f"The script wrote more than {file_mb} MB of files, so it was stopped. "
                                                      "Use fewer or simpler features.")
        elif doc is None:
            res.kind = "crash"
            if code == -24 or (win and cpu_used >= cpu_s * 0.98):      # SIGXCPU on a Mac; on Windows the job ended it at its time limit
                res.kind, res.reason = "timeout", f"The script used more than {cpu_s} seconds of processor time, so it was stopped."
            elif res.log.lstrip().startswith("sandbox-exec:"):
                res.kind, res.reason = "unavailable", ("The sandbox that contains generated designs could not start on this "
                                                       "machine, so nothing was run.")
                res.detail = res.log.strip()[:300]
            else:
                res.reason = ("The script stopped the design engine without an answer"
                              + (f" (signal {-code})." if code is not None and code < 0 else "."))
        elif doc.get("ok"):
            res.ok, res.info = True, doc["info"]
            res.files = doc["files"]
            return res
        else:
            res.kind, res.reason, res.line, res.detail = (doc.get("kind", "script_error"), doc.get("reason", ""),
                                                          doc.get("line"), doc.get("detail", ""))
        res.cleanup()
        res.work_dir = ""
        return res
    except Exception as e:                                       # setup or read-back failed; the script's own faults never reach here
        hostos.rmtree(work, ignore_errors=True)
        return SandboxResult(False, "crash", "The design sandbox failed before it could report a result.",
                             detail=f"{type(e).__name__}: {e}"[:300])
    except BaseException:
        hostos.rmtree(work, ignore_errors=True)
        raise


async def run_script_async(source: str, **kw: Any) -> SandboxResult:
    """The same, off the event loop: a build takes seconds and the hub's printers must keep answering meanwhile."""
    return await asyncio.to_thread(lambda: run_script(source, **kw))
