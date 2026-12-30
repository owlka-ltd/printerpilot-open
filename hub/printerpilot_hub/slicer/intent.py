"""The intent map: the slicer settings an LLM may change on its OWN (the adapt flow's departures), and the hard limits on each.

This is NOT the list of what the assistant may change when the customer asks for something: that is every setting in the
slicer schema (``ask/reach.py``). Here it remains the whitelist for changes nobody asked for, and the source of the usual
range and plain meaning of the settings people ask about most.

``intent_map.json`` is DATA, versioned, and part of the blessed tuple. This module is a thin loader plus the
range arithmetic. ``check`` on a key outside the map is a refusal, not a pass-through (that is the adapt flow's rule).

A key's allowed range is its base ``range`` INTERSECTED with the narrowing for the printer shape and for the
filament class, when those exist. Overrides may only narrow; the loader rejects a map where one reaches
outside its base range or leaves an empty intersection, so a bad edit fails at load, not mid-slice.

Threat model: this stops an agent that is merely wrong (asks for 400 C on PLA, or wall_loops=0). It is not
an adversarial boundary.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAP_PATH = Path(__file__).with_name("intent_map.json")
TYPES = ("int", "float", "percent", "bool", "enum")


class IntentMapError(Exception):
    """The map file is malformed. Raised at load time."""


@dataclass(frozen=True)
class Verdict:
    ok: bool
    key: str
    value: Any = None            # normalised value in Orca's string form (valid only when ok)
    clamped: bool = False        # value was outside the range and was pulled to the nearest limit
    reason: str = ""
    allowed: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "key": self.key, "value": self.value, "clamped": self.clamped,
                "reason": self.reason, "allowed": self.allowed}


def filament_class(filament_type: str | None) -> str:
    t = (filament_type or "").upper().strip()
    if t.startswith("PLA"):
        return "PLA"
    if t.startswith("PETG") or t == "PET":
        return "PETG"
    if t.startswith(("ABS", "ASA")):
        return "ABS"
    if t.startswith(("TPU", "TPE")):
        return "TPU"
    return "OTHER"


def _fmt(n: float) -> str:
    return str(int(n)) if float(n).is_integer() else repr(round(float(n), 6))


class IntentMap:
    def __init__(self, doc: dict[str, Any]):
        self._doc = doc
        self.version: str = str(doc["version"])
        self.printer_classes: list[str] = list(doc.get("printer_classes", []))
        self.filament_classes: list[str] = list(doc.get("filament_classes", []))
        self._keys: dict[str, dict[str, Any]] = doc["keys"]
        self._validate()

    # -- validation
    def _validate(self) -> None:
        if not self._keys:
            raise IntentMapError("intent map has no keys")
        for k, e in self._keys.items():
            t = e.get("type")
            if t not in TYPES:
                raise IntentMapError(f"{k}: unknown type {t!r}")
            for f in ("label", "meaning"):
                if not str(e.get(f) or "").strip():
                    raise IntentMapError(f"{k}: missing {f}")
            if t == "enum":
                if not e.get("values"):
                    raise IntentMapError(f"{k}: enum with no values")
                continue
            if t == "bool":
                continue
            base = e.get("range")
            if not base or base["min"] > base["max"]:
                raise IntentMapError(f"{k}: bad base range {base}")
            for group, valid in (("printers", self.printer_classes), ("filaments", self.filament_classes)):
                for cls, r in (e.get(group) or {}).items():
                    if cls not in valid:
                        raise IntentMapError(f"{k}: unknown {group[:-1]} class {cls!r}")
                    if r["min"] < base["min"] or r["max"] > base["max"] or r["min"] > r["max"]:
                        raise IntentMapError(f"{k}: {group} override {cls} {r} is not inside base {base}")
            # every printer x filament combination must leave something to choose
            for pc in [None, *(e.get("printers") or {})]:
                for fc in [None, *(e.get("filaments") or {})]:
                    lo, hi = self._bounds(e, pc, fc)
                    if lo > hi:
                        raise IntentMapError(f"{k}: printer {pc} and filament {fc} leave an empty range")

    @staticmethod
    def _bounds(e: dict[str, Any], printer_class: str | None, filament_class_: str | None) -> tuple[float, float]:
        lo, hi = e["range"]["min"], e["range"]["max"]
        for group, cls in (("printers", printer_class), ("filaments", filament_class_)):
            r = (e.get(group) or {}).get(cls) if cls else None
            if r:
                lo, hi = max(lo, r["min"]), min(hi, r["max"])
        return lo, hi

    # -- reading
    def keys(self) -> list[str]:
        return list(self._keys)

    def allows(self, key: str) -> bool:
        return key in self._keys

    def entry(self, key: str) -> dict[str, Any]:
        return self._keys[key]

    def allowed(self, key: str, printer_class: str | None = None, filament_class_: str | None = None) -> dict[str, Any]:
        e = self._keys[key]
        if e["type"] == "enum":
            return {"values": list(e["values"])}
        if e["type"] == "bool":
            return {"values": ["0", "1"]}
        lo, hi = self._bounds(e, printer_class, filament_class_)
        return {"min": lo, "max": hi}

    def describe(self, printer_class: str | None = None, filament_class_: str | None = None) -> list[dict[str, Any]]:
        """What the LLM is told: key, plain-English meaning and the limits that apply right now."""
        return [{"key": k, "label": e["label"], "meaning": e["meaning"], "type": e["type"], "unit": e.get("unit", ""),
                 "allowed": self.allowed(k, printer_class, filament_class_)} for k, e in self._keys.items()]

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(self._doc))

    # -- checking
    def check(self, key: str, value: Any, printer_class: str | None = None,
              filament_class_: str | None = None, clamp: bool = False) -> Verdict:
        """Validate (and with ``clamp=True`` pull into range) one proposed value."""
        if key not in self._keys:
            return Verdict(False, key, reason=f"{key} is not a setting the assistant may change.")
        e = self._keys[key]
        allowed = self.allowed(key, printer_class, filament_class_)
        t = e["type"]
        raw = value[0] if isinstance(value, (list, tuple)) and len(value) == 1 else value
        if t == "bool":
            s = str(raw).strip().lower()
            if s in ("1", "true", "yes", "on"):
                return Verdict(True, key, "1", allowed=allowed)
            if s in ("0", "false", "no", "off"):
                return Verdict(True, key, "0", allowed=allowed)
            return Verdict(False, key, reason=f"{key} must be on or off, not {raw!r}.", allowed=allowed)
        if t == "enum":
            s = str(raw).strip()
            if s in e["values"]:
                return Verdict(True, key, s, allowed=allowed)
            return Verdict(False, key, reason=f"{s!r} is not an allowed choice for {key}; choose one of "
                           f"{', '.join(e['values'])}.", allowed=allowed)
        text = str(raw).strip()
        m = None if isinstance(raw, bool) else re.fullmatch(r"(-?\d+(?:\.\d+)?)(%?)", text)
        if not m or (m.group(2) and t != "percent"):
            return Verdict(False, key, reason=f"{raw!r} is not a number for {key}.", allowed=allowed)
        n = float(m.group(1))
        if t == "int" and not n.is_integer():
            return Verdict(False, key, reason=f"{key} must be a whole number, not {raw!r}.", allowed=allowed)
        lo, hi = allowed["min"], allowed["max"]
        was_clamped = False
        if n < lo or n > hi:
            if not clamp:
                return Verdict(False, key, reason=f"{_fmt(n)} is outside the allowed {_fmt(lo)} to {_fmt(hi)} for {key} "
                               f"on this printer and filament.", allowed=allowed)
            n, was_clamped = min(max(n, lo), hi), True
        out = _fmt(n) + ("%" if t == "percent" else "")
        return Verdict(True, key, out, clamped=was_clamped, allowed=allowed,
                       reason=f"pulled to the limit {out}" if was_clamped else "")


def load(path: Path | None = None) -> IntentMap:
    p = Path(path) if path else MAP_PATH
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise IntentMapError(f"cannot read intent map {p}: {e}") from None
    try:
        return IntentMap(doc)
    except KeyError as e:
        raise IntentMapError(f"intent map is missing {e}") from None
