"""Cut into, or add onto, a model the customer already has as a MESH (an STL or 3MF), and save the result as a NEW file.

The CAD kernel holds parametric solids and cannot take a triangle mesh in useful time (measured, see
``mesh_child.py``), so this works on the triangles instead. The price is stated to the customer in the result, in words:
the output is a mesh, so it prints and it can be cut or joined again, but its sizes are not editable the way a design made
in PrinterPilot's own CAD is.

What this does and the order it does it in:
  1. check the request is shaped right, in plain sentences (no kernel, no sandbox, nothing copied yet);
  2. find the customer's model(s) in the Library, or a CAD design's STL;
  3. hand them to ``mesh_sandbox.run_mesh_job`` (a child process, a time and memory limit, the same operating-system
     containment as a generated design, failing closed);
  4. put the finished STL into the Library as a NEW model, beside the original. The original file is never opened for
     writing, renamed or replaced.

Only one mesh job runs at a time: a million-triangle model peaks near 3 GB and the box also runs the printers.
"""
from __future__ import annotations

import asyncio
import math
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from . import mesh_sandbox
from ..library import LibraryError, LibraryStore

MESH_WORDS = ("This is a mesh now, not a PrinterPilot design. You can print it, and cut or join it again, but you cannot "
              "change its sizes afterwards the way you can with a design made here.")
# Shown to a customer when mesh work cannot run on this Mac at all. It must contain no command: a customer cannot and should not
# run one, and the real recipe (a separate environment, see the top of requirements-cad.txt) is for whoever sets the hub up.
# It is deliberately true of every cause of "unavailable" (tools missing, sandbox missing, interpreter missing).
UNAVAILABLE_FIX = ("There is nothing to do in the app that will fix this, and nothing is wrong with your model. This part has "
                   "to be set up on the Mac that runs PrinterPilot's hub, which is a job for whoever set it up for you. "
                   "Everything else in PrinterPilot keeps working, and your Library is untouched.")

_STATUS = {"unavailable": 503, "crash": 500, "memory": 422, "timeout": 422}     # everything else is about the customer's model: 422


MODEL_CHILD = Path(__file__).with_name("model_child.py")
STEP_CHILD = Path(__file__).with_name("step_child.py")
MAX_STEPS = 8
_VERBS = ("model_import", "model_edit", "model_hole", "model_paint", "model_preview", "model_transform", "model_split",
          "model_emboss")
_STEP_KEYS = {
    "scale": {"part", "axis", "factor", "to_size_mm", "stretch_extruder", "zone", "frame", "attach_tolerance_mm"},
    "hole": {"part", "axis", "at", "size_mm", "shape", "depth_mm", "end_mm", "direction", "rotation_deg", "wall_extruder", "frame"},
    # whole-model verbs: always in the plate frame (as it prints), so none takes a ``frame``
    "rotate": {"axis", "degrees"},
    "mirror": {"axis"},
    "lay_flat": {"point", "normal"},
    "split": set(),
    # lettering where the customer tapped: a point on the surface and its outward direction (plate mm), what it says and how big
    "emboss": {"point", "normal", "text", "size_mm", "depth_mm", "mode", "extruder", "turn_deg"},
}
_PART_OPS = ("scale", "hole")              # the verbs that change ONE part, and so need a 3MF's parts
_REQUIRED = {"rotate": ("axis", "degrees"), "mirror": ("axis",), "lay_flat": ("point", "normal"),
             "emboss": ("point", "normal", "text", "size_mm")}
_OP_WORDS = ("Use op \"scale\", \"hole\", \"rotate\", \"mirror\", \"lay_flat\", \"emboss\" or \"split\".")
# Lettering needs the CAD kernel's fonts and the mesh tools, so a job with it runs on the CAD interpreter; the others need neither.
_KERNEL_OPS = ("emboss",)
# Lettering joins a few thousand triangles to the model with manifold3d: measured at 0.45 GB on a 15,000-triangle sign and the
# verb refuses a model over model_emboss.MAX_TRIANGLES (700,000). The cap keeps such a job well clear of the 2 GB the box allows
# any one process.
EMBOSS_MEM_MB = 1800


