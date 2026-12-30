"""A hole through hand-painted geometry (cad/model_paint.py + the split-paint path in cad/model_hole.py).

THE QUESTION. Bambu stores a hand-painted triangle as a tree of colour regions inside it. A hole that crosses one has to cut
those regions along the hole's walls and keep each piece's colour. Before this, ``cut_hole`` refused; the real Pocket Cat has
13,507 such triangles, so on real downloads it mostly refused.

WHAT IS PROVED, AND BY WHAT.
  * the CUT MACHINERY (cutting regions, closing the cracks it leaves, keeping the surface watertight, keeping the colours) is
    proved on synthetic cubes against an INDEPENDENT accountant (split_paint_helpers.py: its own polygon clipper, its own prism
    planes) - colour by colour, to 1e-6 mm2;
  * the GEOMETRY of the paint tree (which part of the triangle each leaf is) was inferred from the real file, not read from
    the slicer. It is pinned here against that file by how well colours agree across shared edges. Without the file the
    inferred layout is only pinned against itself, which the tests below say plainly.
The real-file tests skip, saying why, where PocketCat.3mf is absent (it is 22 MB, a zip, and deliberately not in git).
"""
from __future__ import annotations

import math
import os
import random
import re
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("numpy", reason="the CAD kernel's Python packages are not installed (Windows: slice W7)")

from printerpilot_hub.cad import model_hole as mh
from printerpilot_hub.cad import model_import as mi
from printerpilot_hub.cad import model_paint as mp_
from printerpilot_hub.cad.model_edit import ModelEditError, save_3mf, scale_part
from printerpilot_hub.cad.model_hole import cut_hole
from printerpilot_hub.cad.model_import import load_model
from printerpilot_hub.cad.model_paint import SCALE, PaintUnresolved, paint_leaves, redrawn_leaves
from split_paint_helpers import L, S, enc, inside_prism_areas, prism_planes, random_tree, state_areas
from test_cad_model_hole import _box, _rep, _write

REAL_KITTY = Path("/Users/alex/code/pp-models/pocketcat/PocketCat.3mf")
#: THE REAL-KITTY TESTS RUN IN A PROCESS OF THEIR OWN. The model is 1.5 million triangles and these tests hold it, its cut and its saved
#: copy at once: about 1.2 GB on their own. A full hub run reaches this file already carrying about 1 GB from the thousands of tests
#: before it, and a watcher on the user's Mac stops any Python process over 2,000 MB, so the whole run was killed here, three times that
#: day, with no result at all. So in an ordinary run they are skipped where they stand and
#: `test_the_real_kitty_tests_pass_in_a_process_of_their_own` runs them in a fresh pytest, which fails, naming them, if any do.
IN_OWN_PROCESS = os.environ.get("PP_REAL_KITTY_OWN_PROCESS") == "1"
needs_real_kitty = pytest.mark.skipif(
    not REAL_KITTY.is_file() or not IN_OWN_PROCESS,
    reason=(f"the real Pocket Cat keychain is not at {REAL_KITTY} (a 22 MB 3MF, a zip git cannot delta, kept out of git on purpose)"
            if not REAL_KITTY.is_file() else
            "run in a process of its own by test_the_real_kitty_tests_pass_in_a_process_of_their_own"))


@pytest.mark.skipif(IN_OWN_PROCESS or not REAL_KITTY.is_file(),
                    reason="this IS the own process" if IN_OWN_PROCESS else f"the real Pocket Cat keychain is not at {REAL_KITTY}")
def test_the_real_kitty_tests_pass_in_a_process_of_their_own():
    """Every @needs_real_kitty test in this file, run in a fresh pytest so the model's memory is not stacked on the rest of the
    run's. It must run them (not skip them) and they must all pass."""
    import subprocess
    import sys
    env = dict(os.environ, PP_REAL_KITTY_OWN_PROCESS="1")
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs", __file__],
                       cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=1800)
    tail = (r.stdout + r.stderr)[-4000:]
    assert r.returncode == 0, "the real-kitty tests failed in their own process:\n" + tail
    skipped = [ln for ln in r.stdout.splitlines() if ln.startswith("SKIPPED") and "this IS the own process" not in ln]
    assert not skipped, "real-kitty tests were skipped, not run, in their own process:\n" + "\n".join(skipped)


def _leaf_states(tree):
    if tree[0] == "L":
        return [tree[1]]
    return [s for c in tree[2] for s in _leaf_states(c)]


def _painted_cube(tmp_path, rng, name, faces=("z0",), prob=0.8, other=0.0, n=4, size=20.0, item="", trees=None):
    """A cube whose triangles on ``faces`` are (mostly) split-painted with random trees. -> (model, per-triangle paint text)."""
    v, t, face = _box(0, 0, 0, size, size, size, n)
    pc = []
    for f in face:
        if (f in faces and rng.random() < prob) or (rng.random() < other):
            pc.append(enc(trees(rng) if trees else random_tree(rng)))
        else:
            pc.append("")
    p = tmp_path / name
    _write(p, [(v, t, pc)], item=item)
    return load_model(p), pc


