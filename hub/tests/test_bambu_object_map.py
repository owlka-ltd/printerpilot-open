"""ONE PLATE-MAP FOOTPRINT FOR TWELVE STOCKINGS (A1).

Xmas_Slippers_94pc_x12_A1 was 12 build items of ONE object, sliced by Bambu Studio 02.09.01.70. Its `slice_info.config`
lists 12 objects (identify_id 85, 9..19) and its G-code labels 12, each with its own M624 bit -- label 10 is entered
twice a layer, always inside the front-right slipper's footprint -- but `plate_1.json` has ONE `bbox_objects` entry,
id 48, covering the whole plate. Bambu Handy: "Skipping objects is unavailable on Handy for this print."

These pin: the hub's picker rebuilds a per-object map from slice_info + the G-code's labels only when the two agree
exactly, refuses in words when they do not, and a Bambu Studio slice is repaired so each copy has its own footprint.
Synthetic projects in the real file's shape; no printer is touched.
"""
from __future__ import annotations

import hashlib
import json
import zipfile

import pytest

from printerpilot_hub.drivers import bambu, bambu_3mf

NAME = "圣诞袜-最终效果-16cm弹簧.stl_A"
# Three cells of the real plate, front row left to right: label id -> (x0, y0, x1, y1).
CELLS = {85: (24, 2, 91, 64), 9: (94, 2, 161, 64), 10: (164, 2, 231, 64)}


def gcode(cells=CELLS, extra_entry_for=10) -> bytes:
    out = ["; HEADER_BLOCK_START", "; model label id: 9,10,85", "; HEADER_BLOCK_END"]
    for layer in range(3):
        out.append("; CHANGE_LAYER")
        order = list(cells)
        if extra_entry_for is not None:
            order = [extra_entry_for] + order          # entered at the start of the layer AND in its turn
        for i in order:
            x0, y0, x1, y1 = cells[i]
            out += [f"; start printing object, unique label id: {i}", "M624 AQAAAAAAAAA=",
                    f"G1 X{x0} Y{y0} F42000", f"G1 X{x1} Y{y0} E1.0", f"G1 X{x1} Y{y1} E1.0",
                    f"G1 X{(x0 + x1) / 2} Y{(y0 + y1) / 2} E0.5", "M625",
                    f"; stop printing object, unique label id: {i}"]
    return ("\n".join(out) + "\n").encode()


def slice_info(ids) -> bytes:
    rows = "\n".join(f'    <object identify_id="{i}" name="{NAME}" skipped="false" />' for i in ids)
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <plate>\n    <metadata key="index" value="1"/>\n'
            f'    <metadata key="label_object_enabled" value="true"/>\n{rows}\n  </plate>\n</config>\n').encode()


def project(tmp_path, *, listed=(85, 9, 10), boxes=None, code=None, name="x.gcode.3mf"):
    """`boxes` None: the broken shape -- one entry, id 48, the whole plate."""
    if boxes is None:
        boxes = [{"id": 48, "name": NAME, "bbox": [28.09, 1.41, 231.39, 253.91], "area": 1294.2,
                  "layer_height": 0.2}]
    g = gcode() if code is None else code
    p = tmp_path / name
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Metadata/slice_info.config", slice_info(listed))
        z.writestr("Metadata/plate_1.json", json.dumps({"bbox_objects": boxes, "bed_type": "textured_plate",
                                                         "version": 2}))
        z.writestr("Metadata/plate_1.gcode", g)
        z.writestr("Metadata/plate_1.gcode.md5", hashlib.md5(g).hexdigest().upper())
        z.writestr("3D/3dmodel.model", "<model/>")
    return p


def test_the_slipper_shape_is_rebuilt_from_the_labels_one_footprint_each(tmp_path):
    objs, source = bambu_3mf.object_map(project(tmp_path))
    assert source == "gcode_labels"
    assert [o.id for o in objs] == [85, 9, 10]                    # slice_info's order and ids
    assert {o.id: tuple(o.bbox) for o in objs} == {i: tuple(map(float, c)) for i, c in CELLS.items()}
    assert all(o.name == NAME for o in objs)


def test_label_10_entered_twice_a_layer_is_still_one_slipper(tmp_path):
    """The real file enters label 10 twice a layer (1772 label lines vs 890). Its footprint stays its own cell."""
    objs, _ = bambu_3mf.object_map(project(tmp_path))
    ten = next(o for o in objs if o.id == 10)
    assert ten.bbox == [164.0, 2.0, 231.0, 64.0]


