"""Write the synthetic test files. Nothing here comes from a real printer, a real print or anyone's model.

    hub/.venv/bin/python hub/scripts/make_synthetic_fixtures.py

Makes, under hub/tests/fixtures/:

* ``orca_sv08max_first4layers.gcode``: four layers of a plain round post, written the way OrcaSlicer writes a file,
  with pictures drawn here.
* ``orca_sv08max_midfile.gcode``: a stretch of the same post from the middle of a file (no header, no picture).
* ``h3c_synthetic_pace/``: the start of a Bambu-style plate file and a clock/timeline with an invented pace.

and the hub's replies for the first file (``toolpaths*.json``) in desktop/src-tauri/tests/fixtures and
PrinterPilotTests/Fixtures, so the apps' tests read what the hub really says about it.
"""
from __future__ import annotations

import base64
import io
import json
import math
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HUB = Path(__file__).resolve().parents[1]
ROOT = HUB.parent
FIX = HUB / "tests" / "fixtures"
sys.path.insert(0, str(HUB))

CX, CY = 250.0, 250.0
SKIRT_START = (231.669, 231.459)          # the point the apps' tests look for
COLOURS = "#26A69A;#00C1AE;#F4E2C1;#ED1C24"


class Gcode:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.x, self.y = 0.0, 0.0
        self.z, self.h, self.w = 0.2, 0.2, 0.45

    def add(self, *lines: str) -> None:
        self.lines += lines

    def travel(self, x: float, y: float) -> None:
        self.add("G1 E-.8 F2400", f"G1 X{x:.3f} Y{y:.3f} F30000", "G1 E.8 F2400")
        self.x, self.y = x, y

    def feature(self, name: str, width: float) -> None:
        self.w = width
        self.add(f";TYPE:{name}", f";WIDTH:{width}")

    def line(self, x: float, y: float) -> None:
        length = math.hypot(x - self.x, y - self.y)
        e = length * self.w * self.h / 2.405
        self.add(f"G1 X{x:.3f} Y{y:.3f} E{e:.5f}")
        self.x, self.y = x, y

    def ring(self, radius: float, speed: int, sides: int, start_angle: float = 0.0) -> None:
        pts = [(CX + radius * math.cos(start_angle + 2 * math.pi * i / sides),
                CY + radius * math.sin(start_angle + 2 * math.pi * i / sides)) for i in range(sides + 1)]
        self.travel(*pts[0])
        self.add(f"G1 F{speed}")
        for p in pts[1:]:
            self.line(*p)

    def raster(self, radius: float, spacing: float, speed: int, angle: float, short: bool = False) -> None:
        """Parallel strokes across the disc, each stroke cut into three moves."""
        ca, sa = math.cos(angle), math.sin(angle)
        offset, flip = -radius + spacing / 2, False
        while offset < radius:
            half = math.sqrt(max(radius * radius - offset * offset, 0.0))
            if short:
                half = min(half, 0.6)
            ts = [-half, -half / 3, half / 3, half]
            if flip:
                ts.reverse()
            pts = [(CX + t * ca - offset * sa, CY + t * sa + offset * ca) for t in ts]
            self.travel(*pts[0])
            self.add(f"G1 F{speed}")
            for p in pts[1:]:
                self.line(*p)
            offset, flip = offset + spacing, not flip


