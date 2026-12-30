"""Which loaded tray prints which sliced filament on a multi-tool Bambu (the H3C), and the start request that says so.

ALL OF THIS IS FROM BAMBU STUDIO'S SOURCE, NOT YET FROM A PRINTER (bambulab/BambuStudio tag v02.09.01.70, commit 56a57d00; read).
It is the first thing the first real H3C print must confirm (docs/HUB-API-EXTENSIONS.md §8).

* AMS kind: bits 0-3 of the unit's ``info`` hex string (``DevFilaSystem.cpp:1435-1437``), ``DevAmsType`` in
  ``DevDefs.h:79-89``: 0 external, 1 AMS, 2 AMS lite, 3 AMS 2 Pro (N3F), 4 AMS HT (N3S), 5 AMS lite mixed,
  6 ZMULTI_A (the AMS 3H, ``AMSDryControl.cpp:1822``), 7 ZMULTI_B (a second rack).
* ``ams_mapping`` (v0): one entry per PROJECT filament, in order: the tray's flat index, -1 for an unused filament
  (``SelectMachine.cpp:1655-1712``). The flat index (``DevMapping.cpp:150-174``, ``DevAms::GetTrayId``
  ``DevFilaSystem.cpp:613-638``): AMS/lite/2 Pro ``ams_id*4 + slot``; AMS HT ``ams_id + slot``; lite-mixed ``24 + slot``. **AMS
  3H: ``ams_id*4 + slot``, MEASURED, and NOT the ``28 + slot`` read from the source.** A Bambu H3C reports its rack as
  ``ams_id`` 32 and, for a print it ran from slot 4, its own ``ams_mapping`` was ``[132]`` with ``ams_mapping2`` ``[{"ams_id": 32,
  "slot_id": 4}]`` (first-contact capture; ``tests/fixtures/h3c_real_mapping.json``). 132 = 32*4 + 4; ``28 + slot`` would have
  sent 32, a tray that does not exist. The second rack (kind 7) has no measurement, and ``37 + slot`` came from the same source
  that was wrong for kind 6, so it is NOT addressed: a start on it is refused in words rather than sent to a guessed tray.
* ``ams_mapping2`` (v1): ``{"ams_id", "slot_id"}`` per project filament, ``{255, 255}`` unused (same lines).
* On the H3C an AMS 3H slot IS the PrintTool it feeds (``ExtruderHelpers.cpp:78-79``; ``DevFilaSystem.cpp:195-196``). The source
  read as "a file sliced for tool N must be fed from slot N", and that was enforced until then. **MEASURED OTHERWISE,
  **: a Bambu H3C running a two-model plate reported ``print.mapping`` ``[8196, 8197, 8195, 8194]``
  (``(ams_id 32 << 8) | slot``: filaments 1-4 on slots 4, 5, 3,
  2) for a file sliced for tools 3, 2, 1, 0. The printer took each filament from a slot other than the one it was
  sliced for and printed. So ``TRAY_IS_TOOL`` is now False; the switch is kept so it can go back in one line.
* COLOURS ARE ONLY TRUE FOR TAGGED REELS (measured, raw MQTT of the live H3C). 7 of the user's 8 reels are untagged generic spools
  (``tag_uid`` and ``tray_uuid`` all zeros, ``tray_info_idx`` GFL99, ``remain`` -1): their ``tray_color`` is whatever was last
  typed in, and did not match the reel (slot 4 reported pink E8AFCF while printing light blue). Only a non-zero
  ``tag_uid``/``tray_uuid`` (an RFID-read Bambu reel) makes the colour evidence (``colour_confirmed``). An unconfirmed colour
  never drives a colour verdict, a "missing" verdict or a refusal; it drives only a PROPOSAL marked ``uncertain``, which he
  confirms or changes.
* The ``project_file`` request itself is assembled inside Bambu's closed network plugin. Its field set is from the
  community re-implementation (ClusterM/open-bamboo-networking ``src/print_job.cpp:338-450``) and a captured P2S start;
  see ``project_file_payload_multi``.

Threat model: an ordinary wrong choice (a reel swapped since slicing, a colour picked by mistake). Refusals carry the fix.
"""
from __future__ import annotations

import re
from typing import Any

from .. import colour_match

AMS_KIND_NAMES = {0: "external", 1: "AMS", 2: "AMS lite", 3: "AMS 2 Pro", 4: "AMS HT", 5: "AMS lite", 6: "AMS 3H",
                  7: "AMS 3H (second rack)"}
#: Kinds whose slot number is the address of the tool it feeds (direct-connected rack).
RACK_KINDS = (6, 7)
UNUSED = {"ams_id": 255, "slot_id": 255}
#: Colour bands (colour_match.nearness) that count as "the reel the file asked for".
COLOUR_OK = ("identical", "same", "same_shade", "near")
#: IS A TRAY A TOOL? Bambu Studio's source said an AMS 3H slot must feed the tool a file was sliced for; the real H3C printed
#: filaments from other slots (module note), so False. ONE switch, read by both the start check (`check_and_map`) and the
#: tray picker (`bambu.tools_view`), so if a real print shows the printer remaps freely it is flipped here, in one line, and
#: both follow. Pinned by tests/test_queue_ready_to_print.py.
TRAY_IS_TOOL = False


