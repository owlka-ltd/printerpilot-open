"""The prime tower in REAL slices, one printer at a time: the Snapmaker U1 and the Bambu A1 with the real OrcaSlicer, the
Bambu H3C with the real Bambu Studio.

Skipped where the slicer is not installed, like every other real-slicer test here. Small models, one slice at a time.
Everything is read back from the G-code: a setting that says "tower" and a file without one is the bug this pins."""
import json
import re
import zipfile
from pathlib import Path

import pytest

from adapt_helpers import CONTENT_TYPES, ROOT_RELS
from printerpilot_hub.adapt import copies, packing, rewrite
from printerpilot_hub.adapt import tower as T
from printerpilot_hub.slicer import bambu_cli, prime_tower, runner, tower_shape
from printerpilot_hub.slicer.profiles import ProfileStore

COLOURS = ["#FF0000", "#0000FF", "#00FF00", "#FFFF00"]
PRESETS = {"u1": ("Snapmaker", "Snapmaker U1 (0.4 nozzle)", "0.20 Standard @Snapmaker U1 (0.4 nozzle)", "Snapmaker PLA Basic @U1"),
           "a1": ("BBL", "Bambu Lab A1 0.4 nozzle", "0.20mm Standard @BBL A1", "Bambu PLA Basic @BBL A1"),
           "h3c": ("BBL", "Bambu Lab H3C 0.4 nozzle", "0.20mm Standard @BBL H3C", "Bambu PLA Basic @BBL H3C")}


def _installed(printer: str) -> bool:
    if printer != "h3c":
        return Path(runner.orca_binary()).is_file()
    try:
        bambu_cli.find_install()
    except bambu_cli.BambuStudioMissing:
        return False
    return True


@pytest.fixture(params=list(PRESETS))
def printer(request):
    if not _installed(request.param):
        pytest.skip(f"the real slicer for the {request.param} is not installed")
    return Printer(request.param)


class Printer:
    def __init__(self, key: str):
        vendor, machine, process, filament = PRESETS[key]
        self.key = key
        self.store = bambu_cli.store_for(bambu_cli.find_install()) if key == "h3c" else ProfileStore()
        self.machine, self.process, self.filament = (self.store.resolve(vendor, k, n) for k, n in
                                                     (("machine", machine), ("process", process), ("filament", filament)))
        self.bed = packing.usable_bed(self.machine.settings, name="the bed")

    def settings(self, n: int) -> dict:
        flush = ["0" if i == j else "280" for i in range(n) for j in range(n)]
        return rewrite.assemble_config(self.machine, self.process, [self.filament] * n, overrides={}, colours=COLOURS[:n],
                                       flush_matrix=flush, source_version="2.5.1")[0]

    async def slice(self, model: Path, work: Path, n: int, arrange: bool = False, **overrides):
        overrides = {"curr_bed_type": "Textured PEI Plate", **overrides}
        args = (model, self.machine, self.process, [self.filament] * n, overrides, {"arrange": arrange})
        if self.key == "h3c":
            return await bambu_cli.slice(*args, engine=bambu_cli.engine_for({"family": "bambu", "model": "H3C"}),
                                         tools=list(range(1, n + 1)), colours=COLOURS[:n], workdir=work)
        return await runner.slice(*args, store=self.store, workdir=work)