def test_the_map_the_app_gets_is_twelve_style_numbered_and_skippable(tmp_path):
    objs, _ = bambu_3mf.object_map(project(tmp_path))
    m = bambu.objects_map(objs, {}, "A1")
    assert [r["name"] for r in m["objects"]] == ["85", "9", "10"] and m["skippable"] is True
    front_right = max(m["objects"], key=lambda r: r["center"][0])
    assert front_right["name"] == "10"


def test_a_list_and_labels_that_disagree_are_refused_in_words(tmp_path):
    p = project(tmp_path, listed=(85, 9, 10, 11))                 # 11 is listed but the G-code never marks it
    with pytest.raises(bambu_3mf.ObjectMapError) as e:
        bambu_3mf.object_map(p)
    assert "cannot tell which part is which" in e.value.reason and "11" in e.value.reason
    assert bambu_3mf.objects_from_project(p) == []              # the never-raising reader: nothing to skip


def test_listed_objects_with_no_labels_and_no_footprints_are_refused(tmp_path):
    p = project(tmp_path, code=b"; no labels\nG1 X1 Y1 E1\n")
    with pytest.raises(bambu_3mf.ObjectMapError):
        bambu_3mf.object_map(p)


async def test_print_objects_says_why_instead_of_offering_a_skip(tmp_path, monkeypatch):
    d = bambu.BambuDriver({"id": "bambu-a1", "family": "bambu", "model": "A1"}, "127.0.0.1",
                          {"serial": "X", "access_code": "Y"})
    d._state = {"gcode_state": "RUNNING", "subtask_name": "Xmas", "gcode_file": "/data/Metadata/plate_1.gcode"}
    p = project(tmp_path, listed=(85, 9, 10, 11))
    with pytest.raises(bambu.Unsupported) as e:
        await d.print_objects(p)
    assert "will not offer to skip" in e.value.fix or "will not offer to skip" in str(e.value.reason)


def test_a_good_plate_map_is_used_as_it_is(tmp_path):
    boxes = [{"id": i, "name": NAME, "bbox": list(map(float, c))} for i, c in CELLS.items()]
    objs, source = bambu_3mf.object_map(project(tmp_path, boxes=boxes, code=b""))
    assert source == "plate_json" and [o.id for o in objs] == [85, 9, 10]


# ---------------------------------------------------------------- repairing a Bambu Studio slice
def test_repair_gives_each_copy_its_own_footprint_in_studios_shape_and_touches_nothing_else(tmp_path):
    p = project(tmp_path)
    with zipfile.ZipFile(p) as z:
        before = {n: z.read(n) for n in z.namelist()}
    assert bambu_3mf.repair_plate_json(p) == 3
    with zipfile.ZipFile(p) as z:
        after = {n: z.read(n) for n in z.namelist()}
    assert set(after) == set(before)
    for n in before:
        if n != "Metadata/plate_1.json":
            assert after[n] == before[n], n                     # the G-code and its md5 above all
    pj = json.loads(after["Metadata/plate_1.json"])
    assert [b["id"] for b in pj["bbox_objects"]] == [85, 9, 10]
    assert all(set(b) == {"id", "name", "bbox", "area", "layer_height"} for b in pj["bbox_objects"])
    assert pj["bed_type"] == "textured_plate" and pj["bbox_all"] == [24.0, 2.0, 231.0, 64.0]
    assert bambu_3mf.object_map(p)[1] == "plate_json"
    assert bambu_3mf.repair_plate_json(p) == 0                  # idempotent


def test_repair_leaves_a_disagreeing_file_alone(tmp_path):
    p = project(tmp_path, listed=(85, 9, 10, 11))
    raw = p.read_bytes()
    with pytest.raises(bambu_3mf.ObjectMapError):
        bambu_3mf.repair_plate_json(p)
    assert p.read_bytes() == raw
    assert not list(tmp_path.glob("*.plate-tmp"))


def test_two_objects_with_one_id_are_refused_even_with_a_full_plate_map(tmp_path):
    """Review nit: a skip of a shared id would remove both objects."""
    boxes = [{"id": i, "name": NAME, "bbox": list(map(float, c))} for i, c in CELLS.items()]
    for kw in ({"boxes": boxes}, {}):
        p = project(tmp_path, listed=(85, 9, 10, 10), name=f"dup{len(kw)}.gcode.3mf", **kw)
        with pytest.raises(bambu_3mf.ObjectMapError) as e:
            bambu_3mf.object_map(p)
        assert "same number" in e.value.reason and "10" in e.value.reason
