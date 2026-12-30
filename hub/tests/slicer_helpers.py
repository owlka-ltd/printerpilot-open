"""Shared builders for the slicer tests: a synthetic Orca profile tree, a FAKE OrcaSlicer binary, and a gcode
writer. Nothing here needs OrcaSlicer, upstream source or a printer."""
from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

# ------------------------------------------------------------------ synthetic profile tree
def write_json(path: Path, doc: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1))
    return path


def make_profiles(root: Path) -> Path:
    """Two vendors plus a shared filament library, with inherits chains, an abstract base, a stale key and a
    machine model "A1" next to "A1 mini" (exact matching must not confuse them)."""
    acme = root / "Acme"
    write_json(root / "Acme.json", {
        "name": "Acme", "version": "02.04.00.10",
        "machine_model_list": [{"name": "Acme A1", "sub_path": "machine/Acme A1.json"},
                               {"name": "Acme A1 mini", "sub_path": "machine/Acme A1 mini.json"}],
        "machine_list": [{"name": "fdm_acme", "sub_path": "machine/fdm_acme.json"},
                         {"name": "Acme A1 (0.4 nozzle)", "sub_path": "machine/Acme A1 (0.4 nozzle).json"},
                         {"name": "Acme A1 mini (0.4 nozzle)", "sub_path": "machine/Acme A1 mini (0.4 nozzle).json"}],
        "process_list": [{"name": "fdm_process", "sub_path": "process/fdm_process.json"},
                         {"name": "fdm_process_020", "sub_path": "process/fdm_process_020.json"},
                         {"name": "0.20 Standard @A1", "sub_path": "process/0.20 Standard @A1.json"},
                         {"name": "0.20 Standard @A1 mini", "sub_path": "process/0.20 Standard @A1 mini.json"},
                         {"name": "0.20 Cond", "sub_path": "process/0.20 Cond.json"}],
        "filament_list": [{"name": "Acme PLA", "sub_path": "filament/Acme PLA.json"},
                          {"name": "Acme PLA mini", "sub_path": "filament/Acme PLA mini.json"}],
    })
    write_json(acme / "machine" / "fdm_acme.json", {
        "type": "machine", "name": "fdm_acme", "from": "system", "instantiation": "false",
        "gcode_flavor": "klipper", "nozzle_diameter": ["0.4"], "machine_max_speed_x": ["500", "200"]})
    write_json(acme / "machine" / "Acme A1 (0.4 nozzle).json", {
        "type": "machine", "name": "Acme A1 (0.4 nozzle)", "from": "system", "instantiation": "true",
        "inherits": "fdm_acme", "printer_model": "Acme A1", "printer_variant": "0.4"})
    write_json(acme / "machine" / "Acme A1 mini (0.4 nozzle).json", {
        "type": "machine", "name": "Acme A1 mini (0.4 nozzle)", "from": "system", "instantiation": "true",
        "inherits": "fdm_acme", "printer_model": "Acme A1 mini", "printer_variant": "0.4"})
    write_json(acme / "process" / "fdm_process.json", {
        "type": "process", "name": "fdm_process", "from": "system", "instantiation": "false",
        "layer_height": "0.2", "wall_loops": "2", "sparse_infill_density": "15%", "outer_wall_speed": "60",
        "enable_wipe_tower": "1"})                       # a STALE key: upstream renamed it enable_prime_tower
    write_json(acme / "process" / "fdm_process_020.json", {
        "type": "process", "name": "fdm_process_020", "from": "system", "instantiation": "false",
        "inherits": "fdm_process", "layer_height": "0.20"})
    write_json(acme / "process" / "0.20 Standard @A1.json", {
        "type": "process", "name": "0.20 Standard @A1", "from": "system", "instantiation": "true",
        "inherits": "fdm_process_020", "wall_loops": "3", "compatible_printers": ["Acme A1 (0.4 nozzle)"]})
    write_json(acme / "process" / "0.20 Standard @A1 mini.json", {
        "type": "process", "name": "0.20 Standard @A1 mini", "from": "system", "instantiation": "true",
        "inherits": "fdm_process_020", "compatible_printers": ["Acme A1 mini (0.4 nozzle)"]})
    write_json(acme / "process" / "0.20 Cond.json", {
        "type": "process", "name": "0.20 Cond", "from": "system", "instantiation": "true",
        "inherits": "fdm_process_020", "compatible_printers": [],
        "compatible_printers_condition": 'printer_notes=~/.*ACME.*/'})
    write_json(acme / "filament" / "Acme PLA.json", {
        "type": "filament", "name": "Acme PLA", "from": "system", "instantiation": "true",
        "inherits": "Generic PLA", "compatible_printers": ["Acme A1 (0.4 nozzle)"], "nozzle_temperature": ["205"]})
    write_json(acme / "filament" / "Acme PLA mini.json", {
        "type": "filament", "name": "Acme PLA mini", "from": "system", "instantiation": "true",
        "inherits": "Generic PLA", "compatible_printers": ["Acme A1 mini (0.4 nozzle)"]})
    write_json(root / "OrcaFilamentLibrary.json", {
        "name": "OrcaFilamentLibrary", "version": "02.04.00.16", "machine_model_list": [],
        "filament_list": [{"name": "Generic PLA", "sub_path": "filament/Generic PLA.json"},
                          {"name": "fdm_filament_pla", "sub_path": "filament/fdm_filament_pla.json"}]})
    lib = root / "OrcaFilamentLibrary" / "filament"
    write_json(lib / "fdm_filament_pla.json", {
        "type": "filament", "name": "fdm_filament_pla", "from": "system", "instantiation": "false",
        "filament_type": ["PLA"], "nozzle_temperature": ["200", "200"], "filament_cost": ["25"]})
    write_json(lib / "Generic PLA.json", {
        "type": "filament", "name": "Generic PLA", "from": "system", "instantiation": "true",
        "inherits": "fdm_filament_pla", "compatible_printers": []})
    return root


