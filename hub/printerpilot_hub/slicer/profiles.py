"""Orca's bundled profiles: read a vendor index and resolve a preset through its ``inherits:`` chain.

Orca ships ``<root>/<Vendor>.json`` (an index) plus ``<root>/<Vendor>/{machine,process,filament}/*.json``
(flat files holding VALUES only, each pointing at a parent with ``inherits``). Everything here is READ-ONLY:
nothing is ever written under the Orca bundle or the user's Orca data directory.

Why we flatten ourselves: the Orca CLI does NOT resolve ``inherits`` for files passed to ``--load-settings`` (measured:
it logs the file's ``inherits`` as the file's own name. A leaf that inherits its ``compatible_printers`` exits 239
"process not compatible with printer"; a leaf that carries its own, as the real Snapmaker U1 ones do, exits 0 and
slices with every inherited value missing, ``gcode_flavor`` included, which is the worse failure because nothing
reports it). So the runner hands Orca fully flattened presets, and this module is what flattens.

Stale keys: anything loaded passes through ``apply_renames`` using upstream's own ``handle_legacy`` table
(see ``schema.py``), so a renamed key follows its new name instead of silently vanishing.

ORCASLICER 2.5. The 2.5 app bundle no longer carries the JSON: each vendor is one compiled ``<Vendor>.opc`` built from
those same files. ``orca_opc.py`` reads it back into exactly the index and per-file dictionaries above, so everything
below is unchanged; a vendor with a ``.opc`` is read from it (it is what 2.5 itself loads), a vendor with only JSON
(2.4.2) from the JSON. 2.5 also lets a preset ``include`` other presets: their keys are layered over the parent and
under the preset's own, as ``PresetBundle.cpp`` does. The root is the ``profiles`` folder of the app that will slice
(``runner.orca_binary()``, so 2.5.1 normally and 2.4.2 under the way-back flag, ``orca_choice.py``), so presets and
slicer always come from the same release.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import orca_opc, vendor_tuning

log = logging.getLogger(__name__)

KINDS = ("machine", "process", "filament")
DEFAULT_ROOT = Path("/Applications/OrcaSlicer.app/Contents/Resources/profiles")      # 2.4.2's; see default_root()
# Not values; dropped from the flat result. ``renamed_from`` is the preset's old names (read by ``renamed_to`` from the raw
# entry), and 2.5.1 refuses a filament file whose ``renamed_from`` is a list ("type must be string, but is array",
# measured), the shape it has in a compiled preset.
_META = ("inherits", "instantiation", "setting_id", "from", "include", "renamed_from")
_SHARED_VENDORS = ("OrcaFilamentLibrary",)                          # filaments/processes may inherit from here


def default_root() -> Path:
    env = os.environ.get("PRINTERPILOT_ORCA_PROFILES")
    if env:
        return Path(env)
    from . import orca_install, orca_version, runner
    if orca_install.on_windows():          # slice W3: <folder of orca-slicer.exe>\resources\profiles, next to the Orca the hub runs
        return orca_install.profiles_root(runner.orca_binary())
    app = orca_version.app_bundle(runner.orca_binary())       # the presets of the app that will slice (orca_choice.py)
    return app / "Contents" / "Resources" / "profiles" if app is not None else DEFAULT_ROOT


def has_vendor(root: Path, vendor: str) -> bool:
    """Does this ``profiles`` folder carry ``vendor``: as JSON (2.4.2) or as a compiled ``.opc`` (2.5)?"""
    root = Path(root)
    return (root / f"{vendor}.json").is_file() or (root / f"{vendor}.opc").is_file()


class ProfileError(Exception):
    """A preset could not be read or resolved. ``reason`` is plain English; nothing is guessed."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# ------------------------------------------------------------------------------ renames
