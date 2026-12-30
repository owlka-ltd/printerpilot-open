"""Read what a model file was prepared for. A READ, never an inference (docs/SPEC-ADAPT-FLOW.md section 1).

A ``.3mf`` from MakerWorld or Printables carries ``Metadata/project_settings.config`` (one JSON object, ~650 keys)
naming the printer, nozzle, bed and quality tier it was sliced for. A sliced ``.gcode`` repeats the same keys in
its header and config-block comments. An STL carries nothing, so ``read_origin`` returns None for it and
``why_no_origin`` says so in a sentence. We never guess a printer from a file name or from geometry.
"""
from __future__ import annotations

import json
import math
import re
import struct
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

PROJECT_SETTINGS = "Metadata/project_settings.config"
MAX_MODEL_BYTES = 300 * 1024 * 1024      # uncompressed .model XML we are willing to walk
MAX_VERTICES = 3_000_000
Pt = tuple[float, float]


@dataclass
class SourceOrigin:
    kind: str                                   # "3mf" | "gcode"
    printer_model: str | None = None            # "Bambu Lab A1"
    machine_profile: str | None = None          # printer_settings_id: "Bambu Lab A1 0.4 nozzle"
    nozzle_mm: float | None = None
    bed_polygon: list[Pt] = field(default_factory=list)
    bed_size_mm: tuple[float, float] | None = None
    printable_height_mm: float | None = None
    gcode_flavor: str | None = None
    quality_id: str | None = None               # print_settings_id: "0.20mm Standard @BBL A1"
    filament_types: list[str] = field(default_factory=list)
    filament_count: int = 0
    filament_colours: list[str] = field(default_factory=list)
    slicer: str | None = None
    slicer_version: str | None = None
    designer: str | None = None
    licence: str | None = None
    title: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["bed_polygon"] = [list(p) for p in self.bed_polygon]
        d["bed_size_mm"] = list(self.bed_size_mm) if self.bed_size_mm else None
        return d

    @property
    def printer_name(self) -> str:
        """The name to say out loud. Falls back to the machine profile, then to the slicer."""
        if self.printer_model:
            return self.printer_model
        if self.machine_profile:
            return re.sub(r"\s+\d+(\.\d+)?\s*nozzle\s*$", "", self.machine_profile, flags=re.I).strip()
        return ""

    def sentence(self) -> str:
        name = self.printer_name
        if not name:
            return "This file does not say which printer it was prepared for."
        art = "an" if name[:1].lower() in "aeiou" else "a"
        return f"This was prepared for {art} {name}."


# ------------------------------------------------------------------------------------------ helpers
def _first(v: Any) -> Any:
    return v[0] if isinstance(v, list) and v else v


def _num(v: Any) -> float | None:
    try:
        n = float(str(_first(v)).strip())
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def parse_polygon(v: Any) -> list[Pt]:
    """['0x0','500x0',...] (3mf) or '0x0,500x0,...' (gcode comment) -> [(0,0),(500,0),...]. Bad input -> []."""
    items = v if isinstance(v, list) else str(v or "").split(",")
    pts: list[Pt] = []
    for it in items:
        m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*[xX,]\s*(-?\d+(?:\.\d+)?)\s*", str(it))
        if not m:
            return []
        pts.append((float(m.group(1)), float(m.group(2))))
    return pts if len(pts) >= 3 else []


def polygon_size(pts: list[Pt]) -> tuple[float, float] | None:
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (round(max(xs) - min(xs), 2), round(max(ys) - min(ys), 2))


def _strlist(v: Any) -> list[str]:
    if isinstance(v, list):
        return [str(x) for x in v]
    if isinstance(v, str) and v:
        return [x for x in re.split(r"[;,]", v) if x != ""]
    return []


