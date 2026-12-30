"""The program that cuts into, or joins onto, a MESH. It is COPIED into a work directory and run from there by
``mesh_sandbox.py`` inside the operating system's sandbox, so like ``sandbox_child.py`` it imports nothing from this package.

  python -I mesh_child.py <job.json> <work dir> <cpu seconds> <memory MB, unused here> <max file MB>

It reads ``job.json``, which names files already copied into the work directory, and writes ``result.json`` and, on success,
``out.stl``. Exit code carries no meaning: the host reads result.json, and a missing one is a crash.

WHY MESH SPACE (measured on the customer's real files; the numbers are in docs/MESH-OPERATIONS.md): the CAD kernel
(OCCT) cannot take a triangle mesh as a solid in useful time. Sewing 78,000 triangles took 43 s and did not finish a boolean
in 5 minutes; 100,000 took a minute; a one-million-triangle model never finished sewing. The same cut on the same files, done
on the triangles by ``manifold3d``, takes 0.02 s at 78,000 triangles and 0.15 s at a million.

THREAT MODEL, so nobody reviews this against another one: the input is a file a customer downloaded, which is *untrusted
data fed to C++ parsers*, and the failure that matters is an ordinary one (a damaged model, an enormous one, a mesh with
gaps) taking the hub down or hanging it. It is NOT a hostile program: nothing here runs customer-supplied code. The
operating-system sandbox, the CPU limit and the host's memory/time watch contain the accidents; this file's job is to turn
each way a mesh can be unusable into ONE plain sentence that says what is wrong and what to try.
"""
from __future__ import annotations

import json
import math
import os
import signal
import sys
import traceback

try:
    import resource
except ImportError:       # Windows has no `resource`: the Job Object around this process applies the memory,
    resource = None         # process-count and CPU limits (cad/winsandbox.py)

MAX_TRIANGLES = 1_500_000        # the same ceiling meshcheck.py uses; above it the answer is "too detailed", never a hang
MIN_CHANGE_MM3 = 0.05            # a cut or an addition smaller than this did not happen
JOIN_OVERLAP_MM = 0.4            # a shape set "on top" sinks this far in, so the two print as ONE piece
MARGIN_MM = 2.0                  # a "through" tool sticks out of the model by this much each side
SHAPES = ("box", "cylinder", "sphere")
FILE_LIMIT_HIT = False
CEILING = [MAX_TRIANGLES]        # a job may LOWER this (tests, a cautious caller); nothing can raise it above MAX_TRIANGLES


class Refuse(Exception):
    """A plain-English refusal. ``reason`` says what is wrong, ``fix`` what the customer could try."""

    def __init__(self, kind: str, reason: str, fix: str = ""):
        super().__init__(reason)
        self.kind, self.reason, self.fix = kind, reason, fix


def _note_file_limit(signum, frame) -> None:
    global FILE_LIMIT_HIT
    FILE_LIMIT_HIT = True