def blocks(path: Path, cfg: dict | None, boxes) -> Path:
    """A Bambu project of plain blocks: ``boxes`` = (x, y, width, depth, height, filament), x and y the low corner."""
    objs = []
    for i, (_x, _y, w, d, h, _f) in enumerate(boxes, 1):
        v = [(0, 0, 0), (w, 0, 0), (w, d, 0), (0, d, 0), (0, 0, h), (w, 0, h), (w, d, h), (0, d, h)]
        t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
             (3, 0, 4), (3, 4, 7)]
        objs.append(f'<object id="{i}" type="model"><mesh><vertices>'
                    + "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in v) + "</vertices><triangles>"
                    + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t) + "</triangles></mesh></object>")
    items = "".join(f'<item objectid="{i}" transform="1 0 0 0 1 0 0 0 1 {b[0]} {b[1]} 0" printable="1"/>'
                    for i, b in enumerate(boxes, 1))
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
             'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">'
             '<metadata name="Application">BambuStudio-02.03.00.70</metadata>'
             '<metadata name="BambuStudio:3mfVersion">1</metadata>'
             f'<resources>{"".join(objs)}</resources><build>{items}</build></model>')
    settings = ('<?xml version="1.0" encoding="UTF-8"?><config>'
                + "".join(f'<object id="{i}"><metadata key="name" value="b{i}"/><metadata key="extruder" value="{b[5]}"/>'
                          f'<part id="{i}" subtype="normal_part"><metadata key="name" value="b{i}"/></part></object>'
                          for i, b in enumerate(boxes, 1))
                + '<plate><metadata key="plater_id" value="1"/>'
                + "".join(f'<model_instance><metadata key="object_id" value="{i}"/><metadata key="instance_id" value="0"/>'
                          f'<metadata key="identify_id" value="{50 + i}"/></model_instance>' for i in range(1, len(boxes) + 1))
                + "</plate></config>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", ROOT_RELS)
        z.writestr("3D/3dmodel.model", model)
        z.writestr("Metadata/model_settings.config", settings)
        if cfg is not None:
            z.writestr("Metadata/project_settings.config", json.dumps(cfg))
    return path


def read(gcode: str) -> dict:
    """What was printed: the box round the tower and round everything else (skirt, brim and priming left out)."""
    boxes: dict[str, list[float]] = {}
    cfg: dict[str, str] = {}
    x = y = 0.0
    kind = ""
    for line in Path(gcode).read_text(errors="replace").splitlines():
        if m := re.match(r"; ?(?:TYPE|FEATURE): ?(.*)", line):
            kind = "tower" if "rime tower" in m[1] else ("part" if re.search("wall|surface|infill", m[1], re.I) else "")
        elif m := re.match(r"; (\w+) = (.*)$", line):
            cfg[m[1]] = m[2]
        elif re.match(r"G[0123] ", line):
            d = {a: float(v) for a, v in re.findall(r"([XYE])(-?\d*\.?\d+)", line.split(";")[0])}
            nx, ny = d.get("X", x), d.get("Y", y)
            if kind and d.get("E", 0) > 0 and (nx, ny) != (x, y):
                b = boxes.setdefault(kind, [9e9, 9e9, -9e9, -9e9])
                boxes[kind] = [min(b[0], x, nx), min(b[1], y, ny), max(b[2], x, nx), max(b[3], y, ny)]
            x, y = nx, ny
    return {"tower": boxes.get("tower"), "part": boxes.get("part"), "cfg": cfg}


def assert_stands_well(p: Printer, got: dict, *, filaments: int, height: float, parts=None) -> None:
    """On the bed, off the no-go areas and the parts, and no bigger than what was kept clear for it."""
    t = got["tower"]
    assert t is not None, "no prime tower in the G-code"
    x0, y0, x1, y1 = p.bed.box
    assert x0 <= t[0] and y0 <= t[1] and t[2] <= x1 and t[3] <= y1, ("off the bed", t)
    poly = packing.rect_poly(tuple(t))
    for k in p.bed.keep_out:
        assert not packing.overlap(poly, packing.convex_hull(k.poly)), ("on a no-go area", k.what, t)
    for b in parts if parts is not None else [got["part"]]:
        assert not packing.overlap(poly, packing.rect_poly(tuple(b))), ("through a part", t, b)
    w, d, margin = T.footprint(p.settings(filaments), filaments, height)
    print(p.key, "tower", [round(v, 1) for v in t], "estimate", round(w + 2 * margin, 1), round(d + 2 * margin, 1))
    assert t[2] - t[0] <= w + 2 * margin + 1 and t[3] - t[1] <= d + 2 * margin + 1, "bigger than the room kept for it"