def _model_support() -> dict[str, Path]:
    here = Path(__file__).parent
    return {"ppcad/__init__.py": here / "__init__.py", **{f"ppcad/{m}.py": here / f"{m}.py" for m in _VERBS}}


def _frame(v: Any) -> str:
    if v is None:
        return "plate"
    if v not in ("plate", "object"):
        raise MeshWorkError(422, "The frame must be \"plate\" (as it prints) or \"object\".", "")
    return v


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check_steps(steps: Any) -> list[dict[str, Any]]:
    """Shape-check the list of steps in plain sentences, before anything is copied or started. Values are then judged by the
    verbs themselves; this only guarantees the child receives the right KINDS of value, so a wrong one is a sentence and not
    a crash."""
    if not isinstance(steps, list) or not steps:
        raise MeshWorkError(422, "Say what to change.", "Send \"steps\": a list with one or more of "
                            "{\"op\": \"scale\", ...}, {\"op\": \"hole\", ...}, {\"op\": \"rotate\", ...}, "
                            "{\"op\": \"mirror\", ...}, {\"op\": \"lay_flat\", ...} and {\"op\": \"split\"}.")
    if len(steps) > MAX_STEPS:
        raise MeshWorkError(422, f"That is more than {MAX_STEPS} changes at once.", "Send fewer steps.")
    out = []
    for i, st in enumerate(steps, 1):
        where = f"Step {i}"
        if not isinstance(st, dict) or st.get("op") not in _STEP_KEYS:
            raise MeshWorkError(422, f"{where} must say what to do: scale a part, cut a hole, turn, mirror, lay flat, letter or split.",
                                _OP_WORDS)
        op = st["op"]
        unknown = sorted(set(st) - _STEP_KEYS[op] - {"op"})
        if unknown:
            raise MeshWorkError(422, f"{where} has {unknown[0]!r}, which a {op} step does not take.", "")
        if op == "split" and i != len(steps):
            raise MeshWorkError(422, f"{where} splits the model, and splitting has to be the last change.",
                                "Move the split to the end of the steps.")
        if op in _PART_OPS:
            part = st.get("part")
            if not ((isinstance(part, int) and not isinstance(part, bool)) or (isinstance(part, str) and part.strip())):
                raise MeshWorkError(422, f"{where} must say which part, by its name or its number.", "")
        if (op in _PART_OPS or "axis" in _REQUIRED.get(op, ())) and not isinstance(st.get("axis"), str):
            raise MeshWorkError(422, f"{where} must say which axis: x, y or z.", "")
        missing = [k for k in _REQUIRED.get(op, ()) if k not in st]
        if missing:
            raise MeshWorkError(422, f"{where} must give {missing[0]}.", "")
        for k, v in st.items():
            if k in ("part", "axis", "op", "shape", "direction", "frame", "text", "mode"):
                if k not in ("part", "axis", "op") and not isinstance(v, str):
                    raise MeshWorkError(422, f"{where}: {k} must be text.", "")
            elif k == "zone":
                if not (v in ("auto", "uniform") or (isinstance(v, list) and len(v) == 2 and all(_num(x) for x in v))):
                    raise MeshWorkError(422, f"{where}: zone must be \"auto\", \"uniform\" or two numbers.", "")
            elif k in ("point", "normal"):
                if not (isinstance(v, list) and len(v) == 3 and all(_num(x) for x in v)):
                    raise MeshWorkError(422, f"{where}: {k} must be three numbers, x, y and z in millimetres on the plate.", "")
            elif k == "at":
                if not (isinstance(v, list) and len(v) == 2 and all(_num(x) for x in v)):
                    raise MeshWorkError(422, f"{where}: at must be two numbers, the hole's centre.", "")
            elif k in ("stretch_extruder", "wall_extruder", "extruder"):
                if v is not None and not (isinstance(v, int) and not isinstance(v, bool)):
                    raise MeshWorkError(422, f"{where}: {k} must be a whole number.", "")
            elif not _num(v):
                raise MeshWorkError(422, f"{where}: {k} must be a number.", "")
        if op == "hole" and ("at" not in st or "size_mm" not in st):
            raise MeshWorkError(422, f"{where} must give where the hole is (at) and how big (size_mm).", "")
        out.append(dict(st))
    return out


