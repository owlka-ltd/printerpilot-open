"""The prime tower as an object of its own, so it can be skipped like any other.

So that a tower which has come loose can be left out while the print carries on.

WHAT ORCASLICER WRITES. It has no name for the tower. Worse, it prints the tower INSIDE the markers of whichever object came
before it, head swap and all, so skipping that object also stopped the tower being drawn while the rest still needed it.

WHAT THIS DOES to a finished file, adding and moving only ``EXCLUDE_OBJECT_*`` lines (no move, heat or speed is changed):

* declares ``PRIME_TOWER``, with the tower's real outline, so every skip list shows it;
* closes the object before the tower starts;
* puts the tower's markers round its DRAWING moves only (across the bed, laying down plastic). Everything else, the head
  swap, heating, Z moves, the long pull-back before a swap and the push that refills the head after it, stays outside, so it
  still runs when the tower is skipped.

WHERE THE REFILL HAPPENS WHEN SKIPPED: where the tower stood, as before. That spot is known to be clear of every part. The
U1's own waiting place after a swap is not: it is over the plate (y = 250 of 270), so a drip there could land on a part. The
rest of the tower's plastic (about 30 mm3 a swap) is simply not laid down.

ONLY THE SNAPMAKER U1. Its firmware keeps the filament position of each head apart while skipping (Snapmaker/u1-klipper
``klippy/extras/exclude_object.py``: ``max_position_extruded_by_extruder``). Standard Klipper keeps one figure
for all heads, so a tower skipped there could push out a wrong length after a swap. On a printer with ONE nozzle the tower
also cleans out the last colour, so skipping it would smear colours. Neither is offered.

THREAT MODEL: accidents.
"""
from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Mapping

from ..object_names import TOWER
from . import tower_shape

log = logging.getLogger(__name__)

NAME = TOWER
_N = NAME.encode()
_MARK = re.compile(rb"^EXCLUDE_OBJECT_(DEFINE|START|END)\b(?:.*?\bNAME=(\S+))?")
_MOVE = re.compile(rb"^G[0-3](?=\s)")
_AXIS = re.compile(rb"([XYZE])([-+]?(?:\d+\.?\d*|\.\d+))")
_SWAP = re.compile(rb"^T\d+\b")
#: Lines that move nothing and may stay between two drawing moves without closing the tower.
_STILL = re.compile(rb"^(?:;|\s*$|M73\b|M106\b|M107\b|M204\b|G1 F[\d.]+\s*$|SET_VELOCITY_LIMIT\b|G4 S0\b|G92 E0\b)")


class CannotSplit(ValueError):
    """This file is not one the tower can safely be taken out of; it is left exactly as it was."""


def offered_on(machine: Mapping[str, Any]) -> bool:
    v = machine.get("printer_model")
    return str((v[0] if isinstance(v, list) and v else v) or "").strip().lower() == "snapmaker u1"


def _define(box: tuple[float, float, float, float]) -> bytes:
    x0, y0, x1, y1 = box
    ring = ",".join(f"[{x:.3f},{y:.3f}]" for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)))
    return f"EXCLUDE_OBJECT_DEFINE NAME={NAME} CENTER={(x0 + x1) / 2:.3f},{(y0 + y1) / 2:.3f} POLYGON=[{ring}]\n".encode()


def _across(code: bytes) -> bool:
    return bool(_MOVE.match(code)) and any(a in (b"X", b"Y") for a, _v in _AXIS.findall(code)) or code[:3] in (b"G2 ", b"G3 ")


def _hand_over(held: list[bytes], close: bytes) -> list[bytes]:
    """``held``: the lines from the start of a tower to its head swap or first line of plastic. Close the object before the
    tower among them: just after the pull-back that ends it, as long as that head still crosses the bed before the swap.

    WHY THERE (measured by running a real file through the U1's own code): with that object skipped, the printer
    settles what it owes the head (the pull-back it ignored) on the first move after the object closes. Close it before the
    pull-back, or in the middle of it, and the printer miscounts by up to 10 mm; let the swap come first and the wrong head
    pays. With nothing skipped the place makes no difference."""
    after = 0
    for i, line in enumerate(held):
        code = line.split(b";", 1)[0]
        if _MOVE.match(code) and float(dict(_AXIS.findall(code)).get(b"E", b"0")) < 0:
            after = i + 1
        elif line.startswith(b";WIPE_END") and after:
            after = i + 1
    if not any(_across(x.split(b";", 1)[0]) for x in held[after:]):
        after = 0
    return [*held[:after], close, *held[after:]]


