"""Which head each colour of a PREPARED file goes on -- the user's answer in Make, carried to the moment the print starts.

THE DEFECT. The user answers the colour question in Make, and the converter honours it: `adapt/engine.py` writes the project so that
the file's tool N IS physical head N (`remap` = source slot -> target slot). Then nothing remembered that. At start:

  * the start sheet (`GET /v1/printers/{id}/files/tools`) re-guessed by colour. On untagged spools every head reads as opaque
    white, every guess ties, and the suggestion handed out heads 0, 1, 2 in order -- so a file whose colours the user put in heads
    1 and 3 was offered heads 0 and 1, and pressing Start unchanged printed the wrong colours;
  * a queue start carried no mapping at all, so a multi-colour file on a multi-head printer was refused outright.

WHAT THIS KEEPS, and where it comes from:

  * `tool_heads` in the adapted project's sidecar (written by the adapt engine): `{tool: head}` for every colour.
  * when that project is sliced, the finished G-code is recorded here BY CONTENT (`fingerprint`), so the answer
    survives the file being copied, renamed into the queue, or saved to the PrinterPilot folder;
  * when the queue sends the file to a printer, the name it was stored under there is recorded too, so a later start
    from the printer's own file list finds the answer.

WHAT IT NEVER DOES: invent an answer. No record -> the old behaviour, and a multi-colour start with no mapping is still
refused by the driver. A record whose heads this printer does not have, or that are empty, is not used.

THREAT MODEL: forgetting. A hand-edited record is not defended against.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from . import colour_match, hostos, paths

KEEP = 500                                  # records of each kind; the oldest go first
_EDGE = 1 << 20                             # bytes hashed from each end of a file


def fingerprint(path: Path | str) -> str | None:
    """Size plus a hash of the first and last MiB. Cheap on a 400 MB file, and a different slice differs in both the
    header (settings, estimates) and the tail (the config block), so two different files do not collide in practice."""
    p = Path(path)
    try:
        size = p.stat().st_size
        h = hashlib.sha256(str(size).encode())
        with p.open("rb") as fh:
            h.update(fh.read(_EDGE))
            if size > _EDGE:
                fh.seek(max(_EDGE, size - _EDGE))
                h.update(fh.read(_EDGE))
        return f"{size}:{h.hexdigest()[:32]}"
    except OSError:
        return None


def clean_heads(raw: Any) -> dict[int, int] | None:
    """`{"0": 0, "3": 3}` -> `{0: 0, 3: 3}`, or None for anything that is not a non-empty map of small whole numbers."""
    if not isinstance(raw, Mapping) or not raw:
        return None
    out: dict[int, int] = {}
    for k, v in raw.items():
        if not str(k).isdigit() or isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < 64:
            return None
        out[int(k)] = v
    return out


class PreparedMaps:
    def __init__(self, path: Path | None = None, clock=time.time):
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path or paths.data_dir() / "prepared_tool_maps.json"

    def _read(self) -> dict[str, Any]:
        try:
            doc = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {"files": {}, "on_printer": {}}
        except (OSError, ValueError):
            return {"__unreadable__": True, "files": {}, "on_printer": {}}
        if not isinstance(doc, dict):
            return {"__unreadable__": True, "files": {}, "on_printer": {}}
        doc.setdefault("files", {})
        doc.setdefault("on_printer", {})
        return doc

    def _write(self, doc: dict[str, Any]) -> None:
        if doc.pop("__unreadable__", False):
            # Keep what could not be read rather than overwrite it.
            os.replace(self.path, self.path.with_suffix(".unreadable"))
        for kind in ("files", "on_printer"):
            items = doc.get(kind) or {}
            if len(items) > KEEP:
                for k, _ in sorted(items.items(), key=lambda kv: kv[1].get("at", 0))[:len(items) - KEEP]:
                    del items[k]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=1)
        hostos.make_private(tmp, created_private=True)
        os.replace(tmp, self.path)

    @staticmethod
    def _rec(printer_id: str, heads: dict[int, int], at: float) -> dict[str, Any]:
        return {"printer_id": printer_id, "heads": {str(k): v for k, v in sorted(heads.items())}, "at": at}

    # ---- a file on the hub, by content
    def remember_file(self, gcode: Path | str, printer_id: str, heads: dict[int, int]) -> bool:
        fp = fingerprint(gcode)
        if fp is None or not heads:
            return False
        with self._lock:
            doc = self._read()
            doc["files"][fp] = self._rec(printer_id, heads, self._clock())
            self._write(doc)
        return True

    def for_file(self, path: Path | str, printer_id: str) -> dict[int, int] | None:
        fp = fingerprint(path)
        if fp is None:
            return None
        rec = self._read()["files"].get(fp)
        if not isinstance(rec, dict) or rec.get("printer_id") != printer_id:
            return None
        return clean_heads(rec.get("heads"))

    # ---- a file on a printer, by the name it was stored under there
    def remember_on_printer(self, printer_id: str, remote_name: str, heads: dict[int, int], size: int | None = None) -> None:
        if not heads or not remote_name:
            return
        with self._lock:
            doc = self._read()
            rec = self._rec(printer_id, heads, self._clock())
            if isinstance(size, int) and not isinstance(size, bool):
                rec["size"] = size
            doc["on_printer"][f"{printer_id}\n{remote_name}"] = rec
            self._write(doc)

    def on_printer(self, printer_id: str, remote_name: str, size: int | None = None) -> dict[int, int] | None:
        """The answer recorded for the file the queue stored under `remote_name`. A name is not an identity: another file
        uploaded later under the same name must not inherit it, so a record that knows its size is used only when the
        printer's file is that size (independent review)."""
        rec = self._read()["on_printer"].get(f"{printer_id}\n{remote_name}")
        if not isinstance(rec, dict):
            return None
        if "size" in rec and rec["size"] != size:
            return None
        return clean_heads(rec.get("heads"))


