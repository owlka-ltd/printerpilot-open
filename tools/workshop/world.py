"""THE MADE-UP WORKSHOP: every printer, file and past print in it. Invented; no real printer, file or print is copied
except the shapes of the hub's recorded test fixtures, which the fake printers are built from.

Every bed temperature in every file here is 60 C or more (hard rule: never under 50 C), and `test_madeup_workshop.py` checks every
generated file with the hub's own `bed_floor` reader.
"""
from __future__ import annotations

import base64
import io
import json
import os
import time
import zipfile
from pathlib import Path
from typing import Any

from . import art

DAY = 86400.0
OFFSET = int(os.environ.get("PP_PORT_OFFSET", "100"))
HUB_PORT = 18095 + OFFSET
BASE = 18100 + OFFSET         # fake printers: BASE+1 ... ; the Bambu fake uses BASE+20 ... BASE+39
RELAY_PORT = BASE + 42        # the stand-in relay (`fake_relay.py`), so pairing by code works on loopback
# Nothing ever listens here: an address a person might type for a printer that is not there ("Add a printer" failure).
NO_PRINTER_PORT = BASE + 8
BAMBU_SERIAL = "03919D000000042"
BAMBU_ACCESS_CODE = "12345678"
# OPT-IN: a made-up Bambu Lab H3C (`PP_WORKSHOP_H3C=1`), with CMYKW reels on its AMS 3H rack, so "Mix a colour" can be
# reached for the printer Bambu Studio mixes for. Off by default, so every existing sweep sees the same seven printers.
# It sits on its own loopback address (127.0.0.2) because the hub's Bambu driver dials the same fixed ports for every
# Bambu printer; `netguard` sends that address's ports to this fake (and every other port of it to 127.0.0.1).
H3C_ON = os.environ.get("PP_WORKSHOP_H3C") == "1"
#: The iPhone sweep's workshop extras (hub_runner.IPHONE): here, the SV08 Max's side camera.
IPHONE = os.environ.get("PP_WORKSHOP_FOR") == "iphone"
H3C_HOST = "127.0.0.2"
H3C_SERIAL = "32X00A000000042"
# Cyan, magenta, yellow, black and white PLA, as Bambu's CMYKW PLA Palette (slots 1-5 of the rack).
H3C_REELS = [("00AEEF", "PLA"), ("EC008C", "PLA"), ("FFF200", "PLA"), ("000000", "PLA"), ("FFFFFF", "PLA")]


def _f(name, art_kind, colours, est_h, layers, *, bed=60, nozzle=220, tools_used=None, material="PLA", lh=0.2):
    return {"name": name, "art": art_kind, "colours": colours, "estimated_time": int(est_h * 3600), "layers": layers,
            "bed": bed, "nozzle": nozzle, "tools_used": tools_used or [0], "material": material, "layer_height": lh}


DRAGON = _f("Borealis_dragon_SV08Max_0.2mm.gcode", "dragon", ["#2E7D32", "#C62828"], 14.2, 310)
LIZARD = _f("Spring_newt_print_in_place_SV08Max.gcode", "newt", ["#7CB342"], 3.6, 96)
STOCKING = _f("Slinky_slipper_v2_SV08Max.gcode", "slipper", ["#C62828"], 2.1, 140)
CUBE = _f("Calibration_cube_SV08Max.gcode", "cube", ["#9E9E9E"], 0.4, 100)
U1_LIZARD = _f("Newt_four_colour_U1_6h12m.gcode", "newt", ["#7CB342", "#FFFFFF", "#000000", "#FB8C00"], 6.2, 172,
               bed=65, tools_used=[0, 1, 2, 3])
U1_ORNAMENT = _f("Sample_Meadow_ornament_U1.gcode", "ornament", ["#1565C0", "#FFFFFF", "#FDD835", "#000000"], 1.8, 40,
                 bed=65, tools_used=[0, 1, 2, 3])
U1_BENCHY = _f("Benchy_U1.gcode", "boat", ["#FB8C00"], 0.9, 120, bed=65)
TREE = _f("Corkscrew_tree_SV08.gcode", "tree", ["#2E7D32", "#1B5E20", "#FDD835"], 4.5, 220)
EGG = _f("Dragon_egg_hinged_SV08.gcode", "egg", ["#6A1B9A", "#FDD835"], 5.0, 180)
# The Bambu A1's own print files (fake_bambu.py packs each into a .gcode.3mf, as the A1 keeps them).
EGG_A1 = _f("Dragon_egg_A1.gcode", "egg", ["#6A1B9A", "#FDD835"], 3.1, 64, bed=65)
BENCHY_A1 = _f("Benchy_A1.gcode", "boat", ["#FB8C00"], 0.8, 48, bed=65)
VORON_CUBE = _f("Voron_cube_ABS.gcode", "cube", ["#D32F2F", "#212121"], 0.7, 150, bed=100, nozzle=255, material="ABS")


