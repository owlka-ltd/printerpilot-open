"""Union closed meshes into one, inside the CAD kernel. RUN AS A SCRIPT in a child process, never imported by the hub.

    python kernel.py request.json response.json

WHY A CHILD PROCESS. The kernel is C++ underneath: a bad boolean can take the whole process down, and it holds the
interpreter lock for as long as it works. Either would freeze every printer's live status if it ran inside the hub
(the same reasoning as ``cad/worker.py``). A crash here costs one fix request, and the caller says so.

WHY THIS KERNEL. Triangle-mesh booleans are not in the hub's requirements (no numpy, no trimesh); the CAD kernel is
already a hub dependency for the design engine, and it fuses solids built from the file's own triangles.

REQUEST  {"bodies": [{"id": "...", "meshes": [{"v": [[x,y,z],...], "f": [[a,b,c],...]}, ...]}]}
RESPONSE {"ok": true, "bodies": [{"id": "...", "ok": true, "solids_in": n, "solids_out": m, "volume_in": a,
          "volume_out": b, "v": [...], "f": [...]} | {"id": "...", "ok": false, "error": "..."}]}

Each mesh must close up into a watertight shell; one that does not makes its body fail (``ok: false``) rather than be
guessed at. Nothing here reads or writes any file but the two it is handed.
"""
from __future__ import annotations

import json
import os
import sys

SEW_TOLERANCE = 1e-5


def _cast(kind: str, shape):
    """Downcast a generic shape. The binding spells this ``TopoDS.Shell`` in some builds and ``TopoDS.Shell_s`` in others."""
    from OCP.TopoDS import TopoDS
    fn = getattr(TopoDS, kind + "_s", None) or getattr(TopoDS, kind)
    return fn(shape)


def _build(meshes: list[dict]):
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeSolid,
                                    BRepBuilderAPI_Sewing)
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer

    def volume(shape) -> float:
        g = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, g)
        return g.Mass()

    solids = []
    for n, m in enumerate(meshes):
        V, F = m["v"], m["f"]
        sew = BRepBuilderAPI_Sewing(SEW_TOLERANCE)
        for a, b, c in F:
            poly = BRepBuilderAPI_MakePolygon(gp_Pnt(*V[a]), gp_Pnt(*V[b]), gp_Pnt(*V[c]), True)
            if not poly.IsDone():
                continue                                    # a triangle with no area
            face = BRepBuilderAPI_MakeFace(poly.Wire())
            if face.IsDone():
                sew.Add(face.Face())
        sew.Perform()
        ex = TopExp_Explorer(sew.SewedShape(), TopAbs_SHELL)
        if not ex.More():
            raise ValueError(f"piece {n} would not close into a solid")
        shell = _cast('Shell', ex.Current())
        if sew.NbFreeEdges() or sew.NbMultipleEdges():
            raise ValueError(f"piece {n} has open or doubled edges, so it is not a closed solid")
        solid = BRepBuilderAPI_MakeSolid(shell).Solid()
        if volume(solid) < 0:
            solid = _cast('Solid', solid.Reversed())
        if not BRepCheck_Analyzer(solid).IsValid() or volume(solid) <= 0:
            raise ValueError(f"piece {n} is not a sound solid")
        solids.append(solid)
    return solids, volume


def _union(solids):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.collections import List_TopoDS_Shape
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    if len(solids) == 1:
        return solids[0]
    args, tools = List_TopoDS_Shape(), List_TopoDS_Shape()
    args.Append(solids[0])
    for s in solids[1:]:
        tools.Append(s)
    fuse = BRepAlgoAPI_Fuse()
    fuse.SetArguments(args)
    fuse.SetTools(tools)
    fuse.Build()
    if not fuse.IsDone():
        raise ValueError("the kernel could not fuse the pieces")
    unify = ShapeUpgrade_UnifySameDomain(fuse.Shape(), True, True, True)
    unify.Build()
    return unify.Shape()


def _count_solids(shape) -> int:
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    n, ex = 0, TopExp_Explorer(shape, TopAbs_SOLID)
    while ex.More():
        n += 1
        ex.Next()
    return n


def _triangles(shape) -> tuple[list[list[float]], list[list[int]]]:
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    BRepMesh_IncrementalMesh(shape, 0.01, False, 0.3, True)
    verts: list[list[float]] = []
    index: dict[tuple[float, float, float], int] = {}
    faces: list[list[int]] = []

    def vid(p) -> int:
        k = (round(p.X(), 7), round(p.Y(), 7), round(p.Z(), 7))
        i = index.get(k)
        if i is None:
            i = index[k] = len(verts)
            verts.append([k[0], k[1], k[2]])
        return i

    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        face = _cast('Face', ex.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is not None:
            tr = loc.Transformation()
            pts = [tri.Node(i).Transformed(tr) for i in range(1, tri.NbNodes() + 1)]
            flip = face.Orientation() == TopAbs_REVERSED
            for i in range(1, tri.NbTriangles() + 1):
                a, b, c = tri.Triangle(i).Get()
                ids = [vid(pts[a - 1]), vid(pts[b - 1]), vid(pts[c - 1])]
                if len(set(ids)) == 3:
                    faces.append([ids[0], ids[2], ids[1]] if flip else ids)
        ex.Next()
    return verts, faces


def run(request: dict) -> dict:
    out = []
    for body in request["bodies"]:
        try:
            solids, volume = _build(body["meshes"])
            vol_in = sum(volume(s) for s in solids)
            shape = _union(solids)
            v, f = _triangles(shape)
            out.append({"id": body["id"], "ok": True, "solids_in": len(solids), "solids_out": _count_solids(shape),
                        "volume_in": vol_in, "volume_out": volume(shape), "v": v, "f": f})
        except Exception as e:          # noqa: BLE001 -- the kernel raises many types; every one means "this body failed"
            out.append({"id": body["id"], "ok": False, "error": f"{type(e).__name__}: {e}"[:300]})
    return {"ok": True, "bodies": out}


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: kernel.py request.json response.json", file=sys.stderr)
        return 2
    with open(argv[1]) as fh:
        request = json.load(fh)
    # The kernel prints warnings straight to C-level stdout; the answer goes to a file, so they cannot be mistaken for it.
    response = run(request)
    tmp = argv[2] + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(response, fh)
    os.replace(tmp, argv[2])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
