"""Settings for ONE object on the plate, and height-range modifiers ("from 20 mm to 30 mm use these settings").

OrcaSlicer lets a customer give one object its own settings (100% infill, more walls) and add a height range to an
object. It keeps both INSIDE the project file, and its command line honours them. So the hub never invents a mechanism:
it writes a temporary copy of the customer's model whose project carries those settings in exactly the form Orca's own
"Save project" writes, and slices that copy. The customer's file is never edited.

THE FORMAT, MEASURED ON THE REAL ORCA 2.4.2, not guessed:

* Per-object settings are ``<metadata key="K" value="V"/>`` lines directly inside ``<object id="N">`` in
  ``Metadata/model_settings.config`` (own MakerWorld files carry the same lines on PARTS, e.g. the macaroon's ``CenSup.stl``:
  ``sparse_infill_density 0%``, ``wall_loops 1``). ``N`` is the object's id in ``3D/3dmodel.model``.
* Height ranges are ``Metadata/layer_config_ranges.xml``: ``<objects><object id="I"><range min_z= max_z=><option
  opt_key="K">V</option>...``. ``I`` is the object's 1-BASED POSITION in the project, not its id (Orca's own export of
  a project with two objects with ids 2 and 4 wrote ``id="1"`` for the first). Orca read our file and wrote it back
  unchanged through ``--export-3mf``.
* EVERY RANGE MUST CARRY ``layer_height``. A range without it makes Orca 2.4.2 CRASH (exit 139, a segmentation fault,
  nothing printed). Orca's own editor always writes one, so the hub always does too: the customer's value if they gave
  one, else the object's own, else the print preset's.
* An STL (or any file Orca can open that is not an Orca/Bambu project) is first turned into Orca's own project format
  by Orca itself (``runner.export_3mf``), so the file we add settings to is always one Orca wrote.

WHICH SETTINGS ONE OBJECT MAY CARRY is Orca's own split, read from ``PrintConfig.hpp`` (data/orca-object-keys-<tag>.json,
one per OrcaSlicer release, written by ``hub/scripts/orca_object_keys_gen.py``; the release that slices picks the file):
``PrintObjectConfig`` keys can be set per object; ``PrintRegionConfig`` keys per object and per height range (plus
``layer_height``, which a range always carries). Anything else (skirt, prime tower, print order, travel speed...) is a
whole-plate setting: Orca reads it from the print preset only, so setting it on one object would silently do nothing,
and is refused in a sentence naming it.

THREAT MODEL: accidents (a key that cannot apply, a typo, an object that is not in the file), not a hostile caller.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping
from xml.sax.saxutils import escape, quoteattr

SETTINGS = "Metadata/model_settings.config"
RANGES = "Metadata/layer_config_ranges.xml"
MODEL = "3D/3dmodel.model"
MAX_XML_BYTES = 64 * 1024 * 1024
DATA_DIR = Path(__file__).with_name("data")
MESH_EXTS = (".stl", ".obj", ".amf", ".step", ".stp")

# Metadata on an object or part that describes the geometry, not a setting.
_STRUCTURAL = {"name", "matrix", "source_file", "source_object_id", "source_volume_id", "source_offset_x",
               "source_offset_y", "source_offset_z"}


class ObjectSettingsError(Exception):
    def __init__(self, status: int, reason: str, fix: str = "", **extra: Any):
        super().__init__(reason)
        self.status, self.reason, self.fix, self.extra = status, reason, fix, extra


# ------------------------------------------------------------------------------------------ which keys may apply
def object_keys_path(tag: str | None = None) -> Path | None:
    """The object/range split for ONE OrcaSlicer release: ``data/orca-object-keys-<tag>.json``. ``tag`` is the release
    tag (``"v2.5.1"``); by default the release the hub slices with right now (``orca_choice.active().tag``: 2.5.1, or
    2.4.2 while the way-back flag is set). Never "the newest file in the folder": with the way-back flag set, 2.4.2 must
    be checked against 2.4.2's own split. None when that release's file is missing."""
    if tag is None:
        from . import orca_choice
        tag = orca_choice.active().tag
    tag = tag if tag.startswith("v") else "v" + tag
    p = DATA_DIR / f"orca-object-keys-{tag}.json"
    return p if p.is_file() else None


_KEYS_CACHE: dict[str, tuple[frozenset[str], frozenset[str]]] = {}


def object_and_region_keys(tag: str | None = None) -> tuple[frozenset[str], frozenset[str]]:
    """-> (keys one object may carry, keys one height range may carry) for the release ``tag`` (default: the one the
    hub slices with). Empty sets if the data file is missing, which refuses every per-object setting rather than
    letting one through that may do nothing."""
    p = object_keys_path(tag)
    if p is None:
        return frozenset(), frozenset()
    hit = _KEYS_CACHE.get(str(p))
    if hit is None:
        d = json.loads(p.read_text(encoding="utf-8"))
        region = frozenset(d.get("region") or ())
        hit = (frozenset(d.get("object") or ()) | region, region | {"layer_height"})
        _KEYS_CACHE[str(p)] = hit
    return hit


# ------------------------------------------------------------------------------------------ reading a model
def _num(s: Any) -> float | None:
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _meta(el: ET.Element) -> dict[str, str]:
    return {m.get("key"): m.get("value", "") for m in el.findall("metadata") if m.get("key")}


def _read(z: zipfile.ZipFile, name: str) -> bytes | None:
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_XML_BYTES:
        raise ObjectSettingsError(422, f"The {name} part of this file is too large to read.",
                                  "Open it in your slicer and save it again.")
    return z.read(info)


def is_orca_project(path: Path) -> bool:
    """A 3MF Orca (or Bambu Studio) wrote: it has the per-object settings file the slicer reads."""
    if path.suffix.lower() != ".3mf":
        return False
    try:
        with zipfile.ZipFile(path) as z:
            return SETTINGS in z.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def read_ranges(xml: bytes | None) -> dict[int, list[dict[str, Any]]]:
    """``layer_config_ranges.xml`` -> {1-based object position: [{from_mm, to_mm, overrides}]}."""
    out: dict[int, list[dict[str, Any]]] = {}
    if not xml:
        return out
    root = ET.fromstring(xml)
    for o in root.iter("object"):
        idx = int(o.get("id", "0"))
        for r in o.findall("range"):
            out.setdefault(idx, []).append({
                "from_mm": _num(r.get("min_z")), "to_mm": _num(r.get("max_z")),
                "overrides": {opt.get("opt_key"): (opt.text or "") for opt in r.findall("option") if opt.get("opt_key")}})
    return out


def _stl_size(path: Path) -> list[float] | None:
    try:
        from ..preview3mf import read_stl_triangles
        tris = read_stl_triangles(path)
        xyz = tris.xyz
        return [round(max(xyz[a::3]) - min(xyz[a::3]), 2) for a in range(3)]
    except Exception:                         # a size is a nicety; the object list does not depend on it
        return None


def list_objects(path: str | Path, plate: int | None = None) -> dict[str, Any]:
    """The objects OrcaSlicer will see in ``path``, each with the settings and height ranges it already carries.
    Read-only. ``id`` is what a slice request names; ``index`` is the object's 1-based position in the project."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in MESH_EXTS:
        size = _stl_size(p) if ext == ".stl" else None
        return {"model": p.name, "kind": ext.lstrip("."), "project": False,
                "objects": [{"id": 1, "index": 1, "name": p.stem, "parts": [], "overrides": {}, "ranges": [],
                             "instances": 1, "plates": [1], "size_mm": size}]}
    if ext != ".3mf":
        raise ObjectSettingsError(422, f"{p.name} is not a model file the hub can read.", "Use an STL or a 3MF.")
    try:
        with zipfile.ZipFile(p) as z:
            settings, ranges_xml, model_xml = _read(z, SETTINGS), _read(z, RANGES), None
            if settings is None:
                model_xml = _read(z, MODEL)
    except (OSError, zipfile.BadZipFile) as e:
        raise ObjectSettingsError(422, f"{p.name} could not be opened as a 3MF ({e.__class__.__name__}).",
                                  "Open it in your slicer and save it again.") from None
    try:
        ranges = read_ranges(ranges_xml)
        objects: list[dict[str, Any]] = []
        if settings is not None:
            root = ET.fromstring(settings)
            plates_of: dict[str, list[int]] = {}
            for n, pl in enumerate(root.findall("plate"), start=1):
                pid = int(_num(_meta(pl).get("plater_id")) or n)
                for mi in pl.findall("model_instance"):
                    oid = _meta(mi).get("object_id")
                    if oid is not None:
                        plates_of.setdefault(oid, []).append(pid)
            for i, o in enumerate(root.findall("object"), start=1):
                oid = o.get("id", "")
                m = _meta(o)
                parts = [{"id": int(_num(pt.get("id")) or 0), "name": _meta(pt).get("name", ""),
                          "type": pt.get("subtype", "normal_part"),
                          "overrides": {k: v for k, v in _meta(pt).items() if k not in _STRUCTURAL}}
                         for pt in o.findall("part")]
                objects.append({"id": int(oid) if oid.isdigit() else oid, "index": i, "name": m.get("name", ""),
                                "parts": parts, "overrides": {k: v for k, v in m.items() if k not in _STRUCTURAL},
                                "ranges": ranges.get(i, []), "instances": len(plates_of.get(oid, [])) or None,
                                "plates": sorted(set(plates_of.get(oid, []))), "size_mm": None})
        elif model_xml is not None:
            # A plain 3MF from another program: the objects are the ones the build places, in the order they are listed.
            root = ET.fromstring(model_xml)
            local = lambda e: e.tag.rsplit("}", 1)[-1]           # noqa: E731
            names = {o.get("id"): o.get("name") or "" for o in root.iter() if local(o) == "object"}
            seen: list[str] = []
            for it in (e for e in root.iter() if local(e) == "item"):
                oid = it.get("objectid")
                if oid and oid not in seen:
                    seen.append(oid)
            for i, oid in enumerate(seen, start=1):
                objects.append({"id": int(oid) if oid.isdigit() else oid, "index": i, "name": names.get(oid) or f"Object {i}",
                                "parts": [], "overrides": {}, "ranges": [], "instances": None, "plates": [1],
                                "size_mm": None})
    except ET.ParseError as e:
        raise ObjectSettingsError(422, f"{p.name} has a project file the hub could not read ({e}).",
                                  "Open it in your slicer and save it again.") from None
    if plate:
        objects = [o for o in objects if not o["plates"] or int(plate) in o["plates"]]
    return {"model": p.name, "kind": "3mf", "project": settings is not None, "objects": objects}


