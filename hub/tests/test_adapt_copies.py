"""Copies / fill the plate (adapt/copies.py): N of a model on one plate, laid out to fit the printer's own bed.

These pin the file that comes out (not just the numbers): the build items, the Bambu plate instances, the colours, the refusals, and
that the copies are sliced where they were put. The fixtures are Bambu-shaped (a component object whose parts have their own
extruders, a scaled item, p:UUIDs, a plate with a model_instance) and small; the real 190 MB macaroon is used where it exists."""
import json
import re
import struct
import zipfile
from pathlib import Path

import pytest

from adapt_helpers import CONTENT_TYPES, ROOT_RELS, a1_settings, four_colour_cfg, make_3mf
from printerpilot_hub.adapt import copies as C
from printerpilot_hub.adapt import layout
from printerpilot_hub.adapt.source import parse_polygon

U1_BED = C.bed_from_settings({"printable_area": ["0.5x1", "270.5x1", "270.5x271", "0.5x271"], "bed_exclude_area": ["0x0"]},
                             "the U1")
NS = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"'


def cube(cid: int, w: float, d: float, h: float, ox: float = 0.0, oy: float = 0.0) -> str:
    x0, x1, y0, y1 = ox - w / 2, ox + w / 2, oy - d / 2, oy + d / 2
    v = [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0), (x0, y0, h), (x1, y0, h), (x1, y1, h), (x0, y1, h)]
    t = [(0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6), (0, 4, 5), (0, 5, 1), (1, 5, 6), (1, 6, 2), (2, 6, 7), (2, 7, 3),
         (3, 7, 4), (3, 4, 0)]
    return (f'<object id="{cid}" type="model"><mesh><vertices>'
            + "".join(f'<vertex x="{a}" y="{b}" z="{c}"/>' for a, b, c in v) + '</vertices><triangles>'
            + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t) + '</triangles></mesh></object>')


def macaroon(path: Path, *, body: float = 83.3, scale: float = 0.9, cfg: dict | None = None, item_xy=(131.5, 132.0),
             plates: int = 1) -> Path:
    """A Bambu-project-shaped file: one build item (object 14) made of three component volumes held in a separate
    object file, scaled like the real macaroon (0.9 -> ~75 mm), painted with three different extruders."""
    objfile = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" {NS}><resources>'
               + cube(1, body, body, 40) + cube(2, 20, 20, 8, ox=body / 2 - 10, oy=0) + cube(3, 20, 20, 8, ox=-body / 2 + 10, oy=0)
               + '</resources><build/></model>')
    main = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" {NS} requiredextensions="p">\n'
            ' <metadata name="Application">BambuStudio-02.03.01.00</metadata>\n <resources>\n'
            '  <object id="14" p:UUID="0000001d-61cb-4c03-9d28-80fed5dfa1dc" type="model">\n   <components>\n'
            + "".join(f'    <component p:path="/3D/Objects/object_1.model" objectid="{i}" p:UUID="001d000{i}-b206-40ff" '
                      f'transform="1 0 0 0 1 0 0 0 1 {3.5 * i} {-2.0 * i} 0"/>\n' for i in (1, 2, 3))
            + '   </components>\n  </object>\n </resources>\n'
            f' <build p:UUID="2c7c17d8-22b5-4d84-8835-1976022ea369">\n  <item objectid="14" p:UUID="0000000e-b1ec-4553-aec9-835e5b724bb4" '
            f'transform="{scale} 0 0 0 {scale} 0 0 0 {scale} {item_xy[0]} {item_xy[1]} 27.89" printable="1"/>\n </build>\n</model>\n')
    settings = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <object id="14">\n'
                '    <metadata key="name" value="Macaroon"/>\n    <metadata key="extruder" value="1"/>\n'
                + "".join(f'    <part id="{i}" subtype="normal_part">\n      <metadata key="name" value="p{i}"/>\n'
                          f'      <metadata key="extruder" value="{i}"/>\n    </part>\n' for i in (1, 2, 3))
                + '  </object>\n  <plate>\n    <metadata key="plater_id" value="1"/>\n'
                + '    <model_instance>\n      <metadata key="object_id" value="14" />\n'
                  '      <metadata key="instance_id" value="0" />\n      <metadata key="identify_id" value="340" />\n'
                  '    </model_instance>\n  </plate>\n'
                + ('  <plate>\n    <metadata key="plater_id" value="2"/>\n  </plate>\n' if plates > 1 else '')
                + '</config>\n')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", ROOT_RELS)
        z.writestr("3D/3dmodel.model", main)
        z.writestr("3D/Objects/object_1.model", objfile)
        z.writestr("Metadata/model_settings.config", settings)
        z.writestr("Metadata/project_settings.config", json.dumps(cfg if cfg is not None else four_colour_cfg()))
        z.writestr("Metadata/plate_1.gcode", "; one macaroon, stale\n")
        z.writestr("Metadata/plate_1.png", b"\x89PNG-bytes")
    return path


