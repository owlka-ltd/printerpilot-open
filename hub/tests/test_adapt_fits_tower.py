"""A prime tower can be MOVED, and a one-colour print has none.

`/v1/adapt/fits` said a 240 x 240 mm two-colour shield "fits 0" on a 330 x 320 mm bed: the tower was kept clear where the
file, saved for a 256 mm printer, had put it, in the middle of the room the part needed."""
import json
import re
import zipfile
from pathlib import Path

import pytest

from adapt_helpers import a1_settings, make_3mf
from printerpilot_hub.adapt import copies as C
from printerpilot_hub.adapt import fits as F
from printerpilot_hub.adapt import packing as P
from printerpilot_hub.adapt import tower as T
from printerpilot_hub.adapt import sizes as S

H3C = C.bed_from_size(330, 320, "the H3C")
A1 = C.bed_from_size(256, 256, "the A1")


def cfg(**over) -> dict:
    """The shield's own settings: two filaments, and the tower where its 256 mm printer had it."""
    base = dict(filament_type=["PLA"] * 2, filament_colour=["#808000", "#FF0000"], enable_prime_tower="1",
                prime_tower_width="35", prime_tower_brim_width="3", wipe_tower_x=["220.697"], wipe_tower_y=["207.478"],
                brim_type="no_brim")
    base.update(over)
    return a1_settings(**base)


def shield(path: Path, *, side=240.0, two_colours=True, settings=None) -> Path:
    return make_3mf(path, settings if settings is not None else cfg(), size=(side, side, 5.0), extruder=1,
                    paint="8" if two_colours else False)          # painted in filament 2, printed in filament 1


def one(src: Path, bed) -> dict:
    return F.answer(src, [F.Target("p", bed.name, bed)])["printers"][0]


def tower_in(row) -> list:
    return [k["polygon"] for k in row["bed"]["kept_clear"] if k["what"] == "the prime tower"]


def written(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read("Metadata/project_settings.config"))


def assert_clear_of_tower(info: dict, settings: dict) -> None:
    """The plate as WRITTEN: the tower the file now names is on the bed and no copy touches it."""
    x, y = float(settings["wipe_tower_x"][0]), float(settings["wipe_tower_y"][0])
    tower = P.rect_poly(P.tower_rect(settings, filaments=2, height=5.0))
    bw, bd = info["bed_mm"]
    assert all(0 <= px <= bw and 0 <= py <= bd for px, py in tower), ("the tower is off the bed", x, y)
    for place in info["layout"]:
        assert not P.overlap([tuple(q) for q in place["polygon"]], tower), "a copy stands on the prime tower"


def test_a_tower_in_the_way_is_moved_not_a_reason_to_refuse(tmp_path):
    src = shield(tmp_path / "s.3mf")
    before = src.read_bytes()
    row = one(src, H3C)
    assert row["fits"] == 1 and row["reason"] is None, row
    assert row["kept_clear"] == ["the prime tower"] and len(tower_in(row)) == 1
    info = C.make_copies(src, tmp_path / "out.3mf", H3C, None)
    assert info["placed"] == 1 and [(q["x"], q["y"]) for q in info["layout"]] == [(q["x"], q["y"]) for q in row["layout"]]
    out = written(tmp_path / "out.3mf")
    assert out["wipe_tower_x"] != ["220.697"], "the written plate still has the tower through the middle of the part"
    assert_clear_of_tower(info, out)
    assert out["printable_area"] == ["0x0", "330x0", "330x320", "0x320"], "and the plate is the H3C's, where it was laid out"
    ours = lambda k: k.startswith("wipe_tower_") or k == "printable_area"                                      # noqa: E731
    assert {k: v for k, v in out.items() if not ours(k)} == {k: v for k, v in cfg().items() if not ours(k)}, "nothing else changes"
    assert src.read_bytes() == before
    assert S.counts(src, F.Target("p", "H3C", H3C), [1.0])["rows"][0]["fits"] == 1, "the size table agrees"


def test_no_room_for_part_and_tower_is_still_no_and_says_it_is_the_tower(tmp_path):
    src = shield(tmp_path / "s.3mf")
    row = one(src, A1)
    assert row["fits"] == 0 and row["layout"] == []
    assert "240 x 240 mm" in row["reason"] and "256 x 256 mm" in row["reason"]
    assert "by itself" in row["reason"] and "32 x 32 mm prime tower" in row["reason"], row["reason"]
    with pytest.raises(C.CopiesError) as e:
        C.make_copies(src, tmp_path / "x.3mf", A1, None)
    assert "prime tower" in e.value.reason and not (tmp_path / "x.3mf").exists()


