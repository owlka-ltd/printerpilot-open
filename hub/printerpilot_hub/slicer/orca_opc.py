"""Read OrcaSlicer 2.5's compiled vendor presets (``<Vendor>.opc``) as the JSON files they were compiled from.

WHY THIS EXISTS. Up to 2.4.2, OrcaSlicer shipped its printer, process and filament presets as JSON under
``Contents/Resources/profiles/<Vendor>/{machine,process,filament}/*.json`` plus a ``<Vendor>.json`` index, and
``profiles.ProfileStore`` reads and flattens those itself (the CLI does not resolve ``inherits``). From 2.5.0 the app
bundle carries ``<Vendor>.opc`` instead: a build-time cache made by Orca's own ``generate_system_cache`` from those same
JSON files (``src/dev-utils/generate_system_cache.cpp``). This module reads that cache, so the hub slices with the presets
of the OrcaSlicer that is installed, not with a copy of an older release's.

THE FORMAT (OrcaSlicer v2.5.1, ``src/libslic3r/PresetCacheFormat.cpp``; AGPL source, read, not copied). A 20-byte
little-endian header ``magic u32 = 0x4F52435A ("ZCRO" on disk), version u32 = 2, data_size u64, crc32 u32`` frames a
cereal BinaryArchive body:

* ``u32 CACHE_VERSION (2)``, ``string vendor_name``, ``string vendor_version`` (cereal strings are ``u64 length`` + bytes)
* the option dictionary: ``vector<string> keys``, ``vector<u16> types`` (``ConfigOptionType``), ``vector<string>
  enum_values`` (index 0 is the empty "unnamed" slot)
* ``map<string, VendorProfile>`` (``Preset.hpp``: name, id, config_version (a semver string), config_update_url,
  changelog_url, ``vector<PrinterModel>``, ``set<string>`` default_filaments, default_sla_materials)
* three entry lists, process, filament, machine: ``u32 count`` then per entry ``name, sub_path``, the config, then
  ``inherits, vector<string> includes, description, instantiation, setting_id, filament_id, vector<string> renamed_from``
* a config is ``u32 count`` then per option ``u16 key index`` and the value in the writer's type (below)
* ``u64 parse_errors``

Each entry's config is the preset's OWN keys ("the preset's own diff, nothing inherited"), exactly what its JSON file
stated, so the result here is that JSON file again (``inherits`` and the other meta keys restored beside the values) and
``ProfileStore`` flattens it the same way it always has. Values come back as the TEXT a JSON profile carries (a float
``"0.2"``, a percent ``"15%"``, a bool ``"1"``, an enum by name, a point ``"0x0"``, vectors as lists, a nil ``"nil"``),
because that is what every reader of a preset in the hub expects. Numbers differ from the source file only in spelling
(``"0.20"`` reads back as ``"0.2"``); ``tests/test_orca_opc.py`` and the v2.5.1 check in the PR compare every value of
every vendor numerically against the JSON at the ``v2.5.1`` tag.

Read-only: nothing is ever written under the Orca bundle. A file this does not understand raises ``OpcError`` with a
plain reason; nothing is guessed.
"""
from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAGIC = 0x4F52435A
CACHE_VERSION = 2
HEADER = struct.Struct("<IIQI")
KINDS = ("process", "filament", "machine")          # the order the entry lists are written in

# ConfigOptionType (src/libslic3r/Config.hpp)
VEC = 0x4000
coFloat, coInt, coString, coPercent, coFloatOrPercent, coPoint, coPoint3, coBool, coEnum = 1, 2, 3, 4, 5, 6, 7, 8, 9
coPointsGroups, coIntsGroups = 10 + VEC, 11 + VEC
INT_NIL = 2**31 - 1
BOOL_NIL = 255