def read(path: Path, name: str) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(name).decode()


def items(path: Path) -> list[str]:
    return re.findall(r"<item\b[^>]*/>", read(path, "3D/3dmodel.model"))


def translations(path: Path) -> list[tuple[float, float]]:
    out = []
    for it in items(path):
        v = [float(x) for x in re.search(r'transform="([^"]*)"', it).group(1).split()]
        out.append((v[9], v[10]))
    return out


def feet(path: Path):
    hulls, plates = layout.object_footprints(path)
    return hulls, plates


def assert_on_bed_and_apart(path: Path, bed: C.Bed, n: int) -> None:
    """The whole point, measured from the FILE rather than from our own plan."""
    hulls, plates = feet(path)
    assert plates == 1 and len(hulls) == n
    assert all(layout._inside(bed.poly, q) for h in hulls for q in h), "a copy hangs off the bed"
    for i in range(n):
        for j in range(i + 1, n):
            assert not layout._overlap(hulls[i], hulls[j]), f"copies {i} and {j} overlap"
    verdict = layout.judge(path, bed.poly)
    assert verdict.reason == "kept_placed" and not verdict.arrange, "the layout checker must accept it as it stands"


# ---------------------------------------------------------------------------------------------- the Bambu macaroon case
def test_nine_macaroons_fill_the_u1_in_a_three_by_three_and_the_file_proves_it(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    r = C.make_copies(src, tmp_path / "d9.3mf", U1_BED, 9)
    assert r["ok"] and r["placed"] == 9 and r["max_fit"] == 9
    out = tmp_path / "d9.3mf"
    assert_on_bed_and_apart(out, U1_BED, 9)
    xs = sorted({round(x, 1) for x, _ in translations(out)})
    ys = sorted({round(y, 1) for _, y in translations(out)})
    assert len(xs) == 3 and len(ys) == 3, "a 3 x 3 grid, as laid out by hand"
    one = feet(src)[0][0]
    width = max(q[0] for q in one) - min(q[0] for q in one)
    assert xs[1] - xs[0] == pytest.approx(width + 8.0, abs=0.2), "pitch is the footprint plus the gap (83 by hand)"
    assert r["headline"].startswith("9 copies on the U1")


def test_fill_the_plate_finds_nine_and_ten_is_refused_saying_how_many_do(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    r = C.make_copies(src, tmp_path / "fill.3mf", U1_BED, None)
    assert r["placed"] == 9 and r["filled"] is True and r["headline"].startswith("Filled the plate: 9 copies")
    with pytest.raises(C.CopiesError) as e:
        C.make_copies(src, tmp_path / "ten.3mf", U1_BED, 10)
    assert "Only 9 of the 10 copies fit" in e.value.reason and "x" in e.value.reason
    assert e.value.extra["max_fit"] == 9 and "9" in e.value.fix
    assert not (tmp_path / "ten.3mf").exists(), "a refusal writes nothing"


def test_each_copy_keeps_its_colours_because_it_is_the_same_object(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    C.make_copies(src, tmp_path / "d9.3mf", U1_BED, 9)
    out = tmp_path / "d9.3mf"
    assert {re.search(r'objectid="(\d+)"', i).group(1) for i in items(out)} == {"14"}, "every copy points at the one object"
    # the object's volumes, their extruders and their settings are not touched at all
    obj = lambda p: re.search(r'<object id="14">.*?</object>', read(p, "Metadata/model_settings.config"), re.S).group(0)
    assert obj(out) == obj(src) and obj(out).count('key="extruder"') == 4
    name = "3D/Objects/object_1.model"
    assert read(out, name) == read(src, name), f"{name} must be byte for byte what it was"
    # the settings are the file's own but for the plate they were written for
    was, now = (json.loads(read(p, "Metadata/project_settings.config")) for p in (src, out))
    assert now.pop("printable_area") == ["0.5x1", "270.5x1", "270.5x271", "0.5x271"]
    was.pop("printable_area", None)
    assert now == was


MAX_BED = C.bed_from_settings({"printable_area": ["0x0", "500x0", "500x500", "0x500"]}, "the SV08 Max")


def stick(path: Path, w=29.0, h=69.0) -> Path:
    """One tall thin object from an A1 project: a spiky fidget."""
    main = (f'<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" {NS}><resources>' + cube(2, w, w, h)
            + '</resources><build><item objectid="2" transform="1 0 0 0 1 0 0 0 1 128 128 0" printable="1"/></build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", ROOT_RELS)
        z.writestr("3D/3dmodel.model", main)
        z.writestr("Metadata/project_settings.config", json.dumps({"printable_area": ["0x0", "256x0", "256x256", "0x256"],
                                                                    "filament_colour": ["#FFFFFF"]}))
    return path


def test_the_plate_says_which_bed_it_was_laid_out_for(tmp_path):
    """Orca moves everything by half the difference between the project's bed and the printer's: 20 fidgets from an A1
    project landed 122 mm off, in the Max's back corner. MUTATION: drop `_state_the_bed`."""
    C.make_copies(stick(tmp_path / "s.3mf"), tmp_path / "s20.3mf", MAX_BED, 20)
    cfg = json.loads(read(tmp_path / "s20.3mf", "Metadata/project_settings.config"))
    assert cfg["printable_area"] == ["0x0", "500x0", "500x500", "0x500"]


def test_old_plates_of_copies_are_cleared_whoever_makes_them(tmp_path, monkeypatch):
    """MUTATION: drop the rmtree in `new_folder` -> every plate the chat lays out is kept for good."""
    monkeypatch.setattr(C.paths, "data_dir", lambda: tmp_path)
    for _ in range(C.KEEP_FOLDERS + 5):
        C.new_folder().mkdir(parents=True)
    C.new_folder()
    assert len(list((tmp_path / "copies").iterdir())) == C.KEEP_FOLDERS


def test_tall_copies_stand_out_of_each_others_reach_when_there_is_room(tmp_path):
    """Spaced so one copy failing does not knock over its neighbours. 29 mm wide, 69 mm tall.
    MUTATION: never use `_out_of_reach` -> 8 mm apart."""
    p = stick(tmp_path / "s.3mf")
    plan = C.plan_copies(p, MAX_BED, 20)
    at = [(q.x, q.y) for q in plan.placements]
    near = min(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 for i, a in enumerate(at) for b in at[:i])
    assert len(at) == 20 and near >= 29 + 69, near
    # a fallen one reaches its own half width plus its height; and all stay in from the edge
    assert all(30 <= v - 14.5 and v + 14.5 <= 470 for q in at for v in q), at
    assert plan.max_fit > 100, "how many FIT is still the true number"
    # no room for that: they go as close as before rather than being refused
    many = C.plan_copies(p, MAX_BED, 60)
    assert many.placed == 60 and not many.out_of_reach
    # ...and that is SAID, here and when the plate is filled; a flat part says nothing about falling over
    assert many.could_topple
    assert C.plan_copies(p, MAX_BED, None).could_topple and not plan.could_topple
    assert "could knock over the next" in C.make_copies(p, tmp_path / "full.3mf", MAX_BED, None)["headline"]
    # a spacing he asked for is his; a flat part cannot fall over
    assert C.plan_copies(p, MAX_BED, 20, gap_mm=5).gap_mm == 5
    assert not C.plan_copies(stick(tmp_path / "flat.3mf", h=10), MAX_BED, 9).out_of_reach


def test_the_plate_lists_one_instance_per_copy_with_unique_ids(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    C.make_copies(src, tmp_path / "d9.3mf", U1_BED, 9)
    cfg = read(tmp_path / "d9.3mf", "Metadata/model_settings.config")
    inst = re.findall(r"<model_instance>.*?</model_instance>", cfg, re.S)
    assert len(inst) == 9
    ids = [int(re.search(r'instance_id" value="(\d+)"', i).group(1)) for i in inst]
    ident = [int(re.search(r'identify_id" value="(\d+)"', i).group(1)) for i in inst]
    assert ids == list(range(9)) and len(set(ident)) == 9 and ident[0] == 340, "the original keeps its id"
    assert all('object_id" value="14"' in i for i in inst)
    uuids = re.findall(r'p:UUID="([^"]+)"', " ".join(items(tmp_path / "d9.3mf")))
    assert len(set(uuids)) == 9, "an item UUID repeated is how Orca exits 204 with no message"


def test_a_stale_slice_of_one_copy_is_dropped_and_everything_else_survives(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    C.make_copies(src, tmp_path / "d4.3mf", U1_BED, 4)
    names = zipfile.ZipFile(tmp_path / "d4.3mf").namelist()
    assert "Metadata/plate_1.gcode" not in names and "Metadata/plate_1.png" in names
    assert zipfile.ZipFile(tmp_path / "d4.3mf").testzip() is None


def test_fewer_copies_sit_together_near_the_middle_not_in_a_corner(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    C.make_copies(src, tmp_path / "d2.3mf", U1_BED, 2)
    assert_on_bed_and_apart(tmp_path / "d2.3mf", U1_BED, 2)
    hulls, _ = feet(tmp_path / "d2.3mf")
    cx = sum(q[0] for h in hulls for q in h) / sum(len(h) for h in hulls)
    cy = sum(q[1] for h in hulls for q in h) / sum(len(h) for h in hulls)
    assert abs(cx - 135) < 45 and abs(cy - 135) < 45


def test_one_copy_is_a_normal_one_and_still_gets_laid_out_inside_the_bed(tmp_path):
    src = macaroon(tmp_path / "d.3mf", item_xy=(900.0, 900.0))       # the file puts it off the bed entirely
    r = C.make_copies(src, tmp_path / "d1.3mf", U1_BED, 1)
    assert r["placed"] == 1
    assert_on_bed_and_apart(tmp_path / "d1.3mf", U1_BED, 1)


# ---------------------------------------------------------------------------------------------- refusals, in words
def test_a_part_too_big_for_even_one_copy_says_so_with_both_sizes(tmp_path):
    src = macaroon(tmp_path / "big.3mf", body=300.0, scale=1.0)
    with pytest.raises(C.CopiesError) as e:
        C.make_copies(src, tmp_path / "x.3mf", U1_BED, 2)
    assert "Not even one copy fits" in e.value.reason and "304 x 300" in e.value.reason and "270 x 270" in e.value.reason
    assert e.value.extra["max_fit"] == 0


@pytest.mark.parametrize("bad", [0, -3, 1.5, "9", True])
def test_a_silly_count_is_refused_not_guessed(tmp_path, bad):
    with pytest.raises(C.CopiesError) as e:
        C.plan_copies(macaroon(tmp_path / "d.3mf"), U1_BED, bad)
    assert "whole number" in e.value.reason


def test_an_absurd_count_is_refused(tmp_path):
    with pytest.raises(C.CopiesError) as e:
        C.plan_copies(macaroon(tmp_path / "d.3mf"), U1_BED, C.MAX_COPIES + 1)
    assert "more than I will lay out" in e.value.reason


def test_a_file_with_two_build_plates_is_refused_not_quietly_flattened(tmp_path):
    with pytest.raises(C.CopiesError) as e:
        C.make_copies(macaroon(tmp_path / "two.3mf", plates=2), tmp_path / "x.3mf", U1_BED, 3)
    assert "2 build plates" in e.value.reason


def test_gcode_and_garbage_are_refused_in_words(tmp_path):
    g = tmp_path / "a.gcode"
    g.write_text("G28\n")
    with pytest.raises(C.CopiesError) as e:
        C.plan_copies(g, U1_BED, 2)
    assert "not a 3MF or STL" in e.value.reason
    bad = tmp_path / "bad.3mf"
    bad.write_bytes(b"not a zip")
    with pytest.raises(C.CopiesError) as e2:
        C.plan_copies(bad, U1_BED, 2)
    assert "could not measure" in e2.value.reason


def test_an_unknown_bed_is_not_invented(tmp_path):
    with pytest.raises(C.CopiesError) as e:
        C.plan_copies(macaroon(tmp_path / "d.3mf"), C.Bed([], [], "the Mystery"), 2)
    assert "do not know the shape of the Mystery's bed" in e.value.reason
    assert C.bed_from_settings({}, "x") is None


# ---------------------------------------------------------------------------------------------- the bed comes from data
def test_the_bed_is_the_printers_not_a_constant(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    big = C.bed_from_settings({"printable_area": ["0x0", "500x0", "500x500", "0x500"]}, "the Max")
    small = C.bed_from_settings({"printable_area": ["0x0", "180x0", "180x180", "0x180"]}, "the Mini")
    assert C.plan_copies(src, big, None).max_fit == 30              # 5 across x 6 deep: 78 x 75 mm plus 8 between
    assert C.plan_copies(src, small, None).max_fit == 4             # 2 x 2
    assert C.plan_copies(src, U1_BED, None).max_fit == 9


def test_an_excluded_part_of_the_bed_is_kept_clear(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    plain = C.plan_copies(src, U1_BED, None)
    cut = C.bed_from_settings({"printable_area": ["0.5x1", "270.5x1", "270.5x271", "0.5x271"],
                               "bed_exclude_area": ["0x200", "270x200", "270x270", "0x270"]}, "the U1")
    p = C.plan_copies(src, cut, None)
    assert p.max_fit < plain.max_fit and "the part of the bed the printer cannot use" in p.reserved
    C.make_copies(src, tmp_path / "cut.3mf", cut, None)
    hulls, _ = feet(tmp_path / "cut.3mf")
    assert max(q[1] for h in hulls for q in h) <= 200, "nothing stands in the excluded strip"


def test_a_prime_tower_is_reserved_when_one_will_be_built_and_not_when_not(tmp_path):
    tower = four_colour_cfg(enable_prime_tower="1", prime_tower_width="60", prime_tower_brim_width="5",
                            wipe_tower_x=["10"], wipe_tower_y=["10"])
    without = four_colour_cfg(enable_prime_tower="0", prime_tower_width="60", wipe_tower_x=["10"], wipe_tower_y=["10"])
    one_colour = a1_settings(enable_prime_tower="1", prime_tower_width="60", wipe_tower_x=["10"], wipe_tower_y=["10"])
    src = macaroon(tmp_path / "t.3mf", cfg=tower)
    a = C.plan_copies(src, U1_BED, None)
    assert a.max_fit < 9 and a.reserved == ["the prime tower"]
    assert C.plan_copies(macaroon(tmp_path / "n.3mf", cfg=without), U1_BED, None).max_fit == 9
    assert C.plan_copies(macaroon(tmp_path / "o.3mf", cfg=one_colour), U1_BED, None).max_fit == 9, "one filament: no tower"
    C.make_copies(src, tmp_path / "t5.3mf", U1_BED, None, cfg=tower)
    hulls, _ = feet(tmp_path / "t5.3mf")
    for h in hulls:                                               # no copy touches the tower square
        xs, ys = [q[0] for q in h], [q[1] for q in h]
        assert not (min(xs) < 10 + 60 + 5 and min(ys) < 10 + 60 + 5), "a copy sits on the prime tower"


def test_a_brim_and_a_wider_gap_both_cost_room(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    assert C.plan_copies(src, U1_BED, None).max_fit == 9
    brimmed = four_colour_cfg(brim_type="outer_only", brim_width="10")
    assert C.plan_copies(src, U1_BED, None, cfg=brimmed).max_fit < 9, "a 10 mm brim each side does not leave 8 mm"
    assert C.plan_copies(src, U1_BED, None, gap_mm=40).max_fit < 9
    assert C.plan_copies(src, U1_BED, None, gap_mm=2).max_fit == 9


# ---------------------------------------------------------------------------------------------- plain 3MF and STL
def test_a_plain_3mf_with_no_bambu_files_gets_copies_too(tmp_path):
    src = make_3mf(tmp_path / "plain.3mf", size=(40, 40, 20), with_settings=False)
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(tmp_path / "bare.3mf", "w") as zo:       # no model_settings, no project
        for n in zi.namelist():
            if n not in ("Metadata/model_settings.config", "Metadata/project_settings.config"):
                zo.writestr(n, zi.read(n))
    r = C.make_copies(tmp_path / "bare.3mf", tmp_path / "bare6.3mf", U1_BED, 6)
    assert r["placed"] == 6 and len(items(tmp_path / "bare6.3mf")) == 6
    assert_on_bed_and_apart(tmp_path / "bare6.3mf", U1_BED, 6)
    assert "Metadata/model_settings.config" not in zipfile.ZipFile(tmp_path / "bare6.3mf").namelist()


def stl(path: Path, w=30.0, d=20.0, h=10.0, off=(500.0, -300.0, 50.0), ascii_=False) -> Path:
    x0, y0, z0 = off
    v = [(x0, y0, z0), (x0 + w, y0, z0), (x0 + w, y0 + d, z0), (x0, y0 + d, z0),
         (x0, y0, z0 + h), (x0 + w, y0, z0 + h), (x0 + w, y0 + d, z0 + h), (x0, y0 + d, z0 + h)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
         (3, 0, 4), (3, 4, 7)]
    if ascii_:
        path.write_text("solid x\n" + "".join("facet normal 0 0 0\nouter loop\n" + "".join(
            f"vertex {v[i][0]} {v[i][1]} {v[i][2]}\n" for i in tri) + "endloop\nendfacet\n" for tri in t) + "endsolid x\n")
    else:
        path.write_bytes(b"\0" * 80 + struct.pack("<I", len(t)) + b"".join(
            struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0) for a, b, c in t))
    return path


@pytest.mark.parametrize("ascii_", [False, True])
def test_an_stl_becomes_a_3mf_with_the_copies_on_the_bed_wherever_its_own_origin_was(tmp_path, ascii_):
    src = stl(tmp_path / "part.stl", ascii_=ascii_)                 # authored 500 mm away from the origin
    r = C.make_copies(src, tmp_path / "part-x.3mf", U1_BED, None)
    assert r["placed"] == r["max_fit"] and r["placed"] >= 30
    out = tmp_path / "part-x.3mf"
    assert_on_bed_and_apart(out, U1_BED, r["placed"])
    assert read(out, "3D/3dmodel.model").count("<object ") == 1, "the mesh is stored once and placed many times"
    hulls, _ = feet(out)
    assert all(abs((max(q[0] for q in h) - min(q[0] for q in h)) - 30.0) < 0.01 for h in hulls)


def test_stl_asked_for_more_than_fit_is_refused_with_the_count_that_does(tmp_path):
    src = stl(tmp_path / "part.stl", w=100, d=100)
    with pytest.raises(C.CopiesError) as e:
        C.make_copies(src, tmp_path / "x.3mf", U1_BED, 12)
    assert e.value.extra["max_fit"] == 4 and "Only 4 of the 12" in e.value.reason


@pytest.mark.parametrize("dims", [(200, 3, 200), (3, 200, 200)])        # thin side is Y, or X: both stand on edge
def test_a_board_modelled_on_its_edge_is_counted_lying_flat_not_as_a_strip(tmp_path, dims):
    """Printables 73926, the 200 mm Skadis pegboard, is an STL standing 200 x 3 mm on the floor and 200 mm tall. Its footprint was a
    strip, so 'how many fit' said 29 on a 270 mm bed. Lying flat it is 200 x 200 and one fits."""
    from printerpilot_hub.adapt import fits
    src = stl(tmp_path / "board.stl", w=dims[0], d=dims[1], h=dims[2])
    ans = fits.answer(src, [fits.Target("u1", "U1", U1_BED)])
    assert ans["printers"][0]["fits"] == 1, ans["printers"][0]
    assert sorted(ans["set_size_mm"]) == [200.0, 200.0]
    r = C.make_copies(src, tmp_path / "board-x.3mf", U1_BED, None)
    assert r["placed"] == 1
    zs = [float(z) for z in re.findall(r'z="([-\d.e+]+)"', read(tmp_path / "board-x.3mf", "3D/3dmodel.model"))]
    assert max(zs) - min(zs) == pytest.approx(3.0), "the board is written 3 mm tall, flat on the plate"


def test_a_part_already_flat_or_chunky_is_not_turned(tmp_path):
    from printerpilot_hub.adapt import fits
    flat = fits.read_source(stl(tmp_path / "flat.stl", w=200, d=200, h=3))
    post = fits.read_source(stl(tmp_path / "post.stl", w=20, d=30, h=200))      # thin/mid = 0.67: a post, not a slab
    assert flat.laid_flat is None and post.laid_flat is None
    assert (round(post.box[2] - post.box[0]), round(post.box[3] - post.box[1])) == (20, 30)


# ---------------------------------------------------------------------------------------------- sliced where they were put
def test_the_copies_file_is_marked_so_the_slicer_does_not_re_pack_it(tmp_path):
    from printerpilot_hub.slicer.service import SlicerService
    src = macaroon(tmp_path / "d.3mf")
    C.make_copies(src, tmp_path / "d9.3mf", U1_BED, 9)
    assert C.is_laid_out(tmp_path / "d9.3mf") and not C.is_laid_out(src)
    assert SlicerService._plate_for(tmp_path / "d9.3mf", None) == {"arrange": False}
    assert SlicerService._plate_for(tmp_path / "d9.3mf", {"arrange": True}) == {"arrange": True}, "the caller still decides"
    assert SlicerService._plate_for(src, None) == {}
    assert SlicerService._plate_for(tmp_path / "missing.3mf", None) == {}


def test_a_plate_with_several_objects_is_copied_as_a_set_keeping_their_relative_places(tmp_path):
    src = macaroon(tmp_path / "d.3mf", body=30.0, scale=1.0)
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    main = files["3D/3dmodel.model"].decode()
    second = '<item objectid="14" p:UUID="0000000e-b1ec-4553-aec9-835e5b724bb5" transform="1 0 0 0 1 0 0 0 1 180 132 0" printable="1"/>'
    files["3D/3dmodel.model"] = main.replace("</build>", second + "\n </build>").encode()
    two = tmp_path / "two.3mf"
    with zipfile.ZipFile(two, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    r = C.make_copies(two, tmp_path / "two3.3mf", U1_BED, 3)
    assert r["placed"] == 3 and r["objects_per_copy"] == 2
    out = tmp_path / "two3.3mf"
    assert len(items(out)) == 6
    assert_on_bed_and_apart(out, U1_BED, 6)
    t = translations(out)
    gaps = {round(t[i + 1][0] - t[i][0], 3) for i in range(0, 6, 2)}
    assert gaps == {48.5}, "inside every copy the two objects stay 48.5 mm apart, as the designer placed them"
    inst = re.findall(r"<model_instance>.*?</model_instance>", read(out, "Metadata/model_settings.config"), re.S)
    assert len(inst) == 6 and sorted(int(re.search(r'instance_id" value="(\d+)"', i).group(1)) for i in inst) == list(range(6))


# ---------------------------------------------------------------------------------------------- the routes
from test_adapt_server import hub, post, settle   # noqa: E402,F401  (the fixture is the point)


async def prepared(hub, name="c.3mf"):
    f = make_3mf(hub.tmp / name, four_colour_cfg(), size=(30.0, 30.0, 20.0))
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "slice": False})
    assert r.status == 202
    return await settle(hub, (await r.json())["job_id"])


async def test_fill_the_plate_on_any_file_by_path_writes_a_new_plate_and_touches_nothing_else(hub):
    src = macaroon(hub.tmp / "d.3mf")
    before = src.read_bytes()
    r = await post(hub, "/v1/adapt/copies", {"path": str(src), "printer": "u1", "fill": True})
    assert r.status == 200, await r.text()
    j = await r.json()
    assert j["placed"] == j["max_fit"] == 9 and j["filled"] and j["bed_mm"] == [270.0, 270.0], "the bed is the U1's own profile"
    assert Path(j["path"]).is_file() and Path(j["path"]) != src and src.read_bytes() == before
    assert len(items(Path(j["path"]))) == 9
    assert hub.ctx.slicer.jobs == {}, "no slice was started"


async def test_the_other_printers_bigger_bed_holds_more(hub):
    src = macaroon(hub.tmp / "d.3mf")
    j = await (await post(hub, "/v1/adapt/copies", {"path": str(src), "printer": "max", "fill": True})).json()
    assert j["placed"] == 30 and j["bed_mm"] == [500.0, 500.0], "5 across x 6 deep on the SV08 Max's 500 mm bed"


async def test_too_many_is_a_422_that_says_how_many_fit(hub):
    src = macaroon(hub.tmp / "d.3mf")
    r = await post(hub, "/v1/adapt/copies", {"path": str(src), "printer": "u1", "count": 12})
    assert r.status == 422
    j = await r.json()
    assert j["reason"].startswith("Only 9 of the 12 copies fit") and j["max_fit"] == 9 and "9 or fewer" in j["fix"]


@pytest.mark.parametrize("body,status", [
    ({"count": 3, "fill": True}, 422), ({}, 422), ({"count": 0}, 422), ({"count": "3"}, 422), ({"count": True}, 422),
    ({"fill": "yes"}, 422), ({"count": 2, "gap_mm": -1}, 422), ({"count": 2, "gap_mm": "wide"}, 422),
    ({"count": 2, "printer": "nope"}, 404), ({"count": 2}, 422)])
async def test_bad_requests_are_refused_plainly(hub, body, status):
    src = macaroon(hub.tmp / "d.3mf")
    r = await post(hub, "/v1/adapt/copies", {"path": str(src), "printer": "u1", **body} if "printer" not in body and body != {"count": 2}
                   else {"path": str(src), **body})
    assert r.status == status, await r.text()
    assert (await r.json())["reason"]


async def test_a_path_that_is_not_a_model_is_refused(hub):
    g = hub.tmp / "a.gcode"
    g.write_text("G28\n")
    assert (await post(hub, "/v1/adapt/copies", {"path": str(g), "printer": "u1", "count": 2})).status == 422
    assert (await post(hub, "/v1/adapt/copies", {"path": str(hub.tmp / "none.3mf"), "printer": "u1", "count": 2})).status == 422


async def test_the_route_needs_the_token(hub):
    r = await post(hub, "/v1/adapt/copies", {"count": 2}, auth=False)
    assert r.status == 401


async def test_copies_on_a_prepared_file_change_what_the_slice_will_use_and_nothing_slices_yet(hub, monkeypatch):
    rec = hub.tmp / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    done = await prepared(hub)
    job = done["job_id"]
    one = done["result"]["adapted_path"]
    r = await post(hub, "/v1/adapt/copies", {"adapt_job": job, "count": 6})
    assert r.status == 200, await r.text()
    j = await r.json()
    assert j["placed"] == 6 and j["path"] != one and len(items(Path(j["path"]))) == 6
    now = (await (await hub.get(f"/v1/adapt/jobs/{job}", headers=hub.h)).json())["result"]
    assert now["status"] == "prepared" and now["numbers"] is None and now["adapted_path"] == j["path"]
    assert now["copies"]["placed"] == 6 and now["layout"]["reason"] == "copies" and now["slice_setup"]["arrange"] is False
    assert hub.ctx.slicer.jobs == {} and not rec.exists(), "asking for copies must not start Orca"
    # the render the app shows comes from the same file: all six are in it
    pv = await (await post(hub, "/v1/preview/model", {"adapt_job": job})).json()
    assert pv["bounds"]["max"][0] - pv["bounds"]["min"][0] > 100 and pv["triangle_count"] == 6 * 12, \
        "the preview holds all six copies, laid out across the plate"


async def test_slicing_a_prepared_plate_with_copies_slices_every_copy_where_it_was_put(hub, monkeypatch):
    rec = hub.tmp / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    done = await prepared(hub, "s.3mf")
    j = await (await post(hub, "/v1/adapt/copies", {"adapt_job": done["job_id"], "count": 4})).json()
    s = await (await post(hub, f"/v1/adapt/jobs/{done['job_id']}/slice", {})).json()
    sliced = await settle(hub, s["job_id"])
    assert sliced["result"]["status"] == "ready"
    argv = [json.loads(l) for l in rec.read_text().splitlines()][-1]
    assert argv[argv.index("--arrange") + 1] == "0", "Orca must not re-pack the copies"
    assert Path(argv[-1]).name == Path(j["path"]).name and len(items(Path(argv[-1]))) == 4
    assert sliced["result"]["adapted_path"] == j["path"]


async def test_one_copy_puts_the_plate_back_and_asking_twice_never_multiplies(hub):
    done = await prepared(hub, "r.3mf")
    job, one = done["job_id"], done["result"]["adapted_path"]
    a = await (await post(hub, "/v1/adapt/copies", {"adapt_job": job, "count": 4})).json()
    b = await (await post(hub, "/v1/adapt/copies", {"adapt_job": job, "count": 4})).json()
    assert len(items(Path(b["path"]))) == 4, "the second ask starts from the prepared file, not from the first four"
    assert not Path(a["path"]).exists(), "the superseded copies file is cleaned up"
    back = await (await post(hub, "/v1/adapt/copies", {"adapt_job": job, "count": 1})).json()
    assert back["reset"] and back["path"] == one and Path(one).is_file()
    now = (await (await hub.get(f"/v1/adapt/jobs/{job}", headers=hub.h)).json())["result"]
    assert "copies" not in now and now["adapted_path"] == one and now["layout"]["reason"] != "copies"


async def test_too_many_on_a_prepared_file_changes_nothing(hub):
    done = await prepared(hub, "n.3mf")
    r = await post(hub, "/v1/adapt/copies", {"adapt_job": done["job_id"], "count": 500})
    assert r.status == 422
    now = (await (await hub.get(f"/v1/adapt/jobs/{done['job_id']}", headers=hub.h)).json())["result"]
    assert now["adapted_path"] == done["result"]["adapted_path"] and "copies" not in now
    r2 = await post(hub, "/v1/adapt/copies", {"adapt_job": done["job_id"], "count": 300})
    assert r2.status == 422 and (await r2.json())["max_fit"] < 300


async def test_a_job_that_is_gone_or_was_never_prepared_is_a_404(hub):
    assert (await post(hub, "/v1/adapt/copies", {"adapt_job": "nope", "count": 2})).status == 404
    f = make_3mf(hub.tmp / "s.3mf", four_colour_cfg())
    j = await (await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1"})).json()
    ready = await settle(hub, j["job_id"])
    assert (await post(hub, "/v1/adapt/copies", {"adapt_job": ready["job_id"], "count": 2})).status == 404


def test_the_preview_of_the_copies_shows_every_copy_in_the_same_colours(tmp_path):
    """What the app draws (no slice): nine times the triangles, the same looks, spread over the plate."""
    from printerpilot_hub import preview3mf
    src = macaroon(tmp_path / "d.3mf")
    C.make_copies(src, tmp_path / "d9.3mf", U1_BED, 9)
    one, nine = preview3mf.build_preview(src), preview3mf.build_preview(tmp_path / "d9.3mf")
    assert nine["triangle_count"] == 9 * one["triangle_count"]
    assert nine["colours"] == one["colours"] and nine["coloured"] == one["coloured"]
    assert nine["bounds"]["max"][0] - nine["bounds"]["min"][0] > 200 and nine["bounds"]["max"][0] <= U1_BED.box[2]


# ---------------------------------------------------------------------------------------------- the real macaroon
REAL = Path("/tmp/macaroon9")
real_files = pytest.mark.skipif(not (REAL / "Macaroon_fidget-U1.3mf").is_file() or not (REAL / "Macaroon_fidget-U1-9up.3mf").is_file(),
                                reason="needs the real 190 MB macaroon project and the hand-made 9-up (kept in /tmp/macaroon9)")


@real_files
def test_the_real_macaroon_fills_the_u1_with_nine_like_the_hand_made_plate(tmp_path):
    """The case that started this: the user's 190 MB Bambu macaroon, a 3 x 3 on the U1. Compared with the plate made by hand."""
    src, hand = REAL / "Macaroon_fidget-U1.3mf", REAL / "Macaroon_fidget-U1-9up.3mf"
    r = C.make_copies(src, tmp_path / "mine.3mf", U1_BED, None)
    assert r["placed"] == r["max_fit"] == 9 and r["objects_per_copy"] == 1
    mine, theirs = feet(tmp_path / "mine.3mf")[0], feet(hand)[0]      # each parse of the 190 MB file costs seconds: once
    assert len(mine) == len(theirs) == 9
    assert all(layout._inside(U1_BED.poly, q) for h in mine for q in h), "a copy hangs off the bed"
    assert not any(layout._overlap(mine[i], mine[j]) for i in range(9) for j in range(i + 1, 9)), "two copies overlap"
    span = lambda hs, k: (min(q[k] for h in hs for q in h), max(q[k] for h in hs for q in h))
    for k in (0, 1):                                   # the same 3 x 3 footprint of the plate, to within a few millimetres
        assert (span(mine, k)[1] - span(mine, k)[0]) == pytest.approx(span(theirs, k)[1] - span(theirs, k)[0], abs=3)
    assert read(tmp_path / "mine.3mf", "Metadata/project_settings.config") == read(src, "Metadata/project_settings.config")
