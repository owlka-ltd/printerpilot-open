"""Derive an Orca settings SCHEMA from upstream ``PrintConfig.cpp`` (a read-only text derivation).

Why this exists: Orca ships setting VALUES (profiles) but no setting DEFINITIONS; those are compiled
into the binary and exist as text only in upstream ``src/libslic3r/PrintConfig.cpp``. We read that file
at a release tag and emit a versioned ``orca-schema-<tag>.json``. There is no fork, no patch and nothing
to merge: a new Orca release is a new file.

THREAT MODEL / HONESTY: this is a regex pass over C++, not a C++ parser. It is BEST EFFORT and every key
carries a ``confidence`` saying how far to trust it:

* ``high``    label, UI level and a known type are all present (enums also have their values).
* ``medium``  label and a known type, but no UI level (or an enum without labels). Usable.
* ``low``     we do not fully understand it (no label, an exotic type, an enum with no values, a bound we
              could not read, or upstream marks it read-only). The LLM is denied all of them. The customer may
              still edit one whose ONLY doubt is "no label" (``SettingDef.editable``: we derive a name); the rest
              are shown read-only. The value is preserved verbatim either way.

Page/group layout lives in Orca's GUI (``Tab.cpp``), not here, so most keys have no ``category``. That is
expected and is not a parser bug.

``handle_legacy()`` is upstream's own key-rename table; we extract it into ``rename_map`` rather than
inventing one. Branches that only rename are in ``rename_map``; branches whose outcome depends on the value
are listed in ``conditional_rules`` and are never applied blindly.

CLI: ``python -m printerpilot_hub.slicer.schema --source PrintConfig.cpp --out orca-schema-2.4.2.json``

THE BUNDLED FILES. ``data/orca-schema-v2.5.1.facts.json`` ships with the hub so a customer needs no network and no
clone; it is the list for the OrcaSlicer the hub slices with (``orca_choice.CURRENT``). It is this generator run with
``--facts-only`` over upstream (``SoftFever/OrcaSlicer``, tag ``v2.5.1``):

* ``src/libslic3r/PrintConfig.cpp``  sha256 ``de92ce7a2a42dce5f50ef552725fa83c3bece87852de0955a2ca353742270973``
* ``src/libslic3r/Preset.cpp``       sha256 ``b49a1ab09396a3d73b194c028e2dfdf46b4dfc243d26a868de619c63f4d94f0f``
* ``src/slic3r/GUI/Tab.cpp``         sha256 ``6aaaf79ccb656f1093c522a4a995cb285bbf0e515d704263c442d4a41926d095``

    python -m printerpilot_hub.slicer.schema --source PrintConfig.cpp --preset-source Preset.cpp \\
        --tab-source Tab.cpp --tag v2.5.1 --facts-only --out hub/printerpilot_hub/slicer/data/orca-schema-v2.5.1.facts.json

HISTORY / WAY BACK. ``data/orca-schema-v2.4.2.facts.json`` stays bundled for the 2.4.2 way-back flag (``orca_choice.PREVIOUS``). Same command at
tag ``v2.4.2``: PrintConfig.cpp ``f635101adb6da3ee657656c6fcaa9449871b7c17446b5e2eb59b560a0eb836aa``, Preset.cpp
``af50e30fcb9c17d3eb3f9fc579cb710fe616f4a863a02a4e74bc36cd3b395ee2``, Tab.cpp
``2b7c129434f54a85ed657599aa2de3323cdf085b43bc97074d81aa84a92da577`` (re-run with generator 6: byte-identical to the bundled file). Pass
``--tab-source`` explicitly from a source checkout: Tab.cpp lives in ``src/slic3r/GUI/``, not beside PrintConfig.cpp, and without it no setting
has a page.

Orca is AGPL-3.0, so these files carry no label, tooltip, unit text or enum label of Orca's. ``slicer/text.py`` gives
the app a name for each setting, written by us.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

GENERATOR_VERSION = 6          # 6: per-key `page`/`group`/`ui_order` from Tab.cpp; 5: `unit`; 4: `owner` + `nocli`
SCHEMA_FORMAT = 1

# Orca is AGPL-3.0. What it AUTHORED in English (a setting's label, its tooltip, its unit text, its enum labels) is
# prose; everything else the schema holds is a fact about the configuration interface. A facts-only schema is the
# one that ships inside the hub, and it omits exactly these fields. ``full_label`` is a second label (the axis-loop
# settings carry one) and is prose for the same reason.
PROSE_FIELDS = ("label", "tooltip", "sidetext", "enum_labels", "full_label")

# UNITS ARE FACTS, NOT PROSE (decided, docs/SPEC-SETTINGS-PARITY.md). A setting measured in millimetres per second is a
# fact about the setting, like its type or its minimum. Orca writes that fact as ``sidetext``, which this file used to
# drop whole because the field can in principle hold words. So the unit is now taken as a SYMBOL from this closed list
# and nothing else: a sidetext the list does not know gives NO unit (never the raw text), and the text itself still
# never ships (``sidetext`` stays in PROSE_FIELDS). Left: what Orca writes. Right: the symbol we ship.
UNIT_SYMBOLS: dict[str, str] = {
    "mm": "mm", "mm/s": "mm/s", "%": "%", "°": "°", "℃": "°C", "°C": "°C", "∆℃": "°C", "mm or %": "mm or %",
    "mm/s²": "mm/s²", "mm/s or %": "mm/s or %", "mm/s² or %": "mm/s² or %", "s": "s", "mm³": "mm³", "mm³/s": "mm³/s",
    "mm³/s²": "mm³/s²", "mm²": "mm²", "Hz": "Hz", "g/cm³": "g/cm³", "layers": "layers", "layer": "layers",
    "money/kg": "per kg", "money/h": "per hour", "HRC": "HRC",
}


def unit_symbol(sidetext: str | None) -> str | None:
    """The unit symbol for an Orca sidetext, or None when it is not one we know. Never the text itself."""
    if not sidetext:
        return None
    return UNIT_SYMBOLS.get(sidetext.strip())
_PROSE_COVERAGE = ("with_label", "with_tooltip", "with_enum_labels")

# A reason that lowers confidence (and so keeps a setting from the AI) but does not stop the customer editing it.
_NOT_BLOCKING_REASONS = frozenset({"no label"})

_LEVELS = {"comSimple": "simple", "comAdvanced": "advanced", "comDevelop": "develop", "comExpert": "expert"}

# Types whose value shape we render and validate generically. Anything else (graphs, ...) is
# preserved verbatim but shown read-only.
#
# The point types are here: the app renders a point as its X and Y, a `coPoints` as a list of those (the bed
# outline is one), and a `coPointsGroups` as one such list per extruder. Before that they were withheld for
# "type coPoints is not rendered generically", which was true of the app and is no longer.
_KNOWN_TYPES = {
    "coFloat", "coFloats", "coFloatOrPercent", "coFloatsOrPercents", "coPercent", "coPercents",
    "coInt", "coInts", "coBool", "coBools", "coString", "coStrings", "coEnum", "coEnums",
    "coPoint", "coPoints", "coPointsGroups",
}

# WHICH UPSTREAM FUNCTION DECLARED THE KEY, and what that makes it. Orca does not declare all 858 of its
# configuration keys as print settings: it declares command-line actions, slicing statistics, live slicer state
# and resin-printer options in the same file, from separate functions. The function is therefore the honest
# answer to "could a slice ever change this", and it is read from source rather than guessed.
#
# `init_fff_params` and `init_common_params` are the filament-printer PRESET options -- the ones that live in a
# machine, process or filament preset file and that a slice can carry. Everything else cannot be changed by
# slicing, and each class gets its own plain sentence in the app rather than one catch-all apology.
_PRESET_OWNERS = frozenset({"init_fff_params", "init_common_params"})


def _is_connection_key(key: str) -> bool:
    """A key that says how to REACH a printer: its address, its user, its password, its API key. Upstream marks
    the whole block ``nocli`` so none of it is settable anyway; this names it so the app can say what it is
    instead of calling a credential "preset bookkeeping", and so the app can refuse to DISPLAY the value."""
    return "printhost" in key or key in ("print_host", "printer_agent")
_OWNER_CLASS = {
    "init_fff_params": "preset",
    "init_common_params": "preset",
    "init_sla_params": "resin",
    "CLIActionsConfigDef": "commandline",
    "CLIMiscConfigDef": "commandline",
    "CLITransformConfigDef": "transform",
    "PrintStatisticsConfigDef": "result",
    "DimensionsConfigDef": "result",
    "ObjectsInfoConfigDef": "result",
    "OtherSlicingStatesConfigDef": "state",
    "ReadWriteSlicingStatesConfigDef": "state",
    "ReadOnlySlicingStatesConfigDef": "state",
    "TimestampsConfigDef": "placeholder",
    "CustomGcodeSpecificConfigDef": "placeholder",
    "OtherPresetsConfigDef": "bookkeeping",
}

# The 12 ``machine_max_{speed,acceleration,jerk}_{x,y,z,e}`` keys are generated in a source LOOP, which a
# per-block regex cannot see. The loop is expanded (see ``_expand_axis_loops``); this table is the safety
# net used only if upstream reshapes that loop so it can no longer be read. Values mirror upstream's
# loop at 2.4.2. Supplemented keys are marked ``origin: "supplement"`` and are never ``high`` confidence.
_AXES = ("x", "y", "z", "e")
_AXIS_SUPPLEMENT = (
    ("machine_max_speed_", "Maximum speed %s", "Maximum speed of %s axis", "mm/s"),
    ("machine_max_acceleration_", "Maximum acceleration %s", "Maximum acceleration of the %s axis", "mm/s²"),
    ("machine_max_jerk_", "Maximum jerk %s", "Maximum jerk of the %s axis", "mm/s"),
)

_STR = r'(?:u8)?"(?:[^"\\]|\\.)*"'
_STR_SEQ = rf'{_STR}(?:\s*{_STR})*'
# ``L_CONTEXT("s", "second")`` is new in v2.5.x (a translator's context as a SECOND string): the first string is the
# text, and the comma stops _STR_SEQ before the context. Without it 2.5.1 lost the unit of ten settings and the label of
# the input-shaping ones. v2.4.2 has no L_CONTEXT, so its file is unchanged (regenerated byte-identical).
_LWRAP = r'(?:L_CONTEXT|_u8L|_L|L)'


# ------------------------------------------------------------------------------ data model
@dataclass
class SettingDef:
    key: str
    type: str                                   # upstream's ConfigOptionType, e.g. "coFloat"
    label: str | None = None
    tooltip: str | None = None
    category: str | None = None
    level: str | None = None                    # simple | advanced | expert | develop
    min: float | None = None
    max: float | None = None
    max_literal: float | None = None
    enum_values: list[str] | None = None
    enum_labels: list[str] | None = None
    sidetext: str | None = None
    unit: str | None = None                      # a symbol from UNIT_SYMBOLS, never Orca's text (see unit_symbol)
    # WHERE ORCA'S OWN SETTINGS DIALOG PUTS IT (parse_layout, from upstream Tab.cpp): which page, which group on that
    # page, and its position in the dialog. Identifiers, not titles: `page` is "process.quality", `group` is "seam".
    # The titles a person reads are ours (text.PAGE_TITLES / GROUP_TITLES).
    page: str | None = None
    group: str | None = None
    ui_order: int | None = None
    group_title: str | None = None              # OURS, filled when the hub loads the schema (text.apply_labels); never generated
    full_label: str | None = None
    readonly: bool = False
    multiline: bool = False
    nullable: bool = False
    origin: str = "source"                      # source | loop | supplement
    # WHICH PRESET FILE HOLDS THIS SETTING: "process" | "filament" | "machine", read from upstream's own option
    # lists in Preset.cpp (`Preset::print_options()` and friends). None = not a preset setting at all (a command-line
    # or per-object option such as `arrange` or `datadir`), which a slice cannot change. This is what lets the runner
    # write a changed setting into the right file when the chosen preset never mentioned it.
    scope: str | None = None
    # WHICH UPSTREAM FUNCTION DECLARED IT, verbatim ("init_fff_params", "CLIMiscConfigDef", ...). See
    # ``_OWNER_CLASS``: this is what separates a print setting from a command-line action, a slicing statistic
    # and a resin-printer option, all of which upstream declares in the same file.
    owner: str | None = None
    # Upstream wrote ``def->cli = ConfigOptionDef::nocli``: it refuses this key on the command line. The hub
    # drives Orca over the command line, so a nocli key cannot be carried by a slice however it is written --
    # and it is upstream's own statement, not our judgement. It covers preset bookkeeping (``inherits``,
    # ``compatible_printers``) and the whole print-host block, credentials included.
    nocli: bool = False
    # "preset_cpp" when upstream's own option lists gave the scope, "measured" when it came from
    # ``_MEASURED_SCOPES`` instead. None when there is no scope at all.
    scope_source: str | None = None
    confidence: str = "low"                     # high | medium | low
    reasons: list[str] = field(default_factory=list)   # why confidence is not `high`
    notes: list[str] = field(default_factory=list)     # parser caveats that do not lower confidence

    @property
    def confident(self) -> bool:
        """We fully understand this setting. This, and ONLY this, is what lets the AI helper touch it: a ``low``
        setting is denied to the LLM whatever else is true of it."""
        return self.confidence != "low"

    @property
    def settable(self) -> bool:
        """Could a SLICE ever carry this setting? Upstream's own answer, from two facts about the declaration.

        This is not about whether we can draw a control for it (``editable``) or how well we understand it
        (``confident``). It is about whether the thing is a print setting at all. ``print_time`` is a result Orca
        writes INTO the G-code; ``datadir`` is a command-line option; ``exposure_time`` belongs to a resin
        printer. None of the three is changeable by slicing, and before this fact existed all three were shown
        to the customer under one wrong sentence about the hub not understanding them."""
        if self.nocli:
            return False
        return _OWNER_CLASS.get(self.owner or "", "preset" if self.owner is None else "") == "preset"

    @property
    def unsettable_class(self) -> str | None:
        """Which KIND of not-a-slice-setting it is, so the app can say which one in plain words. None = settable."""
        if self.settable:
            return None
        # HOW TO REACH A PRINTER is its own kind. These keys are `nocli` like `inherits` is, but calling an API
        # key "preset bookkeeping" is simply untrue, and the app would then tell the customer something false
        # about it (found by review). The same key-name rule guards the value on the app side, in
        # `SettingDef.hidesValue`.
        if _is_connection_key(self.key):
            return "connection"
        if self.nocli:
            return "bookkeeping" if _OWNER_CLASS.get(self.owner or "") == "preset" else \
                _OWNER_CLASS.get(self.owner or "", "bookkeeping")
        return _OWNER_CLASS.get(self.owner or "", "unknown")

    @property
    def editable(self) -> bool:
        """May the customer change it BY HAND. Not the same as ``confident``.

        A setting is withheld from the customer only when it genuinely cannot be drawn or offered (a point type, an enum
        with no readable values), when upstream marks it read-only, or when it comes from our built-in fallback table.
        ``no label`` is NOT such a reason: ``slicer/text.py`` derives a name for every key, so the app always has one
        to show. A setting whose only doubt is the missing upstream label is therefore editable but not ``confident``,
        and stays off-limits to the AI. It is decided here, from the recorded reasons, so the bundled facts file (which
        records what upstream really lacks) needs no regeneration."""
        if self.confident:
            return True
        return all(r in _NOT_BLOCKING_REASONS for r in self.reasons)

    def to_dict(self, facts_only: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {"key": self.key, "type": self.type}
        for name in ("label", "tooltip", "category", "level", "min", "max", "max_literal", "enum_values",
                     "enum_labels", "sidetext", "unit", "full_label"):
            if facts_only and name in PROSE_FIELDS:
                continue
            v = getattr(self, name)
            if v is not None:
                out[name] = v
        for name in ("page", "group", "ui_order", "group_title"):
            if getattr(self, name) is not None:
                out[name] = getattr(self, name)
        for name in ("readonly", "multiline", "nullable", "nocli"):
            if getattr(self, name):
                out[name] = True
        out["origin"] = self.origin
        if self.scope:
            out["scope"] = self.scope
        if self.owner:
            out["owner"] = self.owner
        if self.scope_source:
            out["scope_source"] = self.scope_source
        out["confidence"] = self.confidence
        out["editable"] = self.editable
        out["confident"] = self.confident
        out["settable"] = self.settable
        if self.unsettable_class:
            out["unsettable_class"] = self.unsettable_class
        if self.reasons:
            out["reasons"] = list(self.reasons)
        if self.notes:
            out["notes"] = list(self.notes)
        return out

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SettingDef":
        names = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class Schema:
    tag: str
    source_sha256: str
    keys: dict[str, SettingDef]
    rename_map: dict[str, str]
    conditional_rules: list[dict[str, Any]]
    obsolete_keys: list[str]
    coverage: dict[str, Any]
    facts_only: bool = False                       # loaded from a file that carries none of Orca's own wording

    @property
    def version(self) -> str:
        return self.tag

    def to_dict(self, facts_only: bool = False) -> dict[str, Any]:
        coverage = dict(self.coverage)
        if facts_only:                               # counts of prose that is not in this file would be a false claim
            for c in _PROSE_COVERAGE:
                coverage.pop(c, None)
        out = {
            "schema_format": SCHEMA_FORMAT,
            "generator_version": GENERATOR_VERSION,
            "orca_tag": self.tag,
            "source_sha256": self.source_sha256,
            "best_effort": True,
            "note": ("Best-effort derivation from PrintConfig.cpp. Per-key `confidence` says how far to trust "
                     "it; `low` keys are never LLM-editable (`confident` is false); `editable` says whether the "
                     "customer may change one by hand."),
            "coverage": coverage,
            "rename_map": dict(sorted(self.rename_map.items())),
            "conditional_rules": self.conditional_rules,
            "obsolete_keys": list(self.obsolete_keys),
            "keys": {k: self.keys[k].to_dict(facts_only) for k in sorted(self.keys)},
        }
        if facts_only or self.facts_only:
            out["facts_only"] = True
            out["note"] = ("Facts about Orca's configuration (names, types, ranges, choices, scope). It carries none of "
                           "Orca's own wording. Per-key `confidence` says how far to trust it; `low` keys are "
                           "never LLM-editable (`confident` is false); `editable` says whether the customer may "
                           "change one by hand.")
        return out

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Schema":
        return cls(tag=d.get("orca_tag", "unknown"), source_sha256=d.get("source_sha256", ""),
                   keys={k: SettingDef.from_dict(v) for k, v in d.get("keys", {}).items()},
                   rename_map=dict(d.get("rename_map", {})), conditional_rules=list(d.get("conditional_rules", [])),
                   obsolete_keys=list(d.get("obsolete_keys", [])), coverage=dict(d.get("coverage", {})),
                   facts_only=bool(d.get("facts_only", False)))


# ------------------------------------------------------------------------------ lexical helpers
_ESC_RE = re.compile(r'\\(u[0-9a-fA-F]{4}|.)', re.S)
_SIMPLE_ESC = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "'": "'"}


def _unescape(s: str) -> str:
    def one(m: re.Match) -> str:
        t = m.group(1)
        if t[0] == "u" and len(t) == 5:
            return chr(int(t[1:], 16))
        return _SIMPLE_ESC.get(t, "\\" + t)
    return _ESC_RE.sub(one, s)


def _join_literals(seq: str) -> str:
    """'"a" "b"' (C++ adjacent literal concatenation) -> 'ab'."""
    parts = re.findall(r'(?:u8)?"((?:[^"\\]|\\.)*)"', seq)
    return _unescape("".join(parts))


def _string_field(block: str, name: str) -> str | None:
    """``def->name = L("a" "b");`` or ``def->name = "a";`` -> the joined, unescaped text."""
    m = re.search(rf'def->{name}\s*=\s*(?:{_LWRAP}\s*\(\s*|\(\s*)?({_STR_SEQ})', block)
    if not m:
        return None
    text = _join_literals(m.group(1)).strip()
    return text or None


def _format_field(block: str, name: str, axis_upper: str) -> str | None:
    """``def->name = (boost::format("Maximum speed %1%") % axis_upper).str();`` for an axis loop."""
    m = re.search(rf'def->{name}\s*=\s*\(\s*boost::format\(\s*({_STR_SEQ})\s*\)\s*%\s*axis_upper', block)
    if not m:
        return None
    return _join_literals(m.group(1)).replace("%1%", axis_upper)


def _number(block: str, name: str) -> float | None:
    """A bound is trusted only when it is a bare numeric literal ending the statement; an expression such as
    ``0.5 * x`` returns None (and the key is marked low confidence) rather than a silently wrong number."""
    m = re.search(rf'def->{name}\s*=\s*(-?\d+(?:\.\d*)?)f?\s*;', block)
    return float(m.group(1)) if m else None


def _has_unreadable_bound(block: str) -> bool:
    for name in ("min", "max"):
        m = re.search(rf'def->{name}\s*=\s*([^;]*);', block)
        if m and not re.fullmatch(r'\s*-?\d+(?:\.\d*)?f?\s*', m.group(1)):
            return True
    return False


# ------------------------------------------------------------------------------ definitions
_ADD_RE = re.compile(
    r'def\s*=\s*this->(add|add_nullable)\(\s*'
    r'(?:"(?P<lit>[^"]+)"(?P<axis>\s*\+\s*axis\.name)?|(?P<ident>[A-Za-z_]\w*))\s*,\s*(?P<type>co\w+|[A-Za-z_][\w:.>-]*)\s*\)')
_FOR_KEYS_RE = re.compile(r'for\s*\(\s*const\s+char\s*\*\s*(\w+)\s*:\s*\{([^}]*)\}\s*\)\s*\{\s*$', re.M)


def _enum_fields(block: str) -> tuple[list[str] | None, list[str] | None]:
    """The choices Orca offers for an enum, in every form upstream writes them.

    Four forms, all of them live at 2.4.2. The first two were read already; the last two were not, which left five
    coEnum keys with no choices and therefore withheld from the customer:

    1. ``def->enum_values.push_back("v")``            -- and the same wrapped in ``L("v")`` (nozzle_volume_type).
    2. ``def->set_enum<T>({ {"v", L("Label")}, ... })``
    3. ``def->enum_values = {"a", "b", ...}``         -- a brace initialiser (input_shaping_type).
    4. ``def->enum_values = def_other->enum_values``  -- an ALIAS to another setting's choices
       (bottom_surface_pattern and internal_solid_infill_pattern both borrow top_surface_pattern's). Resolved in
       a second pass by ``_resolve_enum_aliases``, because the setting it points at may not be parsed yet.
    """
    # 1. push_back, bare or L-wrapped. `enum_values` holds identifiers, so an L() around one is upstream being
    #    tidy rather than prose; the VALUE is still the identifier we must send back to Orca.
    ev = re.findall(rf'enum_values\.(?:push_back|emplace_back)\(\s*(?:{_LWRAP}\s*\(\s*)?"([^"]*)"', block)
    el = [_join_literals(m) for m in
          re.findall(rf'enum_labels\.(?:push_back|emplace_back)\(\s*(?:{_LWRAP}\s*\(\s*)?({_STR_SEQ})', block)]
    # 3. brace initialiser. Taken only when push_back found nothing, so a setting using both is unchanged.
    if not ev:
        bi = re.search(r'enum_values\s*=\s*\{(.*?)\}\s*;', block, re.S)
        if bi:
            ev = re.findall(r'"([^"]*)"', bi.group(1))
    if not el:
        bl = re.search(r'enum_labels\s*=\s*\{(.*?)\}\s*;', block, re.S)
        if bl:
            el = [_join_literals(m) for m in
                  re.findall(rf'(?:{_LWRAP}\s*\(\s*)?({_STR_SEQ})', bl.group(1))]
    se = re.search(r'set_enum<[^>]*>\s*\(\s*\{(.*?)\}\s*\)\s*;', block, re.S)
    if se:
        pairs = re.findall(rf'\{{\s*"([^"]*)"\s*,\s*(?:{_LWRAP}\s*\(\s*)?({_STR_SEQ})', se.group(1))
        if pairs:
            ev = [p[0] for p in pairs]
            el = [_join_literals(p[1]) for p in pairs]
        else:
            ev = ev or re.findall(r'"([^"]*)"', se.group(1))
    return (ev or None), (el if el and ev and len(el) == len(ev) else None)


# 4. ``auto def_top_fill_pattern = def = this->add("top_surface_pattern", coEnum);`` binds a C++ local to a
#    setting; a later block then says ``def->enum_values = def_top_fill_pattern->enum_values;``.
_ALIAS_BIND_RE = re.compile(r'auto\s+(\w+)\s*=\s*def\s*=\s*this->add\(\s*"([^"]+)"')
_ALIAS_USE_RE = re.compile(r'enum_values\s*=\s*(\w+)\s*->\s*enum_values')


def parse_enum_alias_bindings(src: str) -> dict[str, str]:
    """C++ local variable name -> the setting key it was bound to."""
    return {m.group(1): m.group(2) for m in _ALIAS_BIND_RE.finditer(src)}


def _resolve_enum_aliases(out: dict[str, SettingDef], blocks: dict[str, str], src: str) -> None:
    """Copy the choices across for every block that borrows another setting's. Runs BEFORE ``_grade``, so a
    setting whose choices arrive this way is graded as having them."""
    bindings = parse_enum_alias_bindings(src)
    for key, block in blocks.items():
        d = out.get(key)
        if d is None or d.enum_values:
            continue
        m = _ALIAS_USE_RE.search(block)
        if m is None:
            continue
        src_key = bindings.get(m.group(1))
        donor = out.get(src_key) if src_key else None
        if donor is None or not donor.enum_values:
            continue
        d.enum_values = list(donor.enum_values)
        if donor.enum_labels:
            d.enum_labels = list(donor.enum_labels)
        d.notes.append(f"choices taken from {src_key}, which upstream shares them with")


def _parse_block(key: str, ctype: str, block: str, *, nullable_call: bool = False,
                 axis_upper: str | None = None, origin: str = "source",
                 owner: str | None = None) -> SettingDef:
    d = SettingDef(key=key, type=ctype, origin=origin, owner=owner)
    for f in ("label", "tooltip", "category", "sidetext", "full_label"):
        v = _string_field(block, f)
        if v is None and axis_upper is not None and f in ("label", "tooltip", "full_label"):
            v = _format_field(block, f, axis_upper)
        setattr(d, f, v)
    d.unit = unit_symbol(d.sidetext)
    if d.label is None and axis_upper is not None and d.full_label:
        d.label = d.full_label                       # the loop only sets full_label; the GUI shows it
    m = re.search(r'def->mode\s*=\s*(com\w+)', block)
    if m:
        d.level = _LEVELS.get(m.group(1), m.group(1))
    d.min, d.max, d.max_literal = _number(block, "min"), _number(block, "max"), _number(block, "max_literal")
    d.readonly = bool(re.search(r'def->readonly\s*=\s*true', block))
    d.nocli = bool(re.search(r'def->cli\s*=\s*(?:ConfigOptionDef\s*::\s*)?nocli', block))
    d.multiline = bool(re.search(r'def->multiline\s*=\s*true', block))
    d.nullable = nullable_call or bool(re.search(r'def->nullable\s*=\s*true', block))
    d.enum_values, d.enum_labels = _enum_fields(block)
    if _has_unreadable_bound(block):
        d.notes.append("a min/max is an expression we cannot evaluate; that bound is omitted")
    return d


def _grade(d: SettingDef) -> None:
    reasons = d.reasons
    if d.label is None:
        reasons.append("no label")
    if d.type not in _KNOWN_TYPES:
        reasons.append(f"type {d.type} is not rendered generically")
    if d.readonly:
        reasons.append("upstream marks it read-only")
    if d.type in ("coEnum", "coEnums") and not d.enum_values:
        reasons.append("enum with no readable values")
    low = bool(reasons)
    if d.origin == "supplement":
        d.confidence = "low" if low else "medium"
        reasons.append("supplied from a built-in table, not read from source")
        return
    if low:
        d.confidence = "low"
    elif d.level is None or (d.enum_values and not d.enum_labels):
        d.confidence = "medium"
        reasons.append("no UI level" if d.level is None else "enum without labels")
    else:
        d.confidence = "high"


def _block_end(src: str, start: int, next_start: int) -> int:
    """A block ends at the next ``add`` or at the close of its function (a ``}`` in column 0)."""
    m = re.compile(r'^\}', re.M).search(src, start, next_start)
    return m.start() if m else next_start


def _axes_before(src: str, pos: int) -> list[str]:
    """Axis names from the ``std::vector<AxisDefault> axes { {"x", ...}, ... };`` table nearest before ``pos``."""
    i = src.rfind("std::vector<AxisDefault>", 0, pos)
    if i == -1:
        return []
    m = re.compile(r'std::vector<AxisDefault>\s+axes\s*\{(.*?)\n\s*\};', re.S).match(src, i)
    return re.findall(r'\{\s*"([a-z])"\s*,\s*\{', m.group(1)) if m else []


def strip_comments(src: str) -> str:
    """Remove C++ comments (string and char literals respected). Commented-out ``//def->tooltip = ...`` lines
    are common upstream and must not be read as settings."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c in "\"'":
            j = _skip_lex(src, i)
            out.append(src[i:j])
            i = j
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j == -1 else j          # keep the newline
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            end = n if j == -1 else j + 2
            out.append("\n" * src.count("\n", i, end))
            i = end
        else:
            out.append(c)
            i += 1
    return "".join(out)