def _wall_area(shape, size, depth, rot=0.0):
    sides = 6 if shape == "hex" else 96
    R = size / math.sqrt(3) if shape == "hex" else size / 2
    return sides * 2 * R * math.sin(math.pi / sides) * depth + 0.5 * sides * R * R * math.sin(2 * math.pi / sides)


def _conserved(before, result, planes, wall_area, tol=1e-6):
    """Every colour's area after = before - what the hole took out + the walls and floor (which take ``wall_state``)."""
    B, A = state_areas(before), state_areas(result.model)
    I = inside_prism_areas(before, 0, planes)
    worst = 0.0
    for s in set(A) | set(B) | set(I):
        expect = B.get(s, 0.0) - I.get(s, 0.0) + (wall_area if s == result.wall_state else 0.0)
        worst = max(worst, abs(A.get(s, 0.0) - expect))
    assert worst < tol, f"colour areas are not conserved (worst {worst}): before {B}, inside {I}, after {A}, wall state {result.wall_state}"
    return B, A, I


# ------------------------------------------------------------------------------------------ the paint string
def test_the_test_encoder_agrees_with_the_importers_reading():
    rng = random.Random(1)
    for _ in range(300):
        tree = random_tree(rng, depth=4, allow_nested_two_way=True)
        assert mi._decode_paint(enc(tree)) == tuple(_leaf_states(tree))


def test_the_codes_in_the_existing_tests_are_what_the_encoder_makes():
    assert enc(S(0, L(2), L(0))) == "081" and mi._decode_paint("081") == (2, 0)


# ------------------------------------------------------------------------------------------ where a leaf is
def _area2(tri):
    p, q, r = tri
    return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])


def test_the_leaves_tile_the_triangle_exactly_and_keep_its_winding():
    rng = random.Random(2)
    for _ in range(300):
        tree = random_tree(rng, depth=4)
        code = enc(tree)
        leaves = paint_leaves(code)
        assert tuple(s for _, s in leaves) == mi._decode_paint(code)
        assert sum(_area2(tri) for tri, _ in leaves) == SCALE * SCALE            # the whole triangle, no gap and no overlap in total
        assert all(_area2(tri) > 0 for tri, _ in leaves)                         # same winding as the triangle, never flipped or flat
        for _ in range(20):                                                      # and each point of it is in exactly one leaf
            a, b = rng.randrange(1, SCALE), rng.randrange(1, SCALE)
            if a + b >= SCALE:
                a, b = SCALE - a, SCALE - b
            pt = (SCALE - a - b, a, b)
            inside = 0
            for (p, q, r), _s in leaves:
                d = [(q[0] - p[0]) * (pt[1] - p[1]) - (q[1] - p[1]) * (pt[0] - p[0]),
                     (r[0] - q[0]) * (pt[1] - q[1]) - (r[1] - q[1]) * (pt[0] - q[0]),
                     (p[0] - r[0]) * (pt[1] - r[1]) - (p[1] - r[1]) * (pt[0] - r[0])]
                inside += all(x >= 0 for x in d)
            assert inside >= 1


def test_the_inferred_layout_for_the_simple_cases():
    """The conventions, spelled out. They are INFERRED from the real file (see test_the_layout_matches_the_real_file...), so
    this pins the inference, it does not prove the slicer agrees."""
    v0, v1, v2 = (SCALE, 0, 0), (0, SCALE, 0), (0, 0, SCALE)
    h = SCALE // 2
    m12 = (0, h, h)
    # one side split (special side 0): the side v1-v2 is cut; the first colour in the string lies on the v2 side
    assert paint_leaves(enc(S(0, L(2), L(0)))) == [((m12, v2, v0), 2), ((v0, v1, m12), 0)]
    # all three sides split: the string lists centre, v2 corner, v1 corner, v0 corner
    a, b, c = (h, h, 0), (0, h, h), (h, 0, h)
    assert [s for _, s in paint_leaves(enc(S(0, L(1), L(2), L(3), L(4))))] == [1, 2, 3, 4]
    assert paint_leaves(enc(S(0, L(1), L(2), L(3), L(4)))) == [((a, b, c), 1), ((b, v2, c), 2), ((a, v1, b), 3), ((v0, a, c), 4)]


def test_leaf_area_shares_are_real_areas_that_add_to_one():
    shares = mp_.leaf_area_shares(enc(S(0, S(0, L(1), L(1), L(1), L(1)), L(2), L(2), L(2))))
    assert sum(a for _, a in shares) == pytest.approx(1.0)
    by = {}
    for st, a in shares:
        by[st] = by.get(st, 0.0) + a
    assert by == pytest.approx({1: 0.25, 2: 0.75})
    assert mp_.leaf_area_shares(enc(S(1, L(2), L(0)))) == pytest.approx([(2, 0.5), (0, 0.5)])


