"""Helpers for the split-paint hole tests (test_cad_hole_split_paint.py): a paint-string ENCODER, random paint trees, and an
INDEPENDENT colour accountant.

The accountant exists so that "the paint survived the cut" is checked by arithmetic that does not run through the code under
test: it clips the INPUT model's coloured regions against the hole's prism with its own Sutherland-Hodgman polygon clipper and
adds up area per colour, then the test compares that with what the cut left. It does share one thing with the code under test,
``model_paint.paint_leaves`` (where a leaf lies in its triangle). That geometry is not what the cut machinery adds, and it is
checked on its own, against the real file, in test_cad_hole_split_paint.py.
"""
from __future__ import annotations

import math
import random

import numpy as np

from printerpilot_hub.cad.model_paint import SCALE, PaintUnresolved, paint_leaves


# ------------------------------------------------------------------------------------------------ paint strings
def L(state: int):
    return ("L", state)


def S(special: int, *children):
    return ("S", special, list(children))


def enc(tree) -> str:
    """Bambu's paint_color text for a tree: nodes in pre-order as hex nibbles, the whole string written BACKWARDS."""
    out: list[str] = []

    def w(n):
        if n[0] == "L":
            st = n[1]
            if st < 3:
                out.append(format(st << 2, "x"))
            else:
                out.append("c"); out.append(format(st - 3, "x"))
        else:
            _, sp, ch = n
            out.append(format((sp << 2) | (len(ch) - 1), "x"))
            for c in ch:
                w(c)
    w(tree)
    return "".join(out)[::-1].upper()


def random_tree(rng: random.Random, depth: int = 3, allow_nested_two_way: bool = False, states=(0, 1, 2, 3, 5)):
    if depth == 0 or rng.random() < 0.3:
        return L(rng.choice(states))
    sides = rng.choice((1, 2, 3, 3))
    sp = 0 if sides == 3 else rng.randrange(3)
    kids = []
    for _ in range(sides + 1):
        if sides == 1 and not allow_nested_two_way:
            kids.append(L(rng.choice(states)))
        else:
            kids.append(random_tree(rng, depth - 1, allow_nested_two_way, states))
    return S(sp, *kids)


# ------------------------------------------------------------------------------------------------ the accountant
def _tri_area(p, q, r) -> float:
    ux, uy, uz = q[0] - p[0], q[1] - p[1], q[2] - p[2]
    vx, vy, vz = r[0] - p[0], r[1] - p[1], r[2] - p[2]
    cx, cy, cz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    return 0.5 * math.sqrt(cx * cx + cy * cy + cz * cz)


def _poly_area(poly) -> float:
    return sum(_tri_area(poly[0], poly[i], poly[i + 1]) for i in range(1, len(poly) - 1))


def state_areas(model, part_index: int = 0) -> dict[int, float]:
    """Surface area per colour state of one part, in the object frame, EXACT for split-painted triangles (by leaf geometry)."""
    p = model.parts[part_index]
    mesh = p.mesh
    V = np.array(p.world_points("object"), dtype=float)
    T = np.frombuffer(mesh.triangles, dtype=np.uint32).reshape(-1, 3).astype(np.int64)
    A = 0.5 * np.linalg.norm(np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), axis=1)
    paint = np.frombuffer(mesh.paint, dtype=np.uint8)
    res: dict[int, float] = {}
    for st in np.unique(paint):
        if st != 255:
            res[int(st)] = float(A[paint == st].sum())
    for t in mesh.split_paint:
        try:
            leaves = paint_leaves(mesh.split_code[t])
        except PaintUnresolved:                       # a triangle the cut never touches (it refuses): equal shares, as the report does
            for st in mesh.split_paint[t]:
                res[st] = res.get(st, 0.0) + A[t] / len(mesh.split_paint[t])
            continue
        tot = sum(abs((q[0] - p0[0]) * (r[1] - p0[1]) - (q[1] - p0[1]) * (r[0] - p0[0])) for (p0, q, r), _ in leaves)
        for (p0, q, r), st in leaves:
            share = abs((q[0] - p0[0]) * (r[1] - p0[1]) - (q[1] - p0[1]) * (r[0] - p0[0])) / tot
            res[st] = res.get(st, 0.0) + A[t] * share
    return res


