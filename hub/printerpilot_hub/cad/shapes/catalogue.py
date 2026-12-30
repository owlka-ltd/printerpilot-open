"""The catalogue, assembled. Pure data: importing this never loads the kernel.

THE STRUCTURE, and why it is this one. Dozens of shapes in one list is a wall, so the library is ten categories, ordered
for someone who has never used CAD:

  1. Basic solids          the primitives every CAD tool opens with (box, cylinder, sphere, cone, torus, pyramid, ...)
  2. Draw your own         sketch-based starts: an outline, a smooth outline, a line, or a profile to spin
  3. Flat shapes           2D outlines stood up to a thickness (star, heart, arrow, slot, ...): the "extrude a profile" start
  4. Polyhedra and gems    the five-solids family and cut stones
  5. Vases and bowls       profiles spun round an axis: the "revolve a profile" start
  6. Containers            trays, planters, mugs and the lids that fit them
  7. Everyday and decorative   tags, signs, dice, hooks, stands, rings, cookie cutters
  8. Mechanical parts      gears, threaded fasteners, brackets, bearings seats, hinges, motor mounts: parametric common parts
  9. Electronics and enclosures   project boxes, vents, grommets, battery holders
 10. Bars and rails        structural sections (angle, T, channel, I beam, T-slot)

Each entry's parameters carry units, ranges and defaults, and its builder lives in ``build_*.py``.
"""
from __future__ import annotations

from . import defs_basic, defs_flat, defs_home, defs_mech, defs_round, defs_sketch
from .model import Catalogue, Category

CATEGORIES = [
    Category("basic", "Basic solids", "Blocks, balls, cones, pipes: where most things start.", "cube"),
    Category("sketch", "Draw your own", "Sketch an outline, a line or a profile with your finger.", "pencil.and.scribble"),
    Category("flat", "Flat shapes", "Outlines stood up into a plate: stars, hearts, arrows, ovals.", "star"),
    Category("polyhedra", "Polyhedra and gems", "Dice shapes and cut stones.", "diamond"),
    Category("turned", "Vases and bowls", "Smooth round shapes, spun on a lathe.", "cup.and.saucer"),
    Category("containers", "Containers", "Trays, planters, mugs and the lids that fit them.", "tray"),
    Category("household", "Everyday and decorative", "Tags, signs, dice, hooks, stands, rings and cutters.", "house"),
    Category("mechanical", "Mechanical parts", "Gears, bolts and nuts, brackets, bearings, hinges and motor mounts.", "gearshape.2"),
    Category("enclosures", "Electronics and enclosures", "Project boxes, vents, grommets and battery holders.", "cpu"),
    Category("sections", "Bars and rails", "Angle, T, channel and I bars, and T-slot rail.", "rectangle.split.3x1"),
]

CATALOGUE = Catalogue(CATEGORIES, [*defs_basic.SHAPES, *defs_sketch.SHAPES, *defs_flat.SHAPES, *defs_basic.POLY_SHAPES,
                                   *defs_round.SHAPES, *defs_round.CONTAINER_SHAPES, *defs_home.SHAPES,
                                   *defs_mech.SHAPES, *defs_home.ENCLOSURE_SHAPES, *defs_flat.SECTION_SHAPES])
