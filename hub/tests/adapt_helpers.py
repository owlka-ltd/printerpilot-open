"""Builders for the adapt tests: a synthetic Orca profile tree with a four-head target (Snapmaker U1) and a
single-extruder target (Sovol SV08 Max), and a Bambu-A1-shaped 3MF whose MACHINE values are sentinels that must
never reach a target. Reuses the slicer's fake Orca; nothing here needs OrcaSlicer or a printer."""
from __future__ import annotations

import json
import plistlib
import zipfile
from pathlib import Path

from printerpilot_hub import paths
from printerpilot_hub.slicer.manifest import ManifestStore
from printerpilot_hub.slicer.profiles import ProfileStore
from printerpilot_hub.slicer.service import SlicerService
from slicer_helpers import make_fake_orca, make_profiles, pillar_gcode, write_json

SRC_START = "BAMBU_A1_START_GCODE_SENTINEL"
SRC_END = "BAMBU_A1_END_GCODE_SENTINEL"
# The start G-code carries the anchors of Snapmaker's real U1 sequence (M204 S10000, the bed wait, G0 Z5), because
# the slicer's purifier step looks for them: a fake that lacked them made every adapt result carry the "could not add the
# purifier lines" warning, which is true of the fake and noise in every wire fixture.
U1_START, U1_END = ("U1_START_GCODE\nPRINT_START\nM204 S10000\nM190 S{bed_temperature_initial_layer_single}\nG0 Z5 F10000",
                    "U1_END_GCODE\nPRINT_END")

U1 = {"id": "u1", "name": "U1", "family": "moonraker", "brand": "snapmaker", "model": "u1", "shape": "toolchanger"}
MAX = {"id": "max", "name": "SV08 Max", "family": "moonraker", "brand": "Sovol", "model": "SV08 MAX",
       "shape": "corexy_enclosed"}


def _tier(root: Path, vendor: str, short: str, nozzle_name: str, layer: str, tier: str, extra: dict) -> str:
    name = f"{layer} {tier} @{short}"
    write_json(root / vendor / "process" / f"{name}.json", {
        "type": "process", "name": name, "from": "system", "instantiation": "true", "layer_height": layer,
        "wall_loops": "3", "sparse_infill_density": "15%", "sparse_infill_pattern": "grid",
        "enable_support": "0", "brim_type": "auto_brim", "outer_wall_speed": "200", "default_acceleration": "5000",
        "initial_layer_print_height": "0.2", "compatible_printers": [nozzle_name], **extra})
    return name


def add_vendors(root: Path) -> None:
    """Snapmaker (4 heads, 270x270x335) and Sovol (1 head, 500x500x500)."""
    u1 = "Snapmaker U1 (0.4 nozzle)"
    procs = [_tier(root, "Snapmaker", "Snapmaker U1 (0.4 nozzle)", u1, "0.20", "Standard", {}),
             _tier(root, "Snapmaker", "Snapmaker U1 (0.4 nozzle)", u1, "0.16", "Optimal", {}),
             _tier(root, "Snapmaker", "Snapmaker U1 (0.4 nozzle)", u1, "0.28", "Draft", {})]
    write_json(root / "Snapmaker.json", {
        "name": "Snapmaker", "version": "01.00.00.01",
        "machine_model_list": [{"name": "Snapmaker U1", "sub_path": "machine/Snapmaker U1.json"}],
        "machine_list": [{"name": u1, "sub_path": f"machine/{u1}.json"}],
        "process_list": [{"name": n, "sub_path": f"process/{n}.json"} for n in procs],
        "filament_list": [{"name": "Snapmaker PLA @U1", "sub_path": "filament/Snapmaker PLA @U1.json"},
                          {"name": "Snapmaker PETG @U1", "sub_path": "filament/Snapmaker PETG @U1.json"}]})
    write_json(root / "Snapmaker" / "machine" / f"{u1}.json", {
        "type": "machine", "name": u1, "from": "system", "instantiation": "true", "printer_model": "Snapmaker U1",
        "printer_variant": "0.4", "gcode_flavor": "klipper", "nozzle_diameter": ["0.4"] * 4,
        "printable_area": ["0x0", "270x0", "270x270", "0x270"], "printable_height": "335",
        "machine_start_gcode": U1_START, "machine_end_gcode": U1_END, "default_acceleration": "5000",
        "machine_max_acceleration_x": ["10000"] * 4, "retraction_length": ["0.8"] * 4,
        "flush_volumes_matrix": [str(0 if i == j else 300) for i in range(4) for j in range(4)]})
    for kind, ft, tmp in (("PLA", "PLA", "215"), ("PETG", "PETG", "240")):
        n = f"Snapmaker {kind} @U1"
        write_json(root / "Snapmaker" / "filament" / f"{n}.json", {
            "type": "filament", "name": n, "from": "system", "instantiation": "true", "filament_type": [ft],
            "filament_id": f"GFSNAP{kind}",       # a SCALAR preset identity, as every real Orca filament preset has
            "nozzle_temperature": [tmp], "filament_vendor": ["Snapmaker"], "compatible_printers": [u1]})
    sv = "Sovol SV08 MAX 0.4 nozzle"
    sprocs = [_tier(root, "Sovol", "Sovol SV08 MAX 0.4 nozzle", sv, "0.20", "Standard", {"outer_wall_speed": "120"})]
    write_json(root / "Sovol.json", {
        "name": "Sovol", "version": "01.00.00.01",
        "machine_model_list": [{"name": "Sovol SV08 MAX", "sub_path": "machine/m.json"}],
        "machine_list": [{"name": sv, "sub_path": f"machine/{sv}.json"}],
        "process_list": [{"name": n, "sub_path": f"process/{n}.json"} for n in sprocs],
        "filament_list": [{"name": "Sovol PLA", "sub_path": "filament/Sovol PLA.json"}]})
    write_json(root / "Sovol" / "machine" / f"{sv}.json", {
        "type": "machine", "name": sv, "from": "system", "instantiation": "true", "printer_model": "Sovol SV08 MAX",
        "printer_variant": "0.4", "gcode_flavor": "klipper", "nozzle_diameter": ["0.4"],
        "printable_area": ["0x0", "500x0", "500x500", "0x500"], "printable_height": "500",
        "machine_start_gcode": "SOVOL_START", "machine_end_gcode": "SOVOL_END", "default_acceleration": "20000"})
    write_json(root / "Sovol" / "filament" / "Sovol PLA.json", {
        "type": "filament", "name": "Sovol PLA", "from": "system", "instantiation": "true", "filament_type": ["PLA"],
        "filament_id": "GFSOVOL01",
        "nozzle_temperature": ["210"], "compatible_printers": [sv]})