def test_a_two_way_split_whose_half_is_split_again_is_not_guessed():
    code = enc(S(0, S(0, L(1), L(2)), L(0)))
    with pytest.raises(PaintUnresolved, match="halves"):
        paint_leaves(code)
    with pytest.raises(PaintUnresolved, match="halves"):
        redrawn_leaves(code)


def test_redrawn_leaves_close_every_t_junction_and_change_no_colour_area():
    rng = random.Random(3)
    fanned = 0
    for _ in range(300):
        code = enc(random_tree(rng, depth=4))
        raw, red = paint_leaves(code), redrawn_leaves(code)
        fanned += len(red) > len(raw)
        verts = {p for tri, _ in red for p in tri}
        for tri, _s in red:
            assert _area2(tri) > 0
            for e in range(3):
                assert not any(mp_._strictly_inside(tri[e], tri[(e + 1) % 3], z) for z in verts), "a vertex lies inside an edge"
        by = lambda ls: {s: sum(_area2(t) for t, x in ls if x == s) for s in {x for _, x in ls}}
        assert by(raw) == by(red)
    assert fanned > 20                                                           # the generator does make T-junctions; the test saw them


# ------------------------------------------------------------------------------------------ the layout against the real file
@pytest.fixture(scope="module")
def real_kitty():
    return load_model(REAL_KITTY)


class _EdgeEvidence:
    """For sampled split-painted triangles of the real file, the colour they put along each edge they share with a neighbour,
    and the colour the neighbour puts there, at 32 points along the edge. Those are two readings of one physical place, so
    where they agree the layout put the right colour in the right place. A convention is tested by CHANGING it and looking only
    at the places where the change moved a colour: whichever convention is right agrees with the neighbour there, and a wrong
    one agrees only by luck."""
    K = 32

    def __init__(self, model, every):
        self.mesh = model.parts[0].mesh
        mesh, tr = self.mesh, self.mesh.triangles
        self.sample = sorted(mesh.split_paint)[::every]
        want = set()
        for t in self.sample:
            a, b, c = tr[3 * t], tr[3 * t + 1], tr[3 * t + 2]
            for u, v in ((a, b), (b, c), (c, a)):
                want.add((min(u, v), max(u, v)))
        self.owners: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
        for t in range(mesh.n_triangles):
            a, b, c = tr[3 * t], tr[3 * t + 1], tr[3 * t + 2]
            for u, v in ((a, b), (b, c), (c, a)):
                k = (min(u, v), max(u, v))
                if k in want:
                    self.owners.setdefault(k, []).append((t, u, v))

    def _along(self, t, u, v, key):
        mesh, tr, K = self.mesh, self.mesh.triangles, self.K
        if mesh.paint[t] != 255:
            return [mesh.paint[t]] * K
        corners = (tr[3 * t], tr[3 * t + 1], tr[3 * t + 2])
        iu, iv = corners.index(u), corners.index(v)
        k3 = 3 - iu - iv
        out = [None] * K
        for tri, st in paint_leaves(mesh.split_code[t]):
            on = sorted(p[iv] for p in tri if p[k3] == 0)
            if len(on) == 2 and on[0] != on[1]:
                lo, hi = on[0] / SCALE, on[1] / SCALE
                if u != key[0]:
                    lo, hi = 1 - hi, 1 - lo
                for k in range(K):
                    if lo <= (k + .5) / K <= hi:
                        out[k] = st
        return out

    def readings(self):
        res = {}
        sample = set(self.sample)
        for key, lst in self.owners.items():
            if len(lst) != 2:
                continue
            for idx in (0, 1):
                t, u, v = lst[idx]
                if t not in sample:
                    continue
                o = lst[1 - idx]
                try:
                    res[(key, t)] = (self._along(t, u, v, key), self._along(o[0], o[1], o[2], key))
                except PaintUnresolved:
                    continue
        return res


def _differential(evidence, base, other):
    """-> (places where the two conventions put different colours, how often the base agrees with the neighbour there, how often
    the other does)."""
    n = ab = ao = 0
    for k, (A, B) in base.items():
        A2 = other[k][0]
        for i in range(evidence.K):
            if A[i] != A2[i] and A[i] is not None and A2[i] is not None and B[i] is not None:
                n += 1
                ab += A[i] == B[i]
                ao += A2[i] == B[i]
    return n, ab, ao


@pytest.fixture(scope="module")
def edge_evidence(real_kitty):
    ev = _EdgeEvidence(real_kitty, every=10)
    return ev, ev.readings()