def prism_planes(axis: int, centre: tuple[float, float], size: float, shape: str, rotation_deg: float, end: float, dirsign: float):
    """Half-spaces (n, off) with the inside n.x <= off, derived from the documented hole shape, not from model_hole."""
    b, c = [i for i in range(3) if i != axis]
    sides = 6 if shape == "hex" else 96
    R = size / math.sqrt(3.0) if shape == "hex" else size / 2.0
    apothem = R * math.cos(math.pi / sides)
    planes = []
    for j in range(sides):
        phi = math.radians(rotation_deg) + (j + 0.5) * 2 * math.pi / sides
        n = [0.0, 0.0, 0.0]
        n[b], n[c] = math.cos(phi), math.sin(phi)
        planes.append((tuple(n), n[b] * centre[0] + n[c] * centre[1] + apothem))
    ne = [0.0, 0.0, 0.0]
    ne[axis] = dirsign
    planes.append((tuple(ne), dirsign * end))
    return planes


def _clip(poly, n, off):
    out = []
    for i in range(len(poly)):
        p, q = poly[i], poly[(i + 1) % len(poly)]
        dp = n[0] * p[0] + n[1] * p[1] + n[2] * p[2] - off
        dq = n[0] * q[0] + n[1] * q[1] + n[2] * q[2] - off
        if dp <= 0:
            out.append(p)
        if (dp < 0 < dq) or (dq < 0 < dp):
            s = dp / (dp - dq)
            out.append(tuple(p[k] + s * (q[k] - p[k]) for k in range(3)))
    return out


def inside_prism_areas(model, part_index: int, planes) -> dict[int, float]:
    """Area per colour state of the INPUT model's surface that lies inside the prism (its side planes and its end plane)."""
    p = model.parts[part_index]
    mesh = p.mesh
    V = np.array(p.world_points("object"), dtype=float)
    res: dict[int, float] = {}
    # a box round the prism's side planes would do; clipping every triangle against every plane is slow, so first drop any
    # triangle that is wholly outside one plane
    T = np.frombuffer(mesh.triangles, dtype=np.uint32).reshape(-1, 3).astype(np.int64)
    keep = np.ones(len(T), dtype=bool)
    for (n, off) in planes:
        d = V @ np.array(n) - off
        keep &= ~((d[T[:, 0]] > 1e-9) & (d[T[:, 1]] > 1e-9) & (d[T[:, 2]] > 1e-9))
    for t in np.nonzero(keep)[0]:
        i, j, k = (int(x) for x in T[t])
        pts = [tuple(V[i]), tuple(V[j]), tuple(V[k])]
        st = int(mesh.paint[t])
        regions = []
        if st == 255:
            try:
                lv = paint_leaves(mesh.split_code[int(t)])
            except PaintUnresolved:                   # wholly inside the prism or the cut would have refused; equal shares
                lv = [(((SCALE, 0, 0), (0, SCALE, 0), (0, 0, SCALE)), s_) for s_ in mesh.split_paint[int(t)]]
                lv = [(w, s_) for w, s_ in lv]
                share = 1.0 / len(lv)
                poly = pts
                for (n, off) in planes:
                    poly = _clip(poly, n, off)
                    if len(poly) < 3:
                        break
                if len(poly) >= 3:
                    for _, s_ in lv:
                        res[s_] = res.get(s_, 0.0) + _poly_area(poly) * share
                continue
            for (p0, q, r), s_ in lv:
                regions.append(([tuple(sum(w[m] / SCALE * pts[m][d] for m in range(3)) for d in range(3)) for w in (p0, q, r)], s_))
        else:
            regions.append((pts, st))
        for poly, s_ in regions:
            for (n, off) in planes:
                poly = _clip(poly, n, off)
                if len(poly) < 3:
                    break
            if len(poly) >= 3:
                res[s_] = res.get(s_, 0.0) + _poly_area(poly)
    return res
