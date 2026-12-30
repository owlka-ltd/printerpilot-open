"""Sketch-based starts: the customer draws the points, the hub builds the solid. Declarations only (see model.py).

A drawing is a list of points in millimetres: [across, back] from the middle of the sketch. The app's sketch pad makes
them by tapping and dragging; any other client can send the same list. The points are checked here, in pure Python,
before the kernel is asked to build anything, because an outline that crosses itself is the one drawing mistake that
a finger makes all the time and the kernel reports badly."""
from __future__ import annotations

import math

from .model import B, N, P, Shape, fmt

SKETCH = "sketch"
MIN_AREA_MM2 = 1.0


def _area(pts) -> float:
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts))) / 2.0


def _orient(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a, b, c) -> bool:
    return min(a[0], b[0]) - 1e-9 <= c[0] <= max(a[0], b[0]) + 1e-9 and min(a[1], b[1]) - 1e-9 <= c[1] <= max(a[1], b[1]) + 1e-9


def segments_cross(a, b, c, d) -> bool:
    """Do segments ab and cd touch or cross anywhere?"""
    o1, o2, o3, o4 = _orient(a, b, c), _orient(a, b, d), _orient(c, d, a), _orient(c, d, b)
    if ((o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0)) and o1 != 0 and o2 != 0 and o3 != 0 and o4 != 0:
        return True
    return ((o1 == 0 and _on_segment(a, b, c)) or (o2 == 0 and _on_segment(a, b, d))
            or (o3 == 0 and _on_segment(c, d, a)) or (o4 == 0 and _on_segment(c, d, b)))


def outline_problem(pts, closed: bool = True) -> str | None:
    """A plain sentence if the drawn outline cannot be a solid, else None."""
    n = len(pts)
    for i in range(n):
        j = (i + 1) % n
        if (closed or j != 0) and math.dist(pts[i], pts[j]) < 0.2:
            return f"points {i + 1} and {j + 1} are in the same place. Move one of them."
    segs = n if closed else n - 1
    for i in range(segs):
        for j in range(i + 1, segs):
            if closed and (j == i + 1 or (i == 0 and j == segs - 1)):
                continue                                            # neighbours share a point by design
            if not closed and j == i + 1:
                continue
            if segments_cross(pts[i], pts[(i + 1) % n], pts[j], pts[(j + 1) % n]):
                return (f"the line from point {i + 1} to {(i + 1) % n + 1} crosses the line from point {j + 1} to "
                        f"{(j + 1) % n + 1}. Move a point so the outline does not cross itself.")
    if closed and abs(_area(pts)) < MIN_AREA_MM2:
        return "those points enclose almost no area."
    return None


def _outline(p):
    return outline_problem(p["outline"])


def _stroke(p):
    return outline_problem(p["line"], closed=False)


def _spin(p):
    why = outline_problem(p["profile"])
    if why:
        return why
    if max(pt[0] for pt in p["profile"]) < 1.0:
        return "the profile is flat against the middle line, so there is nothing to spin."
    return None


HOUSE = [[-25, -20], [25, -20], [25, 10], [0, 30], [-25, 10]]
BLOB = [[30, 0], [15, 26], [-15, 24], [-30, 0], [-12, -26], [14, -24]]
WAVE = [[-40, 0], [-20, 15], [0, 0], [20, -15], [40, 0]]
VASE = [[0, 0], [20, 0], [30, 20], [28, 45], [18, 62], [12, 70], [12, 80], [0, 80]]

SHAPES = [
    Shape("draw_outline", "Draw an outline", SKETCH, "Draw any flat shape with straight sides, then stand it up to a height.",
          (P("outline", "outline", 3, 64, HOUSE, "closed", "Tap to add a corner, drag to move one.", group="Drawing"),
           N("height", "height", 0.6, 200, 10, group="Size")),
          keywords="sketch draw polygon freehand custom trace shape own design", check=_outline),
    Shape("draw_smooth", "Draw a smooth outline", SKETCH, "Draw a few points and I will draw a smooth curve through them, then stand it up to a height.",
          (P("outline", "outline", 3, 40, BLOB, "smooth", "A smooth curve is drawn through every point.", group="Drawing"),
           N("height", "height", 0.6, 200, 10, group="Size")),
          keywords="sketch draw curve spline blob freehand organic custom own design", check=_outline),
    Shape("draw_stroke", "Draw a line and thicken it", SKETCH, "Draw a line or a path, then give it a width and a height, like a wire or a bar.",
          (P("line", "line", 2, 64, WAVE, "open", "The line runs through every point, in order.", group="Drawing"),
           N("line_width", "width of the line", 1.2, 40, 6, group="Size"),
           N("height", "height", 0.6, 50, 5, group="Size")),
          keywords="sketch draw line path wire stroke pen thick maze track letter writing", check=_stroke),
    Shape("draw_spin", "Draw a profile and spin it", SKETCH, "Draw half of a cross-section, to the right of the middle line, and I will spin it round to make a vase, a bowl, a bead or a post.",
          (P("profile", "profile", 3, 64, VASE, "profile", "Draw the shape of one side, from the middle line outwards. Left is the middle; up is up.", group="Drawing"),
           N("angle", "how far round to spin", 30, 360, 360, unit="degrees", help="360 is a full turn; less leaves a slice cut out.", group="Size")),
          keywords="sketch draw revolve lathe turn profile spin vase bowl bead rotate custom", check=_spin),
]