def _agreed_num(v: Any) -> float | None:
    """One number from a value a slicer may write once per extruder, in either of the two shapes it uses:
    a 3mf's JSON list `["0.4", "0.4"]`, or a G-code comment's `0.4,0.4,0.4,0.4`. Both give 0.4.

    A TOOLCHANGER with mixed sizes (`0.4,0.6`) gives None, not the first of them: there is no single nozzle the
    file was sliced for, and picking one would be a guess. This mirrors
    `drivers.moonraker.nozzle_from_config`, which returns None for the same reason on the printer's side.

    Written because Snapmaker U1 G-code says `nozzle_diameter = 0.4,0.4,0.4,0.4` -- `_num` could not read that at
    all, so `nozzle_mm` was None for every file from one of the user's three printers and the nozzle check silently
    never ran on it. BOTH shapes are handled here because the first fix handled only the comma string and broke the
    3mf path, where the value arrives already parsed as a list."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) if math.isfinite(float(v)) else None
    items = v if isinstance(v, (list, tuple)) else str(v if v is not None else "").split(",")
    parts: list[str] = []
    for item in items:
        parts += [p.strip() for p in str(item).split(",") if p.strip()]
    if not parts:
        return None
    try:
        nums = {float(p) for p in parts}
    except ValueError:
        return None
    if len(nums) != 1:
        return None                         # the extruders disagree; there is no one answer
    n = nums.pop()
    return n if math.isfinite(n) else None


def _origin_from_settings(cfg: dict[str, Any], kind: str) -> SourceOrigin:
    poly = parse_polygon(cfg.get("printable_area"))
    ftypes = _strlist(cfg.get("filament_type"))
    colours = _strlist(cfg.get("filament_colour"))
    count = len(_strlist(cfg.get("filament_settings_id"))) or len(ftypes) or len(colours)
    return SourceOrigin(
        kind=kind,
        printer_model=(str(cfg["printer_model"]).strip() or None) if cfg.get("printer_model") else None,
        machine_profile=(str(cfg["printer_settings_id"]).strip() or None) if cfg.get("printer_settings_id") else None,
        nozzle_mm=_agreed_num(cfg.get("nozzle_diameter")),
        bed_polygon=poly, bed_size_mm=polygon_size(poly),
        printable_height_mm=_num(cfg.get("printable_height")),
        gcode_flavor=(str(cfg["gcode_flavor"]).strip() or None) if cfg.get("gcode_flavor") else None,
        quality_id=(str(cfg["print_settings_id"]).strip() or None) if cfg.get("print_settings_id") else None,
        filament_types=ftypes, filament_count=count, filament_colours=colours)


# ------------------------------------------------------------------------------------------ 3mf
def read_project_settings(path: Path) -> dict[str, Any] | None:
    """The 3mf's embedded settings, or None when the file is not a zip, has no project settings, or they are not
    a JSON object. Never raises for a bad file: a file we cannot read has no origin."""
    try:
        with zipfile.ZipFile(path) as z:
            cfg = json.loads(z.read(PROJECT_SETTINGS))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, RuntimeError):
        return None
    return cfg if isinstance(cfg, dict) else None


def _model_metadata(path: Path) -> dict[str, str]:
    """Application, Designer, License, Title from the head of 3D/3dmodel.model. Best-effort; missing is fine."""
    try:
        with zipfile.ZipFile(path) as z:
            with z.open("3D/3dmodel.model") as f:
                head = f.read(65536).decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile, RuntimeError):
        return {}
    out: dict[str, str] = {}
    for m in re.finditer(r'<metadata name="([^"]+)">([^<]*)</metadata>', head):
        out.setdefault(m.group(1), m.group(2).strip())
    return out


def _slicer_from_application(app: str | None, fallback_version: str | None) -> tuple[str | None, str | None]:
    if app:
        m = re.match(r"^(.*?)[-\s]+v?(\d[\w.]*)$", app)
        if m:
            return m.group(1).strip(), m.group(2)
        return app, fallback_version
    return None, fallback_version


def _read_3mf(path: Path) -> SourceOrigin | None:
    cfg = read_project_settings(path)
    if cfg is None:
        return None
    o = _origin_from_settings(cfg, "3mf")
    if not (o.printer_model or o.machine_profile or o.quality_id):
        return None                         # a settings block that names nothing is not an origin
    meta = _model_metadata(path)
    o.slicer, o.slicer_version = _slicer_from_application(meta.get("Application"), str(cfg.get("version") or "") or None)
    o.designer = meta.get("Designer") or None
    o.licence = meta.get("License") or None
    o.title = meta.get("Title") or meta.get("ProfileTitle") or None
    return o


# ------------------------------------------------------------------------------------------ gcode
_CFG_LINE = re.compile(r"^;\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


def _read_gcode(path: Path) -> SourceOrigin | None:
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            head = f.read(32768).decode("utf-8", "replace")
            f.seek(max(0, size - 524288))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    cfg: dict[str, Any] = {}
    for line in (head + "\n" + tail).splitlines():
        m = _CFG_LINE.match(line)
        if m and m.group(1) not in cfg:
            cfg[m.group(1)] = m.group(2)
    for k in ("filament_type", "filament_colour", "filament_settings_id"):
        if isinstance(cfg.get(k), str):
            cfg[k] = _strlist(cfg[k])
    o = _origin_from_settings(cfg, "gcode")
    g = re.search(r"^;\s*(?:generated by|BambuStudio|OrcaSlicer|PrusaSlicer|Generated with)\s*"
                  r"([A-Za-z_]+)[\s-]*v?(\d[\w.]*)?", head, re.M | re.I)
    if g:
        o.slicer, o.slicer_version = g.group(1), g.group(2)
    if not (o.printer_model or o.machine_profile or o.quality_id):
        return None
    return o


# ------------------------------------------------------------------------------------------ public
def read_origin(path: str | Path) -> SourceOrigin | None:
    """What this file was prepared for, or None. None for an STL (no origin exists), for a 3mf with no printer
    settings, for anything unreadable. Never guesses."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".3mf":
        return _read_3mf(p)
    if ext in (".gcode", ".gco", ".gc"):
        return _read_gcode(p)
    return None