class MeshWorkError(Exception):
    def __init__(self, status: int, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        kind = extra.pop("kind", "bad_request" if status == 422 else "not_found" if status == 404 else "error")
        self.status, self.reason, self.fix, self.extra = status, reason, fix, {"kind": kind, **extra}


def _is_id(v: Any) -> bool:
    return isinstance(v, str) and 0 < len(v) <= 128


class MeshWork:
    def __init__(self, library: LibraryStore, work_root: Path, *, design_stl: Callable[[str, str | None], Path] | None = None,
                 python: str | None = None, runner: Callable[..., Any] | None = None):
        self.library = library
        self.work_root = Path(work_root)
        self._design_stl = design_stl
        self.python = python
        self._run = runner or mesh_sandbox.run_mesh_job_async
        self._lock = asyncio.Lock()
        self._swept = False

    # ------------------------------------------------------------------------------------------ finding the inputs
    def _model_path(self, mid: str, what: str, kinds: tuple[str, ...] = (".stl", ".3mf")) -> tuple[Path, str]:
        view = next((m for m in self.library.list_models() if m["id"] == mid), None)
        if view is None:
            raise MeshWorkError(404, f"I cannot find {what} in your Library.", "It may have been removed. Choose it again.")
        p = view.get("path")
        if not p or not Path(p).is_file():
            raise MeshWorkError(422, f"The file for {what} is no longer there.",
                                "It may have been moved or deleted on your Mac. Add it to your Library again.")
        if kinds != (".stl", ".3mf") and Path(p).suffix.lower() not in kinds:
            raise MeshWorkError(422, f"{what[0].upper() + what[1:]} is a {Path(p).suffix.lstrip('.').upper() or 'this kind of'} "
                                "file, not a STEP file.", "Choose a .step or .stp file from your Library.")
        if kinds == (".stl", ".3mf") and Path(p).suffix.lower() not in kinds:
            raise MeshWorkError(422, f"{what[0].upper() + what[1:]} is a {Path(p).suffix.lstrip('.').upper() or 'this kind of'} "
                                "file, and I can only cut and join STL and 3MF models.",
                                "Use an STL or 3MF copy of it.")
        return Path(p), str(view.get("name") or "Model")

    @staticmethod
    def _say_which(what: str) -> str:
        """The "no model named" refusal. ``what`` is a noun phrase for the callers' other sentences ("the model to look at"),
        so it cannot simply be dropped into "Say which model ___ is." ("Say which model the model to look at is.")."""
        lead = "the model to "
        return ("Say which model to " + what[len(lead):] + "." if what.startswith(lead)
                else f"Say which model to use as {what}.")

    def _resolve(self, spec: Any, what: str, kinds: tuple[str, ...] = (".stl", ".3mf")) -> tuple[Path, str]:
        if not isinstance(spec, dict):
            raise MeshWorkError(422, self._say_which(what), "Send {\"model\": <id from your Library>}.")
        if _is_id(spec.get("model")):
            return self._model_path(spec["model"], what, kinds)
        if _is_id(spec.get("design")) and self._design_stl is not None:
            rev = spec.get("revision")
            if rev is not None and not _is_id(rev):
                raise MeshWorkError(422, "The design's revision must be text.", "")
            try:
                return self._design_stl(spec["design"], rev), "Design"
            except MeshWorkError:
                raise
            except Exception as e:                      # the design store's own plain error, passed through
                status = getattr(e, "status", 404)
                raise MeshWorkError(status, getattr(e, "reason", f"I cannot find that design for {what}."),
                                    getattr(e, "fix", "")) from None
        raise MeshWorkError(422, self._say_which(what), "Send {\"model\": <id from your Library>}.")

    def sweep(self, older_than_s: float = 3600.0) -> int:
        """Remove work directories a crashed or abandoned job left behind. A finished job removes its own; this is for the
        ones nobody was left to clean up (the hub died mid-job, or the request was dropped). Returns how many it removed."""
        removed, cutoff = 0, time.time() - older_than_s
        try:
            entries = list(self.work_root.glob("mesh-*"))
        except OSError:
            return 0
        for d in entries:
            try:
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
        return removed

    async def _run_one(self, job: dict[str, Any], inputs: dict[str, Path], **extra: Any) -> Any:
        """Run one job with the lock held UNTIL THE JOB ITSELF ENDS. If the caller goes away mid-job (the phone drops, the
        request is cancelled) the worker thread cannot be stopped, so the lock must outlive the caller or a second job would
        start on top of it; and the orphaned result's work directory is removed rather than left on disk."""
        if not self._swept:
            self._swept = True
            await asyncio.to_thread(self.sweep)
        await self._lock.acquire()
        try:
            task = asyncio.ensure_future(self._run(job, inputs, work_root=self.work_root, python=self.python, **extra))
        except BaseException:
            self._lock.release()
            raise
        task.add_done_callback(lambda _t: self._lock.release())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            task.add_done_callback(self._discard_orphan)
            raise

    @staticmethod
    def _discard_orphan(task: "asyncio.Future[Any]") -> None:
        if not task.cancelled() and task.exception() is None:
            task.result().cleanup()

    # ------------------------------------------------------------------------------------------ the request
    async def combine(self, body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise MeshWorkError(422, "The request must be an object.", "")
        op = body.get("op")
        if op not in ("cut", "add"):
            raise MeshWorkError(422, "Say whether to cut into the model or add to it.", "Use op \"cut\" or \"add\".")
        tool = body.get("tool")
        if not isinstance(tool, dict):
            raise MeshWorkError(422, "Say what to " + ("cut with" if op == "cut" else "add") + ".",
                                "Give a shape (box, cylinder or sphere with its sizes) or another model.")
        base_path, base_name = self._resolve(body.get("base"), "the model to change")
        inputs = {"base": base_path}
        job: dict[str, Any] = {"op": op, "at": body.get("at") or {}}
        if "shape" in tool:
            job["tool"] = {k: v for k, v in tool.items() if k in ("shape", "diameter_mm", "width_mm", "depth_mm", "height_mm",
                                                                  "through", "axis")}
        else:
            tool_path, _n = self._resolve(tool, "the second shape")
            inputs["tool"] = tool_path
            job["tool"] = {"file": "pending"}
        for k in ("rest_on", "base_scale", "tool_scale"):
            if body.get(k) is not None:
                job[k] = body[k]
        res = await self._run_one(job, inputs)
        if not res.ok:
            fix = res.fix or (UNAVAILABLE_FIX if res.kind == "unavailable" else "")
            raise MeshWorkError(_STATUS.get(res.kind, 422), res.reason, fix, kind=res.kind)
        staged = None
        try:
            lib_name, summary = self._names(op, base_name, body.get("name"), res.info)
            staged = self.library.staging_dir() / f"{time.time_ns()}.part"
            shutil.move(res.out_path, staged)
            try:
                view, _created = self.library.add(
                    {"client_id": f"mesh-{uuid.uuid4().hex}", "kind": "file", "filename": lib_name + ".stl",
                     "title": lib_name, "source_site": "PrinterPilot"}, staged, lib_name + ".stl")
            except LibraryError as e:
                raise MeshWorkError(e.status, e.reason, e.fix) from None
        finally:
            self.library.discard(staged)
            res.cleanup()
        info = res.info
        return {"model": view, "summary": summary, "notes": res.notes, "editable": False, "kind": "mesh",
                "mesh_note": MESH_WORDS,
                "measured": {k: info[k] for k in ("size_mm", "volume_mm3", "volume_change_mm3", "pieces", "triangles")
                             if k in info}}

    # ------------------------------------------------------------------------------------------ multi-part models
    # ``model_import`` / ``model_edit`` / ``model_hole`` work on a model as SEPARATE PARTS with their colours (a painted 3MF),
    # which ``combine`` above cannot: it flattens a file to one cloud of triangles. They go through the same lock, work
    # directory, sandbox and Library as ``combine``; only the program differs (``model_child.py``, standard library only).
    async def _model_job(self, job: dict[str, Any], base_path: Path, *, kernel: bool = False) -> Any:
        extra: dict[str, Any] = {"mem_mb": EMBOSS_MEM_MB} if kernel else {}
        res = await self._run_one(job, {"base": base_path}, child=MODEL_CHILD, support=_model_support(), needs_kernel=kernel,
                                  **extra)
        if not res.ok:
            fix = res.fix or (UNAVAILABLE_FIX if res.kind == "unavailable" else "")
            raise MeshWorkError(_STATUS.get(res.kind, 422), res.reason, fix, kind=res.kind)
        return res

    async def inspect(self, body: Any) -> dict[str, Any]:
        """What is in this model: its parts, their sizes, colours and whether each is watertight. Reads only."""
        if not isinstance(body, dict):
            raise MeshWorkError(422, "The request must be an object.", "")
        frame = _frame(body.get("frame"))
        path, name = self._resolve(body.get("base"), "the model to look at")
        res = await self._model_job({"op": "inspect", "frame": frame, "label": name}, path)
        try:
            info = res.info
        finally:
            res.cleanup()
        return {"report": {**info["report"], "file": name}, "summary": info["summary"], "frame": frame}

    async def edit(self, body: Any) -> dict[str, Any]:
        """Apply ``steps`` in order to a model in the Library, and save the result as a NEW Library model with its parts and
        colours kept. The original is never opened for writing.

        Stretching or cutting a hole changes one PART, so it needs a 3MF. Turning, mirroring and laying flat change the whole
        model and work on an STL too (which stays an STL). Lettering (``emboss``) goes on the part under the tapped point, on an
        STL or a 3MF, and keeps every colour it does not cover. Splitting, always last, gives one new 3MF of several objects."""
        if not isinstance(body, dict):
            raise MeshWorkError(422, "The request must be an object.", "")
        steps = _check_steps(body.get("steps"))
        frame = _frame(body.get("frame"))
        path, base_name = self._resolve(body.get("base"), "the model to change")
        if path.suffix.lower() != ".3mf" and any(st["op"] in _PART_OPS for st in steps):
            raise MeshWorkError(422, "Only a 3MF model can have one part stretched or a hole cut this way, because an STL has no "
                                "separate parts or colours to keep.", "Use the 3MF copy of the model. Turning, mirroring, "
                                "laying flat and splitting work on an STL too.")
        stem = re.sub(r"\.(stl|3mf)$", "", base_name, flags=re.I).strip() or "Model"
        wanted = body.get("name")
        title = wanted.strip()[:100] if isinstance(wanted, str) and wanted.strip() else f"{stem[:80]} (edited)"
        # The child names the model by its sandbox file ("base.3mf", "out.3mf"); ``label`` / ``out_label`` are what to call them.
        res = await self._model_job({"op": "edit", "steps": steps, "frame": frame, "label": base_name,
                                     "out_label": title}, path, kernel=any(st["op"] in _KERNEL_OPS for st in steps))
        staged = None
        try:
            suffix = Path(res.out_path).suffix.lower() or ".3mf"
            staged = self.library.staging_dir() / f"{time.time_ns()}.part"
            shutil.move(res.out_path, staged)
            try:
                view, _created = self.library.add(
                    {"client_id": f"model-{uuid.uuid4().hex}", "kind": "file", "filename": title + suffix,
                     "title": title, "source_site": "PrinterPilot"}, staged, title + suffix)
            except LibraryError as e:
                raise MeshWorkError(e.status, e.reason, e.fix) from None
            info = res.info
        finally:
            self.library.discard(staged)
            res.cleanup()
        report = {**info["report"], "file": view.get("name") or title}
        say = f"I changed {stem} and saved the result as a new model in your Library; the original is untouched. " + info["summary"]
        return {"model": view, "summary": say, "steps": info["steps"], "report": report, "frame": frame,
                "warnings": report.get("warnings", []), "notes": res.notes}

    async def measure(self, body: Any) -> dict[str, Any]:
        """The distance between two points on a model, and along each axis. Reads only; nothing is saved.

        With ``snap`` each point is first moved to the nearest corner of the model (the model is read in the sandbox for that).
        Without it the answer is arithmetic on the two points, and the model is only looked up so a wrong id is still a 404."""
        if not isinstance(body, dict):
            raise MeshWorkError(422, "The request must be an object.", "")
        frame = _frame(body.get("frame"))
        for k in ("a", "b"):
            v = body.get(k)
            if not (isinstance(v, list) and len(v) == 3 and all(_num(x) for x in v)):
                raise MeshWorkError(422, f"Point {k} must be three numbers, x, y and z in millimetres.",
                                    "Send {\"a\": [x, y, z], \"b\": [x, y, z]}.")
        snap = body.get("snap", False)
        if not isinstance(snap, bool):
            raise MeshWorkError(422, "snap must be true or false.", "")
        path, name = self._resolve(body.get("base"), "the model to measure")
        if not snap:
            from . import model_transform
            out = model_transform.measure(None, body["a"], body["b"], frame=frame)
        else:
            res = await self._model_job({"op": "measure", "a": body["a"], "b": body["b"], "snap": True, "frame": frame,
                                         "label": name}, path)
            try:
                out = res.info["measure"]
            finally:
                res.cleanup()
        say = f"{out['distance_mm']:.2f} mm apart ({abs(out['dx_mm']):.2f} across x, {abs(out['dy_mm']):.2f} across y, " \
              f"{abs(out['dz_mm']):.2f} up z)."
        return {**out, "file": name, "summary": ("The two corners are " if snap else "The two points are ") + say}

    async def from_step(self, body: Any) -> dict[str, Any]:
        """Turn a STEP file in the Library into an STL, saved as a NEW Library model beside it. Needs the CAD kernel: without
        it the answer is a plain "not set up" (503), the same as cutting into a mesh."""
        if not isinstance(body, dict):
            raise MeshWorkError(422, "The request must be an object.", "")
        path, base_name = self._resolve(body.get("base"), "the model to open as a STEP file", (".step", ".stp"))
        res = await self._run_one({"op": "from_step"}, {"base": path}, child=STEP_CHILD, support={}, needs_kernel=True)
        if not res.ok:
            fix = res.fix or (UNAVAILABLE_FIX if res.kind == "unavailable" else "")
            raise MeshWorkError(_STATUS.get(res.kind, 422), res.reason, fix, kind=res.kind)
        stem = re.sub(r"\.(step|stp)$", "", base_name, flags=re.I).strip() or "Model"
        wanted = body.get("name")
        title = wanted.strip()[:100] if isinstance(wanted, str) and wanted.strip() else stem[:100]
        staged = None
        try:
            staged = self.library.staging_dir() / f"{time.time_ns()}.part"
            shutil.move(res.out_path, staged)
            try:
                view, _created = self.library.add(
                    {"client_id": f"step-{uuid.uuid4().hex}", "kind": "file", "filename": title + ".stl",
                     "title": title, "source_site": "PrinterPilot"}, staged, title + ".stl")
            except LibraryError as e:
                raise MeshWorkError(e.status, e.reason, e.fix) from None
        finally:
            self.library.discard(staged)
            res.cleanup()
        info = res.info
        size = " x ".join(f"{v:g}" for v in info.get("size_mm", []))
        say = (f"I turned {stem} into a model you can print: {size} mm, {info.get('triangles', 0):,} triangles. It is in your "
               "Library as a new STL; the STEP file is untouched.")
        return {"model": view, "summary": say, "notes": res.notes, "editable": False, "kind": "mesh", "mesh_note": MESH_WORDS,
                "measured": {k: info[k] for k in ("size_mm", "volume_mm3", "triangles", "solids", "accuracy_mm") if k in info}}

    @staticmethod
    def _names(op: str, base_name: str, wanted: Any, info: dict[str, Any]) -> tuple[str, str]:
        stem = re.sub(r"\.(stl|3mf)$", "", base_name, flags=re.I).strip() or "Model"
        title = wanted.strip()[:100] if isinstance(wanted, str) and wanted.strip() else \
            f"{stem[:80]} ({'cut' if op == 'cut' else 'joined'})"
        size = " x ".join(f"{v:g}" for v in info.get("size_mm", []))
        ch = abs(info.get("volume_change_mm3", 0.0)) / 1000.0
        if op == "cut":
            say = f"I cut into {stem}, which removed {ch:.1f} cm³."
        else:
            say = f"I added to {stem}, which added {ch:.1f} cm³."
        say += f" The new model is {size} mm and it is in your Library as a new file; the original is untouched."
        return title, say