@needs_real_kitty
def test_the_layout_agrees_with_the_neighbours_where_every_alternative_does_not(edge_evidence, monkeypatch):
    """The layout is INFERRED from the real file, so this is the evidence for it. On 1,350 of the file's split-painted triangles,
    for each single convention changed, only the places where the change moved a colour are counted: the chosen layout agrees
    with the colour across the shared edge at least 85% of the time there and every alternative at most 20%. (Measured when
    it was chosen, over all 13,507: 87% to 98% against 3% to 15%.)"""
    ev, base = edge_evidence
    assert sum(len(v[0]) for v in base.values()) > 100000
    for name, alt in (("_ORDER_4", (0, 1, 2, 3)), ("_ORDER_4", (3, 2, 0, 1)), ("_ORDER_2", (0, 1)), ("_ORDER_3", (1, 0, 2)),
                      ("_ORDER_3", (2, 0, 1)), ("_TURN_3", (0, 0, 0)), ("_TURN_3", (1, 1, 1)), ("_TURN_3", (2, 2, 2)),
                      ("_TURN_3", (2, 1, 0)), ("_TURN_4", (1, 0, 0, 0)), ("_TURN_4", (0, 1, 0, 0)), ("_TURN_4", (0, 0, 1, 0))):
        with monkeypatch.context() as mc:
            mc.setattr(mp_, name, alt)
            other = ev.readings()
        n, ab, ao = _differential(ev, base, other)
        assert n > 300, f"{name}={alt} moved only {n} places, too few to say anything"
        assert ab / n >= 0.85 and ao / n <= 0.20, f"{name}={alt}: chosen agrees {ab}/{n}, alternative {ao}/{n}"


def _interior_agreement(mesh, every=3):
    """Of leaf pairs inside one triangle that share a whole edge, the fraction that are the same colour. Paint is laid down in
    blobs, so a layout that puts leaves in the wrong places scatters colours and lowers it. (This is the only evidence for the
    4-way split's CENTRE child, whose edges are all inside the triangle and so never meet a neighbour.)"""
    eq = adj = 0
    for t in sorted(mesh.split_paint)[::every]:
        try:
            leaves = paint_leaves(mesh.split_code[t])
        except PaintUnresolved:
            continue
        sets = [(set(tri), st) for tri, st in leaves]
        for i in range(len(sets)):
            for j in range(i + 1, len(sets)):
                if len(sets[i][0] & sets[j][0]) == 2:
                    adj += 1
                    eq += sets[i][1] == sets[j][1]
    return eq / adj


@needs_real_kitty
def test_the_centre_child_of_a_four_way_split_is_the_one_that_keeps_colours_together(real_kitty, monkeypatch):
    mesh = real_kitty.parts[0].mesh
    base = _interior_agreement(mesh)
    assert base > 0.72                                                            # measured 75.6% over a sample of 4,500
    for turn in ((0, 0, 0, 1), (0, 0, 0, 2)):
        with monkeypatch.context() as mc:
            mc.setattr(mp_, "_TURN_4", turn)
            assert _interior_agreement(mesh) < base - 0.08                        # measured 62.8% and 62.9%


@needs_real_kitty
def test_every_split_painted_triangle_in_the_real_file_is_laid_out_or_named_unresolved(real_kitty):
    mesh = real_kitty.parts[0].mesh
    unresolved = 0
    for t, code in mesh.split_code.items():
        try:
            leaves = paint_leaves(code)
        except PaintUnresolved:
            unresolved += 1
            continue
        assert tuple(s for _, s in leaves) == mesh.split_paint[t]
    assert len(mesh.split_code) == len(mesh.split_paint) == 13507
    assert unresolved == 44                                                      # the two-way splits with a split half, 44 of 13,507


# ------------------------------------------------------------------------------------------ the cut: colour is conserved
@pytest.mark.parametrize("seed", range(14))
def test_a_hole_through_split_painted_faces_conserves_every_colour(tmp_path, seed):
    rng = random.Random(seed)
    m, _ = _painted_cube(tmp_path, rng, f"s{seed}.3mf", faces=("z0",), other=0.1)
    size, at, depth = rng.uniform(3, 8), (rng.uniform(7, 13), rng.uniform(7, 13)), rng.uniform(2, 8)
    shape, rot = rng.choice(["hex", "round"]), rng.choice([0.0, 17.0, 30.0])
    r = cut_hole(m, 1, "z", at=at, shape=shape, size_mm=size, depth_mm=depth, rotation_deg=rot, frame="object")
    assert r.warnings and "redrawn" in r.warnings[0]                              # it really went through split-painted triangles
    assert _rep(r.model, "object")["all_watertight"]
    _conserved(m, r, prism_planes(2, at, size, shape, rot, depth, 1.0), _wall_area(shape, size, depth))


@pytest.mark.parametrize("axis,direction", [("x", "+"), ("x", "-"), ("y", "+"), ("y", "-"), ("z", "+"), ("z", "-")])
def test_every_axis_and_direction(tmp_path, axis, direction):
    rng = random.Random(7)
    m, _ = _painted_cube(tmp_path, rng, "ax.3mf", faces=("x0", "x1", "y0", "y1", "z0", "z1"), prob=0.9)
    a = "xyz".index(axis)
    r = cut_hole(m, 1, axis, at=(10, 10), shape="hex", size_mm=6.0, depth_mm=7.0, direction=direction, frame="object")
    assert r.warnings and _rep(r.model, "object")["all_watertight"]
    end = 7.0 if direction == "+" else 13.0
    _conserved(m, r, prism_planes(a, (10, 10), 6.0, "hex", 0.0, end, 1.0 if direction == "+" else -1.0), _wall_area("hex", 6.0, 7.0))


