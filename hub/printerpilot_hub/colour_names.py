"""Plain-English colour names for text a customer reads ("lilac", never "#D4B1DD").

WHY THIS EXISTS. The prepare screen's "worth knowing" card said `Nothing loaded is close to colour 1 (#D4B1DD); I
used the nearest loaded spool (#F55A7C).` A hex code is not something a person can picture. The hub builds that
sentence, so the naming lives here and BOTH clients (phone and Mac) get the words without each growing its own copy.

The name is the nearest entry of a named palette by CIEDE2000 (`colour_match.delta_e`), the same perceptual metric the
hub already uses for matching colours to spools; plain RGB distance puts a pale purple nearer to white than to lilac.
This is a naming aid, not a colour model: the answer is the closest of a fixed list, and an unreadable hex is
"an unknown colour" rather than a guess.

The swatch the clients draw beside a name is the ORIGINAL hex, never the palette's, so the dot is the real colour.
"""
from __future__ import annotations

from . import colour_match

UNKNOWN = "an unknown colour"

PALETTE: tuple[tuple[str, str], ...] = (
    ("black", "#101010"), ("dark grey", "#404040"), ("grey", "#808080"), ("light grey", "#C0C0C0"),
    ("white", "#F5F5F5"), ("cream", "#F3EBD3"), ("beige", "#E8D3B0"), ("tan", "#C8A878"),
    ("brown", "#7A4A24"), ("dark brown", "#47301D"), ("terracotta", "#B5603F"),
    ("red", "#D62828"), ("dark red", "#8B1A2B"), ("maroon", "#5E1224"), ("coral", "#F4766A"),
    ("orange", "#F28C28"), ("peach", "#F8C39B"), ("gold", "#C9A227"), ("yellow", "#F7E02D"),
    ("light yellow", "#FBF29A"), ("lime", "#B5D92B"), ("light green", "#8FE388"), ("green", "#1DAA3B"),
    ("dark green", "#0B5D2A"), ("olive", "#7A7B2A"), ("mint", "#A8E6CF"), ("teal", "#1AA39A"),
    ("turquoise", "#40D0D0"), ("light blue", "#7FC8F8"), ("sky blue", "#4FB3F0"), ("blue", "#2468E0"), ("bright blue", "#0A2DF0"),
    ("dark blue", "#12306B"), ("navy", "#0B1F4D"), ("indigo", "#3B3FA8"),
    ("lavender", "#B9A7E6"), ("lilac", "#C8A2D6"), ("purple", "#7B3FA0"), ("dark purple", "#45206B"),
    ("magenta", "#C2188F"), ("light pink", "#F7B6D2"), ("pink", "#F55A7C"), ("dark pink", "#D81B60"),
    ("hot pink", "#FF2E93"), ("burgundy", "#7A1636"),
)


def colour_name(hexstr: str | None) -> str:
    """The plain-English name of the palette colour nearest to ``hexstr`` ("lilac"), or "an unknown colour"."""
    if colour_match.to_lab(hexstr) is None:
        return UNKNOWN
    # `or 1e9` would turn an exact match (distance 0.0) into "infinitely far", so None is tested explicitly.
    def dist(entry: tuple[str, str]) -> float:
        d = colour_match.delta_e(hexstr, entry[1])
        return 1e9 if d is None else d
    return min(PALETTE, key=dist)[0]


def normalise_hex(value: str | None) -> str | None:
    """"#d4b1dd" / "D4B1DDFF" -> "#D4B1DD"; None when it is not a colour. What clients are handed to draw a dot."""
    lab = colour_match.to_lab(value)
    if lab is None:
        return None
    return "#" + (value or "").strip().lstrip("#")[:6].upper()


def join_names(names: list[str]) -> str:
    """["green", "red", "blue"] -> "green, red and blue"."""
    names = [n for n in names if n]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def missing_sentence(names: list[str], place: str = "tray") -> str | None:
    """"Green and red are not loaded. Load them, or pick a tray for each." None when nothing is missing."""
    names = list(dict.fromkeys(n for n in names if n))
    if not names:
        return None
    said = join_names(names)
    said = said[:1].upper() + said[1:]
    if len(names) == 1:
        return f"{said} is not loaded. Load it, or pick a {place} for it."
    return f"{said} are not loaded. Load them, or pick a {place} for each."


UNSURE = "Check the reels on the printer."


def unsure_sentence(labels: list[str]) -> str:
    """Said when a reel's colour is not evidence (an untagged reel: its colour is whatever was typed in). ONE SHORT LINE (the old
    sentence took three lines on every Jobs row): "Check slots 1, 2, 4 on the printer." The dots beside it already carry a "?" on
    each such reel. `labels` are tray labels ("AMS 1, slot 5"); one unit's are named by slot number alone, in a plain comma list
    (no "and", which costs a line)."""
    import re
    labels = list(dict.fromkeys(x for x in labels if x))
    if not labels:
        return UNSURE
    parts = [re.fullmatch(r"(.*), slot (\d+)", x) for x in labels]
    if all(parts) and len({m.group(1) for m in parts}) == 1:
        nums = sorted({int(m.group(2)) for m in parts})
        where = ("slot " if len(nums) == 1 else "slots ") + ", ".join(str(n) for n in nums)
    else:
        where = join_names(labels)
    return f"Check {where} on the printer."