# A member-function definition: `void PrintConfigDef::init_fff_params()` or `CLIMiscConfigDef::CLIMiscConfigDef()`.
_FN_DEF_RE = re.compile(r'(?:^|\n)\s*(?:[\w:<>,*&\s]*?\s)?(\w+)::(\w+)\s*\([^)]*\)\s*(?::[^{;]*)?\{', re.M)


def parse_owner_spans(src: str) -> list[tuple[int, str]]:
    """Every declaring function, as (position, name), in source order. A constructor is named by its class
    (``CLIMiscConfigDef``), any other member by its own name (``init_fff_params``), which is how upstream's
    readers refer to them and how ``_OWNER_CLASS`` is keyed."""
    spans = [(m.start(), m.group(1) if m.group(1) == m.group(2) else m.group(2))
             for m in _FN_DEF_RE.finditer(src)]
    spans.sort()
    return spans


def _owner_at(spans: list[tuple[int, str]], pos: int) -> str | None:
    """The innermost function begun at or before ``pos``. Binary search: this runs once per setting."""
    import bisect
    i = bisect.bisect_right(spans, (pos, "￿")) - 1
    return spans[i][1] if i >= 0 else None


def parse_definitions(src: str) -> dict[str, SettingDef]:
    src = strip_comments(src)
    adds = list(_ADD_RE.finditer(src))
    for_loops = {m.end(): m for m in _FOR_KEYS_RE.finditer(src)}
    spans = parse_owner_spans(src)
    out: dict[str, SettingDef] = {}
    blocks: dict[str, str] = {}
    for i, m in enumerate(adds):
        nxt = adds[i + 1].start() if i + 1 < len(adds) else len(src)
        block = src[m.start():_block_end(src, m.start(), nxt)]
        owner = _owner_at(spans, m.start())
        ctype, nullable_call = m.group("type"), m.group(1) == "add_nullable"
        if m.group("lit") and not m.group("axis"):
            out[m.group("lit")] = _parse_block(m.group("lit"), ctype, block, nullable_call=nullable_call,
                                               owner=owner)
            blocks[m.group("lit")] = block
        elif m.group("axis"):
            axes = _axes_before(src, m.start()) or list(_AXES)
            for ax in axes:
                key = m.group("lit") + ax
                out[key] = _parse_block(key, ctype, block, nullable_call=nullable_call,
                                        axis_upper=ax.upper(), origin="loop", owner=owner)
                blocks[key] = block
        elif m.group("ident"):
            loop = next((fl for end, fl in for_loops.items() if 0 <= m.start() - end < 40
                         and fl.group(1) == m.group("ident")), None)
            if loop:                                  # for (const char* key : {"a","b"}) { def = this->add(key, ...)
                for key in re.findall(r'"([^"]+)"', loop.group(2)):
                    out[key] = _parse_block(key, ctype, block, nullable_call=nullable_call, origin="loop",
                                            owner=owner)
                    blocks[key] = block
            # any other identifier form (e.g. add_nullable(opt_key, ...) over existing keys) derives keys that
            # are defined elsewhere; it is a block delimiter only.
    _apply_axis_supplement(out)
    _resolve_enum_aliases(out, blocks, src)
    for d in out.values():
        _grade(d)
    return out


