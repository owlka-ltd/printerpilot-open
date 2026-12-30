"""Where the colours of a split-painted triangle are: the geometry behind Bambu's ``paint_color`` string.

``model_import._decode_paint`` reads the string and keeps only the LEAF STATES, in order. That is all a stretch or an area
report needs. Cutting a hole through the triangle needs more: which part of the triangle each leaf is. This module is that
second half, built on the same tree (the same nibbles, read the same way) and checked against ``_decode_paint`` on every call.

THE TREE. A node is either a leaf (a colour) or a split into 2, 3 or 4 children. The geometry below is how a split cuts a
triangle ``(v0, v1, v2)``; ``a, b, c`` are midpoints of the sides ``v0v1``, ``v1v2``, ``v2v0``:

  * 4 children (all three sides split):  (v0,a,c)  (a,v1,b)  (b,v2,c)  (a,b,c), listed in the string in the order
    centre, v2-corner, v1-corner, v0-corner.
  * 3 children (two sides split) and 2 children (one side split): the side that is split is chosen by the node's "special
    side" number. The vertices are first turned so that the split sides sit in a fixed place, then divided as the code says.

HOW THIS WAS ESTABLISHED, AND HOW FAR IT IS TRUSTED. The Bambu / PrusaSlicer source that writes these strings is not on this
machine. The geometry was therefore read OUT of a real file, not out of the slicer: the real Pocket Cat has 13,507 split-
painted triangles, and the choices below are the ones under which the colour on one side of a shared edge agrees with the colour
the neighbour puts in the same place, far more often than under any alternative tried: counting only the places where a
changed convention moves a colour, the chosen layout agrees with the neighbour 87% to 98% of the time and each alternative 3%
to 15% (pinned in tests/test_cad_hole_split_paint.py, which needs the real file). The centre child of a 4-way split has no edge
on a neighbour, so it rests on a weaker measure (leaves inside one triangle of the same colour: 75.6% against 62.8%). TWO
things were NOT decided by the data, and this module therefore REFUSES them instead of guessing:

  * a 2-way split one of whose halves is itself split (44 of the 13,507 triangles in that file): which way round the half's
    own corners run could not be told apart, so which child is which is not known;
  * anything deeper than ``MAX_DEPTH`` or a string that does not parse.

Nothing here was compared against Bambu Studio's own picture of the triangle; that comparison was not available.
"""
from __future__ import annotations

from . import model_import as mi

SCALE = 1 << 14          # barycentric weights are integers summing to SCALE, so every midpoint down to depth 13 is exact
MAX_DEPTH = 12           # the importer's own limit

Point = tuple[int, int, int]                # barycentric weights (w0, w1, w2), summing to SCALE
Leaf = tuple[tuple[Point, Point, Point], int]