def read_filaments(path: str | Path) -> tuple[list[str], list[str], int]:
    """(types, colours, count) of the filaments a 3mf's project settings list, WITH OR WITHOUT a printer name. ``read_origin`` stays strict
    (a file that names no printer has no origin: "a READ, never a guess"), but the colours a file uses are a separate fact, and a
    multi-colour 3mf from Printables or another slicer often names no printer. Without this it was read as ONE colour and the
    colour question was never asked. Empty for anything that is not a readable 3mf with project settings."""
    p = Path(path)
    if p.suffix.lower() != ".3mf":
        return [], [], 0
    cfg = read_project_settings(p)
    if cfg is None:
        return [], [], 0
    o = _origin_from_settings(cfg, "3mf")
    return list(o.filament_types), list(o.filament_colours), o.filament_count


def used_extruders(path: str | Path) -> set[int]:
    """The filament numbers the model's objects and parts are put on (``Metadata/model_settings.config``), as Orca reads
    them: an object that sets none prints on filament 1, so a file without that config uses filament 1 only. Painting is
    not seen here (``rewrite.has_painting``). Empty on anything unreadable."""
    import re
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            if "Metadata/model_settings.config" not in z.namelist():
                return {1}
            txt = z.read("Metadata/model_settings.config").decode("utf-8", "replace")
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError):
        return set()
    used = {int(v) for v in re.findall(r'key="extruder"\s+value="(\d+)"', txt) if int(v) > 0}
    return used or {1}


def is_filament_key(key: str) -> bool:
    """Does this setting choose the filament something prints in? ``extruder`` and every ``*_filament`` / ``*_filament_id``
    (``wall_filament``, OrcaSlicer 2.5's ``outer_wall_filament_id``...), so that a name added by a later slicer counts
    without being listed. The prime tower's own filament is not a use of another one."""
    return ((key == "extruder" or key.endswith(("_filament", "_filament_id")))
            and "wipe_tower" not in key and "prime_tower" not in key)


def filament_numbers(value: object) -> set[int] | None:
    """The filament numbers a setting's value names (0, "whatever the object prints in", is left out). None when it
    cannot be read: the caller must then not assume one colour."""
    out: set[int] = set()
    for v in value if isinstance(value, list) else [value]:
        try:
            n = int(str(v).strip())
        except ValueError:
            return None
        if n < 0:
            return None
        if n:
            out.add(n)
    return out