def printers(now: float | None = None) -> list[dict[str, Any]]:
    now = now or time.time()

    def hist(f, days_ago, status, hours=None):
        dur = (hours or f["estimated_time"] / 3600) * 3600
        start = now - days_ago * DAY
        return {"job_id": f"{int(start) % 0xFFFFFF:06X}", "user": "PrinterPilot", "filename": f["name"], "status": status,
                "start_time": start, "end_time": start + dur, "print_duration": dur * 0.97, "total_duration": dur,
                "filament_used": 12000.0, "metadata": {"estimated_time": f["estimated_time"], "layer_count": f["layers"]},
                "exists": True}

    return [
        {"id": "sv08-max", "name": "SV08 Max", "family": "moonraker", "kind": "sv08", "brand": "Sovol", "model": "SV08 Max",
         "hostname": "sv08-max-madeup", "port": BASE + 1, "state": "printing",
         # The user's Max has a second camera; the iPhone sweep's switcher test uses it. The Mac sweep counts exactly two cameras in
         # its scenes (the main one and the nozzle camera), so it is iPhone-only.
         "extra_cameras": ["side camera"] if IPHONE else [],
         "job": {"file": DRAGON["name"], "progress": 0.42},
         # A plate of 24 objects so Skip shows its search past 20.
         "plate_objects": 24,
         "files": [DRAGON, LIZARD, STOCKING, CUBE],
         "history": [hist(DRAGON, 3, "cancelled", 2.5), hist(LIZARD, 7, "completed"), hist(STOCKING, 9, "completed"),
                     hist(CUBE, 12, "completed")]},
        {"id": "snapmaker-u1", "name": "Snapmaker U1", "family": "moonraker", "kind": "u1", "brand": "Snapmaker",
         "model": "U1", "hostname": "u1-madeup", "port": BASE + 2, "state": "printing",
         "job": {"file": U1_LIZARD["name"], "progress": 0.63},
         "heads": [{"rgba": "7CB342FF", "type": "PLA"}, {"rgba": "FFFFFFFF", "type": "PLA"},
                   {"rgba": "000000FF", "type": "PLA"}, {"rgba": "FB8C00FF", "type": "PLA", "vendor": "Snapmaker",
                                                         "sub_type": "SnapSpeed"}],
         "files": [U1_LIZARD, U1_ORNAMENT, U1_BENCHY],
         "history": [hist(U1_BENCHY, 2, "completed"), hist(U1_ORNAMENT, 4, "completed")]},
        {"id": "sv08-garage", "name": "SV08 (garage)", "family": "moonraker", "kind": "sv08", "brand": "Sovol",
         "model": "SV08", "hostname": "sv08-garage-madeup", "port": BASE + 3, "state": "paused",
         "job": {"file": TREE["name"], "progress": 0.55, "pause": "runout"},
         "files": [TREE, EGG], "history": [hist(EGG, 5, "completed")]},
        {"id": "voron-bench", "name": "Voron 2.4 (bench)", "family": "moonraker", "kind": "sv08", "brand": "Voron",
         "model": "Voron 2.4", "hostname": "voron-madeup", "port": BASE + 4, "state": "idle",
         "last_finished": VORON_CUBE["name"], "files": [VORON_CUBE, LIZARD], "history": [hist(VORON_CUBE, 1, "completed")]},
        {"id": "ender-loft", "name": "Ender 3 V3 (loft)", "family": "moonraker", "kind": "sv08", "brand": "Creality",
         "model": "Ender-3 V3", "hostname": "ender-madeup", "port": BASE + 5, "state": "error",
         "error_text": "MCU 'mcu' shutdown: Heater extruder not heating at expected rate",
         "files": [CUBE], "history": [hist(CUBE, 6, "klippy_shutdown", 0.2)]},
        # Configured, never answers: nothing listens on this port. The "offline" printer.
        {"id": "prusa-shed", "name": "Prusa MK4 (shed)", "family": "moonraker", "kind": "none", "brand": "Prusa",
         "model": "MK4", "port": BASE + 6, "state": "offline", "files": [], "history": []},
        {"id": "bambu-a1", "name": "Bambu A1", "family": "bambu", "kind": "bambu", "brand": "Bambu Lab", "model": "A1",
         "serial": BAMBU_SERIAL, "access_code": BAMBU_ACCESS_CODE, "state": "idle",
         "mqtt_port": BASE + 20, "ftps_port": BASE + 21, "camera_port": BASE + 22, "pasv_ports": (BASE + 30, BASE + 39),
         "files": [], "history": []},
        *([h3c_printer()] if H3C_ON else []),
    ]


