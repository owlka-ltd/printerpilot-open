"""Bambu LAN driver: A1, A1 mini, P1, P2S, X1, H2 family, H3C.

Protocol facts from the public OpenBambuAPI documentation (https://github.com/Doridian/OpenBambuAPI)
and ideas for AMS tray handling credited to ha-bambulab (MIT, https://github.com/greghesp/ha-bambulab).
No AGPL code is used.

  * MQTT over TLS on 8883, user `bblp`, password = LAN access code. Subscribe
    `device/<serial>/report`; one `pushall` request on connect returns the full state, afterwards the
    printer sends deltas which are merged here.
  * Camera (A1 / A1 mini / P1): TLS stream on port 6000. 80-byte auth packet, then frames of
    16-byte header (u32le payload size, 3 x u32) plus JPEG. X1 / H2 / H3C use RTSPS on 322: read for the H3C only
    (`bambu_models.CAMERA_KIND`), and not yet proven on one.
  * FTPS (implicit, port 990, user `bblp`) for the job `.3mf`: used by `fetch_job_file`.

Never sent from status paths: only `pushall` (a read request). Commands go through `send()` which only
the executor calls.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
import logging
import math
import re
import ssl
import struct
import tempfile
import threading
import zipfile
import time
from datetime import datetime, timedelta, timezone
from ftplib import FTP, FTP_TLS, Error as FTPError, error_perm as FTPPermError
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from ..models import enforce_tier, eta_confidence, fmt_eta, iso
from ..print_identity import bambu_identity
from .. import ams_dry, bed_floor, bed_verdicts, gcode_settings, paths, pools, printer_certs
from ..slicer import tower_shape
from ..slicer.object_labels import BAMBU_MAX_SKIPPABLE
from . import bambu_3mf, bambu_birdseye, bambu_config, bambu_hms as hms_text, bambu_mapping, bambu_models
from .base import BadArgs, Driver, DriverError, PrinterOffline, Unsupported, unused_name

log = logging.getLogger(__name__)

STATE_MAP = {
    "IDLE": "idle", "INIT": "idle", "RUNNING": "printing", "PREPARE": "printing",
    "SLICING": "printing", "PAUSE": "paused", "FINISH": "complete", "FAILED": "cancelled",
}
#: `print_error` codes that mean ONLY "this job was cancelled", in Bambu's own words (`bambu_hms_039.json`
#: `errors`): `0300400C` "The task was canceled." and `0500400E` "Job was cancelled.". A Bambu reports a cancel
#: -- from its screen, Handy, Studio or our own stop -- as `gcode_state` FAILED WITH ONE OF THESE SET, not with
#: `print_error` 0. Found live: the user cancelled the A1 at 18:36:37Z and the hub called it an ERROR -- recording
#: outcome `error`, ledger `failed`, a "The printer reported a problem" push and an error alert -- because the rule below
#: only said "cancelled" for FAILED with no code. A cancel is not a fault and is never raised as one; the print's end is
#: still announced, as `print_cancelled`, by the recorder. Threat model: ordinary misclassification. A code that is NOT
#: on this list keeps the old meaning (an error).
CANCEL_ERROR_CODES = frozenset({"0300400C", "0500400E"})
# Bambu print-speed levels: 1 silent 50%, 2 standard 100%, 3 sport 124%, 4 ludicrous 166%. ALL FOUR. The table
# held three and said "contract allows 50-150, so level 4 is never chosen", which made ludicrous unreachable from
# the hub -- a ban, and the user's rule is that nothing is banned, only protected. 166% is outside the 50-150 the
# safety profile pre-approves, so asking for it always needs his confirmation (`executor.out_of_range`), in every
# state. The profile's own enum stays 1-3 deliberately: level 4 is reachable, and never without a card. A Bambu
# has FOUR speed settings and no fifth. That is a hardware limit, not a policy, so a request this table cannot
# represent is refused by the driver and says what the four are.
SPEED_LEVELS = ((1, 50), (2, 100), (3, 124), (4, 166))
# The speed percentage `safety_profiles.json` pre-approves up to. Level 4 is only ever chosen for a
# request above this, so nothing inside the pre-approved band can be rounded past it. Duplicated
# here because a driver has no Profiles object, and policed against the real profile by
# `test_parity_safety.py::test_the_bambu_ceiling_constant_is_the_profiles_own_ceiling` rather than
# by anyone remembering the two numbers are the same one.
PREAPPROVED_SPEED_MAX_PCT = 150
#: A printer that has said nothing for this long is asked for its whole state, and at most that often. 10 s keeps a quiet,
#: healthy printer inside the apps' 20 s "not connecting" line (it was 60 s); offline is still 120 s.
SILENCE_PUSHALL_S = 10
SPEED_LABELS = {1: "Silent", 2: "Standard", 3: "Sport", 4: "Ludicrous"}
FTP_DIRS = ("/", "/cache")      # where jobs sit on the printer; the same two the job-file fetch searches
JOB_SUFFIXES = (".3mf", ".gcode")
#: Where an upload goes, and the directory every job on this printer already sits in. Read off the A1:
#: its own task record `/cache/1_Sample.bbl` says `"file path": "/sdcard/cache/Samplado.3mf"`, so
#: the FTP root the hub logs into IS `/sdcard` -- corroborated from the other side by `LIST /sdcard`
#: answering 550 while `LIST /cache` answers with 56 files.
UPLOAD_DIR = "/cache"
#: What `project_file`'s `url` is built from. Bambu's own scheme for "a file in my own FTP root"
#: (OpenBambuAPI `mqtt.md`, the same source the pause/resume/fan commands in this file came from).
#: The directory half is the measured one above; the SCHEME is the part no artefact on this machine
#: states, because the `.bbl` records the path the printer RESOLVED rather than the URL it was given.
#: `file:///sdcard/cache/<name>` is the other form in circulation and is what to try first if a real
#: start is refused with the file plainly present.
#:
#: AND NOTE HOW A WRONG ANSWER ARRIVES, because it is not an exception (independent review). `send()`
#: publishes and reports whether the PUBLISH succeeded; the printer's own verdict comes back later and
#: separately on `device/<serial>/report`, as a `print_error` with a `gcode_state` that never leaves
#: IDLE. So a bad `url` looks like a successful send followed by a printer that does nothing, and the
#: only place the refusal is visible is the MQTT report.
UPLOAD_URL_PREFIX = "ftp://" + UPLOAD_DIR + "/"
#: MODELS WHOSE FTP ROOT HAS NO `/cache`. Measured on a Bambu H3C (firmware 01.01.03.00): `CWD cache` answers 550 "Failed to
#: change directory", and every job on it -- including the ones Bambu Studio sent -- sits in the root. `_store_sync` LISTs the
#: upload folder first and fails the send when it cannot, so with `/cache` every H3C upload failed before a byte went. Their jobs
#: go to the root and `project_file`'s `url` names the root (`ftp:///<name>`).
UPLOAD_DIR_BY_MODEL = {"h3c": ""}
#: What a wrapped plate is called on the printer. The A1's own built-in models are named this way
#: (`/model/3DBenchy by Creative Tool.gcode.3mf`), and it is two extensions rather than one, which
#: matters when a name has to be made unique -- see `unused_name`'s `suffix`.
PROJECT_SUFFIX = ".gcode.3mf"
FAN_PINS = {"part": 1, "aux": 2, "exhaust": 3, "chamber": 3}   # P3 = chamber / exhaust fan
CAMERA_6000_MODELS = ("a1", "a1 mini", "p1p", "p1s")
#: The models whose own camera sits low beside the bed and looks up at the nozzle: the nozzle, the bed surface and the print
#: are in the TOP half of the picture and the bottom half is the printer's base. A box that crops the picture keeps the top
#: (the iPhone card's wide box kept the middle of the A1's picture and cut the bed off).
CAMERA_LOOKS_UP_MODELS = ("a1", "a1 mini")


HMS = hms_text.HmsDescriptions()   # one shared cache for every Bambu printer on this hub


def _tray_spool_present(state_flags: Any) -> bool:
    """Does a tray `state` number say a spool is in the slot? Bit 0 is the spool; adapted from ha-bambulab
    (MIT, greghesp/ha-bambulab, pybambu utils.ams_tray_spool_loaded). Older firmware sends small plain numbers (0..3)
    where only 3 means loaded; newer sends flags and also needs the steady bit (8)."""
    n = _int(state_flags)
    if n is None or not n & 0x01:
        return False
    return n == 3 if n <= 3 else bool(n & 0x08)


def _emptied_tray(cur: dict[str, Any], item: dict[str, Any]) -> bool:
    """Is this delta the printer saying "this tray is now empty"? A tray whose spool is taken out is sent as a bare
    `{"id"}` or `{"id", "state"}` with no spool flag, and the old filament fields are NOT re-sent, so a merge that only
    adds keys keeps the removed spool on screen for good (found by the ha-bambulab project, pybambu models.py
    AMSTray.print_update: a delta of only id/state is "metadata only"). Only for something that already looks like a
    tray (has a material), so an AMS unit's own bare delta is never read as a tray."""
    if not set(item) <= {"id", "state"}:
        return False
    if not ("tray_type" in cur or "tray_info_idx" in cur or "tray_color" in cur):
        return False
    return "state" not in item or not _tray_spool_present(item["state"])


def merge_delta(state: dict[str, Any], delta: dict[str, Any]) -> None:
    """Deep-merge a Bambu `print` delta into the full state, in place.

    Dicts merge key by key. Lists of dicts carrying an `id` (AMS units, trays) merge per id so a delta
    that mentions one tray does not erase the others. Everything else is replaced. A tray sent as a bare
    `{"id"}` / `{"id","state"}` is an emptied slot and REPLACES the old tray (see `_emptied_tray`).
    """
    for k, v in delta.items():
        cur = state.get(k)
        if isinstance(v, dict) and isinstance(cur, dict):
            merge_delta(cur, v)
        elif (isinstance(v, list) and isinstance(cur, list) and v and cur
              and all(isinstance(i, dict) and "id" in i for i in v + cur)):
            by_id = {i["id"]: i for i in cur}
            for item in v:
                if item["id"] in by_id:
                    if _emptied_tray(by_id[item["id"]], item):
                        by_id[item["id"]].clear()
                        by_id[item["id"]].update(copy.deepcopy(item))
                    else:
                        merge_delta(by_id[item["id"]], item)
                else:
                    cur.append(copy.deepcopy(item))
        elif (k == "zone_info" and isinstance(v, list) and isinstance(cur, list) and v and cur
              and all(isinstance(i, dict) and "zone_id" in i for i in v + cur)):
            # AMS 3H zones (wave 3b): a delta carrying only one zone's `temp` must not wipe that zone's humidity, nor the
            # other zone. Merged by `zone_id`, field by field, exactly like trays are by `id`.
            by_zone = {i["zone_id"]: i for i in cur}
            for item in v:
                if item["zone_id"] in by_zone:
                    merge_delta(by_zone[item["zone_id"]], item)
                else:
                    cur.append(copy.deepcopy(item))
        else:
            state[k] = copy.deepcopy(v)


def drop_unplugged_ams(state: dict[str, Any]) -> None:
    """Remove AMS units the printer says are no longer connected, in place.

    `ams.ams_exist_bits` is a hex string with bit n set when classic unit n (ids 0-3) is plugged in. `merge_delta` never
    forgets a list entry, so an AMS that was unplugged would stay in the state, spools and all. Units with other ids
    (the H3C's rack 32, an AMS HT at 128+) are not covered by those bits and are left alone. No bits, or bits that
    are not hex, change nothing. Idea from ha-bambulab (MIT, greghesp/ha-bambulab, pybambu models.py)."""
    ams = state.get("ams")
    if not isinstance(ams, dict) or not isinstance(ams.get("ams"), list):
        return
    bits = ams.get("ams_exist_bits")
    if not isinstance(bits, str):
        return
    try:
        exist = int(bits, 16)
    except ValueError:
        return
    ams["ams"] = [u for u in ams["ams"]
                  if not (isinstance(u, dict) and (uid := _int(u.get("id"))) is not None
                          and 0 <= uid <= 3 and not (exist >> uid) & 1)]


#: What a `print.stg_cur` number means, in words a person would use. Numbers from Bambu's own firmware, as listed by
#: ha-bambulab (MIT, greghesp/ha-bambulab, pybambu const.py CURRENT_STAGE_IDS); the wording is ours. 0 (printing),
#: -1 and 255 (idle) are left out on purpose: they say nothing beyond the state itself.
STAGE_TEXT = {
    1: "Auto bed levelling", 2: "Heating the bed", 3: "Checking vibration", 4: "Changing filament",
    5: "Paused by the print file", 6: "Paused: filament ran out", 7: "Heating the nozzle",
    8: "Calibrating extrusion", 9: "Scanning the bed", 10: "Checking the first layer", 11: "Identifying the plate",
    12: "Calibrating the scanner", 13: "Homing the toolhead", 14: "Cleaning the nozzle",
    15: "Checking the nozzle temperature", 16: "Paused by you", 17: "Paused: front cover open",
    18: "Calibrating the scanner", 19: "Calibrating flow", 20: "Paused: nozzle temperature fault",
    21: "Paused: bed temperature fault", 22: "Unloading filament", 23: "Paused: a step was skipped",
    24: "Loading filament", 25: "Calibrating motor noise", 26: "Paused: lost contact with the AMS",
    27: "Paused: hotend fan too slow", 28: "Paused: chamber temperature fault", 29: "Cooling the chamber",
    30: "Paused by the print file", 31: "Testing motor noise", 32: "Paused: filament over the nozzle",
    33: "Paused: cutter fault", 34: "Paused: first layer problem", 35: "Paused: nozzle clogged",
    36: "Checking accuracy", 37: "Calibrating accuracy", 38: "Checking accuracy", 39: "Calibrating the nozzle offset",
    40: "Levelling the bed (hot)", 41: "Checking the quick-release", 42: "Paused: door or cover open",
    43: "Calibrating the laser", 44: "Checking the plate", 45: "Checking the camera position",
    46: "Calibrating the camera", 47: "Levelling the bed", 48: "Levelling the bed", 49: "Heating the chamber",
    50: "Cooling the bed", 51: "Printing calibration lines", 52: "Checking the material",
    53: "Calibrating the live-view camera", 54: "Waiting for the bed to reach temperature",
    55: "Checking the material position", 56: "Calibrating the cutter", 57: "Measuring the surface",
    58: "Preconditioning temperatures", 59: "Homing the blade holder", 60: "Calibrating the camera",
    61: "Calibrating the blade holder", 62: "Testing the hotend swap", 63: "Waiting for the chamber temperature",
    64: "Preparing the hotend", 65: "Calibrating clump detection", 66: "Purifying the chamber air",
    67: "Measuring the rotary attachment", 68: "Moving to the purge chute", 69: "Cooling the nozzle",
    70: "Moving the toolhead to the middle", 71: "Preparing the print path", 72: "Detecting the hotend type",
    73: "Checking the plate alignment", 74: "Checking the bed for objects", 75: "Checking under the bed for objects",
    76: "Pre-extruding", 77: "Preparing the AMS", 82: "Letting the bed temperature settle",
}
#: Stages that mean the print is stopped, and what kind of stop. Only read while the printer says it is paused: a
#: stage number alone never makes a print "paused". Kinds are the contract's (`job.paused.kind`).
STAGE_PAUSE_KIND = {5: "user", 6: "runout", 16: "user", 17: "door", 30: "user", 42: "door",
                    20: "error", 21: "error", 23: "error", 26: "error", 27: "error", 28: "error",
                    32: "error", 33: "error", 34: "error", 35: "error"}


def stage_from_state(state: dict[str, Any], pstate: str) -> tuple[str | None, str | None]:
    """(job.stage text, pause kind hint) from `stg_cur`. Both None when the printer sent none or sent "printing"/"idle".
    The pause kind is only given while paused."""
    n = _int(state.get("stg_cur"))
    if n is None or pstate not in ("printing", "paused"):
        return None, None
    text = STAGE_TEXT.get(n)
    if pstate == "printing" and text and text.startswith("Paused"):
        # A "paused" stage number left over in a printing report: do not tell the person it is paused.
        return None, None
    return text, (STAGE_PAUSE_KIND.get(n) if pstate == "paused" else None)


