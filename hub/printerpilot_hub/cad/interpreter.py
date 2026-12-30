"""Which Python runs the CAD and mesh kernel, and how the hub found it.

The kernel lives in its own environment (``requirements-cad.txt``: its Pillow pin conflicts with the hub's). The hub looks, in
this order, and takes the first that can be started:

  1. ``PRINTERPILOT_CAD_PYTHON``, if set: a developer's override. Used as given, even if it is wrong, so a typo is reported
     as "not set up" rather than silently ignored.
  2. The conventional environment, ``<data dir>/cad-venv`` (``bin/python``; ``python.exe`` at the top of the pack, or ``Scripts\\python.exe`` for a hand-made venv, on Windows). On a customer's
     Mac this is the kernel the installer places there (``kernel_pack.py``); it is skipped while damaged or for the wrong kernel version.
  3. ``sys.executable``, which has the kernel only if the hub's own environment does.

This only FINDS an environment; it never creates one (the installer does, via ``kernel_pack.py``). "Can be started" means a file that is executable: whether the kernel
imports is answered later, by the child, as the same plain "not set up" message as no interpreter at all.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

from .. import paths

_log = logging.getLogger(__name__)
_logged: set[tuple[str, str]] = set()


def runnable(python: str) -> bool:
    """Is ``python`` something Popen could start? A bare name is looked up on PATH, exactly as exec would."""
    if not python:
        return False
    found = python if os.sep in python else shutil.which(python)
    return bool(found) and Path(found).is_file() and os.access(found, os.X_OK)


def _pack_usable() -> bool:
    """A kernel the installer placed (it carries a receipt) is used only while it is whole and for the kernel version this release was
    tested with; a hand-made environment (no receipt) is always the developer's business. See ``kernel_pack.disk_state``."""
    from . import kernel_pack
    return kernel_pack.conventional_usable()


def conventional_python() -> Path:
    venv = paths.data_dir() / "cad-venv"
    if sys.platform == "win32":
        # The kernel pack (python-build-standalone) keeps python.exe at the top of its folder; a venv somebody made by hand
        # keeps it in Scripts. Whichever is there is used; with neither, the pack's own place is the answer.
        for exe in (venv / "python.exe", venv / "Scripts" / "python.exe"):
            if exe.exists():
                return exe
        return venv / "python.exe"
    return venv / "bin" / "python"


def resolve() -> tuple[str, str]:
    """-> (interpreter, how) where how is 'override', 'conventional path' or 'fallback'. Logs the choice once per process."""
    override = os.environ.get("PRINTERPILOT_CAD_PYTHON")
    if override:
        python, how = override, "override"
    else:
        conv = conventional_python()
        if runnable(str(conv)) and _pack_usable():
            python, how = str(conv), "conventional path"
        else:
            python, how = sys.executable, "fallback"
    if (python, how) not in _logged:
        _logged.add((python, how))
        _log.info("CAD interpreter: %s (chosen by %s)", python, how)
    return python, how


def interpreter() -> str:
    return resolve()[0]
