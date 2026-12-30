"""Run the mesh program (``mesh_child.py``) under the SAME containment as a generated design, and say plainly what happened.

This is not a second sandbox. It borrows ``sandbox.py``'s operating-system profile (no network, writes only inside one fresh
work directory, no reading of the user's home), its scrubbed environment, its own-process-group start and its watch that
kills the whole group on a time or memory overrun. What differs is the program: a fixed one that ships with the hub, fed
files the hub COPIED into the work directory (the sandbox cannot read the customer's folders, which is the point).

Nothing a customer or a model wrote is ever executed here. The input is DATA, the realistic failure is a huge or damaged
mesh, and a model-written script still goes through ``sandbox.run_script`` and its import allowlist, unchanged: this module
adds no way to import ``trimesh`` or ``manifold3d`` from a generated design.

If the sandbox is unavailable this REFUSES, exactly as ``run_script`` does; it never falls back to an uncontained run.
"""
from __future__ import annotations

import asyncio
import json
import logging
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
from . import sandbox as sb

_log = logging.getLogger(__name__)


_runnable = _interp.runnable

CHILD_SRC = Path(__file__).with_name("mesh_child.py")

# Set from measurement (docs/MESH-OPERATIONS.md): a 1,000,000-triangle model cut in 5 s of wall time and peaked at
# 2.8 GB; a 17.8-million-triangle plate of instanced copies took 295 s and 3.6 GB. So 120 s is about 20x the slowest model
# the child will accept, and 4 GB leaves a ~1M-triangle model about 40% headroom. They cap accidents, so they are generous.
DEFAULT_WALL_S = 120.0
DEFAULT_CPU_S = 120
DEFAULT_MEM_MB = 4096
DEFAULT_FILE_MB = 256
MAX_INPUT_BYTES = 150 * 1024 * 1024           # the largest model file the hub will even copy into the sandbox


@dataclass
class MeshJobResult:
    ok: bool
    kind: str = ""              # "" when ok; else the child's kind, or unavailable | timeout | memory | crash | too_big_file
    reason: str = ""            # one plain sentence for the customer
    fix: str = ""               # what they could try
    info: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    out_path: str = ""          # the finished STL, inside ``work_dir``
    seconds: float = 0.0
    peak_mb: float = 0.0
    work_dir: str = ""          # the caller owns it on success; ``cleanup()`` removes it

    def cleanup(self) -> None:
        if self.work_dir:
            hostos.rmtree(self.work_dir, ignore_errors=True)


