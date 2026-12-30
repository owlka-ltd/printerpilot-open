"""The three classes of setting key, loaded from ``adapt_classes.json`` (DATA, versioned; not code).

    intent   CARRIED: what the designer decided about the OBJECT (layer height, walls, infill, supports, brim).
    machine  REPLACED, never carried: facts about a printer the customer does not own (G-code, bed, motion,
             nozzle, retraction, flavour, temperatures, materials).
    unknown  PRESERVED BUT INERT: kept verbatim, shown read-only, never applied.

Precedence is machine (exact, then pattern), then intent, then unknown. The loader refuses a file where an intent
key would be classed machine, because such a key would be silently uncarried and the file would be lying.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CLASSES_PATH = Path(__file__).with_name("adapt_classes.json")
INTENT, MACHINE, UNKNOWN = "intent", "machine", "unknown"


class ClassesError(Exception):
    """The classification file is malformed. Raised at load time, never mid-adaptation."""


@dataclass(frozen=True)
class Classification:
    cls: str            # intent | machine | unknown
    group: str          # quality, strength, gcode, bed, ... ("" for unknown)


class Classes:
    def __init__(self, doc: dict[str, Any]):
        try:
            self.version: str = str(doc["version"])
            self._intent: dict[str, str] = dict(doc["intent"])
            self._exact: dict[str, str] = dict(doc["machine"]["exact"])
            self._patterns: list[tuple[re.Pattern[str], str]] = [
                (re.compile(p), g) for p, g in doc["machine"]["patterns"]]
        except (KeyError, TypeError, ValueError, re.error) as e:
            raise ClassesError(f"adapt classes file is malformed: {e}") from None
        if not self._intent:
            raise ClassesError("adapt classes file names no intent keys")
        clash = sorted(k for k in self._intent if self._machine_group(k) is not None)
        if clash:
            raise ClassesError(f"keys classed as BOTH intent and machine: {', '.join(clash)}")

    def _machine_group(self, key: str) -> str | None:
        if key in self._exact:
            return self._exact[key]
        for pat, group in self._patterns:
            if pat.search(key):
                return group
        return None

    def classify(self, key: str) -> Classification:
        g = self._machine_group(key)
        if g is not None:
            return Classification(MACHINE, g)
        if key in self._intent:
            return Classification(INTENT, self._intent[key])
        return Classification(UNKNOWN, "")

    def intent_keys(self) -> list[str]:
        return sorted(self._intent)

    def split(self, settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {INTENT: {}, MACHINE: {}, UNKNOWN: {}}
        for k, v in settings.items():
            out[self.classify(k).cls][k] = v
        return out


def load(path: Path | None = None) -> Classes:
    p = Path(path) if path else CLASSES_PATH
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ClassesError(f"cannot read adapt classes {p}: {e}") from None
    return Classes(doc)