def _apply_axis_supplement(out: dict[str, SettingDef]) -> None:
    for prefix, label, tip, side in _AXIS_SUPPLEMENT:
        for ax in _AXES:
            key = prefix + ax
            if key in out:
                continue
            out[key] = SettingDef(key=key, type="coFloats", label=label % ax.upper(), tooltip=tip % ax.upper(),
                                  category="Machine limits", level="simple", min=0.0, sidetext=side, unit=unit_symbol(side),
                                  origin="supplement")


# ------------------------------------------------------------------------------ handle_legacy
def _skip_lex(src: str, i: int) -> int:
    """If ``src[i]`` starts a comment, string or char literal return the index after it, else ``i``."""
    if src.startswith("//", i):
        j = src.find("\n", i)
        return len(src) if j == -1 else j
    if src.startswith("/*", i):
        j = src.find("*/", i + 2)
        return len(src) if j == -1 else j + 2
    if src[i] in "\"'":
        q, j = src[i], i + 1
        while j < len(src) and src[j] != q:
            j += 2 if src[j] == "\\" else 1
        return j + 1
    return i


def _balanced(src: str, i: int, op: str, cl: str) -> int:
    """``src[i] == op``; return the index just past the matching ``cl``."""
    depth, n = 0, len(src)
    while i < n:
        j = _skip_lex(src, i)
        if j != i:
            i = j
            continue
        if src[i] == op:
            depth += 1
        elif src[i] == cl:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced")