def test_the_old_refusal_case_now_cuts_and_keeps_the_halves(tmp_path):
    """A whole face of '081' (half extruder 2, half unpainted) was REFUSED before. Now the hole is cut, and the colours are where
    they were."""
    m, _ = _painted_cube(tmp_path, random.Random(0), "081.3mf", faces=("z0",), prob=1.0, trees=lambda rng: S(0, L(2), L(0)))
    assert len(m.parts[0].mesh.split_paint) == 32
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)
    assert _rep(r.model, "object")["all_watertight"] and r.wall_state in (0, 2)
    _conserved(m, r, prism_planes(2, (10, 10), 6.0, "hex", 0.0, 5.0, 1.0), _wall_area("hex", 6.0, 5.0))


def test_a_wholly_removed_split_triangle_shares_its_area_by_the_real_leaf_areas(tmp_path):
    """The wall takes the colour covering most of what was cut away. The triangles well inside the hole are split-painted with
    three quarters state 2 and one quarter state 1; the ones well inside are not redrawn (nothing puts a point on their edges), so each
    is removed WHOLE and shared out by its leaves. By leaf COUNT that is 3 of 7 for state 2, which would not win against the
    unpainted ring round them; by area it is 3 of 4, which does."""
    tree = S(0, S(0, L(1), L(1), L(1), L(1)), L(2), L(2), L(2))
    v, t, face = _box(0, 0, 0, 20, 20, 20, 16)
    pc = []
    for f, (a, b, c) in zip(face, t):
        cx = sum(v[i][0] for i in (a, b, c)) / 3
        cy = sum(v[i][1] for i in (a, b, c)) / 3
        pc.append(enc(tree) if f == "z0" and math.hypot(cx - 10, cy - 10) < 5.5 else "")
    p = tmp_path / "shares.3mf"
    _write(p, [(v, t, pc)])
    m = load_model(p)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="round", size_mm=14.0, depth_mm=4.0)
    assert not any(x == 255 for x in r.model.parts[0].mesh.paint)                 # every painted triangle was removed or redrawn
    I = inside_prism_areas(m, 0, prism_planes(2, (10, 10), 14.0, "round", 0.0, 4.0, 1.0))
    assert I[2] > I[0] > I[1] * 1.5                                               # exact: state 2 beats the unpainted ring; by leaf count it would not
    assert r.wall_state == 2


def test_untouched_triangles_keep_their_paint_byte_for_byte_and_the_count_adds_up(tmp_path):
    rng = random.Random(11)
    m, pc = _painted_cube(tmp_path, rng, "bytes.3mf", faces=("z0", "x1"), prob=0.9, other=0.2)
    before = m.parts[0].mesh
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)
    after = r.model.parts[0].mesh
    kept_split = 0
    for t2 in range(after.n_triangles):
        o = after.origin[t2]
        if o < 0:
            continue
        assert after.paint[t2] == before.paint[o]                                 # the same paint STATE (or 255) as the triangle it grew from
        if after.paint[t2] == 255:
            assert after.split_code[t2] == before.split_code[o] == pc[o] and after.split_paint[t2] == before.split_paint[o]
            kept_split += 1
    redrawn = int(re.match(r"(\d+)", r.warnings[0]).group(1))
    survivors = {after.origin[t2] for t2 in range(after.n_triangles) if after.origin[t2] >= 0}
    gone = [t for t in before.split_paint if t not in survivors]
    # every input split triangle is exactly one of: kept whole, or gone (wholly inside the hole, or redrawn into pieces)
    assert kept_split + len(gone) == len(before.split_paint)
    assert 0 < redrawn <= len(gone)


def test_the_saved_file_carries_the_same_paint_text_for_every_untouched_triangle(tmp_path):
    rng = random.Random(12)
    m, pc = _painted_cube(tmp_path, rng, "save.3mf", faces=("z0",), prob=0.9, other=0.2)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)
    out = tmp_path / "save_out.3mf"
    save_3mf(r, out)
    xml = zipfile.ZipFile(out).read("3D/3dmodel.model").decode()
    saved = re.findall(r'<triangle v1="\d+" v2="\d+" v3="\d+"(?: paint_color="([^"]*)")?\s*/>', xml)
    mesh = r.model.parts[0].mesh
    assert len(saved) == mesh.n_triangles
    for t2, text in enumerate(saved):
        o = mesh.origin[t2]
        if o >= 0:
            assert text == pc[o]                                                 # byte for byte, split or not
    back = load_model(out)
    bm = back.parts[0].mesh
    assert bm.paint == mesh.paint and bm.split_paint == mesh.split_paint and bm.split_code == mesh.split_code
    assert _rep(back, "object")["all_watertight"]
    assert _rep(back, "object")["parts"][0]["colours_used"] == _rep(r.model, "object")["parts"][0]["colours_used"]