async def test_two_colours_of_one_material_get_a_tower_clear_of_the_model(printer, tmp_path):
    """The second block stands exactly where both slicers put a tower by default, so it must be moved."""
    boxes = [(90, 110, 20, 20, 3, 1), (15, 215, 20, 20, 3, 2)]
    src = blocks(tmp_path / "two.3mf", printer.settings(2), boxes)
    r = await printer.slice(src, tmp_path / "w", 2)
    assert r.ok, r.error
    got = read(r.gcode_path)
    assert_stands_well(printer, got, filaments=2, height=3, parts=[(x, y, x + w, y + d) for x, y, w, d, _h, _f in boxes])
    assert prime_tower.MISSING not in r.warnings
    # what the customer and the printer are told about the filament is what it always was
    suffix = " (PrinterPilot)" if printer.key == "h3c" else ""
    assert re.findall(r'"?([^";]+)"?', got["cfg"]["filament_settings_id"]) == [printer.filament.name + suffix] * 2
    assert "#" not in got["cfg"]["filament_settings_id"]
    assert got["cfg"]["flush_volumes_matrix"].startswith("0,") and len(set(got["cfg"]["filament_ids"].split(";"))) == 1


@pytest.mark.parametrize("why", ["one colour", "switched off"])
async def test_no_tower_for_one_colour_or_when_switched_off(printer, tmp_path, why):
    fil = 1 if why == "one colour" else 2
    src = blocks(tmp_path / "m.3mf", printer.settings(4), [(90, 110, 20, 20, 2, 1), (125, 110, 20, 20, 2, fil)])
    r = await printer.slice(src, tmp_path / "w", 4, **({} if why == "one colour" else {"enable_prime_tower": "0"}))
    assert r.ok, r.error
    assert read(r.gcode_path)["tower"] is None and prime_tower.MISSING not in r.warnings


async def test_a_tall_four_colour_print_stays_inside_the_room_kept_for_it(printer, tmp_path):
    boxes = [(100 + 14 * i, 110, 10, 10, 110, i + 1) for i in range(4)]
    src = blocks(tmp_path / "tall.3mf", printer.settings(4), boxes)
    r = await printer.slice(src, tmp_path / "w", 4, sparse_infill_density="0%", wall_loops="1", initial_layer_print_height="0.28",
                            layer_height="0.28")
    assert r.ok, r.error
    got = read(r.gcode_path)
    assert_stands_well(printer, got, filaments=4, height=110)


async def test_fill_the_plate_leaves_the_tower_room_and_the_slice_uses_it(printer, tmp_path):
    src = blocks(tmp_path / "pair.3mf", printer.settings(2), [(60, 60, 60, 60, 1, 1), (125, 60, 20, 60, 1, 2)])
    full = tmp_path / "full.3mf"
    info = copies.make_copies(src, full, printer.bed, None, cfg=printer.settings(2))
    assert info["placed"] > 1
    r = await printer.slice(full, tmp_path / "w", 2, sparse_infill_density="5%")
    assert r.ok, r.error
    sets = [packing.bbox([tuple(q) for q in pl["polygon"]]) for pl in info["layout"]]
    assert_stands_well(printer, read(r.gcode_path), filaments=2, height=1, parts=sets)


async def test_when_the_slicer_lays_the_plate_out_it_goes_round_the_tower(printer, tmp_path):
    x0, y0, x1, y1 = printer.bed.box
    side = min(x1 - x0, y1 - y0) - 60
    src = blocks(tmp_path / "big.3mf", printer.settings(2), [(0, 0, side, side, 0.6, 1), (300, 300, 12, 12, 0.6, 2)])
    r = await printer.slice(src, tmp_path / "w", 2, arrange=True, sparse_infill_density="5%")
    assert r.ok, r.error
    got = read(r.gcode_path)
    t = got["tower"]
    assert t is not None and x0 <= t[0] and y0 <= t[1] and t[2] <= x1 and t[3] <= y1, t
    big = _solid(r.gcode_path, side)
    assert not packing.overlap(packing.rect_poly(tuple(t)), packing.rect_poly(big)), ("through the part", t, big)