def apply_renames(settings: dict[str, Any], rename_map: dict[str, str],
                  value_fix_keys: set[str] | None = None) -> tuple[dict[str, Any], dict[str, str], list[str]]:
    """Rename stale keys using upstream's table. -> (new_dict, {old: new} actually applied, warnings).

    * Chains are followed (a->b->c) with a cycle guard.
    * If the new key is already present it WINS and the stale one is dropped, with a warning: the file
      already carries the up-to-date value.
    * A key whose upstream migration also rewrites the VALUE (``value_fix_keys``) is renamed with the value
      kept verbatim, and a warning says so: we do not guess the value mapping.
    The input is never mutated.
    """
    value_fix_keys = value_fix_keys or set()
    out: dict[str, Any] = {}
    applied: dict[str, str] = {}
    warnings: list[str] = []
    stale: list[tuple[str, str]] = []
    for k, v in settings.items():
        new, seen = k, {k}
        while new in rename_map and rename_map[new] not in seen:
            new = rename_map[new]
            seen.add(new)
        if new == k:
            out[k] = v
        else:
            stale.append((k, new))
    for old, new in stale:
        if new in out:
            warnings.append(f"stale key {old!r} dropped: {new!r} is already present")
            continue
        out[new] = settings[old]
        applied[old] = new
        if old in value_fix_keys:
            warnings.append(f"{old!r} renamed to {new!r}; upstream also rewrites its value, kept verbatim")
    return out, applied, warnings


def value_fix_keys(conditional_rules: list[dict[str, Any]]) -> set[str]:
    return {k for r in conditional_rules if r.get("touches_value") and r.get("renames_to") for k in r.get("keys", [])}


# ------------------------------------------------------------------------------ data
@dataclass
class VendorIndex:
    name: str
    version: str
    machine_models: list[dict[str, str]]
    lists: dict[str, dict[str, str]]          # kind -> {preset name: sub_path}

    @property
    def machine_model_names(self) -> list[str]:
        return [m["name"] for m in self.machine_models]


@dataclass
class ResolvedPreset:
    name: str
    kind: str
    vendor: str
    settings: dict[str, Any]
    chain: list[str]                           # leaf first, root last
    renamed: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # sentences the CUSTOMER should read when this preset is used

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "vendor": self.vendor, "chain": list(self.chain),
                "key_count": len(self.settings), "renamed": dict(self.renamed), "warnings": list(self.warnings)}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