def heads_from_sidecar(model: Path | str) -> tuple[str, dict[int, int]] | None:
    """`(printer_id, {tool: head})` from an adapted project's sidecar, or None for anything else."""
    from .adapt import rewrite
    p = Path(model)
    if p.suffix.lower() != ".3mf":
        return None
    try:
        side = rewrite.read_sidecar(p) or {}
    except Exception:                       # noqa: BLE001 -- an unreadable sidecar means "no record", never a failure
        return None
    heads = clean_heads(side.get("tool_heads"))
    pid = side.get("printer_id") or (side.get("target") or {}).get("id")
    return (pid, heads) if heads and isinstance(pid, str) and pid else None


# ---- the start sheet's suggestion -----------------------------------------------------------------------------------
YOUR_ANSWER = "The head you chose for this colour when you prepared the file."
YOU_SAID = "You told me this colour is in that head."
FILE_ORDER = ("The printer doesn't say what is loaded in its heads, so this keeps the file's own order. "
              "Check it before you start.")
_BLANK = {None, "", "#FFFFFF", "#FFFFFFFF", "FFFFFF", "FFFFFFFF"}


def _unknown(head: Mapping[str, Any]) -> bool:
    """A head that says nothing about its reel: no tag (sku/official) and no colour other than the opaque white an
    untagged slot reports. NOT the same as a white reel, and never treated as one."""
    if head.get("sku") or head.get("official"):
        return False
    if "official" in head and head.get("colour_hex"):
        return False          # the U1's own record of the head: its white is a white reel (`materials.colour_reported`)
    col = head.get("colour_hex")
    return (col.upper() if isinstance(col, str) else col) in _BLANK


def apply_known(out: dict[str, Any], *, prior: dict[int, int] | None = None,
                told: dict[int, str] | None = None) -> dict[str, Any]:
    """Re-suggest heads on a `file_tools` answer using what is KNOWN, best first:

      1. `prior` -- the user's own answer for this file (Make, or the queue that sent it). Used only if it covers every row
         and every head it names exists here and is not empty.
      2. `told` -- colours he said are in heads the printer cannot describe (`adapt/slot_memory.py`), put in place of
         those heads' blank white, then matched by colour as before.
      3. If every loadable head is unknown and nothing above applies: the file's own order (tool N -> head N), the
         same basis Make uses, instead of a tie broken by position.

    Pure. Changes only `suggested_head`, `suggestion_match`, `suggestion_exact`, and adds `suggestion_note` per row
    and `suggestion_basis` overall. A row the printer could not suggest for is left alone unless rule 1 fills it."""
    if not out.get("needs_mapping") or not out.get("tools"):
        return out
    heads = {h.get("head"): h for h in out.get("heads") or [] if isinstance(h.get("head"), int)}
    loadable = [h for h, v in sorted(heads.items()) if v.get("empty") is not True]
    rows = out["tools"]

    def match(row: dict[str, Any], head: int) -> Any:
        return next((o.get("match") for o in row.get("heads") or [] if o.get("head") == head), None)

    def set_row(row: dict[str, Any], head: int, note: str, exact: bool) -> None:
        row.update(suggested_head=head, suggestion_match=match(row, head), suggestion_exact=exact,
                   suggestion_note=note)

    if prior and all(r.get("tool") in prior and prior[r["tool"]] in loadable for r in rows):
        for r in rows:
            set_row(r, prior[r["tool"]], YOUR_ANSWER, True)
        out["suggestion_basis"] = "your_answer"
        return out

    unknown = [h for h in loadable if _unknown(heads[h])]
    said = {h: c for h, c in (told or {}).items() if h in unknown and isinstance(c, str) and c}
    if said:
        head_cols = [said.get(h, heads[h].get("colour_hex")) if h in heads else None
                     for h in range(max(heads) + 1)]
        head_types = [heads[h].get("type") if h in heads else None for h in range(max(heads) + 1)]
        props = colour_match.propose([r.get("needs_colour_hex") for r in rows], head_cols,
                                     wanted_types=[r.get("needs_type") for r in rows], head_types=head_types,
                                     eligible_heads=loadable)
        for r, p in zip(rows, props):
            if p.get("head") is None:
                continue
            r.update(suggested_head=p["head"], suggestion_match=p.get("match"), suggestion_exact=bool(p.get("exact")))
            if p["head"] in said:
                r["suggestion_note"] = YOU_SAID
        out["suggestion_basis"] = "you_said"
        return out

    if loadable and len(unknown) == len(loadable) and all(r.get("tool") in loadable for r in rows):
        for r in rows:
            set_row(r, r["tool"], FILE_ORDER, False)
        out["suggestion_basis"] = "file_order"
    return out