async def test_a_tower_too_tall_for_how_thin_it_is_is_made_again_thicker(printer, tmp_path):
    """In flexible filament both slicers' own tower is a
    little over 5 : 1 at this height, so the first slice is refused and made again."""
    tall = 250 if printer.key == "u1" else 150
    boxes = [(100, 110, 10, 10, tall, 1), (114, 110, 10, 10, tall, 2)]
    src = blocks(tmp_path / "tall.3mf", printer.settings(2), boxes)
    kw = dict(sparse_infill_density="0%", wall_loops="1", initial_layer_print_height="0.28", layer_height="0.28",
              filament_type="TPU")
    r = await printer.slice(src, tmp_path / "w", 2, **kw)
    assert r.ok, r.error
    assert (tmp_path / "w" / "sturdier-1").is_dir() and not list((tmp_path / "w" / "out").glob("*.gcode*"))
    real = tower_shape.measure(Path(r.gcode_path))
    print(printer.key, real.to_dict(), r.warnings)
    assert real.flexible and real.height > 100 and not real.too_thin and real.slenderness <= 5.05
    assert "made it sturdier" in r.warnings[0]
    got = read(r.gcode_path)
    t = packing.rect_poly(tuple(got["tower"]))
    assert packing.bbox(t) == pytest.approx(real.box, abs=1.0)
    x0, y0, x1, y1 = printer.bed.box
    assert x0 <= real.box[0] and y0 <= real.box[1] and real.box[2] <= x1 and real.box[3] <= y1
    assert not packing.overlap(t, packing.rect_poly(tuple(got["part"])))
    assert r.tower_skippable is (printer.key == "u1")
    names = {m for m in re.findall(r"EXCLUDE_OBJECT_DEFINE NAME=(\S+)", Path(r.gcode_path).read_text())}
    assert ("PRIME_TOWER" in names) is (printer.key == "u1")


def _solid(gcode: str, side: float) -> tuple[float, float, float, float]:
    """The big block, found by its longest straight walls."""
    x = y = 0.0
    pts = []
    for line in Path(gcode).read_text(errors="replace").splitlines():
        if re.match(r"G[01] ", line):
            d = {a: float(v) for a, v in re.findall(r"([XYE])(-?\d*\.?\d+)", line.split(";")[0])}
            nx, ny = d.get("X", x), d.get("Y", y)
            if d.get("E", 0) > 0 and max(abs(nx - x), abs(ny - y)) > side * 0.9 and min(abs(nx - x), abs(ny - y)) < 0.01:
                pts += [(x, y), (nx, ny)]
            x, y = nx, ny
    return packing.bbox(pts)


@pytest.mark.parametrize("corner", ["low", "high"])
async def test_a_tower_moved_to_a_corner_of_the_bed_prints_there(printer, tmp_path, corner):
    """"How many fit" may put the tower in any corner of the bed, 3 mm from its edge. The real slicer must build it there."""
    x0, y0, x1, y1 = printer.bed.box
    rects = packing.tower_spots(printer.bed, packing.tower_rect(printer.settings(2), filaments=2, height=1.0), 3.0)
    want = (min if corner == "low" else max)(rects[1:], key=lambda r: r[0] + r[1])
    margin = T.footprint(printer.settings(2), 2, 1.0)[2]
    cfg = {**printer.settings(2), "wipe_tower_x": [f"{want[0] + margin:g}"], "wipe_tower_y": [f"{want[1] + margin:g}"]}
    # a part that fills the bed from the tower's edge (5 mm off it) to the far side
    near, far = 5.0, 4.0
    a, b = ((want[2] + near, x1 - far) if corner == "low" else (x0 + far, want[0] - near))
    boxes = [(a, y0 + 25, b - a, y1 - y0 - 30, 1, 1), (a, y0 + 5, b - a, 15, 1, 2)]
    src = blocks(tmp_path / "corner.3mf", cfg, boxes)
    r = await printer.slice(src, tmp_path / "w", 2, sparse_infill_density="5%")
    assert r.ok, r.error
    got = read(r.gcode_path)
    assert_stands_well(printer, got, filaments=2, height=1, parts=[(x, y, x + w, y + d) for x, y, w, d, _h, _f in boxes])
    t = got["tower"]
    assert abs(t[0] - want[0]) < 1.5 and abs(t[1] - want[1]) < 1.5, ("not built in the corner it was given", t, want)