def is_bambu_studio(argv) -> bool:
    """A command line that runs Bambu Studio. Any word naming its program counts, so a wrapper (nice, taskpolicy) cannot
    hide it. The workshop hub refuses these (hub_runner.py): it never runs a real Bambu Studio."""
    return any(Path(str(w)).name.lower().replace(" ", "") == "bambustudio" for w in (argv or []))


def h3c_printer() -> dict[str, Any]:
    """The opt-in made-up H3C (`PP_WORKSHOP_H3C=1`): idle, CMYKW loaded. Ports BASE+23..25, passive FTPS BASE+44..49."""
    return {"id": "bambu-h3c", "name": "Bambu H3C", "family": "bambu", "kind": "bambu", "brand": "Bambu Lab", "model": "H3C",
            "serial": H3C_SERIAL, "access_code": BAMBU_ACCESS_CODE, "state": "idle", "host": H3C_HOST,
            "mqtt_port": BASE + 23, "ftps_port": BASE + 24, "camera_port": BASE + 25, "pasv_ports": (BASE + 44, BASE + 49),
            "reels": H3C_REELS, "files": [], "history": []}


def spare_printers() -> list[dict[str, Any]]:
    """Printers on the made-up network that the hub has NOT been given: what "Add a printer" finds (the stubbed discovery
    in `hub_runner.py` lists them) and can add. A real fake Moonraker listens for each, so adding one is the hub's own
    check against a printer that answers. Not seeded: after a reset they are new again."""
    return [
        {"id": "trident-new", "name": "Voron Trident", "family": "moonraker", "kind": "sv08", "brand": "Voron",
         "model": "Voron Trident", "hostname": "trident-madeup", "port": BASE + 7, "state": "idle",
         "files": [], "history": []},
    ]


def prepared_for(printer_id: str) -> dict[str, Any]:
    """The `prepared_for` the hub itself stores on a queue entry (server._prepared_for): id, name, brand and model, all four.
    The apps' queue decoder needs all of them, so a seed that wrote only the id made the Jobs tab say "queue isn't available"."""
    if not IPHONE:
        # The Mac sweep's workshop (main's): the id only. The apps read a partial one too (both were fixed to), and the Mac's
        # queue wording was written against this shape.
        return {"printer_id": printer_id}
    p = next(x for x in printers() if x["id"] == printer_id)
    return {"printer_id": printer_id, "name": p.get("name") or printer_id, "brand": p.get("brand", ""), "model": p.get("model", "")}


def spare_printers() -> list[dict[str, Any]]:
    """Printers on the made-up network that the hub has NOT been given: what "Add a printer" finds (the stubbed discovery
    in `hub_runner.py` lists them) and can add. A real fake Moonraker listens for each, so adding one is the hub's own
    check against a printer that answers. Not seeded: after a reset they are new again."""
    return [
        {"id": "trident-new", "name": "Voron Trident", "family": "moonraker", "kind": "sv08", "brand": "Voron",
         "model": "Voron Trident", "hostname": "trident-madeup", "port": BASE + 7, "state": "idle",
         "files": [], "history": []},
    ]


# ------------------------------------------------------------------------------------------------- G-code files

def _thumb_block(png: bytes, w: int, h: int) -> str:
    b64 = base64.b64encode(png).decode()
    lines = [f"; thumbnail begin {w}x{h} {len(b64)}"]
    lines += [f"; {b64[i:i + 78]}" for i in range(0, len(b64), 78)]
    lines.append("; thumbnail end")
    return "\n".join(lines)


