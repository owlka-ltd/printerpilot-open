"""What the customer has TOLD us is in a printer's slots, for slots the printer cannot say for itself.

WHY THIS EXISTS. Measured on a Snapmaker U1: the RFID reader reports every slot as no vendor, weight 0 and opaque white, and the
hub's reel store holds nothing. An untagged spool is invisible to the printer, so a colour mapping done "against what is loaded" is
done against a guess. The customer is the only source. When he maps a file's colours to tools by hand, that is a statement of what
he has in those tools; it is kept here so he is not asked from nothing next time.

A SEPARATE small file, not `filament.json`: a reel there needs a brand, a material and a weight he has not given, and
`FilamentStore` validates that document strictly. This holds one fact per slot: a colour, and when he said it.

THE LIMIT, STATED: an untagged spool swapped by hand cannot be detected. So a remembered colour is only ever a PRE-FILL
labelled "you told me on <date>", never silently trusted as if the printer had reported it. Anything the printer does report
(an RFID tag, a colour entered on its screen) outranks it.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .. import paths


class SlotMemory:
    def __init__(self, path: Path | None = None, clock=time.time):
        self._path = path
        self._clock = clock

    @property
    def path(self) -> Path:
        return self._path or paths.data_dir() / "slot_colours.json"

    def _read(self) -> dict[str, Any]:
        try:
            doc = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            # Unreadable: say nothing is remembered, and do NOT overwrite it on the next write without keeping it.
            return {"__unreadable__": True}
        return doc if isinstance(doc, dict) else {"__unreadable__": True}

    def slots(self, printer_id: str) -> dict[int, dict[str, Any]]:
        doc = self._read()
        mine = doc.get(printer_id) if isinstance(doc.get(printer_id), dict) else {}
        out: dict[int, dict[str, Any]] = {}
        for k, v in mine.items():
            if str(k).isdigit() and isinstance(v, dict) and isinstance(v.get("colour"), str):
                out[int(k)] = v
        return out

    def remember(self, printer_id: str, slot_colours: dict[int, str]) -> None:
        doc = self._read()
        if doc.pop("__unreadable__", False):
            try:
                os.replace(self.path, self.path.with_suffix(".unreadable"))     # keep it; never overwrite what we could not read
            except OSError:
                return
            doc = {}
        mine = doc.setdefault(printer_id, {})
        now = self._clock()
        for slot, colour in slot_colours.items():
            if colour:
                mine[str(slot)] = {"colour": colour, "at": now}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1, sort_keys=True))
        os.replace(tmp, self.path)
