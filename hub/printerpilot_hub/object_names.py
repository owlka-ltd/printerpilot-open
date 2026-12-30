"""A readable name and a number for every object on a plate: "Dragon 3", not ``DRAGON.STL_ID_2_COPY_0``.

The ``name`` an object list carries is the one the printer needs back (``EXCLUDE_OBJECT NAME=`` on Klipper, the label
id on a Bambu), so it is never changed. ``annotate`` ADDS two fields beside it:

* ``label``  -- the base name a person would say, plus the number when there is more than one: "Dragon 3".
* ``number`` -- that number (int), or None when this is the only object with that base name.

THE BASE NAME. What OrcaSlicer writes, and what Klipper then upper-cases (``exclude_object.py`` stores
``name.upper()``), with the parts that only a slicer cares about taken off:

* the instance suffix: ``Dragon.stl_id_2_copy_0`` / ``Dragon_id_0_copy_3`` (Klipper) and ``Dragon id:0 copy 3``
  (the ``; printing object`` comment);
* the model file's extension: ``.stl``, ``.3mf``, ``.obj``, ``.step``, ``.stp``, ``.amf``;
* the ``_N`` Orca appends to a CLONED object (``--clone-objects``: ``cube20.stl_2``), measured on Orca 2.4.2;
* underscores, which become spaces.

A name Orca gives an object it has no name for (``ID_3``), a mesh-file hash, or a generic word ("Body", "mesh")
reads as the PRINT's own name when the caller knows it (``annotate(fallback=...)``, from the file name), else
"Object". A name that arrives ALL CAPITALS (which is
every name on a Klipper printer, whatever the slicer wrote) is shown in title case, so ``BUN`` reads "Bun"; a name
that already has lower-case letters is left exactly as written. The cost, said plainly: an acronym that only exists
upper-case on the printer ("USB holder") is shown "Usb Holder".

THE NUMBER follows the plate, not the file: front row first, left to right (by CENTER y, then x; rows are objects
whose centres are within ``ROW_MM`` of each other in y). That is the order a person counts the parts in front of
them, and it does not change when the slicer happens to print them in another order. Objects with no centre are
numbered after the ones that have one, in the order given.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

#: Centres closer than this in y are the same row when counting "front row first, left to right".
ROW_MM = 2.0

#: The prime tower's own entry in a print's object list (``slicer/skippable_tower.py``): skippable, but not something the
#: customer is making, so nothing that COUNTS the objects of a print counts it.
TOWER = "PRIME_TOWER"


def is_tower(name: Any) -> bool:
    if isinstance(name, bytes):
        name = name.decode("utf-8", "replace")
    return str(name or "").strip().upper() == TOWER

_INSTANCE = re.compile(r"(?:_id_\d+_copy_\d+|\s+id:\s*\d+\s+copy\s+\d+)$", re.I)
_EXT_CLONE = re.compile(r"\.(?:stl|3mf|obj|step|stp|amf)(?:_\d+)?$", re.I)
_UNNAMED = re.compile(r"^id_\d+$", re.I)
#: A base that says nothing to a person: a mesh-file hash (MakerWorld names meshes by one) or a generic word.
_HASH = re.compile(r"^[0-9a-f]{16,}$", re.I)
_GENERIC = {"object", "body", "mesh", "model", "shape", "solid", "untitled"}
#: File-name tokens that describe the plate or the printer, not the thing printed ("PocketCat-U1-21up").
_NOISE = re.compile(r"^(?:\d+(?:up|x|pcs?|pct|%)|x\d+|u1|sv08(?:max)?|max|a1|mini|sovol|snapmaker|bambu|"
                    r"pla|petg|abs|asa|tpu|\d+(?:\.\d+)?(?:mm)?|\d+h\d*m?|\d+m|\d+d\d*h?\d*m?|plate|final|v\d+)$",
                    re.I)


def meaningless(base: str) -> bool:
    """True for a base name a person cannot recognise: a hash, a generic word, or the unnamed "Object"."""
    b = base.strip()
    return not b or bool(_HASH.match(b.replace(" ", ""))) or b.lower() in _GENERIC


def readable_stem(file_name: str) -> str:
    """The thing being printed, from a print's file name: ``PocketCat-U1-21up.gcode`` -> ``Pocket Cat``. Empty when
    nothing readable is left."""
    s = re.sub(r"(\.gcode)?(\.3mf)?$|\.(stl|obj|step|stp|amf)$", "", str(file_name or "").rsplit("/", 1)[-1], flags=re.I)
    words = [w for w in re.split(r"[-_\s()]+", s) if w and not _NOISE.match(w)]
    words = [re.sub(r"(?<=[a-z])(?=[A-Z])", " ", w) for w in words]
    out = " ".join(words).strip()
    return "" if meaningless(out) else out


def base_name(name: str) -> str:
    """``Dragon.stl_id_2_copy_0`` -> ``Dragon``; ``BUN_ID_0_COPY_3`` -> ``Bun``; ``ID_3`` -> ``Object``."""
    s = str(name or "").strip()
    if _UNNAMED.match(s):
        return "Object"
    s = _INSTANCE.sub("", s)
    s = _EXT_CLONE.sub("", s)
    s = re.sub(r"[_\s]+", " ", s).strip()
    if not s or _UNNAMED.match(s.replace(" ", "_")):
        return "Object"
    if s.upper() == s and any(c.isalpha() for c in s):
        s = " ".join(w[:1].upper() + w[1:].lower() for w in s.split(" "))
    return s


def _xy(o: dict[str, Any]) -> tuple[float, float] | None:
    c = o.get("center")
    try:
        if isinstance(c, (list, tuple)) and len(c) >= 2:
            return float(c[0]), float(c[1])
    except (TypeError, ValueError):
        pass
    return None


def plate_order(objects: list[dict[str, Any]]) -> list[int]:
    """Indexes of ``objects`` front row first, left to right."""
    placed = [(i, xy) for i, o in enumerate(objects) if (xy := _xy(o)) is not None]
    rest = [i for i, o in enumerate(objects) if _xy(o) is None]
    placed.sort(key=lambda t: (t[1][1], t[1][0]))
    rows: list[list[tuple[int, tuple[float, float]]]] = []
    for item in placed:
        if rows and abs(item[1][1] - rows[-1][0][1][1]) <= ROW_MM:
            rows[-1].append(item)
        else:
            rows.append([item])
    out: list[int] = []
    for row in rows:
        out.extend(i for i, _ in sorted(row, key=lambda t: t[1][0]))
    return out + rest


_TRAILING_NUMBER = re.compile(r"^(.*?\S)[ _-]*\d+$")


def _numbered_stem(base: str) -> str:
    """``D60 01`` -> ``D60``; ``Part 2`` -> ``Part``; a base with no trailing number -> ""."""
    m = _TRAILING_NUMBER.match(base.strip())
    return m.group(1).strip() if m else ""


def _wordlike(base: str) -> bool:
    """Has at least one real word: three or more letters, one of them a vowel. ``D60`` and ``XJ9`` do not."""
    return any(len(w) >= 3 and re.search(r"[aeiouy]", w, re.I) for w in re.findall(r"[A-Za-z]+", base))


def annotate(objects: Iterable[dict[str, Any]], fallback: str = "") -> list[dict[str, Any]]:
    """Copies of ``objects`` (dicts with at least ``name``; ``center`` [x, y] when known) with ``label`` and ``number``
    added. Order and every existing field are kept.

    ``fallback`` is the print's own name (the model's title or the file name, see ``readable_stem``). It replaces a
    base that says nothing to a person (``meaningless``): a MakerWorld mesh hash such as
    ``65e15562dd19f3fac738056505c62c7c.stl_id_0_copy_3`` reads "Pocket Cat 4", not the hash. With no fallback such a
    base reads "Object"."""
    objs = [dict(o) for o in objects]
    fb = readable_stem(fallback) if fallback else ""
    bases = [base_name(o.get("name", "")) for o in objs]
    # A DESIGNER-NUMBERED SET is one thing, numbered by the plate (real SV08 print: D60_01 ... D60_16, sixteen separate
    # objects). Two or more DIFFERENT bases that differ only by a trailing number become their shared stem, so the number
    # shown is the plate position the app's badge draws, not the designer's file number.
    stems = [_numbered_stem(b) for b in bases]
    stem_bases: dict[str, set[str]] = {}
    for b, st in zip(bases, stems):
        if st:
            stem_bases.setdefault(st, set()).add(b)
    # Only when the bases DIFFER: three copies of one "cube20" are "cube20 1..3", not "cube 1..3".
    bases = [st if st and len(stem_bases[st]) > 1 else b for b, st in zip(bases, stems)]
    # A base that is not a word ("D60") yields to the print's name when there is one; with none it is still better
    # than "Object", so it stays.
    bases = [(fb or "Object") if meaningless(b) else (fb if fb and not _wordlike(b) else b) for b in bases]
    counts: dict[str, int] = {}
    for b in bases:
        counts[b] = counts.get(b, 0) + 1
    seen: dict[str, int] = {}
    for i in plate_order(objs):
        b = bases[i]
        if counts[b] > 1:
            seen[b] = seen.get(b, 0) + 1
            objs[i]["number"] = seen[b]
            objs[i]["label"] = f"{b} {seen[b]}"
        else:
            objs[i]["number"] = None
            objs[i]["label"] = b
    return objs