async def test_a_part_that_only_leaves_a_corner_moves_the_tower_there_and_it_prints_clear(printer, tmp_path):
    """The whole way: a file whose tower stands through its part, laid out by "how many fit", written, then sliced."""
    x0, y0, x1, y1 = printer.bed.box
    side = min(x1 - x0, y1 - y0) - 50
    cfg = {**printer.settings(2), "wipe_tower_x": [f"{(x0 + x1) / 2:g}"], "wipe_tower_y": [f"{(y0 + y1) / 2:g}"]}
    src = blocks(tmp_path / "shield.3mf", cfg, [(x0 + 20, y0 + 40, side, side - 20, 1, 1), (x0 + 20, y0 + 20, side, 15, 1, 2)])
    out = tmp_path / "one.3mf"
    info = copies.make_copies(src, out, printer.bed, 1, cfg=cfg)
    with zipfile.ZipFile(out) as z:
        moved = json.loads(z.read("Metadata/project_settings.config"))
    assert moved["wipe_tower_x"] != cfg["wipe_tower_x"], "the tower was left standing through the part"
    r = await printer.slice(out, tmp_path / "w", 2, sparse_infill_density="5%")
    assert r.ok, r.error
    got = read(r.gcode_path)
    part = packing.bbox([tuple(q) for q in info["layout"][0]["polygon"]])
    assert_stands_well(printer, got, filaments=2, height=1, parts=[part])
    margin = T.footprint(cfg, 2, 1.0)[2]
    assert abs(got["tower"][0] - (float(moved["wipe_tower_x"][0]) - margin)) < 1.5, "not where the layout put it"


async def test_no_room_is_said_before_slicing(printer, tmp_path):
    x0, y0, x1, y1 = printer.bed.box
    src = blocks(tmp_path / "huge.3mf", printer.settings(2), [(x0 + 5, y0 + 5, x1 - x0 - 10, y1 - y0 - 10, 1, 1),
                                                              (x0 + 5, y0 + 5, 20, 20, 2, 2)])
    r = await printer.slice(src, tmp_path / "w", 2)
    assert not r.ok and r.error.kind == prime_tower.NO_ROOM and not r.command, r.error
    assert "no room" in r.error.message and "prime tower" in r.error.message


@pytest.mark.parametrize("lost", ["printer_settings_id", "print_settings_id", "filament_settings_id", "nozzle_diameter"])
async def test_a_project_that_does_not_name_its_presets_slices_on_the_h3c(tmp_path, lost):
    """Bambu Studio's command line crashed with exit -11 and no message."""
    if not _installed("h3c"):
        pytest.skip("Bambu Studio is not installed")
    p = Printer("h3c")
    cfg = p.settings(2)
    del cfg[lost]
    src = blocks(tmp_path / "nameless.3mf", cfg, [(90, 110, 20, 20, 1, 1), (125, 110, 20, 20, 1, 2)])
    before = src.read_bytes()
    r = await p.slice(src, tmp_path / "w", 2)
    assert r.ok, r.error
    assert src.read_bytes() == before