def decode_payload(raw: Any) -> Any:
    """Parse an MQTT payload as JSON: UTF-8 first, then Latin-1 so a stray byte in a file or filter name costs the
    name its accents, not the whole message (and the printer its status). Raises ValueError if neither parses.
    Adapted from ha-bambulab (MIT, greghesp/ha-bambulab, pybambu utils.safe_json_loads)."""
    if isinstance(raw, str):
        return json.loads(raw)
    try:
        return json.loads(bytes(raw).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        pass
    return json.loads(bytes(raw).decode("latin-1"))


def is_credential_refusal(reason_code: Any) -> bool:
    """MQTT CONNACK 4 (bad user name or password) or 5 (not authorised): the printer turned our access code down.
    paho reports them as reason codes 134 / 135 on a 3.1.1 session, or by name."""
    v = getattr(reason_code, "value", reason_code)
    if isinstance(v, int) and not isinstance(v, bool) and v in (4, 5, 134, 135):
        return True
    t = str(reason_code).lower()
    return "not authorized" in t or "not authorised" in t or "bad user name" in t


REFUSED_CODE_TEXT = "The printer refused the access code (it may have changed)."
REFUSED_CODE_FIX = ("Look at the access code on the printer's screen (Settings, Network) and enter the new one in "
                    "PrinterPilot.")
#: How long a refused access code is left alone before the hub tries it again: doubles with each refusal, up to the cap.
REFUSAL_BACKOFF_S = (60, 120, 300, 900)


def _rgb(c: str | None) -> str:
    return "#" + c[:6].upper() if c and len(c) >= 6 else "#808080"


# ---- the `device` block: a multi-nozzle Bambu's per-extruder and per-nozzle report ----------------------------------
# THE SHAPE, read from Bambu Studio's own parser (bambulab/BambuStudio, src/slic3r/GUI/DeviceCore/DevExtruderSystem.cpp
# `ExtderSystemParser::ParseV2_0` and DevNozzleSystem.cpp `DevNozzleSystemParser::ParseV2_0`, read), which is how Bambu
# Studio itself reads an H2D, H2C or H3C. The A1 sends NO `device` key at all (tests/fixtures/bambu_a1.json), so
# everything here is skipped on it and its status is byte-for-byte what it was.
#
#   print.device.extruder.info[]  one per toolhead: id, temp, hnow (the nozzle on it), snow (the AMS slot feeding it)
#   print.device.nozzle.info[]    one per nozzle: id, addr_id, temp, diameter, type, color_m, fila_id, snow, stat
#   print.device.nozzle.exist     bit i set = nozzle with raw id i is present
#   print.device.ctc.info.temp    the chamber (H2 class), print.device.bed.info.temp the bed
#
# Packed numbers, exactly as Studio unpacks them: a `temp` is current in bits 0-15 and target in bits 16-31; a `snow`
# is the AMS unit in bits 8-15 and its tray in bits 0-7, with tray 0xFF meaning "nothing". A nozzle id whose second hex
# digit is 1 (0x10 + n) is parked in the rack/dock at position n; `addr_id`, when present, is its position wherever it is.
#
# NOT YET SEEN FROM A REAL H3C. That an H3C fills these the way Studio reads them is the one thing only the first real
# report can prove; `tools_from_state` therefore reports `None` for anything absent rather than a zero.

def _packed_temp(v: Any) -> tuple[float, float] | None:
    if isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    if n < 0:
        return None
    return float(n & 0xFFFF), float((n >> 16) & 0xFFFF)


def _packed_slot(v: Any) -> tuple[int, int] | None:
    if isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    if n < 0 or (n & 0xFF) == 0xFF:
        return None
    return (n >> 8) & 0xFF, n & 0xFF


def _device(state: dict[str, Any]) -> dict[str, Any]:
    d = state.get("device")
    return d if isinstance(d, dict) else {}


def _info_list(block: Any) -> list[dict[str, Any]]:
    info = block.get("info") if isinstance(block, dict) else None
    return [i for i in info if isinstance(i, dict)] if isinstance(info, list) else []


def _int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _colour_or_none(c: Any) -> str | None:
    """A reported RRGGBB[AA] colour, or None. Never the grey `_rgb` falls back to: "not reported" is not a colour."""
    return "#" + c[:6].upper() if isinstance(c, str) and re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", c) else None


def _nozzle_position(n: dict[str, Any]) -> tuple[int | None, bool]:
    """(tool position, parked). Position is `addr_id` when given, else the low hex digit of a parked nozzle's id."""
    raw = _int(n.get("id"))
    parked = raw is not None and ((raw >> 4) & 0xF) == 1
    addr = _int(n.get("addr_id"))
    if addr is not None and addr >= 0:
        return addr, parked
    if parked and raw is not None:
        return raw & 0xF, parked
    return None, parked


def virtual_slots(state: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """H3C rack slot k -> its `vir_slot` entry, for a 2.85 mm reel the rack reports as virtual slot 255 - k.

    Ids 247..253 only; 254 and 255 stay the external spools, as on every printer. A loaded entry is one whose `state` says a
    spool is in, or (no `state`) that names a filament. Adapted from ha-bambulab (MIT, greghesp/ha-bambulab, pybambu models.py
    `RACK_AMS_VIRTUAL_SLOT_IDS`, `_virtual_slot_loaded`, `_apply_virtual_slots`). NOT SEEN ON A REAL H3C: the printer tried
    has not yet reported a 2.85 mm reel. The numbers come from that project's reports, so the rows built from this are marked
    `unverified` until a live report confirms them."""
    out: dict[int, dict[str, Any]] = {}
    vir = state.get("vir_slot")
    if not isinstance(vir, list):
        return out
    for e in vir:
        if not isinstance(e, dict):
            continue
        sid = _int(e.get("id"))
        if sid is None or not 247 <= sid <= 253:
            continue
        loaded = (_tray_spool_present(e["state"]) if "state" in e
                  else bool(e.get("tray_info_idx")) or bool(e.get("tray_type") and e.get("tray_type") != "Empty"))
        if loaded and e.get("tray_type"):
            out[255 - sid] = e
    return out


def tools_used(state: dict[str, Any], tools: list[dict[str, Any]] | None, materials: list[dict[str, Any]]) -> list[int]:
    """Which tools the job uses. A one-nozzle printer: [0]. A multi-tool one (H3C) says [0] for everything unless this
    looks further: first the job's own tray map (`print.mapping`) joined to the spools' tools, else the tool that is hot
    in the head right now. [0] only as the last resort, because it is the one answer that is always a guess."""
    if not tools:
        return [0]
    by_slot = {m["slot"]: m.get("tool") for m in materials}
    mapped = bambu_mapping.job_tray_mapping(state) or []
    found = sorted({by_slot[m["slot"]] for m in mapped if isinstance(by_slot.get(m["slot"]), int)})
    if found:
        return found
    hot = sorted(t["index"] for t in tools if t.get("mounted") and (t.get("target") or 0) > 0)
    return hot or [0]


def tools_from_state(state: dict[str, Any], layout: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    """One row per tool, from the model's layout (`bambu_models.tool_layout`) and the printer's `device` report. Pure.

    None for a printer with no layout AND no per-nozzle report (every single-nozzle Bambu, the A1 included). Every
    reading the printer did not send is None, never 0: a tool row saying 0 C would be a fact we made up."""
    dev = _device(state)
    nozzle_block = dev.get("nozzle") if isinstance(dev.get("nozzle"), dict) else {}
    nozzles = _info_list(nozzle_block)
    if layout is None and not nozzles:
        return None
    exist = _int(nozzle_block.get("exist"))
    rows: dict[int, dict[str, Any]] = {}
    for t in layout or []:
        rows[t["index"]] = {**t, "reported": False, "mounted": None, "present": None, "current": None,
                            "target": None, "nozzle_mm": None, "nozzle_type": None, "colour_hex": None,
                            "filament_id": None, "ams_slot": None}
    for n in nozzles:
        pos, parked = _nozzle_position(n)
        if pos is None:
            continue     # in the head, but the report does not say which tool it is: no row can honestly carry it
        row = rows.setdefault(pos, {"index": pos, "label": f"Tool {pos + 1}", "filament_mm": None, "purpose": None,
                                    "reported": False, "mounted": None, "present": None, "current": None,
                                    "target": None, "nozzle_mm": None, "nozzle_type": None, "colour_hex": None,
                                    "filament_id": None, "ams_slot": None})
        row["reported"] = True
        row["mounted"] = not parked
        raw = _int(n.get("id"))
        if exist is not None and raw is not None and 0 <= raw < 63:
            row["present"] = bool((exist >> raw) & 1)
        temp = _packed_temp(n.get("temp"))
        if temp is not None:
            row["current"], row["target"] = temp
        try:
            d = float(n.get("diameter"))
            row["nozzle_mm"] = d if math.isfinite(d) and d > 0 else None
        except (TypeError, ValueError):
            pass
        t = n.get("type")
        row["nozzle_type"] = t.strip() if isinstance(t, str) and t.strip() else None
        row["colour_hex"] = _colour_or_none(n.get("color_m"))
        f = n.get("fila_id")
        row["filament_id"] = f.strip() if isinstance(f, str) and f.strip() else None
        slot = _packed_slot(n.get("snow"))
        row["ams_slot"] = {"unit": slot[0], "tray": slot[1]} if slot else None
    return [rows[k] for k in sorted(rows)]


BED_STILL_HOT_C = 40.0        # well above any room: a lone 0 target on a bed reading this is not believed


def _device_temp(dev: dict[str, Any], key: str) -> tuple[float, float] | None:
    """`device.<key>.info.temp`, unpacked: the chamber (`ctc`) or bed (`bed`) of an H2-class printer."""
    block = dev.get(key)
    info = block.get("info") if isinstance(block, dict) else None
    return _packed_temp(info.get("temp")) if isinstance(info, dict) else None


def _current_extruder(state: dict[str, Any]) -> dict[str, Any] | None:
    """The `device.extruder.info` row printing now. As Bambu Studio reads `extruder.state`: the count in bits 0-3, the
    current extruder's id in bits 4-7 (an H2D has two). The first row when the report does not say or no id matches."""
    block = _device(state).get("extruder")
    ext = _info_list(block)
    if not ext:
        return None
    flags = _int(block.get("state"))
    if flags is not None:
        current = (flags >> 4) & 0xF
        for e in ext:
            if _int(e.get("id")) == current:
                return e
    return ext[0]


def _toolhead_temp(state: dict[str, Any]) -> tuple[float, float] | None:
    """The nozzle in the head: the current extruder of the `device` block, else the classic `nozzle_temper` fields.

    The block comes first because on an H3C the classic fields can follow the nozzle just PARKED (measured:
    207/164 C classic, 240/240 C in the head). An A1 sends no `device` block and reads the classic fields."""
    ext = _current_extruder(state)
    packed = _packed_temp(ext.get("temp")) if ext else None
    if packed is not None:
        return packed
    if "nozzle_temper" in state or "nozzle_target_temper" in state:
        return (round(float(state.get("nozzle_temper") or 0), 1), round(float(state.get("nozzle_target_temper") or 0), 1))
    return None


def _feeding_slot(state: dict[str, Any]) -> tuple[int, int] | None:
    """The (AMS unit, tray) feeding the head now. A `device` printer says so per extruder (`snow`); a classic one
    gives `ams.tray_now` as one number, unit * 4 + tray, with 254 the external spool and 255 nothing."""
    ext = _info_list(_device(state).get("extruder"))
    if ext:
        return _packed_slot(ext[0].get("snow"))
    n = _int((state.get("ams") or {}).get("tray_now"))
    if n is None or n >= 254 or n < 0:
        return None
    return n // 4, n % 4


def ams_wide(state: dict[str, Any]) -> bool:
    """Does any AMS unit report a tray numbered 4 or more? The AMS 3H holds nine spools in ONE unit, so `unit * 4 +
    tray` -- right for every four-slot AMS before it -- would give its fifth spool the same number as the next unit's
    first. A printer that reports one is numbered `unit * 16 + tray` instead, which cannot collide."""
    for unit in (state.get("ams") or {}).get("ams", []) or []:
        for tray in unit.get("tray", []) or []:
            t = _int(tray.get("id"))
            if t is not None and t >= 4:
                return True
    return False


def refused_command_text(printer_name: str | None = None) -> str:
    """The alert for HMS 0500_0500_0001_0007. Bambu files it as a FATAL fault ("MQTT Command verification failed ... update
    Studio/Suite"), and that reached the user's phone as "Print failed" while the A1 kept printing: the app files an alert by its
    words and "failed" is one of them. It is not a print fault at all -- the printer refused a command that was not signed by a
    Bambu app -- so it is an INFO alert, in words with no "failed" in them."""
    who = (printer_name or "").strip() or "The printer"
    return (f"{who} refused a command from PrinterPilot: it only takes commands from Bambu's own apps. "
            "The print itself is not affected.")


def _hms_alerts(hms: list[dict[str, Any]], now: datetime,
                describe: Callable[[str], str | None] | None = None,
                printer_name: str | None = None) -> list[dict[str, Any]]:
    """`describe` maps Bambu's 16-hex key to Bambu's own published sentence, or None. It is read from a cache
    and must not block; with none given (or no answer) the alert says only what we decode ourselves."""
    out = []
    for h in hms or []:
        attr, code = int(h.get("attr", 0)), int(h.get("code", 0))
        if (attr, code) == VERIFY_FAILED_HMS:
            # A refused command, not a fault: see `refused_command_text`. Same id, so a row already stored at
            # level "error" is corrected in place (`HubState.merge_alerts` refreshes level and text).
            hid = f"{attr >> 16:04X}_{attr & 0xFFFF:04X}_{code >> 16:04X}_{code & 0xFFFF:04X}"
            out.append({"id": f"hms-{hid}", "at": iso(now), "level": "info",
                        "text": refused_command_text(printer_name)})
            continue
        sev = (code >> 16) & 0xF  # 1 fatal, 2 serious, 3 common, 4 info (per OpenBambuAPI)
        level = "error" if sev in (1, 2) else "warn" if sev == 3 else "info"
        hid = f"{attr >> 16:04X}_{attr & 0xFFFF:04X}_{code >> 16:04X}_{code & 0xFFFF:04X}"
        out.append({"id": f"hms-{hid}", "at": iso(now), "level": level,
                    "text": hms_text.alert_text(sev, hid, describe(hms_text.ecode(attr, code))
                                                if describe else None)})
    return out


def has_chamber_sensor(model: str) -> bool:
    """Open-frame models (A1, A1 mini, P1P) report a meaningless `chamber_temper`; hide it."""
    m = (model or "").lower()
    return not any(m == x or m.endswith(" " + x) for x in ("a1", "a1 mini", "p1p"))


def _model_key_of(model: str) -> str:
    m = str(model or "").strip().lower()
    for prefix in ("bambu lab ", "bambulab "):
        if m.startswith(prefix):
            m = m[len(prefix):]
    return m


def _colour_flags(state: dict[str, Any], slot: int, model_key: str, active: bool, in_use: set[int]) -> dict[str, Any]:
    """`colour_settable` / `colour_not_settable_why` for one reel (wave 3a). The hub decides; the apps draw what it says."""
    ok, why = bambu_mapping.colour_settable(state, slot, model_key, active=active, in_use=in_use)
    return {"colour_settable": ok, "colour_not_settable_why": why}


def parse_status(state: dict[str, Any], *, printer_id: str, now: datetime | None = None,
                 job_started_at: datetime | None = None, has_chamber: bool = False,
                 describe: Callable[[str], str | None] | None = None,
                 describe_error: Callable[[str], str | None] | None = None,
                 tool_layout: list[dict[str, Any]] | None = None, never_ran: bool = False,
                 printer_name: str | None = None, model: str = "",
                 ams_accepted: dict[Any, int | None] | None = None) -> dict[str, Any]:
    """Pure function: merged Bambu `print` state -> partial contract Printer fields.

    `describe` maps an HMS key to Bambu's sentence; `describe_error` maps a `print_error` code to Bambu's
    sentence. TWO LOOKUPS BECAUSE THERE ARE TWO TABLES -- see `bambu_hms`. Either may be absent or answer
    None, and the alert is still raised: a missing description must never cost the alert itself.
    """
    now = now or datetime.now(timezone.utc)
    gstate = state.get("gcode_state", "IDLE")
    pstate = STATE_MAP.get(gstate, "idle")
    err = int(state.get("print_error") or 0)
    alerts = _hms_alerts(state.get("hms") or [], now, describe, printer_name)
    # A cancel code is the printer saying how the job ENDED, not that anything is wrong: no alert, and FAILED with it
    # is `cancelled` exactly as FAILED with no code is. See `CANCEL_ERROR_CODES`.
    if err and hms_text.error_code(err) in CANCEL_ERROR_CODES:
        err = 0
    if err:
        # Previously, this said only "The printer reported error code 05008057." -- which is the message the
        # user met on a print paused at layer 0, and the reason he could not tell whether the machine was
        # printing. The code was in a table we were already downloading.
        meaning = describe_error(hms_text.error_code(err)) if describe_error else None
        alert = {"id": f"print-error-{hms_text.error_code(err)}", "at": iso(now), "level": "error",
                 "text": hms_text.error_message(err, meaning)}
        if gstate == "FAILED" or (never_ran and gstate == "PREPARE"):
            # THE PRINT IS OVER, said by `kind` (H3C). With no kind the app files an alert by its words, and "The slice
            # file is INCOMPLETE" matched "complete": a refused file was pushed as "Print finished" with a tick and
            # "Take the plate off". A pause with an error code (a runout) is NOT stamped: it is not over.
            alert["kind"] = "print_failed"
            if never_ran:
                # It never printed a layer: the printer turned the file down at the start.
                alert["text"] = NOT_STARTED_LEAD + " " + alert["text"]
        alerts.append(alert)
        if pstate in ("cancelled", "idle", "complete") and gstate == "FAILED":
            pstate = "error"
    if gstate == "FAILED" and not err:
        pstate = "cancelled"

    tools = tools_from_state(state, tool_layout)
    dev = _device(state)
    head = _toolhead_temp(state) or (0.0, 0.0)
    nozzles = [{"id": "nozzle", "current": round(head[0], 1), "target": round(head[1], 1), "active": True}]
    # ONE ROW PER TOOL only when EVERY tool reported its temperature. The app titles rows by position ("Head 3"), so a
    # list with a gap would put tool 5's reading under "Head 4". Short of that, the head's own nozzle is the row, and
    # each tool's reading (or None) is in `tools`.
    if tools and len(tools) > 1 and all(t["current"] is not None for t in tools):
        # Exactly one row is `active`: the mounted nozzle. None mounted (mid-swap): the hottest-set, then hottest.
        active = max([t for t in tools if t["mounted"]] or tools, key=lambda t: (t["target"], t["current"]))
        nozzles = [{"id": f"tool{t['index']}", "current": round(t["current"], 1), "target": round(t["target"], 1),
                    "active": t is active} for t in tools]
    chamber = None
    if has_chamber and "chamber_temper" in state:
        chamber = {"current": round(float(state["chamber_temper"]), 1),
                   "target": round(float(state.get("ctt") or 0), 1)}
    elif has_chamber and (ctc := _device_temp(dev, "ctc")):
        chamber = {"current": round(ctc[0], 1), "target": round(ctc[1], 1)}
    bed = (round(float(state.get("bed_temper") or 0), 1), round(float(state.get("bed_target_temper") or 0), 1))
    if "bed_temper" not in state:
        bed = _device_temp(dev, "bed") or bed
    temps = {"nozzles": nozzles, "bed": {"current": bed[0], "target": bed[1]}, "chamber": chamber}

    # ---- AMS / AMS lite / AMS 3H trays + external spool
    materials = []
    ams = state.get("ams") or {}
    tray_now = str(ams.get("tray_now", "255"))
    wide = ams_wide(state)
    feeding = _feeding_slot(state)
    by_slot = {(t["ams_slot"]["unit"], t["ams_slot"]["tray"]): t["index"]
               for t in tools or [] if t.get("ams_slot")}
    numbers = bambu_mapping.unit_numbers(state)
    virtual = virtual_slots(state)
    model_key = _model_key_of(model)
    active_print = pstate in ("printing", "paused")
    in_use = bambu_mapping.job_slots(state, feeding) if active_print else set()
    for unit in ams.get("ams", []) or []:
        uid = int(unit.get("id", 0))
        # An AMS 3H's slot IS the PrintTool it feeds (bambu_mapping.RACK_KINDS, Bambu Studio ExtruderHelpers.cpp:78-79).
        rack = bambu_mapping.ams_kind(unit) in bambu_mapping.RACK_KINDS
        for tray in unit.get("tray", []) or []:
            from_virtual = False
            if not tray.get("tray_type"):
                # A 2.85 mm reel in an H3C rack slot is reported as virtual slot 255 - k and the rack itself calls that
                # tray empty (ha-bambulab models.py `_apply_virtual_slots`). UNVERIFIED on a real H3C: see `virtual_slots`.
                v = virtual.get(_int(tray.get("id"))) if rack else None
                if v is None:
                    continue  # empty slot
                tray, from_virtual = {**v, "id": tray.get("id")}, True
            tid = int(tray.get("id", 0))
            slot = uid * (16 if wide else 4) + tid
            remain = tray.get("remain")
            materials.append({
                "slot": slot,
                # What to CALL it ("AMS 1, slot 5"). `slot` is the hub's own key (516 on the H3C) and is not for people.
                "label": bambu_mapping.place_label(numbers, uid, tid),
                # Which tool this spool feeds: always 0 on a one-nozzle Bambu; on a multi-tool one the tool whose report
                # names this tray, else None (the printer did not say, and "tool 0" would be a guess).
                "tool": (tid if rack else by_slot.get((uid, tid))) if tools else 0,
                "ams_unit": uid, "ams_tray": tid,
                "colour_hex": _rgb(tray.get("tray_color")),
                "type": tray.get("tray_type", ""),
                "name": tray.get("tray_sub_brands") or tray.get("tray_type", ""),
                "remaining_pct": remain if isinstance(remain, int) and 0 <= remain <= 100 else None,
                # A reel the printer did NOT read by its tag reports a made-up percentage (often 0 or 100): the app
                # shows it only when this is true.
                "remaining_known": bool(isinstance(remain, int) and 0 <= remain <= 100
                                        and bambu_mapping.colour_confirmed(tray)),
                "active": feeding == (uid, tid) and pstate in ("printing", "paused"),
                "brand": None,   # Bambu reports a product line ("Bambu PLA Basic"), not a maker field
                "spool_id": _tray_uuid(tray),
                # Bambu's code for the reel's product (GFA00 = Bambu PLA Basic): what the H3C slice picks its filament
                # preset by (slicer/bambu_cli.choose_filament). None when the tray did not say.
                "filament_id": (str(tray.get("tray_info_idx")).strip() or None) if tray.get("tray_info_idx") else None,
                # Is `colour_hex` EVIDENCE? Only for a reel the printer read by its tag (bambu_mapping module note).
                "colour_confirmed": bambu_mapping.colour_confirmed(tray),
                # The reel size the tray reports (None for "0"): the FULL weight when the customer taps how full it is.
                "tray_weight_g": bambu_mapping.tray_weight_g(tray),
                **({"source": "vir_slot", "unverified": True} if from_virtual else {}),
                **_colour_flags(state, slot, model_key, active_print, in_use),
            })
    vt = state.get("vt_tray") or {}
    if vt.get("tray_type"):
        materials.append({"slot": 254, "label": bambu_mapping.EXTERNAL_SPOOL_LABEL,
                          "tool": 0 if not tools else None, "colour_hex": _rgb(vt.get("tray_color")),
                          "type": vt["tray_type"], "name": vt.get("tray_sub_brands") or vt["tray_type"],
                          "remaining_pct": None, "remaining_known": False,
                          "active": tray_now == "254" and pstate in ("printing", "paused"),
                          "brand": None, "spool_id": _tray_uuid(vt),
                          "colour_confirmed": bambu_mapping.colour_confirmed(vt),
                          "tray_weight_g": bambu_mapping.tray_weight_g(vt),
                          **_colour_flags(state, 254, model_key, active_print, in_use)})

    job = None
    fname = state.get("subtask_name") or state.get("gcode_file") or ""
    if fname and pstate in ("printing", "paused", "complete", "cancelled", "error"):
        pct = state.get("mc_percent")
        progress = max(0.0, min(1.0, (pct or 0) / 100.0))
        if pstate == "complete":
            progress = 1.0
        remaining_min = state.get("mc_remaining_time")
        eta_at = None
        eta_str = None
        if pstate in ("printing", "paused") and isinstance(remaining_min, (int, float)):
            eta_at = iso(now + timedelta(minutes=remaining_min))
            eta_str = fmt_eta(now + timedelta(minutes=remaining_min))
        stage, stage_kind = stage_from_state(state, pstate)
        active_job = pstate in ("printing", "paused")
        job = {
            "file": fname,
            # When THIS hub run first saw the job. The manager replaces it with the ledger's true start after a restart
            # (`Manager.job_origin`), and keeps `elapsed_s` in step with whatever it settles on.
            "started_at": iso(job_started_at) if job_started_at else None,
            "progress": round(progress, 4),
            "layer": int(state.get("layer_num") or 0),
            "total_layers": int(state.get("total_layer_num") or 0),
            "eta_at": eta_at,
            # The printer's own estimate, which we have no way to second-guess -- so 0.7 as the base, then raised
            # by how little time is left. That raise is the fix for a print five minutes from done still reading
            # "Fairly sure": the flat 0.7 never moved from the first layer to the last. See `eta_confidence`.
            "eta_confidence": eta_confidence(progress, round(remaining_min * 60) if eta_at else None,
                                             0.7) if eta_at else 0.0,
            "thumbnail_url": None,
            "plastic_g": None,
            "tools_used": tools_used(state, tools, materials),
            # Bambu reports none, so it is worked out from started_at, and only while the print is live: a finished
            # job's elapsed time is fixed at its end by the manager (`_stop_elapsed_at_end`), which needs it None here.
            "elapsed_s": max(0, round((now - job_started_at).total_seconds())) if job_started_at and active_job else None,
            "stage": stage,
            # Why the printer stopped, when its own stage says so: runout / door / user / error. The hub's pause
            # reasoning (`job.paused.kind`) reads this; None when the stage does not say (or the print is not paused).
            "stage_pause_kind": stage_kind,
            "remaining_s": round(remaining_min * 60) if eta_at else None,
            "eta_method": "gcode" if eta_at else None,   # the printer's own estimate from the sliced file
            "eta_str": eta_str,
            # Which tray each of the job's filaments is ACTUALLY on, as the printer reports it (`print.mapping`).
            "tray_mapping": bambu_mapping.job_tray_mapping(state),
        }
    out = {"state": pstate, "job": job, "temps": temps, "materials": materials, "alerts": alerts,
           "extra": {"speed_level": state.get("spd_lvl"), "wifi": state.get("wifi_signal"),
                     "lights": state.get("lights_report")}}
    if tools is not None:
        out["tools"] = tools     # HUB-API-EXTENSIONS "Per-tool status (multi-tool Bambu)"; absent on one-nozzle printers
    out.update(parse_extras(state))
    units = bambu_mapping.ams_units(state, ams_accepted)
    if units is not None:
        for unit in units:
            # Wave 3 (b): the amber "damp" flag, from the one threshold table (ams_dry), for the reels loaded now.
            unit["damp"] = ams_dry.unit_damp(unit, materials)
        out["ams_units"] = units
    return out


#: How a print error reads when the printer never got as far as printing (it refused the file at the start).
NOT_STARTED_LEAD = "Didn't start: the printer rejected the file."

#: The state keys that describe ONE print and are not re-sent when a reprint has the same value.
PRINT_SCOPED_KEYS = ("total_layer_num", "layer_num")
_INACTIVE = (None, "IDLE", "INIT", "FINISH", "FAILED")


def begins_a_print(before: Any, after: Any) -> bool:
    """Does this `gcode_state` change start a new print? Pure. `None` before means the hub has no earlier state
    (it just connected, possibly mid-print), which is not a start and must not erase what the first report says."""
    return before in _INACTIVE[1:] and after in ("PREPARE", "RUNNING", "SLICING")


def firmware_from_version_report(info: dict[str, Any]) -> str | None:
    """The printer firmware version from a `get_version` reply, or None. Pure.

    ARRIVES ONLY WHEN ASKED. The `pushall` status payload has no firmware field at all (measured on a Bambu A1:
    60-odd keys, none a version), which is why `firmware_version` was empty on every A1 attempt. The version comes from
    `{"info": {"command": "get_version"}}`, a read request, whose reply lists one entry per module. `ota` is the one
    Bambu Studio and the printer's own screen call "firmware" (A1: `01.08.01.00`); `mc`, `th`, `esp32` and the AMS are
    components and are not the answer to "which firmware"."""
    if not isinstance(info, dict) or info.get("result") not in (None, "success"):
        return None
    for mod in info.get("module") or []:
        if isinstance(mod, dict) and mod.get("name") == "ota":
            v = mod.get("sw_ver")
            return v.strip() if isinstance(v, str) and v.strip() else None
    return None


def _tray_uuid(tray: dict[str, Any]) -> str | None:
    """The spool's own id from its RFID tag (`tray_uuid`), or None. All zeros is the printer's way of saying "no
    tag" (a third-party spool), which has no identity to record."""
    u = tray.get("tray_uuid")
    if not isinstance(u, str) or not u.strip("0 "):
        return None
    return u


def nozzle_from_state(state: dict[str, Any]) -> dict[str, Any]:
    """Merged Bambu `print` state -> `{"diameter_mm", "type"}` exactly as the printer reports them, None for what
    it does not. Raises Unsupported when it reports neither (older firmware). Pure."""
    d = state.get("nozzle_diameter")
    try:
        d = float(d)
        d = d if math.isfinite(d) and d > 0 else None
    except (TypeError, ValueError):
        d = None
    t = state.get("nozzle_type")
    t = t.strip() if isinstance(t, str) and t.strip() else None
    if d is None and t is None:
        raise Unsupported("nozzle", "This printer's firmware does not report the nozzle fitted.")
    return {"diameter_mm": d, "type": t}


def _gear_pct(v: Any) -> int | None:
    """Bambu reports fan speed as a 0-15 gear, usually as a string."""
    try:
        return max(0, min(100, round(float(v) / 15 * 100)))
    except (TypeError, ValueError):
        return None


def parse_extras(state: dict[str, Any]) -> dict[str, Any]:
    """Extra Printer fields (HUB-API-EXTENSIONS section 1): speed level label, speed factor, fans."""
    out: dict[str, Any] = {}
    lvl = state.get("spd_lvl")
    if lvl in SPEED_LABELS:
        out["speed_level"] = SPEED_LABELS[lvl]
    mag = state.get("spd_mag")
    if isinstance(mag, (int, float)):
        out["speed_factor"] = round(mag / 100, 3)
    # The chamber light as the printer reports it (`lights_report`, the node `ledctrl` drives). Flashing counts as on.
    for node in state.get("lights_report") or []:
        if isinstance(node, dict) and node.get("node") == "chamber_light" and isinstance(node.get("mode"), str):
            out["light_on"] = node["mode"] != "off"
            break
    fans = []
    for name, label, key, ctl in (("part", "Part cooling", "cooling_fan_speed", True),
                                  ("aux", "Auxiliary", "big_fan1_speed", True),
                                  ("chamber", "Chamber", "big_fan2_speed", True),
                                  ("heatbreak", "Hotend", "heatbreak_fan_speed", False)):
        pct = _gear_pct(state.get(key))
        if pct is not None:
            fans.append({"name": name, "label": label, "pct": pct, "controllable": ctl})
    if fans:
        out["fans"] = fans
    return out


_LIST_RE = re.compile(r"^(?P<perm>[-dl][rwxsStT-]{9})\s+\d+\s+\S+\s+\S+\s+(?P<size>\d+)\s+"
                      r"(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<when>\d{1,2}:\d{2}|\d{4})\s+(?P<name>.+)$")
_MONTHS = {m: i for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"), 1)}


def ftp_job_path(path: Any) -> str:
    """A job file path as `list_files` names it (`/cache/x.3mf`, `/x.gcode`), checked. Pure; raises BadArgs."""
    p = str(path or "")
    folder, _, name = p.rpartition("/")
    if (folder or "/") not in FTP_DIRS or not name or name in (".", "..") or "\\" in p \
            or not name.lower().endswith(JOB_SUFFIXES) or any(ord(c) < 32 for c in p):
        raise BadArgs("bad file name", "Pick a file from the printer's file list.")
    return p


def parse_ftp_list(lines: list[str], folder: str, now: datetime) -> list[dict[str, Any]]:
    """Unix-style FTP LIST lines -> [{path, name, size, modified}], job files only. Pure."""
    out = []
    for ln in lines:
        m = _LIST_RE.match(ln.strip())
        if not m or m["perm"][0] != "-" or not m["name"].lower().endswith(JOB_SUFFIXES):
            continue
        mon, day = _MONTHS.get(m["mon"]), int(m["day"])
        if not mon:
            continue
        try:
            if ":" in m["when"]:     # no year given: it is the most recent such date, so never in the future
                hh, mm = map(int, m["when"].split(":"))
                dt = datetime(now.year, mon, day, hh, mm, tzinfo=timezone.utc)
                if dt > now + timedelta(days=1):
                    dt = dt.replace(year=now.year - 1)
            else:
                dt = datetime(int(m["when"]), mon, day, tzinfo=timezone.utc)
        except ValueError:
            continue
        path = (folder.rstrip("/") + "/" + m["name"]) if folder != "/" else "/" + m["name"]
        out.append({"path": path, "name": m["name"], "size": int(m["size"]), "modified": iso(dt)})
    return sorted(out, key=lambda r: r["modified"], reverse=True)


#: HAS A PRINT EVER BEEN STARTED ON A BAMBU FROM THIS HUB? No. This is the one line that changes
#: when one has, and `capabilities` reads it rather than carrying a hardcoded absence.
#:
#: Everything `start` needs is implemented and the half that can be proven without committing the user's
#: machine to two hours of motion IS proven: a real PrinterPilot slice of a 20 mm cube was wrapped, sent to the
#: real A1 over FTPS, and the printer's own `SIZE` agreed with the bytes sent. What is NOT proven is the
#: `project_file` publish -- the field set comes from the printer's own `.bbl` task records and the scheme from
#: `UPLOAD_URL_PREFIX` above, and neither is the printer saying yes.
#:
#: So the capability stays undeclared, which leaves the row off the screen exactly as it is today and regresses
#: nothing. The alternative is worse in a specific way that has already happened here: declare it, the user
#: taps Send, the file arrives and the start is refused, and he meets a broken feature he was told worked --
#: fourteen tests and two reviews once passed a U1 payload the firmware rejected
#: (a stub that accepts what the device refuses proves nothing).
#:
#: Flipping this to True without firing a real start is the whole mistake. `test_bambu_send.py`
#: holds the constant and the capability list together in both directions, so the flip cannot be
#: half-done, but no test can tell whether the print actually ran.
#:
#: HOW TO FIRE THE FIRST REAL START, written down because otherwise this constant stays False for good
#: (independent review: with the capability withheld, nothing in the app can reach the start, so proving it
#: means a local edit with no procedure, which is how working code rots). The route is deliberately a human one
#: -- an agent does not do this unprompted, because it moves a heated nozzle in the user's house:
#:
#:   2. Printer genuinely idle: `print_stats`-equivalent here is `gcode_state` IDLE or FINISH with
#:      `print_type` "idle". PAUSE with a live `subtask_name` is NOT idle.
#:   3. Smallest real thing, not a contrived one: a 20 mm cube is about 20 minutes and 4 g.
#:   4. Flip this constant locally, send through the queue, and WATCH THE MQTT REPORT. A rejected
#:      `project_file` does NOT raise -- `send()` only reports that the publish left the hub (see
#:      `UPLOAD_URL_PREFIX`), so the printer's answer arrives asynchronously as `print_error` and a
#:      `gcode_state` that never leaves IDLE.
#:   5. If it runs: commit the flip, delete
#:      `test_bambu_send.py::test_no_print_has_been_started_on_a_bambu_from_this_hub`, and name the
#:      printer and the file in the commit message.
#:   6. If it is refused: the first thing to try is the `url` scheme, per `UPLOAD_URL_PREFIX`.
START_FIRED_ON_HARDWARE = False

#: MODELS WHOSE START IS SWITCHED ON BEFORE ANY HUB START HAS RUN ON THEM, each by the user's own decision. This is the
#: `SKIP_ENABLED` precedent, scoped to one model: a decision to try it, not a proof it works.
#:
#: The H3C `START_FIRED_ON_HARDWARE` stays False because it is still true that no hub start has run on a Bambu, and the A1
#: stays as it was. What makes switching it on for the H3C acceptable is that a refusal is no longer silent: `_send_and_hear`
#: reports the printer's own failed reply (or the signature HMS) as `rejected`, and the executor turns that into an error the
#: app shows, so a refused start reads as refused rather than as "Sent". The first real start is run supervised; record its
#: outcome in `docs/HUB-API-EXTENSIONS.md` §8 when it has.
#:
#: The printer can still withhold it: an H3C not in LAN Only + Developer Mode refuses every unsigned control command
#: (`MQTT_SIGNATURE_REQUIRED_BIT`), so `capabilities` drops `start` there and `start_withheld` says why.
START_ENABLED_MODELS = frozenset({"h3c"})

#: SKIP ONE OBJECT ON A BAMBU. `build_message("exclude_object", {"names": [...]})` builds the
#: `skip_objects` request -- `{"print": {"command": "skip_objects", "obj_list": [ids], "sequence_id": ...}}` -- in the
#: shape Bambu Studio itself sends (`MachineObject::command_task_partskip`, bambulab/BambuStudio
#: src/slic3r/GUI/DeviceManager.cpp) and OpenBambuAPI documents (`print.skip_objects`; the printer then reports the
#: skipped ids in `print.s_obj`). The ids are the plate's label ids, which `print_objects` serves as each object's `name`.
#:
#: SWITCHED ON BY THE USER ("enable and I'll try it next time it's needed"). IT HAS STILL NEVER BEEN SENT TO A PRINTER, so this
#: is a decision to try it, not a proof it works. What IS proven: the hub's own A1 slices carry the label ids (a real Orca
#: 2.4.2 A1 slice, read back), and the package the hub wraps names them in `slice_info.config` and `plate_1.json` in Bambu
#: Studio's shape. What is NOT: that the A1's firmware accepts that package's object list and skips on this request. So `send`
#: does not take "published" for "done": it waits for the printer's own `s_obj` to list the ids and reports ACCEPTED only then.
#: A printer refusal is REJECTED, a printer that stays silent or does not list them is NO_EFFECT, and the executor turns both
#: into a plain error and records the outcome in the audit log and the print's command timeline (`Executor.execute`). The first
#: such record on the real A1 is the first proof either way.
SKIP_ENABLED = True

#: How long `send` waits for the printer to list a skipped object in `s_obj` before it says "no effect". The A1
#: publishes a delta within a second or two of a command; this is generous and still short of any request timeout.
SKIP_CONFIRM_WAIT_S = 8.0
SKIP_POLL_S = 0.25

#: SIGNED COMMANDS (Bambu "Authorization Control"). Newer Bambu firmware accepts a CONTROL command on the LAN only if
#: it is signed by one of Bambu's own apps (Studio, Handy, Bambu Connect); anything else is refused with HMS 0500_0500_0001_0007
#: "MQTT Command verification failed". Reads (pushall, get_version, FTPS, the camera) are not affected. The printer SAYS whether
#: it enforces this: bit 0x20000000 of the hex `fun` field in its own status. A Bambu H3C (firmware 01.01.03.00) reports `fun`
#: 10021FD1BB0F9CB7 / 14021FD1BB0F9CB7 -- bit set -- and refused a speed change; a Bambu A1 reports no
#: `fun` at all and accepts the same command. The bit clears when the printer is put in LAN Only mode with Developer Mode on
#: (ha-bambulab `Print_Fun_Values.MQTT_SIGNATURE_REQUIRED`, whose own captures show 3EC1AFFF9CFF -> 3EC18FFF9CFF when Developer
#: Mode is switched on), and then the controls come back on their own because `capabilities` reads the live flag. ONLY `fun` is
#: read, not `flag3`: ha-bambulab falls back to flag3 bit 0x10 when `fun` is absent, but a Bambu A1 fixture has that bit set
#: (flag3 221855) and the A1 demonstrably accepts unsigned commands, so it would hide working controls. Signing commands
#: ourselves would mean using Bambu's private key, which this hub never does.
#:
#: `fun` IS NOT THE WHOLE STORY: A REFUSAL OF OUR OWN COMMAND IS EVIDENCE TOO. A Bambu A1 on firmware 01.08.01.00
#: sends no `fun` at all, offered every control, and at 13:09 GMT refused a skip_objects request from the hub with this same HMS,
#: mid-print, with the print carrying on fine. So a refusal that is PROVABLY OURS -- a reply carrying `VERIFY_FAILED_ERR_CODE`
#: and the sequence id the hub sent, or the HMS appearing (absent at publish) inside our own command's reply window -- is
#: remembered (`_learn_signed`, persisted in `SIGNED_LEARNED_FILE`). Another client's broadcast reply, a "verif" word on its own,
#: and an HMS already showing are never evidence.
#:
#: WHAT IT WITHHOLDS IS `LEARNED_WITHHELD_CAPS`, AND NEVER STOP, PAUSE OR RESUME (decision, after review): a Stop the printer
#: then refuses costs one clear message; a Stop hidden during a spaghetti print costs the print. The printer-declared `fun` bit
#: keeps its own, older rule (`SIGNED_CONTROL_CAPS`).
#:
#: THE WAY BACK: the memory expires after `LEARNED_TTL_S` and is re-learned only from a fresh refusal of OUR command;
#: `forget_signed_refusal` (POST /v1/printers/{id}/controls/retry) drops it at once; and it is dropped when `fun`
#: changes to a value without the bit, when the firmware changes (recorded when `get_version` arrives if it was not
#: known at learn time), or when our own command is answered "success".
MQTT_SIGNATURE_REQUIRED_BIT = 0x20000000
#: The printer's reply code for an unsigned command it refused (seen with reason "mqtt message verify failed").
VERIFY_FAILED_ERR_CODE = "84033543"
#: Per-printer memory of a refusal, in the hub's data folder: {printer id: {since, evidence, firmware, fun}}.
SIGNED_LEARNED_FILE = "bambu_signed_commands.json"
#: What a refusal is called in the result `send` returns and in the audit log (`refusal`).
REFUSAL_SIGNED_ONLY = "signed_commands_only"
#: How long a learned refusal is believed without a fresh one. Long enough to cover the print it happened in.
LEARNED_TTL_S = 12 * 3600
#: Every capability whose action is an MQTT control command, so withheld while the printer's `fun` bit demands
#: signatures.
SIGNED_CONTROL_CAPS = frozenset({"pause", "resume", "stop", "speed", "fans", "temps", "light", "gcode_console",
                                 "start", "skip_objects", "set_slot_colour"})
#: What a LEARNED refusal withholds: the controls whose refusal costs nothing, never stop / pause / resume.
LEARNED_WITHHELD_CAPS = SIGNED_CONTROL_CAPS - {"pause", "resume", "stop"}
#: The HMS the printer raises when it refuses an unsigned command, as (attr, code).
VERIFY_FAILED_HMS = (0x05000500, 0x00010007)
#: How long `send` waits for the printer's own reply to a command before reporting it sent without one. A reply that
#: says "success" ends the wait at once; a refusal is reported as one instead of "Sent".
COMMAND_REPLY_WAIT_S = 2.0
COMMAND_REPLY_POLL_S = 0.1
DEVELOPER_MODE_FIX = ("This printer only takes control commands from Bambu's own apps. To control it from "
                      "PrinterPilot, turn on LAN Only mode and then Developer Mode in the printer's network settings "
                      "(that switches off Bambu Handy and cloud printing for it). Until then, use the printer's "
                      "screen or Bambu Handy.")


def signature_required(fun: Any) -> bool:
    """True when the printer's `fun` field says it refuses unsigned control commands. Absent or unreadable: False."""
    if not isinstance(fun, str) or not fun.strip():
        return False
    try:
        return bool(int(fun.strip(), 16) & MQTT_SIGNATURE_REQUIRED_BIT)
    except ValueError:
        return False


def _reply_failed(reply: dict[str, Any] | None) -> bool:
    return str((reply or {}).get("result") or "").lower() in ("fail", "failed", "error")


def _is_verify_failure(reply: dict[str, Any] | None) -> bool:
    r = reply or {}
    return "verif" in str(r.get("reason") or "").lower() or str(r.get("err_code") or "") == VERIFY_FAILED_ERR_CODE


def _is_verify_code(reply: dict[str, Any] | None) -> bool:
    """The printer's own refusal CODE. The only reply shape a refusal is learned from (a "verif" word is not)."""
    return str((reply or {}).get("err_code") or "") == VERIFY_FAILED_ERR_CODE


def _has_verify_hms(hms: Any) -> bool:
    for h in hms or []:
        try:
            if (int(h.get("attr", 0)), int(h.get("code", 0))) == VERIFY_FAILED_HMS:
                return True
        except (TypeError, ValueError, AttributeError):
            continue
    return False


_LEARNED_LOCK = threading.Lock()     # one file for every Bambu printer on this hub


def _learned_path() -> Path:
    from .. import paths
    return paths.data_dir() / SIGNED_LEARNED_FILE


def _read_learned() -> dict[str, Any]:
    """The whole memory file. A CORRUPT file is moved aside (never silently overwritten, so the other printers'
    entries can still be recovered from it by hand) and logged as an error; the memory then starts empty."""
    p = _learned_path()
    try:
        doc = json.loads(p.read_text())
    except FileNotFoundError:
        return {}
    except OSError as e:
        log.error("cannot read %s (%s); treating no Bambu printer as known to refuse unsigned commands", p, e)
        return {}
    except ValueError as e:
        aside = p.with_name(f"{p.name}.corrupt-{int(time.time())}")
        try:
            p.replace(aside)
            log.error("%s is not valid JSON (%s): moved it to %s and started an empty memory", p, e, aside)
        except OSError as e2:
            log.error("%s is not valid JSON (%s) and could not be moved aside (%s)", p, e, e2)
        return {}
    if not isinstance(doc, dict):
        log.error("%s does not hold an object; ignoring it", p)
        return {}
    return doc


def load_learned_signed(printer_id: str) -> dict[str, Any] | None:
    """This printer's remembered refusal, or None."""
    with _LEARNED_LOCK:
        entry = _read_learned().get(printer_id)
    return entry if isinstance(entry, dict) else None


def save_learned_signed(printer_id: str, entry: dict[str, Any] | None) -> None:
    """Write (or, with None, drop) this printer's remembered refusal. Written to a temp file and renamed, so a crash
    mid-write cannot leave a half file. An OSError is logged and not raised: the in-memory flag still holds this run."""
    with _LEARNED_LOCK:
        doc = _read_learned()
        if entry is None:
            if printer_id not in doc:
                return
            doc.pop(printer_id, None)
        else:
            doc[printer_id] = entry
        p = _learned_path()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, indent=1, sort_keys=True))
            tmp.replace(p)
        except OSError as e:
            log.error("cannot save %s: %s (the refusal is remembered only until the hub restarts)", p, e)

#: Bed sizes for the object map's frame, in mm, by model (Bambu Lab's published build volumes). An unknown model is
#: framed on its objects instead (`objects_map`).
BED_MM = {"a1": (256.0, 256.0), "a1 mini": (180.0, 180.0), "p1s": (256.0, 256.0), "p1p": (256.0, 256.0),
          "x1": (256.0, 256.0), "x1c": (256.0, 256.0), "x1e": (256.0, 256.0),
          "h3c": (330.0, 320.0)}   # Bambu Studio 02.09.01.70, Bambu Lab H3C 0.4 nozzle.json printable_area


def bed_for(model: str) -> tuple[float, float] | None:
    m = (model or "").strip().lower()
    for prefix in ("bambu lab ", "bambulab "):
        if m.startswith(prefix):
            m = m[len(prefix):]
    return BED_MM.get(m)


def objects_map(objects: list[Any], state: dict[str, Any], model: str = "") -> dict[str, Any]:
    """The Moonraker objects response shape (`moonraker.map_objects`) for a Bambu plate: each object's `name` is its
    label id as a string (what `skip_objects` takes back), with `label`/`number`, a CENTER and a rectangle POLYGON
    from its footprint, and `excluded` from the printer's own `s_obj`. `current_object` is always None: the A1 does
    not report which object it is on. Pure."""
    from ..object_names import annotate
    skipped = {str(i) for i in (state.get("s_obj") or []) if isinstance(i, (int, str))}
    rows = []
    for o in objects:
        row: dict[str, Any] = {"name": str(o.id), "object_name": o.name, "center": [], "polygon": []}
        if o.bbox:
            x0, y0, x1, y1 = o.bbox
            row["center"] = [round((x0 + x1) / 2, 3), round((y0 + y1) / 2, 3)]
            row["polygon"] = [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
        rows.append(row)
    # Labels come from the OBJECT's name, not the id the printer needs.
    labelled = annotate(({**r, "name": r["object_name"]} for r in rows),
                        fallback=str(state.get("subtask_name") or ""))
    for r, lab in zip(rows, labelled):
        r["label"], r["number"] = lab["label"], lab["number"]
    bed = bed_for(model)
    if bed is None:                    # an unknown model: frame the map on the objects, never on a guessed plate
        boxes = [r["polygon"][2] for r in rows if r["polygon"]]
        bed = (max((b[0] for b in boxes), default=0.0) + 10.0, max((b[1] for b in boxes), default=0.0) + 10.0)
    return {"bed": {"width": bed[0], "height": bed[1]},
            "current_object": None,
            "excluded": sorted((n for n in skipped if any(r["name"] == n for r in rows)), key=int),
            "objects": rows,
            # A Bambu cannot address more than 64 (slicer.object_labels.BAMBU_MAX_SKIPPABLE), and the skip itself
            # is switched on (SKIP_ENABLED) but not yet proven on this machine's firmware.
            "skippable": bool(SKIP_ENABLED and 1 < len(rows) <= BAMBU_MAX_SKIPPABLE)}


def ams_slots(state: dict[str, Any]) -> list[int]:
    """Which AMS slots hold filament, lowest first, read off the printer's own report. Pure.

    A slot counts as loaded when it names a `tray_type`, which is the same test `parse_status` uses
    to skip an empty one. Slot numbering is `unit * 4 + tray`, also as `parse_status` has it.
    """
    out: list[int] = []
    for unit in (state.get("ams") or {}).get("ams", []) or []:
        try:
            uid = int(unit.get("id", 0))
        except (TypeError, ValueError):
            continue
        for tray in unit.get("tray", []) or []:
            if not tray.get("tray_type"):
                continue
            try:
                out.append(uid * 4 + int(tray.get("id", 0)))
            except (TypeError, ValueError):
                continue
    return sorted(out)


def ams_choice(state: dict[str, Any]) -> tuple[bool, list[int]]:
    """`(use_ams, ams_mapping)` for a SINGLE-filament plate, from the printer's own AMS report. Pure.

    `ams_mapping` is indexed by the FILE's filament and holds the printer's slot number, which is how the
    user's own prints read: `/cache/1_0.2mm layer, 2 walls, 15% infill.bbl` records `"ams mapping": [-1, 1]`
    for a two-filament plate and `[1, 0, 2, 2]` for a four-filament one. A one-filament plate therefore gets a
    one-element list.

    WHICH SLOT. The one already at the hotend (`tray_now`), when it holds filament -- that is the
    choice that needs no filament change, and on this machine it is slot 2. Otherwise the lowest
    loaded slot. The alternative, picking by colour, is what `colour_match.propose` is for and is
    deliberately not done here: it is only meaningful for a plate with more than one filament, and
    `bambu_3mf.wrap` refuses those rather than guess.

    NO AMS, OR AN EMPTY ONE, means `(False, [])` -- Bambu's way of saying "the external spool". On the user's
    A1 today that would be wrong in a way worth naming: the AMS holds four reels and `vt_tray` is empty, so
    the external holder has nothing in it. The read above is why the answer is taken from the machine rather
    than defaulted: a hardcoded `use_ams: False` would have sent his print to an empty spool holder.

    `vt_tray` IS NOT CONSULTED, and that is not an oversight (raised in review). `use_ams` is a boolean with
    no third state, so "the AMS is empty and so is the external spool" and "there is no AMS and the spool is
    loaded" have the SAME only-possible answer. Reading `vt_tray` could therefore change no return value -- it
    could only turn this function into a refusal, which is the next paragraph.

    THE FILAMENT TYPE IS DELIBERATELY NOT MATCHED. Review also asked for a refusal when the slot's `tray_type`
    differs from the plate's -- a PETG slice going out on whatever PLA reel is at the hotend. It is a fair
    worry and it is already ANSWERED, against us. `preflight.py`'s header carries that ruling and spells out
    the reasoning (the customer changes spools between queueing and printing) and the boundary -- a type check
    is "a fair check at the moment a print STARTS", and `tool_map` firing there on an unstated head mapping
    explicitly "does not reopen this one... never on 'the colour loaded is not the colour asked for', which
    stays the user's call". Adding the refusal here would overrule him in the one place he has already ruled.
    What is owed instead is VISIBILITY, and the command form carries it: `BAMBU_PROJECT_FILE FILE=x AMS=2`
    names the slot in the audit record and on the card, so the choice is on the record rather than silent.
    Reopening this is a decision to put to him, not a fix to apply.
    """
    slots = ams_slots(state)
    if not slots:
        return False, []
    now = str((state.get("ams") or {}).get("tray_now", "255"))
    for s in slots:
        if str(s) == now:
            return True, [s]
    return True, [slots[0]]


def project_file_payload(name: str, *, use_ams: bool, ams_mapping: list[int],
                         url_prefix: str = UPLOAD_URL_PREFIX) -> dict[str, Any]:
    """The MQTT body that starts a print of `name` from the printer's own `/cache`. Pure.

    THE FIELD SET IS THE PRINTER'S, NOT A WIKI'S. Every flag below appears in the task records the A1
    writes for itself, read over FTPS -- `/cache/1_0.2mm layer, 2 walls, 15% infill.bbl` carries
    `timelapse`, `bed_leveling`, `flow_cali`, `vibration_cali`, `layer_inspect`, `use ams`, `ams
    mapping`, `xy_mech_mode_sweep`, `auto_recovery` and `manual_color_change`, and nothing else. The
    VALUES here are the ones that file recorded for the user's own prints, so a print started from the
    hub calibrates the way his prints already do rather than the way this function's author would have
    picked. The `.bbl` spells its keys with spaces because that is the printer's own serialisation of
    them; the MQTT request uses the underscored names, as the rest of this file's commands do.

    `subtask_name` is the file name without the `.gcode.3mf` suffix, which is how the printer's own
    records read it. `task_id`/`subtask_id`/`project_id`/`profile_id` are all "0": that is what a
    LAN-started print carries, and `print_identity.bambu_identity` already treats task_id "0" as
    "no cloud identity at all" on the way back in.
    """
    stem = name
    for suffix in (".gcode.3mf", ".3mf", ".gcode"):
        if stem.lower().endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    return {"print": {
        "sequence_id": "0", "command": "project_file",
        "param": bambu_3mf.PLATE_GCODE,
        "url": url_prefix + name,
        "subtask_name": stem,
        "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0",
        "use_ams": use_ams, "ams_mapping": ams_mapping,
        "timelapse": False, "bed_leveling": True, "flow_cali": True, "vibration_cali": False,
        "layer_inspect": True, "xy_mech_mode_sweep": False, "auto_recovery": True,
        "manual_color_change": False,
    }}


def skip_objects_payload(names: Any) -> dict[str, Any]:
    """The `skip_objects` request for these objects. `names` are what `print_objects` serves as each object's `name`:
    its label id, as text. Pure; refuses anything that is not a short list of ids."""
    if not isinstance(names, list) or not names or len(names) > BAMBU_MAX_SKIPPABLE:
        raise BadArgs(f"names must be a list of up to {BAMBU_MAX_SKIPPABLE} object ids", "Pick the objects to skip.")
    ids: list[int] = []
    for n in names:
        if isinstance(n, bool) or not re.fullmatch(r"\d{1,9}", str(n).strip()):
            raise BadArgs("an object id is not a number", "Pick the object from the list.")
        if int(n) not in ids:
            ids.append(int(n))
    return {"print": {"sequence_id": "0", "command": "skip_objects", "obj_list": ids}}


def _job_stem(name: str) -> str:
    """A job name with EVERY trailing job suffix stripped (`x.gcode.3mf` -> `x`), never to nothing."""
    while True:
        lowered = name.lower()
        for suffix in (".3mf", ".gcode"):
            if lowered.endswith(suffix) and len(name) > len(suffix):
                name = name[: -len(suffix)]
                break
        else:
            return name


def tools_view(path: str, filaments: list[dict[str, Any]] | None, chosen: dict[Any, Any],
               trays: list[dict[str, Any]], meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """`files/tools` for a multi-tool Bambu. Pure. `heads[]` are the loaded trays (`head` = tray `slot`, which is what a
    start's `trays` names); `tools[]` one row per filament the file uses, each with a SUGGESTED tray: the one chosen when
    it was sliced while that is still the right colour, else the nearest colour, one-to-one
    (`bambu_mapping.suggest_trays`). A colour nothing loaded matches is `missing`, and `missing_sentence` says which in
    words. A file with no slice record has no rows and says why in `note`. `meta` is the project's `slice_info` plate
    metadata, for `time_s` and `grams`."""
    from . import bambu_mapping as bm
    from .. import colour_names
    heads = [{"head": t["slot"], "colour_hex": t["colour_hex"], "type": t["type"], "name": t["name"], "empty": False,
              "tool": t["tool"], "ams_kind": t["ams_kind"], "addressable": t["mapping_id"] is not None,
              "colour_name": colour_names.colour_name(t["colour_hex"]) if t["colour_hex"] else None,
              "colour_confirmed": t.get("colour_confirmed", True)} for t in trays]
    out: dict[str, Any] = {"file": path, "needs_mapping": True, "head_count": len(heads), "heads": heads,
                           "mapping_kind": "bambu_trays", "tools": [], "missing_colours": [], "missing_sentence": None,
                           "time_s": None, "grams": None, "bed_c": None,
                           "colours_confirmed": all(t.get("colour_confirmed", True) for t in trays)}
    meta = meta or {}
    pred = bm._int(meta.get("prediction"))
    out["time_s"] = pred if pred and pred > 0 else None
    if filaments is None:
        out.update(tool_count=None, note="PrinterPilot did not slice this file for this printer, so it cannot say which "
                                         "tray each colour should come from.")
        return out
    rows = [f for f in sorted(filaments, key=lambda r: r["id"]) if bm.used(f)]
    out["tool_count"] = len(filaments)
    try:
        weight = float(meta.get("weight")) if meta.get("weight") not in (None, "") else None
    except (TypeError, ValueError):
        weight = None
    grams = [f.get("used_g") for f in rows if isinstance(f.get("used_g"), (int, float))]
    out["grams"] = round(weight, 2) if weight and weight > 0 else (round(sum(grams), 2) if grams else None)
    sug = bm.suggest_trays(rows, trays, chosen)
    missing: list[str] = []
    for f in rows:
        s = sug[f["id"]]
        options = []
        for t in trays:
            band = bm.colour_band(f.get("colour_hex"), t["colour_hex"])
            options.append({"head": t["slot"], "colour_band": band,
                            "type_ok": bm.norm_type(t["type"]) == bm.norm_type(f.get("type")),
                            "tool_ok": bm.tool_ok(f, t)})
        name = colour_names.colour_name(f.get("colour_hex"))
        if s["missing"]:
            missing.append(name)
        out["tools"].append({"tool": f["id"] - 1, "filament": f["id"], "needs_colour_hex": f.get("colour_hex"),
                             "needs_colour_name": name, "needs_type": f.get("type"), "grams": f.get("used_g"),
                             "sliced_for_tool": f.get("tool"),
                             "suggested_head": s["head"], "suggestion_basis": s["basis"],
                             "suggestion_match": s["match"], "shares_tray": s["shared"], "missing": s["missing"],
                             "uncertain": s["uncertain"],
                             "heads": options})
    out["missing_colours"] = list(dict.fromkeys(missing))
    # A reel this file could use whose colour is not evidence: say so, rather than a confident "missing" or nothing.
    unsure = [t["label"] for t in trays if t.get("colour_confirmed", True) is False
              and any(bm.pickable(f, t) for f in rows)]
    out["missing_sentence"] = (colour_names.unsure_sentence(unsure) if unsure
                               else colour_names.missing_sentence(out["missing_colours"]))
    return out


class _FtpRangeReader:
    """A seekable, READ-ONLY view of one file on a Bambu's storage: every read is a ``REST`` + ``RETR`` of one block,
    abandoned once the block is in. ``zipfile`` reads the directory at the end and one member's front through it, so a
    60 MB job is identified from a few hundred KB. ``budget`` caps the bytes read in total (OSError past it)."""

    BLOCK = 256 * 1024

    def __init__(self, ftp: Any, path: str, size: int, budget: int, end_transfer: Callable[[Any, Any], None]):
        self.ftp, self.path, self.size, self.budget = ftp, path, int(size), budget
        self._end = end_transfer
        self.pos = 0
        self.spent = 0
        self._blocks: dict[int, bytes] = {}

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    @property
    def closed(self) -> bool:
        return False

    def close(self) -> None:
        pass

    def flush(self) -> None:
        pass

    def tell(self) -> int:
        return self.pos

    def seek(self, off: int, whence: int = 0) -> int:
        self.pos = max(0, off if whence == 0 else self.pos + off if whence == 1 else self.size + off)
        return self.pos

    def _block(self, start: int) -> bytes:
        if start in self._blocks:
            return self._blocks[start]
        want = min(self.BLOCK, self.size - start)
        if self.spent + want > self.budget:
            raise OSError("range read budget spent")
        # BINARY, EVERY TIME. `retrlines` (any LIST) leaves the channel in ASCII, and the H3C's vsftpd answers a REST in
        # ASCII with "550 No support for resume of ASCII transfer" -- measured live: the LIST that finds the candidates
        # had switched the mode back, every layer read failed, and the print never got its picture or copy.
        self.ftp.voidcmd("TYPE I")
        conn = self.ftp.transfercmd("RETR " + self.path, rest=start)
        buf = bytearray()
        try:
            while len(buf) < want:
                chunk = conn.recv(min(65536, want - len(buf)))
                if not chunk:
                    break
                buf += chunk
        finally:
            self._end(self.ftp, conn)
        self.spent += len(buf)
        self._blocks[start] = bytes(buf[:want])
        return self._blocks[start]

    def readinto(self, b: Any) -> int:
        if self.pos >= self.size:
            return 0
        start = self.pos - self.pos % self.BLOCK
        data = self._block(start)[self.pos - start:]
        n = min(len(b), len(data))
        if n == 0:
            return 0
        b[:n] = data[:n]
        self.pos += n
        return n

    def read(self, n: int = -1) -> bytes:
        n = self.size - self.pos if n is None or n < 0 else n
        out = bytearray()
        while len(out) < n and self.pos < self.size:
            buf = bytearray(min(n - len(out), self.BLOCK))
            got = self.readinto(buf)
            if not got:
                break
            out += buf[:got]
        return bytes(out)


class ImplicitFTPS(FTP_TLS):
    """Implicit FTPS (port 990) as Bambu printers require."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._sock = None

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value):
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value, server_hostname=None)
        self._sock = value

    def ntransfercmd(self, cmd, rest=None):
        """Open the data connection, RESUMING the control connection's TLS session.

        MEASURED ON THE H3C: its vsFTPd 3.0.5 runs with ``require_ssl_reuse``, so a data connection that starts a
        fresh TLS session is refused with ``522 SSL connection failed: session reuse required``. Every NLST, LIST and
        RETR failed that way, so the hub never read a single H3C job file (no picture, no title, no copy; 1,137
        retries of one print in the log). The A1 does not insist, and a resumed session is fine there too.

        This used to call ``super().ntransfercmd``, but ``FTP_TLS`` already wraps the socket there (WITHOUT the
        session), so the wrap below never ran. The plain ``FTP`` step is called instead and the wrap is done once,
        here, with the session. PASV is what ``ftplib`` sends on IPv4 (never EPSV) and it connects to the control
        connection's host, not the address the printer advertises, which is what this printer needs as well."""
        conn, size = FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=None, session=self.sock.session)
        return conn, size

    def storbinary(self, cmd, fp, blocksize=8192, callback=None, rest=None):  # type: ignore[override]
        """Upload, WITHOUT the TLS shutdown handshake the standard library does at the end.

        MEASURED ON THE A1, and this is the whole reason the method is here. The inherited
        `FTP_TLS.storbinary` finishes by calling `conn.unwrap()`, which sends a TLS `close_notify` and then
        BLOCKS waiting for the server's. This server never sends one: the transfer itself completes -- a
        51,802-byte file arrived as 51,802 bytes, and the control channel reported `226` -- and then the
        client sat for the full socket timeout and raised `TimeoutError`, so a SUCCESSFUL upload was
        reported to the customer as a lost connection. Worse than a plain failure: the file is on the
        printer and the hub says it is not.

        `retrbinary` is left alone and must be: on a download the server finishes first and does
        send `close_notify` (which is what ends the read loop), so its `unwrap` returns at once. The
        asymmetry is in who speaks last, which is why only this direction needed changing.
        """
        self.voidcmd("TYPE I")
        conn = self.transfercmd(cmd, rest)
        try:
            while buf := fp.read(blocksize):
                conn.sendall(buf)
                if callback:
                    callback(buf)
        finally:
            conn.close()      # deliberately not conn.unwrap(); see above
        return self.voidresp()


class BambuDriver(Driver):
    #: `print_objects` reads the hub's kept copy of the job; the objects route passes it in (server.get_objects).
    OBJECTS_FROM_KEPT_FILE = True

    family = "bambu"
    validated = True
    persistent_camera = True

    def __init__(self, identity, host, options=None):
        super().__init__(identity, host, options)
        self.serial: str = self.options.get("serial", "")
        self._code: str = ""
        self._client = None
        self._lock = threading.Lock()
        self._skip_reply: dict[str, Any] | None = None   # the printer's last answer to a skip_objects request
        # The printer's last answer to each other command, by (kind, command): kind "print" or "system". `send` clears
        # its entry before publishing and reads it after, so a refusal is reported rather than "Sent".
        self._replies: dict[tuple[str, str], dict[str, Any]] = {}
        self._seq = 0      # numbers our own command sequence ids
        # The bed floor on a start: one at a time, and verdicts by (path, size, modification time).
        self._starting = False
        # Bambu Studio projects this hub sent, by the name they were stored under on the printer: what was sliced
        # (filaments, the tool each is on, the trays the customer chose). See `_project_for`.
        self._sent_projects: dict[str, dict[str, Any]] = {}
        self._state: dict[str, Any] = {}
        self._have_full = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_msg = 0.0
        self._connected = False
        self._job_started: dict[str, datetime] = {}
        self._last_pushall = 0.0
        self._repush: asyncio.Task | None = None
        self.last_error: str | None = None
        self._firmware: str | None = None
        self._have_version = asyncio.Event()
        self._new_print_pushall = False
        #: Did the print the hub saw BEGIN ever run? None = the hub did not see it begin (it connected mid-print), which
        #: is never read as "did not start".
        self._ran: bool | None = None
        #: Guards `_learned_signed`, which the paho thread (`_note_message`, `_note_firmware`) and the event loop
        #: (`send`, `capabilities`, the retry route) both touch. LOCK ORDER: `self._lock` is NEVER taken while this is
        #: held (read what is needed from `_state` first, then take this), so the two cannot deadlock. The module's
        #: `_LEARNED_LOCK` (the file) may be taken inside it: it takes no other lock. Re-entrant because
        #: `_learned_active` forgets through `_forget_signed`.
        self._learned_lock = threading.RLock()
        #: A refusal of OUR unsigned command this printer has made, remembered across restarts (see
        #: `MQTT_SIGNATURE_REQUIRED_BIT`): {since, since_epoch, evidence, firmware, fun}, or None.
        self._learned_signed: dict[str, Any] | None = load_learned_signed(self._learned_key())
        #: Is the verify-failed HMS in the printer's list? SEEDED from the first message after a (re)connect, so an HMS
        #: already showing then (left from an earlier refusal, ours or anyone's) is never read as a new one.
        self._verify_hms_up = False
        self._hms_seeded = False
        #: The printer turned our access code down (MQTT refusal 4/5). `_refused_code` is the code it refused, so a
        #: NEW code is tried at once; `_refusals` counts them for the back-off; `_refused_until` is a monotonic time.
        self._refused_code: str | None = None
        self._refusals = 0
        self._refused_until = 0.0
        self._ams_memory: dict[Any, dict[str, Any]] = {}      # humidity spike filter (bambu_mapping.filter_spikes)
        self._ams_accepted: dict[Any, int | None] | None = None
        self._zone_keys_logged = False
        self._bad_messages = 0       # messages that raised inside `_on_message`; logged, never fatal

    def _learned_key(self) -> str:
        return str((getattr(self, "identity", None) or {}).get("id") or self.serial or "")

    def _learn_signed(self, evidence: str) -> None:
        """Remember that this printer refused OUR unsigned command. Callers pass only evidence that is provably ours
        (see `MQTT_SIGNATURE_REQUIRED_BIT`). A fresh refusal restarts the clock. Never raises."""
        with self._lock:
            fun = self._state.get("fun")
        now = datetime.now(timezone.utc)
        entry = {"since": iso(now), "since_epoch": now.timestamp(), "evidence": evidence,
                 "firmware": self._firmware, "fun": fun if isinstance(fun, str) else None}
        with self._learned_lock:      # never with self._lock held (see `_learned_lock`)
            self._learned_signed = entry
            save_learned_signed(self._learned_key(), dict(entry))
        log.warning("%s refused our unsigned command (%s): skip, speed, fans, temperatures, light, console and start "
                    "are withheld for %d h or until it proves otherwise; stop, pause and resume stay",
                    self._learned_key(), evidence, LEARNED_TTL_S // 3600)

    def _forget_signed(self, why: str, only: dict[str, Any] | None = None) -> bool:
        """Drop the learned refusal. With `only`, drop it only if it is still that very entry, so a decision taken
        on a snapshot never wipes a refusal learned in between by the other thread."""
        with self._learned_lock:
            if self._learned_signed is None or (only is not None and self._learned_signed is not only):
                return False
            self._learned_signed = None
            save_learned_signed(self._learned_key(), None)
        log.warning("%s: no longer treated as refusing unsigned commands (%s)", self._learned_key(), why)
        return True

    def forget_signed_refusal(self) -> bool:
        """"Try the controls again": drop the learned refusal now (POST /v1/printers/{id}/controls/retry). Returns
        whether there was one. The printer's own `fun` bit, if set, still withholds the controls."""
        return self._forget_signed("asked to try the controls again")

    def _learned_active(self) -> bool:
        """Whether the learned refusal still holds: not expired (`LEARNED_TTL_S`) and the firmware unchanged."""
        with self._learned_lock:
            learned = self._learned_signed
            if learned is None:
                return False
            since = learned.get("since_epoch")
            if not isinstance(since, (int, float)) or time.time() - since > LEARNED_TTL_S:
                self._forget_signed(f"it was learned more than {LEARNED_TTL_S // 3600} h ago", only=learned)
                return False
            fw = self._firmware
            if learned.get("firmware") and fw and learned.get("firmware") != fw:
                self._forget_signed(f"its firmware changed from {learned.get('firmware')} to {fw}", only=learned)
                return False
            return True

    def _note_firmware(self) -> None:
        """Firmware unknown when the refusal was learned: record it now, so a later firmware change can clear it."""
        with self._learned_lock:
            learned = self._learned_signed
            fw = self._firmware
            if learned is not None and not learned.get("firmware") and fw:
                learned["firmware"] = fw
                save_learned_signed(self._learned_key(), dict(learned))

    def _verify_hms_known_up(self) -> bool:
        """Was the verify HMS showing, as far as the hub knows? Before the first message it is NOT known to be absent,
        so it counts as up: a refusal is learned from the HMS only when it was seen absent first."""
        with self._lock:
            return self._verify_hms_up or not self._hms_seeded

    def _note_message(self) -> None:
        """Called for every status message, outside the state lock. Tracks the verify HMS (seeding it from the first
        message) and forgets a learned refusal that `fun` now disproves. LEARNS NOTHING: a refusal is learned only in
        the send paths, from evidence that is provably our own command's."""
        with self._lock:
            self._verify_hms_up = _has_verify_hms(self._state.get("hms"))
            self._hms_seeded = True
            fun = self._state.get("fun")
        # `self._lock` is released before `_learned_lock` is taken: the two are never held together.
        with self._learned_lock:
            learned = self._learned_signed
            if (learned is not None and isinstance(fun, str) and fun.strip() and fun != learned.get("fun")
                    and not signature_required(fun)):
                try:
                    int(fun.strip(), 16)
                except ValueError:
                    return
                self._forget_signed(f"its fun flag is now {fun}, without the signature bit (Developer Mode)",
                                    only=learned)

    # ---- lifecycle -----------------------------------------------------------------
    async def connect(self, creds: dict[str, Any] | None = None) -> None:
        creds = creds or {}
        self._code = creds.get("access_code", "")
        self.serial = creds.get("serial") or self.serial
        if not self._code or not self.serial:
            raise BadArgs("missing credentials",
                          "Bambu needs the access code and serial number from the printer screen.")
        if (self._refused_code is not None and self._refused_code == self._code
                and time.monotonic() < self._refused_until):
            # It said no to this very code moments ago: do not knock again until the back-off is over. A changed code
            # is never held back.
            raise DriverError(REFUSED_CODE_TEXT, REFUSED_CODE_FIX)
        import paho.mqtt.client as mqtt  # imported lazily so unit tests need no broker

        self._loop = asyncio.get_running_loop()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"printerpilot-{int(time.time())}",
                        protocol=mqtt.MQTTv311)
        c.username_pw_set("bblp", self._code)
        c.tls_set(cert_reqs=ssl.CERT_NONE)
        c.tls_insecure_set(True)
        # Before the access code is sent, on every connection including paho's own reconnects.
        c.on_socket_open = lambda _c, _u, sock: printer_certs.store().note(self.serial, "status", sock)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        self._client = c
        try:
            await pools.links(c.connect, self.host, 8883, 60)
        except (OSError, ssl.SSLError) as e:
            raise PrinterOffline(f"cannot reach printer: {type(e).__name__}",
                                 "Check the printer is on, in LAN mode, and on the same Wi-Fi as the hub.") from e
        c.loop_start()
        deadline = time.monotonic() + 20
        while not self._have_full.is_set() and time.monotonic() < deadline:
            if self._refused_code == self._code and self._refused_until > time.monotonic():
                break        # the printer said no: no point waiting out the rest of the 20 s
            try:
                await asyncio.wait_for(self._have_full.wait(), 0.25)
            except asyncio.TimeoutError:
                pass
        if not self._have_full.is_set():
            refused = self._refused_code == self._code and self._refused_until > time.monotonic()
            await self.close()
            if refused:
                raise DriverError(REFUSED_CODE_TEXT, REFUSED_CODE_FIX)
            raise DriverError("connected but no status received",
                              "Check the access code and that LAN mode is on in the printer's settings.")
        self._refusals, self._refused_code, self._refused_until = 0, None, 0.0
        try:    # the version reply is a separate message from the status; the first attempt must not start without it
            await asyncio.wait_for(self._have_version.wait(), 3)
        except asyncio.TimeoutError:
            pass    # an older printer may never answer; firmware stays None and the ledger leaves the column NULL
        self._repush = asyncio.create_task(self._repush_loop())

    async def close(self) -> None:
        if self._repush:
            self._repush.cancel()
            self._repush = None
        if self._client is not None:
            c, self._client = self._client, None
            await pools.links(c.loop_stop)
            try:
                c.disconnect()
            except Exception:
                pass
        self._connected = False

    async def _repush_loop(self) -> None:
        """Every 2 s: make sure the MQTT thread is alive, and ask a printer that has gone quiet. Every 5 minutes: ask for
        the whole state, which keeps merged state honest after any lost delta."""
        last_full = time.monotonic()
        while True:
            await asyncio.sleep(self.WATCH_TICK_S)
            await self._revive_if_dead()
            self._ask_if_quiet()      # here too, not only on a read: an app opening must not find an old `heard_at`
            if time.monotonic() - last_full >= 300:
                last_full = time.monotonic()
                self._request_pushall()
                if self._firmware is None:
                    self._request_version()

    WATCH_TICK_S = 2

    def _ask_if_quiet(self) -> None:
        """A printer that goes quiet is often just not sending deltas: ask for the whole state (a read request, the same
        one sent on connect). ha-bambulab does the same."""
        now = time.monotonic()
        if self._connected and now - self._last_msg >= SILENCE_PUSHALL_S and now - self._last_pushall >= SILENCE_PUSHALL_S:
            self._request_pushall()

    async def _revive_if_dead(self) -> bool:
        """If paho's network thread has died (an exception in a callback ends it, and nothing reconnects after that), start
        it again and reconnect. paho keeps the thread in `_thread` and clears it on `loop_stop`. Returns whether it
        had to. Never raises: a watchdog that can fall over is no watchdog."""
        c = self._client
        th = getattr(c, "_thread", None) if c is not None else None
        if c is None or th is None or th.is_alive():
            return False
        log.warning("%s: the MQTT thread had died; restarting it", self._learned_key())
        try:
            await pools.links(c.loop_stop)
            try:
                await pools.links(c.reconnect)
            except Exception as e:  # noqa: BLE001 - printer off: loop_start's own retry takes over
                log.info("%s: reconnect after a dead MQTT thread failed: %s", self._learned_key(), e)
            c.loop_start()
        except Exception:  # noqa: BLE001
            log.exception("%s: could not restart the MQTT thread", self._learned_key())
        return True

    # ---- MQTT callbacks (paho network thread) ----------------------------------------
    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if getattr(reason_code, "is_failure", False) or (isinstance(reason_code, int) and reason_code != 0):
            self.last_error = f"mqtt refused: {reason_code}"
            if is_credential_refusal(reason_code):
                # Not a network fault: the access code is wrong now (it changes when the printer's LAN settings are
                # reset). Say so, and back off so the hub does not keep knocking.
                self._refusals += 1
                self._refused_code = self._code
                self._refused_until = time.monotonic() + REFUSAL_BACKOFF_S[min(self._refusals, len(REFUSAL_BACKOFF_S)) - 1]
                self.last_error = REFUSED_CODE_TEXT
            return
        self._connected = True
        self._refusals, self._refused_code, self._refused_until = 0, None, 0.0
        with self._lock:
            self._hms_seeded = False     # the first message of this session seeds the HMS state again
        client.subscribe(f"device/{self.serial}/report")
        self._request_pushall()
        self._request_version()

    def _on_disconnect(self, client, userdata, *args):
        self._connected = False

    def _request_pushall(self) -> None:
        if self._client is not None:
            payload = json.dumps({"pushing": {"sequence_id": "1", "command": "pushall"}})
            self._client.publish(f"device/{self.serial}/request", payload)  # read request only
            self._last_pushall = time.monotonic()

    def _request_version(self) -> None:
        if self._client is not None:
            payload = json.dumps({"info": {"sequence_id": "0", "command": "get_version"}})
            self._client.publish(f"device/{self.serial}/request", payload)  # read request only

    def _on_message(self, client, userdata, msg):
        """paho calls this on its one network thread, and an exception that leaves it ends that thread: the printer then
        goes silent for good. So nothing may leave: one odd message costs that message, is logged, and is counted."""
        try:
            self._handle_message(msg)
        except Exception:  # noqa: BLE001
            self._bad_messages += 1
            if self._bad_messages <= 5 or self._bad_messages % 100 == 0:
                log.exception("%s: ignored a status message that could not be read (%d so far)",
                              self._learned_key(), self._bad_messages)

    def _handle_message(self, msg) -> None:
        try:
            data = decode_payload(msg.payload)
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        info = data.get("info")
        if isinstance(info, dict) and info.get("command") == "get_version":
            fw = firmware_from_version_report(info)
            if fw:
                self._firmware = fw
                self._note_firmware()
                if self._loop:
                    self._loop.call_soon_threadsafe(self._have_version.set)
            return
        system = data.get("system")
        if isinstance(system, dict) and isinstance(system.get("command"), str) and "result" in system:
            with self._lock:
                self._replies[("system", system["command"])] = {
                    k: system.get(k) for k in ("result", "reason", "err_code", "sequence_id") if k in system}
        printed = data.get("print")
        if not isinstance(printed, dict):
            return
        with self._lock:
            pcmd = printed.get("command")
            if isinstance(pcmd, str) and pcmd != "push_status" and "result" in printed:
                self._replies[("print", pcmd)] = {k: printed.get(k) for k in ("result", "reason", "err_code",
                                                                                "sequence_id") if k in printed}
            if printed.get("command") == "skip_objects":
                # The printer's own answer to a skip request. Kept apart from `_state` (which `merge_delta` would
                # blend with every other command's `result`) so `send` can tell "refused" from "silent".
                self._skip_reply = {k: printed.get(k) for k in ("result", "reason", "err_code", "sequence_id")
                                    if k in printed}
            if begins_a_print(self._state.get("gcode_state"), printed.get("gcode_state")):
                # A NEW PRINT. `merge_delta` never forgets, so without this the layer counts of the PREVIOUS print
                # stay in the state until the printer happens to send them again -- and a reprint of the same
                # file sends no delta at all, so they would stay for good. Cleared BEFORE the merge so a count
                # carried by this very message survives. Only these two keys: everything else the status reads
                # is refreshed by the printer's own deltas within a second or two.
                for k in PRINT_SCOPED_KEYS:
                    self._state.pop(k, None)
                self._new_print_pushall = True
                self._job_started.clear()    # a reprint of the same file is a new job with a new start
                self._ran = False          # a print the hub saw begin: not yet known to have printed anything
            merge_delta(self._state, printed)
            drop_unplugged_ams(self._state)
            if isinstance(printed.get("ams"), dict):
                # One spike check per printer REPORT that carried AMS data (not per poll), so "ignored once" means once.
                self._ams_accepted = bambu_mapping.filter_spikes(self._ams_memory,
                                                                 bambu_mapping.humidity_readings(self._state))
                self._log_first_zone_keys()
            if self._state.get("gcode_state") in ("RUNNING", "PAUSE"):
                self._ran = True
            full = "gcode_state" in self._state
        self._last_msg = time.monotonic()
        self._note_message()
        if getattr(self, "_new_print_pushall", False):
            self._new_print_pushall = False
            self._request_pushall()      # a read request: ask for the whole state, so the new print's counts arrive
        if full and self._loop and not self._have_full.is_set():
            self._loop.call_soon_threadsafe(self._have_full.set)
        if self._loop:
            self._loop.call_soon_threadsafe(self._emit)

    def _log_first_zone_keys(self) -> None:
        """Once per run: the key names of the first `zone_info` seen, so the AMS 3H parsing can be checked against the
        live H3C (spec wave 3b, "Verification"). Names only, never values. Called with `self._lock` held."""
        if self._zone_keys_logged:
            return
        for unit in (self._state.get("ams") or {}).get("ams") or []:
            zi = unit.get("zone_info") if isinstance(unit, dict) else None
            if isinstance(zi, list) and zi and isinstance(zi[0], dict):
                self._zone_keys_logged = True
                log.info("AMS zone_info keys on %s: %s", self.identity.get("id"), sorted(zi[0].keys()))
                return

    def snapshot_state(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._state)

    # ---- capabilities -----------------------------------------------------------------
    @property
    def capabilities(self) -> list[str]:
        """What this driver can actually serve. The ABSENCES here are load-bearing, so they are named.

        NOT DECLARED, and each for a reason read off the real A1 rather than guessed:

        * `bed_mesh` -- the A1 levels its bed and publishes no grid. Its full MQTT report (132 keys,
          captured in tests/fixtures/bambu_a1.json) contains no `level`, `mesh` or `calib` key of any
          kind, so there is nothing a mesh screen could show that would be true. "It did not tell us"
          and "the bed is flat" are opposite claims.
        * `macros` -- closed firmware. No macros and no config files exist to read.
        * `skip_objects` -- DECLARED (switched it on; `SKIP_ENABLED`), though never yet sent to a real printer. The
          printer publishes no catalogue of the objects on the plate; those ids live inside the 3mf, so `print_objects`
          reads them from the hub's own kept copy of the job (read-only). `send` reports what the printer did about it,
          not just that the message left.
        * `start` -- IMPLEMENTED and still undeclared, which is the one entry here that is not about missing code.
          `_upload_gcode` sends the project file and `build_message("start", ...)` builds the `project_file` request,
          and the sending half is proven on a Bambu A1: a real slice was wrapped, stored in `/cache`, and the
          printer's own `SIZE` agreed. The START has never been fired at the machine. `START_FIRED_ON_HARDWARE` carries
          that fact and this list reads it, so the two cannot disagree -- see the constant for why "implemented and
          proven halfway" is still not a row on the screen. EXCEPT the H3C, declared by the user's decision
          (`START_ENABLED_MODELS`), and still withheld there while the printer demands signed commands
          (`start_withheld` says so).

        Declaring any of these would put a row back on the printer's screen that opens and then
        refuses, which is the exact fault this list exists to prevent.

        `gcode_console` IS declared and by the same standard: the `gcode_line` MQTT command is how this driver already
        sets the fans and both heaters, so the path is the one the file uses three times over rather than a capability
        taken on trust. Its absence was the only place in the hub where a closed list of typed actions amounted to a
        ban: nothing banned, just protected. Mid-print, every line it carries needs a card.
        """
        caps = {"status", "files", "pause", "resume", "stop", "speed", "fans", "temps", "light",
                "gcode_console",
                # FTPS `DELE` on the same channel that already lists and stores job files. Not yet fired on a Bambu A1 (no
                # command may be sent to a real printer from a branch); every delete is behind a card anyway.
                "delete_files"}
        if self._camera_model_ok():
            caps.add("camera")
        if START_FIRED_ON_HARDWARE or self._model_key() in START_ENABLED_MODELS:
            caps.add("start")
        if SKIP_ENABLED:
            caps.add("skip_objects")
        if self._model_key() in bambu_mapping.SETTABLE_COLOUR_MODELS:
            caps.add("set_slot_colour")      # wave 3a; each reel's own `colour_settable` flag still decides the button
        if self._fun_requires_signature():
            # The printer's own `fun` bit: it refuses every unsigned control command (see
            # `MQTT_SIGNATURE_REQUIRED_BIT`), so a control row would open and then fail. Read live: Developer Mode clears
            # the flag and the rows come back. (This older rule does hide stop and pause, on the H3C.)
            caps -= SIGNED_CONTROL_CAPS
        elif self._learned_active():
            # A refusal of our own command, remembered: withhold only what costs nothing to lose. STOP, PAUSE AND
            # RESUME STAY (decision): a refused Stop is one clear message, a hidden Stop can cost the print.
            caps -= LEARNED_WITHHELD_CAPS
        return enforce_tier(caps)[1]

    def _fun_requires_signature(self) -> bool:
        with self._lock:
            return signature_required(self._state.get("fun"))

    def _signature_required(self) -> bool:
        """The printer's own `fun` bit, OR a refusal of our command it made and has not since disproved."""
        return self._fun_requires_signature() or self._learned_active()

    def _model_key(self) -> str:
        """"Bambu Lab H3C" / "H3C" -> "h3c": the key `START_ENABLED_MODELS` and `UPLOAD_DIR_BY_MODEL` use."""
        m = str((getattr(self, "identity", None) or {}).get("model") or "").strip().lower()
        for prefix in ("bambu lab ", "bambulab "):
            if m.startswith(prefix):
                m = m[len(prefix):]
        return m

    def start_withheld(self) -> tuple[str, str] | None:
        """WHY `start` is not offered, in words, when the reason is the printer's and not ours; else None. The queue
        says this instead of "cannot start prints yet", which on an H3C demanding signed commands was true but useless:
        the fix is a setting on the printer, and only the customer can change it."""
        if "start" in self.capabilities:
            return None
        if (START_FIRED_ON_HARDWARE or self._model_key() in START_ENABLED_MODELS) and self._signature_required():
            name = str(self.identity.get("name") or self.identity.get("model") or "This printer")
            return (f"{name} only accepts print starts from Bambu's own apps at the moment, so PrinterPilot cannot "
                    "start this job.", DEVELOPER_MODE_FIX)
        return None

    def _upload_dir(self) -> str:
        """The folder jobs are sent to, "" meaning the FTP root (`UPLOAD_DIR_BY_MODEL`)."""
        return UPLOAD_DIR_BY_MODEL.get(self._model_key(), UPLOAD_DIR)

    def _url_prefix(self) -> str:
        """`project_file`'s `url` for a job in `_upload_dir`: `ftp:///cache/` or, for the root, `ftp:///`."""
        return "ftp://" + self._upload_dir() + "/"

    def _camera_model_ok(self) -> bool:
        """Is there a camera this driver reads? The port-6000 models, plus any model `bambu_models` gives RTSPS."""
        return self._camera_kind() is not None

    def _camera_kind(self) -> str | None:
        m = (self.identity.get("model") or "").lower()
        if (not m) or any(m == x or m.endswith(" " + x) for x in CAMERA_6000_MODELS):
            return "port6000"
        return "rtsps" if bambu_models.camera_kind(m) == "rtsps" else None

    def _temp_limits(self) -> tuple[int, int]:
        """(nozzle max, bed max) in C: 300 / 110, the ceiling every Bambu had before the H3C, RAISED to a model's published limit
        in printer_limits.json where that is higher (the H3C: 350 / 120). Never lowered: the A1 table says 100 for its bed,
        and tightening a working control on a real printer is not what this change is for."""
        from .. import limits
        model = limits.model_for({"family": "bambu", "brand": "Bambu Lab", "model": self.identity.get("model") or ""})
        noz = (model or {}).get("nozzle_temp_max_c", {}).get("value") if model else None
        bed = (model or {}).get("bed_temp_max_c", {}).get("value") if model else None
        return (max(300, int(noz)) if isinstance(noz, (int, float)) else 300,
                max(110, int(bed)) if isinstance(bed, (int, float)) else 110)

    def _tool_layout(self) -> list[dict[str, Any]] | None:
        return bambu_models.tool_layout((getattr(self, "identity", None) or {}).get("model"))

    def _multi_tool(self) -> bool:
        """A printer with more than one nozzle: by its model's layout, or by its own report."""
        return self._tool_layout() is not None or bool(_info_list(_device(self.snapshot_state()).get("nozzle")))

    # A Bambu printer is closed firmware: there are no macros and no config files for the hub to read. Say so; do not let
    # the assistant reason from how it imagines the firmware behaves.
    async def config_files(self) -> list[dict[str, Any]]:
        raise Unsupported("config files", "A Bambu printer keeps no configuration files or macros that anyone can read, "
                                          "so PrinterPilot cannot show how it decided what to do.")

    async def read_config_file(self, path: str, include_secrets: bool = False) -> dict[str, Any]:
        return await self.config_files()          # type: ignore[return-value]  (always raises)

    async def macros(self, include_secrets: bool = False) -> dict[str, Any]:
        raise Unsupported("macros", "A Bambu printer has no macros. Its firmware is closed, so PrinterPilot cannot show "
                                    "how it decided what to do.")

    async def capability_check(self) -> dict[str, Any]:
        st = self.snapshot_state()
        checks = [{"name": "status", "ok": "gcode_state" in st, "detail": "MQTT full state received"},
                  {"name": "control", "ok": self._connected,
                   "detail": "MQTT session authenticated (pause/resume/stop are not test-fired)"},
                  {"name": "files", "ok": False, "detail": "FTPS not probed at pairing time"}]
        try:
            await self.camera_snapshot(self.identity["id"] + "-cam")
            checks.append({"name": "camera", "ok": True, "detail": ("picture from the RTSPS liveview on port 322"
                                                                   if self._camera_kind() == "rtsps"
                                                                   else "JPEG frame from port 6000")})
        except DriverError as e:
            checks.append({"name": "camera", "ok": False, "detail": e.reason})
        tier, caps = enforce_tier(set(self.capabilities))
        return {"tier": tier, "capabilities": caps, "checks": checks}

    def heard_monotonic(self) -> float | None:
        return self._last_msg or None

    # ---- status --------------------------------------------------------------------------
    #: Added to a resume refusal: this family's reported target has not been seen on a paused printer.
    RESUME_REFUSED_HINT = " If the printer's screen shows the bed heated to 50°C or more, resume there."

    def resume_bed_target(self) -> float | None:
        """The bed target the resume check judges, None when the printer does not say.

        An H2-class printer packs it in ``device`` (target in the high 16 bits), which Bambu Studio and ha-bambulab both
        read over the flat ``bed_target_temper``. The higher of the two is judged, so a stale 0 in one does not refuse a
        long print, and two zeros are a bed switched off however hot it still is. Only a flat 0 with nothing to confirm it
        on a bed still hot is "not reported". NOT measured: a real H3C's report while paused or heated. Only the resume
        check reads this; the screens are as before."""
        state = self.snapshot_state()
        dev = _device(state)
        packed = _device_temp(dev, "bed") or _packed_temp(dev.get("bed_temp"))
        flat = state.get("bed_target_temper")
        targets = ([packed[1]] if packed else []) + ([] if flat is None else [float(flat)])
        if not targets:
            return None
        target = max(targets)
        if target == 0 and not packed and float(state.get("bed_temper") or 0) >= BED_STILL_HOT_C:
            return None
        return target

    async def status(self) -> dict[str, Any]:
        p = self._blank()
        st = self.snapshot_state()
        silent = time.monotonic() - self._last_msg
        self._ask_if_quiet()      # BEFORE the 120 s that call it offline
        fresh = self._connected and silent < 120
        p["cameras"] = self.cameras()
        if not st or not fresh:
            refused = self._refused_code is not None and self._refused_until > time.monotonic()
            p["alerts"] = [{"id": "offline", "at": iso(datetime.now(timezone.utc)), "level": "warn",
                            "text": (REFUSED_CODE_TEXT + " " + REFUSED_CODE_FIX) if refused
                            else "The hub cannot reach this printer."}] + self._model_alerts()
            p["notes"] = self._model_notes()
            return p
        fname = st.get("subtask_name") or st.get("gcode_file") or ""
        gstate = st.get("gcode_state")
        if fname and gstate in ("RUNNING", "PREPARE", "PAUSE"):
            self._job_started.setdefault(fname, datetime.now(timezone.utc))
        prefix = hms_text.serial_prefix(self.serial)
        # `print_error` IS A SECOND REASON TO FETCH, added. This used to read `st.get("hms")` alone, so a printer
        # reporting a `print_error` and no health message never triggered a fetch at all -- which is exactly the
        # shape of a Bambu A1 that night (`hms: []`, `print_error: 83918935`). Decoding the error table would
        # have changed nothing while the thing that downloads it never ran.
        if (st.get("hms") or st.get("print_error")) and HMS.needs_refresh(prefix):
            # First sight of a message: a persisted alert keeps the text it was first raised with, so
            # the meaning has to be there NOW. One bounded wait; any failure falls through to the fallback.
            try:
                await asyncio.wait_for(pools.reads(HMS.refresh, prefix), hms_text.FETCH_TIMEOUT_S + 0.5)
            except Exception:  # noqa: BLE001
                pass
        parsed = parse_status(st, printer_id=self.identity["id"],
                              job_started_at=self._job_started.get(fname),
                              has_chamber=has_chamber_sensor(self.identity.get("model", "")),
                              describe=lambda k: HMS.describe(prefix, k),
                              describe_error=lambda k: HMS.describe_error(prefix, k),
                              tool_layout=self._tool_layout(), never_ran=getattr(self, "_ran", None) is False,
                              printer_name=str(self.identity.get("name") or "") or None,
                              model=str(self.identity.get("model") or ""),
                              ams_accepted=self._ams_accepted)
        parsed.pop("extra", None)
        p.update(parsed)
        if isinstance(p.get("job"), dict):
            p["job"]["skip"] = self._skip_view(str(p.get("state") or ""))
        p["online"] = True
        self._record_first_contact(st)
        p["alerts"] = p.get("alerts", []) + self._model_alerts()
        p["notes"] = self._model_notes()
        if self._firmware:
            p["firmware"] = self._firmware
        return p

    def _skip_view(self, pstate: str) -> dict[str, Any]:
        """`job.skip`: can an object be skipped on this print, and if not, why, in a Bambu's own words (nothing about
        Klipper or exclude-object). Decided only from what the driver knows for certain: whether the print is live,
        and whether the printer will take our commands. Whether the plate's file lists its objects is the objects
        route's answer (`print_objects`), not guessed here."""
        if pstate not in ("printing", "paused"):
            return {"available": False, "reason": "Nothing is printing, so there is nothing to skip."}
        if "skip_objects" not in self.capabilities:
            if self._signature_required():
                return {"available": False, "reason": (
                    "This printer only takes commands from Bambu's own apps, so skip an object on the printer's "
                    "screen or in Bambu Handy.")}
            return {"available": False, "reason": "This printer cannot skip objects from PrinterPilot."}
        return {"available": True, "reason": None}

    async def nozzle(self) -> dict[str, Any]:
        """The nozzle the printer's own MQTT report says is fitted. Read from the state already held; sends
        nothing. A silent or never-connected printer is offline, which is not the same as "cannot say"."""
        st = self.snapshot_state()
        if not st or not self._connected or (time.monotonic() - self._last_msg) >= 120:
            raise PrinterOffline("cannot reach printer")
        return nozzle_from_state(st)

    async def print_identity(self) -> dict[str, Any] | None:
        """Bambu's own task number, from the MQTT state already held (sends nothing). A LAN-started print reports
        task_id "0", which is no identity at all: None, and the caller falls back."""
        st = self.snapshot_state()
        if not st or not self._connected or (time.monotonic() - self._last_msg) >= 120:
            raise PrinterOffline("cannot reach printer")
        return bambu_identity(st)

    # ---- camera (port 6000 JPEG stream) -----------------------------------------------------
    def cameras(self) -> list[dict[str, Any]]:
        if not self._camera_model_ok():
            return []
        own = self.camera_entry(self.identity["id"] + "-cam", "Chamber camera")
        if self._model_key() in CAMERA_LOOKS_UP_MODELS:
            own["keep"] = "top"
        out = [own]
        with self._lock:                                  # only the small `ipcam` block, not a copy of the whole state: this runs on every camera lookup
            st = {"ipcam": copy.deepcopy(self._state.get("ipcam"))}
        if bambu_birdseye.has_birdseye(st):               # an H3C with its BirdsEye fitted (bambu_birdseye.py; unverified until then)
            out.append(bambu_birdseye.birdseye_entry(
                self.camera_entry(self.identity["id"] + bambu_birdseye.BIRDSEYE_SUFFIX, "Birdseye"), st))
        return out

    async def _rtsps_stream(self) -> AsyncIterator[bytes]:
        """JPEGs from an X1 / H2 / H3C-style liveview: H.264 over RTSP in TLS on port 322, user `bblp`, the access code
        as password, decoded by the same in-process RTSP client and ffmpeg pipe the extra cameras use (`extra_cameras`),
        so the access code never reaches a child process. NOT YET PROVEN ON AN H3C: the first connection is the test,
        and `capability_check` reports it."""
        from ..extra_cameras import SNAPSHOT_FPS_GAP_S, FfmpegDecoder
        from ..rtsp import RtspError, RtspSession
        sess = RtspSession(self.host, bambu_models.RTSPS_PORT, bambu_models.RTSPS_PATH, "bblp", self._code, tls=True,
                           on_tls=lambda sock: printer_certs.store().note(self.serial, "camera", sock))
        try:
            announced = await sess.open()
        except RtspError as e:
            raise DriverError(e.reason, e.fix or "On the printer's screen, switch on LAN Mode Liveview "
                                                 "(Settings, then Network) and try again.") from None

        async def nals() -> AsyncIterator[bytes]:
            try:
                async for n in sess.nal_units(announced):
                    yield n
            except RtspError as e:
                raise DriverError(e.reason, e.fix or "The printer's camera stopped sending pictures.") from None
            finally:
                await sess.close()

        gen = FfmpegDecoder().decode(nals())
        last = 0.0
        try:
            async for jpeg in gen:
                now = time.monotonic()
                if now - last >= SNAPSHOT_FPS_GAP_S:
                    last = now
                    yield jpeg
        finally:
            await gen.aclose()

    # ---- a model PrinterPilot has not yet met ----------------------------------------------------------------------
    #: Where the first real reports from a model marked `awaiting_first_connection` in the catalogue are kept, so the
    #: per-tool fields can be checked against what the printer actually sent rather than against Bambu Studio's source.
    FIRST_CONTACT_DIR = "first_contact"

    def _catalogue_entry(self) -> dict[str, Any]:
        from .. import catalogue
        cid = bambu_models.catalogue_id(self.identity.get("model"))
        return (catalogue.find_model("bambu", None, cid) or {}) if cid else {}

    def _first_contact_path(self, phase: str) -> Path | None:
        cid = bambu_models.catalogue_id(self.identity.get("model"))
        if not cid or not self._catalogue_entry().get("awaiting_first_connection"):
            return None
        from .. import paths
        tail = re.sub(r"[^A-Za-z0-9]", "", self.serial)[-4:] or "unknown"
        return paths.data_dir() / self.FIRST_CONTACT_DIR / f"{cid}-{tail}-{phase}.json"

    def _record_first_contact(self, st: dict[str, Any]) -> None:
        """Keep the first full report, and the first one while printing, from a model nobody has checked yet. Read-only
        towards the printer (this is the state already held); one small file each, written once. Never raises: a full
        disk must not cost the status."""
        phase = "printing" if st.get("gcode_state") in ("RUNNING", "PREPARE", "PAUSE") else "first"
        done = getattr(self, "_first_contact_done", set())
        if phase in done:
            return
        path = self._first_contact_path(phase)
        if path is None:
            return
        try:
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"captured_at": iso(datetime.now(timezone.utc)),
                                           "model": self.identity.get("model"), "serial_prefix": self.serial[:3],
                                           "firmware": self._firmware, "print": st}, indent=1, sort_keys=True))
                from .. import hostos
                hostos.make_private(tmp)
                tmp.replace(path)
            done.add(phase)
            self._first_contact_done = done
        except OSError:
            pass

    def _model_alerts(self) -> list[dict[str, Any]]:
        """Alerts about the printer itself: only a model setting that contradicts the serial, which he must fix."""
        out: list[dict[str, Any]] = []
        mismatch = bambu_models.model_mismatch(self.identity.get("model"), self.serial)
        if mismatch:
            out.append({"id": "bambu-model-mismatch", "at": iso(datetime.now(timezone.utc)), "level": "warn",
                        "text": mismatch})
        return out

    def _model_notes(self) -> list[dict[str, Any]]:
        """NOTES for the printer page, NEVER alerts. "First connection with this H3C recorded" and "PrinterPilot can watch this
        printer but not control it" were alerts, so each new print bound a fresh copy of both to itself and they reached his
        phone as "Needs attention" at every print start. They are standing facts about the printer, not events: served in
        ``notes``, which no notification, bell or Needs-you strip reads."""
        out: list[dict[str, Any]] = []
        if printer_certs.store().changed(self.serial):
            out.append({"id": printer_certs.NOTE_ID, "level": "warn", "text": printer_certs.NOTE_TEXT})
        if self._catalogue_entry().get("awaiting_first_connection"):
            first = self._first_contact_path("first")
            seen = first is not None and first.exists()
            name = self.identity.get("model") or "printer"
            out.append({"id": "awaiting-first-connection", "level": "info",
                        "text": (f"First connection with this {name} recorded. PrinterPilot has not yet checked its "
                                 "per-tool readings against the printer's own screen, so treat them as unchecked."
                                 if seen else
                                 f"Awaiting first connection: PrinterPilot has never talked to a real {name}. Until it "
                                 "has, nothing on this page has been checked against one.")})
        if self._fun_requires_signature():
            out.append({"id": "bambu-signed-commands-only", "level": "info",
                        "text": "PrinterPilot can watch this printer but not control it: speed, pause, stop, fans, "
                                "temperatures and the light are hidden. " + DEVELOPER_MODE_FIX})
        elif self._learned_active():
            out.append({"id": "bambu-signed-commands-only", "level": "info", "retry": True,
                        "text": "This printer refused a command from PrinterPilot because it was not signed by a Bambu "
                                "app, so skipping objects, speed, fans, temperatures, the light and the console are "
                                "hidden. Stop and pause are still offered; the printer may refuse them too. "
                                + DEVELOPER_MODE_FIX})
        return out

    def _auth_packet(self) -> bytes:
        user, code = b"bblp", self._code.encode()
        return struct.pack("<IIII", 0x40, 0x3000, 0, 0) + user.ljust(32, b"\x00") + code.ljust(32, b"\x00")

    async def camera_stream(self, camera_id: str) -> AsyncIterator[bytes]:  # type: ignore[override]
        refused = bambu_birdseye.refusal(camera_id, self.snapshot_state())
        if refused is not None:
            raise DriverError(*refused)
        if self._camera_kind() == "rtsps":
            async for jpeg in self._rtsps_stream():
                yield jpeg
            return
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, 6000, ssl=ctx), 8)
        except (OSError, asyncio.TimeoutError, ssl.SSLError) as e:
            raise DriverError("camera unreachable", "The printer's camera is not responding.") from e
        printer_certs.store().note(self.serial, "camera", writer.get_extra_info("ssl_object"))
        try:
            writer.write(self._auth_packet())
            await writer.drain()
            while True:
                hdr = await asyncio.wait_for(reader.readexactly(16), 15)
                size = struct.unpack("<I", hdr[:4])[0]
                if size <= 0 or size > 8_000_000:
                    raise DriverError("camera sent a bad frame header")
                payload = await asyncio.wait_for(reader.readexactly(size), 15)
                if payload[:2] == b"\xff\xd8" and payload[-2:] == b"\xff\xd9":
                    yield payload
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, ssl.SSLError) as e:
            raise DriverError("camera stream dropped") from e
        finally:
            writer.close()

    async def camera_snapshot(self, camera_id: str) -> bytes:
        if not self._camera_model_ok():
            raise Unsupported("camera", "PrinterPilot does not read this Bambu model's camera yet.")
        gen = self.camera_stream(camera_id)
        try:   # an RTSPS picture has to come through the video decoder first, so it is given the extra cameras' wait
            return await asyncio.wait_for(gen.__anext__(), 15 if self._camera_kind() == "rtsps" else 12)
        except asyncio.TimeoutError:
            raise DriverError("camera timed out") from None
        finally:
            await gen.aclose()

    # ---- job file over FTPS (read-only) -------------------------------------------------------
    def _ftp(self) -> ImplicitFTPS:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ftp = ImplicitFTPS(context=ctx, timeout=20)
        ftp.connect(self.host, 990)
        printer_certs.store().note(self.serial, "files", ftp.sock)
        ftp.login("bblp", self._code)
        ftp.prot_p()
        return ftp

    @staticmethod
    def _find_job(ftp: FTP_TLS, subtask: str) -> str | None:
        """The SD-card path of the job's 3MF (``/`` then ``/cache``), or None.

        ``subtask_name`` may or may not carry the extension. Measured on a Bambu A1, a job sent from the phone app reports
        ``subtask_name`` = ``"0.15mm layer, 1 walls, 19% infill.3mf"``; matching only ``f"{subtask}.3mf"`` looked for
        ``….3mf.3mf``, found nothing, and the title and plate picture were never read."""
        subtask = re.sub(r"(\.gcode)?\.3mf$", "", subtask, flags=re.I)
        for folder in ("/", "/cache"):
            try:
                names = ftp.nlst(folder)
            except Exception:
                continue
            for n in names:
                base = n.rsplit("/", 1)[-1]
                if base in (f"{subtask}.3mf", f"{subtask}.gcode.3mf"):
                    return n if "/" in n else f"{folder.rstrip('/')}/{n}"
        return None

    # ---- A JOB NAMED BY ITS TITLE, NOT ITS FILE (H3C) -----------------------------------------------
    #: The H3C reports ``subtask_name`` = the 3MF's ``<metadata name="Title">`` ("Twisty Narwhal Bun Buns (Viral
    #: Macaroons)") and ``gcode_file`` = ``/data/Metadata/plate_1.gcode``, while the file on its storage is
    #: ``Macaroon7_PINK_HF_9h15m_FIXED.gcode.3mf``. Matched by name alone, no picture, title or copy of the print was
    #: ever read: the recorder's three tries all found nothing and the print's picture waited for ever. So when no file
    #: is called that, the newest job 3MFs are opened at their FRONT only (``3D/3dmodel.model`` sits ~115 KB in) and the
    #: ones whose Title is the job's name are the candidates.
    #:
    #: SEVERAL FILES CAN CARRY ONE TITLE. That night the printer held Macaroon5 (saved 00:38, 199 layers) and Macaroon7
    #: (00:37, 414 layers), both "Twisty Narwhal Bun Buns", and was printing the OLDER one. So "newest" is not the
    #: answer: each candidate's plate G-code header is read by RANGE (the zip's directory at the end, then the first few
    #: hundred KB of ``Metadata/plate_N.gcode``) and only the one whose ``; total layer number`` is the printer's own
    #: ``total_layer_num`` is this job. Read-only throughout: LIST, and RETR with REST, each abandoned early.
    TITLE_SCAN_MAX = 8                       # newest job 3MFs opened per search
    TITLE_HEAD_LIMIT = 2 * 1024 * 1024       # bytes read from the front of each, at most
    RANGE_BUDGET = 4 * 1024 * 1024           # bytes read by range from one candidate to find its layer count, at most

    @staticmethod
    def _title_key(s: str) -> str:
        return re.sub(r"\s+", " ", s or "").strip().casefold()

    @staticmethod
    def _end_transfer(ftp: FTP_TLS, conn: Any) -> None:
        """Close a RETR abandoned on purpose and read its 426/226, so the next command on this channel is in step."""
        try:
            conn.close()
        except Exception:  # noqa: BLE001 - closing a transfer we abandoned on purpose
            pass
        try:
            ftp.voidresp()
        except Exception:  # noqa: BLE001 - a 426 "transfer aborted" is the expected answer
            pass

    def _head_title(self, ftp: FTP_TLS, path: str) -> str | None:
        """The ``Title`` in a job 3MF's ``3D/3dmodel.model``, from the front of the file only. None when unreadable."""
        import html
        from . import zip_head
        try:
            conn = ftp.transfercmd("RETR " + path)
        except FTPError:
            return None
        try:
            found = zip_head.read_head(conn.recv, lambda n: n == "3D/3dmodel.model",
                                       lambda d: "3D/3dmodel.model" in d, limit=self.TITLE_HEAD_LIMIT)
        except Exception:  # noqa: BLE001 - one unreadable file is not a reason to stop looking
            found = {}
        finally:
            self._end_transfer(ftp, conn)
        data = found.get("3D/3dmodel.model")
        if not data:
            return None
        m = re.search(rb'<metadata\s+name="Title"\s*>([^<]*)</metadata>', data)
        return html.unescape(m.group(1).decode("utf-8", "replace")).strip() if m else None

    def _remote_layers(self, ftp: FTP_TLS, path: str, size: int, plate: int) -> int | None:
        """``; total layer number`` of the plate G-code inside a job 3MF ON THE PRINTER, read by range. None if unknown."""
        import zipfile
        reader = _FtpRangeReader(ftp, path, size, self.RANGE_BUDGET, self._end_transfer)
        try:
            with zipfile.ZipFile(reader) as z:   # type: ignore[arg-type]
                with z.open(f"Metadata/plate_{plate}.gcode") as fh:
                    head = fh.read(bambu_config.HEAD_LIMIT)
        except Exception:  # noqa: BLE001 - unreadable by range: this candidate cannot be tied to the print
            return None
        return bambu_config.header_layers(head.decode("utf-8", "replace"))

    def _jobs_by_title(self, ftp: FTP_TLS, subtask: str, layers: int | None, plate: int) -> tuple[list[str], bool]:
        """(job 3MF paths whose Title is ``subtask``, newest first; True when exactly one is THIS print).

        One title match is this print. Several are narrowed by layer count: the one whose plate G-code has the
        printer's ``total_layer_num`` is put first and is certain. What is read is cached per (file, size, date), so a
        long print re-asks with one LIST."""
        now = datetime.now(timezone.utc)
        rows: list[dict[str, Any]] = []
        for folder in FTP_DIRS:
            lines: list[str] = []
            try:
                ftp.retrlines(f"LIST {folder}", lines.append)   # read-only listing
            except Exception:  # noqa: BLE001 - a folder the printer refuses is a folder with nothing in it
                continue
            rows += [r for r in parse_ftp_list(lines, folder, now) if r["name"].lower().endswith(".3mf")]
        rows.sort(key=lambda r: r["modified"], reverse=True)
        want = self._title_key(subtask)
        seen: dict[tuple[Any, ...], Any] = getattr(self, "_title_seen", {})
        matched: list[dict[str, Any]] = []
        for r in rows[:self.TITLE_SCAN_MAX]:
            k = ("title", r["path"], r["size"], r["modified"])
            if k not in seen:
                seen[k] = self._head_title(ftp, r["path"])
            if seen[k] and self._title_key(seen[k]) == want:
                matched.append(r)
        certain = len(matched) == 1
        if len(matched) > 1 and layers:
            same = []
            for r in matched:
                k = ("layers", r["path"], r["size"], r["modified"], plate)
                if k not in seen:
                    seen[k] = self._remote_layers(ftp, r["path"], r["size"], plate)
                if seen[k] == layers:
                    same.append(r)
            if same:
                certain = len(same) == 1
                matched = same + [r for r in matched if r not in same]
        live = {r["path"] for r in rows}
        self._title_seen = {k: v for k, v in seen.items() if k[1] in live}
        return [r["path"] for r in matched], certain

    def _job_candidates(self, ftp: FTP_TLS, subtask: str, layers: int | None = None,
                        plate: int = 1) -> tuple[list[str], bool]:
        """Where this job's 3MF may be, best first, and whether the first is certainly it: the file called after the
        job (certain), else the files titled after it (``_jobs_by_title``)."""
        n = self._find_job(ftp, subtask)
        if n is not None:
            return [n], True
        if not subtask:
            return [], False
        return self._jobs_by_title(ftp, re.sub(r"(\.gcode)?\.3mf$", "", subtask, flags=re.I), layers, plate)

    def _fetch_sync(self, dest_dir: Path, subtask: str, layers: int | None = None, plate: int = 1) -> Path | None:
        ftp = self._ftp()
        try:
            cands, certain = self._job_candidates(ftp, subtask, layers, plate)
            if not cands or not certain:
                # The copy KEPT as this print's file must be the one printing: a same-titled sibling slice is a
                # different G-code, and keeping it would put the wrong settings and layers on this print.
                return None
            n = cands[0]
            dest = dest_dir / n.rsplit("/", 1)[-1]
            with open(dest, "wb") as fh:
                ftp.retrbinary(f"RETR {n}", fh.write)
            return dest
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    # ---- THE PRINTER'S OWN TIMELAPSES, over FTPS (read-only: LIST and RETR, never STOR/DELE) ----------------------
    #: A1 measured: ``/timelapse`` holds ``video_YYYY-MM-DD_HH-MM-SS.avi`` (MJPEG in AVI, 1-42 MB), the name being the
    #: PRINT'S START in the printer's clock. The H3C has the folder and it is empty.
    TIMELAPSE_DIR = "/timelapse"
    _TIMELAPSE_SUFFIXES = (".avi", ".mp4")

    def _timelapse_list_sync(self) -> list[dict[str, Any]]:
        ftp = self._ftp()
        try:
            lines: list[str] = []
            try:
                ftp.retrlines("LIST " + self.TIMELAPSE_DIR, lines.append)
            except FTPPermError:                       # 550: no such folder
                return []
            now = datetime.now(timezone.utc)
            out = []
            for ln in lines:
                m = _LIST_RE.match(ln.strip())
                if not m or m["perm"][0] != "-" or not m["name"].lower().endswith(self._TIMELAPSE_SUFFIXES):
                    continue
                mon = _MONTHS.get(m["mon"])
                if not mon:
                    continue
                try:
                    if ":" in m["when"]:
                        hh, mm = map(int, m["when"].split(":"))
                        dt = datetime(now.year, mon, int(m["day"]), hh, mm, tzinfo=timezone.utc)
                        if dt > now + timedelta(days=1):
                            dt = dt.replace(year=now.year - 1)
                    else:
                        dt = datetime(int(m["when"]), mon, int(m["day"]), tzinfo=timezone.utc)
                except ValueError:
                    continue
                out.append({"name": m["name"], "size": int(m["size"]), "modified": dt.timestamp()})
            return sorted(out, key=lambda r: r["modified"], reverse=True)
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    async def timelapse_files(self) -> list[dict[str, Any]]:
        try:
            return await asyncio.to_thread(self._timelapse_list_sync)
        except (OSError, FTPError, ssl.SSLError) as e:
            raise PrinterOffline(f"cannot read the printer's timelapse folder: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e

    def _timelapse_fetch_sync(self, name: str, dest: Path, progress: Callable[[int, int], None] | None) -> Path:
        ftp = self._ftp()
        part = dest.with_name(dest.name + ".part")
        try:
            ftp.voidcmd("TYPE I")
            try:
                total = int(ftp.size(f"{self.TIMELAPSE_DIR}/{name}") or 0)
            except Exception:
                total = 0
            done = 0
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(part, "wb") as fh:
                def write(chunk: bytes) -> None:
                    nonlocal done
                    fh.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total)
                ftp.retrbinary(f"RETR {self.TIMELAPSE_DIR}/{name}", write)
            if total and done != total:
                raise DriverError(f"the download stopped at {done} of {total} bytes")
            part.replace(dest)
            return dest
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    async def timelapse_fetch(self, name: str, dest: Path,
                              progress: Callable[[int, int], None] | None = None) -> Path:
        if "/" in name or ".." in name or not name.lower().endswith(self._TIMELAPSE_SUFFIXES):
            raise BadArgs("That is not one of the printer's timelapse videos.")
        try:
            return await asyncio.to_thread(self._timelapse_fetch_sync, name, dest, progress)
        except (OSError, FTPError, ssl.SSLError) as e:
            raise PrinterOffline(f"cannot read the printer's timelapse: {type(e).__name__}",
                                 "Check the printer is on and on the same network as the hub.") from e

    async def timelapse_howto(self) -> str | None:
        return ("This Bambu printer saves a timelapse only when it is switched on for the print. In Bambu Studio turn on "
                "Timelapse in the print settings (or on the printer's screen, Settings, Timelapse), and put a memory card "
                "in it. PrinterPilot never changes this setting itself.")

    async def fetch_job_file(self, dest_dir: Path) -> Path | None:
        st = self.snapshot_state()
        subtask = st.get("subtask_name") or ""
        if not subtask:
            return None
        layers = int(st.get("total_layer_num") or 0) or None
        m = re.search(r"plate_(\d+)\.gcode", str(st.get("gcode_file") or ""))
        dest_dir.mkdir(parents=True, exist_ok=True)
        return await asyncio.to_thread(self._fetch_sync, dest_dir, subtask, layers, int(m.group(1)) if m else 1)

    async def print_objects(self, job_file: Path | None = None) -> dict[str, Any]:
        """The object map of the current job, READ-ONLY, from ``job_file``: the hub's own kept copy of the job
        (print_files.py), which the server passes in. Nothing is fetched here: the whole job is 39 MB and more over
        FTPS mid-print (530 s measured, see ``fetch_job_head``), which is print_files' job, not a route's.

        `Unsupported` when there is no job or no kept copy yet, and when the job labels no objects -- each with a
        sentence that says which, so the app never draws an empty plate as if it were the answer."""
        st = self.snapshot_state()
        if not (st.get("subtask_name") or st.get("gcode_file")):
            raise Unsupported("objects", "Nothing is printing, so there are no objects to show.")
        if job_file is None or not Path(job_file).is_file():
            raise Unsupported("objects", "The hub does not have this print's file yet, so it cannot show the objects "
                                         "on the plate. It fetches it in the background; try again shortly.")
        m = re.search(r"plate_(\d+)\.gcode", str(st.get("gcode_file") or ""))
        plate = int(m.group(1)) if m else 1
        src = Path(job_file)
        if not bambu_3mf.looks_like_a_bambu_project(src):
            # The hub keeps the plain plate G-code; a Bambu Studio slice of it has its own project filed (object names
            # and the identify_ids skip_objects sends), so read that.
            from ..slicer import bambu_projects
            filed = await asyncio.to_thread(bambu_projects.find_for, src)
            if filed is not None:
                src = filed[0]
        try:
            objs, _source = await asyncio.to_thread(bambu_3mf.object_map, src, plate)
        except bambu_3mf.ObjectMapError as e:
            # The file's object list and its G-code labels disagree: say so, and offer no skip that could hit the
            # wrong part.
            raise Unsupported("objects", e.reason) from None
        if not objs:
            raise Unsupported("objects", "This print's file has no object labels, so parts can't be skipped. "
                                         "Files prepared by PrinterPilot have them.")
        return objects_map(objs, st, str(self.identity.get("model") or ""))

    # ---- the FRONT of the job's 3MF: its title and plate picture, without the 100+ MB of G-code -----------------
    #: Bytes read from the job file at most. Bambu Studio puts the plate pictures and 3D/3dmodel.model first; on the user's 39 MB
    #: job they ended at byte 281,184 (zip_head.py), so 16 MiB is generous and still a twentieth of a big job.
    JOB_HEAD_LIMIT = 16 * 1024 * 1024

    def _head_sync(self, dest_dir: Path, subtask: str, plate: int, layers: int | None = None) -> Path | None:
        from . import zip_head
        import zipfile
        names = {"3D/3dmodel.model", f"Metadata/plate_{plate}.png", f"Metadata/plate_{plate}_small.png"}
        ftp = self._ftp()
        try:
            # The newest file named or TITLED after the job: for a picture and a title, a same-titled sibling slice is
            # the same model, so no layer check is needed here (the kept copy, `_fetch_sync`, does check).
            cands, _certain = self._job_candidates(ftp, subtask, layers, plate)
            if not cands:
                return None
            path = cands[0]
            conn = ftp.transfercmd("RETR " + path)
            try:
                found = zip_head.read_head(conn.recv, lambda n: n in names,
                                           lambda d: "3D/3dmodel.model" in d and f"Metadata/plate_{plate}.png" in d,
                                           limit=self.JOB_HEAD_LIMIT)
            finally:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001 - closing a transfer we abandoned on purpose
                    pass
        finally:
            try:
                ftp.quit()
            except Exception:  # noqa: BLE001 - after an early close the control channel reports EOF; expected
                pass
        if not found:
            return None
        dest = dest_dir / path.rsplit("/", 1)[-1]
        with zipfile.ZipFile(dest, "w") as z:
            for n, data in found.items():
                z.writestr(n, data)
        return dest

    async def fetch_job_head(self, dest_dir: Path) -> Path | None:
        """A small 3MF holding only the FRONT members of the job file: ``3D/3dmodel.model`` (the model's ``Title``) and
        the plate picture of the plate being printed. Read-only (RETR, closed early). This is what the recorder reads a
        title and plate picture from; ``fetch_job_file`` (the whole file) stays for the chat's search of the G-code.

        Why: the whole 39 MB job took 530 s over the A1's FTPS mid-print, against a 90 s budget (zip_head.py)."""
        st = self.snapshot_state()
        subtask = st.get("subtask_name") or ""
        if not subtask:
            return None
        m = re.search(r"plate_(\d+)\.gcode", str(st.get("gcode_file") or ""))
        plate = int(m.group(1)) if m else 1
        layers = int(st.get("total_layer_num") or 0) or None
        dest_dir.mkdir(parents=True, exist_ok=True)
        return await asyncio.to_thread(self._head_sync, dest_dir, subtask, plate, layers)

    def _config_head_sync(self, names: list[str], layers: int | None) -> str:
        """Read-only: the start of the extracted plate gcode, up to the end of its config block.

        Tries each plate name and returns the first whose header layer count equals the printer's own
        `total_layer_num` (`bambu_config`: that is what ties the file to THIS print). With no layer count from the
        printer NOTHING is read (`ambiguous`). Raises `SettingsError` with the specific reason otherwise."""
        if not layers:
            # FAIL CLOSED. With no layer count from the printer nothing ties a same-stem file to THIS print, and a
            # stale one would be recorded as its settings. No settings is honest; wrong settings is not.
            raise gcode_settings.SettingsError(
                "ambiguous", "the printer has not reported its layer count, so no extracted file can be tied to this "
                             "print; nothing was read")
        ftp = self._ftp()
        found: list[str] = []
        try:
            for name in names:
                try:
                    conn = ftp.transfercmd("RETR " + name)
                except FTPPermError:
                    continue    # 550: no such plate. A different error (login, 421) is a real failure and propagates.
                buf = bytearray()
                try:
                    while len(buf) < bambu_config.HEAD_LIMIT and not bambu_config.block_complete(buf):
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                finally:
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001 - closing a transfer we abandoned on purpose
                        pass
                text = bytes(buf).decode("utf-8", "replace")
                have = bambu_config.header_layers(text)
                found.append(f"{name.rsplit('/', 1)[-1]} ({have} layers)")
                if have != layers:
                    continue
                if not bambu_config.block_complete(buf):
                    # the file exists and is the right one, but the block is not in its first 256 KB: it is at the end
                    raise gcode_settings.SettingsError(
                        "tail_only", "this file keeps its slicer settings at its END (the hub's own slices do), "
                                     "and the A1's file server cannot read from an offset (REST answers 502)")
                return text
            if found:
                raise gcode_settings.SettingsError(
                    "ambiguous", f"the printer reports {layers} layers but the extracted file(s) say "
                                 f"{', '.join(found)}: not this print's file, so not read")
            raise gcode_settings.SettingsError(
                "ambiguous", f"the printer holds no extracted gcode for this job (looked for {names[0]!r} "
                             f"and {len(names) - 1} more plate names)")
        finally:
            try:
                ftp.quit()
            except Exception:  # noqa: BLE001 - after an early close the control channel reports EOF; expected
                pass

    async def fetch_job_tail(self, length: int) -> str:
        """Where this printer's file keeps its slicer settings -- the START, not the end; see `bambu_config`.

        Named for the base-class hook the recorder already calls. Returns text holding the whole config block, which
        is all `gcode_settings.parse_config_block` needs. Read-only (RETR, closed early)."""
        st = self.snapshot_state()
        names = bambu_config.plate_gcode_names(st.get("subtask_name") or st.get("gcode_file") or "")
        if not names:
            raise gcode_settings.SettingsError("ambiguous", "the printer did not say which file it is printing")
        try:
            layers = int(st.get("total_layer_num") or 0) or None
            running = int(st.get("layer_num") or 0) >= 1 and st.get("gcode_state") in ("RUNNING", "PAUSE")
        except (TypeError, ValueError):
            layers, running = None, False
        if not (layers and running):
            # NOT YET, and not a refusal. In PREPARE the printer has not loaded this print's file, so its layer
            # count (and the extracted gcode) may still be the PREVIOUS print's. A count only means this print once
            # the printer is on layer 1 or later. Costs no I/O, so the recorder may ask again every tick.
            raise gcode_settings.SettingsError(
                "pending", "the printer is not yet printing layer 1, so its layer count is not yet this print's")
        try:
            return await asyncio.to_thread(self._config_head_sync, names, layers)
        except (OSError, ssl.SSLError, EOFError) as e:
            raise PrinterOffline(f"cannot read the job file: {type(e).__name__}",
                                 "The printer's file service is not answering.") from e

    def _list_sync(self) -> list[dict[str, Any]]:
        ftp = self._ftp()
        now = datetime.now(timezone.utc)
        out: list[dict[str, Any]] = []
        try:
            for folder in FTP_DIRS:
                lines: list[str] = []
                try:
                    ftp.retrlines(f"LIST {folder}", lines.append)   # read-only listing
                except Exception:
                    continue
                out += parse_ftp_list(lines, folder, now)
            return sorted(out, key=lambda r: r["modified"], reverse=True)
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    async def list_files(self) -> list[dict[str, Any]]:
        try:
            return await asyncio.to_thread(self._list_sync)
        except (OSError, ssl.SSLError, EOFError, FTPError) as e:        # FTPError: a busy printer refuses the sign-in
            raise DriverError(f"cannot list files: {type(e).__name__}",
                              "The printer's file service is not answering. Try again in a moment.") from e

    # ---- SENDING A FILE TO THE PRINTER (the other direction of the channel above) -----------------
    def _store_sync(self, local: Path, name: str, size: int,
                    progress: Callable[[int, int], None] | None) -> str:
        """STOR `local` into `/cache` as a name nothing on the printer is already using, then ask the
        printer how big what it stored is. Blocking; `_upload_gcode` runs it off the loop.

        THE SIZE CHECK IS A REAL CHECK, not a formality: `SIZE` is answered by this printer (measured
        on the A1, which returns 429078 for a file that is 429078 bytes). A short answer means the
        copy on the printer is incomplete, and a truncated G-code is the one failure here that costs
        a whole print rather than a retry, so the driver refuses rather than starting it. A printer
        that cannot answer `SIZE` at all is NOT treated as a failure -- the upload is reported as
        done, because the bytes did go and refusing on a missing confirmation would mean never being
        able to send to a printer whose firmware is quieter than this one's.

        AN UNREADABLE LISTING, BY CONTRAST, DOES FAIL THE SEND. The two are not inconsistent: a
        missing `SIZE` is a confirmation we did not get for bytes that went, while a missing listing
        means the next step would overwrite blind. See the comment at that `except`.
        """
        folder = self._upload_dir()
        ftp = self._ftp()
        try:
            lines: list[str] = []
            try:
                ftp.retrlines(f"LIST {folder or '/'}", lines.append)
            except (OSError, ssl.SSLError, EOFError, FTPError) as e:
                # FAIL THE SEND RATHER THAN RISK THE CUSTOMER'S FILE (independent review). This used to fall through
                # with an empty listing, on the reasoning that an unreadable listing must not stop a send. That is
                # the wrong trade: with nothing known to be there, `unused_name` has no collision to avoid and `STOR`
                # silently overwrites whatever shares the name -- and "never overwrite something the customer already
                # has there" is the entire reason that call exists. A failed send costs a retry; an overwritten 149
                # MB job costs the file.
                raise DriverError(
                    f"The hub could not read what is already on the printer ({type(e).__name__}).",
                    "Nothing was sent, so nothing on the printer was changed. Try again in a "
                    "moment.") from e
            existing = {row["name"] for row
                        in parse_ftp_list(lines, folder or "/", datetime.now(timezone.utc))}
            name = unused_name(name, existing, suffix=PROJECT_SUFFIX)
            sent = 0

            def block(chunk: bytes) -> None:
                nonlocal sent
                sent += len(chunk)
                if progress:
                    progress(min(sent, size), size)

            with local.open("rb") as fh:
                try:
                    ftp.storbinary(f"STOR {folder}/{name}", fh, blocksize=1 << 18, callback=block)
                except (OSError, ssl.SSLError, EOFError, FTPError) as e:
                    # THE H3C ERRS AFTER A GOOD TRANSFER: it answered "426 Failure reading network stream" to an 85 MB
                    # send that was in fact stored whole (same size, listed at once); curl sees the same and exits 28. So
                    # when EVERY byte went, ask the printer what it holds, on a fresh connection. Exactly the right size
                    # is a good upload; anything else fails as before.
                    if sent < local.stat().st_size or not self._stored_whole(folder, name, local.stat().st_size):
                        raise
                    log.info("%s: the printer reported %s after the last byte, but holds %s at full size; kept",
                             self.identity.get("id"), type(e).__name__, name)
                    return name
            try:
                stored = ftp.size(f"{folder}/{name}")
            except (OSError, ssl.SSLError, EOFError, FTPError, ValueError):
                # Named rather than bare: these are the ways a firmware declines to answer `SIZE`
                # (no such command, a 550, a reply that is not a number, a dropped socket), and
                # "unanswered is not short" applies to exactly those. A bare `except` here would
                # also swallow a bug in this method and report the upload as fine.
                stored = None
            if stored is not None and int(stored) != size:
                raise DriverError(
                    f"The printer stored {int(stored)} bytes of a {size}-byte file.",
                    f"The copy on the printer is incomplete, so it was not started. It is there as "
                    f"{name}; try sending it again.")
            return name
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    #: After the last byte: how often the printer's copy is looked at, how many looks in a row may show nothing new
    #: before it is called stopped, and the longest the whole wait may take.
    SETTLE_EVERY_S = 5.0
    SETTLE_STILL = 6
    SETTLE_LIMIT_S = 600.0

    def _stored_whole(self, folder: str, name: str, size: int) -> bool:
        """Does the printer hold `name` at exactly `size` bytes? Asked on NEW connections (the old one has just failed).
        Never raises: no answer is "not confirmed".

        IT WAITS WHILE THE COPY IS STILL GROWING. MEASURED ON THE A1: it writes about 115 KB/s, so when a
        36.6 MB send had handed over its last byte the printer held 29.6 MB and was still writing, its final answer came
        long after the 20 s timeout, and it refused new sign-ins meanwhile. One look called that a lost connection. So a
        look that fails, or shows the same short size, is only believed once it has been so `SETTLE_STILL` times running."""
        end, last, still = time.monotonic() + self.SETTLE_LIMIT_S, -1, 0
        while True:
            now = self._size_on_printer(f"{folder}/{name}")
            if now == size:
                return True
            if now is not None and now > size:
                return False
            if now is not None and now > last:
                last, still = now, 0
            else:
                still += 1
            if still >= self.SETTLE_STILL or time.monotonic() >= end:
                return False
            time.sleep(self.SETTLE_EVERY_S)

    def _size_on_printer(self, path: str) -> int | None:
        """One file's size, on a connection of its own. None when the printer did not say."""
        try:
            ftp = self._ftp()
        except Exception:                               # noqa: BLE001 - no answer: not confirmed
            return None
        try:
            return int(ftp.size(path))
        except (OSError, ssl.SSLError, EOFError, FTPError, ValueError, TypeError):
            return None
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    # ---- THE BED FLOOR ON A START (bed_floor.py) --------------------
    # A file on the printer can have been put there by Bambu Studio, Handy or a USB stick, so what is checked is THE FILE
    # THE PRINTER WILL RUN, read back from it. Every start goes through `send`, so this is the one place. A verdict is kept
    # against the file's path, size and modification time (to the second, `MDTM`); without that time nothing is kept and
    # the file is read again at every start. A file that cannot be read is refused: nothing unchecked is started.
    #: The longest a start waits for the file to be read and judged. Well under the 15 minutes the phone waits, so the
    #: phone can never report a failure for a start the hub then goes on to make.
    BED_CHECK_LIMIT_S = 780.0

    @staticmethod
    def _file_identity(ftp: Any, path: str) -> tuple[int, str, bool]:
        """``(size, modification time, exact)`` of one file. Without `MDTM` the time is LIST's (to the minute at best), good
        enough to notice a change during one check but never to keep a verdict by (``exact`` False)."""
        ftp.voidcmd("TYPE I")
        size = int(ftp.size(path))
        try:
            reply = ftp.voidcmd("MDTM " + path).split()
            if len(reply) == 2 and reply[0] == "213":
                return size, reply[1], True
        except FTPPermError:
            pass                                    # 500/502/550: this file server does not answer MDTM
        folder, _, name = path.rpartition("/")
        lines: list[str] = []
        ftp.retrlines(f"LIST {folder or '/'}", lines.append)
        rows = [r for r in parse_ftp_list(lines, folder or "/", datetime.now(timezone.utc)) if r["name"] == name]
        if not rows:
            raise OSError("the file is not in the printer's list")
        return size, str(rows[0]["modified"]), False

    def _keep_verdict(self, key: tuple[str, int, str], why: tuple[str, str] | None, thin: str | None = None) -> None:
        bed_verdicts.put(self.identity["id"], *key, why, thin)

    def _bed_check_once(self, path: str, name: str, deadline: float) -> tuple[str, str] | None:
        """The verdict for the file as it is on the printer now. Raises when it cannot be read, or changed while read."""
        ftp = self._ftp()
        try:
            before = self._file_identity(ftp, path)
            key = (path, before[0], before[1])
            record = self._project_for(name) if self._multi_tool() else None
            stale = None
            if record and record.get("size") not in (None, before[0]):
                stale = (f"{name} on the printer is not the file PrinterPilot sent under that name.",
                         "Send it again from PrinterPilot, or start it on the printer's screen.")
            if before[2]:
                known, why = bed_verdicts.get(self.identity["id"], *key)
                if known:
                    return why or stale or bed_verdicts.tell_once(self.identity["id"], path,
                                                                  bed_verdicts.tower(self.identity["id"], path))
            with tempfile.TemporaryDirectory(prefix="pp-bedcheck-") as tmp:
                copy = Path(tmp) / name
                with copy.open("wb") as fh:
                    def take(chunk: bytes) -> None:
                        if time.monotonic() > deadline:
                            raise TimeoutError("reading the file took too long")
                        fh.write(chunk)
                    ftp.retrbinary("RETR " + path, take)
                if copy.stat().st_size != before[0]:
                    raise OSError("the copy read back is not the whole file")
                why = bed_floor.check_every_plate(copy, name)
                thin = tower_shape.too_thin_in(copy)
            if self._file_identity(ftp, path) != before:
                raise OSError("the file changed while it was being checked")
            if before[2]:
                self._keep_verdict(key, why, thin)
            return why or stale or bed_verdicts.tell_once(self.identity["id"], path, thin)
        finally:
            try:
                ftp.quit()
            except Exception:  # noqa: BLE001 - the verdict is already decided; a failed goodbye changes nothing
                pass

    def _bed_check_sync(self, path: str, name: str, deadline: float) -> tuple[str, str] | None:
        for attempt in (1, 2):
            try:
                return self._bed_check_once(path, name, deadline)
            except Exception as e:  # noqa: BLE001 - ANY failure to check is a refusal, never a start
                log.warning("bed floor: could not check %s (try %d): %s: %s", path, attempt, type(e).__name__, e)
            if time.monotonic() > deadline:
                break
        return (f"PrinterPilot could not read {name} on the printer to check its bed temperature, and it does not start a "
                "file it has not checked.",
                "Check the printer is on and the file is still in its list, then try again.")

    def _remember_sent_verdict(self, stored: str, sent: Path) -> None:
        """The hub has just put ``sent`` on the printer as ``stored``: check the hub's own bytes and keep the verdict against
        the printer's copy, so the start that follows need not read it all back. Any doubt keeps nothing."""
        try:
            why = bed_floor.check_every_plate(sent, stored)
            path = f"{self._upload_dir()}/{stored}"
            ftp = self._ftp()
            try:
                size, when, exact = self._file_identity(ftp, path)
            finally:
                ftp.quit()
            if exact and size == sent.stat().st_size:
                self._keep_verdict((path, size, when), why)
        except Exception as e:  # noqa: BLE001 - nothing kept: the start reads the file from the printer itself
            log.info("bed floor: no verdict kept for %s: %s", stored, type(e).__name__)

    async def _check_bed_floor(self, name: str) -> None:
        """Refuse to start ``name`` unless the file the printer would run heats the bed to 50 C or more."""
        limit = self.BED_CHECK_LIMIT_S
        check = asyncio.to_thread(self._bed_check_sync, f"{self._upload_dir()}/{name}", name, time.monotonic() + limit)
        try:
            why = await asyncio.wait_for(check, limit)
        except asyncio.TimeoutError:               # the thread is left to fail on its own; nothing it finds starts a print
            why = (f"PrinterPilot could not read {name} on the printer within {limit / 60:g} minutes to check its bed "
                   "temperature, and it does not start a file it has not checked.",
                   "Start it on the printer's own screen, or slice it again in PrinterPilot and send it.")
        if why is not None:
            log.warning("bed floor refused starting %s: %s", name, why[0])
            raise BadArgs(why[0] + " Nothing was started.", why[1])

    async def _upload_gcode(self, local: Path, remote_name: str, size: int,
                            progress: Callable[[int, int], None] | None) -> str:
        """Send a sliced plate to the printer as the `.gcode.3mf` project it prints from.

        `size` is the LOCAL G-code's size and is deliberately not used for the transfer: the archive
        is smaller than the G-code inside it (51,802 bytes for a 439,222-byte plate, measured on the
        real A1), so the free-space check `Driver.upload_gcode` ran against the G-code is the
        conservative one and is left alone. What is checked against the printer is the size of the
        thing actually sent, and `progress` likewise counts WIRE bytes -- the queue's own total
        starts as the G-code's size and is corrected to the archive's by the first callback, which
        is the honest number for a progress bar because it is the one being transferred.

        A file that is ALREADY a Bambu project is sent as it is -- the user can drop a Bambu Studio export in
        the queue, and wrapping an archive in an archive would hand the printer a project whose `plate_1.gcode`
        is a zip.
        """
        if "/" in remote_name or remote_name in ("", ".", ".."):
            raise BadArgs("bad file name", "Use a plain file name.")
        from ..slicer import bambu_projects
        filed = await asyncio.to_thread(bambu_projects.find_for, local)
        with tempfile.TemporaryDirectory(prefix="pp-bambu-") as tmp:
            if bambu_3mf.looks_like_a_bambu_project(local):
                send, name = local, remote_name
            elif filed is not None:
                # A BAMBU STUDIO SLICE (slicer/bambu_cli.py): its own project goes, not the hub's one-filament wrapper,
                # because only Bambu's project carries every filament, the tool each is on and the object ids.
                name = _job_stem(remote_name) + PROJECT_SUFFIX
                send = filed[0]
            else:
                # Strip EVERY trailing job suffix, not one of each: a G-code file the customer has named
                # `x.gcode.3mf` would otherwise be stored as `x.gcode.gcode.3mf` (independent review). Bounded by the
                # fact that each pass removes at least one character.
                name = _job_stem(remote_name) + PROJECT_SUFFIX
                send = Path(tmp) / name
                try:
                    await asyncio.to_thread(bambu_3mf.wrap, local, send)
                except bambu_3mf.PackageError as e:
                    raise DriverError(e.reason, e.fix) from e
            # REFUSED BEFORE A BYTE IS SENT: a project whose model id is blank or another printer's is turned down by the
            # printer at the start (0502-4014, H3C). Saying so here keeps it off the printer altogether.
            cid = bambu_models.catalogue_id(self.identity.get("model"))
            expected = {code for code, m in bambu_models.MODEL_CODES.items() if m == cid} if cid else set()
            problem = await asyncio.to_thread(bambu_3mf.model_id_problem, send, expected,
                                              str(self.identity.get("name") or self.identity.get("model") or "printer"))
            if problem is not None:
                raise BadArgs(problem.reason, problem.fix)
            wire = send.stat().st_size
            try:
                stored = await asyncio.to_thread(self._store_sync, send, name, wire, progress)
            except DriverError:
                raise
            except (OSError, ssl.SSLError, EOFError) as e:
                raise PrinterOffline(
                    f"Lost contact with the printer while sending the file: {type(e).__name__}.",
                    "Check the printer is on and on the network. The file was not started.") from e
            except FTPError as e:
                # The printer's file server answered with an error (a transfer it stopped taking, a full card, a refused login).
                # Never "something unexpected", and never its raw code ("426 Failure reading network stream") on his phone either:
                # plain words there, the printer's own words in the log.
                log.warning("%s refused or dropped an upload: %s", self.identity.get("id"), str(e).strip()[:200])
                raise DriverError("the printer stopped receiving it partway through", "Nothing was started.") from e
            await asyncio.to_thread(self._remember_sent_verdict, stored, send)
        if filed is not None:
            self._remember_project(stored, filed[0], filed[1])
        elif bambu_3mf.looks_like_a_bambu_project(local):
            # A BAMBU PROJECT THE HUB DID NOT SLICE (one sliced in Bambu Studio, or by its command line): the project
            # itself names every filament and the tool each was sliced for, so the mapped start reads them from it. It
            # carries no tray choice, so the start must be given one (`trays`); nothing is guessed.
            self._remember_project(stored, local, {})
        if stored in self._sent_projects:
            self._sent_projects[stored]["size"] = wire       # a record is for this file, not for any file of this name
            self._keep_project(stored)
        return stored

    async def uploaded_files(self) -> list[dict[str, Any]]:
        """The job files in the folder this driver uploads to (`_upload_dir`), the only folder a start can name."""
        folder = self._upload_dir() or "/"
        return [r for r in await self.list_files() if (str(r.get("path") or "").rpartition("/")[0] or "/") == folder]

    def remember_on_printer(self, stored: str, local: Path) -> None:
        """A job already on the printer as `stored` whose copy on the hub is `local` (the queue sent it earlier, or it
        was put there by hand and adopted): remembered exactly as `_upload_gcode` remembers one it has just sent, so a
        mapped start knows its filaments and tools. Blocking; reads only the hub's own file."""
        from ..slicer import bambu_projects
        filed = bambu_projects.find_for(local)
        if filed is not None:
            self._remember_project(stored, filed[0], filed[1])
        elif bambu_3mf.looks_like_a_bambu_project(local):
            self._remember_project(stored, local, {})

    def _remember_project(self, stored: str, project: Path, meta: dict[str, Any]) -> None:
        from ..slicer import bambu_cli
        try:
            info = bambu_cli.read_slice_info(project)
        except Exception:  # noqa: BLE001 - an unreadable project has nothing to map; the start then refuses in words
            log.exception("could not read the Bambu Studio project sent as %s", stored)
            return
        self._sent_projects[stored] = {"project": str(project), "meta": dict(meta), "filaments": info["filaments"],
                                       "objects": info["objects"], "md5": info.get("gcode_md5"),
                                       "slice_meta": info.get("meta") or {}}
        self._keep_project(stored)

    def _project_for(self, name: str) -> dict[str, Any] | None:
        """What the hub knows about a project it sent under ``name``: from this run, else re-found on disk by the
        hub's own filed copy of the same name's plate (`bambu_projects`). None for a file the hub did not slice."""
        if name not in self._sent_projects:
            kept = self._kept_projects().get(name)
            if kept:
                self._sent_projects[name] = kept
        return self._sent_projects.get(name)

    def _kept_projects_file(self) -> Path:
        return paths.data_dir() / f"bambu-sent-{self.identity['id']}.json"

    def _kept_projects(self) -> dict[str, Any]:
        try:
            d = json.loads(self._kept_projects_file().read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _keep_project(self, stored: str) -> None:
        """What a mapped start needs to know about a file the hub put on this printer outlives the hub's restarts."""
        d = self._kept_projects()
        d.pop(stored, None)
        d[stored] = self._sent_projects[stored]
        while len(d) > 200:
            d.pop(next(iter(d)))
        try:
            self._kept_projects_file().parent.mkdir(parents=True, exist_ok=True)
            tmp = self._kept_projects_file().with_suffix(".tmp")      # swapped in whole: a cut-short write loses nothing
            tmp.write_text(json.dumps(d), encoding="utf-8")
            os.replace(tmp, self._kept_projects_file())
        except (OSError, TypeError) as e:
            log.warning("could not keep what was sent as %s: %s", stored, type(e).__name__)

    def mapped_start_plan(self, name: str, *, trays: Any = None,
                          allow_colour_mismatch: bool = False) -> dict[str, Any]:
        """For a multi-tool start: the mapping arrays and the pairs, checked against the trays loaded NOW. Raises
        ``bambu_mapping.MappingProblem``. ``trays`` (filament id -> tray slot) overrides the trays chosen at slicing."""
        rec = self._project_for(name)
        if rec is None:
            raise bambu_mapping.MappingProblem(
                "PrinterPilot did not slice this file for this printer, so it does not know which tray each colour "
                "should come from.", "Slice it in PrinterPilot for this printer, or start it from the printer's screen.")
        chosen_raw = trays if trays is not None else (rec["meta"].get("trays") or {})
        try:
            chosen = {int(k): int(v) for k, v in dict(chosen_raw).items()}
        except (TypeError, ValueError):
            raise BadArgs("trays must map each filament number to a tray slot",
                          "Choose a tray for each colour.") from None
        layout = self._tool_layout()
        st = self.snapshot_state()
        tools = tools_from_state(st, layout) or []
        by_slot = {(t["ams_slot"]["unit"], t["ams_slot"]["tray"]): t["index"] for t in tools if t.get("ams_slot")}
        live = bambu_mapping.loaded_trays(st, by_slot)
        return bambu_mapping.check_and_map(rec["filaments"], chosen, live, allow_colour_mismatch=allow_colour_mismatch)

    def needs_tray_mapping(self) -> bool:
        """A start on this printer must say which tray takes each colour (the queue asks before it uploads)."""
        return self._multi_tool()

    def _local_project(self, path: Path) -> dict[str, Any] | None:
        """The project a queued file will be sent as: the hub's filed slice of it, else the file itself when it is a Bambu
        project the hub did not slice (no tray choice is recorded for that one; the start must be given `trays`)."""
        from ..slicer import bambu_cli, bambu_projects
        filed = bambu_projects.find_for(path)
        if filed is None:
            if not bambu_3mf.looks_like_a_bambu_project(Path(path)):
                return None
            filed = (Path(path), {})
        try:
            info = bambu_cli.read_slice_info(filed[0])
        except (OSError, KeyError, zipfile.BadZipFile):
            return None
        return {"project": str(filed[0]), "meta": filed[1], "filaments": info["filaments"],
                "objects": info["objects"], "md5": info.get("gcode_md5"), "slice_meta": info.get("meta") or {}}

    async def local_file_tools(self, path: Path) -> dict[str, Any]:
        """`file_tools` for a file still on the HUB (a queued job), so the trays can be confirmed before anything is sent."""
        if not self._multi_tool():
            return {"file": Path(path).name, "needs_mapping": False, "tool_count": 1, "head_count": 1, "heads": [],
                    "tools": []}
        rec = await asyncio.to_thread(self._local_project, Path(path))
        return tools_view(Path(path).name, rec["filaments"] if rec else None,
                          (rec or {}).get("meta", {}).get("trays") or {}, self.trays(), (rec or {}).get("slice_meta"))

    def check_local_start(self, path: Path, *, trays: Any = None, allow_colour_mismatch: bool = False) -> dict[str, Any]:
        """The same check a start makes, against a file still on the hub: run BEFORE uploading, so a wrong or missing
        tray is said at once and nothing is sent. Raises ``bambu_mapping.MappingProblem``."""
        rec = self._local_project(Path(path))
        if rec is None:
            raise bambu_mapping.MappingProblem(
                "This file was not sliced by PrinterPilot for this printer, so the hub does not know which tray each "
                "colour should come from.", "Prepare it in PrinterPilot for this printer, choosing the trays.")
        key = "__local__"
        self._sent_projects[key] = rec
        try:
            return self.mapped_start_plan(key, trays=trays, allow_colour_mismatch=allow_colour_mismatch)
        finally:
            self._sent_projects.pop(key, None)

    def trays(self) -> list[dict[str, Any]]:
        """Every loaded tray, with the numbers a mapped start needs (`bambu_mapping.loaded_trays`). Read-only."""
        st = self.snapshot_state()
        tools = tools_from_state(st, self._tool_layout()) or []
        by_slot = {(t["ams_slot"]["unit"], t["ams_slot"]["tray"]): t["index"] for t in tools if t.get("ams_slot")}
        return bambu_mapping.loaded_trays(st, by_slot)

    async def file_tools(self, path: str) -> dict[str, Any]:
        """BEFORE STARTING, on a multi-tool Bambu: the colours the file needs and the trays loaded, in the same shape as
        the Moonraker route (HUB-API-EXTENSIONS §6) with a head = a tray (`head` is the tray's `slot`). Read-only."""
        if not self._multi_tool():
            return {"file": path, "needs_mapping": False, "tool_count": 1, "head_count": 1, "heads": [], "tools": []}
        name = path.rsplit("/", 1)[-1]
        rec = self._project_for(name)
        return tools_view(path, rec["filaments"] if rec else None, (rec or {}).get("meta", {}).get("trays") or {},
                          self.trays(), (rec or {}).get("slice_meta"))

    def _start_name(self, file: Any) -> str:
        """The name a start publishes and checks. The queue names a job by its name; the app's file list by its path
        (``/x.gcode.3mf``, ``/cache/x.3mf``). A path is taken only from the folder a start runs from (``_upload_dir``):
        the same name in any other folder is a different file, and is never swapped for the one that would print."""
        name = str(file or "")
        if "/" in name:
            folder, _, name = ftp_job_path(name).rpartition("/")
            if (folder or "/") != (self._upload_dir() or "/"):
                raise BadArgs("PrinterPilot cannot start a file from that folder on this printer.",
                              "Start it on the printer's own screen.")
        if not name or "\\" in name or name in (".", ".."):
            raise BadArgs("bad file name", "Pick a file from the printer's file list.")
        return name

    # ---- WRITE PATH: only the executor calls this -----------------------------------------------
    def build_message(self, action: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Return (kind, payload) for an action. Pure, so it is testable without a printer."""
        if action in ("pause", "resume", "stop"):
            return "print", {"print": {"sequence_id": "0", "command": action}}
        if action == "start":
            name = self._start_name(args.get("file"))
            if not name.lower().endswith(JOB_SUFFIXES):
                raise BadArgs("that is not a job file",
                              "A Bambu printer prints a .3mf project or a .gcode file.")
            # Read from the state the driver already holds, so this stays a function of its inputs
            # and sends nothing. `_upload_gcode` does not pass the mapping down: the queue calls
            # `send("start", {"file": stored})` with the name and nothing else, and the executor
            # asks `commands_for` for the same action moments earlier, so BOTH have to reach the
            # same answer from the same place or the audit record describes a command that was not
            # the one sent.
            if self._multi_tool():
                # A MAPPED START (bambu_mapping.py). Which tray -- and so which PrintTool -- takes each colour is the
                # customer's, chosen when the file was sliced and CONFIRMED for this start (`mapping_confirmed`). A
                # start without that confirmation is refused, never guessed: a wrong guess prints the plate in the wrong
                # colours for hours (tool_map.py's U1 incident).
                trays = args.get("trays")
                confirmed = args.get("mapping_confirmed") is True
                m, rows = args.get("mapping"), args.get("tools")
                if trays is None and isinstance(m, list) and isinstance(rows, list) and len(m) == len(rows) and m:
                    # The app's existing colour picker (HUB-API-EXTENSIONS §6, `files/tools`): one chosen head per
                    # row, and here a head IS a tray slot and a row's `tool` is filament number - 1. The customer
                    # picked each one on screen, which is the confirmation.
                    try:
                        trays = {int(r) + 1: int(h) for r, h in zip(rows, m)}
                    except (TypeError, ValueError):
                        raise BadArgs("mapping and tools must be lists of numbers", "Pick a tray for each colour.") from None
                    confirmed = True
                if not confirmed:
                    raise BadArgs("Which tray each colour comes from has not been confirmed for this start.",
                                  "Check the trays for each colour, then start again with them confirmed.")
                try:
                    plan = self.mapped_start_plan(name, trays=trays,
                                                  allow_colour_mismatch=args.get("allow_colour_mismatch") is True)
                except bambu_mapping.MappingProblem as e:
                    raise BadArgs(e.reason, e.fix) from e
                rec = self._project_for(name) or {}
                return "print", bambu_mapping.project_file_payload_multi(
                    name, md5=rec.get("md5"), ams_mapping=plan["ams_mapping"], ams_mapping2=plan["ams_mapping2"],
                    url_prefix=self._url_prefix(), plate_gcode=bambu_3mf.PLATE_GCODE)
            use_ams, mapping = ams_choice(self.snapshot_state())
            return "print", project_file_payload(name, use_ams=use_ams, ams_mapping=mapping, url_prefix=self._url_prefix())
        if action == "speed":
            lvl = _speed_level_bambu_can_express(args)
            return "print", {"print": {"sequence_id": "0", "command": "print_speed", "param": str(lvl)}}
        if action == "light":
            mode = "on" if args.get("on") else "off"
            if args.get("mode") == "flashing" and args.get("on"):
                mode = "flashing"   # the real ledctrl flash mode; never on the pre-approved list
            elif args.get("mode"):
                raise BadArgs("unknown light mode", "Use on, off or flashing.")
            return "system", {"system": {"sequence_id": "0", "command": "ledctrl",
                                         "led_node": "chamber_light", "led_mode": mode,
                                         "led_on_time": 500, "led_off_time": 500,
                                         "loop_times": 0, "interval_time": 0}}
        if action == "fan":
            pin = FAN_PINS.get(str(args.get("name", "")))
            if pin is None:
                raise BadArgs("unknown fan", "Use part, aux or chamber.")
            s = round(_num(args, "pct", 0, 100) * 255 / 100)
            return "print", {"print": {"sequence_id": "0", "command": "gcode_line", "param": f"M106 P{pin} S{s}\n"}}
        if action == "temp":
            heater = str(args.get("heater", ""))
            nozzle_max, bed_max = self._temp_limits()
            if heater in ("extruder", "nozzle"):
                if args.get("tool") not in (None, "", "nozzle") and self._multi_tool():
                    # The app sends the row's id as `tool` when a printer has several. `M104` on a Bambu sets the nozzle
                    # IN THE HEAD; which of the nine that is cannot yet be read for certain, so a request for one
                    # particular tool is refused rather than sent to whichever tool happens to be mounted.
                    raise Unsupported("Setting one particular tool's temperature on this printer is not built yet.",
                                      "Set it on the printer's screen.")
                return "print", {"print": {"sequence_id": "0", "command": "gcode_line",
                                           "param": f"M104 S{_num(args, 'target', 0, nozzle_max)}\n"}}
            if heater in ("heater_bed", "bed"):
                return "print", {"print": {"sequence_id": "0", "command": "gcode_line",
                                           "param": f"M140 S{_num(args, 'target', 0, bed_max)}\n"}}
            raise BadArgs("unknown heater")
        if action == "exclude_object":
            return "print", skip_objects_payload(args.get("names"))
        if action == "slot_colour":
            # Wave 3a, the ONE new printer command: set a tray's colour (see bambu_mapping "SET A REEL'S COLOUR").
            try:
                return "print", bambu_mapping.slot_colour_payload(self.snapshot_state(), args.get("slot"),
                                                                  args.get("colour_hex"), self._model_key())
            except bambu_mapping.ColourProblem as e:
                raise BadArgs(e.reason, e.fix) from e
        if action == "gcode":
            # THE ONE BAN BY OMISSION IN THIS FILE, until then. `ACTIONS` is a closed list of typed actions and
            # that is fine everywhere else, because `gcode` is the escape hatch that makes the list a vocabulary
            # rather than a limit -- anything the printer's own command language can say goes through it. Bambu
            # had no `gcode` case, so on this family alone the closed list WAS the limit. Nothing had to be
            # invented to fix it: `gcode_line` is the same MQTT command this method already uses for M106, M104
            # and M140 three cases up. It is pre-approved for nothing, so mid-print every line goes to a card,
            # and M112 / FIRMWARE_RESTART / RESTART need one in every state (`executor.ALWAYS_CONFIRM_WORDS`).
            line = str(args.get("line", "")).strip()
            if not line or "\n" in line or "\r" in line or "\x00" in line:
                raise BadArgs("gcode must be a single non-empty line",
                              "Type one G-code line.")
            return "print", {"print": {"sequence_id": "0", "command": "gcode_line",
                                       "param": f"{line}\n"}}
        raise Unsupported(action, f"'{action}' is not available on Bambu printers from the hub yet.")

    @staticmethod
    def form_of(payload: dict[str, Any]) -> str:
        """Canonical command form of an MQTT payload, matched against safety_profiles.json."""
        if "system" in payload:
            s = payload["system"]
            return f"BAMBU_LEDCTRL NODE={s['led_node']} MODE={s['led_mode']}"
        p = payload["print"]
        if p["command"] == "gcode_line":
            return p["param"].strip()
        if p["command"] == "print_speed":
            return f"BAMBU_PRINT_SPEED LEVEL={p['param']}"
        if p["command"] == "ams_filament_setting":
            return bambu_mapping.slot_colour_form(payload)
        if p["command"] == "skip_objects":
            return "BAMBU_SKIP_OBJECTS IDS=" + ",".join(str(i) for i in p["obj_list"])
        if p["command"] == "project_file":
            # The form NAMES THE SPOOL CHOICE, and that is the point of it. A start whose mapping is
            # wrong prints the whole plate in the wrong colour for hours, and the audit record is
            # what makes that answerable after the fact instead of a mystery. Moonraker's
            # `HTTP_PRINT_START ... MAPPING=` does the same for the same reason.
            ams = ",".join(str(h) for h in p.get("ams_mapping") or []) or "none"
            return f"BAMBU_PROJECT_FILE FILE={p['subtask_name']} AMS={ams}"
        return f"BAMBU_{p['command'].upper()}"

    def _require_capability(self, action: str) -> None:
        needed = {"temp": "temps", "fan": "fans", "gcode": "gcode_console",
                  "delete_file": "delete_files", "exclude_object": "skip_objects",
                  "slot_colour": "set_slot_colour"}.get(action, action)
        if needed not in self.capabilities:
            raise Unsupported(action, f"This printer does not support '{action}' from the hub.")

    def colour_locked(self, args: dict[str, Any]) -> str | None:
        """Why this tray's colour may not be set now, or None. A tray the RUNNING job uses is refused even with a confirmed
        card (the executor answers 409)."""
        st = self.snapshot_state()
        if st.get("gcode_state") not in ("RUNNING", "PREPARE", "PAUSE"):
            return None
        s = _int(args.get("slot"))
        if s is not None and s in bambu_mapping.job_slots(st, _feeding_slot(st)):
            return "That reel is feeding the print."
        return None

    def commands_for(self, action: str, args: dict[str, Any]) -> list[str]:
        self._require_capability(action)
        if action == "delete_file":
            return [f"DELETE_FILE {ftp_job_path(args.get('path'))}"]
        return [self.form_of(self.build_message(action, args)[1])]

    def _delete_sync(self, path: str) -> None:
        ftp = self._ftp()
        try:
            ftp.delete(path)
        finally:
            try:
                ftp.quit()
            except Exception:
                pass

    async def _delete_file(self, path: str) -> dict[str, Any]:
        """Remove one job file from the printer's storage over FTPS. The file of the job that is running is refused in
        words first: it is the one the printer is reading."""
        st = self.snapshot_state()
        running = str(st.get("subtask_name") or "")
        name = path.rsplit("/", 1)[-1]
        if running and st.get("gcode_state") in ("RUNNING", "PREPARE", "PAUSE") and (
                name == running or name.split(".", 1)[0] == running.split(".", 1)[0]):
            raise DriverError("That file is printing right now, so it cannot be deleted.",
                              "Delete it once this print has finished or been cancelled. Nothing was deleted.")
        try:
            await asyncio.to_thread(self._delete_sync, path)
        except FTPPermError as e:
            raise DriverError(f"the printer refused: {e}", "Refresh the file list. Nothing else was touched.") from e
        except (OSError, ssl.SSLError, EOFError, FTPError) as e:
            raise PrinterOffline(f"cannot reach the printer's storage: {type(e).__name__}",
                                 "Refresh the file list to see whether it went.") from e
        return {"ok": True, "deleted": path}

    async def send(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        self._require_capability(action)
        if action == "delete_file":
            return await self._delete_file(ftp_job_path(args.get("path")))
        _, payload = self.build_message(action, args)
        if self._client is None or not self._connected:
            raise PrinterOffline("not connected", "The hub lost its connection to the printer.")
        if action == "exclude_object":
            return await self._send_skip(payload)
        if action == "start":
            return await self._checked_start(args)
        return await self._send_and_hear(payload)

    def _refuse_start_unless_free(self, busy: str) -> None:
        if self.snapshot_state().get("gcode_state") in ("RUNNING", "PREPARE", "PAUSE"):
            raise DriverError(busy, "It was not started. Try again when it is free and its bed is clear.")
        if paths.kill_switch_active():
            raise DriverError("The PrinterPilot kill switch is on, so nothing was started.",
                              "Switch it off, then start again.")

    async def _checked_start(self, args: dict[str, Any]) -> dict[str, Any]:
        """The bed floor, then the start. A busy printer is asked for no file at all. Reading a big file takes a while, so
        the same things are asked again afterwards: the printer still free, the kill switch still off, and the trays still
        what the start says (`build_message` afresh). One start at a time: a second tap must not become a second start."""
        if self._starting:
            raise DriverError("A start is already being checked on this printer.", "Wait for it to finish.")
        self._starting = True
        try:
            self._refuse_start_unless_free("The printer is busy.")
            await self._check_bed_floor(self._start_name(args.get("file")))
            self._refuse_start_unless_free("The printer became busy while the file was being checked.")
            _, payload = self.build_message("start", args)
            if self._client is None or not self._connected:
                raise PrinterOffline("not connected", "The hub lost its connection to the printer.")
            return await self._send_and_hear(payload)
        finally:
            self._starting = False

    async def _send_and_hear(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Publish a control command and report what the PRINTER said, not merely that the message left.

        Previously, this returned `ok` on a successful publish, so the H3C's refusal of a speed change (HMS 0500_0500_0001_0007, "MQTT Command verification failed") reached
        the user as "Sent". Now: a reply whose `result` is a failure, or that HMS showing with no "success" reply by the end of the wait, is `outcome: rejected` with the
        printer's reason, which the executor turns into an error the app shows. But an HMS that was ALREADY showing before we sent, with no answer at all, is `outcome:
        unconfirmed` ("no confirmation, check the printer's screen"), never a refusal. A "success" reply ends the wait early. No reply within `COMMAND_REPLY_WAIT_S` is
        still reported as sent: the A1 does not always answer, and it does act."""
        kind = "system" if "system" in payload else "print"
        key = (kind, str(payload[kind].get("command")))
        # A sequence id of our own, so a late answer to an EARLIER command of the same name (ours, Handy's or
        # Studio's) is not taken for this one's. A reply that carries no sequence id is still accepted for REPORTING,
        # but only one carrying ours is evidence to LEARN from.
        seq = self._next_seq()
        payload = {kind: {**payload[kind], "sequence_id": seq}}
        hms_before = self._verify_hms_known_up()
        with self._lock:
            self._replies.pop(key, None)
        info = self._client.publish(f"device/{self.serial}/request", json.dumps(payload), qos=1)
        await asyncio.to_thread(info.wait_for_publish, 10)
        if not info.is_published():
            return {"ok": False, "outcome": "no_effect", "reason": "The command did not reach the printer."}
        deadline = time.monotonic() + COMMAND_REPLY_WAIT_S
        reply: dict[str, Any] | None = None
        while True:
            with self._lock:
                reply = dict(self._replies[key]) if key in self._replies else None
                hms_now = _has_verify_hms(self._state.get("hms"))
            if reply is not None and "sequence_id" in reply and str(reply["sequence_id"]) != seq:
                reply = None        # someone else's answer
            # The verify-failed HMS stays up until it is cleared on the printer, so one already showing is NOT
            # proof this command was accepted: unless the printer positively answers "success", it counts as
            # refused. (A printer showing it is enforcing signatures; this one was not signed.)
            refused_by_hms = hms_now and not (reply is not None and not _reply_failed(reply))
            if _reply_failed(reply) or (refused_by_hms and time.monotonic() >= deadline):
                proof = self._refusal_proof(reply, seq, hms_before, hms_now)
                if proof or _is_verify_failure(reply):
                    return self._signed_refusal("the command", reply, proof)
                if not _reply_failed(reply):
                    # NO ANSWER, AND ONLY A VERIFY HMS THAT WAS ALREADY SHOWING BEFORE WE SENT (review). That HMS may be
                    # left over from an earlier refusal, so it does not show this command was refused: saying "Nothing
                    # was changed; the print carries on" could be false for a Stop that worked. Say what we know, and
                    # learn nothing.
                    return self._unconfirmed(reply)
                why = str((reply or {}).get("reason") or (reply or {}).get("err_code") or "").strip()
                return {"ok": False, "outcome": "rejected", "printer_reply": reply,
                        "reason": "The printer refused the command" + (f": {why}." if why else ".")}
            if reply is not None or time.monotonic() >= deadline:
                break
            await asyncio.sleep(COMMAND_REPLY_POLL_S)
        if reply is not None and str(reply.get("sequence_id") or "") == seq \
                and str(reply.get("result") or "").lower() == "success":
            # Our own unsigned command, answered "success" by name: the printer has just proved it takes them.
            self._forget_signed(f"it answered success to {key[1]} sequence {seq}")
        return {"ok": True, **({"printer_reply": reply} if reply is not None else {})}

    def _unconfirmed(self, reply: dict[str, Any] | None) -> dict[str, Any]:
        """The printer did not answer, and the only sign of a refusal is a verify HMS that was already up before the
        command was sent. Not a refusal (nothing is learned, no `refusal` key) and not "nothing changed"."""
        return {"ok": False, "outcome": "unconfirmed", "printer_reply": reply,
                "reason": ("No confirmation from the printer. It is still showing a \"command verification failed\" "
                           "warning from earlier, so PrinterPilot cannot tell whether it took this command."),
                "fix": "Check the printer's screen to see whether it did."}

    def _next_seq(self) -> str:
        self._seq += 1
        return f"pp{int(time.time()) % 100000}{self._seq}"

    @staticmethod
    def _refusal_proof(reply: dict[str, Any] | None, seq: str, hms_before: bool, hms_now: bool) -> str | None:
        """Why a refusal is PROVABLY OUR command's, or None. Only these two are evidence to learn from (review): the
        printer's refusal code on a reply carrying the sequence id we sent, or the verify HMS appearing in our reply
        window after the hub had seen it absent. Never another client's reply, never a "verif" word alone, never an
        HMS that was already showing."""
        if reply is not None and str(reply.get("sequence_id") or "") == seq and _reply_failed(reply) \
                and _is_verify_code(reply):
            return f"err_code {VERIFY_FAILED_ERR_CODE} on our sequence {seq}"
        if hms_now and not hms_before:
            return "HMS 0500_0500_0001_0007 appeared in our reply window"
        return None

    def _signed_refusal(self, what: str, reply: dict[str, Any] | None, proof: str | None) -> dict[str, Any]:
        """The result for a command the printer refused because it was not signed by a Bambu app, said plainly: a
        refusal with the Developer Mode fix, never "no effect". Remembered (`_learn_signed`) ONLY with `proof`, and
        only then marked `refusal` for the audit line; a refusal we cannot tie to our own command teaches nothing."""
        name = str(self.identity.get("name") or self.identity.get("model") or "The printer")
        out = {"ok": False, "outcome": "rejected", "printer_reply": reply,
               "reason": (f"{name} refused {what}: it only takes commands signed by Bambu's own apps, and "
                          "PrinterPilot's are not signed. Nothing was changed; the print carries on."),
               "fix": DEVELOPER_MODE_FIX}
        if proof:
            self._learn_signed(f"refused {what}: {proof}")
            out["refusal"] = REFUSAL_SIGNED_ONLY
        return out

    async def _send_skip(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send a `skip_objects` request and report what the PRINTER did about it, not merely that it left.

        `outcome` is one of: `accepted` (the printer's own `s_obj` now lists every id asked for -- the only evidence
        that counts), `rejected` (the printer answered with a failure, or refused it as unsigned; its words or ours
        are in `reason`), `no_effect` (it did not list them within `SKIP_CONFIRM_WAIT_S`, or they were already skipped,
        or the message never left). The executor turns the last two into an error the app shows, and writes the
        outcome to the audit log."""
        ids = [str(i) for i in payload["print"]["obj_list"]]
        seq = self._next_seq()
        payload = {"print": {**payload["print"], "sequence_id": seq}}
        before = {str(i) for i in (self.snapshot_state().get("s_obj") or [])}
        hms_before = self._verify_hms_known_up()
        with self._lock:
            self._skip_reply = None
        info = self._client.publish(f"device/{self.serial}/request", json.dumps(payload), qos=1)
        await asyncio.to_thread(info.wait_for_publish, 10)
        base = {"ok": False, "ids": ids}
        if not info.is_published():
            return {**base, "outcome": "no_effect", "reason": "The request did not reach the printer."}
        if set(ids) <= before:
            return {**base, "outcome": "no_effect",
                    "reason": "The printer already lists that object as skipped, so nothing changed."}
        deadline = time.monotonic() + SKIP_CONFIRM_WAIT_S
        while True:
            now_skipped = {str(i) for i in (self.snapshot_state().get("s_obj") or [])}
            with self._lock:
                reply = dict(self._skip_reply) if self._skip_reply else None
                hms_now = _has_verify_hms(self._state.get("hms"))
            if reply is not None and "sequence_id" in reply and str(reply["sequence_id"]) != seq:
                reply = None        # an answer to someone else's skip
            result = str((reply or {}).get("result") or "").lower()
            proof = self._refusal_proof(reply, seq, hms_before, hms_now)
            if result in ("fail", "failed", "error"):
                if proof or _is_verify_failure(reply):
                    return {**base, **self._signed_refusal("the skip", reply, proof)}
                # ANY OTHER FAILURE IS THE PRINTER'S OWN REASON, and teaches nothing about signatures, even with an
                # old verify HMS still listed (review).
                why = str(reply.get("reason") or reply.get("err_code") or "").strip()
                return {**base, "outcome": "rejected", "printer_reply": reply,
                        "reason": "The printer refused the skip" + (f": {why}" if why else ".")}
            if set(ids) <= now_skipped:
                return {"ok": True, "ids": ids, "outcome": "accepted", "printer_reply": reply,
                        "skipped": sorted(now_skipped, key=lambda x: (len(x), x))}
            # THE A1: no reply to the skip at all, just the verify HMS appearing. That is a refusal, not "no effect",
            # and it is final: the object will not be skipped however long we wait.
            if proof and result != "success":
                return {**base, **self._signed_refusal("the skip", reply, proof)}
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(SKIP_POLL_S)
        ack = " It acknowledged the request but did not list the object as skipped." if result == "success" else \
              " It did not answer."
        if hms_now and result != "success":
            # An HMS that was already up is not evidence this skip was refused: say what we saw, learn nothing.
            ack += (" It is still showing a \"command verification failed\" warning from earlier, so it may have "
                    "refused this too; check the printer's screen.")
        return {**base, "outcome": "no_effect", "printer_reply": reply,
                "reason": "The printer did not skip the object." + ack}


def _speed_level_bambu_can_express(args: dict[str, Any]) -> int:
    """The Bambu speed LEVEL for a requested percentage, or an honest refusal naming the four.

    This is the distinction the whole change turns on. The old `_num(args, "pct", 50, 150)` read as a policy
    window and refused 166% -- a setting the printer HAS. The real limit is that a Bambu has four discrete
    speed settings and no continuous control, so a request outside the span of those four is not something we
    are declining, it is something the protocol cannot say. The refusal therefore lists what IS possible
    (it is their printer: never just "computer says no") instead of quoting a range.

    Inside the span the NEAREST level is used, which is how this has always worked -- but level 4 is only a
    candidate when the request is ABOVE the percentage the safety profile pre-approves. Two simpler rules were
    tried and both are wrong, and the second one was wrong on this machine for an hour until a reviewer
    checked it against the app's own slider:

      * Nearest over all four levels turns a request for 150% into the 166% setting: faster than
        anyone asked for, and past the very ceiling the profile exists to hold.
      * Highest-at-or-below over all four fixes that and breaks the ORDINARY range instead. 80, 85, 90 and 95
        all become Silent 50%, and 115 and 120 become Standard 100%. A request for 90% halving the speed of a
        live print on a Bambu A1 is a far worse bug than an unreachable fourth setting, and the docstring
        here claimed the opposite had been checked.

    So: AT OR BELOW THE CEILING nothing changes meaning at all -- every percentage the app's slider
    can produce up to 150 lands on the level it always did. Above it the fourth setting becomes
    reachable, which is a deliberate change and not a no-op: the slider goes to 250, and 155 to 166
    used to be refused outright and now choose Ludicrous, while above 166 is still refused. Getting
    there always costs a card, because the profile pre-approves 50-150 only.
    """
    try:
        v = int(float(args.get("pct")))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise BadArgs("pct must be a number") from None
    if not SPEED_LEVELS[0][1] <= v <= SPEED_LEVELS[-1][1]:
        options = ", ".join(f"{SPEED_LABELS[lvl]} {pct}%" for lvl, pct in SPEED_LEVELS)
        raise Unsupported(
            f"speed {v}%",
            f"This printer has four speed settings and nothing in between: {options}. "
            f"{v}% is not one it can be set to.")
    candidates = ([lp for lp in SPEED_LEVELS if lp[1] <= PREAPPROVED_SPEED_MAX_PCT]
                  if v <= PREAPPROVED_SPEED_MAX_PCT else list(SPEED_LEVELS))
    return min(candidates, key=lambda lp: abs(lp[1] - v))[0]


def _num(args: dict[str, Any], key: str, lo: int, hi: int) -> int:
    try:
        v = int(float(args.get(key)))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise BadArgs(f"{key} must be a number") from None
    if not lo <= v <= hi:
        raise BadArgs(f"{key} must be between {lo} and {hi}")
    return v
