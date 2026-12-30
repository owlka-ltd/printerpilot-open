"""Standard screw holes: the numbers behind the ``hole`` step, in one table, with where each column came from.

Pure data and arithmetic: no kernel import, so ``schema.py`` can check a hole against these numbers before anything is built.

WHAT EACH CHOICE MEANS, in the customer's words
  * "screw passes through"      a loose hole the screw slides through, to clamp this part to something else.
  * "screw cuts its own thread" a tight hole a screw is driven into, cutting its own thread in the plastic.
  * "heat-set insert"           a hole sized for a brass threaded insert pressed in with a soldering iron.
  * "nut trap"                  a six-sided pocket a nut drops into, with the screw's loose hole beneath it.
  * "printed thread"            a real screw thread modelled into the hole (M5 and up), so a bolt or a printed threaded
                                post screws straight in with no insert and no tap.
  * head "socket-cap counterbore" a round recess so a socket-cap (Allen key) screw head sits below the surface.
  * head "countersunk (90°)"    a cone so a flat-head countersunk screw sits flush.

SOURCES
  * Clearance ("passes through"): ISO 273, "normal" (medium) series: M2 2.4, M2.5 2.9, M3 3.4, M4 4.5, M5 5.5, M6 6.6,
    M8 9.0 mm.
  * Self-tapping pilot ("cuts its own thread"): common FDM practice of roughly 0.9 x the nominal size, modelled as drawn
    (a printed hole comes out a little small, which is what a thread-cutting screw wants). Not an ISO number.
  * Heat-set inserts: Ruthex RX series hole table (hole diameter, minimum hole depth, minimum wall around the hole), the same
    holes CNC Kitchen publishes for its inserts. These are already sizes for PRINTED holes, so no compensation is added.
    (Checked against the Ruthex table as transcribed into the design brief; ruthex.de refused a live fetch that day.)
  * Nut trap: ISO 4032 hexagon nut, width across flats ``s`` and maximum height ``m``.
  * Socket-cap counterbore: DIN 974-2 counterbore diameters for ISO 4762 socket-cap screws; depth is the ISO 4762 head
    height ``k`` plus ``HEAD_SPARE`` so the head sits just below the surface.
  * Countersink: head diameter of ISO 10642 (M3 to M8) and ISO 7046 (M2, M2.5, which ISO 10642 does not cover), 90 degrees.
  * Printed thread: ISO 261/262 coarse pitch (M5 0.8, M6 1.0, M8 1.25 mm), the ISO 68-1 60 degree profile as drawn by
    ``build_mech.thread_rod`` (the catalogue bolt's and nut's own thread), grown by THREAD_CLEARANCE all round, the same
    0.2 mm the catalogue nut uses so it turns on the catalogue bolt. Not below M5: a 0.4 mm nozzle cannot form a 0.7 mm
    (M4) or finer pitch reliably, so those sizes are refused with the two fits that do work for them.

FDM_HOLE_COMP is added ONCE to every diameter that comes from a metalworking standard (clearance, nut across-flats,
counterbore, countersink), because a printed hole comes out about that much smaller than drawn. It is not added to the
self-tap pilot or the insert hole, which are already printed-hole sizes.
"""
from __future__ import annotations

import math

SIZES = ("M2", "M2.5", "M3", "M4", "M5", "M6", "M8")
FITS = ("screw passes through", "screw cuts its own thread", "heat-set insert", "nut trap", "printed thread")
HEADS = ("none", "socket-cap counterbore", "countersunk (90°)")
PASS, TAP, INSERT, NUT_TRAP, PRINTED = FITS
NO_HEAD, COUNTERBORE, COUNTERSINK = HEADS

FDM_HOLE_COMP = 0.2       # mm added to a standard's diameter: a printed hole comes out about this much smaller than drawn
HEAD_SPARE = 0.2          # mm a counterbore goes deeper than the head is tall, so the head sits just below the surface
NUT_SPARE = 0.2           # mm a nut trap goes deeper than the nut is tall

CLEARANCE = {"M2": 2.4, "M2.5": 2.9, "M3": 3.4, "M4": 4.5, "M5": 5.5, "M6": 6.6, "M8": 9.0}           # ISO 273 normal
PILOT = {"M2": 1.7, "M2.5": 2.2, "M3": 2.7, "M4": 3.6, "M5": 4.5, "M6": 5.4, "M8": 7.2}              # ~0.9 x nominal
# hole diameter, minimum hole depth, minimum wall around the hole (mm)
INSERT_HOLE = {"M2": (3.2, 4.0, 1.2), "M2.5": (3.6, 4.5, 1.3), "M3": (4.0, 6.0, 1.6), "M4": (5.6, 8.5, 2.0),
               "M5": (6.4, 10.0, 2.0), "M6": (8.0, 12.7, 2.5), "M8": (9.7, 12.7, 3.0)}
# ISO 4032: width across flats s, maximum height m (mm)
NUT = {"M2": (4.0, 1.6), "M2.5": (5.0, 2.0), "M3": (5.5, 2.4), "M4": (7.0, 3.2), "M5": (8.0, 4.7), "M6": (10.0, 5.2),
       "M8": (13.0, 6.8)}