def rewrite(lines: Iterable[bytes], box: tuple[float, float, float, float]) -> Iterator[bytes]:
    """The same file with the tower as its own object. Raises ``CannotSplit`` for a file it does not understand."""
    theirs: bytes | None = None                  # the object the FILE has open
    ours: bytes | None = None                    # the object WE have open
    held: list[bytes] | None = None              # the tower has begun and the object before it is not closed yet
    declared = "no"
    tower = relative_e = relative_xyz = False

    def mark(what: bytes, n: bytes) -> bytes:
        return b"EXCLUDE_OBJECT_" + what + b" NAME=" + n + b"\n"

    for line in lines:
        code = line.split(b";", 1)[0]
        word = code[:3]
        if line[:1] == b"E" and (m := _MARK.match(line)):
            what, name = m.group(1), m.group(2)
            if name == _N:
                raise CannotSplit("it already has a skippable tower")
            if what == b"DEFINE":
                declared = "open"
                yield line
                continue
            if name is None:
                raise CannotSplit("an object marker without a name")
            if held is not None:                 # nothing was drawn or swapped: the object simply ends here
                yield from held
                held = None
            if what == b"START":
                if ours is not None:
                    yield mark(b"END", ours)
                theirs = ours = name
                tower = False
                yield line
            else:
                if ours == name:
                    yield line
                    ours = None                  # otherwise it was closed when the tower began
                theirs = None
            continue
        if declared == "open":
            yield _define(box)
            declared = "yes"
        if line.startswith(b";TYPE:"):
            now = b"rime tower" in line
            if now and not tower:
                if declared != "yes":
                    raise CannotSplit("its objects are not labelled")
                if not relative_e:
                    raise CannotSplit("it does not use relative extrusion")
                tower = True
                if ours is not None:
                    held = [line]
                    continue
            elif tower and not now:
                tower = False
                if held is not None:             # nothing was drawn: the object was never left
                    yield from held
                    held = None
                else:
                    if ours is not None:
                        yield mark(b"END", ours)
                        ours = None
                    if theirs is not None:       # the same object carries on after the tower
                        yield mark(b"START", theirs)
                        ours = theirs
        elif word == b"M82":
            if tower or declared == "yes":
                raise CannotSplit("it switches to absolute extrusion")
            relative_e = False
        elif word == b"M83":
            relative_e = True
        elif word in (b"G90", b"G91"):
            relative_xyz = word == b"G91"
        if not tower:
            yield line
            continue
        at = dict(_AXIS.findall(code)) if _MOVE.match(code) else {}
        e = float(at.get(b"E", b"0"))
        draws = e > 0 and (b"X" in at or b"Y" in at) and b"Z" not in at and not relative_xyz
        if held is not None:
            if not draws and not _SWAP.match(code):
                held.append(line)
                continue
            assert ours is not None
            yield from _hand_over(held, mark(b"END", ours))
            held = ours = None
        if draws:
            if ours is None:
                yield mark(b"START", _N)
                ours = _N
        elif ours is not None and (e != 0 or b"Z" in at or (at and relative_xyz) or not (at or _STILL.match(line))):
            yield mark(b"END", ours)
            ours = None
        yield line
    if held is not None:
        yield from held
    if ours == _N:
        yield mark(b"END", _N)


def make_skippable(gcode: Path, shape: tower_shape.Shape | None = None) -> bool:
    """Rewrite ``gcode`` in place. False, and the file untouched, when it has no tower or is not one we can split."""
    if shape is None:
        shape = tower_shape.measure(gcode)
        if shape is None:
            return False
    tmp = gcode.with_name(gcode.name + ".tower")
    try:
        with open(gcode, "rb") as src, open(tmp, "wb") as dst:
            dst.writelines(rewrite(src, shape.box))
        os.replace(tmp, gcode)
        return True
    except CannotSplit as e:
        log.info("the prime tower in %s stays part of the print: %s", gcode.name, e)
        return False
    finally:
        tmp.unlink(missing_ok=True)