def layer(g: Gcode, n: int, z: float, h: float) -> None:
    g.z, g.h = z, h
    g.add(";LAYER_CHANGE", f";Z:{z:g}", f";HEIGHT:{h:g}", f"SET_PRINT_STATS_INFO CURRENT_LAYER={n}",
          f"G1 Z{z:g} F1200", "EXCLUDE_OBJECT_START NAME=post.stl_id_0_copy_0")
    if n == 1:
        g.add("M106 S0")
        radius = math.hypot(SKIRT_START[0] - CX, SKIRT_START[1] - CY)
        g.feature("Skirt", 0.5)
        g.ring(radius, 2400, 64, math.atan2(SKIRT_START[1] - CY, SKIRT_START[0] - CX))
        g.feature("Brim", 0.5)
        for r in (24.2, 23.7, 23.2, 22.7):
            g.ring(r, 3000, 96)
    else:
        g.add("M106 S255")
    g.feature("Outer wall", 0.42)
    g.ring(22.0, 2400 if n == 1 else 6000, 120)
    g.feature("Inner wall", 0.45)
    g.ring(21.55, 3000 if n == 1 else 10800, 120)
    if n == 1:
        g.feature("Bottom surface", 0.5)
        g.raster(21.2, 0.5, 2400, math.pi / 4)
    elif n in (2, 4):
        g.feature("Internal solid infill", 0.45)
        g.raster(21.2, 0.9, 9000, math.pi / 4 if n == 2 else -math.pi / 4)
    else:
        g.feature("Sparse infill", 0.45)
        g.raster(21.2, 4.0, 9000, math.pi / 4)
    g.feature("Gap infill", 0.2)
    g.raster(3.0, 1.0, 3000, 0.0, short=True)
    g.add(";WIPE_START", f"G1 X{g.x + 0.8:.3f} Y{g.y:.3f} F10800", ";WIPE_END",
          "EXCLUDE_OBJECT_END NAME=post.stl_id_0_copy_0")


def picture(size: int) -> list[str]:
    """A plain drawing of the post: a cylinder, lit from one side."""
    big = size * 4
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    left, right, top, bottom, lip = big * 0.25, big * 0.75, big * 0.18, big * 0.80, big * 0.10
    d.ellipse([left, bottom - lip, right, bottom + lip], fill=(24, 110, 102, 255))
    steps = 24
    for i in range(steps):
        x0 = left + (right - left) * i / steps
        x1 = left + (right - left) * (i + 1) / steps
        k = 0.55 + 0.45 * math.sin(math.pi * (i + 0.5) / steps)
        d.rectangle([x0, top, x1, bottom], fill=(int(38 * k), int(166 * k), int(154 * k), 255))
    d.ellipse([left, top - lip, right, top + lip], fill=(128, 214, 204, 255))
    im = im.resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    text = base64.b64encode(buf.getvalue()).decode()
    out = ["; THUMBNAIL_BLOCK_START", "", ";", f"; thumbnail begin {size}x{size} {len(text)}"]
    out += [f"; {text[i:i + 76]}" for i in range(0, len(text), 76)]
    return out + ["; thumbnail end", "; THUMBNAIL_BLOCK_END", ""]


CONFIG = {
    "curr_bed_type": "High Temp Plate", "enable_support": "0", "filament_colour": COLOURS,
    "filament_density": "1.25,1.25,1.25,1.25", "filament_diameter": "1.75,1.75,1.75,1.75",
    "filament_settings_id": ";".join(['"Generic PLA"'] * 4), "filament_type": "PLA;PLA;PLA;PLA",
    "gcode_flavor": "klipper", "hot_plate_temp": "60,60,60,60", "layer_height": "0.2",
    "nozzle_diameter": "0.4", "nozzle_temperature": "230,230,230,230",
    "print_settings_id": "0.20mm Standard @Sovol SV08 MAX 0.4 nozzle", "printable_area": "0x0,500x0,500x500,0x500",
    "printable_height": "500", "printer_model": "Sovol SV08 MAX",
    "printer_settings_id": "Sovol SV08 MAX 0.4 nozzle", "sparse_infill_density": "10%", "wall_loops": "2",
}


