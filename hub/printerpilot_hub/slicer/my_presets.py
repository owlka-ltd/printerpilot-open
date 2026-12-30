"""My slicer presets: his own named sets of slicer setting changes, per printer (docs/HUB-API-CONTRACT.md, "My slicer presets").

Save the changes made to a slicer setup as "Alex PETG strong" and reuse them. Until now the phone's overrides died with the session. A
preset here is NOT an Orca preset file: it is a name, the printer it is for, which Orca machine / process / filament it was made on,
and the `overrides` (Orca key -> value) layered on top of them.

Modelled on `lists.py`: one JSON file (`my_slicer_presets.json` under the data dir), written atomically, mode 0600, and a
damaged file is an ERROR (503), never an empty set -- the next write would replace his presets with nothing.

Override keys are checked against the slicer schema through a `known(key) -> bool` the caller supplies, so this module
needs no Orca. Values are kept exactly as given.

THREAT MODEL: ordinary mistakes (a double tap, a stale phone, a damaged file, a typo'd key). Not a hostile caller.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

from .. import hostos, paths
from ..ledger import new_ulid
from ..models import now_iso

MAX_PRESETS = 200
MAX_OVERRIDES = 900
MAX_NAME = 60
MAX_NOTE = 300
MAX_TEXT = 200
FILE_NAME = "my_slicer_presets.json"
_EDITABLE = ("name", "vendor", "machine", "process", "filament", "overrides", "note")


class PresetError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


def clean_name(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise PresetError(422, "A preset needs a name.", "Give it a short name, like Alex PETG strong.")
    name = re.sub(r"\s+", " ", raw).strip()
    if len(name) > MAX_NAME:
        raise PresetError(422, f"That name is longer than {MAX_NAME} characters.", "Use a shorter name.")
    return name


def _text(raw: Any, what: str) -> str:
    if not isinstance(raw, str) or len(raw) > MAX_TEXT:
        raise PresetError(422, f"The {what} must be text of at most {MAX_TEXT} characters.", f"Send the {what} as a string.")
    return raw


def _filament(raw: Any) -> Any:
    if isinstance(raw, list) and all(isinstance(x, str) and len(x) <= MAX_TEXT for x in raw):
        return list(raw)
    return _text(raw, "filament")


def _is_value(v: Any) -> bool:
    if isinstance(v, (str, int, float, bool)):
        return True
    return isinstance(v, list) and all(isinstance(x, (str, int, float, bool)) for x in v)


def _overrides(raw: Any, known: Callable[[str], bool]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PresetError(422, "The setting changes must be an object of setting name to value.",
                          "Send overrides as {\"layer_height\": 0.2}.")
    if len(raw) > MAX_OVERRIDES:
        raise PresetError(422, f"A preset can hold at most {MAX_OVERRIDES} setting changes; this one has {len(raw)}.",
                          "Save fewer changes in this preset.")
    bad = [k for k in raw if not isinstance(k, str) or not known(k)]
    if bad:
        shown = ", ".join(str(k) for k in bad[:5]) + (f" and {len(bad) - 5} more" if len(bad) > 5 else "")
        raise PresetError(422, f"The slicer does not have a changeable setting called: {shown}.",
                          "Remove those settings, or update the hub if they are new.")
    badv = [k for k, v in raw.items() if not _is_value(v)]
    if badv:
        raise PresetError(422, f"These settings have a value the slicer cannot take: {', '.join(badv[:5])}.",
                          "Use text, a number, true/false, or a list of those.")
    return dict(raw)


class MyPresetStore:
    def __init__(self, path: Path | None = None):
        self._path = path
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path or (paths.data_dir() / FILE_NAME)

    # ---- file ------------------------------------------------------------------------------------
    def _load(self) -> list[dict[str, Any]]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as e:
            raise PresetError(503, "The hub could not read your slicer presets.", "Check the hub's disk and try again.") from e
        try:
            presets = json.loads(raw)["presets"]
            if not isinstance(presets, list) or not all(
                    isinstance(x, dict) and x.get("id") and isinstance(x.get("overrides"), dict) for x in presets):
                raise ValueError("presets has the wrong shape")
        except (ValueError, KeyError, TypeError) as e:
            raise PresetError(503, "The slicer presets file on the hub is damaged, so the hub has left it alone.",
                              f"Your presets are still in {self.path.name}. Ask for help rather than adding to them.") from e
        return presets

    def _save(self, presets: list[dict[str, Any]]) -> None:
        p = self.path
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "presets": presets}, fh, indent=1)
            hostos.make_private(tmp, created_private=True)
            os.replace(tmp, p)
        except OSError as e:
            raise PresetError(503, "The hub could not save your slicer presets.",
                              "Check the hub's disk has room and try again. Nothing was changed.") from e

    @staticmethod
    def _taken(presets: list[dict[str, Any]], printer: str, name: str, except_id: str | None = None) -> bool:
        return any(p.get("printer") == printer and p["name"].casefold() == name.casefold() and p["id"] != except_id
                   for p in presets)

    @staticmethod
    def _dup(name: str) -> PresetError:
        return PresetError(409, f"You already have a preset called {name} for this printer.",
                           "Pick another name, or change the one you have.")

    # ---- operations ------------------------------------------------------------------------------
    def list(self, printer: str | None = None,
             migrate: Callable[[dict[str, Any]], tuple[dict[str, Any], list[str]]] | None = None) -> list[dict[str, Any]]:
        """``migrate(overrides) -> (overrides, notes)`` reads each preset's saved changes for the OrcaSlicer the hub
        slices with now (``schema.migrate_stored``): a renamed setting under its new name, a setting that OrcaSlicer no
        longer has left out and said in ``setting_notes``. The FILE IS NOT CHANGED: going back to an older OrcaSlicer
        reads the same presets as they were saved."""
        with self._lock:
            presets = self._load()
        if printer:
            presets = [p for p in presets if p.get("printer") == printer]
        if migrate is not None:
            shown = []
            for p in presets:
                ov, notes = migrate(p["overrides"])
                q = {**p, "overrides": ov}
                if notes:
                    q["setting_notes"] = list(notes)
                shown.append(q)
            presets = shown
        # The file keeps least-recently-touched first (an update moves a preset to the end), so reversing it first makes
        # ties on the one-second timestamp fall newest-first too (sorted is stable).
        return sorted(reversed(presets), key=lambda p: p.get("updated_at") or "", reverse=True)

    def create(self, body: dict[str, Any], known: Callable[[str], bool]) -> dict[str, Any]:
        name = clean_name(body.get("name"))
        printer = body.get("printer")
        if not isinstance(printer, str) or not printer.strip():
            raise PresetError(422, "A preset needs to say which printer it is for.", "Send printer (the printer's id).")
        new: dict[str, Any] = {"id": new_ulid(), "name": name, "printer": printer.strip()}
        for k in ("vendor", "machine", "process"):
            if body.get(k) is not None:
                new[k] = _text(body[k], k)
        if body.get("filament") is not None:
            new["filament"] = _filament(body["filament"])
        new["overrides"] = _overrides(body.get("overrides", {}), known)
        if body.get("note") is not None:
            new["note"] = self._note(body["note"])
        new["created_at"] = new["updated_at"] = now_iso()
        with self._lock:
            presets = self._load()
            if len(presets) >= MAX_PRESETS:
                raise PresetError(422, f"You already have {MAX_PRESETS} saved slicer presets.",
                                  "Delete one you no longer use first.")
            if self._taken(presets, new["printer"], name):
                raise self._dup(name)
            self._save(presets + [new])
        return new

    @staticmethod
    def _note(raw: Any) -> str:
        if not isinstance(raw, str) or len(raw) > MAX_NOTE:
            raise PresetError(422, f"A note can be at most {MAX_NOTE} characters.", "Shorten the note.")
        return raw

    def update(self, preset_id: str, body: dict[str, Any], known: Callable[[str], bool]) -> dict[str, Any]:
        with self._lock:
            presets = self._load()
            hit = next((p for p in presets if p["id"] == preset_id), None)
            if hit is None:
                raise PresetError(404, "That preset is not there any more.", "Pull down to refresh your presets.")
            changes: dict[str, Any] = {}
            for k in _EDITABLE:
                if k not in body:
                    continue
                v = body[k]
                if k == "name":
                    changes[k] = clean_name(v)
                elif k == "overrides":
                    changes[k] = _overrides(v, known)
                elif k == "note":
                    changes[k] = None if v is None else self._note(v)
                elif k == "filament":
                    changes[k] = None if v is None else _filament(v)
                else:
                    changes[k] = None if v is None else _text(v, k)
            if "name" in changes and self._taken(presets, hit["printer"], changes["name"], preset_id):
                raise self._dup(changes["name"])
            for k, v in changes.items():
                if v is None:
                    hit.pop(k, None)
                else:
                    hit[k] = v
            hit["updated_at"] = now_iso()
            self._save([p for p in presets if p is not hit] + [hit])
            return hit

    def upsert_from_source(self, body: dict[str, Any], source: dict[str, Any],
                           known: Callable[[str], bool]) -> tuple[dict[str, Any], bool]:
        """Create, or refresh, the ONE preset made from an outside thing (today: a Spoolman spool). -> (preset, created).

        IDEMPOTENT BY SOURCE, so the same spool made into a preset twice is one preset, not two. The match is printer +
        `source.kind` + `source.id`. On a repeat:
          * the settings this route set LAST time (`source.managed_keys`) are replaced by this time's; any setting the
            customer added to the preset himself is kept;
          * the name is refreshed only if it is still the one we generated (`source.generated_name`); a preset he renamed
            keeps his name;
          * a machine or print profile he added stays.
        `body` carries name, printer, filament, overrides and optionally vendor / note, as for `create`."""
        name = clean_name(body.get("name"))
        printer = body.get("printer")
        if not isinstance(printer, str) or not printer.strip():
            raise PresetError(422, "A preset needs to say which printer it is for.", "Send printer (the printer's id).")
        printer = printer.strip()
        overrides = _overrides(body.get("overrides", {}), known)
        src = {"kind": str(source["kind"]), "id": str(source["id"]), "generated_name": name,
               "managed_keys": sorted(overrides)}
        with self._lock:
            presets = self._load()
            hit = next((p for p in presets if p.get("printer") == printer and isinstance(p.get("source"), dict)
                        and p["source"].get("kind") == src["kind"] and str(p["source"].get("id")) == src["id"]), None)
            if hit is None:
                if len(presets) >= MAX_PRESETS:
                    raise PresetError(422, f"You already have {MAX_PRESETS} saved slicer presets.",
                                      "Delete one you no longer use first.")
                if self._taken(presets, printer, name):
                    raise self._dup(name)
                new: dict[str, Any] = {"id": new_ulid(), "name": name, "printer": printer}
                if body.get("vendor") is not None:
                    new["vendor"] = _text(body["vendor"], "vendor")
                new["filament"] = _filament(body.get("filament"))
                new["overrides"] = overrides
                if body.get("note") is not None:
                    new["note"] = self._note(body["note"])
                new["source"] = src
                new["created_at"] = new["updated_at"] = now_iso()
                self._save(presets + [new])
                return new, True
            old_src = hit["source"]
            if hit["name"] == old_src.get("generated_name") and hit["name"] != name:
                if self._taken(presets, printer, name, hit["id"]):
                    raise self._dup(name)
                hit["name"] = name
            if body.get("vendor") is not None:
                hit["vendor"] = _text(body["vendor"], "vendor")
            hit["filament"] = _filament(body.get("filament"))
            managed_before = set(old_src.get("managed_keys") or ())
            kept = {k: v for k, v in hit["overrides"].items() if k not in managed_before and k not in overrides}
            hit["overrides"] = {**kept, **overrides}
            if len(hit["overrides"]) > MAX_OVERRIDES:
                raise PresetError(422, f"A preset can hold at most {MAX_OVERRIDES} setting changes.",
                                  "Remove some of the changes you added to this preset.")
            if body.get("note") is not None:
                hit["note"] = self._note(body["note"])
            hit["source"] = src
            hit["updated_at"] = now_iso()
            self._save([p for p in presets if p is not hit] + [hit])
            return hit, False

    def by_source(self, printer: str, kind: str) -> dict[str, dict[str, Any]]:
        """{source id: preset} for the presets made from `kind` things for this printer."""
        with self._lock:
            presets = self._load()
        return {str(p["source"].get("id")): p for p in presets if p.get("printer") == printer
                and isinstance(p.get("source"), dict) and p["source"].get("kind") == kind}

    def delete(self, preset_id: str) -> None:
        with self._lock:
            presets = self._load()
            kept = [p for p in presets if p["id"] != preset_id]
            if len(kept) == len(presets):
                raise PresetError(404, "That preset is not there any more.", "Pull down to refresh your presets.")
            self._save(kept)
