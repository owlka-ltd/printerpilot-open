"""COLOUR MIXING ON THE REAL ORCASLICER 2.5.1: one small mixed cube, sliced through the hub's own slice path.

What it proves that test_colour_mixing.py (a stand-in Orca) cannot: the mixed project the hub writes (the extra virtual
filament slot, the object pointed at it, every per-filament list grown to match) is accepted by the REAL 2.5.1 CLI, and the
G-code really alternates the two loaded heads layer by layer, on a plate the hub named itself with the bed at 60°C.

ONE AT A TIME (the printer safety rules "HEAVY SLICES RUN ONE AT A TIME"): the hub is pointed at a stand-in app whose
program is a few lines of Python that hand the real 2.5.1 binary, with the hub's exact arguments, to
``heavy_slice.run`` (the launcher's lock and its free-memory floor). It exits 75 when the machine is too busy to start a
heavy slice, which is a SKIP here, not a failure.

Skipped where 2.5.1 or its Snapmaker presets are not installed (GitHub's Windows runner, any machine without the app) and
where the slice launcher is not installed (it is a Claude-on-the-Mac-mini tool, not part of the hub).
"""
import asyncio
import json
import os
import plistlib
import re
import struct
import sys
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.slicer import mixing, orca_choice
from printerpilot_hub.slicer.profiles import ProfileStore, has_vendor
from printerpilot_hub.slicer.service import SlicerService

REAL = orca_choice.CURRENT.binary                              # /Applications/OrcaSlicer-2.5.1.app/Contents/MacOS/OrcaSlicer
PROFILES = Path(orca_choice.CURRENT.app) / "Contents" / "Resources" / "profiles"
HOOKS = Path(os.path.expanduser("~/.claude/hooks"))
LAUNCHER_EXIT_BUSY = 75                                        # heavy_slice: lock wait or free memory too low to start

pytestmark = pytest.mark.skipif(
    not (os.path.isfile(REAL) and os.access(REAL, os.X_OK) and has_vendor(PROFILES, "Snapmaker")
         and (HOOKS / "heavy_slice.py").is_file()),
    reason="needs OrcaSlicer 2.5.1 at /Applications/OrcaSlicer-2.5.1.app with its Snapmaker presets, and the "
           "one-at-a-time slice launcher (~/.claude/hooks/heavy_slice.py)")

U1 = {"id": "u1", "name": "Snapmaker U1", "family": "moonraker", "brand": "Snapmaker", "model": "U1",
      "shape": "toolchanger"}
