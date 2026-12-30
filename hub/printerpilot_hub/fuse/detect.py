"""Does this model fall apart along lines the designer never drew?

THE FAULT (measured, a MakerWorld Blocky paddle keychain printed four times on a Snapmaker U1, every copy snapped in a
child's hands). The model is 32 separate pixel meshes standing edge to edge. A sliced layer held 152 separate islands
across four swords, and the pieces sit 0.24 to 0.47 mm apart (printed size): the designer's "touching" is a hair short of
touching. Two extrusions laid side by side with no overlap peel apart, so the toy broke along the pixels.

THE SIGNAL. Inside ONE colour body, pieces that touch or nearly touch (within ``REACH_MM`` of each other) WITHOUT sinking
into each other. A piece that overlaps its neighbour is already fused by the slicer and is not counted. A body whose
largest chain of such neighbours holds ``MIN_CLUSTER`` or more pieces is at risk. One or two pieces meeting is how an
ordinary two-part model looks; six or more in a chain is a mosaic.

WHY NOT THE OTHER SIGNALS. Piece count alone flags every model with many parts (a chess set, a model with eyes and a
mouth). A bounding-box overlap test flags the paddle's diamonds against nothing: their boxes overlap a great deal while
the diamonds do not. A sliced-layer island count is the right PROOF (``verify``) but needs the slicer, which a quick
"will this be fragile" question should not.

SIDE BY SIDE ONLY. Two pieces stacked one on the other are bonded by the layer below over their whole area; the fault
is pieces standing side by side in the SAME layer, so a pair must share at least ``MIN_SHARED_HEIGHT_MM`` of height.

THRESHOLD. ``REACH_MM`` is 0.5: about one nozzle width, the widest gap two perimeters can bridge when the outline is
nudged outwards. Pieces further apart than that are separate on purpose and are not touched.

WHAT THIS DOES NOT CLAIM. It reads the model, not the print: "at risk" means "this is the shape that snapped for us",
not "it will break". Pieces that are meant to be separate but sit within 0.5 mm of each other (an assembly drawn
closed up) would be flagged too, which is why the answer is an OFFER with the evidence attached, never a silent change.

THREAT MODEL: ordinary files and ordinary mistakes; a bounded amount of work per file.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import contact
from .pieces import Layout, ObjectPieces, Piece

REACH_MM = 0.5
MIN_SHARED_HEIGHT_MM = 0.1        # two pieces must stand side by side over at least this much height to share a layer
STEP_MM = 0.12
MIN_CLUSTER = 6
MAX_PIECES_PER_BODY = 400          # past this the pairwise measurement is not worth running; reported as not measured
BUDGET_S = 90.0                    # wall time for one whole file; past it the rest is reported as not measured


@dataclass
class BodyFinding:
    body: str
    pieces: int
    seam_pairs: int = 0
    largest_cluster: int = 0       # pieces in the biggest chain of seam-neighbours
    clusters: int = 0
    gap_min_mm: float | None = None
    gap_max_mm: float | None = None
    painted: int = 0               # pieces whose colour lives in their triangles: never rebuilt
    measured: bool = True
    why_not: str = ""
    at_risk: bool = False
    seams: list[tuple[int, int, float]] = field(default_factory=list)      # (piece index, piece index, gap in OBJECT units)

    def to_dict(self) -> dict[str, Any]:
        return {"body": self.body, "pieces": self.pieces, "seam_pairs": self.seam_pairs,
                "largest_cluster": self.largest_cluster, "clusters": self.clusters,
                "gap_min_mm": self.gap_min_mm, "gap_max_mm": self.gap_max_mm, "painted_pieces": self.painted,
                "measured": self.measured, "why_not": self.why_not, "at_risk": self.at_risk}


@dataclass
class ObjectFinding:
    object_id: str
    name: str
    same_as: list[str]             # ids of other objects with identical pieces (answered once, reported together)
    pieces: int                    # printable pieces
    bodies: list[BodyFinding]
    at_risk: bool

    def to_dict(self) -> dict[str, Any]:
        return {"object_id": self.object_id, "name": self.name, "same_as": self.same_as, "pieces": self.pieces,
                "at_risk": self.at_risk, "bodies": [b.to_dict() for b in self.bodies]}


@dataclass
class Report:
    objects: list[ObjectFinding]
    measured_all: bool
    at_risk: bool

    def to_dict(self) -> dict[str, Any]:
        return {"at_risk": self.at_risk, "measured_all": self.measured_all, "objects": [o.to_dict() for o in self.objects]}


def signature(o: ObjectPieces) -> tuple:
    """Two objects with the same signature are the same model placed twice (the paddle file has four separate objects,
    each with its own copy of 35 components). Rounded so a float wobble does not make copies look different, and IN ORDER, because the fix is written back by
    piece position."""
    return (round(o.mm_per_unit, 6), tuple(
        (p.body, p.printable, len(p.tris), tuple(round(c, 4) for c in p.bbox[0] + p.bbox[1])) for p in o.pieces))


def _clusters(n: int, edges: list[tuple[int, int]]) -> list[int]:
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in edges:
        parent[find(a)] = find(b)
    sizes: dict[int, int] = {}
    for i in {x for e in edges for x in e}:
        sizes[find(i)] = sizes.get(find(i), 0) + 1
    return sorted(sizes.values(), reverse=True)


def analyse_object(o: ObjectPieces, deadline: float | None = None) -> list[BodyFinding]:
    reach = REACH_MM / o.mm_per_unit
    step = STEP_MM / o.mm_per_unit
    by_body: dict[str, list[Piece]] = {}
    for p in o.pieces:
        if p.printable:
            by_body.setdefault(p.body, []).append(p)
    out: list[BodyFinding] = []
    for body, ps in by_body.items():
        f = BodyFinding(body, len(ps), painted=sum(1 for p in ps if p.painted))
        out.append(f)
        if len(ps) < MIN_CLUSTER:
            continue                      # too few pieces to be a mosaic; not worth the measuring
        if len(ps) > MAX_PIECES_PER_BODY:
            f.measured, f.why_not = False, f"it has {len(ps)} pieces, more than the {MAX_PIECES_PER_BODY} I measure"
            continue
        edges: list[tuple[int, int]] = []
        gaps: list[float] = []
        try:
            for i in range(len(ps)):
                for j in range(i + 1, len(ps)):
                    if deadline is not None and time.monotonic() > deadline:
                        raise TimeoutError
                    shared = min(ps[i].bbox[1][2], ps[j].bbox[1][2]) - max(ps[i].bbox[0][2], ps[j].bbox[0][2])
                    if shared * o.mm_per_unit < MIN_SHARED_HEIGHT_MM:
                        continue          # one sits on the other: layers bond to the layer below over their whole area
                    g = contact.gap(ps[i], ps[j], reach, step)
                    if g is None or contact.overlaps(ps[i], ps[j]):
                        continue          # apart, or already sunk into each other (the slicer fuses those itself)
                    edges.append((i, j))
                    gaps.append(g * o.mm_per_unit)
                    f.seams.append((ps[i].index, ps[j].index, g))
        except contact.TooHeavy:
            f.measured, f.why_not = False, "two of its pieces have too much surface in contact to measure"
            continue
        except TimeoutError:
            f.measured, f.why_not = False, "it took longer to measure than I allow"
            continue
        sizes = _clusters(len(ps), edges)
        f.seam_pairs, f.clusters = len(edges), len(sizes)
        f.largest_cluster = sizes[0] if sizes else 0
        if gaps:
            f.gap_min_mm, f.gap_max_mm = round(min(gaps), 3), round(max(gaps), 3)
        f.at_risk = f.largest_cluster >= MIN_CLUSTER
    return out


def inspect(layout: Layout, *, budget_s: float = BUDGET_S, progress: Callable[[str], None] | None = None) -> Report:
    deadline = time.monotonic() + budget_s
    groups: dict[tuple, list[ObjectPieces]] = {}
    for o in layout.objects:
        groups.setdefault(signature(o), []).append(o)
    findings: list[ObjectFinding] = []
    for objs in groups.values():
        first = objs[0]
        if progress:
            progress(f"measuring {first.name or first.id}")
        bodies = analyse_object(first, deadline)
        findings.append(ObjectFinding(first.id, first.name, [x.id for x in objs[1:]],
                                      sum(1 for p in first.pieces if p.printable), bodies,
                                      any(b.at_risk for b in bodies)))
    return Report(findings, all(b.measured for f in findings for b in f.bodies), any(f.at_risk for f in findings))


def inspect_file(path: str, **kw: Any) -> Report:
    from .pieces import read_layout
    return inspect(read_layout(path), **kw)