def make_service(tmp: Path, monkeypatch, *, gcode_kw: dict | None = None) -> tuple[SlicerService, Path]:
    """A SlicerService over the synthetic tree, driven by the fake Orca. -> (service, gcode the fake returns)."""
    root = make_profiles(tmp / "profiles")
    add_vendors(root)
    store = ProfileStore(root, rename_map={"enable_wipe_tower": "enable_prime_tower"})
    fake = make_fake_orca(tmp / "fake-orca")
    gc = pillar_gcode(tmp / "plate.gcode", wide=True, **(gcode_kw or {}))
    monkeypatch.setenv("FAKE_ORCA_GCODE", str(gc))
    monkeypatch.delenv("FAKE_ORCA_MODE", raising=False)
    app = tmp / "Orca.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "2.4.2"}))
    mstore = ManifestStore(app=app, profiles=store, manifest_path=tmp / "blessed.json",
                           schema_dir=paths.data_dir() / "slicer")
    return SlicerService(profiles=store, manifests=mstore, orca_path=str(fake), timeout_s=30), gc


# ------------------------------------------------------------------------------------------ the source 3mf
def a1_settings(**over) -> dict:
    """What a Bambu A1 project carries. Every MACHINE value is a sentinel that must never reach another printer."""
    cfg = {
        "from": "project", "version": "02.06.00.51", "name": "project_settings",
        "printer_model": "Bambu Lab A1", "printer_settings_id": "Bambu Lab A1 0.4 nozzle",
        "print_settings_id": "0.20mm Standard @BBL A1", "nozzle_diameter": ["0.4"],
        "printable_area": ["0x0", "256x0", "256x256", "0x256"], "printable_height": "256",
        "gcode_flavor": "marlin", "machine_start_gcode": SRC_START, "machine_end_gcode": SRC_END,
        "change_filament_gcode": "BAMBU_CHANGE_FILAMENT", "layer_change_gcode": "BAMBU_LAYER",
        "default_acceleration": "10000", "machine_max_acceleration_x": ["20000", "20000"],
        "machine_max_speed_x": ["500", "200"], "outer_wall_speed": "300", "travel_speed": "700",
        "retraction_length": ["0.8"], "nozzle_temperature": ["220"], "hot_plate_temp": ["55"],
        "filament_type": ["PLA"], "filament_colour": ["#FF0000"], "filament_settings_id": ["Bambu PLA Basic @BBL A1"],
        "flush_volumes_matrix": ["0"], "enable_prime_tower": "0",
        "layer_height": "0.2", "wall_loops": "4", "sparse_infill_density": "25%", "sparse_infill_pattern": "gyroid",
        "enable_support": "1", "brim_type": "outer_only", "top_shell_layers": "5",
        "different_settings_to_system": ["wall_loops;sparse_infill_density;sparse_infill_pattern;enable_support;"
                                         "brim_type;outer_wall_speed", "", ""],
        "future_orca_option": "keep-me-verbatim", "designer_note_x": ["a", "b"],
    }
    cfg.update(over)
    return cfg