# DIN 974-2 counterbore diameter for ISO 4762, and the ISO 4762 head height k (mm)
COUNTERBORE_DIA = {"M2": 4.4, "M2.5": 5.5, "M3": 6.5, "M4": 8.0, "M5": 10.0, "M6": 11.0, "M8": 15.0}
SOCKET_HEAD_K = {"M2": 2.0, "M2.5": 2.5, "M3": 3.0, "M4": 4.0, "M5": 5.0, "M6": 6.0, "M8": 8.0}
# ISO 261/262 coarse pitch (mm), for the sizes a 0.4 mm nozzle can print a thread at
THREAD_PITCH = {"M5": 0.8, "M6": 1.0, "M8": 1.25}
THREAD_SIZES = tuple(THREAD_PITCH)
THREAD_CLEARANCE = 0.2    # mm the printed hole's thread is grown all round, so a printed post (drawn at nominal) turns in it
THREAD_OVER = 1.0         # mm the thread cutter runs past each end of the hole (so 2 mm longer than the hole, in all)
THREAD_MIN_TURNS = 3      # fewer full turns than this below the lead-in hold nothing
# The kernel's limit on a helical sweep: a thread is the heaviest thing it builds, and this keeps a build to seconds, not
# minutes. The catalogue's bolt, nut, threaded rod and threaded post are held to the same pair (defs_mech.py imports it).
THREAD_MAX_TURNS = 40
THREAD_TURNS_TIMES_WIDTH = 500
COUNTERSINK_HEAD = {"M2": 3.8, "M2.5": 4.7, "M3": 6.72, "M4": 8.96, "M5": 11.2, "M6": 13.44, "M8": 17.92}


def hole_diameter(size: str, fit: str) -> float:
    """The diameter drawn for the screw's own hole (for a nut trap, the loose hole beneath the nut)."""
    if fit == TAP:
        return PILOT[size]
    if fit == INSERT:
        return INSERT_HOLE[size][0]
    if fit == PRINTED:
        return nominal(size) + 2 * THREAD_CLEARANCE          # the outside of the thread groove
    return CLEARANCE[size] + FDM_HOLE_COMP


def nominal(size: str) -> float:
    return float(size[1:])


def thread_minor(size: str) -> float:
    """Diameter of the crests left standing in a printed thread hole: the bore a screw's tips pass through."""
    return nominal(size) - 2 * 0.6134 * THREAD_PITCH[size] + 2 * THREAD_CLEARANCE


def lead_in(size: str) -> tuple[float, float]:
    """(diameter at the surface, depth) of the 45 degree lead-in at a printed thread's entry: from one thread depth outside
    the groove down to the crests, so a screw finds the start of the thread instead of a sharp first crest."""
    top = hole_diameter(size, PRINTED) + 2 * 0.6134 * THREAD_PITCH[size]
    return top, (top - thread_minor(size)) / 2


def thread_refusal(size: str, length: float) -> str | None:
    """Why a printed thread of this size and length cannot be built, as the end of a sentence, or None. ``length`` is the
    threaded depth of the hole; the cutter runs THREAD_OVER past each end of it."""
    if size not in THREAD_PITCH:
        return (f"a printed thread is only offered from M5 up: a 0.4 mm nozzle cannot form an {size} thread's fine pitch "
                "reliably. Use 'screw cuts its own thread' or 'heat-set insert' for that size instead")
    pitch = THREAD_PITCH[size]
    turns = (length + 2 * THREAD_OVER) / pitch + 1          # + 1: the cutter is rounded up to a length the sweep builds
    if turns > THREAD_MAX_TURNS or turns * nominal(size) > THREAD_TURNS_TIMES_WIDTH:
        return (f"{math.ceil(turns)} turns of {size} thread ({_mm(length)} mm deep) is more than I can build. Make the hole "
                f"{_mm(max_thread_depth(size))} mm deep or less")
    if length < lead_in(size)[1] + THREAD_MIN_TURNS * pitch:
        return (f"an {size} printed thread needs to be at least {_mm(min_thread_depth(size))} mm deep to hold "
                f"({THREAD_MIN_TURNS} full turns below its lead-in), not {_mm(length)} mm")
    return None


def max_thread_depth(size: str) -> float:
    pitch, d = THREAD_PITCH[size], nominal(size)
    turns = min(THREAD_MAX_TURNS, THREAD_TURNS_TIMES_WIDTH / d) - 1
    return math.floor((turns * pitch - 2 * THREAD_OVER) * 10) / 10


def min_thread_depth(size: str) -> float:
    return math.ceil((lead_in(size)[1] + THREAD_MIN_TURNS * THREAD_PITCH[size]) * 10) / 10


def _mm(x: float) -> str:
    return f"{round(x, 2):g}"


def nut_pocket(size: str) -> tuple[float, float]:
    """(width across flats, depth) of the six-sided pocket, as drawn."""
    s, m = NUT[size]
    return s + FDM_HOLE_COMP, m + NUT_SPARE


def head_recess(size: str, head: str) -> tuple[float, float] | None:
    """(diameter at the surface, depth) of the head recess, or None for no head."""
    if head == COUNTERBORE:
        return COUNTERBORE_DIA[size] + FDM_HOLE_COMP, SOCKET_HEAD_K[size] + HEAD_SPARE
    if head == COUNTERSINK:
        d = COUNTERSINK_HEAD[size] + FDM_HOLE_COMP
        return d, (d - hole_diameter(size, PASS)) / 2 / math.tan(math.radians(45))     # a 90 degree cone
    return None


def top_depth(size: str, fit: str, head: str) -> float:
    """How deep the part nearest the surface goes (nut pocket or head recess): a blind hole must go further than this."""
    if fit == NUT_TRAP:
        return nut_pocket(size)[1]
    r = head_recess(size, head)
    return r[1] if r else 0.0
