"""What differs between two finished slices of the same request: the OrcaSlicer the hub slices with and a second one (the
other installed OrcaSlicer, orca_choice.other; the preview, orca_preview.py, before that).

Read-only: it opens two G-code files the hub just wrote and never touches a printer. Every number comes from parsers the
hub already uses: ``runner.parse_gcode_metrics`` (time, grams, layers), ``bed_floor.read_file`` (every bed temperature the
file sets), ``gcode_settings.read_settings_from_file`` (the slicer's own config block). The only new reading here is the
per-filament grams line and the count of tool changes, which no other module needed until now.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import bed_floor, gcode_settings
from ..gcode_scan import MAX_REAL_TOOL
from .runner import GRAMS_PER_FILAMENT, _floats, parse_gcode_metrics

_TOOL = re.compile(r"^T(\d+)\b")
_GRAMS = GRAMS_PER_FILAMENT      # one parser for the per-filament grams line (runner.py)
#: The tail read for the footer lines (same window ``parse_gcode_metrics`` uses).
TAIL = 65536


def grams_per_filament(gcode: str | Path | None) -> list[float] | None:
    """Orca's own grams per filament, in filament order ("; filament used [g] = 96.1, 22.4"). None when the file does not
    say, or cannot be read: never a share of the total worked out here."""
    if not gcode:
        return None
    try:
        p = Path(gcode)
        with p.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    g = _GRAMS.search(tail)
    return [round(x, 2) for x in _floats(g.group(1))] if g else None


def lowest_bed_c(gcode: str | Path | None) -> float | None:
    """The lowest bed temperature above 0 the file sets (``bed_floor.read_file``), for the "Bed is 60°" check. None when it
    sets none or cannot be read."""
    if not gcode:
        return None
    try:
        heated = [v for v in bed_floor.read_file(gcode).settings if v > 0]
    except (OSError, ValueError):
        return None
    return min(heated) if heated else None


def measure(gcode: str | Path) -> dict[str, Any]:
    """The numbers one finished slice carries. Missing values are None, never guessed."""
    p = Path(gcode)
    m = parse_gcode_metrics(p)
    with p.open("rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - TAIL))
        tail = f.read().decode("utf-8", "replace")
    g = _GRAMS.search(tail)
    grams = [round(x, 2) for x in _floats(g.group(1))] if g else None
    tools: list[int] = []
    in_body = False
    with p.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not in_body:
                # Orca marks where the commands start; before it is the header (a file without it is all body).
                if line.startswith("; EXECUTABLE_BLOCK_START") or not line.startswith(";"):
                    in_body = True
                else:
                    continue
            t = _TOOL.match(line)
            if t and int(t.group(1)) <= MAX_REAL_TOOL:
                tools.append(int(t.group(1)))
    bed = bed_floor.read_file(p)
    heated = [v for v in bed.settings if v > 0]
    try:
        config = gcode_settings.read_settings_from_file(p)
    except gcode_settings.SettingsError:
        config = {}
    # The first-layer nozzle temperature of the first head that prints, from the slicer's own settings. Not the first
    # M104 in the file: a toolchanger's start code warms idle heads to a standby temperature first (140°C on the U1).
    first_layer = _floats(config.get("nozzle_temperature_initial_layer", ""))
    first_tool = tools[0] if tools else 0
    nozzle_first = first_layer[first_tool] if first_tool < len(first_layer) else (first_layer[0] if first_layer else None)
    return {"time_s": m.get("predicted_time_s"), "filament_g": m.get("filament_g"), "grams_per_filament": grams,
            "layers": m.get("layer_count"), "tool_changes": sum(1 for a, b in zip(tools, tools[1:]) if a != b),
            "tools_used": sorted(set(tools)), "bed_first_layer_c": bed.print_bed_c,
            "bed_other_layers_c": heated[-1] if heated else bed.print_bed_c,
            "bed_temperatures_set_c": list(dict.fromkeys(heated)), "nozzle_first_c": nozzle_first,
            "config": config}


def fmt_duration(s: int | None) -> str:
    """Seconds -> "2h 37m 10s" / "41m 5s": to the second, because a comparison of two estimates is about seconds."""
    if s is None:
        return "unknown"
    h, rem = divmod(int(s), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}h {m}m {sec}s" if h else f"{m}m {sec}s"


_WORDS = {"0": "disabled", "1": "enabled"}


def same_meaning(a: str, b: str) -> bool:
    """True when two config values say the same thing in a different FORM. OrcaSlicer 2.5 writes many single values once
    per extruder (``50`` -> ``50,50,50,50``) and some on/off settings as words (``1`` -> ``enabled``). Those are format
    changes, not changed settings, so they are listed apart and never counted as a difference. Pure."""
    a, b = a.strip(), b.strip()
    if a == b or _WORDS.get(a) == b or _WORDS.get(b) == a:
        return True
    # Either way round: Compare puts the NEWER OrcaSlicer first (2.5.1 against 2.4.2), the preview second.
    for one, many in ((a, b), (b, a)):
        for sep in (";", ","):
            parts = [x.strip() for x in many.split(sep)]
            if len(parts) > 1 and all(x == one for x in parts):
                return True
    return False


def _pct(a: float | None, b: float | None) -> float | None:
    return round((b - a) / a * 100.0, 1) if a and b is not None else None


def _row(a: Any, b: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"normal": a, "preview": b, "same": a == b}
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        out["change"] = round(b - a, 2)
        out["change_pct"] = _pct(a, b)
    return out


def summarise(normal: dict[str, Any], preview: dict[str, Any], *, normal_version: str, preview_version: str,
              labels: dict[str, str] | None = None) -> dict[str, Any]:
    """Two ``measure`` results -> the difference, as numbers and as plain-English sentences. Pure."""
    labels = labels or {}
    a_cfg, b_cfg = normal.get("config") or {}, preview.get("config") or {}
    differ = [k for k in sorted(set(a_cfg) & set(b_cfg)) if a_cfg[k] != b_cfg[k]]
    changed = [{"key": k, "label": labels.get(k) or k, "normal": a_cfg[k], "preview": b_cfg[k]}
               for k in differ if not same_meaning(a_cfg[k], b_cfg[k])]
    reworded = [{"key": k, "label": labels.get(k) or k, "normal": a_cfg[k], "preview": b_cfg[k]}
                for k in differ if same_meaning(a_cfg[k], b_cfg[k])]
    only_b = sorted(set(b_cfg) - set(a_cfg))
    only_a = sorted(set(a_cfg) - set(b_cfg))
    ga, gb = normal.get("grams_per_filament") or [], preview.get("grams_per_filament") or []
    n = max(len(ga), len(gb))
    per_fil = [_row(ga[i] if i < len(ga) else None, gb[i] if i < len(gb) else None) for i in range(n)]
    out = {
        "normal_orca": normal_version, "preview_orca": preview_version,
        "print_time_s": _row(normal.get("time_s"), preview.get("time_s")),
        "filament_g": _row(normal.get("filament_g"), preview.get("filament_g")),
        "grams_per_filament": per_fil,
        "tool_changes": _row(normal.get("tool_changes"), preview.get("tool_changes")),
        "tools_used": _row(normal.get("tools_used"), preview.get("tools_used")),
        "layers": _row(normal.get("layers"), preview.get("layers")),
        "bed_first_layer_c": _row(normal.get("bed_first_layer_c"), preview.get("bed_first_layer_c")),
        "bed_other_layers_c": _row(normal.get("bed_other_layers_c"), preview.get("bed_other_layers_c")),
        "nozzle_first_c": _row(normal.get("nozzle_first_c"), preview.get("nozzle_first_c")),
        "settings": {"changed": changed, "same_value_new_form": reworded, "only_in_preview": only_b,
                     "only_in_normal": only_a,
                     "counts": {"normal": len(a_cfg), "preview": len(b_cfg), "changed": len(changed),
                                "same_value_new_form": len(reworded),
                                "only_in_preview": len(only_b), "only_in_normal": len(only_a)}},
    }
    out["sentences"] = _sentences(out)
    return out


def _sentences(d: dict[str, Any]) -> list[str]:
    a, b = d["normal_orca"], d["preview_orca"]
    s: list[str] = []
    t = d["print_time_s"]
    if t["normal"] is not None and t["preview"] is not None:
        if t["same"]:
            s.append(f"Print time is the same on both: {fmt_duration(t['normal'])}.")
        else:
            way = "longer" if t["preview"] > t["normal"] else "shorter"
            s.append(f"Print time: {fmt_duration(t['normal'])} on OrcaSlicer {a}, {fmt_duration(t['preview'])} on {b} "
                     f"({abs(t['change_pct'] or 0):g}% {way}).")
    for i, r in enumerate(d["grams_per_filament"], 1):
        if r["normal"] is None or r["preview"] is None or (not r["normal"] and not r["preview"]):
            continue
        s.append(f"Filament {i}: {r['normal']:g} g on {a}, {r['preview']:g} g on {b}." if not r["same"]
                 else f"Filament {i}: {r['normal']:g} g on both.")
    for key, what in (("tool_changes", "Tool changes"), ("layers", "Layers")):
        r = d[key]
        if r["normal"] is not None or r["preview"] is not None:
            s.append(f"{what}: {r['normal']} on both." if r["same"] else f"{what}: {r['normal']} on {a}, {r['preview']} on {b}.")
    for key, what in (("bed_first_layer_c", "Bed, first layer"), ("bed_other_layers_c", "Bed, other layers"),
                      ("nozzle_first_c", "Nozzle, first layer")):
        r = d[key]
        if r["normal"] is None and r["preview"] is None:
            continue
        s.append(f"{what}: {r['normal']:g}°C on both." if r["same"] and r["normal"] is not None
                 else f"{what}: {r['normal']}°C on {a}, {r['preview']}°C on {b}.")
    c = d["settings"]["counts"]
    s.append(f"{c['changed']} setting{'s' if c['changed'] != 1 else ''} the two files share came out different"
             + (f": {', '.join(x['label'] for x in d['settings']['changed'][:8])}"
                + (" and more" if c["changed"] > 8 else "") if c["changed"] else "") + ".")
    s.append(f"{c['same_value_new_form']} more hold the same value written another way (once per extruder, or "
             f"as a word); {c['only_in_preview']} appear only in the {b} file and {c['only_in_normal']} only in the "
             f"{a} file.")
    return s