class OpcError(Exception):
    """The file is not a vendor cache this reader understands. ``reason`` is plain English."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def num(v: float) -> str:
    """A double as a JSON profile spells it: ``200`` not ``200.0``, ``0.2`` not ``0.20000000000000001``."""
    if math.isnan(v):
        return "nil"
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    return repr(v)


class _Reader:
    def __init__(self, data: bytes):
        self.d, self.i = data, 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.i + n > len(self.d):
            raise OpcError("the preset cache ends early (truncated or not a 2.5 vendor cache)")
        b = self.d[self.i:self.i + n]
        self.i += n
        return b

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return struct.unpack("<H", self.take(2))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def i32(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self.take(8))[0]

    def f64(self) -> float:
        return struct.unpack("<d", self.take(8))[0]

    def size(self) -> int:
        n = self.u64()
        if n > len(self.d):
            raise OpcError("the preset cache holds a length larger than the file")
        return n

    def string(self) -> str:
        return self.take(self.size()).decode("utf-8", errors="replace")

    def strings(self) -> list[str]:
        return [self.string() for _ in range(self.size())]

    def vec(self, fmt: str, width: int) -> list[Any]:
        n = self.size()
        return list(struct.unpack(f"<{n}{fmt}", self.take(n * width)))


@dataclass
class OpcVendor:
    """One vendor's cache: its index (the shape of ``<Vendor>.json``) and its preset files by ``sub_path``."""
    name: str
    version: str
    index: dict[str, Any]
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    parse_errors: int = 0


def _value(r: _Reader, typ: int, enums: list[str]) -> Any:
    """One option's value in the writer's type, as JSON-profile text (a str, or a list of str for a vector)."""
    if typ in (coEnum, coEnum + VEC):
        cnt = r.u32()
        out = []
        for _ in range(cnt):
            idx = r.u16()
            if idx >= len(enums):
                raise OpcError("an enum value points past the end of the cache's dictionary")
            if idx == 0:
                raw = r.i32()
                out.append("nil" if raw == INT_NIL else str(raw))
            else:
                out.append(enums[idx])
        if typ == coEnum:
            if cnt != 1:
                raise OpcError("a single-choice setting holds more than one value")
            return out[0]
        return out
    if typ == coFloat:
        return num(r.f64())
    if typ == coPercent:
        return num(r.f64()) + "%"
    if typ == coFloatOrPercent:
        v = r.f64()
        return num(v) + ("%" if r.u8() else "")
    if typ == coInt:
        return str(r.i32())
    if typ == coBool:
        return "1" if r.u8() else "0"
    if typ == coString:
        return r.string()
    if typ == coPoint:
        x, y = r.f64(), r.f64()
        return f"{num(x)}x{num(y)}"
    if typ == coPoint3:
        x, y, z = r.f64(), r.f64(), r.f64()
        return f"{num(x)},{num(y)},{num(z)}"
    if typ == coFloat + VEC:
        return [num(v) for v in r.vec("d", 8)]
    if typ == coPercent + VEC:
        return [("nil" if math.isnan(v) else num(v) + "%") for v in r.vec("d", 8)]
    if typ == coInt + VEC:
        return [("nil" if v == INT_NIL else str(v)) for v in r.vec("i", 4)]
    if typ == coBool + VEC:
        return [("nil" if v == BOOL_NIL else ("1" if v else "0")) for v in r.vec("B", 1)]
    if typ == coString + VEC:
        return r.strings()
    if typ == coFloatOrPercent + VEC:
        out = []
        for _ in range(r.size()):
            v, pct = r.f64(), r.u8()
            out.append("nil" if math.isnan(v) else num(v) + ("%" if pct else ""))
        return out
    if typ == coPoint + VEC:
        out = []
        for _ in range(r.size()):
            x, y = r.f64(), r.f64()
            out.append(f"{num(x)}x{num(y)}")
        return out
    if typ == coPointsGroups:
        groups = []
        for _ in range(r.size()):
            pts = []
            for _ in range(r.size()):
                x, y = r.f64(), r.f64()
                pts.append(f"{num(x)}x{num(y)}")
            groups.append(",".join(pts))
        return groups
    if typ == coIntsGroups:
        return [",".join(str(v) for v in r.vec("i", 4)) for _ in range(r.size())]
    raise OpcError(f"the preset cache holds a setting of a type this reader does not know ({typ})")