class PaintUnresolved(Exception):
    """The colour layout of this triangle cannot be worked out with certainty. ``reason`` is one plain sentence."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _mid(p: Point, q: Point) -> Point:
    return ((p[0] + q[0]) // 2, (p[1] + q[1]) // 2, (p[2] + q[2]) // 2)


def _tree(code: str):
    """The nibble stream as a tree: ``("L", state)`` or ``("S", sides, special_side, [children in string order])``."""
    nibbles = [int(c, 16) for c in reversed(code)]            # ValueError on a non-hex character
    pos = 0

    def node(depth: int):
        nonlocal pos
        if pos >= len(nibbles) or depth > MAX_DEPTH:
            raise ValueError(code)
        n = nibbles[pos]
        pos += 1
        sides = n & 3
        if sides == 0:
            state = n >> 2
            if state == 3:
                if pos >= len(nibbles):
                    raise ValueError(code)
                state = 3 + nibbles[pos]
                pos += 1
            return ("L", state)
        return ("S", sides, n >> 2, [node(depth + 1) for _ in range(sides + 1)])
    t = node(0)
    if pos != len(nibbles):
        raise ValueError(code)
    return t


# which child of the geometric division each string-order child is (see the module docstring)
_ORDER_4 = (3, 2, 1, 0)
_ORDER_2 = (1, 0)
_ORDER_3 = (0, 1, 2)
_TURN_3 = (2, 1, 1)         # each 3-way child's corners are listed starting this many places on
_TURN_4 = (0, 0, 0, 0)      # likewise for the 4-way children


def _rot(t: tuple, r: int) -> tuple:
    return tuple(t[(r + i) % 3] for i in range(3))


def paint_leaves(code: str) -> list[Leaf]:
    """The leaves of ``code`` as ``((p0, p1, p2), state)``: the corners of each leaf in barycentric weights of the whole
    triangle, in the order ``model_import._decode_paint`` lists the states. Raises ``PaintUnresolved``."""
    try:
        tree = _tree(code)
    except ValueError:
        raise PaintUnresolved("its colour data could not be read") from None
    out: list[Leaf] = []

    def go(node, v: tuple[Point, Point, Point]) -> None:
        if node[0] == "L":
            out.append((v, node[1]))
            return
        _, sides, special, children = node
        if sides == 3:
            a, b, c = _mid(v[0], v[1]), _mid(v[1], v[2]), _mid(v[2], v[0])
            kids = [_rot(k, r) for k, r in zip([(v[0], a, c), (a, v[1], b), (b, v[2], c), (a, b, c)], _TURN_4)]
            order = _ORDER_4
        elif sides == 1:
            if any(ch[0] == "S" for ch in children):
                raise PaintUnresolved("it is split in two and one of the halves is split again, and which way round the half "
                                      "lies could not be established")
            w = _rot(v, special)
            m = _mid(w[1], w[2])
            kids = [(w[0], w[1], m), (m, w[2], w[0])]
            order = _ORDER_2
        else:
            w = _rot(v, (special + 2) % 3)
            a, b = _mid(w[0], w[1]), _mid(w[1], w[2])
            kids = [_rot(k, r) for k, r in zip([(w[0], a, w[2]), (a, b, w[2]), (a, w[1], b)], _TURN_3)]
            order = _ORDER_3
        for slot, ch in zip(order, children):
            go(ch, kids[slot])
    go(tree, ((SCALE, 0, 0), (0, SCALE, 0), (0, 0, SCALE)))
    if tuple(s for _, s in out) != mi._decode_paint(code):
        raise PaintUnresolved("its colours came out in a different order from the importer's reading")
    return out


def _strictly_inside(p: Point, q: Point, z: Point) -> bool:
    """Is ``z`` on the segment p-q, and neither end? (Exact: the weights are integers.)"""
    if z == p or z == q:
        return False
    if (q[0] - p[0]) * (z[1] - p[1]) - (q[1] - p[1]) * (z[0] - p[0]) != 0:
        return False
    d = (z[0] - p[0]) * (q[0] - p[0]) + (z[1] - p[1]) * (q[1] - p[1])
    return 0 < d < (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2


def redrawn_leaves(code: str) -> list[Leaf]:
    """``paint_leaves`` with every T-junction inside the triangle closed. A split-painted triangle's leaves do NOT meet
    corner to corner: a leaf split further puts a point in the middle of the side of a leaf that was not (measured: about half
    of the real file's trees have one). A mesh needs every edge to be shared whole, so a leaf with a point on its side is cut
    into triangles from that point to its far corner; each piece keeps the leaf's colour. The pieces' union is the leaf."""
    leaves = paint_leaves(code)
    verts = {p for tri, _ in leaves for p in tri}
    out: list[Leaf] = []
    for tri, st in leaves:
        pieces = [tri]
        for e in range(3):
            u, v = tri[e], tri[(e + 1) % 3]
            between = [z for z in verts if _strictly_inside(u, v, z)]
            if not between:
                continue
            between.sort(key=lambda z: (z[0] - u[0]) ** 2 + (z[1] - u[1]) ** 2)
            chain = [u] + between + [v]
            for pj, pt in enumerate(pieces):
                hit = next((r for r in range(3) if pt[r] == u and pt[(r + 1) % 3] == v), None)
                if hit is not None:
                    w = pt[(hit + 2) % 3]
                    pieces[pj:pj + 1] = [(chain[i], chain[i + 1], w) for i in range(len(chain) - 1)]
                    break
        out.extend((pc, st) for pc in pieces)
    return out


def leaf_area_shares(code: str) -> list[tuple[int, float]]:
    """``[(state, share of the triangle's area)]`` for every leaf. The shares add to 1."""
    res = []
    for (p, q, r), st in paint_leaves(code):
        cross = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        res.append((st, abs(cross)))
    tot = sum(a for _, a in res)
    return [(s, a / tot) for s, a in res]