def first4layers() -> str:
    g = Gcode()
    g.add("; HEADER_BLOCK_START", "; generated by OrcaSlicer 2.3.1 on 2025-01-01 at 12:00:00",
          "; total layer number: 600", "; filament_density: 1.25,1.25,1.25,1.25",
          "; filament_diameter: 1.75,1.75,1.75,1.75", "; max_z_height: 120.00", "; HEADER_BLOCK_END", "")
    for size in (32, 64, 160, 256):
        g.lines += picture(size)
    ring = ",".join(f"[{CX + 22 * math.cos(a * math.pi / 16):.3f},{CY + 22 * math.sin(a * math.pi / 16):.3f}]"
                    for a in range(33))
    g.add(f"EXCLUDE_OBJECT_DEFINE NAME=post.stl_id_0_copy_0 CENTER=250,250 POLYGON=[{ring}]",
          "M140 S60 ;set bed temp", "M190 S60 ;wait for bed temp", "START_PRINT", "M83", "T0",
          "M104 S230 ;set extruder temp", "M109 S230;wait for extruder temp",
          "SET_PRINT_STATS_INFO TOTAL_LAYER=600", "SET_PRINT_STATS_INFO CURRENT_LAYER=0")
    for n, (z, h) in enumerate(((0.25, 0.25), (0.45, 0.2), (0.65, 0.2), (0.85, 0.2)), start=1):
        layer(g, n, z, h)
    # No END_PRINT: this is the first four layers of a longer print. Four filament slots are declared and one is used, so the
    # footer carries one figure per slot, as OrcaSlicer writes it.
    g.add("M106 S0", "", "; filament used [mm] = 22137.97, 0.00, 0.00, 0.00", "; filament used [cm3] = 53.25, 0.00, 0.00, 0.00",
          "; filament used [g] = 66.56, 0.00, 0.00, 0.00", "; total filament used [g] = 66.56", "; total filament cost = 2.00",
          "; estimated printing time (normal mode) = 2h 45m 2s",
          "; estimated first layer printing time (normal mode) = 13s", "", "; CONFIG_BLOCK_START")
    g.lines += [f"; {k} = {v}" for k, v in CONFIG.items()]
    g.add("; CONFIG_BLOCK_END")
    return "\n".join(g.lines) + "\n"


def midfile() -> str:
    """Four layers from the middle of a plate of forty small square posts, printed layer by layer: every layer
    visits every post, and each feature sets its own acceleration."""
    g = Gcode()
    g.x, g.y = CX, CY
    g.add("M83", "T0")
    posts = [(100.0 + 30.0 * col, 100.0 + 30.0 * row) for row in range(5) for col in range(8)]
    for n in range(80, 84):
        z = round(0.25 + (n - 1) * 0.2, 2)
        g.h = 0.2
        g.add(";LAYER_CHANGE", f";Z:{z:g}", ";HEIGHT:0.2", "TIMELAPSE_TAKE_FRAME",
              f"SET_PRINT_STATS_INFO CURRENT_LAYER={n}")
        for i, (px, py) in enumerate(posts):
            name = f"post.stl_id_{i}_copy_0"
            g.add(f"; printing object post.stl id:{i} copy 0", f"EXCLUDE_OBJECT_START NAME={name}")
            for feature, width, inset, speed, accel in (("Outer wall", 0.42, 0.0, 6000, 5000),
                                                        ("Inner wall", 0.45, 0.45, 10800, 10000)):
                half = 6.0 - inset
                g.travel(px - half, py - half)
                g.add(f"SET_VELOCITY_LIMIT ACCEL={accel} ACCEL_TO_DECEL={accel // 2}")
                g.feature(feature, width)
                g.add(f"G1 F{speed}")
                corners = [(px - half, py - half), (px + half, py - half), (px + half, py + half),
                           (px - half, py + half), (px - half, py - half)]
                for (x0, y0), (x1, y1) in zip(corners, corners[1:]):
                    for k in range(1, 5):
                        g.line(x0 + (x1 - x0) * k / 4, y0 + (y1 - y0) * k / 4)
            g.add(f"EXCLUDE_OBJECT_END NAME={name}", f"; stop printing object post.stl id:{i} copy 0")
    return "\n".join(g.lines) + "\n"


# ---------------- the Bambu pace fixtures ----------------
PACE_DIR = FIX / "h3c_synthetic_pace"
PLATE = "PLATE_two_trays_83h"
LAYERS, TOTAL_R = 1433, 4980.0


def file_minutes(layer_n: int) -> float:
    """Invented minutes the file allows for one layer."""
    if layer_n <= 230:
        return 5.45 + 0.5 * math.sin(layer_n / 9)
    if layer_n <= 320:
        return 4.6 + 0.4 * math.sin(layer_n / 7)
    return 0.0


def clock() -> dict[int, float]:
    r, table = TOTAL_R - 6.0, {}
    used = sum(file_minutes(n) for n in range(1, 321))
    rest = (r - used) / (LAYERS - 320)
    for n in range(1, LAYERS + 1):
        table[n] = float(round(r))
        r -= file_minutes(n) if n <= 320 else rest
    return table