def test_neighbours_that_must_match_are_redrawn_too_and_the_surface_stays_closed(tmp_path):
    """Redrawing a triangle puts points on its edges. A split-painted neighbour has to be redrawn to meet them; a plain one is
    just cut. With the whole face split-painted, more triangles are redrawn than the hole crosses."""
    tree = S(0, L(1), L(2), L(1), L(2))
    m, _ = _painted_cube(tmp_path, random.Random(0), "casc.3mf", faces=("z0",), prob=1.0, trees=lambda rng: tree)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="round", size_mm=3.0, depth_mm=4.0)
    n_redrawn = int(re.match(r"(\d+)", r.warnings[0]).group(1))
    assert n_redrawn > 4 and _rep(r.model, "object")["all_watertight"]
    _conserved(m, r, prism_planes(2, (10, 10), 3.0, "round", 0.0, 4.0, 1.0), _wall_area("round", 3.0, 4.0))


def test_the_cap_on_how_much_may_be_redrawn_refuses_in_plain_english_and_changes_nothing(tmp_path, monkeypatch):
    tree = S(0, L(1), L(2), L(1), L(2))
    m, _ = _painted_cube(tmp_path, random.Random(0), "cap.3mf", faces=("z0",), prob=1.0, trees=lambda rng: tree)
    monkeypatch.setattr(mh, "MAX_REDRAWN", 3)
    before = bytes(m.parts[0].mesh.triangles), bytes(m.parts[0].mesh.paint)
    with pytest.raises(ModelEditError, match="too large to redraw.*limit of this tool, not a fault in your file"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)
    assert (bytes(m.parts[0].mesh.triangles), bytes(m.parts[0].mesh.paint)) == before


def test_an_unplaceable_triangle_in_the_way_refuses_naming_the_case_and_one_out_of_the_way_does_not_matter(tmp_path):
    nested = S(0, S(0, L(1), L(2)), L(0))
    v, t, face = _box(0, 0, 0, 20, 20, 20, 4)
    pc = [enc(nested) if (f == "z0" and tri[0] % 2 == 0) else "" for f, tri in zip(face, t)]
    p = tmp_path / "nested.3mf"
    _write(p, [(v, t, pc)])
    m = load_model(p)
    with pytest.raises(ModelEditError, match="halves.*wrong colour is worse than no hole.*limit of this tool"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)
    # the same triangles, but the hole goes in at the far face, where nothing is painted: nothing to place, so it cuts
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0, direction="-")
    assert _rep(r.model, "object")["all_watertight"] and not r.warnings


def test_a_mesh_with_no_record_of_its_paint_text_is_refused_not_guessed(tmp_path):
    m, _ = _painted_cube(tmp_path, random.Random(0), "norec.3mf", faces=("z0",), prob=1.0, trees=lambda rng: S(0, L(2), L(0)))
    m.parts[0].mesh.split_code.clear()
    with pytest.raises(ModelEditError, match="did not record"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)


def test_a_cut_plane_through_a_point_the_redraw_made_does_not_leave_a_sliver(tmp_path):
    """Faces are 5 mm cells; the hexagon is 5 mm across flats centred on (10, 10), so its flats are at y = 7.5 and 12.5: exactly
    through the midpoints the redraw puts on the cell edges. Two vertices in one place would make a flat triangle."""
    tree = S(0, L(1), L(2), L(1), L(2))
    m, _ = _painted_cube(tmp_path, random.Random(0), "mid.3mf", faces=("z0",), prob=1.0, trees=lambda rng: tree)
    r = cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=5.0, depth_mm=4.0)
    assert _rep(r.model, "object")["all_watertight"]
    p = r.model.parts[0]
    pts = p.world_points("object")
    tr = p.mesh.triangles
    for t in range(p.mesh.n_triangles):
        a, b, c = (pts[tr[3 * t + k]] for k in range(3))
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        cr = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        assert math.sqrt(sum(x * x for x in cr)) > 1e-9, "a flat triangle"
    _conserved(m, r, prism_planes(2, (10, 10), 5.0, "hex", 0.0, 4.0, 1.0), _wall_area("hex", 5.0, 4.0))


# ------------------------------------------------------------------------------------------ composition
def test_it_composes_with_scale_part(tmp_path):
    rng = random.Random(21)
    m, _ = _painted_cube(tmp_path, rng, "comp.3mf", faces=("z0", "z1", "x0"), prob=0.8)
    st = scale_part(m, 1, "z", factor=1.5, zone="uniform")
    r = cut_hole(st, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=12.0, frame="object")
    assert r.warnings and r.original is m and _rep(r.model, "object")["all_watertight"]
    _conserved(st.model, r, prism_planes(2, (10, 10), 6.0, "hex", 0.0, 12.0, 1.0), _wall_area("hex", 6.0, 12.0))
    assert len(r.model.parts[0].mesh.split_code) == len(r.model.parts[0].mesh.split_paint)     # scale_part kept the paint text