class MappingProblem(Exception):
    def __init__(self, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.reason, self.fix, self.extra = reason, fix, extra


def ams_kind(unit: dict[str, Any]) -> int | None:
    info = unit.get("info")
    if not isinstance(info, str) or not re.fullmatch(r"[0-9A-Fa-f]{1,16}", info.strip()):
        return None
    return int(info.strip(), 16) & 0xF


def flat_index(kind: int | None, ams_id: int, slot: int) -> int | None:
    """``ams_mapping``'s number for a tray (DevMapping.cpp:150-174), or None when the AMS kind is not known."""
    if kind in (1, 2, 3):
        return ams_id * 4 + slot
    if kind == 4:
        return ams_id + slot
    if kind == 5:
        return 24 + slot
    if kind == 6:
        return ams_id * 4 + slot      # measured on the real H3C (module note): rack 32, slot 4 -> 132
    return None                       # kind 7 (second rack) and unknown kinds: not measured, so not guessed


def _int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def norm_type(t: Any) -> str:
    return re.sub(r"\s+", "", str(t or "")).upper()


def hexcol(c: Any) -> str | None:
    """"FF8800FF" / "#ff8800" -> "#FF8800"; anything else -> None."""
    if not isinstance(c, str):
        return None
    s = c.strip().lstrip("#")
    return "#" + s[:6].upper() if re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", s) else None


def _nonzero_id(v: Any) -> bool:
    s = str(v or "").strip()
    return bool(s) and set(s) != {"0"}


def colour_confirmed(tray: dict[str, Any]) -> bool:
    """Is this tray's reported colour evidence? Only for a reel the printer READ (an RFID tag: a non-zero ``tag_uid`` or
    ``tray_uuid``). A generic spool's colour is whatever was last typed in (module note)."""
    return _nonzero_id(tray.get("tag_uid")) or _nonzero_id(tray.get("tray_uuid"))


def tray_weight_g(tray: dict[str, Any]) -> float | None:
    """The reel size the tray reports (``tray_weight``, a string of grams: "1000"), or None when it says nothing useful.
    "0" (an untagged reel nobody sized, measured on the A1 fixture) is None, never a reel of nothing. Used only as the
    full weight when the customer says how full a reel is (FULLNESS-SPEC), never as what is LEFT on it."""
    v = tray.get("tray_weight")
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 10.0 <= f <= 10000.0 else None


def unit_numbers(state: dict[str, Any]) -> dict[int, int]:
    """``ams_id`` -> the number a person sees ("AMS 1"), 1-based, in the order of the printer's own unit ids. Pure.

    NOT ``ams_id + 1``. That is right for a classic AMS (ids 0-3), but the H3C reports its AMS 3H rack as ``ams_id`` 32
    (measured), and "AMS 33, slot 5" (or the hub's flat "Slot 516") is a number nobody has on their printer. Counting
    the units the printer reports gives "AMS 1" there and still "AMS 1".."AMS 4" for a classic set of four."""
    ids = sorted({uid for unit in (state.get("ams") or {}).get("ams") or [] if (uid := _int(unit.get("id"))) is not None})
    return {uid: i + 1 for i, uid in enumerate(ids)}


def place_label(numbers: dict[int, int], ams_id: int, slot_id: int) -> str:
    """"AMS 1, slot 5": what to call a tray on screen. Both wire numbers count from 0; people count from 1."""
    return f"AMS {numbers.get(ams_id, ams_id + 1)}, slot {slot_id + 1}"


EXTERNAL_SPOOL_LABEL = "External spool"


def loaded_trays(state: dict[str, Any], tools_by_slot: dict[tuple[int, int], int] | None = None) -> list[dict[str, Any]]:
    """Every tray with a reel in it, from the printer's own report. ``slot`` is the number ``materials[]`` uses (the
    hub's, ``unit * 4 + tray`` or ``unit * 16 + tray`` when any unit is wider than four); ``mapping_id`` is Bambu's
    ``ams_mapping`` number, None when the AMS kind was not reported (a start is then refused, not guessed); ``tool`` is
    the PrintTool this tray feeds (its slot on an AMS 3H; else what the printer's per-nozzle report names; else None)."""
    units = (state.get("ams") or {}).get("ams") or []
    wide = any((_int(t.get("id")) or 0) >= 4 for u in units for t in (u.get("tray") or []))
    numbers = unit_numbers(state)
    out = []
    for unit in units:
        uid = _int(unit.get("id"))
        if uid is None:
            continue
        kind = ams_kind(unit)
        for tray in unit.get("tray") or []:
            tid = _int(tray.get("id"))
            if tid is None or not tray.get("tray_type"):
                continue
            tool = tid if kind in RACK_KINDS else (tools_by_slot or {}).get((uid, tid))
            remain = tray.get("remain")
            out.append({"slot": uid * (16 if wide else 4) + tid, "ams_id": uid, "slot_id": tid,
                        "label": place_label(numbers, uid, tid),
                        "ams_kind": AMS_KIND_NAMES.get(kind) if kind is not None else None,
                        "mapping_id": flat_index(kind, uid, tid), "tool": tool,
                        "type": str(tray.get("tray_type") or "") or None,
                        "name": tray.get("tray_sub_brands") or tray.get("tray_type") or None,
                        "colour_hex": hexcol(tray.get("tray_color")),
                        "filament_id": (str(tray.get("tray_info_idx")).strip() or None) if tray.get("tray_info_idx") else None,
                        "remaining_pct": remain if isinstance(remain, int) and 0 <= remain <= 100 else None,
                        "colour_confirmed": colour_confirmed(tray)})
    return out


def used(f: dict[str, Any]) -> bool:
    g, m = f.get("used_g"), f.get("used_m")
    if g is None and m is None:
        return True
    return bool((g or 0) > 0 or (m or 0) > 0)


def tool_ok(f: dict[str, Any], t: dict[str, Any]) -> bool:
    """Can this tray feed this sliced filament, as far as the TOOL goes? Always, unless ``TRAY_IS_TOOL`` and both name a
    different tool."""
    if not TRAY_IS_TOOL:
        return True
    return f.get("tool") is None or t.get("tool") is None or f["tool"] == t["tool"]


def colour_band(a: str | None, b: str | None) -> str | None:
    n = colour_match.nearness(colour_match.delta_e(a, b))
    return n["band"] if n else None


_FORBIDDEN = 1e6       # the cost of a pairing that may not happen (wrong material, wrong tool, a tray that cannot be named)
_UNKNOWN_COLOUR = 100.0


def _assign(cost: list[list[float]]) -> list[int | None]:
    """Row -> column minimising the total, one-to-one (the Hungarian method). Needs rows <= columns. Pure."""
    n, m = len(cost), len(cost[0]) if cost else 0
    if n == 0 or m == 0:
        return [None] * n
    inf = float("inf")
    u, v, p, way = [0.0] * (n + 1), [0.0] * (m + 1), [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = [inf] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], inf, 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    out: list[int | None] = [None] * n
    for j in range(1, m + 1):
        if p[j]:
            out[p[j] - 1] = j - 1
    return out


def pickable(f: dict[str, Any], t: dict[str, Any]) -> bool:
    """Could this tray be chosen for this sliced filament at all: the same material, a tool it may feed, and a tray the
    start request can name."""
    return t.get("mapping_id") is not None and norm_type(t.get("type")) == norm_type(f.get("type")) and tool_ok(f, t)


def suggest_trays(filaments: list[dict[str, Any]], trays: list[dict[str, Any]],
                  chosen: dict[Any, Any] | None = None) -> dict[int, dict[str, Any]]:
    """A suggested tray for every used filament, by COLOUR. Pure; nothing is sent and nothing is decided for him.

    -> filament id -> ``{head, basis, match: {band, phrase}|None, missing, shared, uncertain}``.

    A tray whose colour is not confirmed (an untagged reel) is PROPOSED from the colour the printer reports, never called
    a match and never makes a colour ``missing``: such a row is ``uncertain`` with basis ``reported_colour`` (since;
    before, it had no suggestion at all and every row read "Choose a tray").

    The tray chosen when the file was sliced is kept when it can still be picked AND is still that colour (a reel swapped
    since is not kept). The rest are paired one-to-one, minimising the total colour difference, so two colours never
    share a reel while there are reels enough. Only when a colour has no pickable tray left does it share its nearest
    (``shared``). ``missing`` says the suggested tray is not that colour, or that nothing loaded can take it at all."""
    by_slot = {t["slot"]: t for t in trays}
    picked = {str(k): v for k, v in (chosen or {}).items()}
    out: dict[int, dict[str, Any]] = {}
    taken: set[int] = set()

    def sure(t: dict[str, Any]) -> bool:
        return t.get("colour_confirmed", True) is not False

    # ANY UNTAGGED REEL: PROPOSE FROM THE COLOURS THE PRINTER REPORTS, AND SAY THEY ARE UNCONFIRMED (on six red "Choose a tray"
    # rows: the app must still propose the best match per colour, with an "unconfirmed" marker, and he confirms or changes it).
    # Until then an untagged reel was never suggested at all, because pairing the few TAGGED colours alone put green on the
    # glow-yellow reel when the user had loaded it elsewhere. The cure for that is to rank EVERY reel by what the printer reports,
    # so a typed-in colour competes on equal terms, never to rank only the tagged ones. A row on an untagged reel is `uncertain`,
    # has no colour verdict and is never `missing`.
    guessing = any(not sure(t) for t in trays)

    def dist(f: dict[str, Any], t: dict[str, Any]) -> float:
        if not sure(t) and not guessing:
            return _UNKNOWN_COLOUR
        d = colour_match.delta_e(f.get("colour_hex"), t.get("colour_hex"))
        return _UNKNOWN_COLOUR if d is None else d

    def cost(f: dict[str, Any], t: dict[str, Any]) -> float:
        return dist(f, t) if pickable(f, t) else _FORBIDDEN

    for f in filaments:
        s = picked.get(str(f["id"]))
        t = by_slot.get(s) if isinstance(s, int) and not isinstance(s, bool) else None
        if t is not None and s not in taken and pickable(f, t) \
                and (not sure(t) or colour_band(f.get("colour_hex"), t.get("colour_hex")) in COLOUR_OK):
            out[f["id"]] = {"head": s, "basis": "chosen_when_sliced", "shared": False}
            taken.add(s)
    rest = [f for f in filaments if f["id"] not in out]
    free = [t for t in trays if t["slot"] not in taken]
    if rest and free:
        if len(rest) <= len(free):
            got = _assign([[cost(f, t) for t in free] for f in rest])
            pairs = [(f, free[j]) for f, j in zip(rest, got) if j is not None]
        else:
            got = _assign([[cost(f, t) for f in rest] for t in free])
            pairs = [(rest[i], t) for t, i in zip(free, got) if i is not None]
        for f, t in pairs:
            if cost(f, t) < _FORBIDDEN:
                out[f["id"]] = {"head": t["slot"], "basis": "colour_match", "shared": False}
    for f in filaments:
        if f["id"] in out:
            continue
        cands = [t for t in trays if pickable(f, t)]
        if cands:
            best = min(cands, key=lambda t: dist(f, t))
            out[f["id"]] = {"head": best["slot"], "basis": "colour_match", "shared": True}
    for f in filaments:
        o = out.setdefault(f["id"], {"head": None, "basis": None, "shared": False})
        o["uncertain"] = False
        if o["head"] is None:
            o.update(match=None, missing=True)
            continue
        if not sure(by_slot[o["head"]]):
            # A PROPOSAL, NOT A VERDICT: the reel's reported colour is a typed-in label, so the row carries no colour
            # band and no "missing", and says its basis. The slicer's own choice is kept as it was.
            if o["basis"] != "chosen_when_sliced":
                o["basis"] = "reported_colour"
            o.update(match=None, missing=False, uncertain=True)
            continue
        n = colour_match.nearness(colour_match.delta_e(f.get("colour_hex"), by_slot[o["head"]].get("colour_hex")))
        o["match"] = {"band": n["band"], "phrase": n["phrase"]} if n else None
        o["missing"] = n is None or n["band"] not in COLOUR_OK
        if guessing:
            # EVEN A TAGGED REEL'S ROW IS A PROPOSAL while any reel is untagged: the colour may be loaded on a reel whose
            # colour nobody knows (the green), so "not loaded" cannot be said and the pairing as a whole is his to
            # confirm. Its band is kept: that reel's own colour is evidence.
            if o["basis"] == "colour_match":
                o["basis"] = "reported_colour"
            o.update(missing=False, uncertain=True)
    return out


def check_and_map(filaments: list[dict[str, Any]], chosen: dict[int, int], trays: list[dict[str, Any]], *,
                  allow_colour_mismatch: bool = False) -> dict[str, Any]:
    """Pair each sliced filament with its chosen tray and build Bambu's two mapping arrays. Pure.

    ``filaments``: the project's ``<filament>`` rows (``bambu_cli.read_slice_info``): id (1-based), type, colour_hex,
    tool, used_g/used_m. ``chosen``: filament id -> tray ``slot`` (the customer's choice). ``trays``: ``loaded_trays``
    read NOW. Refuses (``MappingProblem``) when a used filament has no tray, its tray is empty or not addressable, the
    tray's material differs from the sliced one, or the tray feeds a different tool from the one the file was sliced
    for. A colour that differs is refused too unless ``allow_colour_mismatch`` (the customer said "use it anyway")."""
    by_slot = {t["slot"]: t for t in trays}
    count = max([f["id"] for f in filaments] + [0])
    v0, v1 = [-1] * count, [dict(UNUSED) for _ in range(count)]
    pairs, colour_notes = [], []
    for f in sorted(filaments, key=lambda r: r["id"]):
        if not used(f):
            continue
        n = f["id"]
        if n not in chosen:
            raise MappingProblem(f"Filament {n} ({f.get('type') or 'unknown'}) has no tray chosen, so the printer would "
                                 "not know which reel to use.", "Choose a loaded tray for every colour, then start again.",
                                 filament=n)
        t = by_slot.get(chosen[n])
        if t is None:
            raise MappingProblem(f"The tray chosen for filament {n} is empty now, or the printer no longer reports it.",
                                 "Load the reel or choose another tray, then start again.", filament=n, slot=chosen[n])
        if t["mapping_id"] is None:
            raise MappingProblem("The printer did not say what kind of AMS that tray is in, so PrinterPilot cannot address "
                                 "it in a start request.", "Start this print from the printer's screen or Bambu Studio "
                                 "for now. Nothing was started.", filament=n)
        if norm_type(t["type"]) != norm_type(f.get("type")):
            raise MappingProblem(f"Filament {n} was sliced for {f.get('type') or 'an unknown material'}, but the tray "
                                 f"chosen for it holds {t['type'] or 'an unknown material'}.",
                                 "Load the right material, or slice again for what is loaded. Nothing was started.",
                                 filament=n, slot=t["slot"])
        if not tool_ok(f, t):
            raise MappingProblem(f"This file was sliced to print filament {n} with PrintTool {f['tool'] + 1}, but the "
                                 f"tray chosen for it feeds PrintTool {t['tool'] + 1}.",
                                 "Slice it again with the trays loaded now. Nothing was started.", filament=n)
        band = colour_band(f.get("colour_hex"), t["colour_hex"])
        if band not in COLOUR_OK and t.get("colour_confirmed", True):
            # An untagged reel's reported colour is not evidence (module note): it neither refuses nor reassures.
            what = (f"Filament {n} was sliced as {f.get('colour_hex') or 'an unknown colour'} and the tray chosen holds "
                    f"{t['colour_hex'] or 'a colour the printer did not report'}.")
            if not allow_colour_mismatch:
                raise MappingProblem(what, "Choose the matching tray, or say to use this colour anyway.",
                                     filament=n, slot=t["slot"], colour_mismatch=True)
            colour_notes.append(what + " Used anyway, as asked.")
        v0[n - 1] = t["mapping_id"]
        v1[n - 1] = {"ams_id": t["ams_id"], "slot_id": t["slot_id"]}
        pairs.append({"filament": n, "slot": t["slot"], "tool": t["tool"], "colour_band": band})
    if not pairs:
        raise MappingProblem("This file uses no filament the hub can see.", "Slice it again. Nothing was started.")
    return {"ams_mapping": v0, "ams_mapping2": v1, "use_ams": True, "pairs": pairs, "notes": colour_notes}


def project_file_payload_multi(name: str, *, md5: str | None, ams_mapping: list[int],
                               ams_mapping2: list[dict[str, int]], url_prefix: str, plate_gcode: str) -> dict[str, Any]:
    """The ``project_file`` request for a multi-tool Bambu. The single-nozzle fields are the A1 ones the driver already
    builds (``bambu.project_file_payload``); added for the H3C, per the community-captured shape (module note):
    ``file``, ``md5`` (the plate G-code's, upper case, as the P2S capture carries), ``ams_mapping2`` and
    ``bed_type: "auto"`` (what Bambu Studio passes, ``SelectMachine.cpp:3744``). No ``nozzle_mapping``: Bambu Studio sends
    it only with dynamic nozzle mapping on (``SelectMachine.cpp:3710-3722``), and the slice turns that off."""
    stem = name
    for suffix in (".gcode.3mf", ".3mf", ".gcode"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    body: dict[str, Any] = {
        "sequence_id": "0", "command": "project_file", "param": plate_gcode, "url": url_prefix + name, "file": name,
        "subtask_name": stem, "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0",
        "use_ams": True, "ams_mapping": list(ams_mapping), "ams_mapping2": [dict(x) for x in ams_mapping2],
        "bed_type": "auto", "timelapse": False, "bed_leveling": True, "flow_cali": True, "vibration_cali": False,
        "layer_inspect": True, "auto_recovery": True}
    if md5:
        body["md5"] = md5.upper()
    return {"print": body}


def job_tray_mapping(state: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The running job's own filament -> tray map, from the printer's report (``print.mapping``, each entry ``(ams_id
    << 8) | slot_id``; measured on the H3C). ``[{filament, slot, label}]`` with ``slot`` in the hub's
    ``materials[]`` numbering, unused entries left out; None when the report carries none. Pure."""
    raw = state.get("mapping")
    if not isinstance(raw, list) or not raw:
        return None
    units = (state.get("ams") or {}).get("ams") or []
    wide = any((_int(t.get("id")) or 0) >= 4 for u in units for t in (u.get("tray") or []))
    numbers = unit_numbers(state)
    out = []
    for i, v in enumerate(raw):
        v = _int(v)
        if v is None or v < 0 or v >= 0xFF00:
            continue
        ams_id, slot_id = v >> 8, v & 0xFF
        if ams_id == 255 or slot_id == 255:
            continue
        out.append({"filament": i + 1, "slot": ams_id * (16 if wide else 4) + slot_id,
                    "label": place_label(numbers, ams_id, slot_id)})
    return out


# ---- (wave 3a) SET A REEL'S COLOUR: which trays may be changed, and the message that does it --------------------------
# ONE new printer command this wave: MQTT `print.command = "ams_filament_setting"`. Shape and field names from
# ha-bambulab (MIT, greghesp/ha-bambulab, pybambu/commands.py:117-128). EVERY field other than the colour is echoed
# from the tray's current report, so only the colour changes, and there is deliberately NO `extrusion_cali_sel`: the
# filament profile is unchanged, so the pressure-advance choice stays as it is. NOT YET SENT TO A REAL PRINTER.
SETTABLE_COLOUR_MODELS = ("a1", "h3c")      # the user's two Bambu printers; any other model says so in words
EXTERNAL_TRAY = 254
EXTERNAL_AMS_ID = 255


class ColourProblem(Exception):
    """A colour change that cannot be made, in a sentence a person can read. `fix` says what to do instead."""
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


def normalise_colour(value: Any) -> str:
    """"#1e90ff" / "1E90FF" -> "1E90FF". Anything else raises ColourProblem (six hex digits only, no alpha)."""
    s = str(value or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", s):
        raise ColourProblem("The colour must be six hex digits, like #1E90FF.", "Pick a colour from the list.")
    return s.upper()


def resolve_slot(state: dict[str, Any], slot: Any) -> dict[str, Any] | None:
    """The hub's `slot` number -> where it lives on the printer: ``{ams_id, tray_id, tray, external, virtual}``.

    Numbering is exactly `parse_status`'s (``unit*4+tray``, or ``unit*16+tray`` when any unit is wider than four; 254 is
    the external spool). None when the live report has no such LOADED tray. An H3C rack slot that is only a 2.85 mm
    `vir_slot` stand-in comes back with ``virtual: True`` and its tray empty-typed, so the caller can refuse it in words."""
    s = _int(slot)
    if s is None:
        return None
    if s == EXTERNAL_TRAY:
        vt = state.get("vt_tray")
        if isinstance(vt, dict) and vt.get("tray_type"):
            return {"ams_id": EXTERNAL_AMS_ID, "tray_id": EXTERNAL_TRAY, "tray": vt, "external": True, "virtual": False}
        return None
    units = (state.get("ams") or {}).get("ams") or []
    wide = any((_int(t.get("id")) or 0) >= 4 for u in units for t in (u.get("tray") or []))
    for unit in units:
        uid = _int(unit.get("id"))
        if uid is None:
            continue
        for tray in unit.get("tray") or []:
            tid = _int(tray.get("id"))
            if tid is None or uid * (16 if wide else 4) + tid != s:
                continue
            if tray.get("tray_type"):
                return {"ams_id": uid, "tray_id": tid, "tray": tray, "external": False, "virtual": False}
            if ams_kind(unit) in RACK_KINDS:
                vir = state.get("vir_slot")
                if isinstance(vir, list) and any(isinstance(e, dict) and _int(e.get("id")) == 255 - tid for e in vir):
                    return {"ams_id": uid, "tray_id": tid, "tray": tray, "external": False, "virtual": True}
            return None
    return None


def job_slots(state: dict[str, Any], feeding: tuple[int, int] | None = None) -> set[int]:
    """Slots the RUNNING job uses: every tray in its own filament map (``print.mapping``), plus the one feeding the head
    now (`feeding`, unit and tray as `bambu._feeding_slot` reads it). Pure."""
    out = {m["slot"] for m in job_tray_mapping(state) or []}
    if feeding is not None:
        units = (state.get("ams") or {}).get("ams") or []
        wide = any((_int(t.get("id")) or 0) >= 4 for u in units for t in (u.get("tray") or []))
        out.add(feeding[0] * (16 if wide else 4) + feeding[1])
    if str((state.get("ams") or {}).get("tray_now")) == str(EXTERNAL_TRAY):
        out.add(EXTERNAL_TRAY)
    return out


def colour_settable(state: dict[str, Any], slot: Any, model: str, *, active: bool = False,
                    in_use: set[int] | None = None) -> tuple[bool, str | None]:
    """May this reel's colour be set from the app? ``(settable, plain sentence when not)``. Pure.

    `active`: the printer is printing or paused. `in_use`: slots the running job uses (`job_slots`). A tray the job uses is
    not offered at all while it runs ("Change this colour after the print"); any other tray IS offered, and the executor
    answers it with the confirm card."""
    if model not in SETTABLE_COLOUR_MODELS:
        return False, "Set the colour on the printer's screen."
    r = resolve_slot(state, slot)
    if r is None:
        return False, "That slot is empty."
    tray = r["tray"]
    if r["virtual"]:
        return False, "Set the colour on the printer's screen. This reel type has not been checked yet."
    if r["external"] and model != "a1":
        return False, "Set the colour on the printer's screen. The external spool has not been checked on this printer yet."
    if colour_confirmed(tray):
        return False, "Colour read from the reel's tag."
    if active and in_use and _int(slot) in in_use:
        return False, "Change this colour after the print."
    if not str(tray.get("tray_type") or "").strip() or not str(tray.get("tray_info_idx") or "").strip():
        return False, "Set the material on the printer first."
    return True, None


def slot_colour_payload(state: dict[str, Any], slot: Any, colour_hex: Any, model: str) -> dict[str, Any]:
    """The `ams_filament_setting` message, every non-colour field echoed from the tray's current report. Raises
    ColourProblem (-> 422) for a reel that may not be changed. Pure; sends nothing. `sequence_id` is replaced at send."""
    colour = normalise_colour(colour_hex)
    ok, why = colour_settable(state, slot, model)
    if not ok:
        raise ColourProblem(why or "That colour cannot be changed.", "Set it on the printer's screen.")
    r = resolve_slot(state, slot)
    assert r is not None
    t = r["tray"]
    msg = {"print": {"sequence_id": "0", "command": "ams_filament_setting",
                     "ams_id": r["ams_id"], "tray_id": r["tray_id"], "tray_color": colour + "FF",
                     "tray_info_idx": str(t.get("tray_info_idx")).strip(),
                     "tray_type": str(t.get("tray_type")).strip(),
                     "nozzle_temp_min": _temp_field(t.get("nozzle_temp_min")),
                     "nozzle_temp_max": _temp_field(t.get("nozzle_temp_max"))}}
    # `setting_id` keeps the tray linked to its filament profile. Bambu Studio sends it (DeviceManager.cpp
    # `command_ams_filament_settings`: j["print"]["setting_id"] = setting_id) and reads it back off the tray report
    # (DevFilaSystem.cpp: ParseVal(j_tray, "setting_id", ...)). ha-bambulab's template omits it. Echoed from the report
    # when the tray carries one, and left out when it does not: never invented, never sent empty.
    sid = str(t.get("setting_id") or "").strip()
    if sid:
        msg["print"]["setting_id"] = sid
    return msg


def _temp_field(v: Any) -> int:
    n = _int(v)
    if n is None:
        try:
            n = int(float(v))
        except (TypeError, ValueError):
            n = 0
    return n


def slot_colour_form(payload: dict[str, Any]) -> str:
    """The canonical form for the audit line: ``BAMBU_AMS_FILAMENT_SETTING AMS=<uid> TRAY=<tid> COLOR=<RRGGBB>``."""
    p = payload["print"]
    return f"BAMBU_AMS_FILAMENT_SETTING AMS={p['ams_id']} TRAY={p['tray_id']} COLOR={str(p['tray_color'])[:6]}"


# ---- (wave 3b) AMS HUMIDITY: `ams_units[]` ---------------------------------------------------------------------------
# WHAT THE PRINTERS REPORT (checked): the AMS lite (A1) has NO sensor: the user's captured A1 report says humidity,
# humidity_raw "0", temp "0.0", dry_time 0, a placeholder. A classic AMS 2 Pro / HT reports a flat `humidity_raw` (1-100 %),
# `temp` and `dry_time`. The AMS 3H (a rack, RACK_KINDS) reports per ZONE in `zone_info[]` (`zone_id`, `zone_slots`,
# `humidity_raw`, `temp`, `dry_time`, `dry_setting{dry_temperature, dry_duration, dry_filament}`); its flat fields read 0 and
# are NEVER used. Source: ha-bambulab tests/pybambu/H3C_AMS3H.json (MIT, greghesp/ha-bambulab), kept as
# tests/fixtures/h3c_ams3h_habambulab.json. NOT YET CHECKED AGAINST THE USER'S H3C: its rows say `unverified: true`.
AMS_UNIT_KINDS = {1: "ams", 2: "ams_lite", 3: "ams_2_pro", 4: "ams_ht", 5: "ams_lite", 6: "ams_3h", 7: "ams_3h"}
NO_SENSOR_KINDS = (2, 5)
#: A single jump of more than this many points between consecutive readings is ignored once (ha-bambulab models.py).
SPIKE_POINTS = 5


def _humidity_pct(v: Any) -> int | None:
    n = _int(v)
    if n is None:
        try:
            n = int(float(v))
        except (TypeError, ValueError):
            return None
    return n if 1 <= n <= 100 else None


def _temp_c(v: Any) -> float | None:
    try:
        t = float(v)
    except (TypeError, ValueError):
        return None
    return round(t, 1) if t > 0 else None


def _dry_time_min(v: Any) -> int:
    n = _int(v)
    return n if n is not None and n > 0 else 0


def humidity_readings(state: dict[str, Any]) -> dict[tuple[int, int | None], int | None]:
    """Every raw humidity reading in the report, keyed (ams_id, zone_id or None). Sanity-filtered to 1-100 (else None);
    a unit with no sensor reads None. Pure."""
    out: dict[tuple[int, int | None], int | None] = {}
    for unit in (state.get("ams") or {}).get("ams") or []:
        uid = _int(unit.get("id"))
        if uid is None:
            continue
        kind = ams_kind(unit)
        zones = unit.get("zone_info")
        if kind in RACK_KINDS or isinstance(zones, list) and zones:
            for z in zones or []:
                zid = _int(z.get("zone_id")) if isinstance(z, dict) else None
                if zid is not None:
                    out[(uid, zid)] = _humidity_pct(z.get("humidity_raw"))
        elif kind not in NO_SENSOR_KINDS:
            out[(uid, None)] = _humidity_pct(unit.get("humidity_raw"))
        else:
            out[(uid, None)] = None
    return out


def filter_spikes(memory: dict[Any, dict[str, Any]], readings: dict[Any, int | None]) -> dict[Any, int | None]:
    """The reading to USE for each key. One call per printer REPORT (not per poll), `memory` kept by the caller.

    A first reading is taken. A reading more than SPIKE_POINTS from the last accepted one is ignored ONCE (the last accepted
    value stands); if the next report still differs, the change is real and is taken. None readings pass through and keep
    the last accepted value for later comparison."""
    out: dict[Any, int | None] = {}
    for key, r in readings.items():
        m = memory.setdefault(key, {"last": None, "skipped": False})
        if r is None:
            out[key] = None
            continue
        last = m["last"]
        if last is not None and abs(r - last) > SPIKE_POINTS and not m["skipped"]:
            m["skipped"] = True
            out[key] = last
            continue
        m["last"], m["skipped"] = r, False
        out[key] = r
    return out


def ams_units(state: dict[str, Any], accepted: dict[Any, int | None] | None = None) -> list[dict[str, Any]] | None:
    """The printer payload's `ams_units[]`, or None when the printer reports no AMS (the key is then left out).

    `accepted` is `filter_spikes`' answer for the same report; without it the raw (sanity-filtered) readings are used.
    ``{unit, label, kind, humidity_pct, temp_c, zones, drying, sensor, unverified?}`` as in the wave 3 spec. Pure."""
    units = (state.get("ams") or {}).get("ams") or []
    if not units:
        return None
    raw = humidity_readings(state)
    use = (lambda k: accepted.get(k) if accepted is not None and k in accepted else raw.get(k))
    wide = any((_int(t.get("id")) or 0) >= 4 for u in units for t in (u.get("tray") or []))
    numbers = unit_numbers(state)
    out = []
    for unit in units:
        uid = _int(unit.get("id"))
        if uid is None:
            continue
        kind = ams_kind(unit)
        sensor = kind not in NO_SENSOR_KINDS
        row: dict[str, Any] = {"unit": numbers.get(uid, uid + 1), "label": f"AMS {numbers.get(uid, uid + 1)}",
                               "kind": AMS_UNIT_KINDS.get(kind, "ams") if kind is not None else "ams",
                               "ams_id": uid, "humidity_pct": None, "temp_c": None, "zones": None, "drying": None,
                               "sensor": sensor}
        if kind in RACK_KINDS:
            row["unverified"] = True       # until the live H3C's screen has been compared (spec, "Verification")
        if not sensor:
            out.append(row)
            continue
        zinfo = [z for z in (unit.get("zone_info") or []) if isinstance(z, dict) and _int(z.get("zone_id")) is not None]
        if kind in RACK_KINDS or zinfo:
            zones = []
            for z in zinfo:
                zid = _int(z.get("zone_id"))
                slots = [uid * (16 if wide else 4) + t for t in (_int(s) for s in z.get("zone_slots") or []) if t is not None]
                zones.append({"zone": zid, "slots": slots, "humidity_pct": use((uid, zid)), "temp_c": _temp_c(z.get("temp"))})
            row["zones"] = zones
            known = [z for z in zones if z["humidity_pct"] is not None]
            worst = max(known, key=lambda z: z["humidity_pct"]) if known else None
            row["humidity_pct"] = worst["humidity_pct"] if worst else None
            row["temp_c"] = (worst or {}).get("temp_c") if worst else next((z["temp_c"] for z in zones if z["temp_c"]), None)
            dry = [z for z in zinfo if _dry_time_min(z.get("dry_time")) > 0]
            if dry:
                z = max(dry, key=lambda zz: _dry_time_min(zz.get("dry_time")))
                setting = z.get("dry_setting") if isinstance(z.get("dry_setting"), dict) else {}
                t = _int(setting.get("dry_temperature"))
                row["drying"] = {"active": True, "remaining_min": _dry_time_min(z.get("dry_time")),
                                 "temp_c": t if t is not None and t > 0 else None,
                                 "material": str(setting.get("dry_filament") or "") or None}
            else:
                row["drying"] = {"active": False, "remaining_min": None, "temp_c": None, "material": None}
        else:
            row["humidity_pct"] = use((uid, None))
            row["temp_c"] = _temp_c(unit.get("temp"))
            mins = _dry_time_min(unit.get("dry_time"))
            row["drying"] = ({"active": True, "remaining_min": mins, "temp_c": None, "material": None} if mins
                             else {"active": False, "remaining_min": None, "temp_c": None, "material": None})
        out.append(row)
    return out or None
