"""The kernel lives in its own process.

WHY. (1) The kernel is a few hundred MB and a few seconds to import; the plan (1.5) says a persistent worker, never a
per-call process. (2) It is C++ underneath and a bad boolean can crash the process outright; that must cost one
design request, not the printer monitor, the cameras and the recorder that share the hub's process. (3) It holds the
interpreter lock for the length of a build, which would freeze every printer's live status.

THE PROTOCOL is one JSON object per line on stdin, one per line on a private pipe back, so anything the kernel
prints (it prints warnings straight to the C-level stdout) can never be mistaken for an answer: file descriptor 1 is
pointed at stderr before the kernel is imported and the real stdout is kept for replies only.

  {"id": n, "cmd": "ping"}                                   -> {"id": n, "ok": true, "stamp": {...}}
  {"id": n, "cmd": "build", "part": {...}, "assets_dir": p, "min_wall": 1.2, "out": {"step": path, ...},
   "heads"?: [Printer.materials row, ...]}           # a logo's loaded reels; ignored by every other part
                                                              -> {"id": n, "ok": true, "metrics": {...}, "files": {...}, "log": [...]}
                                                              or {"id": n, "ok": false, "error": {"reason": "...", "step": "..." }}

Paths in a request are chosen by the hub under its own data directory, never taken from a customer.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from .. import hostos
from . import interpreter as _interp
from . import schema

_log = logging.getLogger(__name__)
DEFAULT_TIMEOUT_S = 180.0


class KernelUnavailable(Exception):
    """The design engine is not installed, is the wrong version, or will not start. ``reason`` is a plain sentence."""

    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


# ------------------------------------------------------------------------------------------------ in-process work
def _asset_reader(assets_dir: str | None):
    """sha256 -> bytes of an original stored with the design. A missing or damaged file is a KeyError, which the
    builder reports as "not stored with this design": a damaged original is never built from."""
    def read(sha: str) -> bytes:
        if not assets_dir or not schema.SHA_RE.match(sha):
            raise KeyError(sha)
        try:
            data = (Path(assets_dir) / sha).read_bytes()
        except OSError:
            raise KeyError(sha) from None
        if hashlib.sha256(data).hexdigest() != sha:
            raise KeyError(sha)
        return data
    return read


def handle(req: dict[str, Any]) -> dict[str, Any]:
    """Run one request. Imports the kernel lazily so ``import worker`` itself is cheap. Never raises for an expected
    failure; returns ``{"ok": False, "error": {...}}``."""
    try:
        from . import builder
    except ImportError as e:
        return {"ok": False, "unavailable": True,
                "error": {"reason": "The design engine is not installed on this hub.",
                          "fix": f"Install it with: pip install build123d=={schema.KERNEL_PIN}", "detail": str(e)[:200]}}
    if builder.bd.__version__ != schema.KERNEL_PIN and not os.environ.get("PRINTERPILOT_CAD_ALLOW_UNPINNED"):
        # The kernel's API changes in nearly every release, and a part that built under one can differ under the next.
        # The version is pinned and a different one is refused, not tried.
        return {"ok": False, "unavailable": True,
                "error": {"reason": f"The design engine on this hub is version {builder.bd.__version__}; this release "
                                    f"was tested with {schema.KERNEL_PIN} and will not guess at another.",
                          "fix": f"Install the tested one with: pip install build123d=={schema.KERNEL_PIN}"}}
    cmd = req.get("cmd")
    try:
        if cmd == "ping":
            return {"ok": True, "stamp": builder.kernel_stamp()}
        if cmd == "build":
            part = schema.parse(req["part"])
            built = builder.build(part, _asset_reader(req.get("assets_dir")), heads=req.get("heads"))
            metrics = builder.measure(built.shape, float(req.get("min_wall", 1.2)))
            files = builder.write_formats(built.shape, req.get("out") or {})
            return {"ok": True, "metrics": metrics, "files": files, "log": built.log, "stamp": builder.kernel_stamp()}
        if cmd == "generated":
            # A part a model WROTE as a script, already run in the sandbox, which left a STEP. It is measured exactly like
            # any other solid, so the printability checks see no difference between a catalogue shape and a generated one.
            shape = builder.bd.import_step(req["step"])
            metrics = builder.measure(shape, float(req.get("min_wall", 1.2)))
            files = builder.write_formats(shape, req.get("out") or {})
            return {"ok": True, "metrics": metrics, "files": files, "log": [], "stamp": builder.kernel_stamp()}
        if cmd == "preview":
            part = schema.parse(req["part"])
            built = builder.build(part, _asset_reader(req.get("assets_dir")))
            info = builder.write_preview(built.shape, Path(req["out"]), float(req.get("fineness", 0.003)), 300_000)
            return {"ok": True, "preview": info}
        if cmd == "thumbnails":
            # Every item is built on its own: one shape that fails must cost its own picture and nothing else.
            results: dict[str, Any] = {}
            for item in req["items"]:
                try:
                    part = schema.parse(item["part"])
                    built = builder.build(part, None)
                    results[item["id"]] = {"ok": True, **builder.write_preview(built.shape, Path(item["out"]), 0.006, 160_000)}
                except (schema.PartError, builder.BuildError) as e:
                    results[item["id"]] = {"ok": False, "reason": e.reason}
                except Exception as e:
                    results[item["id"]] = {"ok": False, "reason": f"{type(e).__name__}: {e}"[:200]}
            return {"ok": True, "results": results}
        return {"ok": False, "error": {"reason": f"Unknown worker command {cmd!r}."}}
    except schema.PartError as e:
        return {"ok": False, "error": {"reason": e.reason, "problems": e.problems}}
    except ImportError as e:
        # A design that starts from a model needs the mesh tools (manifold3d, numpy) beside the kernel. They are part of the CAD
        # environment the installer places; a hub running the kernel from somewhere without them says so, as "not set up".
        return {"ok": False, "unavailable": True,
                "error": {"reason": "Working on a model you already have is not set up on this Mac yet, because the tools it "
                                    "needs are not installed.", "fix": "", "detail": str(e)[:200]}}
    except builder.BuildError as e:
        return {"ok": False, "error": {"reason": e.reason, "step": e.step}}
    except Exception as e:     # a bug here must be visible, and must not look like a design problem
        return {"ok": False, "internal": True,
                "error": {"reason": "The design engine hit an unexpected problem building this part.",
                          "detail": f"{type(e).__name__}: {e}"[:300]}}


# ------------------------------------------------------------------------------------------------ the process
def serve() -> None:
    reply = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
    os.dup2(2, 1)                                  # anything the kernel prints now goes to stderr
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            out = handle(req)
            out["id"] = req.get("id")
        except Exception as e:                    # a line we cannot even read
            out = {"id": None, "ok": False, "error": {"reason": f"Unreadable request: {e}"}}
        reply.write(json.dumps(out, separators=(",", ":")) + "\n")


# ------------------------------------------------------------------------------------------------ clients
class InlineKernel:
    """Runs requests in a thread of this process. For tests, where a real worker would cost seconds per test. The
    real worker is covered separately by a test that starts one."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run(self, req: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(req)
        return await asyncio.to_thread(handle, req)

    async def close(self) -> None:
        return None