def _top_level(body: str) -> str:
    """``body`` with every nested ``{...}`` blanked, so assignments in inner ifs are not mistaken for ours."""
    out, i = [], 0
    while i < len(body):
        j = _skip_lex(body, i)
        if j != i:
            out.append(body[i:j])
            i = j
        elif body[i] == "{":
            k = _balanced(body, i, "{", "}")
            i = k
        else:
            out.append(body[i])
            i += 1
    return "".join(out)


def _legacy_branches(src: str) -> list[tuple[str, str]]:
    m = re.search(r'void\s+PrintConfigDef::handle_legacy\s*\(\s*t_config_option_key\s*&\s*opt_key[^)]*\)\s*\{', src)
    if not m:
        return []
    start = m.end() - 1
    body = src[start + 1:_balanced(src, start, "{", "}") - 1]
    branches: list[tuple[str, str]] = []
    pos = 0
    while True:
        m_if = re.compile(r'if\s*\(').search(body, pos)
        if not m_if:
            break
        p0 = m_if.end() - 1
        p1 = _balanced(body, p0, "(", ")")
        cond = body[p0 + 1:p1 - 1]
        b0 = body.find("{", p1)
        b1 = _balanced(body, b0, "{", "}")
        branches.append((cond, body[b0 + 1:b1 - 1]))
        m_else = re.compile(r'(?:\s|//[^\n]*\n|/\*.*?\*/)*else\s*', re.S).match(body, b1)
        if m_else and re.compile(r'if\s*\(').match(body, m_else.end()):
            pos = m_else.end()
        else:
            pos = b1          # a new chain may follow; keep scanning
    return branches


