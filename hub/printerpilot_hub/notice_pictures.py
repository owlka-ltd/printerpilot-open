"""A PICTURE WITH THE NOTIFICATION (wave 3, feature c). Which picture an event carries, frozen at the moment it happened.

WHAT IS SHOWN (SPEC "Which events carry a picture"):

* ``print_complete``, ``print_error``, ``print_paused`` (every pause kind) and the shutdown incident: the CAMERA FRAME
  of the plate. With no camera or no frame, the MODEL RENDER (``print_picture``'s sources embedded / project /
  printer / drawn).
* ``first_layer_done``: the camera frame ONLY. A model render says nothing about whether the first layer stuck, so
  with no camera there is no picture.
* everything else: no picture.

THE CAMERA FRAME IS NO OLDER THAN ``FRESH_S`` (120 s): the recorder's newest saved frame for the printer when it is
that fresh, otherwise ONE camera snapshot (a read the hub already makes every few seconds while printing).

NEVER A G-CODE LAYER PREVIEW. The only two kinds a notice picture can be are ``camera`` and ``model``, and a model
picture is accepted only from ``MODEL_SOURCES``. ``gcode_preview`` is not imported here, and a picture offered with
any other source is refused (pinned by ``test_notice_pictures.py``).

FROZEN, NOT LOOKED UP LATER. The chosen picture is written once, as a JPEG no larger than ``MAX_BYTES`` (longest side
``MAX_SIDE``), to ``<data dir>/notice_pictures/<notice_id>.jpg`` (mode 0600), with a small sidecar saying which
printer, which event and which source. It is the moment of the event: a frame read later would show a later plate.
Pruned to ``KEEP_S`` (7 days) and ``KEEP_N`` (200 pictures).

A PICTURE NEVER COSTS THE TEXT. Every step here returns None on any failure; the sender (``push.PushSender.send``)
waits at most ``push.PICTURE_BUDGET_S`` and then sends the text without one. Threat model: accidents (a camera that
hangs, a file that cannot be read, a full disk), not hostile input.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import hostos

log = logging.getLogger("printerpilot.notice_pictures")

FRESH_S = 120.0
MAX_SIDE = 1024
QUALITY = 70                       # "quality 0.7"
MAX_BYTES = 300 * 1024
KEEP_S = 7 * 86400.0
KEEP_N = 200

#: Where a MODEL picture may come from: ``print_picture.SOURCES`` minus "none". Never a G-code layer preview.
MODEL_SOURCES = ("embedded", "project", "printer", "drawn")
KINDS = ("camera", "model")

#: event -> which pictures it may carry, in order of preference.
RULES: dict[str, tuple[str, ...]] = {
    "print_complete": ("camera", "model"),
    "print_error": ("camera", "model"),
    "print_paused": ("camera", "model"),
    "first_layer_done": ("camera",),
}

#: A follow-up note about an incident (the bed could not be reheated) rides `print_error` but is not the moment of the
#: failure: the urgent push before it already carried the picture.
_NO_PICTURE_INCIDENTS = ("printer_shutdown_followup",)

_ID = re.compile(r"^[a-f0-9]{32}$")


def rule_for(event: str, data: dict[str, Any] | None = None) -> tuple[str, ...]:
    """The pictures this push may carry, best first; () for none. Pure."""
    if (data or {}).get("incident") in _NO_PICTURE_INCIDENTS:
        return ()
    return RULES.get(event, ())


def valid_id(notice_id: str) -> bool:
    return bool(_ID.match(notice_id or ""))


@dataclass
class Sources:
    """Where pictures come from. Each returns None for "none"; any exception is also "none".

    ``frame(pid)``    -> (jpeg, taken_at epoch) of the recorder's newest saved frame for this printer
    ``snapshot(pid)`` -> one camera picture taken now
    ``model(pid)``    -> (picture, print_picture source) of the printer's current or just-ended print
    """
    frame: Callable[[str], Awaitable[tuple[bytes, float] | None]]
    snapshot: Callable[[str], Awaitable[bytes | None]]
    model: Callable[[str], Awaitable[tuple[bytes, str] | None]]


async def _try(coro_fn: Callable[[], Awaitable[Any]], what: str) -> Any:
    try:
        return await coro_fn()
    except asyncio.CancelledError:
        raise
    except Exception as e:                       # noqa: BLE001 - a picture source failing is "no picture", never an error
        log.info("notice picture: %s failed: %s: %s", what, type(e).__name__, e)
        return None


async def pick(rule: tuple[str, ...], pid: str, sources: Sources, *, now: float) -> tuple[bytes, str] | None:
    """(picture bytes, "camera"|"model") for this rule, or None. A camera frame only if it is at most FRESH_S old."""
    if "camera" in rule:
        got = await _try(lambda: sources.frame(pid), "recorder frame")
        if got and got[0] and now - float(got[1]) <= FRESH_S:
            return got[0], "camera"
        snap = await _try(lambda: sources.snapshot(pid), "camera snapshot")
        if snap:
            return snap, "camera"
    if "model" in rule:
        got = await _try(lambda: sources.model(pid), "model render")
        if got and got[0] and got[1] in MODEL_SOURCES:
            return got[0], "model"
        if got and got[1] not in MODEL_SOURCES:
            log.warning("notice picture: refused a %r picture as the model render", got[1])
    return None


def to_jpeg(data: bytes, *, max_side: int = MAX_SIDE, quality: int = QUALITY, max_bytes: int = MAX_BYTES) -> bytes | None:
    """The picture as a JPEG, longest side at most ``max_side`` and at most ``max_bytes``. None if it is not a picture
    or cannot be brought under the cap."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.getchannel("A"))
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        q = quality
        while True:
            out = io.BytesIO()
            im.save(out, "JPEG", quality=q, optimize=True)
            blob = out.getvalue()
            if len(blob) <= max_bytes:
                return blob
            if q > 40:
                q -= 10
            elif min(im.size) > 64:
                im = im.resize((max(1, im.width * 3 // 4), max(1, im.height * 3 // 4)))
            else:
                return None
    except Exception as e:                       # noqa: BLE001 - not a readable picture: no picture
        log.info("notice picture: could not make a JPEG: %s: %s", type(e).__name__, e)
        return None


class NoticePictures:
    """The frozen pictures, on disk, and the in-memory index of them (printer, event, alert, source, when)."""

    def __init__(self, root: Path, sources: Sources | None = None, *, clock: Callable[[], float] | None = None,
                 keep_s: float = KEEP_S, keep_n: int = KEEP_N):
        self.root = Path(root)
        self.sources = sources
        self._clock = clock or time.time
        self.keep_s, self.keep_n = keep_s, keep_n
        self._lock = threading.Lock()
        self._index: dict[str, dict[str, Any]] | None = None

    # ---- the index -------------------------------------------------------------------------------------------
    def _load_index(self) -> dict[str, dict[str, Any]]:
        if self._index is not None:
            return self._index
        idx: dict[str, dict[str, Any]] = {}
        try:
            for meta in self.root.glob("*.json"):
                nid = meta.stem
                if not valid_id(nid) or not (self.root / f"{nid}.jpg").exists():
                    continue
                try:
                    doc = json.loads(meta.read_text())
                except (OSError, ValueError):
                    continue
                if isinstance(doc, dict) and doc.get("source") in KINDS:
                    idx[nid] = {**doc, "notice_id": nid}
        except OSError:
            pass
        self._index = idx
        return idx

    # ---- writing ---------------------------------------------------------------------------------------------
    def _write(self, path: Path, blob: bytes) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.root)      # created 0600
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(blob)
            hostos.make_private(tmp, created_private=True)
            hostos.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def store(self, picture: bytes, source: str, *, printer_id: str, event: str, alert_id: str | None = None,
              notice_id: str | None = None, at: float | None = None) -> str | None:
        """Freeze one picture. Returns its notice id, or None when it could not be stored (never raises)."""
        if source not in KINDS:
            log.warning("notice picture: refused source %r", source)
            return None
        jpeg = to_jpeg(picture)
        if jpeg is None:
            return None
        nid = notice_id if notice_id and valid_id(notice_id) else uuid.uuid4().hex
        meta = {"printer_id": printer_id, "event": event, "source": source, "alert_id": alert_id,
                "at": float(at if at is not None else self._clock()), "bytes": len(jpeg)}
        try:
            with self._lock:
                self.root.mkdir(parents=True, exist_ok=True)
                self._write(self.root / f"{nid}.jpg", jpeg)
                self._write(self.root / f"{nid}.json", json.dumps(meta).encode())
                self._load_index()[nid] = {**meta, "notice_id": nid}
        except OSError as e:
            log.warning("notice picture: could not be saved: %s", e)
            return None
        self.prune()
        return nid

    async def freeze(self, event: str, data: dict[str, Any] | None) -> dict[str, Any] | None:
        """THE HOOK THE SENDER CALLS (``PushSender.decorate``): pick, freeze, and say what to add to the push's data.

        Returns ``{"notice_id", "picture"}`` or None (no picture for this event, no source, or any failure)."""
        data = data or {}
        rule = rule_for(event, data)
        pid = str(data.get("printerId") or "")
        if not rule or not pid or self.sources is None:
            return None
        got = await pick(rule, pid, self.sources, now=self._clock())
        if got is None:
            return None
        alert = str(data.get("alert_id") or "")
        aid = alert.split("|", 1)[1] if "|" in alert else (alert or None)
        nid = await asyncio.to_thread(self.store, got[0], got[1], printer_id=pid, event=event, alert_id=aid)
        return {"notice_id": nid, "picture": got[1]} if nid else None

    # ---- reading ---------------------------------------------------------------------------------------------
    def get(self, notice_id: str) -> tuple[bytes, str] | None:
        """(jpeg, "camera"|"model") of a frozen picture, or None."""
        if not valid_id(notice_id):
            return None
        with self._lock:
            meta = self._load_index().get(notice_id)
        if meta is None:
            return None
        try:
            return (self.root / f"{notice_id}.jpg").read_bytes(), str(meta["source"])
        except OSError:
            return None

    def latest(self, printer_id: str, *, event: str | None = None, alert_id: str | None = None,
               since: float | None = None) -> dict[str, Any] | None:
        """The newest frozen picture for this printer (and event / alert), made at or after ``since``."""
        with self._lock:
            rows = [m for m in self._load_index().values() if m.get("printer_id") == printer_id
                    and (event is None or m.get("event") == event)
                    and (alert_id is None or m.get("alert_id") == alert_id)
                    and (since is None or float(m.get("at") or 0) >= since)]
        return max(rows, key=lambda m: float(m.get("at") or 0)) if rows else None

    @staticmethod
    def url(notice_id: str) -> str:
        return f"/v1/notices/{notice_id}/picture"

    # ---- pruning ---------------------------------------------------------------------------------------------
    def prune(self, now: float | None = None) -> int:
        """Drop pictures older than ``keep_s`` and all but the newest ``keep_n``. Returns how many went."""
        t = self._clock() if now is None else now
        with self._lock:
            idx = self._load_index()
            ordered = sorted(idx.values(), key=lambda m: float(m.get("at") or 0), reverse=True)
            going = [m["notice_id"] for i, m in enumerate(ordered)
                     if i >= self.keep_n or t - float(m.get("at") or 0) > self.keep_s]
            for nid in going:
                for suffix in (".jpg", ".json"):
                    try:
                        hostos.unlink(self.root / f"{nid}{suffix}", missing_ok=True)
                    except OSError:
                        pass
                idx.pop(nid, None)
        return len(going)
