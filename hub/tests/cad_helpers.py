"""Shared pieces for the CAD tests.

THE KERNEL IS OPTIONAL IN THE TEST INTERPRETER. build123d is strict about its Pillow version, so the
kernel lives in its own environment (``PRINTERPILOT_CAD_PYTHON``) in production, and the tests find it the same way:

  * if ``build123d`` imports here, ``kernel()`` runs requests in a thread of this process (fast);
  * else if ``PRINTERPILOT_CAD_PYTHON`` names an interpreter that has it, ``kernel()`` talks to ONE persistent worker
    process of that interpreter shared by the whole session (the real worker, over the real protocol);
  * else the kernel-dependent tests are skipped, and ``REQUIRE_CAD=1`` turns EVERY such skip into a failure (all CAD
    modules use require_kernel / require_inprocess_kernel; pinned by test_cad_require_flag.py).
"""
from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from printerpilot_hub.cad import checks
from printerpilot_hub.cad.worker import InlineKernel

HERE = Path(__file__).resolve().parent
HUB = HERE.parent
A1_BED = checks.Bed(256.0, 256.0, 256.0, "A1")


def _hidden() -> bool:
    """Test hook: pretend there is no kernel at all (used by the test that proves REQUIRE_CAD=1 cannot skip)."""
    return os.environ.get("PRINTERPILOT_CAD_HIDE_KERNEL") == "1"


def _can_import() -> bool:
    return not _hidden() and importlib.util.find_spec("build123d") is not None


def _kernel_python() -> str | None:
    if _hidden():
        return None
    if _can_import():
        return sys.executable
    p = os.environ.get("PRINTERPILOT_CAD_PYTHON")
    return p if p and Path(p).is_file() else None


class SyncWorkerKernel:
    """One real worker process for the whole test session, driven synchronously from a thread."""

    def __init__(self, python: str):
        env = dict(os.environ, PYTHONPATH=str(HUB))
        self.proc = subprocess.Popen([python, "-m", "printerpilot_hub.cad.worker"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True, bufsize=1)
        self.lock = threading.Lock()
        self.seq = 0
        self.calls: list[dict] = []

    def _call(self, req: dict) -> dict:
        with self.lock:
            self.seq += 1
            self.proc.stdin.write(json.dumps({**req, "id": self.seq}) + "\n")
            self.proc.stdin.flush()
            out = json.loads(self.proc.stdout.readline())
            assert out["id"] == self.seq
            return out

    async def run(self, req: dict) -> dict:
        self.calls.append(req)
        return await asyncio.to_thread(self._call, req)

    async def close(self) -> None:         # the process outlives a test on purpose
        return None


_shared: SyncWorkerKernel | None = None


def have_kernel() -> bool:
    return _kernel_python() is not None


def require_inprocess_kernel(module_level: bool = False) -> None:
    """For tests that import the builder itself. Same flag rules as ``require_kernel``, but the kernel must be
    importable in THIS interpreter: a worker process elsewhere does not let them run, so with REQUIRE_CAD=1 that is a
    failure, not a skip."""
    if _can_import():
        return
    if os.environ.get("REQUIRE_CAD") == "1":
        pytest.fail("REQUIRE_CAD=1 but build123d is not importable in the test interpreter", pytrace=False)
    pytest.skip("build123d is not importable in this interpreter", allow_module_level=module_level)


def require_kernel(module_level: bool = False) -> None:
    """Skip (or, with REQUIRE_CAD=1, fail) when no kernel is available. Call with module_level=True at import time."""
    if not have_kernel():
        if os.environ.get("REQUIRE_CAD") == "1":
            pytest.fail("REQUIRE_CAD=1 but no build123d is available (install it or set PRINTERPILOT_CAD_PYTHON)",
                        pytrace=False)
        pytest.skip("build123d is not installed here and PRINTERPILOT_CAD_PYTHON is not set",
                    allow_module_level=module_level)


def kernel():
    """A fresh kernel client for one test (in-process if it can be, else the shared real worker)."""
    global _shared
    require_kernel()
    if _can_import():
        return InlineKernel()
    if _shared is None:
        _shared = SyncWorkerKernel(_kernel_python())
    return _shared


def png_bytes(size: int = 48, shape: str = "disc") -> bytes:
    """A small PNG with a dark shape on white, made here so no fixture file is needed."""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (size, size), "white")
    d = ImageDraw.Draw(im)
    if shape == "disc":
        d.ellipse([size * .1, size * .1, size * .9, size * .9], fill="black")
        d.ellipse([size * .35, size * .35, size * .65, size * .65], fill="white")
    elif shape == "blank":
        pass
    elif shape == "noise":
        import random
        rnd = random.Random(1)
        for x in range(size):
            for y in range(size):
                if rnd.random() < .5:
                    im.putpixel((x, y), (0, 0, 0))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 40 40">'
       b'<circle cx="20" cy="20" r="15" fill="black"/><rect x="2" y="2" width="8" height="8" fill="black"/></svg>')

DESK_BRIEF = {"pen_pot": {"pens": 8}, "note_tray": {"width_mm": 50.8, "depth_mm": 50.8},
              "document_slot": {"paper": "A4"}, "max_print_hours": 24}

TRAY = {"id": "base", "op": "tray", "size": [120, 60, 30], "wall": 2.4, "floor": 2.0, "corner_radius": 6, "at": [0, 0, 0]}


def part(*ops, name="Test part"):
    return {"schema": 1, "name": name, "ops": list(ops)}