def parse_legacy(src: str) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """-> (rename_map, conditional_rules). Only branches that are a pure ``opt_key == "a" || opt_key == "b"``
    and assign a non-empty new key at their top level are renames. Anything depending on ``value`` is a
    conditional rule: reported, never applied blindly."""
    renames: dict[str, str] = {}
    conditional: list[dict[str, Any]] = []
    for cond, body in _legacy_branches(src):
        olds = re.findall(r'opt_key\s*==\s*"([^"]+)"', cond)
        if not olds:
            continue
        top = _top_level(body)
        new = re.search(r'opt_key\s*=\s*"([^"]*)"', top)
        value_fix = bool(re.search(r'\bvalue\s*=[^=]', body))
        if "value" in cond or "&&" in cond or not new:
            conditional.append({"keys": olds, "condition": " ".join(cond.split())[:200],
                                "renames_to": new.group(1) if new else None, "touches_value": value_fix})
        elif new.group(1) == "":
            conditional.append({"keys": olds, "condition": " ".join(cond.split())[:200],
                                "renames_to": "", "touches_value": value_fix})
        else:
            for old in olds:
                renames[old] = new.group(1)
            if value_fix:
                conditional.append({"keys": olds, "condition": "unconditional rename that also rewrites the value",
                                    "renames_to": new.group(1), "touches_value": True})
    return renames, conditional