def feature_filaments(settings: dict) -> set[int] | None:
    """The filaments project settings give to walls, infill, surfaces or support. None when one cannot be read."""
    out: set[int] = set()
    for k, v in settings.items():
        if is_filament_key(k):
            got = filament_numbers(v)
            if got is None:
                return None
            out |= got
    return out


def why_no_origin(path: str | Path) -> str:
    """One plain sentence saying why ``read_origin`` returned None."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in (".stl", ".obj", ".amf", ".step", ".stp"):
        return (f"{ext.lstrip('.').upper()} files are just a shape and carry no printer settings, so I cannot tell "
                "what this was prepared for.")
    if ext == ".3mf":
        return "This 3MF does not say which printer it was prepared for."
    if ext in (".gcode", ".gco", ".gc"):
        return "This G-code does not say which printer it was sliced for."
    return "I do not recognise this kind of file."


# ------------------------------------------------------------------------------------------ extents
@dataclass
class Extents:
    """Size of the model's objects, rotation and scale applied, translation ignored (the slicer re-arranges)."""
    objects: int
    tallest_mm: float
    footprints: list[list[Pt]]            # per object, convex hull of its XY points (largest few kept)
    widest_mm: float                      # largest axis-aligned X or Y extent of any object

    def to_dict(self) -> dict[str, Any]:
        return {"objects": self.objects, "tallest_mm": self.tallest_mm, "widest_mm": self.widest_mm}


def _hull(points: list[Pt]) -> list[Pt]:
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o: Pt, a: Pt, b: Pt) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo: list[Pt] = []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    up: list[Pt] = []
    for p in reversed(pts):
        while len(up) >= 2 and cross(up[-2], up[-1], p) <= 0:
            up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]


def _tag(e: ET.Element) -> str:
    return e.tag.rsplit("}", 1)[-1]


def _matrix(s: str | None) -> list[float] | None:
    if not s:
        return None
    try:
        v = [float(x) for x in s.split()]
    except ValueError:
        return None
    return v if len(v) == 12 else None


def _apply(m: list[float] | None, p: tuple[float, float, float]) -> tuple[float, float, float]:
    """3MF row-vector convention, translation dropped: x' = x*m0 + y*m3 + z*m6."""
    if m is None:
        return p
    x, y, z = p
    return (x * m[0] + y * m[3] + z * m[6], x * m[1] + y * m[4] + z * m[7], x * m[2] + y * m[5] + z * m[8])


def _mul(a: list[float] | None, b: list[float] | None) -> list[float] | None:
    """Rotation/scale part of ``a`` then ``b`` (row-vector order)."""
    if a is None:
        return b
    if b is None:
        return a
    out = []
    for r in range(3):
        for c in range(3):
            out.append(sum(a[r * 3 + k] * b[k * 3 + c] for k in range(3)))
    return out + [0.0, 0.0, 0.0]


def _parse_models(z: zipfile.ZipFile) -> tuple[dict[tuple[str, str], Any], list[tuple[str, str, list[float] | None]]] | None:
    """-> ({(file, id): ('mesh', [verts]) | ('comp', [(file, id, matrix)])}, build items [(file, id, matrix)])."""
    objs: dict[tuple[str, str], Any] = {}
    items: list[tuple[str, str, list[float] | None]] = []
    total = verts = 0
    names = [i for i in z.infolist() if i.filename.lower().endswith(".model")]
    for info in names:
        total += info.file_size
        if total > MAX_MODEL_BYTES:
            return None
    for info in names:
        fname = info.filename
        try:
            with z.open(info) as f:
                for _ev, el in ET.iterparse(f, events=("end",)):
                    t = _tag(el)
                    if t == "object":
                        oid = el.get("id") or ""
                        mesh = next((c for c in el if _tag(c) == "mesh"), None)
                        comps = next((c for c in el if _tag(c) == "components"), None)
                        if mesh is not None:
                            vs = []
                            for v in next((c for c in mesh if _tag(c) == "vertices"), []):
                                try:
                                    vs.append((float(v.get("x")), float(v.get("y")), float(v.get("z"))))
                                except (TypeError, ValueError):
                                    return None
                            verts += len(vs)
                            if verts > MAX_VERTICES:
                                return None
                            objs[(fname, oid)] = ("mesh", vs)
                        elif comps is not None:
                            lst = []
                            for c in comps:
                                path = next((val for k, val in c.attrib.items() if k.endswith("}path") or k == "path"), None)
                                lst.append(((path or fname).lstrip("/"), c.get("objectid") or "", _matrix(c.get("transform"))))
                            objs[(fname, oid)] = ("comp", lst)
                        el.clear()
                    elif t == "item" and fname.lower().endswith("3dmodel.model"):
                        items.append((fname, el.get("objectid") or "", _matrix(el.get("transform"))))
        except ET.ParseError:
            return None
    return objs, items


