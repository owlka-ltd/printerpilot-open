"""The printer page's extra panels: console log, command catalogue, temperature history, system, mesh profiles.

on build 32's printer page (opened from a card's "Printing >"), and before that

Everything here is PURE: it turns what Moonraker answered into the hub's contract shapes, so each mapper is a unit test
with the printer's real reply as its input. Nothing in this module talks to a printer, and nothing here sends a
command. The routes that use it are GETs (`server.py`); every write still goes through `executor.py`.

The shapes are documented in `docs/HUB-API-EXTENSIONS.md` §"Printer page panels".
"""
from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------------------------------------------------
# Command catalogue (the console's autocomplete and the Macros section)
# ---------------------------------------------------------------------------------------------------------------------

#: Commands that only READ or only change something trivially reversible. A macro button for one of these runs on one
#: tap; every other macro button asks "Run X?" first, in the app, BEFORE it is sent. This is not the hub's mid-print gate
#: -- that stays the safety profile, which cards anything unverified while printing -- it is the idle-time "are you
#: sure" for a button whose effect nobody on this side has read. Data, not policy: extend it as macros are checked.
QUIET_COMMANDS = frozenset({
    "STATUS", "HELP", "GET_POSITION", "QUERY_ENDSTOPS", "QUERY_PROBE", "QUERY_FILAMENT_SENSOR", "M114", "M115",
    "M117", "M118", "BED_MESH_OUTPUT", "GET_TIMELAPSE_SETUP", "PAUSE", "RESUME", "MAINLED_ON", "MAINLED_OFF",
    "OBICO_LINK_STATUS", "CHECK_FILAMENT_STATUS", "CHECK_FILAMENT_SENSOR", "HELLO_WORLD",
})

#: Words that sort a macro into a section of the page. First match wins; anything else is "other". Plain substrings of the
#: upper-cased name, chosen from the 62 macros on an SV08 Max and the 115 on a Snapmaker U1 (read-only).
KIND_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("filament", ("FILAMENT", "FEED", "PURGE", "M600", "EXTRUDE", "RETRACT", "FLUSH", "DISCARD")),
    ("calibration", ("CALIBRATE", "MESH", "GANTRY", "Z_TILT", "SHAPER", "OFFSET", "PROBE", "LEVEL")),
    ("light", ("LED", "LIGHT")),
    ("nozzle", ("NOZZLE", "CLEAN", "WIPE")),
    ("print", ("PRINT", "PAUSE", "RESUME", "CANCEL", "LAYER")),
    ("motion", ("HOME", "G28", "PARK", "MOVE", "CENTER", "CENTRE", "SHAKE")),
)


def macro_kind(name: str) -> str:
    up = name.upper()
    for kind, words in KIND_WORDS:
        if any(w in up for w in words):
            return kind
    return "other"


def command_catalog(help_doc: Any, macro_names: list[str], verified_cmds: set[str]) -> list[dict[str, Any]]:
    """Klipper's `/printer/gcode/help` plus the printer's `gcode_macro` names -> one sorted list.

    `verified_cmds` are the commands this printer's safety profile already passes mid-print (upper case); they never ask
    first in the app either. A macro whose name starts with `_` is `hidden`: Mainsail's own convention for a helper that
    another macro calls, never meant as a button. Hidden ones are still in the list so the console can complete them.
    """
    helps = {str(k).upper(): str(v or "") for k, v in (help_doc or {}).items()} if isinstance(help_doc, dict) else {}
    macros = {str(n).upper() for n in macro_names if str(n).strip()}
    out = []
    for name in sorted(set(helps) | macros):
        is_macro = name in macros
        text = helps.get(name, "")
        if text in ("G-Code macro", ""):
            text = ""
        out.append({"name": name, "help": text, "macro": is_macro, "hidden": name.startswith("_"),
                    "kind": macro_kind(name) if is_macro else "builtin",
                    "asks_first": not (name in QUIET_COMMANDS or name in verified_cmds)})
    return out


def z_offset_save_command(names: set[str], objects: list[str] | set[str]) -> str | None:
    """Which Klipper command stores a babystepped Z offset for good, or None when this printer has neither.

    A printer with a probe keeps the offset in `[probe] z_offset` (`Z_OFFSET_APPLY_PROBE`); one with a Z endstop keeps it
    in `position_endstop` (`Z_OFFSET_APPLY_ENDSTOP`). Both write it as a PENDING config change that `SAVE_CONFIG` then
    makes permanent (and that restarts the printer, so the app offers that part only when idle)."""
    has_probe = any(str(o) == "probe" or str(o).startswith(("probe ", "probe_eddy_current", "bltouch", "smart_effector"))
                    for o in objects)
    if has_probe and "Z_OFFSET_APPLY_PROBE" in names:
        return "Z_OFFSET_APPLY_PROBE"
    if "Z_OFFSET_APPLY_ENDSTOP" in names:
        return "Z_OFFSET_APPLY_ENDSTOP"
    if "Z_OFFSET_APPLY_PROBE" in names:
        return "Z_OFFSET_APPLY_PROBE"
    return None


