"""The two things the app asks for: "does this model need it?" and "do it, and show me it worked".

Neither touches a printer. Both read a model file and, for the second, write a NEW 3MF under the hub's own data directory;
the original is never edited.

VERIFICATION is optional because it needs the slicer and a printer's presets: with a ``slice_fn`` the original and the
fixed file are both sliced and the plastic patches on a typical layer are counted before and after
(``islands.compare``). Without one the fix is reported as UNVERIFIED, in those words, never as having worked.
"""
from __future__ import annotations

import asyncio
import re
import tempfile
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import apply, detect, islands, report
from .pieces import PieceError, read_layout

SliceFn = Callable[[Path], Awaitable[Path]]


class SliceFailed(Exception):
    """The slicer could not produce G-code for a file. ``reason`` is one plain sentence."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _inspect(path: str) -> dict[str, Any]:
    try:
        layout = read_layout(path)
    except PieceError as e:
        return {"ok": False, "reason": e.reason}
    rep = detect.inspect(layout)
    out = report.offer(rep, layout)
    out["ok"] = True
    out["findings"] = rep.to_dict()
    return out


async def inspect(path: str) -> dict[str, Any]:
    return await asyncio.to_thread(_inspect, path)


def _fuse(path: str, dst: Path, kernel: apply.KernelFn | None) -> tuple[Any, Any, Any]:
    layout = read_layout(path)
    rep = detect.inspect(layout)
    if not rep.at_risk:
        return None, layout, rep
    return apply.fuse_file(path, dst, layout=layout, report=rep, kernel=kernel), layout, rep


async def fix(path: str, out_dir: Path, *, slice_fn: SliceFn | None = None,
              kernel: apply.KernelFn | None = None) -> dict[str, Any]:
    """Fuse what needs fusing and say what was done. ``out_dir`` receives ``<name>-fused.3mf``."""
    src = Path(path)
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / (re.sub(r"[^\w.\- ]", "_", src.stem) + "-fused.3mf")
    try:
        outcome, layout, rep = await asyncio.to_thread(_fuse, path, dst, kernel)
    except (PieceError, apply.FuseError) as e:
        return {"ok": False, "changed": False, "reason": e.reason}
    if outcome is None:
        return {"ok": True, "changed": False, "verified": False,
                "lines": [report.offer(rep, layout)["headline"], "I changed nothing."], "file": None}
    comparison = None
    note = ""
    if slice_fn is None:
        note = "I did not slice it to check, so I cannot say yet that it fixed the problem."
    else:
        try:
            before = await slice_fn(src)
            after = await slice_fn(dst)
            comparison = await asyncio.to_thread(islands.compare, before, after)
        except SliceFailed as e:
            note = f"I could not slice it to check ({e.reason}), so I cannot say yet that it fixed the problem."
    res = report.describe(outcome, layout, comparison, note)
    res.update({"ok": True, "verified": comparison is not None and comparison.before is not None,
                "methods": [{"object_ids": o.object_ids, "method": o.method, "reason": o.reason} for o in outcome.objects]})
    return res


# ------------------------------------------------------------------------------------------------ slicing to verify
RETRY_EXIT_CODES = (-5, -6, -10)      # Orca's CLI exits with these at random on a good file; a second try usually works
SLICE_TRIES = 4


def stamped_copy(src: Path, dst: Path, orca_version: str | None) -> Path:
    """A copy of a 3MF that says it was saved by the installed Orca, so Orca's command line does not refuse it with exit 232
    (it refuses any file saved by a slicer NEWER than itself, which is every current MakerWorld download). The copy is
    only for slicing; the file the customer prints is never stamped."""
    import zipfile
    from .. import preview3mf as p3
    from ..adapt.rewrite import stamp_orca_version
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
        root = p3._root_model(zin)
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == root and orca_version:
                data = stamp_orca_version(data.decode("utf-8"), orca_version).encode("utf-8")
            out.writestr(info, data)
    return dst


def slicer_slice_fn(submit: Callable[[dict[str, Any]], Awaitable[Any]], body: dict[str, Any], orca_version: str | None,
                    workdir: Path, poll_s: float = 0.5) -> SliceFn:
    """A ``SliceFn`` over the hub's slicing service. ``submit(body)`` starts a job and returns it; ``body`` carries the
    presets to slice with. Retries the random exit codes; any other failure is reported with the slicer's own words."""
    async def run(model: Path) -> Path:
        # On a thread: it rewrites the whole 3MF (deflate), which for a large download takes seconds.
        copy = await asyncio.to_thread(stamped_copy, model, workdir / f"slice-{model.stem}.3mf", orca_version)
        last = "the slicer did not finish"
        for _ in range(SLICE_TRIES):
            job = await submit({**body, "model_path": str(copy)})
            while job.state in ("queued", "running"):
                await asyncio.sleep(poll_s)
            res = job.result
            if job.state.startswith("done") and res is not None and res.gcode_path:
                return Path(res.gcode_path)
            last = job.message or last
            code = res.error.exit_code if res is not None and res.error is not None else None
            if code not in RETRY_EXIT_CODES:
                break
        raise SliceFailed(last)
    return run