def _config(r: _Reader, keys: list[str], types: list[int], enums: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for _ in range(r.u32()):
        idx = r.u16()
        if idx >= len(keys):
            raise OpcError("a setting points past the end of the cache's dictionary")
        out[keys[idx]] = _value(r, types[idx], enums)
    return out


def _model(r: _Reader) -> dict[str, Any]:
    m: dict[str, Any] = {"id": r.string(), "name": r.string(), "model_id": r.string(), "technology": r.u8(),
                         "family": r.string()}
    m["variants"] = [r.string() for _ in range(r.size())]
    m["default_materials"] = r.strings()
    m["not_support_bed_types"] = r.strings()
    for k in ("bed_model", "bed_texture", "image_bed_type", "bottom_texture_end_name",
              "use_double_extruder_default_texture", "bottom_texture_rect", "bottom_texture_rect_longer",
              "middle_texture_rect", "hotend_model"):
        m[k] = r.string()
    return m


def _vendor_profile(r: _Reader) -> dict[str, Any]:
    v: dict[str, Any] = {"name": r.string(), "id": r.string(), "version": r.string(), "url": r.string(),
                         "changelog_url": r.string()}
    v["models"] = [_model(r) for _ in range(r.size())]
    v["default_filaments"] = r.strings()
    v["default_sla_materials"] = r.strings()
    return v


def read_bytes(data: bytes, vendor: str = "") -> OpcVendor:
    """Decode one vendor cache. ``vendor``, when given, must be the name stamped in it."""
    if len(data) < HEADER.size:
        raise OpcError("the file is too short to be an OrcaSlicer preset cache")
    magic, fver, size, crc = HEADER.unpack_from(data)
    if magic != MAGIC:
        raise OpcError("the file is not an OrcaSlicer preset cache (wrong magic number)")
    if fver != CACHE_VERSION:
        raise OpcError(f"the preset cache is format {fver}; PrinterPilot reads format {CACHE_VERSION} "
                       "(OrcaSlicer 2.5). A newer OrcaSlicer needs a PrinterPilot update.")
    body = data[HEADER.size:]
    if size != len(body):
        raise OpcError("the preset cache's size does not match its header (truncated file)")
    if zlib.crc32(body) & 0xFFFFFFFF != crc:
        raise OpcError("the preset cache fails its checksum (damaged file)")
    r = _Reader(body)
    if r.u32() != CACHE_VERSION:
        raise OpcError("the preset cache's body is not format 2")
    name, version = r.string(), r.string()
    if vendor and name != vendor:
        raise OpcError(f"the preset cache is for {name!r}, not {vendor!r}")
    keys, types, enums = r.strings(), r.vec("H", 2), r.strings()
    if len(keys) != len(types) or not enums or enums[0] != "":
        raise OpcError("the preset cache's dictionary is malformed")
    vendors = {}
    for _ in range(r.size()):
        k = r.string()
        vendors[k] = _vendor_profile(r)
    lists: dict[str, list[dict[str, str]]] = {k: [] for k in KINDS}
    files: dict[str, dict[str, Any]] = {}
    for kind in KINDS:
        for _ in range(r.u32()):
            pname, sub = r.string(), r.string()
            cfg = _config(r, keys, types, enums)
            inherits, includes = r.string(), r.strings()
            description, instantiation, setting_id, filament_id = r.string(), r.string(), r.string(), r.string()
            renamed_from = r.strings()
            d: dict[str, Any] = {"type": kind, "name": pname}
            if inherits:
                d["inherits"] = inherits
            if includes:
                d["include"] = includes
            if instantiation:
                d["instantiation"] = instantiation
            if setting_id:
                d["setting_id"] = setting_id
            if filament_id:
                d["filament_id"] = filament_id
            if description:
                d["description"] = description
            if renamed_from:
                d["renamed_from"] = renamed_from
            d.update(cfg)
            files[sub] = d
            lists[kind].append({"name": pname, "sub_path": sub})
    parse_errors = r.u64()
    if r.i != len(body):
        raise OpcError("the preset cache has bytes left over after its last preset (not a format this reader knows)")
    own = vendors.get(name) or {}
    index = {"name": own.get("name", name), "version": version, "url": own.get("url", ""),
             "machine_model_list": [{"name": m["name"], "sub_path": f"machine/{m['name']}.json"}
                                    for m in own.get("models", [])],
             "process_list": lists["process"], "filament_list": lists["filament"], "machine_list": lists["machine"],
             "models": own.get("models", []), "default_filaments": own.get("default_filaments", [])}
    return OpcVendor(name=name, version=version, index=index, files=files, parse_errors=parse_errors)


def read(path: str | Path, vendor: str = "") -> OpcVendor:
    p = Path(path)
    try:
        data = p.read_bytes()
    except FileNotFoundError:
        raise OpcError(f"Preset cache not found: {p}") from None
    except OSError as e:
        raise OpcError(f"Preset cache {p} is unreadable: {e}") from None
    try:
        return read_bytes(data, vendor or p.stem)
    except OpcError as e:
        raise OpcError(f"{p.name}: {e.reason}") from None
