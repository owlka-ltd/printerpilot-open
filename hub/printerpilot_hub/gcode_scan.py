"""One streaming pass over a sliced G-code file, for the checks that run before it is sent to a printer.

WHY A PASS OVER THE WHOLE FILE, when `adapt/source.py` already reads the header. The header is what the SLICER
was CONFIGURED with. This module reads what the PRINTER WILL ACTUALLY BE TOLD: the moves in the file and the
temperatures the file commands. Those are different facts, and only the second one predicts a failure. A file
can carry `; printable_height = 500` in its footer and still contain a move to Z 600, because the footer is a
copy of a profile and the moves are the print.

WHAT IT DELIBERATELY DOES NOT DO. It does not simulate the print, measure overhangs, or judge anything. It
reports numbers. `preflight.py` decides what they mean. Risk analysis of the geometry already exists in
`slicer/plan.py` and is not repeated here.

HONESTY ABOUT WHAT A SCAN CANNOT SEE, because every one of these makes the scan report LESS than the truth and
never more -- so a check built on it can miss a real problem but can never invent one:

* `G2`/`G3` arcs are recorded by their END POINT, and an arc bulges outside the straight line between its ends,
  so a box built from end points can be slightly small. **These are common, not hypothetical**: the file the
  Snapmaker U1 was printing while this was written has 392 of them in its first 120 KB alone (of 13 MB). An
  earlier draft of this comment claimed arc fitting was off by default for Klipper, which the file disproved.
  The error is bounded by the arc's own
  radius -- a fraction of a millimetre for the curved walls a slicer fits arcs to -- and it can only make the
  box SMALLER, so it can hide a marginal violation and can never invent one.
* Moves made inside a macro (`PRINT_START`, a tool change) are not in the file at all. The printer makes them;
  the hub cannot see them.
* `G91` (relative moves) IS tracked, because every real OrcaSlicer file hops the head with `G91 / G1 Z1.5 /
  G90` and an earlier version of this module gave up on seeing it -- which skipped the fit check on the
  perfectly ordinary file the Snapmaker U1 was printing while this was written.
* `G28` (home) sends the head somewhere this scan cannot know, so the axes it homes LOSE their tracked
  position. Keeping the old value was the dangerous direction and is the one bug here that could have invented
  a box: homing after a move to X 480 and then moving relatively measured from 480.
* `G92` on X, Y or Z (set position) moves the origin out from under the position tracker, and a relative move
  made with no known starting point cannot be placed at all. Rather than track those half-right, the scan sets
  `moves_trustworthy = False`, and the fit check is then SKIPPED and SAID to be skipped. A wrong "it fits" is
  worse than an honest "I could not check". Real slicer output only ever emits `G92 E0`, which is the extruder
  and is ignored here, so this costs nothing on a normal file.
* Only the CODE on each line is read, never the trailing comment. `M140 S55 ; set bed temperature` is the
  ordinary shape of a slicer's output, and the parameter patterns match anywhere in a line.
* A file longer than `MAX_SCAN_BYTES` is scanned up to that point and `truncated` is set, for the same reason.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

# 2 GB. A 500 MB file scans in about 20 seconds; nothing a slicer writes gets near this cap, which is here so a
# corrupt or non-G-code file cannot hold a send open for ever.
MAX_SCAN_BYTES = 2 * 1024 * 1024 * 1024

_AXES = re.compile(rb"([XYZ])\s*(-?\d*\.?\d+)")
# `G28 X Y` names axes as bare letters. Matched only on the rest of a G28 line, never on a move.
_HOMED_AXES = re.compile(rb"\b([XYZ])\b")
_S_PARAM = re.compile(rb"[Ss](-?\d*\.?\d+)")
# A command word at the start of a line: "G1", "M104", "SET_GCODE_OFFSET". Comments and blanks are not commands.
_WORD = re.compile(rb"^\s*([A-Za-z][A-Za-z0-9_]*)")

_HEAT_NOZZLE = (b"M104", b"M109")
_HEAT_BED = (b"M140", b"M190")

_TOOL = re.compile(rb"^T(\d+)$")
# The highest tool number that can be a real extruder slot. Bambu Studio writes `T1000`, `T255` and `T1100` as
# markers in the command stream, not as extruders; the Snapmaker U1, the biggest toolchanger here, has four.
MAX_REAL_TOOL = 15


@dataclass
class Scan:
    """What one pass over the file found. Every field is either a measurement or an admission of ignorance."""

    # Bounding box of the commanded moves, in the file's own coordinates. None for an axis never given a value.
    min_x: float | None = None
    min_y: float | None = None
    min_z: float | None = None
    max_x: float | None = None
    max_y: float | None = None
    max_z: float | None = None

    # Highest temperature the file ASKS FOR, which is what the printer's own limit is checked against.
    bed_target_c: float | None = None
    nozzle_target_c: float | None = None

    moves: int = 0
    lines: int = 0
    bytes_read: int = 0
    truncated: bool = False

    # False once the file does something that makes a position tracker lie (see the module docstring).
    moves_trustworthy: bool = True
    untrustworthy_because: str = ""

    # Every distinct command word seen, lowercased. Used by nothing that blocks; see preflight.py.
    commands: set[str] = field(default_factory=set)

    # Which tools (`T0`, `T2`, ...) the file selects. A single-extruder file selects none, or only T0, so an
    # EMPTY set means "the file never says", not "no tools": a caller must read it as unknown and not as zero.
    # The filament check needs this to ask about the right slots on a toolchanger.
    tools: set[int] = field(default_factory=set)

    @property
    def has_box(self) -> bool:
        return None not in (self.min_x, self.min_y, self.max_x, self.max_y)

    def to_dict(self) -> dict[str, object]:
        return {"min": [self.min_x, self.min_y, self.min_z], "max": [self.max_x, self.max_y, self.max_z],
                "bed_target_c": self.bed_target_c, "nozzle_target_c": self.nozzle_target_c,
                "moves": self.moves, "truncated": self.truncated,
                "moves_trustworthy": self.moves_trustworthy}


def _f(raw: bytes) -> float | None:
    try:
        v = float(raw)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def scan_gcode(path: str | Path, *, max_bytes: int = MAX_SCAN_BYTES) -> Scan:
    """Stream the file once. Never raises for bad content: an unreadable or nonsense file simply yields a Scan
    that admits it found nothing, and the checks built on it are then skipped and reported as skipped."""
    s = Scan()
    # Current head position per axis. None until the file names that axis, so a file that only ever moves in X
    # and Y never claims to know anything about Z.
    pos: dict[bytes, float | None] = {b"X": None, b"Y": None, b"Z": None}
    lo: dict[bytes, float | None] = {b"X": None, b"Y": None, b"Z": None}
    hi: dict[bytes, float | None] = {b"X": None, b"Y": None, b"Z": None}
    absolute = True

    def distrust(why: str) -> None:
        if s.moves_trustworthy:
            s.moves_trustworthy = False
            s.untrustworthy_because = why

    try:
        handle = open(path, "rb")
    except OSError as e:
        distrust(f"the hub could not read the file ({type(e).__name__})")
        return s

    try:
        with handle as f:
            for line in f:
                s.lines += 1
                s.bytes_read += len(line)
                if s.bytes_read > max_bytes:
                    s.truncated = True
                    distrust("the file is larger than the hub will scan")
                    break
                # EVERYTHING BELOW READS THE CODE ONLY, NEVER THE COMMENT. Real slicer output is full of
                # `M140 S55 ; set bed temperature`, and the parameter regexes match anywhere in the line, so a
                # comment that happened to contain `S200` or `X600` would feed a phantom temperature or
                # coordinate straight into a STOP. That needs no adversary, only an unlucky comment.
                line = line.split(b";", 1)[0]
                w = _WORD.match(line)
                if w is None:
                    continue                      # a comment, a blank line, or a thumbnail's base64 payload
                word = w.group(1)
                s.commands.add(word.decode("ascii", "replace").lower())
                upper = word.upper()

                m_tool = _TOOL.match(upper)
                if m_tool is not None:
                    # Bambu uses high pseudo-tools (T1000, T255, T1100) as markers rather than real extruders,
                    # so anything out of the range a machine could physically have is not a slot.
                    n = int(m_tool.group(1))
                    if n <= MAX_REAL_TOOL:
                        s.tools.add(n)

                if upper in (b"G0", b"G1", b"G2", b"G3"):
                    s.moves += 1
                    for m in _AXES.finditer(line):
                        v = _f(m.group(2))
                        if v is None:
                            continue
                        axis = m.group(1)
                        if absolute:
                            pos[axis] = v
                        elif pos[axis] is None:
                            # A relative move from a position nothing has established. Guessing it is zero would
                            # invent a coordinate, so the box stops being trustworthy instead.
                            distrust("the file makes a relative move before it says where the head is")
                        else:
                            pos[axis] = pos[axis] + v
                    for axis, v in pos.items():
                        if v is None:
                            continue
                        if lo[axis] is None or v < lo[axis]:
                            lo[axis] = v
                        if hi[axis] is None or v > hi[axis]:
                            hi[axis] = v
                elif upper == b"G28":
                    # Homing moves the head to a position this scan does not know, so the axes it homes stop
                    # having a tracked value. Leaving the OLD value there is the dangerous direction: a `G28`
                    # after a move to X 480, followed by relative moves, would measure them from 480 and could
                    # invent a box the file never reaches. A bare `G28` homes everything.
                    # `G28 X Y` names its axes as bare letters with no number, which `_AXES` cannot match.
                    homed = _HOMED_AXES.findall(line[len(word):]) or [b"X", b"Y", b"Z"]
                    for axis in homed:
                        pos[axis] = None
                elif upper == b"G90":
                    absolute = True
                elif upper == b"G91":
                    # Relative moves are TRACKED, not refused. Every real Orca file hops the head with
                    # `G91 / G1 Z1.5 / G90`, and bailing out here skipped the fit check on an ordinary file.
                    absolute = False
                elif upper == b"G92":
                    # `G92 E0` resets the extruder only and is in every slicer's output; it is harmless here.
                    # A G92 that sets X, Y or Z moves the coordinate origin, and from then on the file's
                    # numbers no longer mean machine positions.
                    if _AXES.search(line):
                        distrust("the file resets its own coordinates mid-print (G92 on X, Y or Z)")
                elif upper in _HEAT_NOZZLE or upper in _HEAT_BED:
                    m = _S_PARAM.search(line[len(word):])
                    v = _f(m.group(1)) if m else None
                    if v is None:
                        continue
                    if upper in _HEAT_NOZZLE:
                        s.nozzle_target_c = v if s.nozzle_target_c is None else max(s.nozzle_target_c, v)
                    else:
                        s.bed_target_c = v if s.bed_target_c is None else max(s.bed_target_c, v)
    except OSError as e:
        # A read that fails part-way leaves a partial box, which could be smaller than the truth.
        s.truncated = True
        distrust(f"reading the file stopped part-way ({type(e).__name__})")

    s.min_x, s.min_y, s.min_z = lo[b"X"], lo[b"Y"], lo[b"Z"]
    s.max_x, s.max_y, s.max_z = hi[b"X"], hi[b"Y"], hi[b"Z"]
    return s