# ------------------------------------------------------------------------------------------ checking a request
@dataclass
class ObjectRequest:
    id: Any
    index: int
    name: str
    overrides: dict[str, str | None] = field(default_factory=dict)     # None = remove the object's own value
    ranges: list[dict[str, Any]] | None = None                           # None = keep the file's ranges unchanged

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "overrides": dict(self.overrides),
                "ranges": None if self.ranges is None else [dict(r) for r in self.ranges]}


def check_request(raw: Any, listing: Mapping[str, Any], reach: Any, *, rename_map: Mapping[str, str] | None = None,
                  locks: Iterable[str] = (), labels: Mapping[str, str] | None = None) -> list[ObjectRequest]:
    """Validate ``objects`` from a slice request against the model and the schema. -> normalised requests (values in
    Orca's own string form). Raises a 422 that names every refused setting and why."""
    if not isinstance(raw, list):
        raise ObjectSettingsError(422, "objects must be a list.", "Send objects as [{id, overrides, ranges}].")
    labels = labels or {}
    rmap = dict(rename_map or {})
    locks = {rmap.get(k, k) for k in locks}
    obj_keys, range_keys = object_and_region_keys()
    by_id = {str(o["id"]): o for o in listing.get("objects") or []}
    refused: list[dict[str, str]] = []
    out: list[ObjectRequest] = []
    seen: set[str] = set()

    def name(k: str) -> str:
        return labels.get(k) or k

    def one_key(k: Any, v: Any, where: str, allowed: frozenset[str], kind: str) -> tuple[str, str | None] | None:
        if not isinstance(k, str) or not k:
            refused.append({"key": str(k), "where": where, "reason": "A setting name must be text."})
            return None
        k2 = rmap.get(k, k)
        if k2 in locks:
            refused.append({"key": k, "where": where, "reason": f"{name(k2)} is locked, so it cannot be changed."})
            return None
        if v is None and kind == "object":
            return k2, None
        why = reach.why_not(k2) if reach is not None and getattr(reach, "ready", False) else \
            f"{k} cannot be checked: this install has no list of slicer settings."
        d = reach.schema.keys.get(k2) if why is None else None
        if why is None and (d is None or d.scope != "process"):
            why = (f"{name(k2)} is a printer or filament setting, not a print setting, so one object cannot have "
                   "its own value.")
        if why is None and k2 not in allowed:
            why = (f"{name(k2)} applies to the whole plate in OrcaSlicer, so one object cannot have its own value. "
                   "Change it in the print settings instead." if kind == "object" else
                   f"{name(k2)} cannot change part-way up an object in OrcaSlicer, so a height range cannot "
                   "carry it. Set it on the whole object instead.")
        if why:
            refused.append({"key": k, "where": where, "reason": why})
            return None
        ver = reach.check(k2, v)
        if not ver.ok:
            refused.append({"key": k, "where": where, "reason": ver.reason})
            return None
        return k2, str(ver.value)

    for n, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict) or "id" not in entry:
            raise ObjectSettingsError(422, f"Object {n} in the request has no id.",
                                      "Use the ids from POST /v1/slicer/objects.")
        oid = str(entry["id"])
        obj = by_id.get(oid)
        if obj is None:
            raise ObjectSettingsError(422, f"This model has no object with id {entry['id']}.",
                                      "Use the ids from POST /v1/slicer/objects for this file.",
                                      known_ids=[o["id"] for o in listing.get("objects") or []])
        if oid in seen:
            raise ObjectSettingsError(422, f"Object {entry['id']} is listed twice.", "Send each object once.")
        seen.add(oid)
        label = obj.get("name") or f"object {oid}"
        req = ObjectRequest(obj["id"], int(obj["index"]), label)
        ov = entry.get("overrides") or {}
        if not isinstance(ov, dict):
            raise ObjectSettingsError(422, f"overrides for {label} must be an object of setting: value.")
        for k, v in ov.items():
            got = one_key(k, v, label, obj_keys, "object")
            if got:
                req.overrides[got[0]] = got[1]
        if "ranges" in entry and entry["ranges"] is not None:
            rs = entry["ranges"]
            if not isinstance(rs, list):
                raise ObjectSettingsError(422, f"ranges for {label} must be a list.",
                                          "Send ranges as [{from_mm, to_mm, overrides}].")
            req.ranges = []
            spans: list[tuple[float, float]] = []
            for r in rs:
                lo, hi = (_num(r.get("from_mm")), _num(r.get("to_mm"))) if isinstance(r, dict) else (None, None)
                if lo is None or hi is None or lo < 0 or hi <= lo:
                    raise ObjectSettingsError(422, f"A height range on {label} needs from_mm and to_mm, with to_mm "
                                              "above from_mm and neither below zero.", "For example 20 to 30.")
                if any(lo < b and a < hi for a, b in spans):
                    raise ObjectSettingsError(422, f"Two height ranges on {label} overlap ({lo:g} to {hi:g} mm).",
                                              "OrcaSlicer needs the ranges on one object to be separate.")
                spans.append((lo, hi))
                where = f"{label}, {lo:g} to {hi:g} mm"
                rov = r.get("overrides") or {}
                if not isinstance(rov, dict) or not rov:
                    raise ObjectSettingsError(422, f"The height range {where} changes nothing.",
                                              "Give it at least one setting in overrides.")
                clean: dict[str, str] = {}
                for k, v in rov.items():
                    got = one_key(k, v, where, range_keys, "range")
                    if got:
                        clean[got[0]] = str(got[1])
                req.ranges.append({"from_mm": lo, "to_mm": hi, "overrides": clean})
        out.append(req)
    if refused:
        keys = sorted({r["key"] for r in refused})
        raise ObjectSettingsError(422, f"Some per-object settings were refused: {', '.join(keys)}. Nothing was sliced.",
                                  "Remove them or change them in the print settings instead.", refused=refused)
    return out


