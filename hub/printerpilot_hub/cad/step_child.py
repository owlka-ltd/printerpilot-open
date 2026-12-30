"""The program that turns a STEP file (a CAD program's exact solid) into an STL a slicer can print. It is COPIED into a work
directory and run from there by ``mesh_sandbox.run_mesh_job`` inside the operating system's sandbox, with the CAD kernel's
interpreter (build123d on Open CASCADE, the same kernel a PrinterPilot design is built with):

  python -I step_child.py <job.json> <work dir> <cpu seconds> <memory MB, unused here> <max file MB>

It reads ``job.json`` (``base_file`` names the STEP copy) and writes ``result.json`` and, on success, ``out.stl``. Exit code
carries no meaning: the host reads result.json, and a missing one is a crash.

WHAT IT DOES. Reads every SOLID in the file (a STEP holds exact surfaces, so it must be turned into triangles), and writes them
all into one STL, at a fineness of ``LINEAR_MM`` (no point of the triangles is further than that from the true surface) and
``ANGULAR_RAD``. A file of several solids (an assembly) becomes one STL of several pieces; the customer can split it into
separate objects afterwards (``model_split``). Faces that do not close up into a solid (a drawing, a loose surface) cannot be
printed and are left out, which is said. If the fine version would be too detailed, it is tried coarser before giving up.

THREAT MODEL, as ``mesh_child.py``: the file is untrusted DATA fed to a C++ parser, the failure that matters is an ordinary one
(a damaged or enormous file hanging the hub), and nothing customer-written is executed. The sandbox, the CPU limit and the
host's time and memory watch contain the accidents; this file turns each way a STEP can be unusable into one plain sentence.
"""
from __future__ import annotations

import json
import os
import struct
import sys
import traceback

try:
    import resource
except ImportError:       # Windows has no `resource`: the Job Object around this process applies the memory,
    resource = None         # process-count and CPU limits (cad/winsandbox.py)

MAX_TRIANGLES = 1_500_000          # the same ceiling as mesh_child.py
FINENESS = ((0.01, 0.1), (0.05, 0.2), (0.2, 0.5))     # (mm, radians), finest first


class Refuse(Exception):
    def __init__(self, kind: str, reason: str, fix: str = ""):
        super().__init__(reason)
        self.kind, self.reason, self.fix = kind, reason, fix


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


def _stl_facts(path: str) -> dict:
    data = open(path, "rb").read()
    n = struct.unpack_from("<I", data, 80)[0]
    if len(data) != 84 + 50 * n or n == 0:
        raise Refuse("output", "The model could not be written out as triangles.", "Try another copy of the STEP file.")
    lo, hi = [float("inf")] * 3, [float("-inf")] * 3
    for rec in struct.iter_unpack("<12x9f2x", data[84:]):
        for k in range(9):
            a = k % 3
            lo[a] = min(lo[a], rec[k])
            hi[a] = max(hi[a], rec[k])
    return {"triangles": n, "size_mm": [round(hi[i] - lo[i], 3) for i in range(3)]}


def run(job: dict, work: str) -> dict:
    import build123d as bd

    path = os.path.join(work, job["base_file"])
    try:
        shape = bd.import_step(path)
    except MemoryError:
        raise
    except Exception:                                   # noqa: BLE001  a damaged file is a sentence, never a traceback
        raise Refuse("unreadable", "That STEP file could not be read.",
                     "It may be damaged or cut short. Try downloading it again, or export it again from the program that made it.") from None
    solids = list(shape.solids())
    if not solids:
        raise Refuse("no_solid", "That STEP file has no solid shapes in it (only surfaces or lines), so there is nothing that "
                     "can be printed.", "Export it again as a solid body from the program that made it.")
    notes = []
    if len(shape.faces()) > sum(len(s.faces()) for s in solids):
        notes.append("Some surfaces in the file do not close up into a solid, so they were left out: only solids can be printed.")
    if len(solids) > 1:
        notes.append(f"The file holds {len(solids)} separate solids; they are all in the one model. Split it to get each as its own object.")
    whole = bd.Compound(solids) if len(solids) > 1 else solids[0]
    out = os.path.join(work, "out.stl")
    facts = None
    for lin, ang in FINENESS:
        bd.export_stl(whole, out, tolerance=lin, angular_tolerance=ang)
        facts = _stl_facts(out)
        if facts["triangles"] <= MAX_TRIANGLES:
            if (lin, ang) != FINENESS[0]:
                notes.append(f"It was turned into triangles at {lin:g} mm accuracy rather than finer, to keep it a size a slicer handles well.")
            break
    else:
        raise Refuse("too_detailed", f"That STEP file would need more than {MAX_TRIANGLES:,} triangles even at the coarsest "
                     "setting, which is more than I can work on.", "Simplify it in the program that made it, or export fewer parts.")
    volume = sum(float(s.volume) for s in solids)
    return {"ok": True, "file": "out.stl", "notes": notes,
            "info": {**facts, "solids": len(solids), "volume_mm3": round(volume, 1), "accuracy_mm": lin}}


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
    except Refuse as e:
        _write(work, {"ok": False, "kind": e.kind, "reason": e.reason, "fix": e.fix})
    except MemoryError:
        _write(work, {"ok": False, "kind": "memory", "reason": "Reading this STEP file ran out of memory.",
                      "fix": "Export a simpler version of it."})
    except ImportError as e:
        _write(work, {"ok": False, "kind": "unavailable", "reason": "Opening STEP files is not set up on this Mac yet, because the "
                      "design tools it needs are not installed.", "detail": str(e)[:200]})
    except BaseException as e:                              # noqa: BLE001  every failure is reported, none escapes
        _write(work, {"ok": False, "kind": "crash",
                      "reason": "Something unexpected stopped the work on this file, and nothing was saved.",
                      "detail": "".join(traceback.format_exception_only(type(e), e))[:600]})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