def test_a_part_bigger_than_the_bed_does_not_blame_the_tower(tmp_path):
    row = one(shield(tmp_path / "s.3mf", side=340.0), H3C)
    assert row["fits"] == 0 and "340 x 340 mm" in row["reason"] and "330 x 320 mm" in row["reason"]
    assert "tower" not in row["reason"], row["reason"]


def test_a_part_blocked_by_the_printers_own_keep_out_names_it(tmp_path):
    bed = C.UsableBed(H3C.poly, [C.KeepOut(P.rect_poly((0, 0, 330, 120)), "the front strip")], "the H3C")
    row = one(shield(tmp_path / "s.3mf"), bed)
    assert row["fits"] == 0 and "once the front strip is kept clear" in row["reason"], row["reason"]


def test_two_filaments_listed_but_one_used_builds_no_tower(tmp_path):
    src = shield(tmp_path / "s.3mf", two_colours=False)
    row = one(src, A1)
    assert row["fits"] == 1 and row["kept_clear"] == [], row
    C.make_copies(src, tmp_path / "out.3mf", A1, None)
    assert written(tmp_path / "out.3mf") == cfg(), "no tower, so nothing about it is rewritten"


@pytest.mark.parametrize("key", [
    "support_filament", "support_interface_filament", "wall_filament", "sparse_infill_filament", "solid_infill_filament",
    "outer_wall_filament_id", "inner_wall_filament_id", "sparse_infill_filament_id", "internal_solid_filament_id",
    "top_surface_filament_id", "bottom_surface_filament_id", "a_name_added_later_filament_id"])
def test_a_second_filament_for_a_feature_still_builds_one(tmp_path, key):
    src = shield(tmp_path / "s.3mf", two_colours=False, settings=cfg(**{key: "2"}))
    assert one(src, A1)["fits"] == 0


def test_a_colour_change_at_a_height_still_builds_one(tmp_path):
    src = shield(tmp_path / "s.3mf", two_colours=False)
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("Metadata/custom_gcode_per_layer.xml",
                   '<custom_gcodes_per_layer><plate><layer top_z="2" type="2" extruder="2"/></plate></custom_gcodes_per_layer>')
    assert one(src, A1)["fits"] == 0


def test_the_files_own_spot_is_kept_when_it_works(tmp_path):
    src = shield(tmp_path / "s.3mf", side=100.0, settings=cfg(wipe_tower_x=["10"], wipe_tower_y=["10"]))
    assert tower_in(one(src, H3C)) == [[[7.0, 7.0], [39.16, 7.0], [39.16, 39.16], [7.0, 39.16]]]
    C.make_copies(src, tmp_path / "out.3mf", H3C, 1)
    assert written(tmp_path / "out.3mf")["wipe_tower_x"] == ["10"]


def test_a_file_that_names_no_tower_spot_is_told_where_it_went(tmp_path):
    settings = cfg()
    del settings["wipe_tower_x"], settings["wipe_tower_y"]
    src = shield(tmp_path / "s.3mf", settings=settings)
    info = C.make_copies(src, tmp_path / "out.3mf", H3C, None)
    assert_clear_of_tower(info, written(tmp_path / "out.3mf"))


def keyed_shield(path: Path, where: str, key: str, value: str, settings: dict | None = None) -> Path:
    """A one-colour shield with ``key`` set on its object, a part of it, or a height range."""
    shield(path, two_colours=False, settings=settings)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    text = files[C.MODEL_SETTINGS].decode()
    meta = f'<metadata key="{key}" value="{value}"/>'
    if where == "object":
        text, n = re.subn(r"(<object\b[^>]*>)", r"\1" + meta, text, count=1)
        assert n == 1
    elif where == "part":
        assert "</object>" in text
        text = text.replace("</object>", f'<part id="9">{meta}</part></object>', 1)
    else:
        files["Metadata/layer_config_ranges.xml"] = (
            f'<objects><object id="1"><range min_z="0" max_z="2"><option opt_key="{key}">{value}</option>'
            "</range></object></objects>").encode()
    files[C.MODEL_SETTINGS] = text.encode()
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


@pytest.mark.parametrize("where", ["object", "part", "height"])
@pytest.mark.parametrize("key", ["outer_wall_filament_id", "top_surface_filament_id", "wall_filament"])
def test_a_second_filament_on_an_object_part_or_height_builds_one(tmp_path, where, key):
    assert one(keyed_shield(tmp_path / "s.3mf", where, key, "2"), A1)["fits"] == 0