def cube_model_xml(sx=20.0, sy=20.0, sz=30.0, app="BambuStudio-02.06.00.51", paint=False,
                   item_transform="1 0 0 0 1 0 0 0 1 100 100 0") -> str:
    v = [(0, 0, 0), (sx, 0, 0), (sx, sy, 0), (0, sy, 0), (0, 0, sz), (sx, 0, sz), (sx, sy, sz), (0, sy, sz)]
    tris = [(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1), (1, 5, 6), (1, 6, 2), (2, 6, 7),
            (2, 7, 3), (3, 7, 4), (3, 4, 0)]
    pc = f' paint_color="{paint if isinstance(paint, str) else 4}"' if paint else ""     # "4" = filament 1, "8" = filament 2
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
            f' <metadata name="Application">{app}</metadata>\n <metadata name="Designer">Test Designer</metadata>\n'
            ' <metadata name="License">CC-BY</metadata>\n <metadata name="Title">Test Cube</metadata>\n'
            ' <resources>\n  <object id="1" type="model"><mesh><vertices>\n'
            + "".join(f'   <vertex x="{x}" y="{y}" z="{z}"/>\n' for x, y, z in v)
            + '  </vertices><triangles>\n'
            + "".join(f'   <triangle v1="{a}" v2="{b}" v3="{c}"{pc}/>\n' for a, b, c in tris)
            + '  </triangles></mesh></object>\n </resources>\n <build>\n'
            f'  <item objectid="1" transform="{item_transform}"/>\n </build>\n</model>\n')


CONTENT_TYPES = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
                 ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
                 ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
                 '</Types>')
ROOT_RELS = ('<?xml version="1.0" encoding="UTF-8"?>\n'
             '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
             ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
             'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
             '</Relationships>')


def model_settings_xml(extruder: int | None = 2) -> str:
    ex = f'    <metadata key="extruder" value="{extruder}"/>\n' if extruder else ""
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <object id="1">\n'
            '    <metadata key="name" value="cube"/>\n' + ex +
            '    <part id="1" subtype="normal_part">\n      <metadata key="name" value="cube"/>\n'
            + (f'      <metadata key="extruder" value="{extruder}"/>\n' if extruder else "") +
            '    </part>\n  </object>\n</config>\n')


def make_3mf(path: Path, cfg: dict | None = None, *, size=(20.0, 20.0, 30.0), extruder: int | None = 2,
             paint: bool | str = False, with_settings: bool = True,
             item_transform: str = "1 0 0 0 1 0 0 0 1 100 100 0") -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        # A real 3MF is an OPC package: without `_rels/.rels` the real OrcaSlicer 2.4.2 refuses the file outright
        # ("Loading of a model file failed", exit 250). This fixture used to omit it, so it was a 3MF only to the
        # fake Orca, which never opened it (found by feeding the fixture to the real binary).
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", ROOT_RELS)
        z.writestr("3D/3dmodel.model", cube_model_xml(*size, paint=paint, item_transform=item_transform))
        z.writestr("Metadata/model_settings.config", model_settings_xml(extruder))
        z.writestr("Metadata/filament_sequence.json", '{"plate_1":{"sequence":[]}}')
        z.writestr("Metadata/plate_1.gcode", "; stale sliced gcode for the A1\n")
        z.writestr("Metadata/plate_1.gcode.md5", "deadbeef")
        z.writestr("Metadata/plate_1.png", b"\x89PNG-bytes")
        if with_settings:
            z.writestr("Metadata/project_settings.config", json.dumps(cfg if cfg is not None else a1_settings()))
    return path


def four_colour_cfg(**over) -> dict:
    cols = ["#FF0000", "#00FF00", "#0000FF", "#FFFF00"]
    over.setdefault("flush_volumes_matrix", [str(0 if i == j else 100 + i * 10 + j) for i in range(4) for j in range(4)])
    return a1_settings(filament_type=["PLA"] * 4, filament_colour=cols,
                       filament_settings_id=[f"Bambu PLA {i}" for i in range(4)], **over)


def loaded_u1(colours=("#FF0000", "#00FF00", "#0000FF", "#FFFF00"), types=("PLA",) * 4) -> list[dict]:
    return [{"slot": i, "tool": i, "colour_hex": c, "type": t, "name": f"Snapmaker {t}", "remaining_pct": None,
             "active": False} for i, (c, t) in enumerate(zip(colours, types))]
