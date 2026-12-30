"""The program that READS, MEASURES, STRETCHES, CUTS A HOLE IN, TURNS, MIRRORS, LAYS FLAT, LETTERS and SPLITS a multi-part model (a 3MF with its parts and colours, or an STL).

It is COPIED into a work directory and run from there by ``mesh_sandbox.run_mesh_job`` inside the operating system's sandbox,
beside copies of the pure-Python verbs it calls (``model_import``, ``model_edit``, ``model_hole``, ``model_paint``,
``model_preview``, ``model_transform``, ``model_split``) in a package called ``ppcad``:

  python -I -B model_child.py <job.json> <work dir> <cpu seconds> <memory MB, unused here> <max file MB>

It reads ``job.json`` and writes ``result.json`` and, for an edit, ``out.3mf`` (``out.stl`` when an STL was turned, mirrored or
laid flat: an STL has no parts or colours, so it stays an STL). Exit code carries no meaning: the host reads
result.json, and a missing one is a crash. Unlike ``mesh_child.py`` it needs no CAD kernel: the verbs need only the standard
library and numpy (a hub requirement, imported lazily by the topology check and the hole cut to keep a million-triangle mesh
under the memory watch), so this runs on the hub's own interpreter. The ONE exception is lettering (``emboss``, ``model_emboss``): it needs
the kernel's fonts and ``manifold3d``, so a job with an emboss step is run on the CAD interpreter instead (``meshwork.edit``).

WHY IT IS SANDBOXED. The input is a file a customer downloaded and the verbs parse it themselves, in Python, in memory (a zip
that may expand to hundreds of MB, up to three million triangles). The realistic failure is an ordinary one, a huge or damaged
download making the hub slow or large while it is also watching two printers. The sandbox gives it no network, writes only in
its own work directory, and a time and memory watch from outside. It is NOT a defence against a hostile file, and nothing
customer-written is executed.

The verbs' own behaviour is not changed here: this only decodes the request, calls them in order, and writes the answer.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
import types

try:
    import resource
except ImportError:       # Windows has no `resource`: the Job Object around this process applies the memory,
    resource = None         # process-count and CPU limits (cad/winsandbox.py)

SCALE_KEYS = ("part", "axis", "factor", "to_size_mm", "stretch_extruder", "zone", "frame", "attach_tolerance_mm")
HOLE_KEYS = ("part", "axis", "at", "size_mm", "shape", "depth_mm", "end_mm", "direction", "rotation_deg", "wall_extruder", "frame")
# Whole-model verbs (``model_transform``): they work in the plate frame, so they take no ``frame``.
TRANSFORM_KEYS = {"rotate": ("axis", "degrees"), "mirror": ("axis",), "lay_flat": ("point", "normal")}
EMBOSS_KEYS = ("point", "normal", "text", "size_mm", "depth_mm", "mode", "extruder", "turn_deg")


def _limit(cpu_s: int, file_mb: int) -> None:
    if resource is None:
        return
    for which, value in ((resource.RLIMIT_CPU, cpu_s), (resource.RLIMIT_FSIZE, file_mb * 1024 * 1024), (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(which, (value, value))
        if resource.getrlimit(which)[0] != value:
            raise RuntimeError(f"the operating system did not apply the {which} limit")


def _write(work: str, doc: dict) -> None:
    tmp = os.path.join(work, "result.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    os.replace(tmp, os.path.join(work, "result.json"))


def _step_summary(op: str, r) -> dict:
    if op in TRANSFORM_KEYS or op in ("split", "emboss"):
        return r.summary()
    if op == "scale":
        return {"op": "scale", "part": r.part_index, "axis": r.axis, "factor": r.factor,
                "zone_plate_mm": list(r.zone_plate_mm), "region_triangles": r.region_triangles,
                "dragged_triangles": r.dragged_triangles, "moved": r.moved, "warnings": list(r.warnings)}
    return {"op": "hole", "part": r.part_index, "axis": r.axis, "shape": r.shape, "size_mm": r.size_mm,
            "centre_plate_mm": list(r.centre_plate_mm), "entry_plate_mm": r.entry_plate_mm, "end_plate_mm": r.end_plate_mm,
            "depth_plate_mm": r.depth_plate_mm, "removed_triangles": r.removed_triangles, "added_triangles": r.added_triangles,
            "volume_removed_plate_mm3": r.volume_removed_plate_mm3, "warnings": list(r.warnings)}


def _named(job: dict, text: str) -> str:
    """The sandbox calls the customer's model ``base.3mf`` and the saved result ``out.3mf``; the sentences the model code writes
    quote those names. Say the real names instead, when the host supplied them."""
    for scratch, label in ((job.get("base_file"), job.get("label")), ("out.3mf", job.get("out_label")),
                           ("out.stl", job.get("out_label"))):
        if scratch and isinstance(label, str) and label.strip():
            text = text.replace(scratch, label.strip())
    return text


def run(job: dict, work: str) -> dict:
    sys.path.insert(0, work)
    from ppcad import model_edit, model_hole, model_import, model_split, model_transform
    base = os.path.join(work, job["base_file"])
    frame = job.get("frame", "plate")
    try:
        model = model_import.load_model(base)
        if job["op"] == "inspect":
            return {"ok": True, "info_only": True, "info": {"report": model.report(frame), "summary": _named(job, model.describe())}, "notes": []}
        if job["op"] == "measure":
            m = model_transform.measure(model, job["a"], job["b"], snap=bool(job.get("snap")), frame=frame)
            return {"ok": True, "info_only": True, "info": {"measure": m}, "notes": []}
        # ``source`` is what the next step edits and what is finally saved: the first model, or anything with ``.original`` (the
        # file as loaded) and ``.model`` (the edit so far). ``cut_hole`` takes either; ``scale_part`` takes only a model, so its
        # result is re-wrapped to keep the ORIGINAL file as the baseline ``save_3mf`` compares against. The whole-model verbs
        # (rotate, mirror, lay_flat) take either and keep the original themselves. ``split`` is always last (the host checks)
        # and is written as a fresh file of its own.
        source, steps, pieces = model, [], None
        for st in job["steps"]:
            op = st["op"]
            if op == "scale":
                cur = getattr(source, "model", source)
                r = model_edit.scale_part(cur, **{k: v for k, v in st.items() if k in SCALE_KEYS})
                source = types.SimpleNamespace(original=getattr(source, "original", source), model=r.model)
            elif op == "hole":
                kw = {k: v for k, v in st.items() if k in HOLE_KEYS}
                kw["at"] = tuple(kw["at"])
                r = model_hole.cut_hole(source, **kw)
                source = r
            elif op in TRANSFORM_KEYS:
                r = getattr(model_transform, op)(source, **{k: st[k] for k in TRANSFORM_KEYS[op]})
                source = r
            elif op == "emboss":
                from ppcad import model_emboss              # numpy, manifold3d and the kernel: only this step needs them
                r = model_emboss.emboss_model(source, **{k: st[k] for k in EMBOSS_KEYS if k in st})
                source = r
            else:
                r = pieces = model_split.split(source)
            steps.append(_step_summary(op, r))
        if pieces is not None:
            name = "out.3mf"
            model_split.save_split_3mf(pieces, os.path.join(work, name))
        elif model.kind == "stl":
            name = "out.stl"
            model_transform.save_stl(getattr(source, "model", source), os.path.join(work, name))
        else:
            name = "out.3mf"
            model_edit.save_3mf(source, os.path.join(work, name))
        # The numbers the customer is told are read back from the FILE THAT WAS WRITTEN, not taken from the in-memory edit.
        written = model_import.load_model(os.path.join(work, name))
        return {"ok": True, "file": name, "notes": [],
                "info": {"steps": steps, "report": written.report(frame), "summary": _named(job, written.describe())}}
    except (model_import.ModelImportError, model_edit.ModelEditError) as e:
        return {"ok": False, "kind": "refused", "reason": _named(job, e.reason),
                "fix": "Nothing was saved and your original model is untouched."}


def main(argv: list[str]) -> int:
    job_path, work = argv[1], argv[2]
    cpu_s, file_mb = int(argv[3]), int(argv[5])
    try:
        _limit(cpu_s, file_mb)
    except (RuntimeError, ValueError, OSError) as e:
        _write(work, {"ok": False, "kind": "unavailable",
                      "reason": f"The limits that contain model work could not be applied, so it was not run: {e}"})
        return 0
    os.chdir(work)
    try:
        with open(job_path, encoding="utf-8") as f:
            job = json.load(f)
        _write(work, run(job, work))
    except MemoryError:
        _write(work, {"ok": False, "kind": "memory", "reason": "Working on this model ran out of memory.",
                      "fix": "Use a lower-detail copy of the model."})
    except BaseException as e:                              # noqa: BLE001  every failure is reported, none escapes
        _write(work, {"ok": False, "kind": "crash",
                      "reason": "Something unexpected stopped the work on this model, and nothing was saved.",
                      "detail": "".join(traceback.format_exception_only(type(e), e))[:600]})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