def test_the_towers_own_filament_and_zero_are_not_a_second_colour(tmp_path):
    src = shield(tmp_path / "s.3mf", two_colours=False,
                 settings=cfg(wipe_tower_filament="2", outer_wall_filament_id="0", support_filament="1"))
    assert one(src, A1)["fits"] == 1


@pytest.mark.parametrize("value", ["", "second", "-1"])
def test_a_filament_setting_that_cannot_be_read_keeps_the_tower_clear(tmp_path, value):
    src = shield(tmp_path / "s.3mf", two_colours=False, settings=cfg(wall_filament=value))
    assert one(src, A1)["fits"] == 0


@pytest.mark.parametrize("member", [C.MODEL_SETTINGS, "Metadata/layer_config_ranges.xml"])
def test_a_broken_member_keeps_the_tower_clear(tmp_path, member):
    path = shield(tmp_path / "s.3mf", two_colours=False)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files[member] = b"<objects><object"
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    assert T.used_filaments(path) is None


def test_the_slices_own_settings_can_add_the_second_filament(tmp_path):
    src = C._read_source(shield(tmp_path / "s.3mf", two_colours=False))
    assert C.tower_for(src, cfg()) is None
    assert C.tower_for(src, cfg(outer_wall_filament_id="2")) is not None


def test_asking_for_one_copy_reports_the_same_maximum_as_how_many_fit(tmp_path):
    # The file's own tower spot costs copies; a corner does not. Asking for few must not stop at the first spot.
    src = shield(tmp_path / "s.3mf", side=100.0, settings=cfg(wipe_tower_x=["150"], wipe_tower_y=["150"]))
    most = one(src, H3C)["fits"]
    read = C._read_source(src)
    own = P.with_tower(H3C, C.tower_for(read, cfg(wipe_tower_x=["150"], wipe_tower_y=["150"])))
    assert 0 < len(P.pack(C.footprint_of(read, 1.0)[0], own, gap=8.0, margin=3.0)) < most
    assert C.plan_copies(src, H3C, 1).max_fit == most
    with pytest.raises(C.CopiesError) as e:
        C.plan_copies(src, H3C, most + 1)
    assert e.value.extra["max_fit"] == most


def plate(model: str, w=330, d=320):
    return P.usable_bed({"printer_model": model, "printable_area": ["0x0", f"{w}x0", f"{w}x{d}", f"0x{d}"]})


@pytest.mark.parametrize("model,edge", [("Snapmaker U1", 1.0), ("Bambu Lab H2D", 12.0)])
def test_a_tower_is_kept_inside_the_slicers_edge_margin(model, edge):
    bed = plate(model, 300, 300)
    assert P.tower_edge(bed, cfg()) == edge
    near = (edge - 0.5, 100, edge - 0.5 + 40, 120)            # not square, and too near the left edge
    spots = P.tower_spots(bed, near, 3.0, edge)
    assert spots and near not in spots
    for x0, y0, x1, y1 in spots:
        assert (x1 - x0, y1 - y0) == pytest.approx((40, 20))
        assert min(x0, y0, 300 - x1, 300 - y1) >= max(3.0, edge) - 1e-6
    clear = (edge, 100, edge + 40, 120)
    assert P.tower_spots(bed, clear, 3.0, edge)[0] == clear


def test_a_tower_too_near_the_edge_is_moved_and_the_new_spot_written(tmp_path):
    src = shield(tmp_path / "s.3mf", side=100.0, settings=cfg(wipe_tower_x=["5"], wipe_tower_y=["5"]))
    C.make_copies(src, tmp_path / "out.3mf", plate("Bambu Lab H2D"), 1)
    got = written(tmp_path / "out.3mf")
    assert float(got["wipe_tower_x"][0]) >= 15 and float(got["wipe_tower_y"][0]) >= 15
    C.make_copies(src, tmp_path / "other.3mf", plate("Snapmaker U1"), 1)
    assert written(tmp_path / "other.3mf")["wipe_tower_x"] == ["5"]


def test_an_object_on_extruder_0_prints_on_filament_1(tmp_path):
    path = keyed_shield(tmp_path / "s.3mf", "part", "extruder", "2", settings={"filament_colour": ["#F00", "#0F0"]})
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    text = files[C.MODEL_SETTINGS].decode()
    assert 'key="extruder" value="1"' in text
    files[C.MODEL_SETTINGS] = text.replace('key="extruder" value="1"', 'key="extruder" value="0"').encode()
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    assert T.used_filaments(path) == {1, 2}