# ------------------------------------------------------------------------------ store
class ProfileStore:
    def __init__(self, root: Path | None = None, rename_map: dict[str, str] | None = None,
                 value_fix: set[str] | None = None, scopes: dict[str, str] | None = None,
                 list_keys: set[str] | None = None):
        self.root = Path(root) if root else default_root()
        self.rename_map = dict(rename_map or {})
        self.value_fix = set(value_fix or ())
        # setting key -> which preset file holds it ("process" | "filament" | "machine"), from the schema. It is what
        # lets the runner write a changed setting that the chosen preset never mentioned.
        self.scopes = dict(scopes or {})
        # settings that hold one value per extruder or per list item (`coFloats`, `coInts`, ...): a lone number given
        # for one that no preset holds is written as a one-item list, which is the shape Orca reads.
        self.list_keys = set(list_keys or ())
        self.scopes_from: str | None = None       # the schema tag `scopes` was taken from (set by the service)
        self._indexes: dict[str, VendorIndex] = {}
        self._json: dict[Path, dict[str, Any]] = {}
        self._opc: dict[str, orca_opc.OpcVendor] = {}
        self._renames: dict[tuple[str, str], list[tuple[str, str]]] | None = None
        # One thread reads a vendor and the rest wait for it. After a start the hub asks for every printer's plate at once,
        # and seven threads each decoded all 72 vendors: 414 reads for 72 files, and every request the hub got meanwhile
        # queued behind all seven of them for the interpreter (up to 17 s in the Mac sweeps).
        self._reading = threading.RLock()

    # -- reading
    def _opc_vendor(self, vendor: str) -> orca_opc.OpcVendor | None:
        """The vendor's compiled presets (OrcaSlicer 2.5), or None when it ships JSON (2.4.2)."""
        if vendor in self._opc:
            return self._opc[vendor]
        with self._reading:
            if vendor not in self._opc:
                f = self.root / f"{vendor}.opc"
                if not f.is_file():
                    return None
                try:
                    self._opc[vendor] = orca_opc.read(f, vendor)
                except orca_opc.OpcError as e:
                    raise ProfileError(f"OrcaSlicer's presets for {vendor} could not be read: {e.reason}") from None
            return self._opc[vendor]

    def _read(self, path: Path) -> dict[str, Any]:
        path = Path(path)
        try:
            rel = path.relative_to(self.root)
        except ValueError:
            rel = None
        if rel is not None and len(rel.parts) >= 2:
            ov = self._opc_vendor(rel.parts[0])
            if ov is not None:
                sub = "/".join(rel.parts[1:])
                if sub not in ov.files:
                    raise ProfileError(f"Profile file not found: {path} (not in {rel.parts[0]}.opc)")
                return ov.files[sub]
        if path in self._json:
            return self._json[path]
        with self._reading:
            if path not in self._json:
                try:
                    d = json.loads(path.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    raise ProfileError(f"Profile file not found: {path}") from None
                except (OSError, ValueError) as e:
                    raise ProfileError(f"Profile file {path} is unreadable: {e}") from None
                if not isinstance(d, dict):
                    raise ProfileError(f"Profile file {path} is not a JSON object.")
                self._json[path] = d
            return self._json[path]

    def vendors(self) -> list[str]:
        if not self.root.is_dir():
            return []
        names = {p.stem for p in self.root.glob("*.json") if (self.root / p.stem).is_dir()}
        names |= {p.stem for p in self.root.glob("*.opc")}
        return sorted(names)

    def vendor_index(self, vendor: str) -> VendorIndex:
        if vendor not in self._indexes:
            ov = self._opc_vendor(vendor)
            d = ov.index if ov is not None else self._read(self.root / f"{vendor}.json")
            lists = {k: {e["name"]: e["sub_path"] for e in d.get(f"{k}_list", []) if "name" in e and "sub_path" in e}
                     for k in KINDS}
            self._indexes[vendor] = VendorIndex(
                name=str(d.get("name", vendor)), version=str(d.get("version", "")),
                machine_models=[{"name": m.get("name", ""), "sub_path": m.get("sub_path", "")}
                                for m in d.get("machine_model_list", [])], lists=lists)
        return self._indexes[vendor]

    def _locate(self, vendor: str, kind: str, name: str) -> tuple[str, Path] | None:
        """Find ``name`` in ``vendor`` first, then in the shared vendors, then anywhere."""
        order = [vendor, *_SHARED_VENDORS]
        for v in order:
            try:
                sub = self.vendor_index(v).lists[kind].get(name)
            except ProfileError:
                continue
            if sub:
                return v, self.root / v / sub
        for v in self.vendors():
            if v in order:
                continue
            try:
                sub = self.vendor_index(v).lists[kind].get(name)
            except ProfileError:
                continue
            if sub:
                return v, self.root / v / sub
        return None

    # -- resolving
    def resolve(self, vendor: str, kind: str, name: str) -> ResolvedPreset:
        if kind not in KINDS:
            raise ProfileError(f"Unknown preset kind {kind!r}; expected one of {', '.join(KINDS)}.")
        found = self._locate(vendor, kind, name)
        if found is None:
            renamed = self.renamed_to(vendor, kind, name)
            if renamed is not None:
                # OrcaSlicer itself records a preset's old names (``renamed_from``): a job or a saved choice made with
                # 2.4.2's name gets the same preset under its 2.5 name, and the customer is told.
                r = self.resolve(vendor, kind, renamed)
                note = (f"OrcaSlicer {self._release_word()}renamed the {kind} preset \"{name}\" to \"{renamed}\", so "
                        f"PrinterPilot used \"{renamed}\".")
                return ResolvedPreset(name=r.name, kind=r.kind, vendor=r.vendor, settings=r.settings, chain=r.chain,
                                      renamed=r.renamed, warnings=[note, *r.warnings], notes=[note, *r.notes])
            raise ProfileError(f"No {kind} preset named {name!r} in {vendor} (or the shared libraries).")
        chain: list[str] = []
        layers: list[dict[str, Any]] = []
        cur_vendor, path, cur = found[0], found[1], name
        while True:
            if cur in chain:
                raise ProfileError(f"The {kind} preset {name!r} has a circular 'inherits' chain: "
                                   f"{' -> '.join(chain + [cur])}.")
            chain.append(cur)
            d = self._read(path)
            layers.append(d)
            parent = d.get("inherits")
            if not parent:
                break
            loc = self._locate(cur_vendor, kind, str(parent))
            if loc is None:
                raise ProfileError(f"The {kind} preset {cur!r} inherits {parent!r}, which is not in any installed vendor.")
            cur_vendor, path = loc
            cur = str(parent)
        merged: dict[str, Any] = {}
        for layer in reversed(layers):                        # root first, leaf last wins
            for inc in self._includes(layer):                 # 2.5: over the parent, under the preset's own keys
                merged.update(self._included(found[0], kind, inc, name))
            merged.update(layer)
        for m in _META:
            merged.pop(m, None)
        merged["name"] = name
        flat, renamed, warns = apply_renames(merged, self.rename_map, self.value_fix)
        if kind == "machine" and vendor_tuning.is_snapmaker_u1(flat) and name != vendor_tuning.U1_BASE_PROFILE:
            # The non-0.4 U1 profiles upstream ships are not fit to print with; see vendor_tuning.complete_u1_machine.
            try:
                base = self.resolve(found[0], "machine", vendor_tuning.U1_BASE_PROFILE).settings
            except ProfileError:
                base = None
            fixed = vendor_tuning.complete_u1_machine(flat, base)
            for sentence in fixed:
                log.info("%s", sentence)
            warns = warns + fixed
            customer_notes = list(fixed)
        else:
            customer_notes = []
        return ResolvedPreset(name=name, kind=kind, vendor=found[0], settings=flat, chain=chain,
                              renamed=renamed, warnings=warns, notes=customer_notes)

    def renamed_to(self, vendor: str, kind: str, old_name: str) -> str | None:
        """The current name of a preset OrcaSlicer lists as once called ``old_name`` (its ``renamed_from``), or None.
        Looked for in ``vendor`` first, then the shared libraries, then everywhere, like ``_locate``."""
        if self._renames is None:
            self._renames = {}
            for v in self.vendors():
                try:
                    idx = self.vendor_index(v)
                except ProfileError:
                    continue
                for k in KINDS:
                    for pname, sub in idx.lists[k].items():
                        try:
                            d = self._read(self.root / v / sub)
                        except ProfileError:
                            continue
                        olds = d.get("renamed_from") or []
                        for o in (olds if isinstance(olds, list) else [olds]):
                            self._renames.setdefault((k, str(o)), []).append((v, pname))
        hits = self._renames.get((kind, old_name)) or []
        for want in (vendor, *_SHARED_VENDORS):
            for v, n in hits:
                if v == want:
                    return n
        return hits[0][1] if hits else None

    def _release_word(self) -> str:
        app = self.root.parent.parent.parent
        try:
            import plistlib
            v = plistlib.loads((app / "Contents" / "Info.plist").read_bytes()).get("CFBundleShortVersionString")
            return f"{v} " if v else ""
        except Exception:                       # noqa: BLE001 - only a word in a sentence
            return ""

    @staticmethod
    def _includes(layer: dict[str, Any]) -> list[str]:
        inc = layer.get("include")
        if not inc:
            return []
        return [str(x) for x in (inc if isinstance(inc, list) else [inc])]

    def _included(self, vendor: str, kind: str, inc: str, name: str) -> dict[str, Any]:
        """The keys an ``include``d preset states, through its own ``inherits``. Orca layers the included preset's
        difference from its built-in defaults; the hub has no defaults table, so it layers every key the included
        preset's files state, which differs only where such a file restates a default. A missing include is an error,
        not a silent shrink (Orca logs it and carries on; the hub refuses rather than slice with values missing)."""
        try:
            r = self.resolve(vendor, kind, inc)
        except ProfileError as e:
            raise ProfileError(f"The {kind} preset {name!r} includes {inc!r}, which could not be read: {e.reason}") from None
        d = dict(r.settings)
        d.pop("name", None)
        return d

    def resolve_file(self, path: Path, kind: str, vendor: str = "") -> ResolvedPreset:
        """A preset that is a file on disk (not in an index), flattened through its ``inherits`` if that names
        an installed preset. A parent that cannot be found is an error, not a silent shrink."""
        d = dict(self._read(Path(path)))
        parent, name = d.get("inherits"), str(d.get("name") or Path(path).stem)
        base: ResolvedPreset | None = None
        if parent:
            base = self.resolve(vendor, kind, str(parent))
        merged = dict(base.settings) if base else {}
        merged.update(d)
        for m in _META:
            merged.pop(m, None)
        merged["name"] = name
        flat, renamed, warns = apply_renames(merged, self.rename_map, self.value_fix)
        return ResolvedPreset(name=name, kind=kind, vendor=base.vendor if base else vendor,
                              settings=flat, chain=[name] + (base.chain if base else []), renamed=renamed,
                              warnings=(base.warnings if base else []) + warns)

    # -- what can this printer use?
    def machine_models_matching(self, identity: dict[str, Any]) -> list[tuple[str, str]]:
        """(vendor, machine_model name) pairs whose model name equals this printer's identity."""
        wanted = identity_names(identity)
        out: list[tuple[str, str]] = []
        for v in self.vendors():
            try:
                idx = self.vendor_index(v)
            except ProfileError:
                continue
            for m in idx.machine_models:
                if _norm(m["name"]) in wanted:
                    out.append((v, m["name"]))
        return out

    def presets_for(self, printer: dict[str, Any]) -> dict[str, Any]:
        """Everything Orca ships for this printer: its machine variants, plus process and filament presets
        that name one of those machines in ``compatible_printers``. Presets gated by an expression we cannot
        evaluate are listed with ``compatible: "unverified"`` rather than hidden or claimed.

        ``printer`` is a hub printer entry (``brand``/``model``/``name``/``id``/``family``). Matching is exact
        on normalised names, never a substring: "A1" must not match "A1 mini"."""
        matches = self.machine_models_matching(printer)
        result: dict[str, Any] = {"printer": printer.get("id") or printer.get("name") or "", "matched_models": [
            {"vendor": v, "model": m} for v, m in matches], "machine": [], "process": [], "filament": []}
        if not matches:
            return result
        vendors = sorted({v for v, _ in matches})
        result["machine"] = self.machines_of(matches)
        machine_names = {e["name"] for e in result["machine"]}
        for kind in ("process", "filament"):
            for v in [*vendors, *[s for s in _SHARED_VENDORS if s not in vendors]]:
                try:
                    items = self.vendor_index(v).lists[kind]
                except ProfileError:
                    continue
                for name in items:
                    entry = self._compat_entry(v, kind, name, machine_names)
                    if entry:
                        result[kind].append(entry)
        return result

    def machines_for(self, printer: dict[str, Any]) -> list[dict[str, Any]]:
        """``presets_for(printer)["machine"]`` without listing its process and filament presets."""
        return self.machines_of(self.machine_models_matching(printer))

    def machines_of(self, matches: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """The instantiable machine presets of these (vendor, machine_model) pairs, as ``presets_for`` lists them."""
        models = {m for _, m in matches}
        out: list[dict[str, Any]] = []
        for v in sorted({v for v, _ in matches}):
            for name, sub in self.vendor_index(v).lists["machine"].items():
                try:
                    d = self._read(self.root / v / sub)
                except ProfileError:
                    continue
                if d.get("instantiation") == "false" or d.get("printer_model") not in models:
                    continue
                out.append({"name": name, "vendor": v, "printer_variant": d.get("printer_variant", ""),
                            "nozzle_diameter": d.get("nozzle_diameter")})
        return out

    def _compat_entry(self, vendor: str, kind: str, name: str, machine_names: set[str]) -> dict[str, Any] | None:
        try:
            p = self.resolve(vendor, kind, name)
            raw = self._read(self.root / vendor / self.vendor_index(vendor).lists[kind][name])
        except ProfileError:
            return None
        if raw.get("instantiation") == "false":
            return None
        cp = p.settings.get("compatible_printers")
        cond = (p.settings.get("compatible_printers_condition") or "").strip()
        if isinstance(cp, list) and cp:
            if not machine_names.intersection(cp):
                return None
            compat = "yes"
        elif cond:
            compat = "unverified"
        else:
            compat = "yes"
        return {"name": name, "vendor": vendor, "compatible": compat}


def identity_names(identity: dict[str, Any]) -> set[str]:
    """Normalised names a printer entry could be known by in Orca: "<brand> <model>" and "<model>"."""
    from .. import catalogue
    brand, model = str(identity.get("brand") or ""), str(identity.get("model") or "")
    pid = str(identity.get("id") or "")
    cat = None
    for m in (model, pid):
        if m:
            try:
                cat = catalogue.find_model(identity.get("family", ""), brand or None, m) or \
                    catalogue.find_model(identity.get("family", ""), None, m)
            except Exception:
                cat = None
            if cat:
                break
    names: set[str] = set()
    if cat:
        names |= {_norm(cat["name"]), _norm(f"{cat['brand']} {cat['name']}")}
    if model:
        names |= {_norm(model), _norm(f"{brand} {model}")}
    names.discard("")
    return names