class ProcessKernel:
    """One persistent worker, restarted if it dies. One request at a time: the kernel is not built for sharing."""

    def __init__(self, python: str | None = None, timeout_s: float = DEFAULT_TIMEOUT_S):
        self._python = python                       # None = look again at every start, so a kernel installed after the hub started is found
        self.timeout_s = timeout_s
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._seq = 0
        self.starts = 0

    @property
    def python(self) -> str:
        return self._python or _interp.interpreter()

    async def _start(self) -> asyncio.subprocess.Process:
        if self._proc is not None and self._proc.returncode is None:
            return self._proc
        if self._python is None:
            from . import kernel_pack
            gone = kernel_pack.unavailable()            # no kernel anywhere: say why in plain words
            if gone is not None:
                raise KernelUnavailable(gone.reason, gone.fix)
        env = dict(os.environ)
        here = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = here + os.pathsep + env.get("PYTHONPATH", "")
        try:
            self._proc = await hostos.spawn(
                self.python, "-m", "printerpilot_hub.cad.worker", group=False, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env, limit=64 * 1024 * 1024)
        except OSError as e:
            _log.warning("the design engine could not be started: %s: %s", self.python, e)
            raise KernelUnavailable("The design engine could not be started.", "Nothing is wrong with your model. Try again in a moment.") from None
        self.starts += 1
        return self._proc

    async def _kill(self) -> None:
        p, self._proc = self._proc, None
        if p is not None and p.returncode is None:
            hostos.kill_child(p)
            await p.wait()
        if p is not None:
            hostos.release(p)

    async def run(self, req: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            self._seq += 1
            req = {**req, "id": self._seq}
            proc = await self._start()
            try:
                proc.stdin.write((json.dumps(req) + "\n").encode())
                await proc.stdin.drain()
                line = await asyncio.wait_for(proc.stdout.readline(), self.timeout_s)
            except asyncio.TimeoutError:
                await self._kill()
                return {"ok": False, "error": {"reason": f"Building this took longer than {self.timeout_s:g} seconds, "
                                               "so I stopped it. Try a simpler part."}}
            except (BrokenPipeError, ConnectionResetError):
                line = b""
            if not line:
                await self._kill()
                return {"ok": False, "internal": True,
                        "error": {"reason": "The design engine stopped unexpectedly while building this. "
                                  "Nothing was saved; try again."}}
            try:
                out = json.loads(line)
            except ValueError:
                await self._kill()
                return {"ok": False, "internal": True,
                        "error": {"reason": "The design engine sent an answer I could not read. Nothing was saved."}}
            if out.get("id") != self._seq:
                await self._kill()
                return {"ok": False, "internal": True,
                        "error": {"reason": "The design engine's answer did not match the question. Nothing was saved."}}
            return out

    def kill(self) -> None:
        """Stop the worker NOW without waiting for the request lock (which an in-flight build can hold for minutes).
        For shutdown, where waiting is worse than losing the build."""
        p, self._proc = self._proc, None
        if p is not None and p.returncode is None:
            hostos.kill_child(p)
        if p is not None:
            hostos.release(p)

    async def close(self) -> None:
        async with self._lock:
            await self._kill()


if __name__ == "__main__":
    serve()
