"""Every design the generator can offer is BUILT and checked, so it cannot offer one the checker fails.

The generator chooses from arithmetic estimates and never sees a solid. Before this file nothing built the space, which
is how two families of unprintable designs got through: hex pots beside a tray (a vertex-welding fault in the checker
that reported 'open edges' on sound parts at particular sizes) and the diagonal layout with a finger scoop (the scoop
cut the tray loose, 2 pieces).

pot+tray is swept exhaustively on every run. The full brief (3,240 points) and pot+slot (1,944) are a fixed stride
sample by default, because each point is a build and a measurement; set PRINTERPILOT_CAD_FULL_SWEEP=1 to build them all.
"""
import os

import cad_helpers as H
from printerpilot_hub.cad import checks, options as O

H.require_inprocess_kernel(module_level=True)
from printerpilot_hub.cad import builder, schema     # noqa: E402

A1 = (256.0, 256.0, 256.0)
BED = checks.Bed(256, 256, 256, "A1")
FULL = os.environ.get("PRINTERPILOT_CAD_FULL_SWEEP") == "1"


def sweep(brief_doc, stride):
    b = O.parse_brief(brief_doc)
    cands = O.score([O.Candidate(a, *O.build_doc(b, a, "t")) for a in O.space() if O._relevant(b, a)], b, A1)
    picked = cands if FULL or stride == 1 else cands[::stride]
    bad = []
    for c in picked:
        shape = builder.build(schema.parse(c.doc)).shape
        ev = checks.evaluate(builder.measure(shape, 1.2), BED)
        fails = [(x["check"], x["sentence"]) for x in ev["checks"] if x["status"] != checks.PASS and x["check"] != "overhang"]
        if not ev["ready"] or fails:
            bad.append((c.axes, fails))
    return len(picked), len(cands), bad


def test_every_pot_and_tray_design_builds_and_is_ready():
    n, total, bad = sweep({"pen_pot": {"pens": 3, "pen_diameter_mm": 8}, "note_tray": {"width_mm": 76, "depth_mm": 76}}, 1)
    assert n == total and total > 150
    assert not bad, f"{len(bad)} of {n} fail, first: {bad[0]}"


def test_the_full_desk_tidy_space_builds_and_is_ready():
    n, total, bad = sweep(H.DESK_BRIEF, 25)
    assert n > 100 and not bad, f"{len(bad)} of {n} fail, first: {bad[:2]}"


def test_every_pot_and_slot_design_builds_and_is_ready():
    n, total, bad = sweep({"pen_pot": {"pens": 8}, "document_slot": {"paper": "A4"}}, 25)
    assert n > 30 and not bad, f"{len(bad)} of {n} fail, first: {bad[:2]}"


def test_the_two_families_that_failed_stay_covered_by_name():
    """The strided sample might miss them; these are the exact shapes that failed before."""
    hexd = {"layout": "row", "mirror": "left", "pot_shape": "hex", "cells": 2, "pot_height": "medium",
            "holder_height": "medium", "wall": "standard", "plinth": False, "scoop": False}
    diag = {**hexd, "layout": "diagonal", "pot_shape": "round", "scoop": True}
    for brief_doc, axes in (({"pen_pot": {"pens": 3, "pen_diameter_mm": 8}, "note_tray": {"width_mm": 76, "depth_mm": 76}}, hexd),
                            (H.DESK_BRIEF, diag), (H.DESK_BRIEF, {**diag, "cells": 2, "pot_shape": "hex"})):
        b = O.parse_brief(brief_doc)
        doc, _ = O.build_doc(b, axes, "t")
        m = builder.measure(builder.build(schema.parse(doc)).shape, 1.2)
        assert m["solids"] == 1 and m["mesh"]["open_edges"] == 0, axes


def test_every_diagonal_design_with_a_scoop_is_one_piece():
    """The family that failed on every point: a rounded tray touching the slot only at a corner, and a scoop cut in the
    wall that joined them. Cheap enough (36 builds) to run in full every time."""
    b = O.parse_brief(H.DESK_BRIEF)
    pts = [a for a in O.space() if O._relevant(b, a) and a["layout"] == "diagonal" and a["scoop"]
           and a["pot_height"] == "medium" and a["holder_height"] == "medium"]
    assert len(pts) == 36
    for a in pts:
        doc, _ = O.build_doc(b, a, "t")
        m = builder.measure(builder.build(schema.parse(doc)).shape, 1.2)
        assert m["solids"] == 1 and m["mesh"]["open_edges"] == 0, a