# ------------------------------------------------------------------ gcode writer
def _loop(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


class Gcode:
    """Writes Orca-shaped gcode (relative E, ;TYPE:, ;LAYER_CHANGE, '; printing object')."""

    def __init__(self):
        self.lines: list[str] = ["; HEADER_BLOCK_START", "M83"]
        self.layer = 0
        self.max_z = 0.0

    def start_layer(self, z, h):
        self.layer += 1
        self.max_z = max(self.max_z, z)
        self.lines += [";LAYER_CHANGE", f";Z:{z:.2f}", f";HEIGHT:{h:.2f}"]

    def obj(self, name, copy=0):
        self.lines.append(f"; printing object {name} id:0 copy {copy}")

    def stop(self):
        self.lines.append("; stop printing object x id:0 copy 0")

    def path(self, typ, pts, width=0.45):
        self.lines += [f";TYPE:{typ}", f";WIDTH:{width}", f"G0 X{pts[0][0]:.3f} Y{pts[0][1]:.3f}"]
        for x, y in pts[1:]:
            self.lines.append(f"G1 X{x:.3f} Y{y:.3f} E.5")

    def square(self, typ, x0, y0, x1, y1):
        self.path(typ, _loop(x0, y0, x1, y1))

    def text(self, *, time="1h 2m 3s", grams=3.0, mm=1000.5, cost=0.10, style="klipper"):
        """``style="klipper"`` is what the real Orca 2.4.2 writes for every vendor but Bambu (a FOOTER carrying the
        time, ``total filament used`` and ``total filament cost``). ``style="bbl"`` is what it writes for a Bambu
        machine (measured on a real A1 slice): the time lives only in a HEADER line, there is no ``total layers
        count`` and no ``total`` on the filament lines, and the cost line is ``filament cost``."""
        if style == "bbl":
            head = ["; HEADER_BLOCK_START", "; generated by OrcaSlicer 2.4.2",
                    f"; model printing time: 15m 23s; total estimated time: {time}",
                    "; estimated first layer printing time (normal mode) = 6m 15s",
                    f"; total layer number: {self.layer}", f"; max_z_height: {self.max_z:.2f}", "; HEADER_BLOCK_END"]
            tail = [f"; filament used [mm] = {mm}", "; filament used [cm3] = 4.48", f"; filament used [g] = {grams}",
                    f"; filament cost = {cost}", "; CONFIG_BLOCK_END"]
            return "\n".join(head + self.lines[1:] + tail) + "\n"
        head = ["; HEADER_BLOCK_START", f"; total layer number: {self.layer}", f"; max_z_height: {self.max_z:.2f}"]
        tail = ["; CONFIG_BLOCK_END", f"; filament used [mm] = {mm}, 20.0", f"; total filament used [g] = {grams}",
                f"; total filament cost = {cost}", f"; total layers count = {self.layer}",
                f"; estimated printing time (normal mode) = {time}"]
        return "\n".join(head + self.lines[1:] + tail) + "\n"


def pillar_gcode(path: Path, *, height_mm=26.0, size=8.0, layer_h=0.2, with_ledge=False, with_bridge=False,
                 wide=False, time="1h 2m 3s", grams=3.0, style="klipper") -> Path:
    """An 'arms' object: a size x size column height_mm tall (thin, tall, small footprint).
    wide=True makes it a 30 mm square instead (no thin/tall/contact flags).
    with_ledge adds a second object whose wall steps outward 0.6 mm per layer (about 72 deg from vertical).
    with_bridge adds a 40 mm bridge line on one layer of a third object."""
    g = Gcode()
    s = 30.0 if wide else size
    n = int(round(height_mm / layer_h))
    for i in range(1, n + 1):
        g.start_layer(i * layer_h, layer_h)
        g.obj("arms.stl")
        g.square("Outer wall", 50, 50, 50 + s, 50 + s)
        g.square("Inner wall", 50.45, 50.45, 50 + s - .45, 50 + s - .45)
        g.stop()
        if with_ledge and i <= 20:       # 10 straight layers, then the wall steps out 0.6 mm per layer
            grow = 0.0 if i <= 10 else 0.6 * (i - 10)
            g.obj("ledge.stl")
            g.square("Outer wall", 120 - grow, 120 - grow, 160 + grow, 160 + grow)
            g.stop()
        if with_bridge and i <= 3:
            g.obj("span.stl")
            g.square("Outer wall", 200, 200, 240, 240)
            if i == 3:
                g.path("Bridge", [(200.5, 220), (239.5, 220)])
            g.stop()
    path.write_text(g.text(time=time, grams=grams, style=style))
    return path


# ------------------------------------------------------------------ fake OrcaSlicer
FAKE_ORCA = r'''#!__PYTHON__
"""A stand-in OrcaSlicer. Behaviour is chosen by FAKE_ORCA_MODE; every argv is appended to FAKE_ORCA_RECORD."""
import json, os, subprocess, sys, time
argv = sys.argv[1:]
mode = os.environ.get("FAKE_ORCA_MODE", "ok")
rec = os.environ.get("FAKE_ORCA_RECORD")
if rec:
    with open(rec, "a") as f:
        f.write(json.dumps(argv) + "\n")

def arg(name):
    return argv[argv.index(name) + 1] if name in argv else None

outdir, exp, logf, pipe = arg("--outputdir"), arg("--export-settings"), arg("--logfile"), arg("--pipe")
if logf:
    open(logf, "w").write("fake orca log line 1\nfake orca log line 2\n")
if mode == "silent_fail":
    sys.exit(int(os.environ.get("FAKE_ORCA_EXIT", "232")))
if arg("--export-3mf"):
    # Save the inputs as an Orca project, in the shape the real 2.4.2 writes (measured 2026-10-23): object ids 2, 4, ...
    # in model_settings.config, one plate listing every instance. A relative destination writes nothing (as measured).
    import zipfile as _z
    dest = arg("--export-3mf")
    if not os.path.isabs(dest) or mode == "export_fail":
        sys.stdout.write("run found error, exit\n"); sys.exit(0 if mode != "export_fail" else 1)
    models = [a for a in argv if a.lower().endswith((".stl", ".3mf", ".obj")) and a != dest]
    objs = "".join('  <object id="%d">\n    <metadata key="name" value="%s"/>\n    <metadata key="extruder" value="1"/>\n'
                   '    <part id="%d" subtype="normal_part">\n      <metadata key="name" value="%s"/>\n    </part>\n  </object>\n'
                   % (2 * (i + 1), os.path.basename(m), 2 * i + 1, os.path.basename(m)) for i, m in enumerate(models))
    inst = "".join('    <model_instance>\n      <metadata key="object_id" value="%d"/>\n    </model_instance>\n' % (2 * (i + 1))
                   for i in range(len(models)))
    items = "".join('  <item objectid="%d" transform="1 0 0 0 1 0 0 0 1 100 100 0" printable="1"/>\n' % (2 * (i + 1))
                    for i in range(len(models)))
    # The real export holds each mesh in 3D/Objects/, centred on its own middle, under an object of components. A 20 mm cube.
    cube_v = [(-10, -10, -10), (10, -10, -10), (10, 10, -10), (-10, 10, -10), (-10, -10, 10), (10, -10, 10), (10, 10, 10), (-10, 10, 10)]
    cube_t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    def mesh_file(oid):
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                '<resources><object id="%d" type="model"><mesh><vertices>' % oid
                + "".join('<vertex x="%d" y="%d" z="%d"/>' % v for v in cube_v) + '</vertices><triangles>'
                + "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % t for t in cube_t) + '</triangles></mesh></object></resources><build/></model>')
    res = "".join('<object id="%d" type="model"><components><component p:path="/3D/Objects/m%d.model" objectid="%d" '
                  'transform="1 0 0 0 1 0 0 0 1 0 0 10"/></components></object>' % (2 * (i + 1), i, 2 * i + 1)
                  for i in range(len(models)))
    with _z.ZipFile(dest, "w") as z:
        z.writestr("_rels/.rels", "<Relationships/>")
        z.writestr("3D/3dmodel.model", '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
                   'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">'
                   '<metadata name="Application">BambuStudio-02.06.00.51</metadata>'
                   '<metadata name="OrcaSlicer">2.4.2</metadata><resources>' + res + '</resources><build>\n' + items + '</build></model>')
        for i in range(len(models)):
            z.writestr("3D/Objects/m%d.model" % i, mesh_file(2 * i + 1))
        z.writestr("Metadata/model_settings.config", '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n' + objs +
                   '  <plate>\n    <metadata key="plater_id" value="1"/>\n' + inst + '  </plate>\n</config>\n')
    sys.exit(0)
if mode == "conflict_when_kept":      # fails ONLY when the layout is kept (--arrange 0): the cure is to arrange
    if arg("--arrange") == "0":
        sys.stderr.write("gcode path conflicts found when plate 1: found slicing result conflict!\n")
        sys.exit(1)
if mode == "conflict":
    sys.stderr.write("gcode path conflicts found when plate 1: found slicing result conflict!\n")
    sys.exit(1)
if mode == "invalid_setting":      # as the real binary: stderr names the setting, stdout only "run found error, exit"
    sys.stdout.write("run found error, exit\n")
    sys.stderr.write("Param values in 3mf/config error: \nlayer_height: invalid value -1.000000\n")
    sys.exit(238)
if mode == "noisy_fail":
    sys.stdout.write("something unrecognised happened\n"); sys.stderr.write("boom\n")
    sys.exit(3)
if mode == "hang":
    child = subprocess.Popen(["sleep", "300"])
    open(os.environ["FAKE_ORCA_CHILD_PID"], "w").write(str(child.pid))
    time.sleep(300)
    sys.exit(0)
if mode == "stdout_progress":      # progress on stdout only: what the runner gets where there is no named pipe (Windows)
    sys.stdout.write("progress 42%\n"); sys.stdout.flush(); time.sleep(0.4)
    sys.stdout.write("progress 87%\n"); sys.stdout.flush(); time.sleep(0.4)
if mode == "pipe_progress" and pipe:
    fd = os.open(pipe, os.O_WRONLY)
    os.write(fd, b"progress 42%\n"); time.sleep(0.4); os.write(fd, b"progress 87%\n"); time.sleep(0.4); os.close(fd)

# ---- what the REAL Orca 2.4.2 does with a 3MF, measured 2026-10-02 (pinned for real in test_orca_real.py). Without
# these the fake accepted files the real binary refuses or crashes on, which is how the adapt engine shipped
# writing 3MFs the real Orca could not open. Modelled from measured points, NOT from Orca's source.
import re as _re, signal as _signal, zipfile as _zipfile
model = argv[-1] if argv else ""
embedded = {}
if model.lower().endswith(".3mf") and os.path.isfile(model):
    try:
        z = _zipfile.ZipFile(model)
    except Exception:
        z = None
    if z is None or "_rels/.rels" not in z.namelist():
        # no OPC root relationship: real Orca says "Loading of a model file failed", exit 250
        sys.stdout.write(model + ": Loading of a model file failed.\nrun found error, exit\n")
        sys.exit(250)
    xml = z.read("3D/3dmodel.model").decode("utf-8", "replace") if "3D/3dmodel.model" in z.namelist() else ""
    tag = _re.search(r'<metadata\s+name="OrcaSlicer"\s*>([^<]*)<', xml)
    app = _re.search(r'<metadata\s+name="Application"\s*>BambuStudio-(\d+)\.(\d+)\.(\d+)', xml)
    # The saving slicer must not be newer than the CLI. The OrcaSlicer tag, when present, is what is compared
    # (2.4.2 passes, 9.9.9 fails); otherwise the Bambu Studio version (02.04.99 passes, 02.05.00 fails).
    too_new = None
    if tag:
        v = tuple(int(x) for x in _re.findall(r"\d+", tag.group(1))[:3])
        too_new = tag.group(1) if v > (2, 4, 2) else None
    elif app:
        v = (int(app.group(1)), int(app.group(2)))
        too_new = ".".join(app.groups()) if v > (2, 4) else None
    # `--allow-newer-file` is a BARE flag (no value) and lifts this check only (measured on 2.5.1, 2026-12-19).
    if too_new and "--allow-newer-file" not in argv:
        if logf:
            open(logf, "a").write("Version Check: File Version %s not supported by current cli version 2.4.2\n" % too_new)
        sys.stdout.write("run found error, exit\n")      # and nothing else on stdout/stderr, as measured
        sys.exit(232)
    if "Metadata/layer_config_ranges.xml" in z.namelist():
        # A height range with no layer_height crashes the real 2.4.2 (exit 139, nothing printed; measured 2026-10-23).
        ranges = z.read("Metadata/layer_config_ranges.xml").decode("utf-8", "replace")
        if any('opt_key="layer_height"' not in r for r in _re.findall(r"<range\b.*?</range>", ranges, _re.S)):
            os.kill(os.getpid(), _signal.SIGSEGV)
    if "Metadata/project_settings.config" in z.namelist():
        embedded = json.loads(z.read("Metadata/project_settings.config"))
        if isinstance(embedded.get("filament_id"), list):
            # `filament_id` is a scalar preset identity; as a per-slot list it kills real Orca right after load
            os.kill(os.getpid(), _signal.SIGSEGV)

# Orca's own built-in defaults for settings no preset mentions, which the real binary reports in --export-settings.
merged = json.loads(os.environ.get("FAKE_ORCA_DEFAULTS", "{}"))
merged.update(embedded)             # presets are laid OVER the embedded values, key by key (measured)
for opt in ("--load-settings", "--load-filaments"):
    for p in (arg(opt) or "").split(";"):
        if p:
            d = json.load(open(p))
            assert d.get("from") == "system", "settings file lacks from=system"
            assert "inherits" not in d, "the CLI does not follow inherits; files must be flattened"
            merged.update(d)
# Measured on the real 2.5.1 with a Bambu Studio 2.9 project (2026-12-19; pinned for real in test_orca_real.py): Orca validates the
# MERGED settings and refuses a value outside its bounds (Bambu writes -1 for "auto"), and a plate whose project turns
# `support_object_skip_flush` on cannot have its objects labelled when the G-code is written (exit 156, stderr only).
_raft = merged.get("raft_first_layer_expansion")
if _raft is not None and float(str(_raft).strip("[]'\" ") or 0) < 0:
    sys.stdout.write("run found error, exit\n")
    sys.stderr.write("Param values in 3mf/config error: \nraft_first_layer_expansion: %s not in range [0, 3.40282e+38]\n" % _raft)
    sys.exit(238)
if mode == "stale_settings":
    merged["wall_loops"] = "2"                       # Orca 'ignored' the override
if exp:
    json.dump(merged, open(exp, "w"))
if mode == "no_gcode":
    sys.exit(0)
def _flag_on(v):
    v = v[0] if isinstance(v, list) and v else v
    return str(v).strip().lower() in ("1", "true")
if _flag_on(merged.get("support_object_skip_flush")) and _flag_on(merged.get("gcode_label_objects")):
    sys.stdout.write("run found error, exit\n")
    sys.stderr.write("Unknown label object id!\n")
    sys.exit(156)
os.makedirs(outdir, exist_ok=True)
gc = os.environ.get("FAKE_ORCA_GCODE")
body = open(gc).read() if gc else "; total layers count = 1\n"

# ---- object labels, as the real 2.4.2 writes them (measured 2026-10-20; pinned for real in test_object_labels.py):
# Klipper flavour with `exclude_object` on -> one EXCLUDE_OBJECT_DEFINE per object plus START/END round it; a Bambu
# machine with `gcode_label_objects` on -> a `; model label id:` header and `; start printing object, unique label id`.
def _on(v):
    v = v[0] if isinstance(v, list) and v else v
    return str(v).strip().lower() in ("1", "true")
def _count_objects():
    if model.lower().endswith(".3mf") and os.path.isfile(model):
        try:
            x = _zipfile.ZipFile(model).read("3D/3dmodel.model").decode("utf-8", "replace")
            b = _re.search(r"<build[^>]*>(.*?)</build>", x, _re.S)
            return max(1, len(_re.findall(r"<item\b", b.group(1)))) if b else 1
        except Exception:
            return 1
    c = arg("--clone-objects")
    return sum(int(v) for v in c.split(",") if v.strip()) if c else 1
if mode != "no_labels" and _on(merged.get("gcode_label_objects")) and "EXCLUDE_OBJECT_DEFINE" not in body \
        and "unique label id" not in body:
    n = _count_objects()
    flav = merged.get("gcode_flavor"); flav = flav[0] if isinstance(flav, list) and flav else flav
    if str(flav) == "klipper" and _on(merged.get("exclude_object")):
        names = ["model_id_0_copy_%d" % i for i in range(n)]
        labels = "".join("EXCLUDE_OBJECT_DEFINE NAME=%s CENTER=%d,10 POLYGON=[[0,0],[20,0],[20,20],[0,20],[0,0]]\n"
                         % (nm, 10 + 30 * i) for i, nm in enumerate(names))
        labels += "".join("EXCLUDE_OBJECT_START NAME=%s\nEXCLUDE_OBJECT_END NAME=%s\n" % (nm, nm) for nm in names)
    elif str(merged.get("printer_model", "")).lower().startswith("bambu lab"):
        ids = [14 + 11 * i for i in range(n)]
        labels = "; model label id: " + ",".join(map(str, ids)) + "\n" + "".join(
            "; printing object model.stl_%d id:0 copy 0\n; start printing object, unique label id: %d\nM624 AQAAAAAAAAA=\n"
            "; stop printing object, unique label id: %d\nM625\n" % (i + 1, j, j) for i, j in enumerate(ids))
    else:
        labels = ""
    body = labels + body
if mode == "empty_gcode":
    body = ""
if mode == "truncated_gcode":
    # Orca writes its totals as a FOOTER, so a file killed part-way through
    # (full disk, SIGKILL, crash after the first layers) is non-empty and
    # carries no totals at all. Exit 0, because the write died, not Orca.
    body = body.split("; CONFIG_BLOCK_END")[0] if "; CONFIG_BLOCK_END" in body else body[: len(body) // 2]
open(os.path.join(outdir, "plate_1.gcode"), "w").write(body)
if mode == "two_plates":
    # A multi-plate project: the real Orca writes one G-code per plate into the output directory
    # and exits 0, which is why "it worked" and "it made what you asked for" are different claims.
    open(os.path.join(outdir, "plate_2.gcode"), "w").write(body)
sys.exit(0)
'''


def make_fake_orca(path: Path) -> Path:
    if sys.platform == "win32":
        import pytest
        pytest.skip("the stand-in OrcaSlicer is a #! script; Windows cannot start a file by its #! line "
                    "(Orca on Windows is slice W3, which runs the real one)")
    path.write_text(FAKE_ORCA.replace("__PYTHON__", sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def make_cube(path: Path) -> Path:
    path.write_text("solid c\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 0 20 30\n"
                    "endloop\nendfacet\nendsolid c\n")
    return path
