"""THE HUB TELLS THE APPS WHAT IT KNOWS, ONCE (workstream B robustness round).

Pure helpers that turn what the hub already has into the fields the apps draw, so the phone, the Mac and the widget cannot
disagree and nothing is "didn't say why" when the cause is known:

  * `paused_block`      `job.paused = {since, kind, text, nozzle_hot, bed_hot}` for a paused print.
  * `finish_confidence` `job.finish_confidence` = "measured" | "header" | "unknown", and the finish fields cleared when the
                        file's header contradicts the file and no live pace has been measured yet.
  * `fill_elapsed`      `job.elapsed_s` whenever `job.started_at` is known and the printer did not say.

Everything is additive: a key an older app does not know is ignored. Nothing here reads or writes a printer.
THREAT MODEL: accidents (a header from another print, a printer that never reported its start), not adversarial input.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from . import pause_reason

#: A heater at or above this (degrees C) is "hot" for the pause card ("nozzle cold, bed off"), or any target above zero.
HOT_C = 50.0

#: `eta_method` values (eta_blend / the Bambu driver) that mean the finish time comes from the file's own header or the
#: slicer's estimate, not from this print's measured pace.
HEADER_METHODS = ("slicer", "prior+slicer", "gcode")
#: ... and from the live pace.
MEASURED_METHODS = ("pace", "blend", "daemon")

_NAME_LAYERS = re.compile(r"(?<![0-9])(\d{1,5})\s*layers?(?![a-z])", re.I)
_NAME_HM = re.compile(r"(?<![0-9a-z])(?:(\d{1,3})h(?:(\d{1,2})m?)?|(\d{1,3})m)(?![0-9a-z])", re.I)


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hot(heaters: list[Any]) -> bool:
    for h in heaters:
        if not isinstance(h, dict):
            continue
        try:
            if float(h.get("target") or 0) > 0 or float(h.get("current") or 0) >= HOT_C:
                return True
        except (TypeError, ValueError):
            continue
    return False


def paused_block(p: dict[str, Any], first_seen: float | None, now: float) -> dict[str, Any] | None:
    """`job.paused` for a paused printer, else None. `since` is when the log pinned the pause, else when the hub first saw
    it; the apps count "paused 3 h" from it, so it survives a hub restart whenever the log still holds the pause."""
    if p.get("state") != "paused":
        return None
    reason = p.get("pause_reason") if isinstance(p.get("pause_reason"), dict) else {}
    job = p.get("job") if isinstance(p.get("job"), dict) else {}
    at = reason.get("at")
    since = at if isinstance(at, (int, float)) and not isinstance(at, bool) and at > 0 else first_seen
    temps = p.get("temps") if isinstance(p.get("temps"), dict) else {}
    nozzles = temps.get("nozzles") if isinstance(temps.get("nozzles"), list) else []
    bed = temps.get("bed")
    return {"since": _iso(since) if since else None,
            "kind": pause_reason.paused_kind(reason, job.get("stage"), job.get("stage_pause_kind")),
            "text": reason.get("text") or pause_reason.UNKNOWN_TEXT,
            "nozzle_hot": _hot(nozzles), "bed_hot": _hot([bed] if isinstance(bed, dict) else [])}


def _name_claims(name: str) -> tuple[int | None, float | None]:
    """(layers, seconds) a file's NAME claims for itself ("..._30layers_1h20.gcode" -> 30, 4800). None where it says nothing."""
    layers = None
    m = _NAME_LAYERS.search(name)
    if m:
        layers = int(m.group(1))
    secs = None
    for m in _NAME_HM.finditer(name):
        if m.group(3):
            secs = int(m.group(3)) * 60.0
        else:
            secs = int(m.group(1)) * 3600.0 + int(m.group(2) or 0) * 60.0
    return layers, secs


def header_contradicts_file(job: dict[str, Any]) -> bool:
    """Does the slicer header disagree with what the file says of itself? A one-hour test cut from a 23-hour file keeps the
    big file's header (layer count, time), so every number read from the header is for a different print. Only a clear
    mismatch counts: the name's layer count against the header's by more than a quarter, or the name's duration against the
    header's by more than a factor of two."""
    layers, secs = _name_claims(str(job.get("file") or ""))
    total = job.get("total_layers")
    if layers and isinstance(total, (int, float)) and not isinstance(total, bool) and total > 0:
        if abs(total - layers) / max(layers, total) > 0.25:
            return True
    est = job.get("slicer_estimate_s")
    if secs and isinstance(est, (int, float)) and not isinstance(est, bool) and est > 0:
        ratio = est / secs
        if ratio > 2 or ratio < 0.5:
            return True
    return False


#: The finish fields cleared when the finish is not known. `eta_confidence` goes to 0 with them.
_FINISH_KEYS = ("eta_at", "eta_str", "remaining_s")


def finish_confidence(job: dict[str, Any]) -> dict[str, Any]:
    """`job` with `finish_confidence` set ("measured" | "header" | "unknown"). A print whose header contradicts its file and
    whose pace has not been measured yet has its finish fields cleared, because a finish time worked out from the wrong
    print's header is worse than none (a 1 h test cut said it would finish in 23 h). A new dict; the input is not edited.
    A job that is not running keeps its numbers and gets no verdict."""
    method = job.get("eta_method")
    if method in MEASURED_METHODS:
        conf = "measured"
    elif job.get("eta_at") is None and job.get("remaining_s") is None:
        conf = "unknown"
    elif method in HEADER_METHODS or method is None:
        conf = "header"
    else:
        conf = "header"
    if conf != "measured" and header_contradicts_file(job):
        out = {**job, "finish_confidence": "unknown", "eta_confidence": 0.0}
        for k in _FINISH_KEYS:
            if k in out:
                out[k] = None
        # The header's layer count is for the other print too ("layer 3 of 722" on a 30-layer cut): not shown as fact.
        if "total_layers" in out:
            out["total_layers"] = None
        return out
    return {**job, "finish_confidence": conf}


def fill_elapsed(job: dict[str, Any], state: str, now: float) -> dict[str, Any]:
    """`elapsed_s` for a running print whose printer did not report one, from `started_at`. A new dict, or the same one when
    nothing changes. A finished job is the manager's `_stop_elapsed_at_end` business and is never touched here."""
    if state not in ("printing", "paused") or job.get("elapsed_s") is not None:
        return job
    raw = job.get("started_at")
    if not raw:
        return job
    try:
        start = datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return job
    if start > now + 60:
        return job              # a start in the future is a clock fault, not an answer
    return {**job, "elapsed_s": max(0, round(now - start))}