# ---------------------------------------------------------------------------------------------------------------------
# Console log
# ---------------------------------------------------------------------------------------------------------------------

def console_entries(store: Any, limit: int = 200) -> list[dict[str, Any]]:
    """Moonraker's `gcode_store` -> [{time, type, message}], oldest first, the last `limit`.

    `type` is Moonraker's own: "command" for a line someone sent, "response" for what the printer printed. The
    once-a-second temperature reports (`B:60.0 /60.0 T0:...`) are dropped: Mainsail hides them by default for the same
    reason -- they push everything a person would read off the screen within a minute."""
    rows = []
    for e in store or []:
        if not isinstance(e, dict):
            continue
        msg = str(e.get("message") or "")
        if not msg.strip() or _is_temp_report(msg):
            continue
        try:
            t = float(e.get("time") or 0)
        except (TypeError, ValueError):
            t = 0.0
        rows.append({"time": t, "type": "command" if e.get("type") == "command" else "response", "message": msg[:2000]})
    return rows[-max(1, limit):]


def _is_temp_report(msg: str) -> bool:
    s = msg.strip()
    if s.startswith("ok "):
        s = s[3:]
    return s[:2] in ("B:", "T:", "T0", "T1", "T2", "T3", "C:") and "/" in s[:16]


# ---------------------------------------------------------------------------------------------------------------------
# Temperature history (the small live graph)
# ---------------------------------------------------------------------------------------------------------------------

def _sensor_kind(name: str) -> str:
    low = name.lower()
    if low.startswith("extruder"):
        return "nozzle"
    if low == "heater_bed":
        return "bed"
    if "chamber" in low or "cavity" in low:
        return "chamber"
    return "other"


def _sensor_label(name: str, nozzle_count: int) -> str:
    low = name.lower()
    if low.startswith("extruder"):
        if nozzle_count <= 1:
            return "Nozzle"
        tail = low[len("extruder"):]
        return f"Head {int(tail) + 1 if tail.isdigit() else 1}"
    if low == "heater_bed":
        return "Bed"
    short = name.split(" ", 1)[-1].replace("_", " ")
    return short[:1].upper() + short[1:]


def _downsample(values: list[Any], points: int) -> list[float | None]:
    vals = [float(v) if isinstance(v, (int, float)) and math.isfinite(float(v)) else None for v in values]
    if len(vals) <= points:
        return vals
    step = len(vals) / points
    return [vals[min(len(vals) - 1, int(round((i + 1) * step)) - 1)] for i in range(points)]


def temperature_history(store: Any, seconds: int = 600, points: int = 120) -> dict[str, Any]:
    """Moonraker's `server/temperature_store` (one reading a second, 20 minutes) -> the last `seconds`, downsampled to at
    most `points` per sensor. Heaters (nozzle, bed, chamber) first; MCU / host sensors are left out because the graph is
    about the print, and the System section shows those."""
    seconds = max(10, min(int(seconds), 1200))
    sensors = []
    items = store.items() if isinstance(store, dict) else []
    names = [n for n, _ in items]
    nozzles = sum(1 for n in names if str(n).lower().startswith("extruder"))
    order = {"nozzle": 0, "bed": 1, "chamber": 2, "other": 3}
    for name, d in items:
        if not isinstance(d, dict):
            continue
        kind = _sensor_kind(str(name))
        low = str(name).lower()
        if kind == "other" and ("mcu" in low or "host" in low or "rpi" in low or "pi" == low):
            continue
        temps = list(d.get("temperatures") or [])[-seconds:]
        if not temps:
            continue
        targets = d.get("targets")
        sensors.append({"id": str(name), "label": _sensor_label(str(name), nozzles), "kind": kind,
                        "temps": _downsample(temps, points),
                        "targets": _downsample(list(targets)[-seconds:], points) if isinstance(targets, list) else None})
    sensors.sort(key=lambda s: (order[s["kind"]], s["id"]))
    span = max((len(list((store.get(s["id"]) or {}).get("temperatures") or [])[-seconds:]) for s in sensors), default=0)
    return {"seconds": span, "sensors": sensors}


# ---------------------------------------------------------------------------------------------------------------------
# System (Mainsail's "System load", "Machine", "History totals", "Update manager", "Power devices")
# ---------------------------------------------------------------------------------------------------------------------