def _limit(cpu_s: int, file_mb: int) -> None:
    if resource is None:
        return
    for which, value in ((resource.RLIMIT_CPU, cpu_s), (resource.RLIMIT_FSIZE, file_mb * 1024 * 1024),
                         (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(which, (value, value))
        if resource.getrlimit(which)[0] != value:
            raise RuntimeError(f"the operating system did not apply the {which} limit")


def _write(work: str, doc: dict) -> None:
    tmp = os.path.join(work, "result.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    os.replace(tmp, os.path.join(work, "result.json"))


# ------------------------------------------------------------------------------------------------ reading a mesh
def _open_edges(m) -> int:
    import numpy as np
    e = np.sort(m.edges, axis=1)
    _, counts = np.unique(e, axis=0, return_counts=True)
    return int((counts == 1).sum())


def _manifold(m, label: str, notes: list[str]):
    """One trimesh part -> a Manifold that is a true, outward-facing solid, or a Refuse that says what is wrong."""
    import numpy as np
    import manifold3d as m3d
    import trimesh

    m = m.copy()
    if len(m.faces) == 0:
        raise Refuse("empty", f"{label} has no surface in it, so there is nothing to work on.",
                     "Check it is the right file, or try another copy of the model.")
    if len(m.faces) > CEILING[0]:
        raise _too_detailed(label, len(m.faces))

    def build(mesh):
        tris = np.ascontiguousarray(mesh.faces, dtype=np.uint32)
        verts = np.ascontiguousarray(mesh.vertices, dtype=np.float32)
        return m3d.Manifold(m3d.Mesh(vert_properties=verts, tri_verts=tris))

    if not np.isfinite(m.vertices).all():
        raise Refuse("damaged", f"{label} contains points that are not real numbers, so the file is damaged.",
                     "Try downloading it again, or another copy of the model.")
    if m.volume < 0:                    # every face points inward: turn the whole thing the right way out
        m.invert()
        notes.append(f"{label} was inside out, so I turned it the right way round.")
    # AS IT CAME FIRST. Measured on a real model: dropping its zero-area triangles BEFORE trying left three unmatched edges
    # and a file Manifold accepts as it stands was refused as having gaps. Repair is the fallback, never the first step.
    M = build(m)
    if M.status() != m3d.Error.NoError:
        gaps = _open_edges(m)
        m.update_faces(m.nondegenerate_faces())
        m.remove_unreferenced_vertices()
        trimesh.repair.fill_holes(m)
        trimesh.repair.fix_normals(m)
        M = build(m)
        if M.status() != m3d.Error.NoError:
            raise Refuse("not_solid",
                         f"{label} has gaps or pinched places in its surface (roughly {gaps:,} spots where it does not close up cleanly), so I "
                         "cannot tell its inside from its outside, and cutting or joining needs that.",
                         "Try another copy of the model, or mend it in a program that repairs models and add the mended "
                         "file. A model that prints in your slicer without complaint will usually work here.")
        notes.append(f"{label} had small gaps in its surface; I closed them.")
    vol = float(M.volume())
    lo, hi = m.bounds
    box = float(np.prod(hi - lo))
    if not vol > 0:
        raise Refuse("not_solid", f"{label} does not enclose any space, so it is a surface and not a solid.",
                     "Try another copy of the model.")
    if vol > box * 1.001:
        raise Refuse("overlapping",
                     f"{label} has parts that overlap each other or sit inside each other, like copies stacked on the "
                     "same spot, so I cannot tell what is solid.",
                     "Open it in your slicer, keep one copy of each part, and add the saved file.")
    return M


def _too_detailed(label: str, n: int) -> Refuse:
    return Refuse("too_detailed", f"{label} has {n:,} triangles, more than the {CEILING[0]:,} I can work on.",
                  "Use a lower-detail copy of the model; most slicers have a Simplify option.")


def _load(path: str, label: str, notes: list[str]):
    """-> (Manifold of the whole file, number of objects it held)."""
    import manifold3d as m3d
    import trimesh

    try:
        obj = trimesh.load(path)
    except MemoryError:
        raise
    except Exception as e:                                  # noqa: BLE001  a damaged file is reported, never raised through
        raise Refuse("unreadable", f"{label} could not be read as a 3D model.",
                     "It may be damaged or not really an STL or 3MF. Try downloading it again.") from None
    if isinstance(obj, trimesh.Scene):
        parts = [g for g in obj.dump() if isinstance(g, trimesh.Trimesh)]
    elif isinstance(obj, trimesh.Trimesh):
        parts = [obj]
    else:
        parts = []
    if not parts:
        raise Refuse("empty", f"{label} has no 3D surface in it that I can use.",
                     "Check it is the right file. Only STL and 3MF models can be used.")
    total = sum(len(p.faces) for p in parts)
    if total > CEILING[0]:
        raise _too_detailed(label, total)
    mans = [_manifold(p, label if len(parts) == 1 else f"{label} (one of its {len(parts)} objects)", notes) for p in parts]
    if len(mans) > 1:
        notes.append(f"{label} holds {len(mans)} objects; I joined them into one model. A slicer project's colours, "
                     "settings and separate objects are not kept.")
        return m3d.Manifold.batch_boolean(mans, m3d.OpType.Add), len(parts)
    return mans[0], 1


# ------------------------------------------------------------------------------------------------ the tool
def _number(d: dict, key: str, lo: float, hi: float, what: str) -> float:
    v = d.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise Refuse("bad_request", f"{what} must be a number between {lo:g} and {hi:g} mm.", "Change the size and try again.")
    return float(v)


def _primitive(spec: dict, base_lo, base_hi):
    """A cutter or an addition built from a shape name and sizes. Built pointing up the Z axis, then turned onto ``axis``."""
    import manifold3d as m3d
    shape = spec.get("shape")
    axis = spec.get("axis", "z")
    if axis not in ("x", "y", "z"):
        raise Refuse("bad_request", "The direction must be x, y or z.", "Choose one of those three.")
    through = bool(spec.get("through"))
    ext = {"x": base_hi[0] - base_lo[0], "y": base_hi[1] - base_lo[1], "z": base_hi[2] - base_lo[2]}
    span = ext[axis] + 2 * MARGIN_MM
    if shape == "cylinder":
        d = _number(spec, "diameter_mm", 0.1, 1000, "The width of the hole")
        h = span if through else _number(spec, "height_mm", 0.1, 1000, "The depth")
        t = m3d.Manifold.cylinder(h, d / 2, d / 2, max(24, min(128, int(d * 8))), True)
    elif shape == "box":
        w = _number(spec, "width_mm", 0.1, 1000, "The width")
        dp = _number(spec, "depth_mm", 0.1, 1000, "The depth")
        h = span if through else _number(spec, "height_mm", 0.1, 1000, "The height")
        t = m3d.Manifold.cube([w, dp, h], True)
    elif shape == "sphere":
        d = _number(spec, "diameter_mm", 0.1, 1000, "The width of the ball")
        t = m3d.Manifold.sphere(d / 2, max(24, min(128, int(d * 8))))
    else:
        raise Refuse("bad_request", f"I can make these shapes: {', '.join(SHAPES)}.", "Choose one of them.")
    if axis == "x":
        t = t.rotate([0, 90, 0])
    elif axis == "y":
        t = t.rotate([-90, 0, 0])
    return t, through, axis


def _bounds(M):
    b = M.bounding_box()                       # (minx, miny, minz, maxx, maxy, maxz)
    return (b[0], b[1], b[2]), (b[3], b[4], b[5])


def _pieces(M) -> int:
    return len(M.decompose())


def _scale_about_foot(M, factor: float):
    """Scale about the middle of the model's footprint on the bed, so a resized model stays where it was standing."""
    if factor == 1.0:
        return M
    lo, hi = _bounds(M)
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    return M.translate([-cx, -cy, -lo[2]]).scale([factor] * 3).translate([cx, cy, lo[2]])


def _factor(job: dict, key: str) -> float:
    v = job.get(key, 1.0)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.01 <= v <= 100:
        raise Refuse("bad_request", f"{key.replace('_', ' ').capitalize()} must be between 0.01 and 100.", "Choose a size factor in that range.")
    return float(v)


def run(job: dict, work: str) -> dict:
    lower = job.get("max_triangles")
    if isinstance(lower, int) and not isinstance(lower, bool) and 0 < lower < MAX_TRIANGLES:
        CEILING[0] = lower
    op = job.get("op")
    if op not in ("cut", "add"):
        raise Refuse("bad_request", "The operation must be cut or add.", "Choose one of those two.")
    import numpy as np
    import manifold3d as m3d
    import trimesh

    notes: list[str] = []
    base, base_objects = _load(os.path.join(work, job["base_file"]), "Your model", notes)
    base = _scale_about_foot(base, _factor(job, "base_scale"))
    lo, hi = _bounds(base)
    centre = [(lo[i] + hi[i]) / 2 for i in range(3)]
    at = job.get("at") or {}
    if not isinstance(at, dict):
        raise Refuse("bad_request", "The position must be x, y and z in millimetres.", "Send the position as three numbers.")
    off = []
    for k in ("x", "y", "z"):
        v = at.get(k, 0.0)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > 100000:
            raise Refuse("bad_request", f"The position {k} must be a number of millimetres.", "Change it and try again.")
        off.append(float(v))
    rest_on = job.get("rest_on")                        # "top": the shape stands on the model's top face
    if rest_on not in (None, "top"):
        raise Refuse("bad_request", "The shape can only be rested on the top of the model.", "Leave rest_on out to put it at the position you gave.")
    tool_spec = job.get("tool") or {}
    through = False
    if "file" in tool_spec:
        tool, _n = _load(os.path.join(work, tool_spec["file"]), "The other shape", notes)
        tool = _scale_about_foot(tool, _factor(job, "tool_scale"))
        tlo, thi = _bounds(tool)
        tcentre = [(tlo[i] + thi[i]) / 2 for i in range(3)]
        tool = tool.translate([-tcentre[0], -tcentre[1], -tcentre[2]])
        half_z = (thi[2] - tlo[2]) / 2
    else:
        tool, through, axis = _primitive(tool_spec, lo, hi)
        tlo, thi = _bounds(tool)
        half_z = (thi[2] - tlo[2]) / 2
    pos = [centre[0] + off[0], centre[1] + off[1], centre[2] + off[2]]
    if through:                                          # a through-tool is centred on the model along its own axis
        for i, a in enumerate("xyz"):
            if a == tool_spec.get("axis", "z"):
                pos[i] = centre[i]
    elif rest_on == "top":
        pos[2] = hi[2] + half_z - (JOIN_OVERLAP_MM if op == "add" else 0.0) + off[2]
    tool = tool.translate(pos)

    before_vol, before_pieces = float(base.volume()), _pieces(base)
    result = (base - tool) if op == "cut" else (base + tool)
    if result.is_empty():
        raise Refuse("nothing_left", "That would remove the whole model.", "Make the cutter smaller, or move it.")
    after_vol = float(result.volume())
    change = after_vol - before_vol
    if op == "cut" and -change < MIN_CHANGE_MM3:
        raise Refuse("nothing_changed", "The cutter does not touch the model, so nothing was cut.",
                     "Move it so it overlaps the model; its position is measured from the middle of the model.")
    if op == "add" and change < MIN_CHANGE_MM3:
        raise Refuse("nothing_changed", "The new shape is entirely inside the model or misses it, so nothing was added.",
                     "Move it so it sticks out of the model, or sits on it.")
    pieces = _pieces(result)
    if pieces > before_pieces:
        notes.append(("Cutting split the model into %d separate pieces." % pieces) if op == "cut" else
                     "The new shape does not touch the model, so it will print as a separate piece.")
    mesh = result.to_mesh()
    tm = trimesh.Trimesh(np.asarray(mesh.vert_properties)[:, :3], np.asarray(mesh.tri_verts), process=False)
    out = os.path.join(work, "out.stl")
    tm.export(out, file_type="stl")
    if FILE_LIMIT_HIT or not os.path.getsize(out):
        raise Refuse("output_too_big", "The finished model is too detailed to write out.", "Use a lower-detail copy.")
    nlo, nhi = _bounds(result)
    return {"ok": True, "file": "out.stl",
            "info": {"triangles": int(len(tm.faces)), "size_mm": [round(nhi[i] - nlo[i], 2) for i in range(3)],
                     "volume_mm3": round(after_vol, 1), "volume_change_mm3": round(change, 1), "pieces": pieces,
                     "base_objects": base_objects, "bounds_min": [round(v, 3) for v in nlo],
                     "bounds_max": [round(v, 3) for v in nhi]},
            "notes": notes}


def main(argv: list[str]) -> int:
    job_path, work = argv[1], argv[2]
    cpu_s, file_mb = int(argv[3]), int(argv[5])
    if hasattr(signal, "SIGXFSZ"):
        signal.signal(signal.SIGXFSZ, _note_file_limit)
    try:
        _limit(cpu_s, file_mb)
    except (RuntimeError, ValueError, OSError) as e:
        _write(work, {"ok": False, "kind": "unavailable",
                      "reason": f"The limits that contain mesh work could not be applied, so it was not run: {e}"})
        return 0
    os.chdir(work)
    try:
        with open(job_path, encoding="utf-8") as f:
            job = json.load(f)
        _write(work, run(job, work))
    except Refuse as e:
        _write(work, {"ok": False, "kind": e.kind, "reason": e.reason, "fix": e.fix})
    except MemoryError:
        _write(work, {"ok": False, "kind": "memory", "reason": "Working on this model ran out of memory.",
                      "fix": "Use a lower-detail copy of the model."})
    except ImportError as e:
        _write(work, {"ok": False, "kind": "unavailable", "reason": "Cutting into or adding to a model you already have is not set up on this Mac yet, because the tools it needs are not installed.",
                      "detail": str(e)[:200]})
    except BaseException as e:                              # noqa: BLE001  every failure is reported, none escapes
        _write(work, {"ok": False, "kind": "crash",
                      "reason": "Something unexpected stopped the work on this model, and nothing was saved.",
                      "detail": "".join(traceback.format_exception_only(type(e), e))[:600]})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