def run_mesh_job(job: dict[str, Any], inputs: dict[str, Path], *, work_root: str | os.PathLike[str] | None = None,
                 wall_s: float = DEFAULT_WALL_S, cpu_s: int = DEFAULT_CPU_S, mem_mb: int = DEFAULT_MEM_MB,
                 file_mb: int = DEFAULT_FILE_MB, python: str | None = None, child: Path | None = None,
                 support: dict[str, Path] | None = None, needs_kernel: bool = True) -> MeshJobResult:
    """``child`` (default ``mesh_child.py``) is the fixed program that ships with the hub and runs the job; ``support`` maps a
    path inside the work directory to a hub-shipped file copied there beside it (the pure-Python model verbs, which the child
    imports); ``needs_kernel=False`` says the child needs only the standard library, so the CAD environment is not required and
    the hub's own interpreter is used when none is given. Both are for programs that ship with the hub, never for customer files.

    ``inputs`` maps a role ("base", "tool") to a model file; each is copied into the work directory and the job names the
    copy as ``<role>_file``. Always returns a ``MeshJobResult``; nothing the child does escapes as an exception, and the
    work directory is removed on every failure."""
    ok, why = sb.available()
    if not ok:
        if sb._windows():
            return MeshJobResult(False, "unavailable", why.replace("Designs the AI writes", "Mesh work")
                                 .replace("they are not run at all", "nothing was run"), "")
        return MeshJobResult(False, "unavailable", "Mesh work needs the macOS sandbox, which is not available on this "
                             "machine, so nothing was run.", "")
    for role, p in inputs.items():
        try:
            if Path(p).stat().st_size > MAX_INPUT_BYTES:
                return MeshJobResult(False, "too_big_file", f"The {role} model's file is larger than "
                                     f"{MAX_INPUT_BYTES // (1024 * 1024)} MB, which is more than I can work on.",
                                     "Use a lower-detail copy of the model.")
        except OSError:
            return MeshJobResult(False, "unreadable", "I could not open that model's file.",
                                 "It may have been moved or deleted. Add it to your Library again.")
    if python is None and needs_kernel:
        from . import kernel_pack
        gone = kernel_pack.unavailable()                 # none installed: say why in plain words
        if gone is not None:
            return MeshJobResult(False, "unavailable", gone.reason, gone.fix)
    python = python or (sb._interpreter() if needs_kernel else sys.executable)
    if not _runnable(python):
        # PRINTERPILOT_CAD_PYTHON (or the conventional cad-venv) names something that is not there: trying again cannot help, so say so.
        _log.warning("mesh work: the interpreter %r does not exist or cannot be run; check PRINTERPILOT_CAD_PYTHON", python)
        return MeshJobResult(False, "unavailable", "Cutting into or adding to a model you already have is not set up on this "
                             "Mac yet, because the tools it needs cannot be found.", "")
    try:
        if work_root is not None:
            Path(work_root).mkdir(parents=True, exist_ok=True)
        work = os.path.realpath(tempfile.mkdtemp(prefix="mesh-", dir=str(work_root) if work_root else None))
    except OSError as e:
        return MeshJobResult(False, "crash", "The mesh tools could not make a place to work.", "Check the hub's disk has room.")
    res = MeshJobResult(False, work_dir=work)
    win = sb._windows()
    try:
        box = None
        if win:
            try:
                box = sb.open_windows_box(python, work)      # BEFORE any file is put in `work`; a failure here means nothing ran
            except sb.winsandbox.SandboxUnavailable as e:
                hostos.rmtree(work, ignore_errors=True)
                return MeshJobResult(False, "unavailable", "The sandbox that contains mesh work could not be set up on this PC, "
                                     "so nothing was run.", "")
        job = dict(job)
        for role, p in inputs.items():
            name = f"{role}{Path(p).suffix.lower() or '.stl'}"
            shutil.copyfile(p, os.path.join(work, name))
            job[f"{role}_file"] = name
        if "file" in (job.get("tool") or {}):
            job["tool"] = {**job["tool"], "file": job["tool_file"]}
        child_src = Path(child) if child is not None else CHILD_SRC
        for rel, src in (support or {}).items():
            dst = os.path.join(work, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
        shutil.copyfile(child_src, os.path.join(work, child_src.name))
        Path(work, "job.json").write_text(json.dumps(job), encoding="utf-8")
        inner = [os.path.join(work, child_src.name), os.path.join(work, "job.json"), work,
                 str(int(cpu_s)), str(int(mem_mb)), str(int(file_mb))]
        if not win:
            argv = sb.sandboxed_argv(python, work, inner)
            env = {"PATH": "/usr/bin:/bin", "HOME": work, "TMPDIR": work, "XDG_CACHE_HOME": work,
                   "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1", "LANG": "en_US.UTF-8"}
        t0 = time.monotonic()
        verdict = ""
        cpu_used = 0.0
        with open(os.path.join(work, "out.log"), "wb") as log:
            try:
                if win:
                    proc = sb.start_windows_child(box, python, inner, log, cpu_s=int(cpu_s), mem_mb=int(mem_mb))
                else:
                    proc = hostos.popen(argv, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            except sb.winsandbox.SandboxUnavailable:         # the process was never created, so nothing ran
                log.close()
                hostos.rmtree(work, ignore_errors=True)
                return MeshJobResult(False, "unavailable", "The sandbox that contains mesh work could not be set up on this "
                                     "PC, so nothing was run.", "")
            try:
                while proc.poll() is None:
                    time.sleep(sb.WATCH_EVERY_S)
                    res.peak_mb = max(res.peak_mb, sb._peak_mb(proc))
                    if time.monotonic() - t0 > wall_s:
                        verdict = "timeout"
                    elif res.peak_mb > mem_mb:
                        verdict = "memory"
                    if verdict:
                        sb._kill_group(proc)
                        break
                cpu_used = getattr(proc, "cpu_seconds", lambda: 0.0)()     # Windows: read while the job is still open
            finally:
                if proc.poll() is None:                      # the host was interrupted: the child must not outlive it
                    sb._kill_group(proc)
                hostos.release(proc)
            res.seconds = round(time.monotonic() - t0, 2)
            code = proc.returncode
        log_tail = sb._tail(Path(work, "out.log"))
        rj = Path(work, "result.json")
        try:
            doc = json.loads(rj.read_text(encoding="utf-8")) if rj.is_file() else None
        except ValueError:
            doc = None
        if verdict == "timeout":
            res.kind, res.reason, res.fix = ("timeout", f"This model was still being worked on after {wall_s:g} seconds, "
                                             "so I stopped it.", "Use a lower-detail copy of the model.")
        elif verdict == "memory":
            res.kind, res.reason, res.fix = ("memory", "This model needs more memory than I allow for one job, so I "
                                             "stopped it.", "Use a lower-detail copy of the model.")
        elif doc is None:
            res.kind = "crash"
            if code == -24 or (win and cpu_used >= cpu_s * 0.98):
                res.kind, res.reason = "timeout", f"This model used more than {cpu_s} seconds of processor time, so it was stopped."
                res.fix = "Use a lower-detail copy of the model."
            elif log_tail.lstrip().startswith("sandbox-exec:"):
                res.kind, res.reason = "unavailable", "The sandbox that contains mesh work could not start, so nothing was run."
            else:
                res.reason = "The mesh tools stopped without an answer, and nothing was saved."
                res.fix = "Try again; if it keeps happening, the model may be damaged."
        elif doc.get("ok") and doc.get("info_only") is True:          # a read: the answer is the info, there is no file to hand back
            res.ok, res.info, res.notes = True, doc.get("info", {}), list(doc.get("notes", []))
            return res
        elif doc.get("ok") and Path(work, doc.get("file", "out.stl")).is_file():
            res.ok, res.info, res.notes = True, doc.get("info", {}), list(doc.get("notes", []))
            res.out_path = os.path.join(work, doc.get("file", "out.stl"))
            return res
        else:
            res.kind, res.reason, res.fix = doc.get("kind", "crash"), doc.get("reason", "The work failed."), doc.get("fix", "")
        res.cleanup()
        res.work_dir = ""
        return res
    except Exception as e:                                  # setup or read-back failed; the child's own faults never reach here
        hostos.rmtree(work, ignore_errors=True)
        return MeshJobResult(False, "crash", "The mesh tools failed before they could report a result.", "Try again.")
    except BaseException:
        hostos.rmtree(work, ignore_errors=True)
        raise


async def run_mesh_job_async(job: dict[str, Any], inputs: dict[str, Path], **kw: Any) -> MeshJobResult:
    """Off the event loop: a job takes seconds and the hub's printers must keep answering meanwhile."""
    return await asyncio.to_thread(lambda: run_mesh_job(job, inputs, **kw))