def _f(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def klipper_part(info: Any) -> dict[str, Any] | None:
    if not isinstance(info, dict) or not info:
        return None
    return {"state": str(info.get("state") or "") or None, "message": str(info.get("state_message") or "").strip() or None,
            "version": str(info.get("software_version") or "") or None, "hostname": info.get("hostname")}


def host_part(proc: Any, sysinfo: Any) -> dict[str, Any] | None:
    proc = proc if isinstance(proc, dict) else {}
    sysinfo = sysinfo if isinstance(sysinfo, dict) else {}
    if not proc and not sysinfo:
        return None
    cpu = sysinfo.get("cpu_info") or {}
    mem = proc.get("system_memory") or {}
    total, used = _f(mem.get("total")), _f(mem.get("used"))
    if total is None:
        total = _f(cpu.get("total_memory"))
    usage = proc.get("system_cpu_usage") or {}
    load = _f(usage.get("cpu")) if isinstance(usage, dict) else None
    dist = sysinfo.get("distribution") or {}
    return {"cpu_temp_c": _f(proc.get("cpu_temp")),
            "cpu_usage_pct": load,
            "memory_used_pct": round(100 * used / total, 1) if used is not None and total else None,
            "memory_total_mb": round(total / 1024) if total else None,
            "uptime_s": _f(proc.get("system_uptime")),
            "cpus": cpu.get("cpu_count"),
            "os": (dist.get("name") or None) if isinstance(dist, dict) else None,
            "throttled": bool(((proc.get("throttled_state") or {}).get("flags") or [])) if isinstance(proc.get("throttled_state"), dict) else False}


def mcus_part(objects: Any) -> list[dict[str, Any]]:
    """`mcu`, `mcu e0` ... objects -> [{name, version, load}] in Klipper's order (main first)."""
    out = []
    if not isinstance(objects, dict):
        return out
    for name in sorted(objects, key=lambda n: (n != "mcu", n)):
        if name != "mcu" and not str(name).startswith("mcu "):
            continue
        o = objects.get(name) or {}
        stats = o.get("last_stats") or {}
        awake, period = _f(stats.get("mcu_awake")), _f(stats.get("mcu_task_avg"))
        out.append({"name": "Main board" if name == "mcu" else str(name)[4:],
                    "version": o.get("mcu_version") or None,
                    "load_pct": round(100 * awake / 5.0, 1) if awake is not None else None,   # Mainsail: awake/5s
                    "task_avg_us": round(period * 1e6, 1) if period is not None else None})
    return out


def totals_part(doc: Any) -> dict[str, Any] | None:
    t = (doc or {}).get("job_totals") if isinstance(doc, dict) else None
    if not isinstance(t, dict):
        return None
    fil = _f(t.get("total_filament_used"))
    jobs = _f(t.get("total_jobs"))
    return {"jobs": int(jobs) if jobs is not None else None,
            "print_time_s": _f(t.get("total_print_time")),
            "total_time_s": _f(t.get("total_time")),
            "filament_m": round(fil / 1000, 1) if fil is not None else None,
            "longest_print_s": _f(t.get("longest_print"))}


def shaper_part(settings: Any) -> dict[str, Any] | None:
    s = (settings or {}).get("input_shaper") if isinstance(settings, dict) else None
    if not isinstance(s, dict) or not s:
        return None
    def axis(a: str) -> dict[str, Any] | None:
        f = _f(s.get(f"shaper_freq_{a}"))
        if f is None:
            return None
        return {"type": s.get(f"shaper_type_{a}") or s.get("shaper_type"), "freq_hz": f,
                "damping": _f(s.get(f"damping_ratio_{a}"))}
    out = {"x": axis("x"), "y": axis("y")}
    return out if out["x"] or out["y"] else None


def updates_part(doc: Any) -> list[dict[str, Any]] | None:
    vi = (doc or {}).get("version_info") if isinstance(doc, dict) else None
    if not isinstance(vi, dict):
        return None
    out = []
    for name, v in sorted(vi.items()):
        if not isinstance(v, dict) or name == "system":
            continue
        cur, rem = v.get("version") or v.get("full_version_string"), v.get("remote_version")
        behind = v.get("commits_behind")
        out.append({"name": name, "version": cur, "remote_version": rem,
                    "update_available": bool(behind) or (bool(rem) and bool(cur) and rem != cur and rem != "?")})
    return out


def power_part(doc: Any) -> list[dict[str, Any]] | None:
    devs = (doc or {}).get("devices") if isinstance(doc, dict) else None
    if not isinstance(devs, list):
        return None
    return [{"device": d.get("device"), "status": d.get("status"),
             "locked_while_printing": bool(d.get("locked_while_printing"))} for d in devs if isinstance(d, dict)]


# ---------------------------------------------------------------------------------------------------------------------
# Bed mesh profiles
# ---------------------------------------------------------------------------------------------------------------------

def mesh_profiles(bed_mesh: Any) -> dict[str, Any]:
    """Klipper's `bed_mesh.profiles` -> [{name, range_mm, rows, cols}] plus which one is loaded. A profile's `points` are
    the PROBED heights, so `range_mm` is the honest lowest-to-highest for that profile."""
    bm = bed_mesh if isinstance(bed_mesh, dict) else {}
    out = []
    for name, p in sorted((bm.get("profiles") or {}).items()):
        pts = (p or {}).get("points") or []
        flat = [x for row in pts if isinstance(row, list) for x in row if isinstance(x, (int, float))]
        out.append({"name": str(name), "range_mm": round(max(flat) - min(flat), 4) if flat else None,
                    "rows": len(pts), "cols": len(pts[0]) if pts and isinstance(pts[0], list) else 0})
    return {"active": bm.get("profile_name") or None, "profiles": out}
