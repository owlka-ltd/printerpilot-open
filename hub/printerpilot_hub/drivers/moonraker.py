"""Moonraker (Klipper) driver: Sovol SV06/07/08, Snapmaker U1, Voron, Qidi, rooted Creality, ...

Status: websocket subscribe (preferred) with HTTP polling fallback. Read-only methods use GET only.
`send()` is the only write path and is called only by the state-bound executor.

Snapmaker U1 extras: four toolheads (extruder..extruder3), filament colour/type from
`print_task_config`, per-channel feed state from `filament_feed left|right`, RFID spool data in
`filament_detect`. Where Moonraker does not expose remaining filament the value is null, never guessed.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import math
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Callable
from typing import Any, AsyncIterator
from urllib.parse import quote

import aiohttp

from .. import bed_floor, bed_verdicts, paths, colour_match, eta_blend, host_watch, pause_reason, printer_panel, printer_source, tool_map
from ..object_names import annotate, is_tower
from ..slicer import tower_shape
from ..models import (apportion_skipped, enforce_tier, eta_confidence, fmt_eta, iso, skip_confidence,
                      skipped_note)
from ..print_identity import moonraker_identity
from ..shutdown_incident import finished_then_stopped, klippy_fault_text, plain_cause
from .base import (BadArgs, Driver, DriverError, NotOnPrinter, PrinterOffline, Unsupported, iter_mjpeg,
                   unused_name)

log = logging.getLogger("printerpilot.moonraker")

# Most extruders the hub will report. Klipper names them `extruder`, `extruder1`, `extruder2`, ... and a printer
# only has the ones in its own object list, so a 4-head U1 and a one-head printer are read exactly as before and a
# 7-tool Sovol M1D (T0-T6) gets all seven. Eight is a sane ceiling, not a measured printer limit.
MAX_EXTRUDERS = 8
EXTRUDER_NAMES = tuple("extruder" if i == 0 else f"extruder{i}" for i in range(MAX_EXTRUDERS))

# Klipper objects worth subscribing to when the printer has them.
WANTED_OBJECTS = (
    "print_stats", "virtual_sdcard", "display_status", "gcode_move", "toolhead", "heater_bed",
    *EXTRUDER_NAMES, "heater_generic chamber_temp",
    "temperature_sensor cavity", "temperature_sensor chamber", "fan", "print_task_config",
    "filament_detect", "filament_feed left", "filament_feed right", "webhooks", "idle_timeout",
    # The light's own state, so the live controls say whether it is on rather than offering two blind buttons. A
    # few bytes each; the SV08 Max reports `value`, the U1 reports `color_data` (both read, GET only).
    "output_pin main_led", "led cavity_led",
)  # exclude_object is deliberately absent: it carries every object's polygon (74 KB on the SV08)

EXCLUSION_TTL_S = 15.0
# The job history only changes when a print ENDS, so the ETA baseline is re-read on this cadence rather than on
# every status poll. See `MoonrakerDriver._eta_baseline`.
HISTORY_TTL_S = 900.0
HISTORY_LIMIT = 200       # enough for the repeated runs that make a prior AND for the per-printer slicer bias
# How many layer boundaries of the current job to keep. The ETA's recent-rate window is four layers
# (`eta_blend.LAYER_RECENT_MIN_SPAN`), so 64 is far more than it asks for and still a fixed, small bound on a
# list that lives as long as the driver -- a thousand-layer print must not grow it a thousand entries.
LAYER_SAMPLE_LAYERS = 64

# Snapmaker U1 camera. The U1 serves no MJPEG and no WebRTC; its camera is a JPEG file that Snapmaker's
# moonraker refreshes (reportedly about every 3 s; not measured here) only while a client holds a
# "monitor" open, and the open/close calls exist on the WEBSOCKET ONLY. That last part is read from Snapmaker's
# own GPL source -- `Snapmaker/u1-moonraker`, `components/repeater.py`, which registers the camera methods with
# `transports=(TransportType.all() & ~TransportType.HTTP)`. That repository is NOT vendored here, so the claim
# is attributed rather than checkable from this tree; what IS checkable here is that the websocket path works,
# which `tests/test_u1_camera.py` pins.
# Everything below is camera-only: camera.start_monitor / camera.stop_monitor go to a separate daemon and
# never touch motion, heaters or G-code. No G-code is sent anywhere in this camera path.
MONITOR_PATH = "/server/files/camera/monitor.jpg"
MONITOR_LIVE_AGE_S = 10.0      # a picture older than this is not presented as live
# Re-wake the moment the picture is too old to be called live. This was 30 s, which left a hole: from 10 s to 30 s old
# the hub refused the picture AND did nothing about it. The U1 once stopped refreshing by itself at 21:00:58; the
# hub said "camera is not live" from 21:01:09 to 21:01:25, the phone gave up on it, and the wake at 21:01:27 brought a picture
# within a second. The refresh is every ~3 s, so 10 s never trips on a normal frame.
MONITOR_WAKE_AGE_S = MONITOR_LIVE_AGE_S
MONITOR_WAKE_COOLDOWN_S = 15.0  # never wake more often than this (was 30 s)
MONITOR_SETTLE_S = 6.0         # after a wake, wait up to this long for a fresh picture (polled; 4 s was measured by hand)
MONITOR_LOG_KEEP = 20          # recovery attempts remembered
MONITOR_LOG_SHOWN = 5          # ...and the number a message may quote
MONITOR_REAPER_POLL_S = 5.0    # how often the idle check runs
MONITOR_IDLE_RELEASE_S = 20.0  # nobody has asked for a picture for this long: hand the camera back
MONITOR_NOTE = ("About one picture every few seconds, not smooth video. This camera looks at the toolheads and the "
                "purge chute, not the build plate, so it cannot show how the part looks.")
# BOTH PARAMETERS ARE REQUIRED, AND THE INTERVAL MUST NOT BE ZERO. Measured against a Snapmaker U1, firmware as
# shipped, all three payloads tried in one session:
#   {"domain":"lan"}              -> error -32602 "Missing required params: domain, interval"
#   {"domain":"lan","interval":0} -> result `null`; the picture stays frozen (same byte length every fetch)
#   {"domain":"lan","interval":1} -> {"state":"success", "url":"/files/camera/monitor.jpg"}, and the picture
#                                    then MOVES (four fetches, four different byte lengths)
# `interval` was dropped from this call earlier the same day on the reasoning that it was undocumented. It is
# undocumented AND required, which is why this is written down here: nothing in the test suite can see it, since
# every test stubs the websocket, so the only thing standing between this and a dead camera is this comment and
# `test_the_wake_sends_the_payload_the_printer_requires`.
MONITOR_START_PARAMS = {"domain": "lan", "interval": 1}
MONITOR_STOP_PARAMS = {"domain": "lan"}

FAN_PREFIXES = ("fan_generic ", "heater_fan ", "controller_fan ", "temperature_fan ")
#: The Sovol SV08 family's four generic fans, by what they do (front cooling, back,
#: auxiliary, exhaust; fan0 is the part-cooling fan, `shutdown_incident`). Used only when a printer has exactly these four
#: and the SV08's hotend fan, so another printer's "fan2" is never given an SV08 name. The screen said "Fan0".."Fan3"
#: (real-maker check).
SV08_FAN_NAMES = {"fan0": "Front cooling", "fan1": "Back cooling", "fan2": "Auxiliary", "fan3": "Exhaust"}

# How long `configfile.settings` is reused for. A printer's config only changes when it restarts, and one
# pre-flight run reads it three or four times; see `MoonrakerDriver._config_settings`.
CONFIG_TTL_S = 30.0
HISTORY_STATUS = {"completed": "completed", "cancelled": "cancelled"}   # anything else that ended is an error
IN_FLIGHT = ("in_progress",)
_OBJECT_NAME_RE = re.compile(r"^[A-Za-z0-9_.:+\-]{1,100}$")

PRINT_STATE_MAP = {
    "standby": "idle", "ready": "idle", "printing": "printing", "paused": "paused",
    "complete": "complete", "cancelled": "cancelled", "error": "error",
}
FILAMENT_DENSITY_G_CM3 = 1.24   # PLA; an estimate, labelled as such
FILAMENT_DIAMETER_MM = 1.75

_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
_OLD_LOG_RE = re.compile(r"klippy\.log\.[A-Za-z0-9_-]{1,40}")      # a rolled-over klippy.log; never a path
_HEATER_RE = re.compile(r"^(extruder[0-9]?|heater_bed)$")
_FILE_RE = re.compile(r"^[^\x00-\x1f\\]{1,200}$")
CALIBRATE_KINDS = {"bed_mesh": "BED_MESH_CALIBRATE", "shaper": "SHAPER_CALIBRATE",
                   "qgl": "QUAD_GANTRY_LEVEL", "z_tilt": "Z_TILT_ADJUST", "home": "G28"}


def _hex_from_rgba(rgba: str | None) -> str:
    if not rgba or len(rgba) < 6:
        return "#808080"
    return "#" + rgba[:6].upper()


def _tool_index(name: str | None) -> int:
    m = re.fullmatch(r"extruder(\d*)", name or "")
    if not m:
        return 0
    return int(m.group(1) or 0)


def parse_status(objects: dict[str, Any], *, printer_id: str, now: datetime | None = None,
                 meta: dict[str, Any] | None = None, klippy_state: str | None = None,
                 exclusion: dict[str, Any] | None = None, prior: Any = None, bias: Any = None,
                 layer_samples: Any = None, klippy_message: str | None = None,
                 monotonic: Callable[..., float] | None = None) -> dict[str, Any]:
    """Pure function: Moonraker `objects/query` status dict -> partial contract Printer fields.

    Returns keys: state, job, temps, materials, alerts. `meta` is optional file metadata. `exclusion` is
    `summarise_exclusion`'s output, None for a printer without `exclude_object` (then nothing here changes).

    `monotonic` is `Moonraker._floor_progress`, the one piece of per-print MEMORY this function needs
    and deliberately does not own: it keeps a progress bar from retreating inside a print. Passed in
    the same way as `layer_samples`, so this stays a pure function of its arguments and every rule in
    it is a unit test. `None` means no floor, which is what every existing caller gets.
    """
    now = now or datetime.now(timezone.utc)
    meta = meta or {}
    ps = objects.get("print_stats") or {}
    sd = objects.get("virtual_sdcard") or {}
    ds = objects.get("display_status") or {}
    wh = objects.get("webhooks") or {}
    alerts: list[dict[str, Any]] = []

    kstate = klippy_state or wh.get("state")
    if kstate in ("shutdown", "error"):
        # A SHUT-DOWN KLIPPER IS A FAULT, whatever print_stats still says (the U1 sat at "Idle, online" while Klipper was shut down on a
        # bed sensor reading -45 C). `klippy_message` is Klipper's CURRENT reason, read straight from /printer/info; the cached
        # `webhooks` object can still hold the previous one. The alert says it in plain words and keeps Klipper's own text in `detail`
        # (the shutdown incident reads the cause from there).
        state = "error"
        raw = klippy_message or wh.get("state_message") or "Klipper is in an error state."
        text = klippy_fault_text(raw)
        if ps.get("state") == "complete":
            # The print finished and the printer stopped afterwards: still an error NOW (it cannot print), but the words
            # say the print itself was fine. No push: `shutdown_incident` opens only for a stop that began during a print.
            text = finished_then_stopped(raw)
        alerts.append({"id": "klippy-" + kstate, "at": iso(now), "level": "error", "text": text, "detail": raw})
    else:
        state = PRINT_STATE_MAP.get(ps.get("state", "standby"), "idle")
    if ps.get("state") == "error" and ps.get("message"):
        # Klipper's own words stay in `detail`; the sentence is the same plain-words mapping the shutdown alerts use.
        alerts.append({"id": "print-error", "at": iso(now), "level": "error",
                       "text": f"The print stopped with an error: {plain_cause(ps['message'])}.",
                       "detail": ps["message"]})
    elif ps.get("message") and ps.get("state") in ("printing", "paused"):
        alerts.append({"id": "print-message", "at": iso(now), "level": "info", "text": ps["message"]})

    # ---- temps
    nozzles = []
    for key in EXTRUDER_NAMES:
        e = objects.get(key)
        if e is not None:
            nozzles.append({"id": key, "current": round(float(e.get("temperature", 0)), 1),
                            "target": round(float(e.get("target", 0)), 1)})
    bed = objects.get("heater_bed") or {}
    chamber = None
    for key in ("heater_generic chamber_temp", "temperature_sensor cavity", "temperature_sensor chamber"):
        c = objects.get(key)
        if c is not None:
            chamber = {"current": round(float(c.get("temperature", 0)), 1),
                       "target": round(float(c.get("target", 0)), 1)}
            break
    temps = {"nozzles": nozzles,
             "bed": {"current": round(float(bed.get("temperature", 0)), 1),
                     "target": round(float(bed.get("target", 0)), 1)},
             "chamber": chamber}

    # ---- tools / materials (Snapmaker U1 shape, harmless elsewhere)
    ptc = objects.get("print_task_config") or {}
    active_tool = None
    for key in EXTRUDER_NAMES:
        if (objects.get(key) or {}).get("state") == "ACTIVATE":
            active_tool = _tool_index(key)
    if active_tool is None and "toolhead" in objects:
        active_tool = _tool_index(objects["toolhead"].get("extruder"))
    # Exactly one nozzle row is `active`, whatever the state: the tool Klipper has selected, else the first.
    if nozzles:
        selected = next((n for n in nozzles if _tool_index(n["id"]) == active_tool), nozzles[0])
        for n in nozzles:
            n["active"] = n is selected
    materials = []
    colours = ptc.get("filament_color_rgba") or []
    types = ptc.get("filament_type") or []
    vendors = ptc.get("filament_vendor") or []
    subtypes = ptc.get("filament_sub_type") or []
    exist = ptc.get("filament_exist") or []
    for i in range(len(colours)):
        if i < len(exist) and not exist[i]:
            continue
        vendor = vendors[i] if i < len(vendors) else ""
        ftype = types[i] if i < len(types) else ""
        sub = subtypes[i] if i < len(subtypes) else ""
        name = " ".join(x for x in (vendor, ftype, sub) if x)
        materials.append({"slot": i, "tool": i, "colour_hex": _hex_from_rgba(colours[i]),
                          "type": ftype, "name": name, "remaining_pct": None,
                          # One plain, 1-based name per head, the same the heaters use ("Head 2"): the filament card said "Slot
                          # 1" for the head the heaters call "Head 2" (real-maker check).
                          "label": f"Head {i + 1}",
                          "active": active_tool == i and state in ("printing", "paused"),
                          # as the printer reports them; None when it does not (never guessed)
                          "brand": (vendor.strip() or None) if isinstance(vendor, str) else None,
                          "spool_id": _rfid_spool_id(objects, i),
                          # the spool's own tag, when it has one: what it STARTED with, not what is left
                          **_rfid_nominal(objects, i),
                          # The printer already knows the reel's identity; a colour-matching screen
                          # needs it to say "this is the official yellow", not just "#F8F81C".
                          **_slot_identity(ptc, i),
                          **dict(zip(("colour_settable", "colour_not_settable_why"),
                                     u1_colour_verdict(ptc, i, state in ("printing", "paused"))))})

    # ---- job
    job = None
    filename = ps.get("filename") or ""
    # no job card for a print that FINISHED before the printer shut down: a layer count and finish time for yesterday's print
    finished_then_down = kstate in ("shutdown", "error") and ps.get("state") == "complete"
    if filename and not finished_then_down and state in ("printing", "paused", "complete", "cancelled", "error"):
        # WHICH NUMBER IS "PROGRESS", AND WHY IT IS NOT THE LAYER COUNTER.
        #
        # `display_status.progress` is the slicer's own M73 when the file carries one, and otherwise Klipper
        # mirrors the file position into it; `virtual_sdcard.progress` is the file position itself. Either
        # way this is a BYTE-or-slicer figure and never a layer fraction, and the measurement says keep it
        # that way. On the SV08, mid-print: 33.3 h elapsed, layer 47 of 109, file position 79.9%, and the
        # gcode's own estimate 36 h 42 m. File position implies a ~41 h total and the slicer says 36.5 h; the
        # layer count implies ~77 h. So `print_stats.info.total_layer` is the field that is lying -- it is a
        # 16-object plate and the number does not mean what it appears to -- and a layer fraction would have
        # been wrong by a factor of two.
        #
        # `total_layers` is still reported, as a RAW FACT for the app to print ("layer 47 of 109"),
        # and it still never reaches the finish time: `eta_blend` takes the layer counter and the file
        # position into the CONFIDENCE only, because the counter measured 7x worse than the observed
        # pace at the median over 229 real instants and the file position is the conserved budget that
        # can prove a layer basis impossible. Pinned by
        # `test_the_layer_counter_never_moves_the_finish_time`.
        #
        # `is not None` RATHER THAN TRUTHINESS: a slicer that reports M73 at the very start reports
        # `0.0`, which is falsy, so the old test silently fell through to the file position for the
        # first layer of every print that had an M73 at all.
        m73 = ds.get("progress")
        progress = float(m73) if isinstance(m73, (int, float)) and not isinstance(m73, bool) \
            else float(sd.get("progress") or 0.0)
        if state == "complete":
            progress = 1.0
        progress = max(0.0, min(1.0, progress))
        # PROGRESS NEVER GOES BACKWARDS INSIDE ONE PRINT. A bar that retreats reads as a fault the
        # printer does not have, and both sources can twitch: M73 is whatever the slicer wrote, and
        # the file position jumps back when Klipper re-reads after a pause. The floor is per PRINT,
        # not per printer, and it is dropped on exactly the two signals `_note_layer` already uses --
        # the filename changing, or the print clock running backwards, which is the only thing that
        # separates a rerun of the same file from the run before it (`print_duration` never retreats
        # inside a job). Without the second signal a rerun would inherit the last run's floor and sit
        # at 100% from its first layer.
        if monotonic is not None:
            progress = monotonic(filename, pdur_now=float(ps.get("print_duration") or 0.0),
                                 progress=progress)
        total = float(ps.get("total_duration") or 0.0)
        pdur = float(ps.get("print_duration") or 0.0)
        info = ps.get("info") or {}
        eta_at = None
        eta_conf = 0.0
        remaining_s = None
        eta_str = None
        eta_basis = None
        eta_sources: tuple[str, ...] = ()
        if state in ("printing", "paused"):
            # THREE SOURCES, BLENDED, HANDING OVER TO THE OBSERVED PACE ACROSS THE FIRST THIRD. See
            # `eta_blend` for the model, the clocks, the measurements and why a pause needs no arithmetic here.
            # Everything below the blend is unchanged: the skipped-objects correction, `eta_confidence`'s
            # near-the-end raise, and the rule that an unanswerable estimate is left absent rather than guessed.
            # The layer counter and the file position reach the CONFIDENCE and never the finish time: the
            # layer counter measured 7x worse than the pace at the median over 229 real instants, and the file
            # position is the conserved budget that can prove a layer basis impossible. See the layer-basis
            # section of `eta_blend` for the numbers and `scripts/eta_backtest.py` to re-run them.
            est = eta_blend.blend(progress, pdur, slicer_s=_num(meta.get("estimated_time")), prior=prior,
                                  bias=bias, wall_gap_s=(total - pdur) if total else None,
                                  speed_factor=_num((objects.get("gcode_move") or {}).get("speed_factor")),
                                  paused=state == "paused",
                                  layer=info.get("current_layer"),
                                  total_layers=info.get("total_layer") or meta.get("layer_count"),
                                  layer_samples=layer_samples, byte_progress=_num(sd.get("progress")))
        else:
            est = None
        if est is not None:
            remaining = est.remaining_s
            eta_at = iso(now + timedelta(seconds=remaining))
            # Grows as the print proceeds, then is raised again by how little time is actually left. Progress
            # alone is not enough: 83% of a twelve-hour print still has two hours of possible error in it, while
            # five minutes from the end there is almost none, whatever the percentage says. See `eta_confidence`.
            # `eta_confidence` raises confidence when little time is left, because a prediction twenty minutes
            # out is nearly certain WHOEVER made it. That holds only if the twenty minutes is measured: with no
            # pace in the number, the time left is the claim, not the evidence for it. So an unmeasured estimate
            # keeps its own figure. See `eta_blend.Blend.measured`.
            eta_conf = eta_confidence(progress, remaining, est.confidence) if est.measured else est.confidence
            remaining_s = round(remaining)
            eta_str = fmt_eta(now + timedelta(seconds=remaining))
            eta_basis, eta_sources = est.basis, est.sources
            if exclusion and exclusion["skipped"] > 0:
                # Objects skipped mid-print: the file still holds their moves, so bring the time down. The
                # confidence is lowered AFTER eta_confidence's raise, see models.skip_confidence.
                adjusted = apportion_skipped(remaining, exclusion["total"], exclusion["skipped"])
                eta_conf = skip_confidence(eta_conf, remaining - adjusted)
                remaining = adjusted
                eta_at = iso(now + timedelta(seconds=remaining))
                remaining_s = round(remaining)
                eta_str = fmt_eta(now + timedelta(seconds=remaining))
        used_mm = float(ps.get("filament_used") or 0.0)
        grams = used_mm * math.pi * (FILAMENT_DIAMETER_MM / 20.0) ** 2 * 0.1 * FILAMENT_DENSITY_G_CM3
        used = ptc.get("extruders_used")
        # `tools_used` is PHYSICAL HEADS and always was. The file's own tool indices are a different
        # set of numbers and reach the app through `job.tools` below -- conflating the two is the
        # defect this whole change is about.
        tools = [i for i, u in enumerate(used) if u] if used else [active_tool or 0]
        job = {
            "file": filename,
            "started_at": iso(now - timedelta(seconds=total)) if total else None,
            "progress": round(progress, 4),
            "layer": int(info.get("current_layer") or 0),
            "total_layers": int(info.get("total_layer") or meta.get("layer_count") or 0),
            "eta_at": eta_at,
            "eta_confidence": eta_conf,
            "thumbnail_url": f"/v1/printers/{printer_id}/job/thumbnail" if meta.get("thumbnails") else None,
            "plastic_g": round(grams, 1),  # estimate from filament length used so far
            "tools_used": tools,
            "elapsed_s": round(total) if total else None,
            "print_duration_s": round(pdur, 1) if ps.get("print_duration") is not None else None,   # excludes pauses
            "total_duration_s": round(total, 1) if ps.get("total_duration") is not None else None,  # includes them
            "remaining_s": remaining_s,
            # The FILE'S OWN claim about its length, so anything downstream that is handed a second opinion on the
            # finish time (the speed daemon, `analytics.overlay`) can check it against the file before showing it.
            "slicer_estimate_s": _num(meta.get("estimated_time")),
            # Which of the three sources the number rests on, as `eta_blend` worked it out: prior | slicer |
            # prior+slicer | blend | pace. The daemon overlay may still replace the whole estimate with its own.
            "eta_method": (est.method if est is not None else None) if eta_at else None,
            "eta_str": eta_str,
        }
        if eta_basis:
            # Plain English, so the customer can tell an estimate resting on a slicer figure from one
            # extrapolated from two measured hours. A hypothesis relayed to the user is a CLAIM.
            job["eta_basis"] = eta_basis
            job["eta_sources"] = list(eta_sources)
        # WHICH COLOUR THE FILE ASKED FOR, AND WHICH HEAD IS SERVING IT. The pair, per file tool, so a
        # screen can show the two swatches side by side -- which is the only form in which "the print
        # is in the wrong colour" is visible before three hours have gone.
        per_tool = _job_tools(meta, ptc)
        if per_tool:
            job["tools"] = per_tool
        if exclusion:
            job["objects"] = {"total": exclusion["total"], "skipped": exclusion["skipped"],
                              "skipped_names": list(exclusion["skipped_names"]), "current": exclusion["current"]}
            if exclusion["skipped"] > 0 and eta_at:
                job["eta_note"] = skipped_note(exclusion["total"], exclusion["skipped"])
    out = {"state": state, "job": job, "temps": temps, "materials": materials, "alerts": alerts}
    tm = tool_map.printer_tool_map(ptc, tool_map.file_tool_count(meta))
    if tm:
        out["tool_map"] = tm
    out.update(parse_extras(objects))
    return out


def _job_tools(meta: dict[str, Any], ptc: dict[str, Any]) -> list[dict[str, Any]]:
    """Per FILE TOOL: the colour and material the file asks for, the head serving it, and what that
    head is actually holding. `[]` when the file says nothing about tools at all.

    A printer with no tool map still gets the rows, with `head` and `head_colour_hex` null: "this file
    needs yellow and blue" is worth saying even where "and your heads hold these" cannot be.

    NO "MISMATCH" VERDICT IS COMPUTED HERE, AND THAT IS DELIBERATE. Measured on the real file and the
    real printer: the slicer's nominal yellow is `#FCEF01` and the reel loaded on the head serving it
    is `#F8F81C`. The mapping is CORRECT and the two hex values differ, so an equality check would
    flag every correctly-mapped tool -- a false "wrong colour" badge on every print, which is how a
    customer learns to ignore the real one. Both values are handed over and the comparison, with
    whatever tolerance a human eye needs, belongs to the screen. See `docs/HUB-API-EXTENSIONS.md` §6.
    """
    count = tool_map.file_tool_count(meta)
    if not count:
        return []
    wanted = tool_map.file_tool_colours(meta)
    loaded = tool_map.head_colours(ptc)
    tm = tool_map.printer_tool_map(ptc, count) or {}
    table = tm.get("file_tool_to_head") or []
    types = [t.strip() for t in str(meta.get("filament_type") or "").split(";")]
    rows: list[dict[str, Any]] = []
    for t in range(count):
        head = table[t] if t < len(table) else None
        row: dict[str, Any] = {"tool": t,
                               "needs_colour_hex": wanted[t] if t < len(wanted) else None,
                               "needs_type": (types[t] or None) if t < len(types) else None,
                               "head": head,
                               "head_colour_hex": (loaded[head] if isinstance(head, int)
                                                   and 0 <= head < len(loaded) else None)}
        rows.append(row)
    return rows


def _heads_for_mapping(ptc: dict[str, Any], head_count: int) -> list[dict[str, Any]]:
    """EVERY physical head, including the empty ones, for the mapping screen.

    WHY THIS IS NOT `materials`. `materials` deliberately SKIPS a head whose `filament_exist` is
    false, because a reel that is not there has nothing to report. That is right for a materials list
    and exactly wrong here: "head 2 is empty" is a thing the customer has to be able to SEE while
    choosing, and a head missing from a list reads as a head that does not exist. So this block is
    positional and complete -- `empty` is a property, never an absence.

    `empty` is None, not False, when the printer did not say. A head nobody can vouch for must not
    render as a head with a reel in it.
    """
    colours = tool_map.head_colours(ptc)
    types = ptc.get("filament_type") or []
    vendors = ptc.get("filament_vendor") or []
    subtypes = ptc.get("filament_sub_type") or []
    exist = ptc.get("filament_exist") or []
    n = max(int(head_count or 0), len(colours))
    rows: list[dict[str, Any]] = []
    for i in range(n):
        ftype = types[i] if i < len(types) and isinstance(types[i], str) else None
        vendor = vendors[i] if i < len(vendors) and isinstance(vendors[i], str) else ""
        sub = subtypes[i] if i < len(subtypes) and isinstance(subtypes[i], str) else ""
        present = exist[i] if i < len(exist) and isinstance(exist[i], bool) else None
        name = " ".join(x for x in (vendor, ftype or "", sub) if x).strip()
        rows.append({"head": i,
                     "colour_hex": colours[i] if i < len(colours) else None,
                     "type": (ftype.strip() or None) if isinstance(ftype, str) else None,
                     "name": name or None,
                     "empty": (None if present is None else not present),
                     **_slot_identity(ptc, i)})
    return rows


def _mapping_tools(meta: dict[str, Any], ptc: dict[str, Any],
                   count: int | None) -> list[dict[str, Any]]:
    """Per USED FILE TOOL for the mapping screen: the colour it wants, a SUGGESTED head, and how near
    every head is -- so the picker can show the comparison for the option the customer is considering
    and not only for the one we guessed.

    ONLY THE TOOLS THAT PUT PLASTIC DOWN GET A ROW. Measured on a live print: the twelve-tool paddle file
    extrudes through three of its twelve declared tools. Twelve rows would ask the user to assign twelve
    heads for a three-colour print and -- twelve being more than four -- would label the suggestion as not
    one-to-one when it comfortably is. Each row keeps its REAL `tool` index, so the start command can name
    the right logical tool. See `tool_map.file_tools_in_use`.

    THE SUGGESTION IS A SUGGESTION. It is computed by `colour_match.propose`, which reproduces the
    printer's own mapping on all three measured captures, and it is still only ever rendered for the
    customer to accept or change. Nothing here starts a print.

    An EMPTY head is excluded from the suggestion but kept in `heads` with its own note, because
    suggesting a head with no filament in it would be a suggestion that cannot be carried out.
    """
    if not count:
        return []
    used = tool_map.file_tools_in_use(meta)
    wanted = tool_map.file_tool_colours(meta)
    wanted_types = [t.strip() or None for t in str(meta.get("filament_type") or "").split(";")]
    head_cols = tool_map.head_colours(ptc)
    head_types = [t if isinstance(t, str) else None for t in (ptc.get("filament_type") or [])]
    exist = ptc.get("filament_exist") or []

    def present(h: int) -> bool | None:
        return exist[h] if h < len(exist) and isinstance(exist[h], bool) else None

    loadable = [h for h in range(len(head_cols)) if present(h) is not False]
    proposals = colour_match.propose(
        [wanted[t] if t < len(wanted) else None for t in used],
        head_cols,
        wanted_types=[wanted_types[t] if t < len(wanted_types) else None for t in used],
        head_types=head_types,
        eligible_heads=loadable) if head_cols else []

    rows: list[dict[str, Any]] = []
    for i, t in enumerate(used):
        wc = wanted[t] if t < len(wanted) else None
        wt = wanted_types[t] if t < len(wanted_types) else None
        p = proposals[i] if i < len(proposals) else None
        options = []
        for h in range(len(head_cols)):
            ht = head_types[h] if h < len(head_types) else None
            options.append({"head": h,
                            "match": colour_match.nearness(colour_match.delta_e(wc, head_cols[h])),
                            **colour_match.head_state(present=present(h), head_type=ht,
                                                      wanted_type=wt)})
        rows.append({"tool": t,
                     "needs_colour_hex": wc,
                     "needs_type": wt,
                     "suggested_head": p["head"] if p else None,
                     "suggestion_match": p["match"] if p else None,
                     # False when there were more tools than heads, so one head must serve two
                     # colours and the suggestion is a starting point rather than a one-to-one answer.
                     "suggestion_exact": bool(p["exact"]) if p else False,
                     "heads": options})
    return rows


def _slot_identity(ptc: dict[str, Any], i: int) -> dict[str, Any]:
    """What `print_task_config` says about slot `i`'s reel beyond its single colour: the vendor's SKU,
    whether the printer counts it as an official spool, and the real colours of a multi-colour reel.

    MEASURED ON THE USER'S U1: slot 2 holds an official Snapmaker SnapSpeed reel and reports `filament_sku:
    900002`, `filament_official: true`. The other three are hand-entered and report `sku: 0`, `official: false`
    -- so a zero SKU is "not said", never a real SKU. `filament_color_multi` reads `{"nums": 1, "colours":
    ["F8F81C"], ...}` for an ordinary reel, so a single-entry list adds nothing and is left out; only a
    genuinely multi-colour reel produces a key here.
    """
    out: dict[str, Any] = {}
    skus = ptc.get("filament_sku")
    sku = skus[i] if isinstance(skus, (list, tuple)) and i < len(skus) else None
    if isinstance(sku, int) and not isinstance(sku, bool) and sku > 0:
        out["sku"] = str(sku)
    official = ptc.get("filament_official")
    if isinstance(official, (list, tuple)) and i < len(official) and isinstance(official[i], bool):
        out["official"] = official[i]
    multi = ptc.get("filament_color_multi")
    if isinstance(multi, (list, tuple)) and i < len(multi) and isinstance(multi[i], dict):
        cols = multi[i].get("colors")
        if isinstance(cols, (list, tuple)) and len(cols) > 1:
            hexes = [c for c in (_hex6_or_none(x) for x in cols) if c]
            if len(hexes) > 1:
                out["colours_hex"] = hexes
    return out


U1_SCREEN_EDIT = "Set it on the U1's screen: Filament > Edit."


def u1_colour_verdict(ptc: dict[str, Any], i: int, active: bool) -> tuple[bool, str | None]:
    """May head `i`'s colour be set from the app? ``(settable, plain sentence when not)`` (wave 3a, Decision 1 = yes). Pure. The
    U1's own edit-filament command refuses an official reel without FORCE, which is never sent, and it RESETS that head's flow
    calibration (`FLOW_RESET_K`), so it is only offered while nothing is printing or paused. A reel that is not clearly
    hand-entered (the report did not say), or one that is multi-colour (a single-colour set would flatten it), is left to the
    printer's screen rather than guessed."""
    colours = ptc.get("filament_color_rgba")
    if not isinstance(colours, (list, tuple)) or i >= len(colours) or not isinstance(colours[i], str) \
            or len(colours[i]) != 8:
        return False, U1_SCREEN_EDIT
    official = ptc.get("filament_official")
    if not isinstance(official, (list, tuple)) or i >= len(official) or not isinstance(official[i], bool):
        return False, U1_SCREEN_EDIT
    if official[i]:
        return False, "This is an official Snapmaker reel, so the printer reads its colour from the reel."
    if "colours_hex" in _slot_identity(ptc, i):
        return False, U1_SCREEN_EDIT
    if active:
        return False, "Change this colour after the print."
    return True, None


def _hex6_or_none(value: Any) -> str | None:
    return tool_map.hex6(value) if isinstance(value, str) else None


def _rfid_spool_id(objects: dict[str, Any], channel: int) -> str | None:
    """The RFID tag's card UID for this channel from `filament_detect`, or None. A UID of 0 is "no tag" (a
    hand-entered spool), which has no identity to record.

    MEASURED ON THE USER'S U1: a slot holding an official Snapmaker spool reports the UID as its RAW BYTES --
    `"CARD_UID": [0, 185, 80, 2]` -- not as a number. An empty slot reports the integer `0`. The byte-list form used to
    fall through the `isinstance(uid, (int, str))` test and come back None, so on real hardware the spool's identity
    was silently dropped and "this slot has a different spool's tag in it" could never fire. The bytes are rendered as
    hex so the same tag always gives the same string."""
    info = (objects.get("filament_detect") or {}).get("info")
    try:
        uid = info[channel].get("CARD_UID")
    except (TypeError, IndexError, AttributeError, KeyError):
        return None
    if isinstance(uid, bool):
        return None
    if isinstance(uid, (list, tuple)):
        if not uid or not all(isinstance(b, int) and not isinstance(b, bool) and 0 <= b <= 255 for b in uid):
            return None
        return "".join(f"{b:02X}" for b in uid) if any(uid) else None   # all-zero bytes is "no tag"
    if not isinstance(uid, (int, str)) or uid in (0, "", "0"):
        return None
    return str(uid)


def _rfid_nominal(objects: dict[str, Any], channel: int) -> dict[str, Any]:
    """What the spool's own RFID tag says it STARTED with, from `filament_detect`: the label figures, not a
    measurement of what is left. `{}` when the slot has no tag or the tag's numbers are not believable.

    MEASURED ON THE USER'S U1, slot 2, an official Snapmaker SnapSpeed PLA spool: `WEIGHT: 500`, `LENGTH: 150`,
    `DIAMETER: 175`. So weight is grams, length is metres, and diameter is hundredths of a millimetre (175 -> 1.75
    mm). An untagged slot reports 0 for all three, which is "not said", never zero.

    WEIGHT AND LENGTH DO NOT AGREE, and weight is the one to trust: 500 g of 1.75 mm PLA is about 168 m, not the
    150 m on the tag. The reel is counted in grams, so the gram figure is the one taken and the length is carried
    only to be shown. Reconciling them would mean inventing a density the tag never gave."""
    info = (objects.get("filament_detect") or {}).get("info")
    try:
        tag = info[channel]
        if not isinstance(tag, dict):
            return {}
    except (TypeError, IndexError, KeyError):
        return {}

    def plausible(key: str, scale: float, lo: float, hi: float) -> float | None:
        v = tag.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            return None
        f = float(v) * scale
        return f if lo <= f <= hi else None       # 0 lands outside every range below, so "not said" stays None

    out = {"nominal_weight_g": plausible("WEIGHT", 1.0, 10.0, 10000.0),
           "nominal_length_m": plausible("LENGTH", 1.0, 1.0, 2000.0),
           "diameter_mm": plausible("DIAMETER", 0.01, 1.0, 4.0)}
    return {k: v for k, v in out.items() if v is not None}


EXTRUDER_SECTIONS = EXTRUDER_NAMES


def nozzles_from_config(settings: dict[str, Any]) -> list[float]:
    """Klipper `configfile.settings` -> the configured nozzle diameter of EACH extruder, in extruder order. Raises
    Unsupported when no extruder declares a usable diameter. Pure.

    This is the primary fact. A toolchanger whose tools differ (the `0.4+0.6` U1) is not a printer with an unknown
    nozzle: it is a printer with four known ones, and collapsing them to one number threw the interesting case away.
    A section that exists but declares nothing usable is skipped, so the list can be shorter than the tool count; the
    caller must not assume index == tool."""
    out: list[float] = []
    for key in EXTRUDER_SECTIONS:
        v = (settings.get(key) or {}).get("nozzle_diameter")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0:
            out.append(float(v))
    if not out:
        raise Unsupported("nozzle", "This printer's configuration does not state a nozzle diameter.")
    return out


def nozzle_from_config(settings: dict[str, Any]) -> dict[str, Any]:
    """`{"diameter_mm", "type"}`: the single-number CONVENIENCE derived from `nozzles_from_config`. The diameter is None
    when the extruders disagree, because there is no single nozzle for the print; use the list when that matters."""
    found = set(nozzles_from_config(settings))
    return {"diameter_mm": found.pop() if len(found) == 1 else None, "type": None}


def _pretty(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


def light_on(objects: dict[str, Any]) -> bool | None:
    """Is the printer's work light on, as the PRINTER reports it. None when it reports no light we know.

    Read from the same objects the `light` action drives (`build_gcode`): the SV08 Max's `output_pin main_led`
    (`value` 0..1, which the `mainled_on/off` macros set) and the Snapmaker U1's `led cavity_led` (`color_data`, a
    list of [r, g, b, w] per LED). Any non-zero channel counts as on."""
    pin = objects.get("output_pin main_led")
    if isinstance(pin, dict) and isinstance(pin.get("value"), (int, float)) and not isinstance(pin.get("value"), bool):
        return float(pin["value"]) > 0
    led = objects.get("led cavity_led")
    if isinstance(led, dict) and isinstance(led.get("color_data"), list):
        vals = [v for px in led["color_data"] if isinstance(px, (list, tuple)) for v in px
                if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if vals:
            return any(v > 0 for v in vals)
    return None


def parse_extras(objects: dict[str, Any]) -> dict[str, Any]:
    """Extra Printer fields (HUB-API-EXTENSIONS section 1). Only keys the printer actually reports."""
    out: dict[str, Any] = {}
    gm = objects.get("gcode_move") or {}
    if isinstance(gm.get("speed_factor"), (int, float)):
        out["speed_factor"] = round(float(gm["speed_factor"]), 3)
    # The live Z offset in mm: Klipper's `homing_origin[2]`, which is what `SET_GCODE_OFFSET Z=` and
    # `Z_ADJUST=` both move. It is the number the screen shows beside the nudge buttons.
    ho = gm.get("homing_origin")
    if isinstance(ho, (list, tuple)) and len(ho) >= 3 and isinstance(ho[2], (int, float)) \
            and not isinstance(ho[2], bool):
        out["z_offset"] = round(float(ho[2]), 4)
    # The live flow multiplier, 1.0 = 100%: what `M221 S<pct>` sets. Shown beside the flow control so the screen
    # starts from the printer's own value, never from a guess of 100%.
    if isinstance(gm.get("extrude_factor"), (int, float)) and not isinstance(gm.get("extrude_factor"), bool):
        out["flow_factor"] = round(float(gm["extrude_factor"]), 3)
    light = light_on(objects)
    if light is not None:
        out["light_on"] = light
    mr = objects.get("motion_report") or {}
    if isinstance(mr.get("live_velocity"), (int, float)):
        out["live_velocity"] = round(float(mr["live_velocity"]), 1)
    # Where in the file the print has reached, in BYTES. Exposed because `job.progress` is derived from exactly
    # these two numbers and is therefore a byte fraction, not a time fraction -- and because the tuning advisor
    # has to read the part of the file AHEAD of this offset to know which settings the slicer re-asserts.
    sdc = objects.get("virtual_sdcard") or {}
    for key in ("file_position", "file_size"):
        if isinstance(sdc.get(key), int) and not isinstance(sdc.get(key), bool):
            out[key] = int(sdc[key])
    for key, val in objects.items():
        if key.startswith("temperature_sensor ") and isinstance(val, dict) and "temperature" in val:
            n = key.split(" ", 1)[1].lower()
            if "mcu" in n and "mcu_temp" not in out:
                out["mcu_temp"] = round(float(val["temperature"]), 1)
            elif "host" in n and "host_temp" not in out:
                out["host_temp"] = round(float(val["temperature"]), 1)
    fans = []
    fan = objects.get("fan")
    if isinstance(fan, dict) and isinstance(fan.get("speed"), (int, float)):
        fans.append({"name": "fan", "label": "Part fan", "pct": round(float(fan["speed"]) * 100), "controllable": False})
    generic = {k.split(" ", 1)[1] for k in objects if k.startswith("fan_generic ")}
    named = SV08_FAN_NAMES if generic == set(SV08_FAN_NAMES) and "heater_fan hotend_fan" in objects else {}
    for key in sorted(objects):
        if key.startswith(FAN_PREFIXES):
            v = objects[key]
            if isinstance(v, dict) and isinstance(v.get("speed"), (int, float)):
                name = key.split(" ", 1)[1]
                fans.append({"name": name, "label": named.get(name) or _pretty(name), "pct": round(float(v["speed"]) * 100),
                             # only fan_generic takes SET_FAN_SPEED; the rest are controlled by Klipper itself
                             "controllable": key.startswith("fan_generic ")})
    if fans:
        out["fans"] = fans
    return out


# ---- pure mappers for the parity read endpoints ------------------------------------------------
def _iso_epoch(t: Any) -> str | None:
    try:
        return iso(datetime.fromtimestamp(float(t), timezone.utc))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def map_files(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [{"path": r["path"], "name": str(r["path"]).rsplit("/", 1)[-1], "size": int(r.get("size") or 0),
            "modified": _iso_epoch(r.get("modified"))} for r in rows if r.get("path")]
    return sorted(out, key=lambda r: r["modified"] or "", reverse=True)


def map_metadata(meta: dict[str, Any], printer_id: str, path: str) -> dict[str, Any]:
    thumb = None
    if meta.get("thumbnails"):
        thumb = f"/v1/printers/{printer_id}/files/thumbnail?path={quote(path, safe='')}"
    return {"estimated_time_s": meta.get("estimated_time"), "filament_total_mm": meta.get("filament_total"),
            "filament_weight_g": meta.get("filament_weight_total"), "layer_height": meta.get("layer_height"),
            "object_height": meta.get("object_height"), "slicer": meta.get("slicer"), "thumbnail_url": thumb}


def map_history(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Moonraker history -> [{job_id, file, status, started_at, ended_at, duration_s}]. Jobs still running are
    not history; every ending other than completed / cancelled (klippy shutdown, server exit...) is `error`."""
    out = []
    for j in rows:
        st = j.get("status")
        if st in IN_FLIGHT or not j.get("end_time"):
            continue
        out.append({"job_id": str(j.get("job_id")), "file": j.get("filename") or "",
                    "status": HISTORY_STATUS.get(st, "error"), "started_at": _iso_epoch(j.get("start_time")),
                    "ended_at": _iso_epoch(j.get("end_time")),
                    "duration_s": round(float(j.get("total_duration") or 0))})
    return out


def _num(v: Any) -> float | None:
    """A finite, non-negative number or None. Never a bool, never NaN: a filament length that is not one of those
    is "not known", and the reel must not be drawn down by it."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) and f >= 0 else None


def map_filament_history(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Moonraker history -> what a reel needs from each FINISHED job: how many mm of filament the printer says it
    actually pushed (`filament_used`, measured by the printer, not the slicer's plan), plus the slicer's own
    per-filament plan from the file's metadata. Jobs still running are left out. `filament_used_mm` is None when
    the printer did not say, which is "not known", never zero."""
    out = []
    for j in rows:
        if j.get("status") in IN_FLIGHT or not j.get("end_time"):
            continue
        meta = j.get("metadata") if isinstance(j.get("metadata"), dict) else {}
        plan = meta.get("filament_used_mm")
        plan = [x for x in (_num(v) for v in plan)] if isinstance(plan, list) else None
        out.append({"job_id": str(j.get("job_id")), "file": j.get("filename") or "",
                    "status": HISTORY_STATUS.get(j.get("status"), "error"),
                    "started_at": _iso_epoch(j.get("start_time")), "ended_at": _iso_epoch(j.get("end_time")),
                    "filament_used_mm": _num(j.get("filament_used")),
                    "plan_mm": plan if plan and None not in plan else None,
                    "total_mm": _num(meta.get("filament_total"))})
    return out


def map_filament_estimate(meta: dict[str, Any]) -> dict[str, Any]:
    """File metadata -> the slicer's filament estimate for a file: total mm, grams as the slicer worked them out,
    and the per-filament split when the file carries one. Every field is None when the file does not say."""
    plan = meta.get("filament_used_mm")
    plan = [_num(v) for v in plan] if isinstance(plan, list) else None
    return {"total_mm": _num(meta.get("filament_total")), "weight_g": _num(meta.get("filament_weight_total")),
            "per_filament_mm": plan if plan and None not in plan else None}


def map_spoolman_spools(doc: Any) -> list[dict[str, Any]]:
    """Spoolman's `GET /v1/spool` (a list) -> [{id, material, name, brand, colour_hex, remaining_g, remaining_mm,
    nominal_weight_g, spool_weight_g, density_g_cm3, diameter_mm, archived, extruder_temp_c, bed_temp_c, price}].
    Whatever Spoolman did not say stays None. Read-only.

    FIELD NAMES ARE SPOOLMAN'S OWN, taken from its API models (Donkie/Spoolman, MIT), not guessed:
    `Spool.remaining_weight` / `initial_weight` / `spool_weight` / `used_weight` / `remaining_length` (MILLIMETRES)
    / `archived` / `price`, and `Filament.weight` (a full spool's net grams) / `spool_weight` / `material` / `name` /
    `diameter` / `density` / `color_hex` / `vendor` / `price` / `settings_extruder_temp` / `settings_bed_temp`.

    The density and diameter matter: for a Spoolman customer they are the REAL figures for that filament, so the
    reel need not fall back on PrinterPilot's table of typical densities."""
    out = []
    for sp in doc if isinstance(doc, list) else []:
        if not isinstance(sp, dict) or sp.get("id") is None:
            continue
        f = sp.get("filament") if isinstance(sp.get("filament"), dict) else {}
        v = f.get("vendor") if isinstance(f.get("vendor"), dict) else {}
        col = f.get("color_hex")
        out.append({"id": sp["id"], "material": f.get("material"), "name": f.get("name"), "brand": v.get("name"),
                    "colour_hex": ("#" + col.lstrip("#").upper()[:6]) if isinstance(col, str) and col else None,
                    "remaining_g": _num(sp.get("remaining_weight")), "remaining_mm": _num(sp.get("remaining_length")),
                    # what the spool started with: the spool's own override first, else the filament type's full weight
                    "nominal_weight_g": _num(sp.get("initial_weight")) or _num(f.get("weight")),
                    "spool_weight_g": _num(sp.get("spool_weight")) or _num(f.get("spool_weight")),
                    # 0 is not a density or a diameter, it is Spoolman not having one: `or None` so the reel falls
                    # back on its own table instead of being refused for an impossible figure.
                    "density_g_cm3": _num(f.get("density")) or None, "diameter_mm": _num(f.get("diameter")) or None,
                    "archived": bool(sp.get("archived")),
                    # For "make a slicer preset from this spool" (slicer/spool_preset.py). `Filament.settings_extruder_temp`
                    # / `settings_bed_temp` are Spoolman's own "what to print it at" figures; 0 means not filled in.
                    # `Spool.price` is what THIS spool cost, `Filament.price` a full spool's list price: the spool's own
                    # figure first. Both are per spool, in whatever currency the customer uses Spoolman in.
                    "extruder_temp_c": _num(f.get("settings_extruder_temp")) or None,
                    "bed_temp_c": _num(f.get("settings_bed_temp")) or None,
                    "price": _num(sp.get("price")) or _num(f.get("price")) or None})
    return out


def map_speed_profile(doc: Any, filename: str, current_layer: int) -> list[dict[str, Any]]:
    """The speed-profile / complexity graph from Moonraker's config file `gcode_profile.json`
    ({filename, layers:[{layer, alpha | calibrated_alpha, optimal_speed_pct}]}), as the old app built it.
    Ignored (empty) if it is for another file. Missing alpha is 1.0; a missing optimal speed is
    clamp(100/sqrt(alpha), 80, 500) (100 if alpha <= 0)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("layers"), list):
        return []
    if filename and isinstance(doc.get("filename"), str) and doc["filename"] != filename:
        return []
    out = []
    for row in doc["layers"]:
        if not isinstance(row, dict) or isinstance(row.get("layer"), bool) or not isinstance(row.get("layer"), int):
            continue
        a = row.get("alpha", row.get("calibrated_alpha"))
        alpha = float(a) if isinstance(a, (int, float)) and not isinstance(a, bool) else 1.0
        opt = row.get("optimal_speed_pct")
        if not isinstance(opt, (int, float)) or isinstance(opt, bool):
            opt = max(80, min(500, int(100.0 / math.sqrt(alpha)))) if alpha > 0 else 100
        n = row["layer"]
        out.append({"layer": n, "alpha": alpha, "optimal_pct": int(opt),
                    "status": "past" if n < current_layer else "current" if n == current_layer else "future"})
    return out


def _axis_triple(v: Any) -> list[float | None]:
    """Klipper's `axis_minimum`/`axis_maximum` is [x, y, z, e]. Take the three real axes; a value that is not a
    finite number becomes None rather than 0, because 0 is a position and None is "not reported"."""
    out: list[float | None] = []
    for i in range(3):
        try:
            n = float(v[i])
        except (TypeError, ValueError, IndexError, KeyError):
            out.append(None)
            continue
        out.append(n if math.isfinite(n) else None)
    return out


def travel_from_axes(lo: Any, hi: Any) -> dict[str, Any]:
    """`toolhead.axis_minimum`/`axis_maximum` -> `{"min": [x,y,z], "max": [x,y,z]}`. Raises Unsupported when
    neither end names a single axis, which is what a printer that has not reported its toolhead looks like."""
    mn, mx = _axis_triple(lo), _axis_triple(hi)
    if all(v is None for v in mn + mx):
        raise Unsupported("travel limits", "This printer has not told the hub how far its head can travel.")
    return {"min": mn, "max": mx}


def named_commands(help_doc: Any, settings: dict[str, Any]) -> set[str]:
    """Klipper's `/printer/gcode/help` plus the `gcode_macro` sections of `configfile.settings` -> the set of
    NAMED commands this machine is KNOWN to answer to, uppercased.

    **THIS SET IS A FLOOR, NOT A CENSUS, and treating it as a census is a measured mistake.** Membership proves
    a command exists. ABSENCE PROVES NOTHING. Klipper only puts a command in `gcode/help` when whatever
    registered it passed a description, and two separate kinds of command skip that:

    * The core numbered codes. `G1`, `G90`, `G92`, `M104`, `M140` and `M83` are absent from the SV08 Max's list
      of 148 -- on the machine that had just printed the file those commands came from.
    * Named commands from a vendor's Python extras. The Snapmaker U1 lists 220 commands and `SET_PURIFIER_MODE` is not
      among them, nor are `DEFECT_DETECTION_START`, `DETECT_BED_PLATE` or six others -- while the U1 was mid-print on a
      file that calls all nine. `SET_PURIFIER_MODE` is real enough to be on the user's own mid-print command allowlist.

    An earlier version of `preflight.check_commands` read absence as "this will not run" and blocked the U1's
    own file from the U1. That is the exact failure the whole module is written to avoid, so the caller now
    requires a SECOND, independent signal before it refuses anything. Pure."""
    out: set[str] = set()
    if isinstance(help_doc, dict):
        out |= {str(k).upper() for k in help_doc}
    for key in settings or {}:
        if str(key).startswith("gcode_macro "):
            name = str(key).split(None, 1)[1].strip()
            if name:
                out.add(name.upper())
    return out


_PARAM_USE = re.compile(r"params\.([A-Za-z_][A-Za-z0-9_]*)")
_PARAM_GET = re.compile(r"""params\s*\.\s*get\s*\(\s*['"]([A-Za-z_][A-Za-z0-9_]*)""")
_PARAM_SUB = re.compile(r"""params\s*\[\s*['"]([A-Za-z_][A-Za-z0-9_]*)""")


def macro_params_from_body(body: str) -> dict[str, Any]:
    """A Klipper macro's `gcode:` body -> `{"reads": [...], "required": [...]}`.

    `reads` is every parameter name the body mentions, in any of Jinja's three spellings (`params.X`,
    `params.get('X')`, `params['X']`). `required` is the subset with NO fallback anywhere in the body.

    The test for a fallback is deliberately GENEROUS, and that direction is chosen on purpose: a parameter is
    treated as optional if the body mentions `default`, `.get(`, or `in params` anywhere near that name. Being
    generous here means this function UNDER-reports `required`, so the check built on it misses some real
    problems and invents none. A macro wrongly called "required" would refuse a file that prints perfectly,
    which is the failure that gets a safety check switched off. Pure."""
    names: set[str] = set()
    for rx in (_PARAM_USE, _PARAM_GET, _PARAM_SUB):
        names |= set(rx.findall(body or ""))
    required = []
    for n in sorted(names):
        # Any sign at all of a fallback for this name, in any spelling, and it is not required.
        guarded = (re.search(rf"params\.{re.escape(n)}\s*\|\s*\w*default", body or "")
                   or re.search(rf"params\s*\.\s*get\s*\(\s*['\"]{re.escape(n)}['\"]\s*,", body or "")
                   or re.search(rf"['\"]{re.escape(n)}['\"]\s+in\s+params", body or "")
                   or re.search(rf"params\.{re.escape(n)}\s+is\s+defined", body or ""))
        if not guarded:
            required.append(n)
    return {"reads": sorted(names), "required": required}


def motion_from(toolhead: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """Klipper `toolhead` + `configfile.settings` -> `{"reported": {...}, "configured": {...}}`.

    Pure, so the split can be tested against a real capture. The split exists because a sliced file re-asserts acceleration
    several times a second: `reported.max_accel` is whatever the file set most recently and is a sample of a sawtooth,
    while `configured.max_accel` is the machine's actual ceiling from its config. On an SV08 Max mid-print the
    first read 3000 (it was inside a bridge) and the second 20000.

    `Unsupported` is NOT raised here -- a caller that gets all-None has a printer that reports nothing, and it is
    the driver method that turns that into `Unsupported` so this stays a pure reshape.
    """
    def f(d: Any, key: str) -> float | None:
        v = (d or {}).get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        fv = float(v)
        return fv if math.isfinite(fv) else None

    printer = (settings or {}).get("printer") or {}
    return {"reported": {"max_velocity": f(toolhead, "max_velocity"),
                         "max_accel": f(toolhead, "max_accel"),
                         "square_corner_velocity": f(toolhead, "square_corner_velocity"),
                         "minimum_cruise_ratio": f(toolhead, "minimum_cruise_ratio")},
            "configured": {"max_velocity": f(printer, "max_velocity"),
                           "max_accel": f(printer, "max_accel")}}


def temp_limits_from_config(settings: dict[str, Any]) -> dict[str, Any]:
    """Klipper `configfile.settings` -> `{"bed_max_c", "nozzle_max_c"}`.

    The bed comes from `heater_bed.max_temp`. The nozzle is the LOWEST `max_temp` of the fitted extruders: on a
    toolchanger any tool may print, so the limit for the file is the weakest one, not the strongest. Raises
    Unsupported when the config describes neither heater."""
    bed = (settings.get("heater_bed") or {}).get("max_temp")
    bed = float(bed) if isinstance(bed, (int, float)) and not isinstance(bed, bool) and math.isfinite(bed) else None
    noz: list[float] = []
    for key in EXTRUDER_NAMES:
        v = (settings.get(key) or {}).get("max_temp")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            noz.append(float(v))
    if bed is None and not noz:
        raise Unsupported("temperature limits",
                          "This printer's configuration does not state how hot its heaters may get.")
    return {"bed_max_c": bed, "nozzle_max_c": min(noz) if noz else None}


def bed_from_axes(lo: Any, hi: Any) -> tuple[float, float] | None:
    """(width, depth) from Klipper's axis limits, or None unless both are real and give a positive area.
    A minimum below zero (a bed with its origin at the centre, or a probe margin) is clipped to 0 exactly as
    `map_objects` does."""
    try:
        w = float(hi[0]) - max(float(lo[0]), 0.0)
        d = float(hi[1]) - max(float(lo[1]), 0.0)
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return (round(w, 1), round(d, 1)) if w > 0 and d > 0 else None


def map_objects(status: dict[str, Any]) -> dict[str, Any]:
    th = status.get("toolhead") or {}
    lo, hi = th.get("axis_minimum") or [0, 0], th.get("axis_maximum") or [0, 0]
    eo = status.get("exclude_object") or {}
    # `label` ("Dragon 3") and `number` (3, or None for a one-off) ride beside `name`, which stays what
    # `EXCLUDE_OBJECT NAME=` needs (object_names.py).
    objs = annotate(({"name": o["name"], "center": o.get("center") or [], "polygon": o.get("polygon") or []}
                     for o in eo.get("objects") or [] if o.get("name")),
                    fallback=str((status.get("print_stats") or {}).get("filename") or ""))
    return {"bed": {"width": round(float(hi[0]) - max(float(lo[0]), 0.0), 1),
                    "height": round(float(hi[1]) - max(float(lo[1]), 0.0), 1)},
            "current_object": eo.get("current_object"),
            "excluded": list(eo.get("excluded_objects") or []),
            "objects": objs}


def summarise_exclusion(status: dict[str, Any]) -> dict[str, Any] | None:
    """Klipper's `exclude_object` -> counts and names, polygons dropped. None when there is nothing to report
    (no object list, e.g. a file sliced without labels), so the caller treats it as "no exclusion support"."""
    eo = status.get("exclude_object") or {}
    names = [o["name"] for o in eo.get("objects") or [] if isinstance(o, dict) and o.get("name")
             and not is_tower(o["name"])]       # a skipped tower is not a skipped part: the finish time stays as it was
    if not names:
        return None
    known = set(names)
    skipped = sorted({n for n in eo.get("excluded_objects") or [] if n in known})   # a stale name is not a skip
    return {"total": len(known), "skipped": len(skipped), "skipped_names": skipped,
            "current": eo.get("current_object") or None}


def console_reply(entries: list[dict[str, Any]], after: float) -> str:
    """Klipper's reply text to the line we just sent: gcode_store `response` entries newer than `after`."""
    msgs = [e.get("message", "") for e in entries if e.get("type") == "response" and float(e.get("time") or 0) > after]
    return "\n".join(m for m in msgs if m).strip()[:4000]


# --- WHY A PRINT PAUSED, captured at the moment it pauses ----------------------------------------------- The ledger
# could only record the printer's own words when they arrived in `print_stats.message`. A Klipper machine almost never
# puts a pause there: a filament runout, a pause typed at the screen and an M600 all leave `message` empty, so the
# SV08's pause had nothing to record and the history said "did not say why". What those pauses DO leave is in places
# that are only readable at the time: the console log (`gcode_store`, one line a second of temperatures pushing
# everything else out within minutes) and the filament sensor's state. So they are read on the tick that first sees the
# pause, and only then.
PAUSE_LOOKBACK_S = 90.0        # how far before noticing a pause a log line may be and still be about it
PAUSE_LOOKAHEAD_S = 15.0
PAUSE_STORE_COUNT = 400        # ~6 minutes of the log: temperatures arrive once a second
PAUSE_SETTLE_S = 15.0          # keep looking this long after noticing; a reply line can land a moment late
PAUSE_COMMANDS = {"PAUSE", "M25", "M600", "M601", "PAUSE_PRINT"}

# --- THE SOVOL CLOG CHECK MISCOUNTS SKIPPED OBJECTS (found; the user). `[delayed_gcode CHECK_NOZZLE_CLOG]` pauses the print when
# `print_stats.filament_used` rises by more than 50 between its start mark and now, twice, five seconds apart, and compares nothing else. `filament_used`
# is the G-CODE position's E, counted above the `exclude_object` move transform, so a skipped part's filament is "extruded" without leaving the nozzle.
# The SV08 paused with "Extruded only: 255" after four wyverns were skipped, and again about seven seconds after every RESUME.
#
# WHAT DOES NOT WORK, MEASURED LIVE THE SAME MORNING: `UPDATE_DELAYED_GCODE ID=CHECK_NOZZLE_CLOG DURATION=0`. Sent at 07:12:27 it was undone by 07:27:54
# (the first version of this fix, #156, relied on it), because Sovol's own code calls NOZZLE_CLOG_CHECK again every few seconds while printing and
# that re-arms the timer. WHAT DOES WORK: every tick of the check requires `printer["gcode_macro variables"].is_manual_feeding != True` to keep
# running or to set its retry flag, so with that variable True the check stops itself on every re-arm. Per the printer's config only the check and the
# manual-push button read it, and loading filament resets it to False. So the hub sets it True while a print has skipped objects and sets it False at
# the end of the print, so the next print has its check. Only on a printer whose OWN config has both the section and the variable (read from
# `configfile`, never assumed from the model). These two lines are the ONLY thing the hub ever sends for this:
CLOG_CHECK_SECTION = "delayed_gcode check_nozzle_clog"
CLOG_FLAG_SECTION = "gcode_macro variables"
CLOG_FLAG_VAR = "variable_is_manual_feeding"
CLOG_STOP = "SET_GCODE_VARIABLE MACRO=variables VARIABLE=is_manual_feeding VALUE=True"
CLOG_ALLOW = "SET_GCODE_VARIABLE MACRO=variables VARIABLE=is_manual_feeding VALUE=False"
CLOG_REAPPLY_GRACE_S = 20.0    # the hub does not re-send the stop more often than this
CLOG_ALLOW_RETRY_S = 600.0     # after a failed put-back: at most one more try every 10 minutes ...
CLOG_ALLOW_MAX_TRIES = 3       # ... and give up after this many failures in all (250+ refusals in a Klipper shutdown)
CLOG_FLAG_READ_EVERY_S = 5.0   # nor read the flag more often than this (status() is called several times a second)
_TEMP_REPORT = re.compile(r"^\s*(?:ok\s+)?(?:[BCT]\d*:\s*-?\d)")


def explain_pause(entries: list[dict[str, Any]], seen_at: float,
                  sensors: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
    """What the printer's own records say about a pause first noticed at `seen_at` (epoch).

    Returns {"source", "text"} for something that was actually found, or {"source": None, "text": None, "checked": [..]}
    saying what was looked at and not found. NOTHING IS INFERRED: no timing, no layer, no printer type. A line is only
    used if it carries the evidence itself (a runout notice, an error line, a pause command) and falls inside the
    window; a sensor is reported as a reading ("reads no filament"), never as a diagnosis.
    Order: the printer's runout/error words, then a pause command it was sent, then a sensor reading."""
    lo, hi = seen_at - PAUSE_LOOKBACK_S, seen_at + PAUSE_LOOKAHEAD_S
    window = [e for e in entries if isinstance(e, dict) and lo <= float(e.get("time") or 0) <= hi
              and not _TEMP_REPORT.match(str(e.get("message") or ""))]
    for e in reversed(window):
        if e.get("type") != "response":
            continue
        msg = str(e.get("message") or "").strip()
        body = msg.lstrip("/! ").strip()
        if "runout" in msg.lower() or msg.startswith("!!"):
            return {"source": "printer_log", "text": body[:200]}
    for e in reversed(window):
        if e.get("type") == "command":
            line = str(e.get("message") or "").strip()
            word = line.split(None, 1)[0].upper() if line else ""
            if word in PAUSE_COMMANDS:
                return {"source": "printer_command",
                        "text": f"The printer was sent \u201c{line[:60]}\u201d. It does not record whether that came "
                                f"from its screen, a web page or an app."}
    checked = [f"the printer's console log ({len(window)} lines around the pause): no runout notice, error or pause command"]
    if sensors is None:
        checked.append("the filament sensor: could not be read")
    elif not sensors:
        checked.append("filament sensor: this printer has none")
    else:
        for name, st in sensors.items():
            if st.get("enabled") and st.get("filament_detected") is False:
                return {"source": "sensor", "text": f"The filament sensor ({name.split(' ', 1)[-1]}) reads no filament."}
        checked.append("the filament sensor: filament present, or the sensor switched off")
    return {"source": None, "text": None, "checked": checked}


class _CountingReader(io.RawIOBase):
    """A file opened for upload that reports how many bytes aiohttp has read from it."""

    def __init__(self, path: Path, progress):
        self._fh = open(path, "rb")
        self._progress = progress
        self._total = path.stat().st_size
        self._sent = 0

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        n = self._fh.readinto(b)
        if n:
            self._sent += n
            if self._progress is not None:
                self._progress(self._sent, self._total)
        return n

    def close(self) -> None:
        self._fh.close()
        super().close()


def free_bytes_from_directory(result: dict[str, Any]) -> int | None:
    """Moonraker's `/server/files/directory` reply -> free bytes on the disk the gcodes folder lives on, or None
    when it does not say. Pure."""
    du = result.get("disk_usage") if isinstance(result, dict) else None
    free = du.get("free") if isinstance(du, dict) else None
    return int(free) if isinstance(free, (int, float)) and not isinstance(free, bool) and free >= 0 else None


def merge_status(base: dict[str, Any], delta: dict[str, Any]) -> None:
    """Merge a Moonraker `notify_status_update` delta into the cached object state, in place."""
    for obj, fields in delta.items():
        cur = base.setdefault(obj, {})
        if isinstance(fields, dict):
            for k, v in fields.items():
                if isinstance(v, dict) and isinstance(cur.get(k), dict):
                    cur[k].update(v)
                else:
                    cur[k] = v


class MoonrakerDriver(Driver):
    family = "moonraker"
    validated = True

    def __init__(self, identity, host, options=None):
        super().__init__(identity, host, options)
        hostport = host if ":" in host else f"{host}:{self.options.get('port', 7125)}"
        self.base = f"http://{hostport}"
        cam_port = self.options.get("camera_port")
        self.web_base = f"http://{hostport.split(':')[0]}" + (f":{int(cam_port)}" if cam_port else "")  # webcam: port 80
        self._session: aiohttp.ClientSession | None = None
        self._objects_list: set[str] = set()
        self._state: dict[str, Any] = {}
        self._state_at = 0.0
        self._starting = False                  # a start is being checked (reading a file takes a while)
        self._heard_at = 0.0       # last answer from the printer; never reset to force a re-read (heard_monotonic)
        self._klippy: str | None = None
        self._host = host_watch.HostWatch()     # failed bed scans and a freezing printer computer (SV08 Max)
        # Set in `connect`. Declared here so status can be built before or without a connect -- a missing
        # attribute would raise inside the status path, where an exception costs the whole printer card.
        self._firmware: str | None = None
        self._task: asyncio.Task | None = None
        self._closed = False
        self._ws_ok = False
        self._meta_cache: dict[str, dict[str, Any]] = {}
        self._excl_cache: tuple[str, float, dict[str, Any] | None] | None = None   # (file, fetched at, summary)
        # (file, fetched at, prior, bias) for the ETA baseline; see `_eta_baseline`
        self._prior_cache: tuple[str, float, Any, Any] | None = None
        # (file, [(print_duration_s, current_layer, byte_progress), ...]) -- the FIRST sighting of each layer
        # of the job now printing, oldest first, capped at LAYER_SAMPLE_LAYERS. It is what lets the ETA
        # measure a RECENT per-layer rate and the file share each layer costs; `eta_blend.layer_basis` uses
        # both, and nothing else reads this. Dropped when the filename changes OR when the print clock runs
        # backwards, because a sample from the previous job describes a different print -- and a RERUN of the
        # same file is the normal case here, so the filename alone does not separate the two.
        self._layer_samples: tuple[str, list[tuple[float, int, float | None]]] = ("", [])
        # (file, highest progress seen, print clock when last seen) for the job now printing. Keeps a
        # progress bar from retreating; dropped on the same two signals as `_layer_samples`, for the
        # same reason. See `_floor_progress`.
        self._progress_floor: tuple[str, float, float] = ("", 0.0, 0.0)
        self._profile: tuple[str, float, Any] | None = None   # (file, fetched at, gcode_profile.json)
        self._config_cache: tuple[float, dict[str, Any]] | None = None   # (monotonic time, configfile.settings)
        self._cams: list[dict[str, Any]] = []
        self._cam_urls: dict[str, dict[str, Any]] = {}
        self.cameras_settled = True                 # False: no camera found, but the printer gave no clear "there is none"
        self._cam_task: asyncio.Task | None = None  # looks again while that is so
        self._mon_lock = asyncio.Lock()
        self._mon_woken_at: float | None = None     # monotonic time of our last wake (None: never)
        self._mon_held = False                      # we currently hold the LAN monitor open
        self._mon_used_at = 0.0
        self._mon_reaper: asyncio.Task | None = None
        self._mon_hash: int | None = None           # fallback freshness when the headers carry no times
        self._mon_rpc_id = 100
        # The pause being explained: {"seen": epoch, "witnessed": bool, "cause": dict|None}. None when not paused.
        self._pause_ep: dict[str, Any] | None = None
        self._reason_ep: dict[str, Any] | None = None   # the settled `pause_reason` of the pause in progress
        self._pause_entries: list[dict[str, Any]] | None = None   # the console read `_note_pause` already paid for
        self._pause_sensors: dict[str, dict[str, Any]] | None = None
        self._has_clog: bool | None = None               # does the printer's config carry the Sovol clog check? (None = not read yet)
        self._clog_touched = False                       # the hub has relied on the clog-check flag in this print: put it back at the end
        self._clog_sent_at = -1e9                        # monotonic time of the last stop the hub sent
        self._clog_allow_at = -1e9                       # monotonic time of the last attempt to put the flag back
        self._clog_read_at = -1e9                        # monotonic time of the last read of the flag
        self._clog_allow_fails = 0                       # failed put-backs since the print that set the flag
        self._clog_note: dict[str, Any] | None = None    # the standing "switched off again" alert, until the print ends
        self._prev_state: str | None = None
        self._mon_streak = 0                        # wake attempts since a live picture last arrived
        self._mon_stuck = False                     # the last wake said success and the picture still did not move
        self._mon_problem: str | None = None
        self._mon_log: list[dict[str, Any]] = []
        self._caps: set[str] = {"status"}
        self.last_error: str | None = None

    # ---- lifecycle -----------------------------------------------------------------
    async def connect(self, creds: dict[str, Any] | None = None) -> None:
        headers = {}
        if creds and creds.get("api_key"):
            headers["X-Api-Key"] = creds["api_key"]
        self._session = aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=12))
        self._closed = False
        info = await self._get("/printer/info")
        self._klippy = info.get("state")
        # THE FIRMWARE, WHICH THIS CALL ALREADY CARRIED AND WE THREW AWAY. mid a Snapmaker support ticket. He
        # had to ask me to read it off the machine by hand. Moonraker's `software_version` is the printer's
        # own build string -- on the U1 that is `2.0.0.205_20260914173503`, which is exactly what a vendor
        # asks for first.
        self._firmware = str(info.get("software_version") or "") or None
        lst = await self._get("/printer/objects/list")
        self._objects_list = set(lst.get("objects", []))
        await self._discover_cameras()
        self._caps = self._compute_caps()
        await self.refresh()
        self._task = asyncio.create_task(self._run(), name=f"moonraker-{self.identity['id']}")
        if not self.cameras_settled:
            self._cam_task = asyncio.create_task(self._look_again_for_cameras(), name=f"cameras-{self.identity['id']}")

    async def close(self) -> None:
        self._closed = True
        if self._cam_task:
            self._cam_task.cancel()
        if self._mon_reaper:
            self._mon_reaper.cancel()
        if self._mon_held:
            await self._monitor_release()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        if self._session:
            await self._session.close()
            self._session = None

    # ---- HTTP helpers (GET only here; writes live in _post_*) ----------------------
    async def _get(self, path: str, **params) -> dict[str, Any]:
        assert self._session is not None, "connect() first"
        try:
            async with self._session.get(self.base + path, params=params or None) as r:
                if r.status == 404:        # a file or metadata the printer does not have: its answer, not a fault
                    raise NotOnPrinter(f"HTTP 404 from {path}")
                if r.status != 200:
                    raise DriverError(f"HTTP {r.status} from {path}")
                return (await r.json()).get("result", {})
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e

    def _wanted(self) -> list[str]:
        """Objects to subscribe to: the fixed set plus the printer's fans, the MCU / host temperature sensors and
        motion_report (live velocity). exclude_object stays out (74 KB of polygons); it is read on demand."""
        names = [o for o in WANTED_OBJECTS if o in self._objects_list]
        for o in sorted(self._objects_list):
            if o in names:
                continue
            low = o.lower()
            if o.startswith(FAN_PREFIXES) or (o.startswith("temperature_sensor ") and ("mcu" in low or "host" in low)):
                names.append(o)
        if "motion_report" in self._objects_list:
            names.append("motion_report")
        if self._watches_host():
            names += [o for o in (host_watch.SENSOR_MCU, host_watch.GUARD) if o in self._objects_list]
        return names

    def _watches_host(self) -> bool:
        """Only a printer with an eddy-current bed sensor has the fault `host_watch` looks for."""
        return any(o.startswith(host_watch.EDDY_PREFIX) for o in self._objects_list)

    async def start_refusal(self) -> tuple[str, str] | None:
        """(why, what to do) when a print must not start because a bed scan failed and Klipper has not been restarted
        since, else None. The printer's own guard, asked NOW, is the one thing that lifts it without a restart. A guard
        that cannot be read is not proof. Read-only."""
        if self._watches_host():
            self._host.observe(self._state, time.monotonic())
        if not self._host.scan_failed:
            return None
        try:
            got = await self._get("/printer/objects/query", **{host_watch.GUARD: ""})
            if host_watch.sensor_stopped((got.get("status") or {}).get(host_watch.GUARD)):
                return None
        except DriverError:
            pass
        return host_watch.START_REASON, host_watch.START_FIX

    async def bed_mesh(self) -> dict[str, Any]:
        """Klipper's `bed_mesh` object, reshaped into the contract in `base.py`.

        Asked for directly rather than taken from the cached status: a mesh is a few hundred floats and
        is not worth carrying in every status poll, and it changes only when the bed is re-probed.

        A printer that HAS a probe but has not run a mesh yet answers with empty matrices, and that is
        reported as unsupported rather than as a flat bed -- "I have not measured" and "it is flat" are
        opposite claims and the second one would send someone hunting for a first-layer fault that is
        really an unmeasured plate.
        """
        assert self._session is not None
        try:
            async with self._session.get(f"{self.base}/printer/objects/query?bed_mesh") as r:
                data = await r.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}") from e
        m = (data.get("result", {}).get("status", {}) or {}).get("bed_mesh") or {}
        mesh = m.get("mesh_matrix") or []
        if not mesh or not mesh[0]:
            raise Unsupported("bed mesh", "This printer has not measured its bed yet.")
        return {"profile": m.get("profile_name"),
                "mesh": mesh,
                "probed": m.get("probed_matrix") or [],
                "min": m.get("mesh_min") or [0, 0],
                "max": m.get("mesh_max") or [0, 0]}

    async def nozzle(self) -> dict[str, Any]:
        """The nozzle diameter Klipper is CONFIGURED with (`extruder*.nozzle_diameter`, from `configfile`).

        That is what the printer's own config says, not a measurement. The nozzle TYPE (brass, hardened...) is not
        a Klipper setting and no printer we know of reports it, so it is always None here. When the fitted
        extruders disagree (a toolchanger with mixed nozzles) there is no single answer for the print, so the
        diameter is None rather than one of them picked.
        """
        return nozzle_from_config(await self._config_settings())

    async def nozzles(self) -> list[float]:
        """The configured nozzle diameter of every extruder, in order (see `nozzles_from_config`)."""
        return nozzles_from_config(await self._config_settings())

    # ---- the printer's own configuration (read-only; GET only; redacted before it leaves this method) ------------------
    async def config_files(self) -> list[dict[str, Any]]:
        rows = await self._get("/server/files/list", root="config")
        return printer_source.map_config_files(rows if isinstance(rows, list) else [])

    async def read_config_file(self, path: str, include_secrets: bool = False) -> dict[str, Any]:
        try:
            path = printer_source.safe_path(path)
        except ValueError as e:
            raise BadArgs("bad file name", str(e)) from None
        ok, why = printer_source.readable_name(path)
        if not ok:
            raise BadArgs("not a config file", why)
        assert self._session is not None
        try:
            async with self._session.get(f"{self.base}/server/files/config/{quote(path)}") as r:
                if r.status == 404:
                    raise Unsupported("no such file", "The printer has no config file by that name.")
                if r.status != 200:
                    raise DriverError(f"HTTP {r.status} reading a config file")
                raw = await r.content.read(printer_source.MAX_FILE_BYTES + 1)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e
        try:
            got = printer_source.redact_file(raw, include_secrets)
        except ValueError as e:
            raise BadArgs("not readable", str(e)) from None
        except printer_source.RedactionError:
            raise DriverError("could not be checked for secrets",
                              "The password filter failed on that file, so PrinterPilot did not read it. Nothing was sent anywhere.") from None
        return {"path": path, **got}

    async def macros(self, include_secrets: bool = False) -> dict[str, Any]:
        """Every `gcode_macro` with its full body, from Klipper's `configfile.settings` (the same object `nozzle()` reads)."""
        assert self._session is not None
        try:
            async with self._session.get(f"{self.base}/printer/objects/query?configfile") as r:
                data = await r.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}") from e
        settings = ((data.get("result", {}).get("status", {}) or {}).get("configfile") or {}).get("settings") or {}
        try:
            out = printer_source.macros_from_settings(settings, include_secrets)
        except printer_source.RedactionError:
            raise DriverError("could not be checked for secrets",
                              "The password filter failed on the macros, so PrinterPilot did not read them. Nothing was sent anywhere.") from None
        if not out["macros"]:
            raise Unsupported("macros", "This printer has no macros.")
        return out

    async def bed_size(self) -> tuple[float, float] | None:
        """Klipper's own travel limits, from the cached status (`toolhead.axis_minimum/maximum`), the same
        arithmetic `map_objects` uses for the object-skip map. None when the printer has not reported them."""
        th = self._state.get("toolhead") or {}
        return bed_from_axes(th.get("axis_minimum"), th.get("axis_maximum"))

    async def travel_limits(self) -> dict[str, Any]:
        """Klipper's own `toolhead.axis_minimum`/`axis_maximum`, from the cached status. These are the limits the
        machine itself range-checks every move against, so a file inside them is a file it will accept."""
        th = self._state.get("toolhead") or {}
        return travel_from_axes(th.get("axis_minimum"), th.get("axis_maximum"))

    async def eta_bias(self) -> float | None:
        """The measured slicer bias for this printer, from the SAME cached history read the ETA already uses.

        Deliberately reuses `_eta_baseline` rather than computing a second one: that read is cached per file
        for `HISTORY_TTL_S`, so asking here adds no request to the printer, and a second implementation would
        be free to drift from the number the ETA is actually built on. Any failure is None, never a guess.
        """
        try:
            _prior, bias = await self._eta_baseline()
        except DriverError:
            return None
        factor = getattr(bias, "factor", None)
        return float(factor) if isinstance(factor, (int, float)) and not isinstance(factor, bool) else None

    async def motion_limits(self) -> dict[str, Any]:
        """What the head is allowed to do, as reported now and as configured. See `base.motion_limits` for why
        the two are kept apart. The reported half comes from the CACHED status, so this adds no printer traffic
        beyond the one `configfile` read that `_config_settings` already caches for the whole pre-flight run."""
        th = self._state.get("toolhead") or {}
        out = motion_from(th, await self._config_settings())
        if not any(v is not None for v in out["reported"].values()):
            raise Unsupported("motion limits", "This printer does not report its speed and acceleration "
                                               "settings to the hub.")
        return out

    async def fetch_job_range(self, start: int, length: int) -> str:
        """`length` bytes of the running file from byte `start`, as text, via one HTTP Range request.

        Decoded with `errors="replace"`: a sliced file is ASCII G-code but carries base64 thumbnail blocks in
        comments, and a range can begin mid-character. Replacing is safe because every caller is counting
        commands, and a mangled byte cannot invent a `SET_VELOCITY_LIMIT` -- it can only hide one, which makes
        the ownership verdict more conservative and never less.

        A server that IGNORES `Range` answers 200 with the whole file from byte zero. That is REFUSED rather
        than truncated: truncating would hand back the start of the file -- the start-up macro, which has
        already run -- while the caller labelled it as the part still to print. Mislabelling the start block as
        the remainder is the exact mistake this whole feature is built to avoid, so it fails loudly instead.
        """
        assert self._session is not None, "connect() first"
        fname = (self._state.get("print_stats") or {}).get("filename") or ""
        if not fname:
            raise Unsupported("job file range", "This printer is not printing a file the hub can read.")
        if start < 0 or length <= 0:
            raise BadArgs("bad range", "Ask for a positive number of bytes from a non-negative offset.")
        from urllib.parse import quote
        headers = {"Range": f"bytes={start}-{start + length - 1}"}
        try:
            async with self._session.get(f"{self.base}/server/files/gcodes/{quote(fname)}", headers=headers,
                                         timeout=aiohttp.ClientTimeout(total=120)) as r:
                if r.status not in (200, 206):
                    raise DriverError(f"file range HTTP {r.status}")
                if start > 0 and r.status != 206:
                    raise DriverError("the printer ignored the byte range and offered the whole file; "
                                      "refusing, because its start block is not the part still to print")
                # Loop until `length` bytes or EOF. A single `read(length)` returns only what is already
                # BUFFERED -- typically tens of KB -- and an earlier version did exactly that, so every
                # "the file never sets this again" verdict rested on a fraction of the sample it claimed.
                buf = bytearray()
                while len(buf) < length:
                    chunk = await r.content.read(min(1 << 16, length - len(buf)))
                    if not chunk:
                        break
                    buf.extend(chunk)
                raw = bytes(buf)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot read the job file: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e
        return raw.decode("utf-8", "replace")

    async def motion_settings(self) -> dict[str, Any]:
        """`configfile.settings`, for `klipper_estimate.config_from_settings`. One cached read."""
        return await self._config_settings()

    async def stream_job_file(self, chunk: int = 1 << 20):
        """The running file from byte zero as an async stream of byte chunks. READ-ONLY (one GET), never held whole: the
        files are 400 MB and more. Used once per print by `pause_forecast` to find the planned pauses and the slicer's
        clock. A server that answers anything but 200 raises; the caller reports and retries later."""
        assert self._session is not None, "connect() first"
        fname = (self._state.get("print_stats") or {}).get("filename") or ""
        if not fname:
            raise Unsupported("job file", "This printer is not printing a file the hub can read.")
        from urllib.parse import quote
        try:
            async with self._session.get(f"{self.base}/server/files/gcodes/{quote(fname)}",
                                         timeout=aiohttp.ClientTimeout(total=None, sock_read=60)) as r:
                if r.status != 200:
                    raise DriverError(f"job file HTTP {r.status}")
                async for part in r.content.iter_chunked(chunk):
                    yield part
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot read the job file: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e

    async def save_log(self, name: str, dest: Path, cap: int) -> dict[str, Any]:
        """Copy one of Klipper's logs from Moonraker's `logs` root to `dest`. READ-ONLY (one GET), so it also works for a
        printer on hold (`printer_hold`), which only forbids SENDING. Written to `<dest>.part` and renamed, so a copy
        cut short by the printer going away is never mistaken for a whole one. Past `cap` bytes it stops and says
        `truncated`. Raises (never half-succeeds silently) if the printer refuses or cannot be reached.

        Exists for `shutdown_incident`: after the SV08's death the only copy of klippy.log was one an investigator
        happened to make into /tmp, and none survived the one."""
        assert self._session is not None, "connect() first"
        if name not in ("klippy.log", "moonraker.log") and not _OLD_LOG_RE.fullmatch(name):
            raise BadArgs("that log is not one the hub copies", "Ask for klippy.log or moonraker.log.")
        total, truncated = 0, False
        part = dest.with_name(dest.name + ".part")
        try:
            async with self._session.get(f"{self.base}/server/files/logs/{quote(name)}",
                                         timeout=aiohttp.ClientTimeout(total=600, sock_read=30)) as r:
                if r.status != 200:
                    raise DriverError(f"{name} HTTP {r.status}")
                with open(part, "wb") as f:
                    async for chunk in r.content.iter_chunked(1 << 20):
                        if total + len(chunk) > cap:
                            f.write(chunk[: cap - total])
                            total, truncated = cap, True
                            break
                        f.write(chunk)
                        total += len(chunk)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            part.unlink(missing_ok=True)
            raise PrinterOffline(f"lost contact while copying {name}") from e
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        part.replace(dest)
        return {"bytes": total, "truncated": truncated}

    async def save_previous_log(self, dest: Path, cap: int) -> dict[str, Any]:
        """Copy the klippy.log that was rolled over most recently ("klippy.log.1", or "klippy.log.2026-01-01"). The SV08
        starts a new log about every three hours, so the current one alone often misses what led up to a stop. Read-only.
        `{"name": None}` when the printer keeps no older one."""
        rows = await self._get("/server/files/list", root="logs")
        old = [r for r in rows if isinstance(r, dict) and _OLD_LOG_RE.fullmatch(str(r.get("path") or r.get("filename") or ""))] \
            if isinstance(rows, list) else []
        if not old:
            return {"name": None}
        newest = max(old, key=lambda r: float(r.get("modified") or 0))
        name = str(newest.get("path") or newest.get("filename"))
        return {"name": name, **await self.save_log(name, dest, cap)}

    async def incident_snapshot(self) -> dict[str, Any]:
        """What the printer was and said when it stopped, for the incident folder. Read-only. Each part is independent:
        a Moonraker whose Klipper is shut down refuses the live object query, so the state the hub already held (it is
        subscribed over the websocket) is kept as well, and a part that cannot be read is recorded as the error."""
        out: dict[str, Any] = {"klippy": self._klippy, "cached_state": self._state, "cached_age_s":
                               round(time.monotonic() - self._state_at, 1) if self._state_at else None}
        for key, path, params in (("server_info", "/server/info", {}),
                                  ("printer_info", "/printer/info", {}),
                                  ("gcode_store", "/server/gcode_store", {"count": 200}),
                                  ("live_objects", "/printer/objects/query",
                                   {o: "" for o in ("print_stats", "webhooks", "virtual_sdcard", "toolhead", "heater_bed",
                                                    "extruder", "idle_timeout", "gcode_move")})):
            try:
                out[key] = await self._get(path, **params)
            except DriverError as e:
                out[key] = {"error": f"{type(e).__name__}: {e}"}
        return out

    async def fetch_job_tail(self, length: int) -> str:
        """The LAST `length` bytes of the running file, as text, by one HTTP Range request from an explicit offset.

        Exists for `gcode_settings`: Orca writes the full resolved slicer config as the last ~25 KB of the file it
        produces, and a sliced file is 40 to 450 MB, so the one safe way to read it is to ask for the end and
        nothing else. An explicit `bytes=<start>-` rather than a suffix range (`bytes=-N`) because the explicit form
        is the one `fetch_job_range` already uses against these printers; a suffix range has never been
        exercised here.

        The file's size comes from Klipper's own `virtual_sdcard.file_size`, already in the polled state, and only
        if that is absent from Moonraker's file metadata (one extra small GET). Neither: `DriverError`, never a
        guess, because a wrong offset reads the middle of the file and reports it as the config.

        A server that ignores `Range` answers 200 with the file from byte zero. That is REFUSED, for the same
        reason as in `fetch_job_range` and a second one: the body is hundreds of megabytes and this must not read
        it. A file smaller than `length` is the one case where a 200 is legitimate, and then the whole body is
        the tail. Read-only.
        """
        assert self._session is not None, "connect() first"
        fname = (self._state.get("print_stats") or {}).get("filename") or ""
        if not fname:
            raise DriverError("this printer is not printing a file the hub can read")
        if length <= 0:
            raise BadArgs("bad range", "Ask for a positive number of bytes.")
        size = (self._state.get("virtual_sdcard") or {}).get("file_size")
        if not (isinstance(size, int) and not isinstance(size, bool) and size > 0):
            meta = await self._get("/server/files/metadata", filename=self._checked_path(fname))
            size = meta.get("size")
        if not (isinstance(size, int) and not isinstance(size, bool) and size > 0):
            raise DriverError("the printer did not say how big the job file is")
        start = max(0, size - length)
        from urllib.parse import quote
        headers = {"Range": f"bytes={start}-"}
        try:
            async with self._session.get(f"{self.base}/server/files/gcodes/{quote(fname)}", headers=headers,
                                         timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status not in (200, 206):
                    raise DriverError(f"file tail HTTP {r.status}")
                if start > 0 and r.status != 206:
                    raise DriverError("the printer ignored the byte range and offered the whole file; "
                                      "refusing to read it")
                buf = bytearray()
                cap = length + 4096          # a file that grew since `size` was read is still bounded
                while len(buf) < cap:
                    chunk = await r.content.read(min(1 << 16, cap - len(buf)))
                    if not chunk:
                        break
                    buf.extend(chunk)
                if len(buf) >= cap and start == 0:
                    raise DriverError("the printer sent more than the size it reported for the job file")
                raw = bytes(buf)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot read the job file: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e
        return raw.decode("utf-8", "replace")

    async def temperature_limits(self) -> dict[str, Any]:
        """`heater_bed.max_temp` and the extruders' `max_temp`, from `configfile`. One read, no state change."""
        return temp_limits_from_config(await self._config_settings())

    async def _config_settings(self) -> dict[str, Any]:
        """`configfile.settings` -- the printer's whole resolved config. Read-only; one GET, then cached briefly.

        The cache is here because one pre-flight run asks three separate questions of this document (travel limits,
        temperature limits, the command list and a macro's body) and it is 109 KB on both of the user's machines.
        Fetching it once per question made four large reads per send and was seen to time out. `CONFIG_TTL_S` is
        short enough that an edit to the printer's config is picked up on the next send and long enough that one
        pre-flight run reads it once."""
        now = time.monotonic()
        if self._config_cache is not None and now - self._config_cache[0] < CONFIG_TTL_S:
            return self._config_cache[1]
        assert self._session is not None
        try:
            async with self._session.get(f"{self.base}/printer/objects/query?configfile=settings",
                                         timeout=aiohttp.ClientTimeout(total=20)) as r:
                data = await r.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}") from e
        settings = ((data.get("result", {}).get("status", {}) or {}).get("configfile") or {}).get("settings") or {}
        self._config_cache = (now, settings)
        return settings

    async def known_commands(self) -> set[str]:
        """Klipper's own list of what it answers to. Two read-only GETs, nothing sent."""
        assert self._session is not None
        try:
            # As patient as `_config_settings`, and for the same measured reason: a printer that is mid-print
            # answers slowly (both of the user's took 4-6s for `/printer/info` while the U1 was printing), and
            # queueing the next file is exactly when that happens. A timeout here is a silent skip of the headline
            # check, so it is worth waiting for.
            async with self._session.get(f"{self.base}/printer/gcode/help",
                                         timeout=aiohttp.ClientTimeout(total=20)) as r:
                help_doc = (await r.json()).get("result")
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}") from e
        found = named_commands(help_doc, await self._config_settings())
        if not found:
            raise Unsupported("command list", "This printer did not list any of the commands it accepts.")
        return found

    async def macro_parameters(self, name: str) -> dict[str, Any]:
        """Read the named macro's own body out of `configfile.settings` and see which parameters it uses."""
        settings = await self._config_settings()
        section = (settings or {}).get(f"gcode_macro {name.lower()}")
        if not isinstance(section, dict):
            raise Unsupported("macro parameters", f"This printer has no macro called {name}.")
        return macro_params_from_body(str(section.get("gcode") or ""))

    # ---- the printer page's extra panels (printer_panel.py). GETs only; nothing here is sent to Klipper. ---------------
    async def _get_or_none(self, path: str, **params) -> Any:
        """A GET whose absence is an ordinary answer: Moonraker answers 404 for a component that is not installed (no update
        manager, no power devices -- both of the printers tried, read). Offline still raises."""
        try:
            return await self._get(path, **params)
        except PrinterOffline:
            raise
        except DriverError:
            return None

    async def console_log(self, count: int = 200) -> list[dict[str, Any]]:
        # Ask for more than shown: the temperature reports dropped by `console_entries` are most of the store.
        store = (await self._get("/server/gcode_store", count=min(1000, max(50, count * 4)))).get("gcode_store") or []
        return printer_panel.console_entries(store, count)

    async def command_catalog(self) -> dict[str, Any]:
        assert self._session is not None
        try:
            async with self._session.get(f"{self.base}/printer/gcode/help",
                                         timeout=aiohttp.ClientTimeout(total=20)) as r:
                help_doc = (await r.json()).get("result") or {}
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}") from e
        macros = sorted(o.split(" ", 1)[1] for o in self._objects_list if o.startswith("gcode_macro "))
        if not help_doc and not macros:
            raise Unsupported("command list", "This printer did not list any of the commands it accepts.")
        return {"help": help_doc, "macros": macros, "objects": sorted(self._objects_list)}

    async def temperature_history(self, seconds: int = 600) -> dict[str, Any]:
        store = await self._get("/server/temperature_store", include_monitors="false")
        return printer_panel.temperature_history(store, seconds)

    async def system_panel(self) -> dict[str, Any]:
        mcu_names = [o for o in self._objects_list if o == "mcu" or o.startswith("mcu ")]
        q = "&".join(n.replace(" ", "%20") for n in mcu_names)
        info, sysinfo, proc, totals, updates, power, mcus, settings, pending = await asyncio.gather(
            self._get_or_none("/printer/info"), self._get_or_none("/machine/system_info"),
            self._get_or_none("/machine/proc_stats"), self._get_or_none("/server/history/totals"),
            self._get_or_none("/machine/update/status", refresh="false"),
            self._get_or_none("/machine/device_power/devices"),
            self._get_or_none(f"/printer/objects/query?{q}") if q else asyncio.sleep(0, None),
            self._config_settings(), self._get_or_none("/printer/objects/query", configfile="save_config_pending"),
            return_exceptions=True)
        if all(isinstance(x, PrinterOffline) for x in (info, sysinfo, proc)):
            raise info  # type: ignore[misc]

        def ok(x: Any) -> Any:
            return None if isinstance(x, BaseException) else x
        return {"klipper": printer_panel.klipper_part(ok(info)),
                "host": printer_panel.host_part(ok(proc), (ok(sysinfo) or {}).get("system_info")),
                "mcus": printer_panel.mcus_part((ok(mcus) or {}).get("status")),
                "totals": printer_panel.totals_part(ok(totals)),
                "input_shaper": printer_panel.shaper_part(ok(settings)),
                "updates": printer_panel.updates_part(ok(updates)),
                "power_devices": printer_panel.power_part(ok(power)),
                # Klipper holds changes (a saved Z offset, a new mesh) until SAVE_CONFIG, which restarts it. Mainsail shows a
                # "Save config" button exactly when this is true; so does the app, when the printer is idle.
                "save_config_pending": (((ok(pending) or {}).get("status") or {}).get("configfile") or {}).get(
                    "save_config_pending") if isinstance(ok(pending), dict) else None,
                "spoolman": "spoolman" in str(((ok(sysinfo) or {}).get("system_info") or {}).get("available_services") or "")}

    async def mesh_profiles(self) -> dict[str, Any]:
        if "bed_mesh" not in self._objects_list:
            raise Unsupported("bed mesh profiles", "This printer does not measure its bed.")
        got = await self._get("/printer/objects/query", bed_mesh="profiles,profile_name")
        return printer_panel.mesh_profiles((got.get("status") or {}).get("bed_mesh"))

    async def endstops(self) -> dict[str, str]:
        got = await self._get("/printer/query_endstops/status")
        return {str(k): str(v) for k, v in (got or {}).items()}

    async def refresh(self) -> None:
        names = self._wanted()
        q = "&".join(o.replace(" ", "%20") for o in names)
        assert self._session is not None
        try:
            async with self._session.get(f"{self.base}/printer/objects/query?{q}") as r:
                data = await r.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}") from e
        # Moonraker answers {"error": {...}} with NO "result" while Klipper is down or still starting (seen in the hub
        # log as KeyError: 'result'). That is "not ready", the same thing as offline for the poll loop: never a traceback.
        result = data.get("result") if isinstance(data, dict) else None
        status = result.get("status") if isinstance(result, dict) else None
        if not isinstance(status, dict):
            raise PrinterOffline("printer is not ready (Klipper is not answering)")
        self._state = status
        self._state_at = self._heard_at = time.monotonic()

    # ---- websocket subscribe, HTTP-poll fallback --------------------------------------
    async def _run(self) -> None:
        while not self._closed:
            try:
                await self._ws_session()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # fall back to polling, retry ws later
                self.last_error = f"ws: {type(e).__name__}"
            self._ws_ok = False
            end = time.monotonic() + 30
            while not self._closed and time.monotonic() < end:
                try:
                    await self.refresh()
                    self._emit()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.last_error = f"poll: {type(e).__name__}"
                await asyncio.sleep(2)

    async def _ws_session(self) -> None:
        assert self._session is not None
        url = self.base.replace("http://", "ws://") + "/websocket"
        async with self._session.ws_connect(url, heartbeat=20) as ws:
            names = {o: None for o in self._wanted()}
            await ws.send_json({"jsonrpc": "2.0", "method": "printer.objects.subscribe",
                                "params": {"objects": names}, "id": 1})
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                        break
                    continue
                data = json.loads(msg.data)
                if data.get("id") == 1 and "result" in data:
                    first = (data["result"] or {}).get("status") if isinstance(data["result"], dict) else None
                    if not isinstance(first, dict):
                        break      # no status in the subscribe reply: drop to the poll loop, which says "not ready"
                    self._state = first
                    self._ws_ok = True
                elif data.get("method") == "notify_status_update":
                    merge_status(self._state, data["params"][0])
                elif data.get("method") in ("notify_klippy_disconnected", "notify_klippy_shutdown"):
                    self._klippy = "shutdown"
                elif data.get("method") == "notify_klippy_ready":
                    self._klippy = "ready"
                    self._host.restarted()      # a new Klipper has forgotten the sensor
                elif data.get("method") == "notify_gcode_response" and self._watches_host():
                    for line in data.get("params") or []:
                        self._host.console(line)
                    continue
                else:
                    continue
                self._state_at = self._heard_at = time.monotonic()
                self._emit()

    # ---- capabilities ----------------------------------------------------------------
    def _compute_caps(self) -> set[str]:
        o = self._objects_list
        caps = {"status", "files", "pause", "resume", "speed", "temps", "start", "calibrate",
                "gcode_console", "jog", "extrude",
                # Klipper keeps its configuration in files it will serve, so there is always
                # something for `macros()`/`config_files()` to read. A printer with no macros
                # DEFINED still answers, with an empty list -- which is a different thing from a
                # printer that cannot be asked, and is why this is unconditional here and absent
                # on Bambu.
                "macros",
                # Deleting a file from the printer's own storage (Moonraker's file API). Always behind a card
                # (executor.ALWAYS_CARD_ACTIONS): it cannot be undone from here.
                "delete_files"}
        if self._cams:
            caps.add("camera")
        # READ FROM THE MACHINE, never from its brand. Both of the user's Klipper printers have a probe and
        # `[exclude_object]`; a Klipper machine without them has neither object, and offering the row would
        # be the dead end this capability exists to prevent.
        #
        # `skip_objects` uses the SAME condition `print_objects()` checks before it serves, so that
        # declaration cannot drift from what the driver will do.
        #
        # `bed_mesh` is NOT the same condition, and the difference is worth stating because it is the
        # one honest case where a declared row can still come back empty. `bed_mesh()` does not look
        # at the objects list: it queries the printer and refuses when the matrix is empty, which is
        # a printer that HAS a probe but has not run a mesh yet. That printer gets the row and the
        # screen tells it "this bed has not been measured yet" -- a true statement about a capability
        # the machine really has, with the next step in the customer's hands. It is not the A1's
        # fault, which was a row for something the printer can never do.
        if "bed_mesh" in o:
            caps.add("bed_mesh")
        if "exclude_object" in o:
            caps.add("skip_objects")
        # Z-offset nudge. `SET_GCODE_OFFSET` is a core Klipper command from `gcode_move`, the same object
        # that reports the offset back (`parse_extras` -> `z_offset`), so the condition is the object
        # that serves both halves rather than the brand.
        if "gcode_move" in o:
            caps.add("z_offset")
        if any(x.startswith("fan_generic ") for x in o):
            caps.add("fans")
        if "gcode_macro mainled_on" in o or "output_pin main_led" in o or "led cavity_led" in o:
            caps.add("light")
        # Stop is per printer: CANCEL_PRINT_CONFIRMED if defined (SV08 Max), else the printer's own
        # CANCEL_PRINT macro (Snapmaker U1), which the executor only ever sends behind a 428 card.
        # Stop availability does not decide the tier: pause/resume do.
        if self.stop_macro():
            caps.add("stop")
        if "print_task_config" in o:
            # Snapmaker U1. These were one line until then and are two now, because they are two different
            # questions and only one of them is close to an answer. A capability may never be declared unless the
            # driver can serve it (`test_capabilities_are_servable.py`), so each comes back only with its own
            # implementation.

            # Wave 3a: set a head's colour (the U1's own edit-filament command, idle only). Each head's own
            # `colour_settable` flag still decides the button.
            caps.add("set_slot_colour")

            # `start`: DECLARED (see below). This is the capability that gates the whole colour-mapping feature. The machinery to start
            # a mapped multi-colour print IS built and tested -- `_mapped_start`, `tool_map.start_with_parameters`, `colour_match`,
            # `ColourMapSheet` -- and `send()` checks capability FIRST, so none of it could run while it was withheld. The read half was
            # verified against the real printer. The WRITE half could not run then: both of the user's Klipper printers were busy, and
            # the firmware's task-parameters handler refuses while the state is printing or paused (error code 16, read in its source:
            # `print_task_config.cmd_SET_PRINT_TASK_PARAMETERS`).
            #
            # THE WRITE HALF HAS NOW EXECUTED AGAINST THE REAL FIRMWARE: on an idle U1, at 11:04:39 (the start time in the printer's own
            # job history, `/server/history/list`, job `owl_sign_x13_U1_3h41.gcode`). `tool_map.start_with_parameters` built the line,
            # `SDCARD_PRINT_FILE_WITH_PARAMETERS` sent it (that one command sets the mapping AND starts the print), and the LIVE
            # `print_task_config` then read `extruder_map_table[:4] == [3, 1, 0, 3]` and `extruders_used == [True, True, False, True]`.
            # Those live fields had been reset when the previous print finished (see below), so their matching what was sent is a real
            # check, not a tautology. The mapping pairs were taken from the previous run's `reprint_info`, read BEFORE the start while
            # the printer was idle. `reprint_info` is rewritten at the start of every run, so that pre-start read cannot be re-checked
            # now; it is on the word of whoever ran the start (the coordinator, not the author of this comment). The author re-read the
            # live values from the printer (GET only) during the print. The file was a THREE-filament owl-sign plate, not the two-colour
            # file this comment first asked for. Three plates of that file ran: 00:00:12-04:04:29 and 06:38:22-10:40:09 were not started
            # through this path, as an INFERENCE (the coordinator issued no start command before 11:04:39, so the user or the
            # touchscreen must have; nobody observed how) and are NOT evidence for it; this one (11:04:39) is the only mapped start
            # known to have used it. WHAT THAT PROVES, AND NOT MORE: one file, one printer, one mapping. The path works. It does not
            # show that every mapping does.
            #
            # `print_task_config` IS RESET WHEN A PRINT FINISHES (`reset_print_info` in the firmware sets
            # `extruder_map_table`, `extruders_used`, `flow_calibrate`, ... back to their defaults). The
            # only place a finished run's mapping survives is `print_task_config.reprint_info`, so
            # rebuilding a previous run's mapping means reading it THERE, never from the live fields.
            #
            # (THE POSITION, kept as the record; the paragraph above supersedes its claims about what had and had not run.) DECLARED
            # with the hardware proof still outstanding. He is right: withholding the capability shipped a feature nobody could reach,
            # on the one printer it was written for. He owns the printer, he is the tester, and the proof happens by him using it.
            #
            # What that traded away, stated plainly: the write path had never executed against this firmware. Fourteen tests and two
            # reviews once passed a U1 payload the firmware rejected, so a fake proves less here than anywhere else in this codebase.
            #
            # What still stands between a mapping and a ruined print, none of it relaxed:
            #   * the customer confirms the proposed mapping on screen; nothing auto-starts on a guess;
            #   * a partial map is REFUSED, because the firmware resets `extruder_map_table` to the
            #     identity before applying pairs, which is what printed 2h49m of black in October;
            #   * every argument is derived from the file, 19 of 19 byte-identical to the touchscreen's
            #     own captured start, with the five preference arguments deliberately omitted.
            #
            # The proof this paragraph used to ask for (start a mapped file on an idle U1, read `print_task_config` back) happened, as
            # described above. It was done by hand with the line this module builds, not by a customer going through the app's screen,
            # so the screen path itself is still watched rather than proven. See `docs/HUB-API-EXTENSIONS.md` §6.

            # `calibrate`: withheld for an unrelated and unchanged reason -- the U1's calibration
            # macros are vendor-specific and nobody has worked out which of them are safe to offer or
            # what they do mid-job. No part of the colour-mapping work touches calibration, so it must
            # not be swept back in just because it used to share a line with `start`.
            caps -= {"calibrate"}
        return caps

    def stop_macro(self) -> str | None:
        o = self._objects_list
        if "gcode_macro CANCEL_PRINT_CONFIRMED" in o:
            return "CANCEL_PRINT_CONFIRMED"
        if "gcode_macro CANCEL_PRINT" in o:
            return "CANCEL_PRINT"
        return None


    @property
    def capabilities(self) -> list[str]:
        return enforce_tier(self._caps)[1]

    async def capability_check(self) -> dict[str, Any]:
        checks = [{"name": "status", "ok": bool(self._state), "detail": f"klippy {self._klippy}"},
                  {"name": "camera", "ok": "camera" in self._caps and bool(self._cams),
                   "detail": f"{len(self._cams)} camera(s) configured"},
                  {"name": "files", "ok": "files" in self._caps, "detail": "Moonraker file API"},
                  {"name": "stop", "ok": "stop" in self._caps,
                   "detail": {"CANCEL_PRINT_CONFIRMED": "CANCEL_PRINT_CONFIRMED macro",
                              "CANCEL_PRINT": "own CANCEL_PRINT macro (always asks for confirmation)",
                              None: "no cancel macro found"}[self.stop_macro()]}]
        tier, caps = enforce_tier(self._caps)
        return {"tier": tier, "capabilities": caps, "checks": checks}

    # ---- status ------------------------------------------------------------------------
    async def _file_meta(self, filename: str) -> dict[str, Any]:
        """Moonraker's metadata for one file, cached. `{}` when it could not be read.

        A FAILED READ IS NEVER CACHED. The queue uploads a file and starts it in the same breath, and
        Moonraker scans a 13 MB G-code file asynchronously -- so the metadata call right after an
        upload can legitimately error. Caching that `{}` used to make the next attempt read the
        failure instead of retrying, which the tool-map gate turns into a PERMANENT refusal of a
        perfectly good single-colour file: unknown tool count fails closed, correctly, and then never
        becomes known. A transient outage must not be remembered as a verdict.
        """
        if filename in self._meta_cache:
            return self._meta_cache[filename]
        try:
            meta = await self._get("/server/files/metadata", filename=filename)
        except DriverError:
            return {}
        self._meta_cache = {filename: meta}  # keep only the current job's
        return meta

    async def _klippy_now(self) -> str | None:
        """Klipper's CURRENT `state_message`, straight from /printer/info, while it is shut down or in error. Also repairs
        `_klippy` if a websocket notice was missed (it was read once at connect and then only moved by notices). The cached
        `webhooks` object can lag, which showed the U1 as Idle with a ten-day-old reason. Never raises."""
        wh_state = (self._state.get("webhooks") or {}).get("state")
        if self._klippy not in ("shutdown", "error") and wh_state not in ("shutdown", "error"):
            return None
        try:
            info = await self._get("/printer/info")
        except Exception:                      # noqa: BLE001 - the cached text is still better than none
            return None
        now = info.get("state")
        if now:
            self._klippy = now
        return info.get("state_message") if now in ("shutdown", "error") else None

    def heard_monotonic(self) -> float | None:
        return self._heard_at or None

    async def status(self) -> dict[str, Any]:
        p = self._blank()
        if self._state_at == 0 or time.monotonic() - self._state_at > 10:
            try:
                await self.refresh()
            except DriverError:
                p["alerts"] = [{"id": "offline", "at": iso(datetime.now(timezone.utc)),
                                "level": "warn", "text": "The hub cannot reach this printer."}]
                p["cameras"] = self.cameras()
                return p
        fname = (self._state.get("print_stats") or {}).get("filename") or ""
        meta = await self._file_meta(fname) if fname else {}
        active = self._state.get("print_stats", {}).get("state") in ("printing", "paused")
        exclusion = await self._exclusion() if active else None
        prior, bias = await self._eta_baseline() if active else (None, None)
        kmsg = await self._klippy_now()
        parsed = parse_status(self._state, printer_id=self.identity["id"], meta=meta, exclusion=exclusion,
                              klippy_message=kmsg,
                              prior=prior, bias=bias, layer_samples=self._note_layer(fname) if active else None,
                              klippy_state=self._klippy if self._klippy in ("shutdown", "error") else None,
                              monotonic=self._floor_progress)
        p.update(parsed)
        if self._watches_host() and self._klippy in (None, "ready"):
            self._host.observe(self._state, time.monotonic())
            p["alerts"] = [*p["alerts"], *self._host.alerts(self._state, iso(datetime.now(timezone.utc)))]
        await self._note_pause(p)
        await self._note_pause_reason(p)
        await self._guard_clog_check(p)
        if "exclude_object" in self._objects_list and await self.has_clog_check():
            p["clog_check"] = True
        p["online"] = True
        p["cameras"] = self.cameras()
        if self._firmware:
            p["firmware"] = self._firmware
        if p["state"] in ("printing", "paused"):
            try:
                cur = next((g for g in await self.speed_graph() if g["status"] == "current"), None)
            except Exception:   # a chart must never break status
                cur = None
            if cur:
                p["alpha"] = cur["alpha"]
        return p

    # ---- cameras -----------------------------------------------------------------------
    async def _look_again_for_cameras(self) -> None:
        """ONE SLOW ANSWER MUST NOT COST A CAMERA . The SV08 Max lists no webcams, so its own camera is found only by
        asking the usual address, and that was asked once, at connect. One missed answer lost the camera until the hub's
        next restart, and its extra camera moved up into its place. So it is asked again until the printer answers clearly."""
        wait = CAMERA_LOOK_AGAIN_S
        while not self._closed and not self.cameras_settled:
            await asyncio.sleep(wait)
            wait = min(wait * 2, CAMERA_LOOK_AGAIN_MAX_S)
            try:
                await self._discover_cameras()
            except Exception as e:                   # noqa: BLE001 -- a failed look is followed by the next one
                log.info("camera look on %s failed: %s", self.identity["id"], type(e).__name__)
                continue
            if self._cams:
                log.info("camera found on %s after looking again", self.identity["id"])
                self._caps = self._compute_caps()
                self._emit()

    async def _discover_cameras(self) -> None:
        listed: list[dict[str, Any]] = []
        list_read = True
        webcam_default = {"snapshot": f"{self.web_base}/webcam/?action=snapshot",
                          "stream": f"{self.web_base}/webcam/?action=stream"}
        try:
            res = await self._get("/server/webcams/list")
            for w in res.get("webcams", []):
                if w.get("enabled", True):
                    # Some printers (Snapmaker U1) answer the listed path with their web UI (HTML), so the classic
                    # mjpg-streamer path is kept as a second candidate and the first JPEG wins. ONLY for the first
                    # camera: that path IS the first camera, so as a fallback for a second one it showed the first
                    # camera's picture under the second one's name whenever the second was down (Mac sweep: "Nozzle
                    # camera" live, showing the bed camera, while the nozzle camera was dead).
                    first = not listed
                    listed.append({"name": w.get("name") or "Camera",
                                   "snapshot": [self._abs(w.get("snapshot_url") or "/snapshot")]
                                   + ([webcam_default["snapshot"]] if first else []),
                                   "stream": [self._abs(w.get("stream_url") or "/stream")]
                                   + ([webcam_default["stream"]] if first else [])})
        except NotOnPrinter:
            pass                    # an older Moonraker with no webcam list: that is an answer
        except DriverError:
            list_read = False
        # A listed camera only counts if a candidate really serves a JPEG. HTTP 200 is not enough: the U1
        # answers /snapshot with its web page, and its own webcam test makes the same mistake.
        # A camera that is merely unreachable right now (no verdict either way) is kept as before, so one
        # that is briefly off at connect is not lost; one that definitely served a non-picture is not.
        verified: list[dict[str, Any]] = []
        undecided: list[dict[str, Any]] = []
        for c in listed:
            verdicts = [await self._classify_jpeg(u) for u in c["snapshot"]]
            if "jpeg" in verdicts:
                verified.append(c)
            elif "not_image" not in verdicts:
                undecided.append(c)
            else:
                log.info("camera %r dropped: its address serves something that is not a picture", c["name"])
        settled = True
        if not verified and not undecided:
            usual = await self._classify_jpeg(webcam_default["snapshot"])   # mjpg-streamer default (SV08)
            if usual == "jpeg":
                verified.append({"name": "Camera", "snapshot": [webcam_default["snapshot"]],
                                 "stream": [webcam_default["stream"]]})
            else:
                settled = list_read and usual in ("not_image", "missing")
        cams = verified + undecided
        if not verified and (await self._classify_jpeg(self.base + MONITOR_PATH) == "jpeg" or self._is_u1_like()):
            # The Snapmaker U1 route: a JPEG file refreshed only while we hold the monitor open.
            cams = [{"name": "Camera", "snapshot": [], "stream": [], "monitor": self.base + MONITOR_PATH,
                     "note": MONITOR_NOTE}]
        if not cams and not settled and self.cameras_settled:      # said once, not at every look
            log.warning("no camera answered on %s; looking again until it does", self.identity["id"])
        self.cameras_settled = bool(cams) or settled
        pid = self.identity["id"]
        self._cams, self._cam_urls = [], {}
        for i, c in enumerate(cams):
            cid = f"{pid}-cam" if i == 0 else f"{pid}-cam{i + 1}"
            self._cam_urls[cid] = c
            entry = self.camera_entry(cid, c["name"])
            if c.get("note"):
                entry["note"] = c["note"]
            self._cams.append(entry)

    def _is_u1_like(self) -> bool:
        return "print_task_config" in self._objects_list   # Snapmaker U1 only (see WANTED_OBJECTS)

    async def _classify_jpeg(self, url: str) -> str:
        """"jpeg" (body starts with the JPEG marker), "not_image" (answered 200 with something else, e.g. HTML),
        "missing" (404: there is nothing at this address), or "unknown" (no usable answer: unreachable or another error
        status, e.g. 502 while the printer's camera service starts)."""
        assert self._session is not None
        try:
            async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=5)) as r:
                if r.status != 200:
                    return "missing" if r.status == 404 else "unknown"
                head = await r.content.read(4)
                return "jpeg" if head.startswith(b"\xff\xd8") else "not_image"
        except Exception:
            return "unknown"

    def _abs(self, url: str) -> str:
        return url if url.startswith("http") else self.web_base + (url if url.startswith("/") else "/" + url)

    def cameras(self) -> list[dict[str, Any]]:
        return list(self._cams)

    async def camera_snapshot(self, camera_id: str) -> bytes:
        assert self._session is not None
        c = self._cam_urls.get(camera_id)
        if not c:
            raise Unsupported("no such camera")
        if c.get("monitor"):
            return (await self._monitor_frame(c["monitor"]))[0]
        # `problem` reaches the customer's screen verbatim, so it is written for a person.
        # It used to read "camera returned HTTP 502", which tells someone looking at their
        # phone nothing they can act on. The status code still goes to the log.
        problem = "The camera did not answer."
        for url in c["snapshot"]:
            try:
                async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as r:
                    if r.status != 200:
                        log.info("camera %s: %s answered HTTP %s", camera_id, url, r.status)
                        problem = ("The printer answered, but its camera did not send a picture."
                                   if r.status in (502, 503, 504)
                                   else "The printer refused to send a picture from this camera.")
                        continue
                    data = await r.read()
            except (aiohttp.ClientError, asyncio.TimeoutError):
                problem = "The printer could not be reached for a picture."
                continue
            if data.startswith(b"\xff\xd8"):
                c["snapshot"] = [url] + [u for u in c["snapshot"] if u != url]  # remember what works
                return data
            problem = "Something answered at the camera's address, but it was not a picture."
        raise DriverError(problem, "The printer's camera service is not responding. It may be switched off.")

    async def camera_stream(self, camera_id: str) -> AsyncIterator[bytes]:  # type: ignore[override]
        assert self._session is not None
        c = self._cam_urls.get(camera_id)
        if not c:
            raise Unsupported("no such camera")
        if c.get("monitor"):
            last_seen: bytes | None = None
            while True:
                data, fresh = await self._monitor_frame(c["monitor"])
                if fresh and data != last_seen:   # only a NEW picture is a frame; never repeat a stale one
                    last_seen = data
                    yield data
                await asyncio.sleep(1.0)
        last: Exception | None = None
        sent = False
        for url in c["stream"]:
            try:
                async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=None, sock_connect=5,
                                                                               sock_read=STREAM_READ_S)) as r:
                    ctype = r.headers.get("Content-Type", "")
                    if r.status != 200 or ("image" not in ctype and "multipart" not in ctype):
                        last = DriverError(f"camera stream HTTP {r.status}")
                        continue
                    async for frame in iter_mjpeg(r.content.iter_any()):
                        sent = True
                        yield frame
                    return
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                last = e
            if sent:          # it was streaming and then dropped: the caller reconnects, as before
                break
        until: float | None = None
        if sent:
            if not isinstance(last, asyncio.TimeoutError):
                raise DriverError("camera stream dropped", "The printer's camera service stopped sending.") from last
            # THE STREAM OPENED, SENT PICTURES, THEN WENT SILENT. An SV08's camera sent for about 8 s of every
            # connection and then nothing, while its snapshot kept answering in 0.3 s. Reconnecting only bought another
            # 8 s, so the live view froze over and over. Stills carry it for a while, then the stream is tried again.
            until = time.monotonic() + STILLS_AFTER_STALL_S
        # THE STREAM WOULD NOT OPEN, BUT THE STILLS STILL WORK. The SV08's mjpg-streamer was seen answering
        # nothing on its stream for over six seconds while its snapshot answered at once; the live view then showed a
        # camera icon and "camera stream unavailable" in the log. Pictures every second from the snapshot are a live
        # view a person can use, so that is what is sent, and it is only given up on when the snapshot fails too.
        log.info("camera %s: stream %s (%s); sending stills instead", camera_id,
                 "went silent" if sent else "would not open", type(last).__name__)
        last_seen: bytes | None = None
        while until is None or time.monotonic() < until:
            data = await self.camera_snapshot(camera_id)        # raises DriverError in words when it cannot
            if data != last_seen:
                last_seen = data
                yield data
            await asyncio.sleep(STILLS_EVERY_S)

    # ---- Snapmaker U1 camera monitor (camera calls only) ------------------------------------------
    async def _monitor_fetch(self, url: str) -> tuple[bytes | None, float | None, str | None]:
        """One look at the picture file: (picture, its age in seconds, what is wrong).

        The age is by the PRINTER's own clock (Date minus Last-Modified), so a skewed clock on this machine
        cannot make a frozen picture look fresh. It is None when the headers give none.

        THIS NEVER RAISES FOR A MISSING PICTURE. `monitor.jpg` does not exist at all until a monitor has been opened:
        the U1 answers 404. This used to raise on any non-200, BEFORE the wake was ever reached, so a printer whose
        file had gone (a reboot, a cleared cache) could never be woken: the recorder asked for a picture every 5 s,
        was told "camera picture unavailable" every 5 s, and the one call that would have fixed it was never sent. A
        U1 print was recorded with no pictures from its first minute. A missing file is exactly the state the wake
        exists for, so it comes back as (None, None, reason) and the caller wakes."""
        assert self._session is not None
        try:
            async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as r:
                if r.status != 200:
                    return None, None, ("the printer has no camera picture yet (HTTP 404)" if r.status == 404
                                        else f"the printer's camera answered HTTP {r.status}")
                data = await r.read()
                hdr_date, hdr_mod = r.headers.get("Date"), r.headers.get("Last-Modified")
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None, None, "the printer did not answer when asked for a picture"
        if not data.startswith(b"\xff\xd8"):
            return None, None, "the printer's camera file was not a picture"
        age: float | None = None
        try:
            from email.utils import parsedate_to_datetime
            if hdr_date and hdr_mod:
                age = max(0.0, (parsedate_to_datetime(hdr_date) - parsedate_to_datetime(hdr_mod)).total_seconds())
        except (TypeError, ValueError):
            age = None
        if age is None:   # no times to go by: a picture that changed since last time counts as fresh
            h = hash(data)
            age = 0.0 if h != self._mon_hash else MONITOR_WAKE_AGE_S
            self._mon_hash = h
        return data, age, None

    def _mon_record(self, action: str, outcome: str) -> None:
        self._mon_log.append({"at": time.time(), "action": action, "outcome": outcome})
        if len(self._mon_log) > MONITOR_LOG_KEEP:
            del self._mon_log[0]

    def camera_recovery(self, camera_id: str) -> dict[str, Any] | None:
        """What the hub has done to get this camera going again since it last had a live picture. The recorder
        uses it to decide whether the camera is genuinely beyond self-repair (and to say what was tried)."""
        c = self._cam_urls.get(camera_id)
        if not c or not c.get("monitor"):
            return None
        return {"attempts": self._mon_streak, "tried": list(self._mon_log[-MONITOR_LOG_SHOWN:]),
                "last_problem": self._mon_problem}

    async def _monitor_frame(self, url: str) -> tuple[bytes, bool]:
        """A picture, woken on demand. Only called because someone asked for one. Raises (camera unavailable)
        rather than ever returning a stale picture; the bool is True when the picture is genuinely fresh.

        RECOVERY LADDER. A missing or stale picture is answered by opening the monitor. If that was already done
        and the picture still did not move, the next attempt closes the monitor first and opens it again, because a
        firmware that believes a session is still running may treat a plain second start as a no-op. Every attempt
        is counted and described (`camera_recovery`), and the counter returns to zero the moment a live picture
        arrives, so it only ever grows while the camera is genuinely not coming back."""
        self._mon_used_at = time.monotonic()
        data, age, problem = await self._monitor_fetch(url)
        if data is not None and age is not None and age <= MONITOR_LIVE_AGE_S:
            self._mon_streak, self._mon_problem = 0, None
            return data, True
        self._mon_problem = problem or "the picture is not being refreshed"
        async with self._mon_lock:
            now = time.monotonic()
            woke = False
            # Wake if the cooldown is over and either we do not hold the monitor (never woken, or we released it),
            # or there is no picture at all, or the picture has gone stale (something ended our session).
            cooled = self._mon_woken_at is None or now - self._mon_woken_at >= MONITOR_WAKE_COOLDOWN_S
            if cooled and (not self._mon_held or age is None or age >= MONITOR_WAKE_AGE_S):
                # Held, yet not moving after a wake that said success: open it afresh rather than ask again.
                restart = self._mon_held and self._mon_stuck
                woke = await self._monitor_wake(restart)
                if not woke:
                    raise DriverError("camera would not wake", "The printer's camera did not start. Try again shortly.")
            elif self._mon_woken_at is not None and now - self._mon_woken_at < MONITOR_SETTLE_S + 1:
                woke = True   # a wake just happened: give it the settle time below
            if woke:
                waited = 0.0
                step = max(0.01, MONITOR_SETTLE_S / 6)
                while True:
                    await asyncio.sleep(step)
                    waited += step
                    data, age, problem = await self._monitor_fetch(url)
                    if data is not None and age is not None and age <= MONITOR_LIVE_AGE_S:
                        self._mon_streak, self._mon_problem, self._mon_stuck = 0, None, False
                        self._mon_record("picture", "a live picture arrived")
                        return data, True
                    if waited >= MONITOR_SETTLE_S:
                        break
                self._mon_stuck = True
                self._mon_problem = problem or "the camera was started but the picture is not refreshing"
                self._mon_record("settle", f"started, but no new picture within {MONITOR_SETTLE_S:g} s")
        raise DriverError("camera is not live", "The printer's camera is not sending live pictures right now.")

    async def _monitor_rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        assert self._session is not None
        self._mon_rpc_id += 1
        rid = self._mon_rpc_id
        url = self.base.replace("http://", "ws://") + "/websocket"
        try:
            async with self._session.ws_connect(url, timeout=8) as ws:
                await ws.send_json({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
                async def _await_reply() -> dict[str, Any] | None:
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            data = json.loads(msg.data)
                            if data.get("id") == rid:
                                return data.get("result") if "result" in data else None
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
                    return None
                return await asyncio.wait_for(_await_reply(), 8)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError):
            return None

    async def _monitor_wake(self, restart: bool = False) -> bool:
        self._mon_woken_at = time.monotonic()   # the cooldown counts failed attempts too
        self._mon_streak += 1
        if restart:
            await self._monitor_rpc("camera.stop_monitor", MONITOR_STOP_PARAMS)   # no reply is normal; ignored
            await asyncio.sleep(min(1.0, MONITOR_SETTLE_S / 6))
        action = "closed and reopened the camera" if restart else "asked the camera to start"
        res = await self._monitor_rpc("camera.start_monitor", MONITOR_START_PARAMS)
        ok = isinstance(res, dict) and res.get("state") == "success"
        if ok:
            self._mon_held = True
            if self._mon_reaper is None or self._mon_reaper.done():
                self._mon_reaper = asyncio.create_task(self._monitor_idle_reaper(), name="u1-camera-release")
        else:
            log.info("camera wake failed: %r", res)
            self._mon_held = False
            self._mon_problem = "the printer did not accept the camera start" if res is None \
                else f"the printer answered the camera start with {res!r}"
            self._mon_record(action, "the printer did not answer" if res is None else f"refused: {res!r}")
        return ok

    async def _monitor_release(self) -> None:
        self._mon_held = False
        res = await self._monitor_rpc("camera.stop_monitor", MONITOR_STOP_PARAMS)
        if res is None:
            log.warning("camera release failed for printer %s: stop_monitor got no reply; the camera may stay "
                        "awake until the printer's own timeout", self.identity.get("id"))

    async def _monitor_idle_reaper(self) -> None:
        """Hand the camera back when nobody has asked for a picture for a while."""
        while self._mon_held and not self._closed:
            await asyncio.sleep(MONITOR_REAPER_POLL_S)
            if time.monotonic() - self._mon_used_at > MONITOR_IDLE_RELEASE_S:
                # Forget this task BEFORE the release await: a wake landing during it must be able to start
                # a new reaper, or the camera it just woke would never be handed back.
                self._mon_reaper = None
                await self._monitor_release()
                return

    # ---- job file (read-only) -------------------------------------------------------------
    async def fetch_job_file(self, dest_dir: Path) -> Path | None:
        assert self._session is not None
        fname = (self._state.get("print_stats") or {}).get("filename") or ""
        if not fname:
            return None
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / Path(fname).name
        from urllib.parse import quote
        async with self._session.get(f"{self.base}/server/files/gcodes/{quote(fname)}",
                                     timeout=aiohttp.ClientTimeout(total=600)) as r:
            if r.status != 200:
                raise DriverError(f"file fetch HTTP {r.status}")
            with open(dest, "wb") as fh:
                async for chunk in r.content.iter_chunked(1 << 16):
                    fh.write(chunk)
        return dest

    async def fetch_file(self, path: str, dest: Path,
                         progress: Callable[[int, int], None] | None = None) -> Path:
        """GET one G-code from the printer's `gcodes` root into ``dest`` (written as ``dest.part``, renamed only when
        the whole body arrived and its length matches what the printer said). Read-only: nothing is sent to Klipper."""
        assert self._session is not None, "connect() first"
        path = self._checked_path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        done = 0
        try:
            async with self._session.get(f"{self.base}/server/files/gcodes/{quote(path)}",
                                         timeout=aiohttp.ClientTimeout(total=None, sock_read=120)) as r:
                if r.status == 404:
                    raise DriverError("The printer no longer has this file.", "There is no copy on the printer to keep.")
                if r.status != 200:
                    raise DriverError(f"file fetch HTTP {r.status}")
                total = int(r.headers.get("Content-Length") or 0)
                with open(part, "wb") as fh:
                    async for chunk in r.content.iter_chunked(1 << 20):
                        fh.write(chunk)
                        done += len(chunk)
                        if progress is not None:
                            progress(done, total)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            part.unlink(missing_ok=True)
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        if total and done != total:
            part.unlink(missing_ok=True)
            raise DriverError(f"the download stopped at {done} of {total} bytes")
        part.replace(dest)
        return dest

    # ---- THE PRINTER'S OWN TIMELAPSES (read-only) ------------------------------------------------------------
    async def timelapse_files(self) -> list[dict[str, Any]]:
        """The ``timelapse`` root of Moonraker (the moonraker-timelapse plugin's output): its .mp4 files, newest first.
        Measured on the SV08 Max: root present, 18 videos, the newest from March. The Snapmaker U1 has no such root
        and answers HTTP 400 ("invalid path: timelapse"), which is `Unsupported`, not a fault."""
        try:
            rows = await self._get("/server/files/list", root="timelapse")
        except NotOnPrinter:
            return []
        except PrinterOffline:
            raise
        except DriverError as e:
            if "HTTP 400" in str(e):
                raise Unsupported("timelapse", "This printer has no timelapse folder.") from e
            raise
        out = [{"name": r["path"], "size": int(r.get("size") or 0), "modified": float(r.get("modified") or 0)}
               for r in (rows if isinstance(rows, list) else []) if str(r.get("path", "")).lower().endswith(".mp4")]
        return sorted(out, key=lambda r: r["modified"], reverse=True)

    async def timelapse_fetch(self, name: str, dest: Path,
                              progress: Callable[[int, int], None] | None = None) -> Path:
        """GET one video from the ``timelapse`` root into ``dest`` (written as ``.part``, renamed when whole)."""
        assert self._session is not None, "connect() first"
        if "/" in name.strip("/") or ".." in name or not name.lower().endswith(".mp4"):
            raise BadArgs("That is not one of the printer's timelapse videos.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        done = 0
        try:
            async with self._session.get(f"{self.base}/server/files/timelapse/{quote(name)}",
                                         timeout=aiohttp.ClientTimeout(total=None, sock_read=120)) as r:
                if r.status == 404:
                    raise DriverError("The printer no longer has this timelapse.")
                if r.status != 200:
                    raise DriverError(f"timelapse fetch HTTP {r.status}")
                total = int(r.headers.get("Content-Length") or 0)
                with open(part, "wb") as fh:
                    async for chunk in r.content.iter_chunked(1 << 20):
                        fh.write(chunk)
                        done += len(chunk)
                        if progress is not None:
                            progress(done, total)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            part.unlink(missing_ok=True)
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        if total and done != total:
            part.unlink(missing_ok=True)
            raise DriverError(f"the download stopped at {done} of {total} bytes")
        part.replace(dest)
        return dest

    async def timelapse_howto(self) -> str | None:
        """Reads the plugin's own switch (``GET /machine/timelapse/settings``, a read) and says what it found. The
        SV08 Max: plugin installed, ``enabled: false``, so none of its recent prints made one."""
        try:
            cfg = await self._get("/machine/timelapse/settings")
        except NotOnPrinter:
            return None
        except DriverError:
            return None
        if isinstance(cfg, dict) and cfg.get("enabled") is True:
            return ("This printer's timelapse add-on is switched on, but this print took no pictures. Your slicer's start "
                    "G-code has to ask for a picture each layer (in Orca: Process, Others, Timelapse). PrinterPilot never "
                    "changes this for you.")
        if isinstance(cfg, dict) and cfg.get("enabled") is False:
            return ("This printer has the timelapse add-on installed but switched off. To turn it on, open the printer's "
                    "Mainsail or Fluidd page, go to Settings, then Timelapse, and switch Enabled on. Your slicer's "
                    "start G-code also has to take a picture each layer (in Orca: Process, Others, Timelapse). "
                    "PrinterPilot never changes this setting itself.")
        return None

    async def job_thumbnail(self) -> bytes | None:
        fname = (self._state.get("print_stats") or {}).get("filename") or ""
        meta = await self._file_meta(fname) if fname else {}
        thumbs = sorted(meta.get("thumbnails") or [], key=lambda t: t.get("width", 0), reverse=True)
        if not thumbs or not self._session:
            return None
        from urllib.parse import quote
        rel = thumbs[0]["relative_path"]
        folder = str(Path(fname).parent)
        path = rel if folder in ("", ".") else f"{folder}/{rel}"
        async with self._session.get(f"{self.base}/server/files/gcodes/{quote(path)}") as r:
            return await r.read() if r.status == 200 else None

    # ---- parity read endpoints (all GET) ---------------------------------------------------------
    @staticmethod
    def _checked_path(path: str) -> str:
        if not _FILE_RE.match(path or "") or ".." in path.split("/"):
            raise BadArgs("bad file name", "Pick a file from the printer's file list.")
        return path

    async def list_files(self) -> list[dict[str, Any]]:
        return map_files(await self._get("/server/files/list", root="gcodes") or [])

    async def file_metadata(self, path: str) -> dict[str, Any]:
        path = self._checked_path(path)
        meta = await self._get("/server/files/metadata", filename=path)
        return map_metadata(meta, self.identity["id"], path)

    async def file_picture(self, path: str) -> tuple[bytes | None, dict[str, Any]]:
        """(largest embedded thumbnail or None, {"size", "modified"} of the printer's copy). One metadata GET, and one
        GET of the thumbnail when there is one. The size and time identify THIS copy of the file, so a picture the hub
        draws from it (server ``_printer_drawing``) is keyed to it and is never shown for a different file of the same
        name."""
        path = self._checked_path(path)
        meta = await self._get("/server/files/metadata", filename=path)
        ident = {"size": meta.get("size"), "modified": meta.get("modified")}
        thumbs = sorted(meta.get("thumbnails") or [], key=lambda t: t.get("width", 0), reverse=True)
        if not thumbs or not self._session:
            return None, ident
        folder = str(Path(path).parent)
        rel = thumbs[0]["relative_path"]
        full = rel if folder in ("", ".") else f"{folder}/{rel}"
        async with self._session.get(f"{self.base}/server/files/gcodes/{quote(full)}") as r:
            return (await r.read() if r.status == 200 else None), ident

    async def file_thumbnail(self, path: str) -> bytes | None:
        return (await self.file_picture(path))[0]

    async def job_history(self, limit: int = 20) -> list[dict[str, Any]]:
        res = await self._get("/server/history/list", limit=int(limit) + 5, order="desc")
        return map_history(res.get("jobs") or [])[:limit]

    async def filament_history(self, limit: int = 30) -> list[dict[str, Any]]:
        res = await self._get("/server/history/list", limit=int(limit) + 5, order="desc")
        return map_filament_history(res.get("jobs") or [])[:limit]

    async def filament_estimate(self, path: str) -> dict[str, Any]:
        path = self._checked_path(path)
        return map_filament_estimate(await self._get("/server/files/metadata", filename=path))

    async def spoolman_spools(self) -> list[dict[str, Any]]:
        """Spoolman's spools through Moonraker's own proxy, or Unsupported when Spoolman is not set up (Moonraker
        answers 404 to `/server/spoolman/status`, as on a Snapmaker U1) or not reachable. A GET only."""
        assert self._session is not None, "connect() first"
        try:
            async with self._session.get(self.base + "/server/spoolman/status") as r:
                if r.status != 200:
                    raise Unsupported("Spoolman", "This printer does not use Spoolman.")
                st = ((await r.json(content_type=None)).get("result") or {})
            if not st.get("spoolman_connected"):
                raise Unsupported("Spoolman", "Spoolman is set up on this printer but is not connected right now.")
            async with self._session.post(self.base + "/server/spoolman/proxy",
                                          json={"request_method": "GET", "path": "/v1/spool"}) as r:
                if r.status != 200:
                    raise DriverError(f"HTTP {r.status} from /server/spoolman/proxy")
                return map_spoolman_spools(((await r.json(content_type=None)).get("result")))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e

    async def print_identity(self) -> dict[str, Any] | None:
        """The history job id Moonraker holds for the print running now. ONE GET of `/server/history/list`, no
        command of any kind. See `print_identity.moonraker_identity` for when the answer is None."""
        ps = self._state.get("print_stats") or {}
        fname = ps.get("filename") or ""
        if not fname or ps.get("state") not in ("printing", "paused"):
            return None
        res = await self._get("/server/history/list", limit=10, order="desc")
        return moonraker_identity(res.get("jobs") or [], fname)

    async def speed_graph(self) -> list[dict[str, Any]]:
        ps = self._state.get("print_stats") or {}
        fname = ps.get("filename") or ""
        if not fname or ps.get("state") not in ("printing", "paused") or not self._session:
            return []
        cached = self._profile
        if cached is None or cached[0] != fname or time.monotonic() - cached[1] > 30:
            doc = None
            try:
                async with self._session.get(f"{self.base}/server/files/config/gcode_profile.json") as r:
                    if r.status == 200:
                        doc = await r.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                doc = None
            cached = self._profile = (fname, time.monotonic(), doc)
        layer = int(((ps.get("info") or {}).get("current_layer")) or 0)
        return map_speed_profile(cached[2], fname, layer)

    def _floor_progress(self, fname: str, *, pdur_now: float, progress: float) -> float:
        """The highest progress seen in THIS print, so the bar never retreats.

        A progress bar that goes backwards reads as a fault the printer does not have, and both
        sources can twitch: `display_status.progress` is whatever the slicer's M73 wrote, and
        `virtual_sdcard.progress` jumps back when Klipper re-reads the file after a pause.

        THE RESET IS THE WHOLE RISK, so it uses exactly the two signals `_note_layer` already relies on and
        for the recorded reason: the filename changing, and the print clock running backwards.
        `print_duration` never retreats inside a job, only between them, and a RERUN OF THE SAME FILE is the
        normal case on these printers -- so the filename alone does not separate two jobs. Get this wrong in
        the other direction and a new print sits at the old one's percentage from its first layer, which is
        worse than the twitch being fixed. Found by review for the layer samples; the same trap, so the same
        discriminator.

        Pure bookkeeping on a poll that already happened: no request, no clock of its own.
        """
        file_seen, floor, pdur_seen = self._progress_floor
        if fname != file_seen or pdur_now < pdur_seen:
            self._progress_floor = (fname, progress, pdur_now)
            return progress
        out = max(floor, progress)
        self._progress_floor = (fname, out, max(pdur_now, pdur_seen))
        return out

    def _note_layer(self, fname: str) -> list[tuple[float, int, float | None]]:
        """Record the FIRST sighting of the layer now printing, and return the samples so far.

        Pure bookkeeping on a status poll that already happened: no request, no I/O, no clock of its own. The
        first sighting is the one that matters because it is a layer BOUNDARY -- a later sample of the same
        layer is part-way through it, and averaging those is what made a plate whose per-layer cost was
        plainly moving read as steady (`eta_blend._first_sightings`).

        Anything missing means NO SAMPLE, never a guessed one: `print_stats.info` is `{}` on some firmware,
        and a layer or a print clock we did not see is not a layer or a print clock we may invent. The ETA
        then falls back to the since-start view exactly as it did before this existed.
        """
        ps = self._state.get("print_stats") or {}
        if fname != self._layer_samples[0]:
            self._layer_samples = (fname, [])          # a new job: the old job's layers are a different print
        samples = self._layer_samples[1]
        layer = ((ps.get("info") or {}).get("current_layer"))
        pdur = ps.get("print_duration")
        if not isinstance(layer, int) or isinstance(layer, bool) or layer < 1 or not isinstance(
                pdur, (int, float)) or isinstance(pdur, bool) or pdur <= 0:
            return samples
        if samples and pdur < samples[-1][0]:
            # A RERUN OF THE SAME FILE, which is the normal case on these printers -- the repeated-runs prior exists
            # because the user prints the same plate again and again. The filename is therefore NOT enough to tell one
            # job from the next, and keying the reset on it alone left the new run carrying the old run's clock: every
            # layer then looked like a backwards counter and was rejected, so the samples stayed frozen at the previous
            # print and the "agrees" sentence could be computed off it. `print_duration` is the discriminator because
            # it never runs backwards INSIDE a job, only between them. Found by review.
            samples = []
            self._layer_samples = (fname, samples)
        if samples and samples[-1][1] >= layer:
            # The same layer still, or a counter that glitched backwards while the clock kept running -- which
            # is a bad reading inside one job, not a new job, so the samples stand.
            return samples
        sd = self._state.get("virtual_sdcard") or {}
        bp = sd.get("progress")
        bp = float(bp) if isinstance(bp, (int, float)) and not isinstance(bp, bool) and 0.0 <= bp <= 1.0 \
            else None
        samples.append((float(pdur), layer, bp))
        del samples[:-LAYER_SAMPLE_LAYERS]             # a bounded ring: this lives for the life of the driver
        return samples

    async def _eta_baseline(self) -> tuple[Any, Any]:
        """(prior, bias) for the current job from this printer's OWN history, or (None, None). Read-only.

        ONE GET of `/server/history/list`, cached per file for HISTORY_TTL_S. The history only changes when a
        print ENDS, so re-reading it on a status poll that runs every second would buy nothing; the TTL is long
        for that reason and short enough that a fresh run of a file shows up in the prior within the hour.

        Any failure is (None, None) -- never an error, never a guess. The estimate then falls back to exactly
        the pace-only behaviour that shipped before this existed, which is the honest degradation: a printer
        that cannot tell us its history has not told us anything we may invent.
        """
        fname = (self._state.get("print_stats") or {}).get("filename") or ""
        if not fname:
            return (None, None)
        cached = self._prior_cache
        if cached and cached[0] == fname and time.monotonic() - cached[1] < HISTORY_TTL_S:
            return (cached[2], cached[3])
        prior = bias = None
        try:
            res = await self._get("/server/history/list", limit=HISTORY_LIMIT, order="desc")
            rows = res.get("jobs") or []
            meta = await self._file_meta(fname)
            prior = eta_blend.prior_from_history(rows, fname, _num(meta.get("estimated_time")),
                                                 _num(meta.get("filament_total")))
            bias = eta_blend.slicer_bias(rows, fname)
        except (DriverError, KeyError, TypeError, ValueError) as e:
            log.debug("history for the ETA baseline failed: %s: %s", type(e).__name__, e)
            if cached and cached[0] == fname:
                prior, bias = cached[2], cached[3]      # keep what we had rather than losing the baseline
        self._prior_cache = (fname, time.monotonic(), prior, bias)
        return (prior, bias)

    async def _exclusion(self) -> dict[str, Any] | None:
        """`exclude_object` summary for the current job, or None. Read-only. Cached for EXCLUSION_TTL_S because the
        reply carries every object's polygon (74 KB on the SV08) and status is polled far more often than a customer
        skips objects. A printer without the object is never asked. Any failure is None, never an error: the
        estimate then simply stays the uncorrected one, as it was before this existed."""
        if "exclude_object" not in self._objects_list or self._session is None:
            return None
        fname = (self._state.get("print_stats") or {}).get("filename") or ""
        cached = self._excl_cache
        if cached and cached[0] == fname and time.monotonic() - cached[1] < EXCLUSION_TTL_S:
            return cached[2]
        try:
            async with self._session.get(f"{self.base}/printer/objects/query?exclude_object") as r:
                data = await r.json()
            summary = summarise_exclusion(data["result"]["status"])
        except Exception as e:   # noqa: BLE001 - see docstring
            log.debug("exclude_object query failed: %s", type(e).__name__)
            summary = cached[2] if cached and cached[0] == fname else None
        self._excl_cache = (fname, time.monotonic(), summary)
        return summary

    async def print_objects(self) -> dict[str, Any]:
        q = [o for o in ("exclude_object", "toolhead", "print_stats") if o in self._objects_list]
        if "exclude_object" not in q:
            raise Unsupported("objects", "This printer cannot skip individual objects.")
        assert self._session is not None
        try:
            async with self._session.get(f"{self.base}/printer/objects/query?" + "&".join(q)) as r:
                data = await r.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}") from e
        return map_objects(data["result"]["status"])

    # ---- sending a prepared file (docs/HUB-API-CONTRACT.md, Queue). Upload only; starting goes through the executor.
    async def free_space_bytes(self) -> int:
        # A printer that ANSWERS BADLY has not told us how much room it has, so that is the unknown case and
        # the job goes through.
        #
        # Being UNREACHABLE is different and is deliberately NOT converted: `PrinterOffline`
        # is raised through, because an upload to a printer that is not answering at all
        # cannot succeed either way, and calling that "unknown space" would hide the real
        # reason from the customer. So: `PrinterOffline` first, then the HTTP-error case.
        try:
            res = await self._get("/server/files/directory?path=gcodes&extended=false")
        except PrinterOffline:
            raise
        except DriverError as e:
            raise Unsupported(f"This printer answered with an error when asked how much room it has ({e}).",
                              "The file will be sent anyway, because this printer copes with a file that is "
                              "too big.") from e
        free = free_bytes_from_directory(res)
        if free is None:
            raise Unsupported("This printer did not say how much room it has.",
                              "The file will be sent anyway, because this printer copes with a file that is too big.")
        return free

    def _keep_upload_verdict(self, local: Path, name: str, item: dict[str, Any], size: int,
                             meta: dict[str, Any]) -> None:
        """The hub's own bytes are on the printer now: judge them here, so the start that follows reads nothing.
        ``meta`` is the printer's metadata for the file, so this judges exactly as a start does."""
        try:
            why = bed_floor.check_every_plate(local, name, must_set=False, stands_in=self._bed_figure(meta))
            bed_verdicts.put(self.identity["id"], name, size, item.get("modified"), why)
        except Exception as e:  # noqa: BLE001 - nothing kept: the start reads the file from the printer
            log.info("bed floor: no verdict kept for %s: %s", name, type(e).__name__)

    async def _upload_gcode(self, local: Path, remote_name: str, size: int, progress) -> str:
        assert self._session is not None
        remote_name = self._checked_path(remote_name)
        if "/" in remote_name:
            raise BadArgs("bad file name", "Use a plain file name.")
        existing = {r["name"] for r in await self.list_files()}
        name = unused_name(remote_name, existing)     # never overwrite something the customer already has there
        try:
            reader = _CountingReader(local, progress)
        except FileNotFoundError as e:
            # The hub's own copy was cleared (a print file archived or removed) between choosing it and sending it.
            raise DriverError("The file is no longer on the hub's disk.",
                              "It was moved or deleted. Pick the file again.") from e
        try:
            # quote_fields=False: otherwise aiohttp percent-encodes the file name ("Owl%20%282%29.gcode") and
            # Moonraker stores it that way. The name was already restricted to plain characters.
            form = aiohttp.FormData(quote_fields=False)
            form.add_field("root", "gcodes")
            form.add_field("file", io.BufferedReader(reader), filename=name, content_type="application/octet-stream")
            try:
                async with self._session.post(self.base + "/server/files/upload", data=form,
                                              timeout=aiohttp.ClientTimeout(total=None, sock_connect=10,
                                                                            sock_read=120)) as r:
                    text = await r.text()
                    if r.status not in (200, 201):
                        raise DriverError(f"The printer refused the file (HTTP {r.status}). {text[:200]}".strip(),
                                          "Check the printer is idle and has room, then try again.")
                    try:
                        item = json.loads(text).get("item") or {}
                    except (ValueError, AttributeError):
                        item = {}
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                raise PrinterOffline("Lost contact with the printer while sending the file.",
                                     "Check the printer is on and on the network. The file was not started.") from e
        finally:
            reader.close()
        stored = item.get("size")
        if isinstance(stored, (int, float)) and int(stored) != size:
            raise DriverError(f"The printer stored {int(stored)} bytes of a {size}-byte file.",
                              "The copy on the printer is incomplete, so it was not started. Try again.")
        meta = (await self._file_identity(name))[2]
        if meta:          # no metadata yet: keep nothing, the start reads the file
            await asyncio.to_thread(self._keep_upload_verdict, local, name, item, size, meta)
        return name

    # ---- WRITE PATH: only the executor calls this ---------------------------------------------
    def _require_capability(self, action: str) -> None:
        # `exclude_object` mapped to "status" until then -- a capability EVERY printer has, so the check
        # passed for every printer and decided nothing. It was not exploitable, because `script_for`
        # independently refuses when `[exclude_object]` is absent, but the two statements disagreed about the
        # same fact and only one of them was true. Now that the capability has a name, both read it.
        needed = {"flow": "speed", "gcode": "gcode_console", "temp": "temps", "fan": "fans",
                  "home": "jog", "exclude_object": "skip_objects", "delete_file": "delete_files",
                  "slot_colour": "set_slot_colour"}.get(action, action)
        if needed not in self.capabilities:
            raise Unsupported(action, f"This printer does not support '{action}' from the hub.")

    def _start_file(self, args: dict[str, Any]) -> str:
        f = str(args.get("file", ""))
        if not _FILE_RE.match(f) or ".." in f.split("/"):
            raise BadArgs("bad file name", "Pick a file from the printer's file list.")
        return f

    def _file_path(self, args: dict[str, Any]) -> str:
        """A path in the printer's `gcodes` root, as `list_files` names it. Never absolute, never `..`."""
        f = str(args.get("path", ""))
        if not _FILE_RE.match(f) or f.startswith("/") or ".." in f.split("/"):
            raise BadArgs("bad file name", "Pick a file from the printer's file list.")
        return f

    def script_for(self, action: str, args: dict[str, Any]) -> list[str]:
        """Every G-code line the action would send, in order (no capability check, pure). The executor
        classifies each line separately, so a multi-line action is only pre-approved if every line is."""
        if action == "delete_file":
            # Moonraker API call, not G-code (DELETE /server/files/gcodes/<path>). Named so the audit line and the
            # card say exactly which file.
            return [f"DELETE_FILE {self._file_path(args)}"]
        if action == "start":
            # Moonraker API call, not G-code. The mapping is named here so the AUDIT RECORD and the
            # approval card's forms distinguish a mapped start from a bare one -- the difference
            # between the two is the whole subject of this feature, and an audit line that hid it
            # would make the 2 h 49 m wrong-colour print indistinguishable from a correct one after
            # the fact. The real line sent is assembled in `_mapped_start`, which needs the file's
            # metadata and so cannot be built from this pure, synchronous method.
            m = args.get("mapping")
            suffix = ""
            if isinstance(m, list) and m and all(isinstance(h, int) and not isinstance(h, bool) for h in m):
                suffix = f" MAPPING={','.join(str(h) for h in m)}"
            return [f"HTTP_PRINT_START FILE={self._start_file(args)}{suffix}"]
        if action == "jog":
            axis = str(args.get("axis", "")).upper()
            if axis not in ("X", "Y", "Z"):
                raise BadArgs("axis must be X, Y or Z", "Pick X, Y or Z.")
            d = _float_in(args, "distance", -100.0 if axis != "Z" else -50.0, 100.0 if axis != "Z" else 50.0)
            if d == 0:
                raise BadArgs("distance must not be zero")
            # relative move, then back to absolute (Klipper's default); Klipper itself refuses an unhomed axis
            return ["G91", f"G1 {axis}{d:g} F{600 if axis == 'Z' else 6000}", "G90"]
        if action == "home":
            axes = str(args.get("axes", "")).upper()
            if axes not in HOME_AXES:
                raise BadArgs("axes must be XY, Z or ALL", "Pick XY, Z or ALL.")
            return [HOME_AXES[axes]]
        if action == "extrude":
            ln = _float_in(args, "length", -200.0, 200.0)
            sp = _float_in(args, "speed", 0.5, 25.0) if args.get("speed") is not None else 5.0
            if ln == 0:
                raise BadArgs("length must not be zero")
            ext = self._state.get((self._state.get("toolhead") or {}).get("extruder") or "extruder") or {}
            if ext.get("can_extrude") is False:
                raise BadArgs("The nozzle is too cold to move filament.", "Heat the nozzle first.")
            # G92 E0 first so the move is the same length whether the printer is in relative or absolute mode
            return ["G92 E0", f"G1 E{ln:g} F{sp * 60:g}"]
        if action == "slot_colour":
            # Only the colour is sent. The command keeps the reel's type, vendor and sub-type when they are not named, and
            # the old alpha is passed back so it is not forced to opaque. NEVER `FORCE`: an official reel is refused.
            head, ptc = args.get("slot"), self._state.get("print_task_config") or {}
            if not isinstance(head, int) or isinstance(head, bool) or head < 0:
                raise BadArgs("slot is required and must be a whole number", "Say which head.")
            colour = str(args.get("colour_hex", "")).strip().lstrip("#")
            if not re.fullmatch(r"[0-9A-Fa-f]{6}", colour):
                raise BadArgs("colour_hex must be six hex digits", "Pick a colour from the list.")
            ok, why = u1_colour_verdict(ptc, head, False)
            if not ok:
                raise BadArgs(why or U1_SCREEN_EDIT, U1_SCREEN_EDIT)
            alpha = str(ptc["filament_color_rgba"][head])[6:8].upper()
            return [f"SET_PRINT_FILAMENT_CONFIG CONFIG_EXTRUDER={head} FILAMENT_COLOR_RGBA={colour.upper()}{alpha}"]
        if action == "exclude_object":
            names = args.get("names")
            if not isinstance(names, list) or not names or len(names) > 200:
                raise BadArgs("names must be a list of object names", "Pick the objects to skip.")
            if "exclude_object" not in self._objects_list:
                raise Unsupported("exclude_object", "This printer cannot skip individual objects.")
            for n in names:
                if not isinstance(n, str) or not _OBJECT_NAME_RE.match(n):
                    raise BadArgs("an object name has characters the printer cannot take", "Pick the object from the list.")
            return [f"EXCLUDE_OBJECT NAME={n}" for n in names]
        return [self.build_gcode(action, args)]

    def colour_locked(self, args: dict[str, Any]) -> str | None:
        """Why a head's colour may not be set right now, or None. The U1's edit also resets that head's flow calibration, so
        while printing or paused it is refused even with a confirmed card (the executor answers 409)."""
        if (self._state.get("print_stats") or {}).get("state") in ("printing", "paused"):
            return "Change this colour after the print."
        return None

    def commands_for(self, action: str, args: dict[str, Any]) -> list[str]:
        self._require_capability(action)
        return self.script_for(action, args)

    # ---- THE TOOL-MAP GATE ---------------------------------------------------------------------
    def _head_count(self) -> int:
        """How many extruders this printer reports. One means there is no mapping to get wrong."""
        return sum(1 for k in EXTRUDER_NAMES
                   if k in self._objects_list) or 1

    def _multi_head(self) -> bool:
        # `print_task_config` is OR'd in deliberately. Counting `extruderN` is the property that
        # matters, but a printer that reports a tool map at all has one by definition, and a gate that
        # rests on a single object name is a gate one firmware rename away from being off.
        return self._head_count() > 1 or "print_task_config" in self._objects_list

    async def _check_tool_map(self, filename: str) -> None:
        """Raise `BadArgs` rather than start a multi-tool file whose head mapping nobody knows.

        A single-tool file, and any file on a one-head printer, passes through untouched and starts
        exactly as it always did. See `printerpilot_hub.tool_map`.

        THIS IS NOW THE FALLBACK, NOT THE FEATURE. A start that CARRIES a mapping never reaches here
        -- `send` assembles the real `SDCARD_PRINT_FILE_WITH_PARAMETERS` line for it. What is left is
        the start that carries no mapping at all, which must still never become the identity mapping
        that printed black for 2 h 49 m.
        """
        multi = self._multi_head()
        if not multi:
            return
        meta = await self._file_meta(filename)
        count = tool_map.file_tool_count(meta)
        if not tool_map.needs_a_map(multi_head_printer=multi, tool_count=count,
                                    tools_in_use=tool_map.file_tools_in_use(meta) or None):
            return
        ptc = self._state.get("print_task_config") or {}
        reason, fix = tool_map.refusal(filename, tool_count=count,
                                       wanted=tool_map.file_tool_colours(meta),
                                       loaded=tool_map.head_colours(ptc))
        raise BadArgs(reason, fix)

    # ---- THE BED FLOOR (bed_floor.py) -----------------------
    #: How much of the file's G-code is read for its bed temperature. Every start block measured sets the bed in its
    #: first few hundred lines; 4 MiB is one Range request and a small fraction of a big file.
    BED_HEAD_BYTES = 4 * 1024 * 1024

    async def _file_head(self, filename: str, start: int, length: int) -> bytes:
        """Up to `length` bytes of a file in the `gcodes` root from byte `start`, by one HTTP Range request. A server
        that ignores Range answers from byte zero, which is still the head of the file and so still what is wanted."""
        assert self._session is not None, "connect() first"
        headers = {"Range": f"bytes={max(0, start)}-{max(0, start) + length - 1}"}
        try:
            async with self._session.get(f"{self.base}/server/files/gcodes/{quote(filename)}", headers=headers,
                                         timeout=aiohttp.ClientTimeout(total=60)) as r:
                if r.status not in (200, 206):
                    raise DriverError(f"file head HTTP {r.status}")
                buf = bytearray()
                while len(buf) < length:
                    chunk = await r.content.read(min(1 << 16, length - len(buf)))
                    if not chunk:
                        break
                    buf.extend(chunk)
                return bytes(buf)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline(f"cannot read the file: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e

    async def bed_reading(self, filename: str) -> bed_floor.Reading:
        """What the file in the printer's storage heats the bed to. Read-only (one metadata GET, one Range GET).

        The G-code's own `M140`/`M190` lines win. When the head carries no non-zero bed setting, Moonraker's
        `first_layer_bed_temp` (parsed from the slicer's header) stands in. A head that cannot be read, with no figure
        in the metadata either, is refused (`BadArgs`, after two tries). One that reads fine and says nothing about the
        bed is unknown, which the floor does not refuse: that file still starts."""
        meta = await self._file_meta(filename)
        start = meta.get("gcode_start_byte")
        start = start if isinstance(start, int) and not isinstance(start, bool) and start > 0 else 0
        reading = bed_floor.Reading()
        unread: DriverError | None = None
        for attempt in (1, 2):
            try:
                reading = bed_floor.read_text(await self._file_head(filename, start, self.BED_HEAD_BYTES))
                unread = None
                break
            except DriverError as e:
                unread = e
                log.info("bed floor: could not read the head of %s (try %d): %s", filename, attempt, e)
        if any(v > 0 for v in reading.settings):
            return reading
        m = meta.get("first_layer_bed_temp")
        if isinstance(m, (int, float)) and not isinstance(m, bool):
            return bed_floor.Reading(settings=[float(m)])
        if unread is not None:      # neither the file nor its metadata says: never start unchecked
            name = filename.rsplit("/", 1)[-1]
            raise BadArgs(f"PrinterPilot could not read {name} on the printer to check its bed temperature, and it does not "
                          "start a file it has not checked. Nothing was started.",
                          "Check the printer is on and the file is still in its list, then try again.")
        return reading

    #: The longest a start waits for the whole file to be read and judged. Well under the 15 minutes the phone waits.
    BED_CHECK_LIMIT_S = 780.0
    HEAD_ONLY_NOTE = "Only the start of this file could be checked for the bed temperature."

    def resume_bed_target(self) -> float | None:
        """What the printer says its bed is set to, for the resume check. None when it does not say."""
        v = (self._state.get("heater_bed") or {}).get("target")
        return None if v is None else float(v)

    def _printing(self) -> bool:
        return (self._state.get("print_stats") or {}).get("state") in ("printing", "paused")

    async def _file_identity(self, filename: str) -> tuple[Any, Any, dict[str, Any]]:
        """``(size, modification time, metadata)`` of the file as it is now, never from the metadata cache."""
        try:
            meta = await self._get("/server/files/metadata", filename=filename)
        except DriverError:
            return None, None, {}
        return meta.get("size"), meta.get("modified"), meta

    @staticmethod
    def _bed_figure(meta: dict[str, Any]) -> float | None:
        """The printer's own figure for a file's first-layer bed, which stands in where the code heats to nothing."""
        figure = meta.get("first_layer_bed_temp")
        return None if isinstance(figure, bool) or not isinstance(figure, (int, float)) else figure

    async def _judge_whole(self, filename: str, meta: dict[str, Any]) -> tuple[tuple[str, str] | None, str | None]:
        """Read the WHOLE file off the printer and judge it: a bed switched off or lowered partway is past the head.
        -> (the bed floor's refusal or None, what is wrong with its prime tower or None).
        Given up if the printer starts printing meanwhile: a large file is never read from a printing printer."""
        assert self._session is not None, "connect() first"
        with tempfile.TemporaryDirectory(prefix="pp-bedcheck-") as tmp:
            copy, got = Path(tmp) / "file.gcode", 0
            async with self._session.get(f"{self.base}/server/files/gcodes/{quote(filename)}",
                                         timeout=aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=60)) as r:
                if r.status != 200:
                    raise DriverError(f"file HTTP {r.status}")
                with copy.open("wb") as fh:
                    async for chunk in r.content.iter_chunked(1 << 20):
                        if self._printing():
                            raise DriverError("the printer started printing while its file was being read")
                        fh.write(chunk)
                        got += len(chunk)
            if isinstance(meta.get("size"), int) and got != meta["size"]:
                raise DriverError("the copy read back is not the whole file")
            why = await asyncio.to_thread(bed_floor.check_every_plate, copy, filename.rsplit("/", 1)[-1],
                                          must_set=False, stands_in=self._bed_figure(meta))
            return why, await asyncio.to_thread(tower_shape.too_thin_in, copy)

    async def _check_bed_floor(self, filename: str) -> str | None:
        """Raise `BadArgs` rather than start a file that heats the bed to under 50 C. No override: the user's rule. The
        whole file is judged, once: the verdict is kept while the file keeps its size and date. When the whole file
        cannot be read in time, the head decides as it always did, and the note returned says only the start was read."""
        name = filename.rsplit("/", 1)[-1]
        self._meta_cache.pop(filename, None)
        size, modified, meta = await self._file_identity(filename)
        known, why = bed_verdicts.get(self.identity["id"], filename, size, modified)
        thin = bed_verdicts.tower(self.identity["id"], filename) if known else None
        note = None
        if not known:
            await self.refresh()
            whole = False
            if not self._printing():
                try:
                    why, thin = await asyncio.wait_for(self._judge_whole(filename, meta), self.BED_CHECK_LIMIT_S)
                    whole = True
                except Exception as e:  # noqa: BLE001 - the head decides, and it refuses what it cannot read
                    log.warning("bed floor: could not read the whole of %s: %s: %s", filename, type(e).__name__, e)
            if whole:
                if (await self._file_identity(filename))[:2] == (size, modified):
                    bed_verdicts.put(self.identity["id"], filename, size, modified, why, thin)
                else:
                    why = (f"{name} changed while PrinterPilot was checking it.", "Start it again.")
            else:
                why = bed_floor.refusal(await self.bed_reading(filename), name)
                note = self.HEAD_ONLY_NOTE
        if why is not None:
            log.warning("bed floor refused starting %s: %s", filename, why[0])
            raise BadArgs(why[0] + " Nothing was started.", why[1])
        if told := bed_verdicts.tell_once(self.identity["id"], filename, thin):
            log.warning("asked before starting %s: %s", filename, told[0])
            raise BadArgs(told[0] + " Nothing was started.", told[1])
        if note:
            log.warning("bed floor: starting %s with only its head checked", filename)
        return note

    async def _still_free(self) -> None:
        """Reading a file takes a while: what was true before it is asked again, just before the start is posted."""
        await self.refresh()
        if self._printing():
            raise DriverError("The printer became busy while the file was being checked.",
                              "It was not started. Try again when it is free and its bed is clear.")
        if paths.kill_switch_active():
            raise DriverError("The PrinterPilot kill switch is on, so nothing was started.",
                              "Switch it off, then start again.")

    async def _mapped_start(self, filename: str, mapping: Any,
                            args_tools: Any = None) -> dict[str, Any]:
        """Start `filename` with the customer's chosen `file tool -> head` mapping.

        THE LINE IS THE TOUCHSCREEN'S, ARGUMENT FOR ARGUMENT. Its spellings, order and value formats
        are the captured real start in `tests/fixtures/u1_tool_map_measured.json`; its values are
        Moonraker's own metadata for this file. Nothing is invented and nothing is defaulted -- see
        `tool_map.start_with_parameters`.

        A MULTI-TOOL MAPPING NEEDS THE FILE'S TOOL COUNT TO BE VALIDATED AGAINST, so a file whose
        metadata will not read is refused rather than mapped on trust: `validate_mapping` can only
        prove the map covers every tool when it knows how many there are, and an under-long map is
        silently identity-filled by the firmware.
        """
        meta = await self._file_meta(filename)
        count = tool_map.file_tool_count(meta)
        if count is None:
            raise BadArgs(
                "The printer could not say how many colours this file needs, so a head mapping "
                "cannot be checked against it. Nothing was sent.",
                "Give the printer a moment to finish reading the file, then try again.")
        # `mapping[i]` is the head for the i-th row `file_tools` offered, NOT for tool i. The
        # measured twelve-tool paddle file uses tools 1, 4 and 8, so position and tool index are
        # different numbers and conflating them maps every colour to the wrong head.
        tools = tool_map.file_tools_in_use(meta)
        try:
            # THE POSITIONAL CONTRACT IS CORROBORATED, NOT ASSUMED. The app answers questions about
            # the rows this driver offered a moment earlier, and it names those rows back in `tools`.
            # If the file has been REPLACED under the same name in between -- the queue uploads
            # files, so this is an ordinary-use race, not a contrived one -- the recomputed row list
            # can differ, and silently pairing the old answers with the new rows is exactly the
            # wrong-colour print this whole change exists to prevent. Checking costs nothing and
            # turns a silent mis-map into a sentence the customer can act on.
            tool_map.check_tools_match(args_tools, tools)
            pairs = tool_map.validate_mapping(mapping, tools=tools,
                                              head_count=self._head_count())
            line = tool_map.start_with_parameters(filename, pairs, meta)
        except tool_map.MappingProblem as e:
            raise BadArgs(e.reason, e.fix) from e
        return await self._post("/printer/gcode/script", {"script": line})

    async def file_tools(self, filename: str) -> dict[str, Any]:
        """BEFORE STARTING: what colours `filename` needs, what each head holds, and a suggestion.

        This is the pre-start read the mapping screen runs on. `job.tools` only exists once a job is
        LOADED, which is too late -- by then the customer has already committed. Everything here is a
        GET: it reads the file's metadata and the printer's live state and sends the printer nothing.

        `needs_mapping` is the single flag the app branches on. It is false for a one-head printer and
        for a single-tool file, which is what keeps both completely untouched -- no screen, no extra
        tap.
        """
        meta = await self._file_meta(filename)
        ptc = self._state.get("print_task_config") or {}
        count = tool_map.file_tool_count(meta)
        multi = self._multi_head()
        out: dict[str, Any] = {
            "file": filename,
            "tool_count": count,
            "head_count": self._head_count(),
            "needs_mapping": tool_map.needs_a_map(
                multi_head_printer=multi, tool_count=count,
                tools_in_use=tool_map.file_tools_in_use(meta) or None),
            "heads": _heads_for_mapping(ptc, self._head_count()),
            "tools": _mapping_tools(meta, ptc, count),
        }
        return out

    async def _check_sd_start(self, lines: list[str]) -> bool:
        """``M23`` picks a file and ``M24`` starts it: the other way to start a print from the console, held to the same
        file checks as a normal start. An ``M24`` on its own starts whatever was picked before, so that is what is read;
        on a paused print it is a resume, which the executor has already judged. True when a file was checked."""
        checked = False
        for line in lines:
            m = re.match(r"\s*(?:N\d+\s+)?(M2[34])\b\s*([^;]*)", line, re.I)
            if not m:
                continue
            if m.group(1).upper() == "M23":
                await self._check_startable(m.group(2).strip().lstrip("/"))     # Klipper drops a leading slash
                checked = True
            else:
                await self.refresh()
                stats = self._state.get("print_stats") or {}
                if stats.get("state") == "paused":
                    continue
                if not stats.get("filename"):
                    raise BadArgs("PrinterPilot cannot tell which file M24 would start, so it did not send it.",
                                  "Start the file from the file list.")
                await self._check_startable(str(stats["filename"]))
                checked = True
        return checked

    async def _check_startable(self, name: str) -> None:
        await self._check_tool_map(name)
        await self._check_bed_floor(name)

    async def send(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        self._require_capability(action)
        if action == "start":
            f = self._start_file(args)
            if self._starting:
                raise DriverError("A start is already being checked on this printer.", "Wait for it to finish.")
            self._starting = True
            try:
                mapping = args.get("mapping")
                if mapping is None:
                    await self._check_tool_map(f)
                note = await self._check_bed_floor(f)
                await self._still_free()
                if mapping is not None:
                    res = await self._mapped_start(f, mapping, args.get("tools"))
                else:
                    res = await self._post("/printer/print/start", {"filename": f})
            finally:
                self._starting = False
            return {**res, "response": note} if note else res
        if action == "delete_file":
            return await self._delete_file(self._file_path(args))
        lines = self.script_for(action, args)
        lines = await self._with_clog_check_off(action, lines)
        # The G-code console is the SECOND door into the same defect: a bare `SDCARD_PRINT_FILE` typed
        # there starts a print with no mapping just as the HTTP endpoint did, and skips the `start`
        # capability check entirely. The `_WITH_PARAMETERS` form that CARRIES a MAP_TABLE is allowed --
        # the rule is "carries a mapping or does not start", not "never starts from the console".
        if any(tool_map.start_form(x) or re.match(r"\s*(?:N\d+\s+)?M2[34]\b", x, re.I) for x in lines):
            await self.refresh()                 # whether it is printing NOW decides what is read and re-checked
        busy, checked = self._printing(), False
        for line in lines:
            form = tool_map.start_form(line)
            checked = checked or bool(form and tool_map.start_filename(line))
            if form and not form["carries_map"]:
                await self._check_tool_map(tool_map.start_filename(line) or "This file")
            if form and tool_map.start_filename(line):
                await self._check_bed_floor(tool_map.start_filename(line))
        if (await self._check_sd_start(lines) or checked) and not busy:
            await self._still_free()             # a console start waited on the same read a start does
        if action != "gcode":
            res = await self._post("/printer/gcode/script", {"script": "\n".join(lines)})
            self._state_at = 0      # the next status() re-reads the printer rather than serving the 10 s old picture
            return res
        mark = await self._store_mark()
        # Moonraker answers a script only when it has FINISHED, and a load or unload macro runs for most of a minute, so the
        # usual 30 s would report "lost contact" for a load that was working.
        wait = LONG_MACRO_S if (lines[0].split() or [""])[0].upper() in LONG_MACRO_WORDS else 30
        res = await self._post("/printer/gcode/script", {"script": lines[0]}, timeout_s=wait)
        # A command was just sent, so the cached status is by definition out of date. The Z-offset nudge made this
        # visible: the number on the screen did not move for up to ten seconds after the tap and looked like a dead button.
        self._state_at = 0
        return {**res, "response": await self._reply_since(mark)}

    # console reply: Moonraker only says "ok"; what Klipper printed is in the gcode store
    async def _store(self, count: int) -> list[dict[str, Any]]:
        try:
            return (await self._get("/server/gcode_store", count=count)).get("gcode_store") or []
        except DriverError:
            return []

    async def _note_pause(self, p: dict[str, Any]) -> None:
        """Put `pause_cause` on the status for as long as the print is paused. Read-only (two GETs)."""
        st = p.get("state")
        prev, self._prev_state = self._prev_state, st
        if st != "paused":
            self._pause_ep = None
            self._reason_ep = None
            self._pause_entries = None
            self._pause_sensors = None
            return
        now = time.time()
        ep = self._pause_ep
        if ep is None:
            # WITNESSED = this driver saw the printer NOT paused just before. Without that (the hub restarted during
            # a pause, or this is the first look) the log window would be the restart, not the pause, and a line
            # from then would be blamed for something that began earlier.
            ep = self._pause_ep = {"seen": now, "witnessed": prev not in (None, "paused"), "cause": None}
        if ep["cause"] is not None:
            p["pause_cause"] = ep["cause"]
            return
        if not ep["witnessed"]:
            # The log cannot be trusted for a pause the hub did not watch begin, but a filament sensor reading NOW is
            # still true NOW: an empty sensor on a paused printer is a run-out whenever the pause began (the SV08
            # read "didn't say why" after a hub restart while it sat paused with no filament).
            if self._pause_sensors is None:
                self._pause_sensors = await self._read_filament_sensors()
            ep["cause"] = {"source": None, "text": None, "checked": [
                "nothing: the hub was not watching when this pause began, so the printer's log from that moment "
                "cannot be told from later lines"]}
            p["pause_cause"] = ep["cause"]
            return
        entries: list[dict[str, Any]] | None
        try:
            entries = (await self._get("/server/gcode_store", count=PAUSE_STORE_COUNT)).get("gcode_store") or []
        except DriverError:
            entries = None
        sensors = await self._read_filament_sensors()
        self._pause_entries, self._pause_sensors = entries, sensors
        if entries is None:
            cause: dict[str, Any] = {"source": None, "text": None,
                                     "checked": ["the printer's console log: could not be read"]}
        else:
            cause = explain_pause(entries, ep["seen"], sensors)
        # Found, or looked for long enough: settled. Otherwise look again next tick (a reply can land late).
        if cause.get("source") or now - ep["seen"] >= PAUSE_SETTLE_S:
            ep["cause"] = cause
        p["pause_cause"] = cause

    async def _read_filament_sensors(self) -> dict[str, dict[str, Any]] | None:
        """{name: {enabled, filament_detected, ...}} for every filament switch AND motion sensor (both report
        `filament_detected`); {} when the printer has none, None when the read failed. Read-only (one GET)."""
        names = sorted(o for o in self._objects_list
                       if o.startswith(("filament_switch_sensor ", "filament_motion_sensor ")))
        if not names:
            return {}
        try:
            got = (await self._get("/printer/objects/query", **{n: "" for n in names})).get("status") or {}
        except DriverError:
            return None
        return {n: got.get(n) or {} for n in names}

    async def has_clog_check(self) -> bool:
        """Does THIS printer's own config carry the Sovol clog check AND the macro variable that stops it? (`configfile`, cached;
        False when unreadable: fail towards sending nothing.)"""
        if self._has_clog is not None:
            return self._has_clog
        try:
            cfg = await self._config_settings()
        except DriverError:
            return False
        self._has_clog = CLOG_CHECK_SECTION in cfg and CLOG_FLAG_VAR in (cfg.get(CLOG_FLAG_SECTION) or {})   # changes only on a restart
        return self._has_clog

    async def _with_clog_check_off(self, action: str, lines: list[str]) -> list[str]:
        """Append the stop to a skip, and to a resume of a print that has skipped objects, on a printer that has the check. It rides in
        the SAME script as the action. Nothing else is ever appended."""
        if action == "exclude_object":
            go = await self.has_clog_check()
        elif action == "resume" and await self.has_clog_check():
            ex = await self._exclusion()
            go = bool(ex and ex.get("skipped", 0) > 0)
        else:
            go = False
        if not go:
            return lines
        self._clog_touched, self._clog_sent_at = True, time.monotonic()
        return [*lines, CLOG_STOP]

    def held(self) -> bool:
        """A file at <config>/printer_hold/<printer-id> means: the hub sends NOTHING to this printer (reads only). Fails towards
        holding: an unreadable path or an id that is not a plain name counts as held."""
        try:
            pid = str(self.identity["id"])
            if not re.fullmatch(r"[A-Za-z0-9._-]+", pid) or pid.startswith("."):
                return True
            return (paths.config_dir() / "printer_hold" / pid).exists()
        except Exception:   # noqa: BLE001 - unknowable means held
            return True

    def klippy_ready(self) -> bool:
        """Only a printer that SAYS it is ready is sent anything automatically (not shutdown, error, startup, or unknown)."""
        wh = (self._state.get("webhooks") or {}).get("state")
        return wh == "ready" and self._klippy in (None, "ready")

    async def _clog_flag(self) -> bool | None:
        """`is_manual_feeding` as the printer holds it, or None when unreadable. One small GET."""
        try:
            got = (await self._get("/printer/objects/query", **{CLOG_FLAG_SECTION: ""})).get("status") or {}
        except DriverError:
            return None
        v = (got.get(CLOG_FLAG_SECTION) or {}).get("is_manual_feeding")
        return v if isinstance(v, bool) else None

    async def _send_flag(self, script: str) -> bool:
        try:
            await self._post("/printer/gcode/script", {"script": script})
        except DriverError as e:
            log.warning("could not set the clog-check flag (%s): %s", script.rsplit("VALUE=", 1)[-1], e)
            return False
        return True

    async def _guard_clog_check(self, p: dict[str, Any]) -> None:
        """KEEP THE CLOG CHECK STOPPED FOR AS LONG AS A PRINT HAS SKIPPED OBJECTS, however the print was resumed (the app, the printer's screen,
        Mainsail), and give the next print its check back.

          * active print, skipped objects, flag reads False  -> set it True again (not more often than `CLOG_REAPPLY_GRACE_S`), leave an
            `info` alert for the rest of the print.
          * the print ended (or a new print has no skipped objects) while the hub had relied on the flag -> set it False.

        Sends ONE of two lines (`CLOG_STOP` / `CLOG_ALLOW`), only on a printer whose config has the check and the variable. A failed send is
        retried on the next read; a failed READ sends nothing."""
        if self.held() or not self.klippy_ready():
            return          # on hold, or Klipper is not ready: send nothing, whatever the print says
        if not await self.has_clog_check():
            return
        active = p.get("state") in ("printing", "paused")
        skipped = int(((p.get("job") or {}).get("objects") or {}).get("skipped") or 0) if active else 0
        now = time.monotonic()
        if skipped > 0:
            self._clog_touched = True       # relied on from here to the end of the print, whoever set it
            self._clog_allow_fails = 0
            if now - self._clog_read_at >= CLOG_FLAG_READ_EVERY_S:
                self._clog_read_at = now
                if await self._clog_flag() is False and now - self._clog_sent_at >= CLOG_REAPPLY_GRACE_S \
                        and await self._send_flag(CLOG_STOP):
                    self._clog_sent_at = time.monotonic()
                    at = datetime.now(timezone.utc)
                    self._clog_note = {"id": f"clog-check-off-{int(at.timestamp())}", "at": iso(at), "level": "info",
                                       "text": "The printer's clog check came back on, so PrinterPilot stopped it again for the rest of this "
                                               "print. It miscounts the filament of skipped parts and would pause the print for no reason."}
        elif self._clog_touched and (self._state.get("print_stats") or {}).get("state") in ("complete", "cancelled", "standby") \
                and now - self._clog_allow_at >= (CLOG_FLAG_READ_EVERY_S if self._clog_allow_fails == 0 else CLOG_ALLOW_RETRY_S):
            # Only after a REAL end (never while paused), once; after a failure at most every CLOG_ALLOW_RETRY_S, and give up after
            # CLOG_ALLOW_MAX_TRIES. status() runs several times a second.
            self._clog_allow_at = now
            if await self._send_flag(CLOG_ALLOW):
                self._clog_touched, self._clog_note, self._clog_allow_fails = False, None, 0
            else:
                self._clog_allow_fails += 1
                if self._clog_allow_fails >= CLOG_ALLOW_MAX_TRIES:
                    log.warning("giving up putting the clog-check flag back after %d tries", self._clog_allow_fails)
                    self._clog_touched, self._clog_note, self._clog_allow_fails = False, None, 0
        if not active:
            self._clog_note = None
        if self._clog_note:
            p["alerts"] = [*p.get("alerts", []), self._clog_note]

    async def _note_pause_reason(self, p: dict[str, Any]) -> None:
        """While paused, put `pause_reason` ({kind, text, at}) on the status and ONE `pause-reason-<id>` alert in its
        alerts, in plain English (`pause_reason.klipper_reason`). Read-only: at most one console GET per pause.

        Settled for good once it is something other than unknown, or `PAUSE_SETTLE_S` after the hub first saw the pause
        (a reply line can land a moment late). Until then `pause_pending` is true and NO alert is raised, so a reason
        that arrives a second late does not leave an "unknown" row beside the real one. A pause the hub did not watch
        begin (a restart mid-pause) settles at once: the answer comes from the marker in the log or not at all."""
        if p.get("state") != "paused":
            return
        ep = self._pause_ep
        if ep is None:
            return
        done = self._reason_ep
        if done is None:
            entries = self._pause_entries
            if entries is None and ep["witnessed"] is False:
                try:
                    entries = (await self._get("/server/gcode_store", count=PAUSE_STORE_COUNT)).get("gcode_store") or []
                except DriverError:
                    entries = None
            ps = self._state.get("print_stats") or {}
            r = pause_reason.klipper_reason(entries, seen_at=ep["seen"] if ep["witnessed"] else None,
                                            message=str(ps.get("message") or ""), sensors=self._pause_sensors,
                                            skipped=int(((p.get("job") or {}).get("objects") or {}).get("skipped") or 0))
            if (r["kind"] == "unknown" and (ep["witnessed"] or entries is None)
                    and time.time() - ep["seen"] < PAUSE_SETTLE_S):
                p["pause_pending"] = True      # look again next tick (a reply can land late, a read can fail once)
                return
            at = r.get("at") or ep["seen"]
            done = self._reason_ep = {**r, "at": at, "key": int(at)}
        p["pause_reason"] = {k: done[k] for k in ("kind", "text", "at")}
        p["alerts"] = [*p.get("alerts", []),
                       {"id": f"pause-reason-{done['key']}", "at": iso(datetime.fromtimestamp(done["at"], timezone.utc)),
                        "level": "warn", "text": done["text"]}]

    async def _store_mark(self) -> float:
        tail = await self._store(1)
        return float(tail[-1].get("time") or 0) if tail else 0.0

    async def _reply_since(self, mark: float) -> str:
        await asyncio.sleep(0.4)   # let Klipper flush its reply into the store
        return console_reply(await self._store(100), mark)

    def build_gcode(self, action: str, args: dict[str, Any]) -> str:  # single-line actions only; see script_for
        """Translate an action into one validated G-code script line."""
        o = self._objects_list
        if action == "pause":
            return "PAUSE"
        if action == "resume":
            return "RESUME"
        if action == "stop":
            macro = self.stop_macro()
            if macro is None:
                raise Unsupported("stop", "This printer has no cancel macro, so the hub cannot stop it.")
            return macro
        if action == "speed":
            return f"M220 S{_pct_klipper_can_express(args)}"
        if action == "flow":
            return f"M221 S{_pct_klipper_can_express(args)}"
        if action == "fan":
            name = str(args.get("name", ""))
            if not _NAME_RE.match(name):
                raise BadArgs("bad fan name")
            return f"SET_FAN_SPEED FAN={name} SPEED={_int_in(args, 'pct', 0, 100) / 100:.2f}"
        if action == "light":
            on = bool(args.get("on"))
            if args.get("mode"):
                raise Unsupported("light", "A flashing light is only available on Bambu printers.")
            if "gcode_macro mainled_on" in o:
                return "mainled_on" if on else "mainled_off"
            if "output_pin main_led" in o:
                return f"SET_PIN PIN=main_led VALUE={1 if on else 0}"
            if "led cavity_led" in o:   # Snapmaker U1 chamber light: white channel only
                return f"SET_LED LED=cavity_led WHITE={1 if on else 0}"
            raise Unsupported("light")
        if action == "temp":
            heater = klipper_heater(args, o, self._state)
            if not _HEATER_RE.match(heater) or heater not in o:
                raise BadArgs("unknown heater")
            target = _int_in(args, "target", 0, 350 if heater != "heater_bed" else 130)
            return f"SET_HEATER_TEMPERATURE HEATER={heater} TARGET={target}"
        if action == "calibrate":
            kind = CALIBRATE_KINDS.get(str(args.get("kind", "")))
            if not kind:
                raise BadArgs("unknown calibration")
            return kind
        if action == "gcode":
            line = str(args.get("line", "")).strip()
            if not line or "\n" in line or "\r" in line or "\x00" in line:
                raise BadArgs("gcode must be a single non-empty line")
            return line
        raise Unsupported(action)

    async def _delete_file(self, path: str) -> dict[str, Any]:
        """Remove one file from the printer's gcodes folder. The file being printed right now is refused here, in
        words, before anything is sent: Klipper is reading it, and Moonraker refuses the same request anyway."""
        ps = self._state.get("print_stats") or {}
        if ps.get("state") in ("printing", "paused") and str(ps.get("filename") or "") == path:
            raise DriverError("That file is printing right now, so the printer will not delete it.",
                              "Delete it once this print has finished or been cancelled. Nothing was deleted.")
        assert self._session is not None
        try:
            async with self._session.delete(f"{self.base}/server/files/gcodes/{quote(path)}",
                                            timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 404:
                    raise DriverError("That file is no longer on the printer.", "Refresh the file list.")
                if r.status != 200:
                    text = (await r.text())[:200]
                    raise DriverError(_refusal_words(r.status, text), "Nothing was deleted.")
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline("lost contact while deleting", "Refresh the file list to see whether it went.") from e
        self._state_at = 0
        return {"ok": True, "deleted": path}

    async def _post(self, path: str, body: dict[str, Any], timeout_s: float = 30) -> dict[str, Any]:
        assert self._session is not None
        if self.held():
            raise DriverError("This printer is on hold, so PrinterPilot is not sending it anything.",
                              "To release it, remove this printer's hold file on the Mac that runs the hub.")
        try:
            async with self._session.post(self.base + path, json=body,
                                          timeout=aiohttp.ClientTimeout(total=timeout_s)) as r:
                if r.status != 200:
                    text = (await r.text())[:200]
                    raise DriverError(_refusal_words(r.status, text), "Check the printer's screen, then try again.")
                return {"ok": True}
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise PrinterOffline("lost contact while sending", "Check the printer's state before retrying.") from e


def _refusal_words(status: int, text: str) -> str:
    """A plain sentence for a Moonraker refusal. The HTTP number and Klipper's raw text go to the log, never the screen."""
    log.warning("printer refused a request: HTTP %s %s", status, str(text)[:200])
    low = str(text).lower()
    for needle, words in (("unknown command", "The printer does not know that command."),
                          ("must home", "The printer has to be homed first."),
                          ("move out of range", "That move goes past the edge of what the printer can reach."),
                          ("extrude below minimum temp", "The nozzle is too cold to push filament."),
                          ("not heating", "A heater is not warming up as it should. Check the printer."),
                          # A RESUME refused because the run-out sensor still reads empty (maker test: the phone said only "The
                          # printer would not do that right now").
                          ("no filament", "The printer still reads no filament. Load filament, then try again."),
                          ("filament not detected", "The printer still reads no filament. Load filament, then try again.")):
        if needle in low:
            return words
    if status == 400:
        return "The printer would not do that right now."
    if status in (401, 403):
        return "The printer would not accept that request. Its sign-in may have changed."
    if status == 404:
        return "The printer does not know that command or file."
    return "The printer had a problem handling that."


# Commands that legitimately run for tens of seconds before Moonraker replies (the stock load / unload macros).
LONG_MACRO_WORDS = frozenset({"LOAD_FILAMENT", "UNLOAD_FILAMENT"})
LONG_MACRO_S = 300

HOME_AXES = {"XY": "G28 X Y", "Z": "G28 Z", "ALL": "G28"}
# The live stream: how long to wait for the first bytes (and between frames) before falling back to stills, and how
# often a still is taken while falling back.
STREAM_READ_S = 8
STILLS_EVERY_S = 1.0
STILLS_AFTER_STALL_S = 600.0      # a stream that went silent is tried again after this long on stills
CAMERA_LOOK_AGAIN_S = 15.0        # first look again after no clear answer about a camera, doubling up to:
CAMERA_LOOK_AGAIN_MAX_S = 300.0


def klipper_heater(args: dict[str, Any], objects: Any, state: dict[str, Any]) -> str:
    """The Klipper heater object a `temp` request means.

    THE APP SENDS THE CONTRACT'S WORDS, NOT KLIPPER'S. The phone's temperature rows send `heater: "nozzle"` (plus
    `tool: "<nozzle id>"` when there is more than one) and `heater: "bed"` -- the same words the Bambu driver has
    always taken. This driver only accepted Klipper object names, so every temperature change from the app on the
    SV08 Max and the U1 came back "unknown heater" (found, building the live controls). Klipper names still pass
    through unchanged, so the console and the assistant are unaffected.

    `tool` is a nozzle id from `temps.nozzles[].id`, which IS the Klipper object name (`extruder`, `extruder1`, ...),
    so a U1 head is addressed by its physical heater -- the same head the screen showed. A bare "nozzle" means the
    head the toolhead is using now."""
    heater = str(args.get("heater", ""))
    if heater == "bed":
        return "heater_bed"
    if heater == "nozzle":
        tool = str(args.get("tool") or "")
        if tool:
            return tool
        active = (state.get("toolhead") or {}).get("extruder") if isinstance(state, dict) else None
        return active if isinstance(active, str) and active in objects else "extruder"
    return heater


def _float_in(args: dict[str, Any], key: str, lo: float, hi: float) -> float:
    try:
        v = float(args.get(key))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise BadArgs(f"{key} must be a number") from None
    if not math.isfinite(v) or not lo <= v <= hi:
        raise BadArgs(f"{key} must be between {lo:g} and {hi:g}", f"Choose a value from {lo:g} to {hi:g}.")
    return v


def _pct_klipper_can_express(args: dict[str, Any]) -> str:
    """A speed/flow percentage for M220/M221: any value ABOVE ZERO, and nothing else refused.

    NOT a policy range, which is what this used to be. It read `_int_in(args, 'pct', 10, 300)`, so 400%
    was a 422 from the hub -- a refusal dressed as a hardware limit.

    WHAT IS ACTUALLY KNOWN, separated from what is believed, because this is a claim about someone
    else's firmware and that source is not on this Mac:

      * BELIEVED, from upstream Klipper `klippy/extras/gcode_move.py`, which reads `S` for both
        commands as `get_float('S', 100., above=0.)`: zero and negatives are rejected by the firmware
        and every positive value is accepted. Not verifiable here; cited the way
        the printer safety rules cites `Snapmaker/u1-klipper klippy/extras/purifier.py`.
      * KNOWN, and the reason the above does not have to be trusted: a factor is not a velocity. The
        toolhead still enforces the printer's configured limits, so a large factor asks for speed the
        machine may simply not reach -- it is not an instruction that bypasses them. And if a printer
        DOES refuse the line, `_post` turns its reply into a `DriverError`, which the executor returns
        as a 502 carrying the printer's own words. The authority on what a printer accepts is the
        printer. A hub-side window only hides its answer.

    Emitted as given rather than truncated to an int: `int(0.5)` is 0, which is the one value M220 has
    no meaning for, so rounding would have manufactured the very thing this function refuses.

    What makes 400% safe is not a refusal, it is a card: `safety_profiles.json` pre-approves M220 S50-150 only,
    so anything outside that is classified `out_of_range` and needs the user's confirmation in every state (see
    `executor.out_of_range`). Nothing banned, just protected.
    """
    try:
        v = float(args.get("pct"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise BadArgs("pct must be a number") from None
    if not math.isfinite(v) or v <= 0:
        raise BadArgs("pct must be above zero",
                      "This printer has no setting for zero speed or zero flow. Pick a percentage "
                      "above zero.")
    return f"{v:g}"


def _int_in(args: dict[str, Any], key: str, lo: int, hi: int) -> int:
    try:
        v = int(float(args.get(key)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise BadArgs(f"{key} must be a number") from None
    if not lo <= v <= hi:
        raise BadArgs(f"{key} must be between {lo} and {hi}")
    return v
