"""Merging colours on a PAINTED model (Busy Gecko 3.0 on a 4-head U1).

A painted colour is stored per triangle in `paint_color`, as the slicer's triangle-selector tree in hex, read as nibbles
from the END of the string. State n is extruder n. Until the hub could rewrite those strings, a painted file could not
be merged, so one colour was the only offer. These pin the codec and that `write_adapted` applies it to every model
file, and only when the colour map actually moves something.

PROVEN ON THE REAL FILE (by hand, not in this suite because the file is 260 MB): all 55,826 paint strings in Busy Gecko
3.0 read to exactly their last nibble, and rewriting them with an empty map reproduced every one.
"""
import json
import zipfile

import pytest

from printerpilot_hub.adapt import rewrite as rw

TRI = '<triangle v1="0" v2="1" v3="2" paint_color="{}"/>'


def test_a_leaf_is_its_extruder_number():
    # "4" = extruder 1, "8" = 2, "0C" = 3, "1C" = 4, "2C" = 5 (a state of 3 or more takes a second nibble)
    assert [rw.remap_paint_string(s, {}) for s in ("4", "8", "0C", "1C", "2C")] == ["4", "8", "0C", "1C", "2C"]
    assert rw.remap_paint_string("1C", {4: 1}) == "4"
    assert rw.remap_paint_string("0C", {3: 2}) == "8"
    assert rw.remap_paint_string("4", {1: 5}) == "2C"


def test_a_split_triangle_remaps_every_leaf_and_keeps_its_shape():
    # one split into two children: extruder 1 and extruder 4. The split nibble itself must not change.
    assert rw.remap_paint_string("1C41", {}) == "1C41"
    assert rw.remap_paint_string("1C41", {4: 1, 1: 2}) == "481"
    # a map is applied ONCE per leaf, never chained: 1 -> 2 and 2 -> 1 swap, they do not both become 1
    assert rw.remap_paint_string("841", {1: 2, 2: 1}) == "481"


@pytest.mark.parametrize("bad", ["", "1", "1C4", "0CC", "ZZ"])
def test_a_string_it_does_not_understand_is_an_error_never_a_guess(bad):
    with pytest.raises(ValueError):
        rw.remap_paint_string(bad, {4: 1})


def _threemf(path, paint):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", "<model><resources/></model>")
        z.writestr("3D/Objects/o.model", "<mesh><triangles>" + "".join(TRI.format(p) for p in paint) + "</triangles></mesh>")
        z.writestr(rw.MODEL_SETTINGS, '<config><object id="1"><metadata key="extruder" value="4"/></object></config>')
        z.writestr(rw.PROJECT_SETTINGS, json.dumps({"a": 1}))


def test_write_adapted_remaps_paint_in_every_model_file_when_the_map_moves_something(tmp_path):
    """MUTATION: drop the paint branch in `write_adapted` and the painted colour stays on extruder 4 (a head the printer
    does not have), which is what merging was refusing to risk."""
    src, dst = tmp_path / "a.3mf", tmp_path / "b.3mf"
    _threemf(src, ["1C", "4", "0C"])
    diag = rw.write_adapted(src, dst, {"a": 1}, remap={4: 1, 3: 2, 1: 1}, sidecar={})
    body = zipfile.ZipFile(dst).read("3D/Objects/o.model").decode()
    assert 'paint_color="4"' in body and 'paint_color="8"' in body and 'paint_color="1C"' not in body
    assert body.count('paint_color="4"') == 2          # the original extruder 1 triangle stayed, extruder 4 joined it
    assert diag["painted_regions_remapped"] == 2
    assert 'value="1"' in zipfile.ZipFile(dst).read(rw.MODEL_SETTINGS).decode()      # the whole-part metadata moved too


def test_an_identity_map_leaves_the_model_files_byte_for_byte(tmp_path):
    src, dst = tmp_path / "a.3mf", tmp_path / "b.3mf"
    _threemf(src, ["1C", "4"])
    diag = rw.write_adapted(src, dst, {"a": 1}, remap={1: 1, 2: 2}, sidecar={})
    assert zipfile.ZipFile(dst).read("3D/Objects/o.model") == zipfile.ZipFile(src).read("3D/Objects/o.model")
    assert diag["painted_regions_remapped"] == 0