# ------------------------------------------------------------------------------------------ writing the copy
_OBJ_RE = re.compile(r'(<object\s+id="([^"]*)"[^>]*>)(.*?)(</object>)', re.S)
_META_KEY_RE = r'[ \t]*<metadata\s+key="{key}"\s+value="[^"]*"\s*/>[ \t]*\r?\n?'


def _edit_object_block(body: str, overrides: Mapping[str, str | None]) -> str:
    """Set (or remove) the OBJECT's own setting lines, never a part's. The object's own metadata is everything
    before its first ``<part``."""
    cut = body.find("<part")
    head, tail = (body, "") if cut < 0 else (body[:cut], body[cut:])
    for k, v in overrides.items():
        head = re.sub(_META_KEY_RE.format(key=re.escape(k)), "", head)
        if v is not None:
            line = f"    <metadata key={quoteattr(k)} value={quoteattr(str(v))}/>\n"
            # After the object's name, where Orca writes its own; else straight after the opening tag's line break.
            m = re.search(r'<metadata\s+key="name"[^>]*/>[ \t]*\r?\n', head)
            pos = m.end() if m else len(head) - len(head.lstrip("\r\n"))
            head = head[:pos] + line + head[pos:]
    return head + tail


def apply_to_settings(xml: str, reqs: Iterable[ObjectRequest]) -> str:
    want = {str(r.id): r for r in reqs if r.overrides}
    found: set[str] = set()

    def block(m: re.Match[str]) -> str:
        oid = m.group(2)
        r = want.get(oid)
        if r is None:
            return m.group(0)
        found.add(oid)
        return m.group(1) + _edit_object_block(m.group(3), r.overrides) + m.group(4)
    out = _OBJ_RE.sub(block, xml)
    missing = set(want) - found
    if missing:
        raise ObjectSettingsError(422, f"The project has no object with id {', '.join(sorted(missing))}.",
                                  "Use the ids from POST /v1/slicer/objects.")
    return out