def parse_obsolete(src: str) -> list[str]:
    """Keys upstream silently discards on load (the ``ignore`` set at the end of ``handle_legacy``)."""
    m = re.search(r'static\s+std::set<std::string>\s+ignore\s*=\s*\{(.*?)\};', src, re.S)
    if not m:
        return []
    body = re.sub(r'//[^\n]*', "", m.group(1))
    return sorted(set(re.findall(r'"([^"]+)"', body)))


# ------------------------------------------------------------------------------ top level
# ------------------------------------------------------------------------------ derived filament overrides
_FILAMENT_OVERRIDE_LIST_RE = re.compile(r'filament_extruder_override_keys\s*=\s*\{(?P<body>.*?)\}\s*;', re.S)
_FILAMENT_OVERRIDE_MODE_RE = re.compile(
    r'for\s*\(\s*auto\s*&\s*opt_key\s*:\s*filament_extruder_override_keys\s*\).*?'
    r'if\s*\((?P<cond>.*?)\)\s*def->mode\s*=\s*(?P<yes>com\w+)\s*;\s*else\s*def->mode\s*=\s*(?P<no>com\w+)\s*;', re.S)


def _apply_filament_overrides(out: dict[str, SettingDef], stripped_src: str) -> int:
    """Upstream declares the per-filament retraction overrides (``filament_retraction_length``, ``filament_z_hop`` ...)
    in a loop that COPIES the printer's own extruder definition under a ``filament_`` prefix. The per-block regex
    cannot see a copy, so 13 settings a real preset holds and Orca resolves were missing from the schema (measured
    against a real Snapmaker U1 slice). Reproduce the copy: the same type, label, range and choices as the printer
    setting, nullable, at the level upstream's loop assigns. Returns how many were added."""
    m = _FILAMENT_OVERRIDE_LIST_RE.search(stripped_src)
    if not m:
        return 0
    prefix = "filament_"
    mode = _FILAMENT_OVERRIDE_MODE_RE.search(stripped_src)
    simple = set(re.findall(r'"([^"]+)"', mode.group("cond"))) if mode else set()
    added = 0
    for key in re.findall(r'"([^"]+)"', m.group("body")):
        if key in out or not key.startswith(prefix):
            continue
        base = out.get(key[len(prefix):])
        if base is None:
            continue
        d = replace(base, key=key, nullable=True, origin="loop", scope=None, reasons=[],
                    notes=list(base.notes) + ["copied from the printer's setting of the same name, as upstream's loop does"])
        if mode:
            d.level = _LEVELS.get(mode.group("yes") if key in simple else mode.group("no"), d.level)
        _grade(d)
        out[key] = d
        added += 1
    return added


# ------------------------------------------------------------------------------ scope (Preset.cpp)
_SCOPE_LISTS = (("process", ("s_Preset_print_options",)),
                ("filament", ("s_Preset_filament_options",)),
                ("machine", ("s_Preset_machine_limits_options", "s_Preset_printer_options")))

# SCOPE THAT UPSTREAM'S OWN LISTS DO NOT GIVE, MEASURED AGAINST THE REAL BINARY (OrcaSlicer 2.4.2).
#
# `scope` says which preset file the hub must write a changed setting into. Without one the runner refuses the
# slice, so a setting with no scope cannot be changed however well we understand it. 27 settings are real
# filament-printer print settings by upstream's own declaration (``init_fff_params``, no ``nocli``) yet appear in
# none of the ``s_Preset_*_options`` lists in ``Preset.cpp`` -- among them `brim_ears`, `filament_colour`,
# `curr_bed_type` and both wipe-tower positions. They were simply unreachable.
#
# These 23 are the ones a real Orca ACCEPTS: each was written into a preset file, a 20 mm cube was sliced, and
# Orca's own ``--export-settings`` was read back and found to carry the value. The other 4 are NOT here --
# `extruder` and `tree_support_with_infill` are dropped wherever they are written, and `filament_map_mode` and
# `other_layers_print_sequence_nums` are recalculated -- so they stay unchangeable, which is the truth and is
# what the customer is told.
#
# `flush_volumes_matrix` IS in this table, and the argument about it is worth keeping because it is how a probe
# lies. Review found two runs disagreeing, and both were defective:
#   * the first sent a ONE-element list for a value that holds one number per filament pair (16 on a
#     four-tool U1). Orca normalised the malformed value, which read as "Orca ignored me".
#   * the second sent sixteen ZEROES -- and Orca echoed them, which proves nothing, because a setting Orca
#     ignores echoes a value it already had just as faithfully.
# Settled by sending a value Orca could not have chosen: `["137"] * 16` against a baseline of
# `["0", "280", "280", ...]`. All sixteen came back as 137, so it is honoured. `sample_value` now takes the
# WIDTH from what Orca reports and forces the sample to DIFFER from the current value, so neither mistake is
# reachable again, and a run that gets its own value back now reports `ignored_kept_its_own_value`.
#
# This is a measurement, not a convention, and it is reproducible:
# ``python3 hub/scripts/probe_unscoped_settings.py --include-measured`` re-measures every key in this table
# (and the ones that failed) against whatever Orca is installed and prints the table it would write. Without
# that flag it probes only the keys still lacking a scope, which is the day-to-day question. A key here is
# marked ``scope_source: "measured"`` so it is never mistaken for one upstream filed itself, and the runner
# still reads ``--export-settings`` back after every slice and warns if an override did not take effect.
_MEASURED_SCOPES = {
    "bbl_calib_mark_logo": "process",
    "brim_ears": "process",
    "curr_bed_type": "process",
    "enable_filament_dynamic_map": "process",
    "extruder_ams_count": "process",
    "filament_colour": "filament",
    "filament_colour_type": "filament",
    "filament_map": "filament",
    "filament_multi_colour": "filament",
    "first_layer_print_sequence": "process",
    "first_layer_sequence_choice": "process",
    "flush_multiplier": "process",
    "flush_volumes_matrix": "process",
    "flush_volumes_vector": "process",
    "has_filament_switcher": "process",
    "has_scarf_joint_seam": "process",
    "nozzle_volume_type": "process",
    "other_layers_print_sequence": "process",
    "other_layers_sequence_choice": "process",
    "preset_name": "process",
    "preset_names": "process",
    "wipe_tower_x": "process",
    "wipe_tower_y": "process",
}


def _braced(src: str, name: str) -> str | None:
    i = src.find(f"std::vector<std::string> {name}")
    j = src.find("{", i) if i >= 0 else -1
    if j < 0:
        return None
    try:
        return src[j:_balanced(src, j, "{", "}")]
    except ValueError:
        return None


def parse_scopes(preset_src: str) -> dict[str, str]:
    """key -> "process" | "filament" | "machine", from the option lists upstream's ``Preset.cpp`` declares. A key that
    appears in two lists (a handful do) takes the first of process, filament, machine: the order the runner already
    uses when it looks for the preset that holds a setting."""
    stripped = strip_comments(preset_src)
    out: dict[str, str] = {}
    for scope, names in _SCOPE_LISTS:
        for name in names:
            body = _braced(stripped, name)
            if body is None:
                continue
            for key in re.findall(r'"([A-Za-z0-9_]+)"', body):
                out.setdefault(key, scope)
    return out