def test_two_holes_one_after_the_other_through_the_same_painted_face(tmp_path):
    rng = random.Random(22)
    m, _ = _painted_cube(tmp_path, rng, "two.3mf", faces=("z0",), prob=0.9)
    r1 = cut_hole(m, 1, "z", at=(6, 6), shape="hex", size_mm=4.0, depth_mm=5.0, frame="object")
    r2 = cut_hole(r1, 1, "z", at=(14, 14), shape="round", size_mm=5.0, depth_mm=4.0, frame="object")
    assert r2.original is m and _rep(r2.model, "object")["all_watertight"]
    B2 = state_areas(r1.model)
    A2 = state_areas(r2.model)
    I2 = inside_prism_areas(r1.model, 0, prism_planes(2, (14, 14), 5.0, "round", 0.0, 4.0, 1.0))
    for s in set(A2) | set(B2):
        expect = B2.get(s, 0) - I2.get(s, 0) + (_wall_area("round", 5.0, 4.0) if s == r2.wall_state else 0)
        assert abs(A2.get(s, 0) - expect) < 1e-6
    out = tmp_path / "two_out.3mf"
    save_3mf(r2, out)
    assert _rep(load_model(out), "object")["all_watertight"]


# ------------------------------------------------------------------------------------------ a half-turned build item
def test_a_model_placed_with_a_half_turn_is_cut_like_the_same_model_unturned(tmp_path):
    """The real Pocket Cat sits on the plate at -0.583 x -0.583 x +0.583: a half turn about z, not a mirror. The hole verb
    used to refuse any negative scale, so it refused the Kitty outright."""
    rng = random.Random(31)
    m0, _ = _painted_cube(tmp_path, rng, "up.3mf", faces=("z0", "y0", "y1"), prob=0.9)
    item = ' transform="-1 0 0 0 -1 0 0 0 1 20 20 0"'                                  # x -> 20 - x, y -> 20 - y
    rng = random.Random(31)
    m1, _ = _painted_cube(tmp_path, rng, "turned.3mf", faces=("z0", "y0", "y1"), prob=0.9, item=item)
    a = cut_hole(m0, 1, "z", at=(13.0, 8.0), shape="hex", size_mm=6.0, depth_mm=5.0)          # plate mm
    b = cut_hole(m1, 1, "z", at=(7.0, 12.0), shape="hex", size_mm=6.0, depth_mm=5.0)          # the same place, seen from the plate
    assert (b.entry_plate_mm, b.end_plate_mm, b.depth_plate_mm) == pytest.approx((0.0, 5.0, 5.0))
    assert b.centre_plate_mm == pytest.approx((7.0, 12.0))
    assert b.removed_triangles == a.removed_triangles and b.added_triangles == a.added_triangles and b.wall_state == a.wall_state
    assert state_areas(b.model) == pytest.approx(state_areas(a.model), abs=1e-9)
    # along a turned axis, plate '+' enters from the plate's LOW side, which is the object's high side
    c = cut_hole(m1, 1, "y", at=(10.0, 10.0), shape="hex", size_mm=6.0, depth_mm=5.0, direction="+")
    assert (c.entry_plate_mm, c.end_plate_mm, c.depth_plate_mm) == pytest.approx((0.0, 5.0, 5.0))
    assert c.warnings and _rep(c.model)["all_watertight"]
    d = cut_hole(m1, 1, "y", at=(10.0, 10.0), shape="hex", size_mm=6.0, end_mm=5.0, direction="+")
    assert d.removed_triangles == c.removed_triangles
    assert _rep(c.model)["parts"][0]["volume_plate_mm3"] == pytest.approx(8000.0 - math.sqrt(3) / 2 * 36 * 5.0, abs=5e-3)


def test_a_single_mirror_is_still_refused(tmp_path):
    m, _ = _painted_cube(tmp_path, random.Random(0), "mirror.3mf", faces=("z0",), item=' transform="-1 0 0 0 1 0 0 0 1 20 0 0"')
    with pytest.raises(ModelEditError, match="mirrored"):
        cut_hole(m, 1, "z", at=(10, 10), shape="hex", size_mm=6.0, depth_mm=5.0)


# ------------------------------------------------------------------------------------------ the real Pocket Cat
KITTY_TRI = 550420                  # a split-painted triangle facing -y on the pink body; the hole is centred on it
KITTY_NESTED_TRI = 1256876          # a triangle whose colours are a two-way split with a split half: must refuse


@pytest.fixture(scope="module")
def kitty_hole(real_kitty):
    p = real_kitty.parts[0]
    mesh, pts = p.mesh, p.world_points("plate")
    i, j, k = mesh.triangles[3 * KITTY_TRI:3 * KITTY_TRI + 3]
    c = [sum(pts[q][d] for q in (i, j, k)) / 3 for d in range(3)]
    r = cut_hole(real_kitty, 1, "y", at=(c[0], c[2]), shape="hex", size_mm=2.0, depth_mm=2.0, direction="+")
    return c, r