def _fmt_z(x: float) -> str:
    return f"{x:g}" if abs(x - round(x, 6)) < 1e-9 else repr(x)


def ranges_xml(ranges: Mapping[int, list[dict[str, Any]]]) -> str:
    """In the form Orca 2.4.2 writes (and reads back unchanged): options sorted by key, one ``<object>`` per position."""
    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<objects>"]
    for idx in sorted(ranges):
        rs = ranges[idx]
        if not rs:
            continue
        lines.append(f' <object id="{idx}">')
        for r in sorted(rs, key=lambda r: r["from_mm"]):
            lines.append(f'  <range min_z="{_fmt_z(r["from_mm"])}" max_z="{_fmt_z(r["to_mm"])}">')
            for k in sorted(r["overrides"]):
                lines.append(f'   <option opt_key={quoteattr(k)}>{escape(str(r["overrides"][k]))}</option>')
            lines.append("  </range>")
        lines.append(" </object>")
    lines.append("</objects>")
    return "\n".join(lines) + "\n"


def write_project(project: str | Path, dst: str | Path, reqs: list[ObjectRequest], *,
                  layer_height: Any = None) -> dict[str, Any]:
    """Copy the Orca project ``project`` to ``dst`` with ``reqs`` written in. ``project`` must already be an Orca
    project (see ``is_orca_project``). -> a summary of what was written. ``dst`` is replaced atomically; nothing else
    is touched."""
    src, dst = Path(project), Path(dst)
    if not is_orca_project(src):
        raise ObjectSettingsError(422, f"{src.name} is not an OrcaSlicer project, so settings cannot be added to it.")
    listing = list_objects(src)
    pos = {str(o["id"]): int(o["index"]) for o in listing["objects"]}
    own_lh = {str(o["id"]): o["overrides"].get("layer_height") for o in listing["objects"]}
    tmp = dst.with_name(dst.name + ".tmp")
    written_ranges = 0
    try:
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            existing = read_ranges(_read(zin, RANGES))
            ranges = {k: list(v) for k, v in existing.items()}
            for r in reqs:
                if r.ranges is None:
                    continue
                lh = r.overrides.get("layer_height") or own_lh.get(str(r.id)) or layer_height
                fixed = []
                for rg in r.ranges:
                    ov = dict(rg["overrides"])
                    if "layer_height" not in ov:
                        if lh in (None, ""):
                            raise ObjectSettingsError(422, "A height range needs a layer height and none is known.",
                                                      "Put layer_height in the range's overrides.")
                        ov["layer_height"] = str(lh[0] if isinstance(lh, list) else lh)
                    fixed.append({**rg, "overrides": ov})
                ranges[pos[str(r.id)]] = fixed
                written_ranges += len(fixed)
            for info in zin.infolist():
                if info.filename == RANGES:
                    continue
                data = zin.read(info)
                if info.filename == SETTINGS:
                    data = apply_to_settings(data.decode("utf-8"), reqs).encode("utf-8")
                zout.writestr(info, data)
            if any(ranges.values()):
                zout.writestr(RANGES, ranges_xml(ranges))
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)
    return {"objects": [r.to_dict() for r in reqs], "ranges_written": written_ranges, "project": str(dst)}