def _coverage(keys: dict[str, SettingDef], renames: dict[str, str], conditional: list, obsolete: list) -> dict[str, Any]:
    vals = list(keys.values())

    def n(pred) -> int:
        return sum(1 for d in vals if pred(d))
    return {
        "keys": len(vals),
        "with_label": n(lambda d: d.label is not None),
        "with_tooltip": n(lambda d: d.tooltip is not None),
        "with_level": n(lambda d: d.level is not None),
        "with_min": n(lambda d: d.min is not None),
        "with_max": n(lambda d: d.max is not None),
        "with_enum_values": n(lambda d: bool(d.enum_values)),
        "with_enum_labels": n(lambda d: bool(d.enum_labels)),
        "with_category": n(lambda d: d.category is not None),
        "with_scope": n(lambda d: d.scope is not None),
        "with_page": n(lambda d: d.page is not None),
        "with_owner": n(lambda d: d.owner is not None),
        "nocli": n(lambda d: d.nocli),
        "settable": n(lambda d: d.settable),
        "editable": n(lambda d: d.editable),
        "owners": dict(sorted(Counter(d.owner or "-" for d in vals).items())),
        "unsettable_classes": dict(sorted(Counter(d.unsettable_class for d in vals if d.unsettable_class).items())),
        "categories": len({d.category for d in vals if d.category}),
        "levels": dict(sorted(Counter(d.level or "-" for d in vals).items())),
        "types": dict(sorted(Counter(d.type for d in vals).items())),
        "origins": dict(sorted(Counter(d.origin for d in vals).items())),
        "confidence": dict(sorted(Counter(d.confidence for d in vals).items())),
        "rename_pairs": len(renames),
        "conditional_rules": len(conditional),
        "obsolete_keys": len(obsolete),
    }


# ---------------------------------------------------------------------------------------------- the dialog's layout
# Which of Tab.cpp's functions builds which preset's dialog. The machine dialog is built in three places.
_TAB_FUNCS = (("process", "void TabPrint::build()"), ("filament", "void TabFilament::build()"),
              ("filament", "void TabFilament::add_filament_overrides_page()"),
              ("machine", "void TabPrinter::build_fff()"), ("machine", "PageShp TabPrinter::build_kinematics_page()"),
              ("machine", "void TabPrinter::build_unregular_pages"))
_KEY = r'"([a-z0-9_]+)"'
# Every way Tab.cpp puts a setting on a page, as named groups, scanned in source order.
_TAB_TOKEN = re.compile("|".join((
    r'add_options_page\(L\("(?P<page>[^"]+)"\)',
    r'add_options_page\((?P<varpage>page_name)\b',                        # the per-extruder pages ("Extruder 1", ...)
    r'new_optgroup\(L\("(?P<group>[^"]+)"\)',
    r'(?:append_single_option_line|get_option_line|get_option)\(' + _KEY.replace("(", "(?P<key>", 1),
    r'append_option_line\(\s*\w+\s*,\s*"(?P<prefix>[a-z0-9_]+)"\s*\+\s*(?P<suffixvar>\w+)',  # "machine_max_jerk_" + axis
    r'append_option_line\(\s*\w+\s*,\s*' + _KEY.replace("(", "(?P<akey>", 1),
    r'append_option_line\(\s*\w+\s*,\s*(?P<keyvar>\w+)\s*,',            # a loop variable over a named list
    r'std::vector<std::string>\s+(?P<listname>\w+)\s*=?\s*\{(?P<listbody>[^}]*)\}',
    r'for\s*\([^;{)]*?\s:\s*\{(?P<inline>[^}]*)\}\s*\)',                # for (const std::string k : { "a", "b" })
    r'for\s*\([^;{)]*?\s:\s*(?P<loopname>\w+)\s*\)',                   # for (const std::string &k : name)
)))


def layout_slug(heading: str) -> str:
    """An identifier for a page or group heading: "Top/bottom shells" -> "top-bottom-shells". It names the place; the
    title shown is ours (text.GROUP_TITLES)."""
    return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


def parse_layout(tab_src: str) -> dict[str, tuple[str, str | None, int]]:
    """key -> (page, group, order), read from WHICH key upstream's settings dialog (src/slic3r/GUI/Tab.cpp) places on
    which page and in which group, in the order it lists them. A key placed twice keeps its first place. A key the
    dialog never shows is absent, and the app falls back to its old grouping for it. A regex pass like the rest of
    this file: best effort, measured (528 of 637 settable keys placed before the list forms were read)."""
    src = strip_comments(tab_src)
    out: dict[str, tuple[str, str | None, int]] = {}
    order = 0
    for kind, start in _TAB_FUNCS:
        i = src.find(start)
        if i < 0:
            continue
        ends = [e for e in (src.find("\nvoid Tab", i + len(start)), src.find("\nPageShp Tab", i + len(start))) if e > 0]
        body = src[i:min(ends)] if ends else src[i:]
        page: str | None = None
        group: str | None = None
        lists: dict[str, list[str]] = {}
        loop: list[str] = []

        def place(key: str) -> None:
            nonlocal order
            if page is not None and key not in out:
                out[key] = (page, group, order)
                order += 1

        for m in _TAB_TOKEN.finditer(body):
            g = m.groupdict()
            if g["page"]:
                page, group = f"{kind}.{layout_slug(g['page'])}", None
            elif g["varpage"]:
                page, group = f"{kind}.extruder", None
            elif g["group"]:
                group = layout_slug(g["group"])
            elif g["key"]:
                place(g["key"])
            elif g["akey"]:
                place(g["akey"])
            elif g["prefix"]:
                for suffix in lists.get(g["suffixvar"] + "s", lists.get("axes", ["x", "y", "z", "e"])):
                    place(g["prefix"] + suffix)
            elif g["keyvar"]:
                for k in loop:
                    place(k)
            elif g["listname"]:
                lists[g["listname"]] = re.findall(r'"([A-Za-z0-9_]+)"', g["listbody"])
            elif g["inline"] is not None:
                for k in re.findall(r'"([a-z0-9_]+)"', g["inline"]):
                    place(k)
            elif g["loopname"]:
                loop = lists.get(g["loopname"], [])
    return out


def build_schema(src: str, tag: str = "unknown", preset_src: str | None = None, tab_src: str | None = None) -> Schema:
    keys = parse_definitions(src)
    stripped = strip_comments(src)
    _apply_filament_overrides(keys, stripped)
    if preset_src:
        for key, scope in parse_scopes(preset_src).items():
            if key in keys:
                keys[key].scope = scope
                keys[key].scope_source = "preset_cpp"
    # Only ever FILLS a gap: upstream's own lists always win, so a later Orca that files one of these itself
    # silently takes over and the measurement becomes dead weight rather than a conflicting second opinion.
    for key, scope in _MEASURED_SCOPES.items():
        d = keys.get(key)
        if d is not None and d.scope is None and d.settable:
            d.scope, d.scope_source = scope, "measured"
    if tab_src:
        for key, (page, group, order) in parse_layout(tab_src).items():
            if key in keys:
                keys[key].page, keys[key].group, keys[key].ui_order = page, group, order
    renames, conditional = parse_legacy(stripped)
    obsolete = parse_obsolete(stripped)
    return Schema(tag=tag, source_sha256=hashlib.sha256(src.encode("utf-8", "replace")).hexdigest(),
                  keys=keys, rename_map=renames, conditional_rules=conditional, obsolete_keys=obsolete,
                  coverage=_coverage(keys, renames, conditional, obsolete))


def generate(source: Path, tag: str = "unknown", preset_source: Path | None = None,
             tab_source: Path | None = None) -> Schema:
    """``preset_source`` is upstream's ``Preset.cpp``; by default the one beside ``source``. Without it no setting has
    a scope, and a setting the chosen preset does not mention cannot be changed (the runner refuses, as it always did)."""
    source = Path(source)
    ps = Path(preset_source) if preset_source else source.with_name("Preset.cpp")
    preset_src = ps.read_text(encoding="utf-8", errors="replace") if ps.is_file() else None
    ts = Path(tab_source) if tab_source else source.with_name("Tab.cpp")
    tab_src = ts.read_text(encoding="utf-8", errors="replace") if ts.is_file() else None
    return build_schema(source.read_text(encoding="utf-8", errors="replace"), tag, preset_src, tab_src)