def gcode_text(f: dict[str, Any], printer_model: str) -> str:
    est = f["estimated_time"]
    hh, mm = divmod(est // 60, 60)
    cols = ";".join(f["colours"])
    n_tools = max(len(f["colours"]), 1)
    big = art.thumbnail(f["art"], f["colours"], 300)
    small = art.thumbnail(f["art"], f["colours"], 32)
    lh = f["layer_height"]
    out = ["; HEADER_BLOCK_START",
           "; generated by OrcaSlicer 2.4.2 on 2026-11-10 at 20:14:03 (made-up workshop)",
           f"; total layer number: {f['layers']}",
           f"; estimated printing time (normal mode) = {hh}h {mm}m 0s",
           "; HEADER_BLOCK_END", "",
           "; THUMBNAIL_BLOCK_START", _thumb_block(small, 32, 32), _thumb_block(big, 300, 300), "; THUMBNAIL_BLOCK_END", "",
           f"; printer_model = {printer_model}",
           f"; filament_colour = {cols}",
           f"; filament_type = {';'.join([f['material']] * n_tools)}",
           f"; layer_height = {lh}",
           f"; estimated_seconds = {est}",
           f"; total layers count = {f['layers']}",
           "; curr_bed_type = Textured PEI Plate",
           f"; first_layer_bed_temperature = {f['bed']}",
           "",
           f"M140 S{f['bed']}", f"M104 S{f['nozzle']}", f"M190 S{f['bed']}", f"M109 S{f['nozzle']}",
           "G28", "G90", "M83", "EXCLUDE_OBJECT_DEFINE NAME=part_1 CENTER=150,150 POLYGON=[[120,120],[180,120],[180,180],[120,180]]"]
    for layer in range(1, f["layers"] + 1):
        z = round(lh * layer, 3)
        pct = int(100 * layer / f["layers"])
        out += [";LAYER_CHANGE", f";Z:{z}", f";HEIGHT:{lh}", f"M73 P{pct} R{max(0, (est - est * layer // f['layers']) // 60)}",
                f"SET_PRINT_STATS_INFO CURRENT_LAYER={layer}", "EXCLUDE_OBJECT_START NAME=part_1"]
        if n_tools > 1:
            out.append(f"T{layer % n_tools}")
        out += [f"G1 Z{z} F600", "G1 X120 Y120 F12000", "G1 X180 Y120 E2.1 F6000", "G1 X180 Y180 E2.1",
                "G1 X120 Y180 E2.1", "G1 X120 Y120 E2.1", "EXCLUDE_OBJECT_END NAME=part_1"]
    out += ["M104 S0", "G28 X Y", "M84", "", "; CONFIG_BLOCK_START", f"; filament_colour = {cols}",
            f"; hot_plate_temp = {f['bed']}", f"; nozzle_temperature = {f['nozzle']}", "; CONFIG_BLOCK_END", ""]
    return "\n".join(out)


def moonraker_meta(f: dict[str, Any], path: Path) -> dict[str, Any]:
    stem = path.stem
    return {"filename": f["name"], "size": path.stat().st_size, "modified": path.stat().st_mtime,
            "slicer": "OrcaSlicer", "slicer_version": "2.4.2", "estimated_time": f["estimated_time"],
            "layer_count": f["layers"], "layer_height": f["layer_height"], "first_layer_height": f["layer_height"],
            "object_height": round(f["layers"] * f["layer_height"], 2), "first_layer_bed_temp": float(f["bed"]),
            "first_layer_extr_temp": float(f["nozzle"]), "nozzle_diameter": 0.4,
            "filament_colour": ";".join(f["colours"]), "filament_type": ";".join([f["material"]] * len(f["colours"])),
            "filament_name": ";".join([f"Generic {f['material']}"] * len(f["colours"])),
            "filament_total": 21000.0, "filament_weight_total": round(f["estimated_time"] / 3600 * 14.5, 2),
            "filament_weight": [round(f["estimated_time"] / 3600 * 14.5 / len(f["colours"]), 2)] * len(f["colours"]),
            "thumbnails": [{"width": 32, "height": 32, "size": 900, "relative_path": f".thumbs/{stem}-32x32.png"},
                           {"width": 300, "height": 300, "size": 9000, "relative_path": f".thumbs/{stem}-300x300.png"}]}


def write_printer_files(spec: dict[str, Any], dest: Path) -> dict[str, dict[str, Any]]:
    """Write every file of a Klipper printer into its gcodes folder (with Moonraker's .thumbs). Returns metadata by name."""
    dest.mkdir(parents=True, exist_ok=True)
    (dest / ".thumbs").mkdir(exist_ok=True)
    meta = {}
    model = {"sv08": "Sovol SV08 MAX", "u1": "Snapmaker U1"}.get(spec["kind"], spec.get("model", ""))
    for i, f in enumerate(spec["files"]):
        p = dest / f["name"]
        p.write_text(gcode_text(f, model))
        t = time.time() - (i + 1) * DAY * 1.5
        os.utime(p, (t, t))
        (dest / ".thumbs" / f"{p.stem}-300x300.png").write_bytes(art.thumbnail(f["art"], f["colours"], 300))
        (dest / ".thumbs" / f"{p.stem}-32x32.png").write_bytes(art.thumbnail(f["art"], f["colours"], 32))
        meta[f["name"]] = moonraker_meta(f, p)
    return meta


# ------------------------------------------------------------------------------------------------- 3MF models

def _box_mesh(w=60.0, d=40.0, h=30.0) -> str:
    v = [(0, 0, 0), (w, 0, 0), (w, d, 0), (0, d, 0), (0, 0, h), (w, 0, h), (w, d, h), (0, d, h)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    vs = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in v)
    ts = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
    return f"<mesh><vertices>{vs}</vertices><triangles>{ts}</triangles></mesh>"


def model_3mf(name: str, art_kind: str, colours: list[str], dims=(60.0, 40.0, 30.0), made_for: str | None = None,
              typed: bool = False, named: bool = True) -> bytes:
    """A small, valid 3MF: a plate picture (Metadata/plate_1.png) and a 60 C bed in its settings.

    Without `made_for`, one object and settings that name no printer (so the hub says it cannot tell what it was made
    for and reads it as one colour). With `made_for` (a printer model, e.g. "Bambu Lab A1"), it is shaped like a
    MakerWorld download: the settings name that printer and one PLA filament per colour, and the model is one box per
    colour side by side, each on its own filament (Orca's Metadata/model_settings.config), so it really is multi-colour.

    `typed` (the scenario files, without `made_for`): the project says each filament's type and profile, as a slicer saves
    it, so the hub counts every colour as one the file uses; `named` (default) also names a made-up printer and process.
    """
    # A typed file (the scenario files) is multi-colour too: each colour on its own part, as the hub only counts the
    # filaments a model actually uses when the file names no printer (adapt/engine.py).
    parts = len(colours) if (made_for or typed) and len(colours) > 1 else 1
    w, d, h = dims
    pw = w / parts
    # Parts of DIFFERENT heights, the first the tallest (a body and its details), so each colour uses a different weight of
    # filament as on a real model; the footprint (and "size of one") is unchanged. Equal boxes made Orca say "110 g green,
    # 110 g red" (real-maker check).
    heights = [h if i == 0 else max(5.0, h * (0.5 - 0.1 * (i - 1))) for i in range(parts)]
    objects = "".join(f'<object id="{i + 1}" type="model" name="{name if parts == 1 else f"{name} part {i + 1}"}">'
                      f'{_box_mesh(pw, d, heights[i])}</object>' for i in range(parts))
    items = "".join(f'<item objectid="{i + 1}" transform="1 0 0 0 1 0 0 0 1 {100 + i * pw} 100 0"/>' for i in range(parts))
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'<metadata name="Title">{name}</metadata><metadata name="Designer">Made-up workshop</metadata>'
             f'<resources>{objects}</resources><build>{items}</build></model>')
    ctypes = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
              '<Default Extension="png" ContentType="image/png"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ctypes)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/plate_1.png", art.thumbnail(art_kind, colours, 512))
        settings = {"hot_plate_temp": ["60"] * len(colours), "hot_plate_temp_initial_layer": ["60"] * len(colours),
                    "curr_bed_type": "Textured PEI Plate", "filament_colour": list(colours)}
        if made_for:
            settings.update({"printer_model": made_for, "printer_settings_id": f"{made_for} 0.4 nozzle",
                             "filament_type": ["PLA"] * len(colours),
                             "filament_settings_id": ["Generic PLA"] * len(colours)})
        elif typed:
            if named:
                settings.update({"printer_model": "Made-up Printer", "printer_settings_id": "Made-up Printer 0.4 nozzle",
                                 "print_settings_id": "0.20mm Standard @Made-up"})
            settings.update({"filament_type": ["PLA"] * len(colours), "filament_settings_id": ["Generic PLA"] * len(colours)})
        z.writestr("Metadata/project_settings.config", json.dumps(settings))
        if parts > 1:
            z.writestr("Metadata/model_settings.config",
                       '<?xml version="1.0" encoding="UTF-8"?>\n<config>' + "".join(
                           f'<object id="{i + 1}"><metadata key="name" value="{name} part {i + 1}"/>'
                           f'<metadata key="extruder" value="{i + 1}"/>'
                           # as Orca and Bambu Studio write it: each object lists its one part, on the same filament
                           f'<part id="{i + 1}" subtype="normal_part"><metadata key="name" value="{name} part {i + 1}"/>'
                           f'<metadata key="extruder" value="{i + 1}"/></part></object>' for i in range(parts)) + '</config>')
    return buf.getvalue()