def pace_clock_and_timeline() -> dict:
    rng = random.Random(7)
    table = clock()
    starts, t = {}, 0.0
    for n in range(1, 341):
        starts[n] = t
        t += (table[n] - table[n + 1]) * 60 * (0.775 + rng.uniform(-0.015, 0.015))
    timeline, sample, n = [], 0.0, 1
    while n < 340:
        while n < 340 and starts[n + 1] <= sample:
            n += 1
            timeline.append([round(starts[n], 1), n, 100])
        timeline.append([round(sample, 1), n, 100])
        sample += 60.0
    timeline.sort()
    return {"source": f"synthetic: {PLATE}. An invented per-layer clock and a print that runs at about 0.775 of it; "
                      "made by hub/scripts/make_synthetic_fixtures.py.",
            "profile": {"schema": 1, "total_r_min": TOTAL_R, "layer_numbers": "m73", "has_alpha": False,
                        "has_clock": True, "layers": [{"layer": k, "r_min": v} for k, v in table.items()]},
            "timeline": timeline}


def plate_excerpt() -> str:
    table = clock()
    g = Gcode()
    g.add("; HEADER_BLOCK_START", "; BambuStudio 02.00.00.00", f"; total layer number: {LAYERS}",
          "; HEADER_BLOCK_END", "", "; CONFIG_BLOCK_START", "; layer_height = 0.2", "; CONFIG_BLOCK_END", "",
          "M83", "M204 S500", f"M73 P0 R{int(TOTAL_R)}")
    for n in (1, 2, 3):
        g.h = 0.2
        g.add(f"M73 P0 R{int(table[n])}", "; CHANGE_LAYER", f"; Z_HEIGHT: {0.2 * n:g}", "; LAYER_HEIGHT: 0.2",
              f"M73 L{n}")
        g.add("; FEATURE: Outer wall", "; LINE_WIDTH: 0.42")
        g.ring(22.0, 6000, 96)
        g.add("; FEATURE: Sparse infill", "; LINE_WIDTH: 0.45")
        g.raster(21.0, 4.0, 9000, math.pi / 4)
    return "\n".join(g.lines) + "\n"


# ---------------- the hub's replies ----------------
def replies(gcode: Path) -> None:
    from printerpilot_hub.slicer import toolpaths as tp_mod
    tp = tp_mod.parse(gcode)
    source = {"kind": "path", "name": gcode.name}
    full = tp_mod.summary(tp, source)
    old = {k: v for k, v in full.items()
           if k not in ("features", "ranges", "estimated_time_s", "time_source", "file_bytes", "layer_offsets",
                        "grams_total", "grams_estimated")}
    old["layers"] = [row[:2] for row in full["layers"]]
    window = tp_mod.window(tp, 1, 10)
    travel = tp_mod.window(tp, 1, 2, travel=True)
    out = {"toolpaths_summary": old, "toolpaths_window": window, "toolpaths_window_travel": travel,
           "toolpaths_summary_scalars": full, "toolpaths_window_scalars": tp_mod.window(tp, 1, 10, scalars=True)}
    for name, value in out.items():
        text = json.dumps(value, separators=(",", ":")) + "\n"
        (ROOT / "desktop" / "src-tauri" / "tests" / "fixtures" / f"{name}.json").write_text(text)
        if name in ("toolpaths_summary", "toolpaths_window"):
            (ROOT / "PrinterPilotTests" / "Fixtures" / f"{name.replace('_', '-')}.json").write_text(text)


def main() -> None:
    orca = FIX / "orca_sv08max_first4layers.gcode"
    orca.write_text(first4layers())
    (FIX / "orca_sv08max_midfile.gcode").write_text(midfile())
    PACE_DIR.mkdir(exist_ok=True)
    (PACE_DIR / "plate_excerpt.gcode").write_text(plate_excerpt())
    (PACE_DIR / "plate_clock_and_timeline.json").write_text(
        json.dumps(pace_clock_and_timeline(), separators=(",", ":")))
    replies(orca)


if __name__ == "__main__":
    main()