def schema_filename(tag: str) -> str:
    return f"orca-schema-{re.sub(r'[^0-9A-Za-z._-]', '_', tag)}.json"


def write_schema(schema: Schema, out: Path, facts_only: bool = False) -> Path:
    out = Path(out)
    if out.is_dir() or out.suffix.lower() != ".json":       # a directory (even one not created yet) or a file name
        out = out / schema_filename(schema.tag)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(schema.to_dict(facts_only), indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


# ------------------------------------------------------------------------------ settings the hub STORED earlier
# A SETTING THAT CHANGED TYPE keeps its name but not its values. Upstream's ``handle_legacy()`` turns the old value into
# the new one when Orca reads a file; these are those rewrites, read in PrintConfig.cpp at the tag that changed the type.
# They are listed by hand (the generator keeps value rewrites in ``conditional_rules`` and never applies them blindly),
# and each is used only when the list in use says the key is now a choice and the stored value is not one of its choices.
LEGACY_VALUES: dict[str, dict[str, str]] = {
    # v2.5.x: coBool -> coEnum {disabled, enabled, sparse_infill}
    "enable_arc_fitting": {"1": "enabled", "true": "enabled", "0": "disabled", "false": "disabled"},
}


@dataclass
class StoredSettings:
    """``migrate_stored``'s answer. ``settings`` is what may be used now; ``removed`` were left out and ``notes`` say so."""
    settings: dict[str, Any]
    renamed: dict[str, str] = field(default_factory=dict)     # old name -> name in this OrcaSlicer
    values_fixed: list[str] = field(default_factory=list)     # keys whose stored value was rewritten as Orca does
    removed: list[str] = field(default_factory=list)          # keys this OrcaSlicer does not have
    notes: list[str] = field(default_factory=list)            # one plain sentence per removed key

    def to_dict(self) -> dict[str, Any]:
        return {"renamed": dict(self.renamed), "values_fixed": list(self.values_fixed), "removed": list(self.removed),
                "notes": list(self.notes)}


def _legacy_value(key: str, value: Any, d: SettingDef | None) -> Any:
    table = LEGACY_VALUES.get(key)
    if not table or d is None or d.type not in ("coEnum", "coEnums") or not d.enum_values:
        return value
    one = value[0] if isinstance(value, list) and len(value) == 1 else value
    if isinstance(one, bool):
        one = "1" if one else "0"
    if not isinstance(one, (str, int)) or str(one) in d.enum_values:
        return value
    new = table.get(str(one).strip().lower())
    return value if new is None else ([new] if isinstance(value, list) else new)


def migrate_stored(settings: dict[str, Any], schema: Schema, labels: dict[str, str] | None = None) -> StoredSettings:
    """Setting changes the hub SAVED under an earlier OrcaSlicer (a saved preset's overrides, a past print's settings),
    read for the OrcaSlicer whose list ``schema`` is. Never mutates ``settings`` and never writes anything back: the
    stored record stays as it was, so the 2.4.2 way-back flag reads it as 2.4.2 again.

    * A renamed key takes its new name through upstream's own table (``rename_map``, via ``profiles.apply_renames``).
    * A key whose type changed from on/off to a choice gets the choice Orca itself would read (``LEGACY_VALUES``).
    * A key this OrcaSlicer does not have is LEFT OUT AND SAID, one plain sentence each, never dropped in silence."""
    from .profiles import apply_renames               # profiles never imports this module; kept local all the same
    from .text import label_for
    labels = labels or {}
    renamed_settings, applied, _warn = apply_renames(dict(settings), dict(schema.rename_map or {}), set())
    out = StoredSettings(settings={}, renamed=applied)
    version = schema.tag[1:] if schema.tag.startswith("v") else schema.tag
    for k, v in renamed_settings.items():
        d = schema.keys.get(k)
        if d is None:
            out.removed.append(k)
            out.notes.append(f"OrcaSlicer {version} has no setting called {labels.get(k) or label_for(k)}, "
                             "so that saved change is not used.")
            continue
        nv = _legacy_value(k, v, d)
        if nv is not v:
            out.values_fixed.append(k)
        out.settings[k] = nv
    return out


def load_schema(path: Path) -> Schema:
    return Schema.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def untrusted_reason(doc: Any) -> str | None:
    """Why a GENERATED schema document must not be served, or None if it may be.

    THE DIRECTION OF THE ERROR IS THE POINT. ``SettingDef.settable`` is derived from ``owner`` and ``nocli``, and a file
    from an older generator carries neither, so every key loads as settable -- the print-host password included (found on
    the user's hub: a generator-3 file, 858 of 858 settable; the current generator says 637). A missing fact must never
    read as "yes". So a document is trusted only if it says, in its own words, that a generator at least as new as this one
    wrote it, AND every key carries the ``settable`` verdict itself. An UNSTAMPED file (no ``generator_version``) fails the
    first test, which is the case that matters: the files already out there have a stamp too old, or none.

    This guards against an old file, not a forged one (we defend against accidents)."""
    if not isinstance(doc, dict):
        return "it is not a schema document"
    gv = doc.get("generator_version")
    if isinstance(gv, bool) or not isinstance(gv, int):
        return "it carries no generator stamp (written by an old generator)"
    if gv < GENERATOR_VERSION:
        return f"it was written by generator {gv}, and this hub's is {GENERATOR_VERSION}"
    keys = doc.get("keys")
    if not isinstance(keys, dict) or not keys:
        return "it lists no settings"
    for k, v in keys.items():
        if not isinstance(v, dict) or not isinstance(v.get("settable"), bool):
            return f"setting {k!r} does not say whether it is settable"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m printerpilot_hub.slicer.schema",
                                 description="Generate orca-schema-<tag>.json from upstream PrintConfig.cpp")
    ap.add_argument("--source", required=True, type=Path, help="path to upstream PrintConfig.cpp")
    ap.add_argument("--out", required=True, type=Path, help="a .json file, or a directory (then orca-schema-<tag>.json inside it)")
    ap.add_argument("--tag", default="unknown", help="the upstream release tag the source was taken from, e.g. v2.4.2")
    ap.add_argument("--preset-source", type=Path, default=None,
                    help="upstream Preset.cpp, which says which preset file holds each setting "
                         "(default: Preset.cpp beside --source)")
    ap.add_argument("--tab-source", type=Path, default=None,
                    help="upstream src/slic3r/GUI/Tab.cpp, which says where Orca's dialog shows each setting "
                         "(default: Tab.cpp beside --source)")
    ap.add_argument("--facts-only", action="store_true",
                    help="omit Orca's own wording (label, tooltip, sidetext, enum labels): the form that ships in the hub")
    a = ap.parse_args(argv)
    if not a.source.is_file():
        print(f"error: {a.source} not found", file=sys.stderr)
        return 2
    schema = generate(a.source, a.tag, a.preset_source, a.tab_source)
    if not schema.coverage.get("with_scope"):
        print("warning: no Preset.cpp found, so no setting has a scope: a setting the chosen preset does not "
              "mention will be refused rather than changed. Pass --preset-source.", file=sys.stderr)
    if not any(d.origin != "supplement" for d in schema.keys.values()):
        print("error: no settings found; this does not look like PrintConfig.cpp", file=sys.stderr)
        return 1
    path = write_schema(schema, a.out, a.facts_only)
    for k, v in schema.coverage.items():
        print(f"{k:18}: {v}")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