def _collect(objs: dict, fname: str, oid: str, m: list[float] | None, depth: int = 0) -> list[tuple[float, float, float]] | None:
    if depth > 8:
        return None
    o = objs.get((fname, oid))
    if o is None:
        return None
    if o[0] == "mesh":
        return [_apply(m, v) for v in o[1]]
    pts: list[tuple[float, float, float]] = []
    for cf, cid, cm in o[1]:
        sub = _collect(objs, cf, cid, _mul(cm, m), depth + 1)
        if sub is None:
            return None
        pts += sub
    return pts


def read_extents(path: str | Path) -> Extents | None:
    """Per-object size of a 3MF or STL, or None when it cannot be measured (then fit is "unknown", never "fits").

    Kept per file version and worked out outside the hub's process for a big file (``measured``): a 41 MB 3MF took
    15 s per call, and inspect called this once plus once per printer."""
    if Path(path).suffix.lower() not in (".3mf", ".stl"):
        return None
    from .. import measured
    return measured.get("extents", path)


def measure_extents(path: str | Path) -> Extents | None:
    """``read_extents`` worked out from the file itself, every time. Use ``read_extents``."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".stl":
        from ..slicer.plan import stl_bounds
        b = stl_bounds(p)
        if not b:
            return None
        w, d = b["x_mm"], b["y_mm"]
        return Extents(1, b["z_mm"], [[(0.0, 0.0), (w, 0.0), (w, d), (0.0, d)]], max(w, d))
    if ext != ".3mf":
        return None
    try:
        with zipfile.ZipFile(p) as z:
            parsed = _parse_models(z)
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return None
    if parsed is None:
        return None
    objs, items = parsed
    if not items:
        return None
    tallest = widest = 0.0
    hulls: list[tuple[float, list[Pt]]] = []
    for fname, oid, m in items:
        pts = _collect(objs, fname, oid, m)
        if not pts:
            continue
        xs, ys, zs = [q[0] for q in pts], [q[1] for q in pts], [q[2] for q in pts]
        tallest = max(tallest, max(zs) - min(zs))
        w, d = max(xs) - min(xs), max(ys) - min(ys)
        widest = max(widest, w, d)
        hulls.append((w * d, _hull([(q[0], q[1]) for q in pts[:: max(1, len(pts) // 4000)]])))
    if not hulls:
        return None
    hulls.sort(key=lambda t: -t[0])
    return Extents(len(hulls), round(tallest, 2), [h for _a, h in hulls[:5]], round(widest, 2))


def fits_rect(hull: list[Pt], bed_w: float, bed_d: float, step_deg: int = 5) -> bool:
    """Can this footprint be rotated (about Z) to lie inside a bed_w x bed_d rectangle?"""
    if not hull:
        return True
    for deg in range(0, 180, step_deg):
        a = math.radians(deg)
        c, s = math.cos(a), math.sin(a)
        xs = [x * c - y * s for x, y in hull]
        ys = [x * s + y * c for x, y in hull]
        if max(xs) - min(xs) <= bed_w + 1e-6 and max(ys) - min(ys) <= bed_d + 1e-6:
            return True
    return False