MACHINE, PROCESS, FILAMENT = ("Snapmaker U1 (0.4 nozzle)", "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "Snapmaker PLA @U1")
BED_C = 60                                                     # never under 50°C (bed_floor.py)
PLATE = "Textured PEI Plate"


def cube_3mf(path: Path, side: float = 10.0) -> Path:
    """A 10 mm cube as a one-object 3MF the hub can point at a mixed slot."""
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    verts = "".join(f'<vertex x="{x * side + 100}" y="{y * side + 100}" z="{z * side}"/>' for x, y, z in v)
    tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
             f'<object id="1" type="model"><mesh><vertices>{verts}</vertices><triangles>{tris}</triangles></mesh>'
             '</object></resources><build><item objectid="1"/></build></model>')
    settings = ('<?xml version="1.0" encoding="UTF-8"?>\n<config><object id="1"><metadata key="name" value="cube"/>'
                '<metadata key="extruder" value="1"/><part id="1" subtype="normal_part">'
                '<metadata key="name" value="cube"/></part></object>'
                '<plate><metadata key="plater_id" value="1"/></plate></config>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/content-types"><Default Extension="model" ContentType="application/'
                   'vnd.ms-package.3dmanufacturing-3dmodel+xml"/><Default Extension="rels" ContentType="application/'
                   'vnd.openxmlformats-package.relationships+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.'
                   'org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://'
                   'schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
        z.writestr(mixing.SETTINGS, settings)
        # the two loaded filaments, as every OrcaSlicer project says (the hub grows these lists by one for the mixed slot)
        z.writestr(mixing.PROJECT, json.dumps({
            "filament_colour": ["#000000", "#FFFFFF"], "filament_settings_id": [FILAMENT, FILAMENT],
            "filament_type": ["PLA", "PLA"], "flush_volumes_matrix": ["0", "280", "280", "0"],
            "flush_volumes_vector": ["140", "140", "140", "140"], "layer_height": "0.2"}))
    return path


def launcher_app(root: Path) -> Path:
    """A stand-in OrcaSlicer 2.5.1 app whose program hands the real binary and the hub's arguments to heavy_slice.run."""
    exe = root / "OrcaSlicer.app" / "Contents" / "MacOS" / "OrcaSlicer"
    exe.parent.mkdir(parents=True)
    (root / "OrcaSlicer.app" / "Contents" / "Info.plist").write_bytes(
        plistlib.dumps({"CFBundleShortVersionString": orca_choice.CURRENT.version}))
    exe.write_text(f"#!{sys.executable}\n"
                   "import os, sys\n"
                   "sys.path.insert(0, os.path.expanduser('~/.claude/hooks'))\n"
                   "import heavy_slice\n"
                   f"sys.exit(heavy_slice.run([{REAL!r}, *sys.argv[1:]]))\n")
    exe.chmod(0o755)
    return exe


def bed_targets(gcode: str) -> list[int]:
    return [int(float(m)) for m in re.findall(r"^M1[49]0 S(\d+(?:\.\d+)?)", gcode, re.M)]


async def test_a_mixed_cube_slices_on_the_real_2_5_1_and_alternates_the_two_heads(isolated_dirs, tmp_path):
    assert orca_choice.mix_capability()["can_mix"] is True              # what /v1/slicer/version reports here
    svc = SlicerService(profiles=ProfileStore(root=PROFILES), orca_path=str(launcher_app(tmp_path)), timeout_s=600)
    body = {"model_path": str(cube_3mf(tmp_path / "cube.3mf")), "printer": "u1", "vendor": "Snapmaker",
            "machine": MACHINE, "process": PROCESS, "filament": [FILAMENT, FILAMENT],
            # the plate and its bed temperature named explicitly: no CLI default Cool Plate (35°C) can creep in
            "overrides": {"curr_bed_type": PLATE, "textured_plate_temp": str(BED_C),
                          "textured_plate_temp_initial_layer": str(BED_C)},
            "mix": [{"components": [1, 2], "ratio": [50, 50], "apply_to": "model"}]}
    materials = [{"slot": 0, "tool": 0, "colour_hex": "#000000", "type": "PLA", "name": "PLA"},
                 {"slot": 1, "tool": 1, "colour_hex": "#FFFFFF", "type": "PLA", "name": "PLA"}]
    job = await svc.submit(body, U1, loaded=["#000000", "#FFFFFF"], materials=materials)
    for _ in range(6000):
        if job.state not in ("queued", "running"):
            break
        await asyncio.sleep(0.1)
    r = job.result
    if job.state == "failed" and r is not None and f"exit {LAUNCHER_EXIT_BUSY}" in f"{r.error} {job.message}":
        pytest.skip("the one-at-a-time slice launcher would not start a heavy slice now (busy, or memory too low)")
    assert job.state in ("done", "done_with_violations"), (job.state, job.message, r and r.error, job.warnings)

    cmd = r.command
    assert cmd[0] == str(tmp_path / "OrcaSlicer.app" / "Contents" / "MacOS" / "OrcaSlicer")
    assert len(cmd[cmd.index("--load-filaments") + 1].split(";")) == 3      # two loaded heads + the mixed slot

    gcode = Path(r.gcode_path).read_text(errors="replace")
    beds = bed_targets(gcode)
    assert beds and min(b for b in beds if b) >= 50 and BED_C in beds, beds   # never a sub-50 bed (bed_floor.py)
    layers = mixing.layer_tools(r.gcode_path)
    used = {t for layer in layers for t in layer}
    assert {0, 1} <= used, ("the mixed cube did not print with both heads", mixing.pattern(layers))
    switches = sum(1 for a, b in zip(layers, layers[1:]) if a and b and a[-1] != b[0])
    assert switches >= 10, ("a 10 mm cube at 0.2 mm in a 50/50 mix should change head most layers",
                            mixing.pattern(layers))