@needs_real_kitty
def test_a_hole_through_painted_hello_kitty_cuts_and_stays_watertight(real_kitty, kitty_hole):
    c, r = kitty_hole
    rep = r.report()
    assert rep["all_watertight"] and rep["parts"][0]["watertight"]
    assert r.warnings and r.warnings[0].startswith("25 split-painted triangle(s) were redrawn")
    assert (r.entry_plate_mm, r.end_plate_mm) == pytest.approx((c[1], c[1] + 2.0), abs=0.2)
    assert r.depth_plate_mm == pytest.approx(2.0)
    assert [q["name"] for q in rep["parts"]] == [q["name"] for q in real_kitty.report()["parts"]]      # the other part, the key ring, survives
    assert rep["parts"][1]["triangles"] == real_kitty.parts[1].mesh.n_triangles


@needs_real_kitty
def test_hello_kitty_colours_before_and_after_are_accounted_for_exactly(real_kitty, kitty_hole):
    """Every colour but the wall's is conserved to 1e-6 mm2 against an independent clip of the original; the wall's gains what
    the walls and floor are. Numbers are object-frame mm2 (the Kitty is drawn 1/0.5833 times larger than it prints)."""
    c, r = kitty_hole
    p = real_kitty.parts[0]
    it = p.item
    toobj = lambda i, v: (v - it[9 + i]) / it[3 * i + i]
    size_obj = 2.0 / abs(it[0])
    planes = prism_planes(1, (toobj(0, c[0]), toobj(2, c[2])), size_obj, "hex", 0.0, toobj(1, r.end_plate_mm), -1.0)    # plate '+' on a turned y is object '-'
    B, A = state_areas(real_kitty), state_areas(r.model)
    I = inside_prism_areas(real_kitty, 0, planes)
    ws = r.wall_state
    assert ws == 4
    for s in set(A) | set(B):
        if s != ws:
            assert A.get(s, 0.0) == pytest.approx(B.get(s, 0.0) - I.get(s, 0.0), abs=1e-6), s
    wall = A[ws] - B[ws] + I[ws]
    assert 0 < wall < 200                                                         # the walls and floor of a 2 mm hole, 2 mm deep, in object mm2
    # the colour counts the app shows (report): the same four filaments before and after
    cb, ca = real_kitty.report()["parts"][0]["colours_used"], r.report()["parts"][0]["colours_used"]
    assert set(cb) == set(ca) == {"1", "2", "3", "4"}
    assert ca["2"] == cb["2"] and ca["3"] == cb["3"]                              # the yellow and the black are untouched
    assert ca["1"]["triangles"] < cb["1"]["triangles"] and ca["4"]["triangles"] < cb["4"]["triangles"]


@needs_real_kitty
def test_hello_kitty_untouched_split_triangles_keep_their_paint_byte_for_byte_in_the_saved_file(real_kitty, kitty_hole, tmp_path):
    _, r = kitty_hole
    out = tmp_path / "kitty_hole.3mf"
    save_3mf(r, out)
    nm = r.model.parts[0].mesh
    om = real_kitty.parts[0].mesh
    kept = [t for t in range(nm.n_triangles) if nm.origin[t] >= 0 and nm.paint[t] == 255]
    assert len(kept) == 13442 and len(om.split_paint) == 13507                    # 65 gone: 25 redrawn and 40 inside the hole
    for t in kept:
        assert nm.split_code[t] == om.split_code[nm.origin[t]]
    back = load_model(out)
    bm = back.parts[0].mesh
    assert bm.paint == nm.paint and bm.split_paint == nm.split_paint and bm.split_code == nm.split_code
    assert back.report()["all_watertight"]
    with zipfile.ZipFile(REAL_KITTY) as a, zipfile.ZipFile(out) as b:
        assert a.namelist() == b.namelist()
        assert b.read("Metadata/project_settings.config") == a.read("Metadata/project_settings.config")


@needs_real_kitty
def test_a_hole_on_hello_kittys_unplaceable_triangle_refuses_naming_the_case(real_kitty):
    p = real_kitty.parts[0]
    mesh, pts = p.mesh, p.world_points("plate")
    assert mesh.split_code[KITTY_NESTED_TRI] and KITTY_NESTED_TRI in mesh.split_paint
    i, j, k = mesh.triangles[3 * KITTY_NESTED_TRI:3 * KITTY_NESTED_TRI + 3]
    c = [sum(pts[q][d] for q in (i, j, k)) / 3 for d in range(3)]
    with pytest.raises(ModelEditError, match="halves.*wrong colour is worse than no hole"):
        cut_hole(real_kitty, 1, "y", at=(c[0], c[2]), shape="hex", size_mm=2.0, depth_mm=2.0, direction="-")
