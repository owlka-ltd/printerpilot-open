"""A MULTI-PLATE 3MF IS UNDERSTOOD AS PLATES (a MakerWorld "Christmas Nutcracker 40cm" of 10 plates).

His phone showed the file's picture as plate 1 (eight grey dowel pegs), "Size of one 1413 x 1035 x 157 mm" (every plate's
parts measured as one model) and the 3D view strewn across one bed with "does not fit a 502 x 505 bed". A plate is the unit a
slicer prints: its size is the one that means anything, and the picture of the WHOLE project is the model's picture.

Each test names the MUTATION that must turn it red."""
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub import thumbnails as th
from printerpilot_hub.preview3mf import PreviewError, build_preview, build_preview_chunk, build_preview_for, read_plates

from test_preview3mf import make_3mf, mesh_xml
from test_server import hub  # noqa: F401

PNG = b"\x89PNG\r\n\x1a\n"


def settings(plates: list[tuple[int, str, list[str]]]) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?><config>']
    for n, name, objs in plates:
        out.append(f'<plate><metadata key="plater_id" value="{n}"/><metadata key="plater_name" value="{name}"/>')
        for o in objs:
            out.append(f'<model_instance><metadata key="object_id" value="{o}"/>'
                       '<metadata key="instance_id" value="0"/></model_instance>')
        out.append("</plate>")
    out.append("</config>")
    return "".join(out)


def two_plate_file(path: Path, *, plates=None, pictures: dict[str, bytes] | None = None) -> Path:
    """Plate 1: two 10 mm cubes side by side (x 0..30). Plate 2: one 40 mm cube, 300 mm along x (where Bambu puts plate 2)."""
    res = mesh_xml(1, scale=10) + mesh_xml(2, scale=10) + mesh_xml(3, scale=40)
    build = ('<item objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
             '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 20 0 0"/>'
             '<item objectid="3" transform="1 0 0 0 1 0 0 0 1 300 0 0"/>')
    extra = {"Metadata/model_settings.config": settings(plates or [(1, "", ["1", "2"]), (2, "Head", ["3"])])}
    make_3mf(path, res, build, extra=extra)
    if pictures:
        with zipfile.ZipFile(path, "a") as z:
            for name, data in pictures.items():
                z.writestr(name, data)
    return path


# ---- the plates, and each one's size ---------------------------------------------------------------------------
def test_a_multi_plate_file_lists_its_plates_each_with_its_own_size(tmp_path):
    """MUTATION: measure every plate over the whole file (``self.visits`` in ``plate_list``) -> both say 340 mm wide."""
    r = build_preview(two_plate_file(tmp_path / "two.3mf"))
    assert r["plate"] is None
    assert r["plates"] == [{"plate": 1, "name": None, "objects": 2, "size_mm": [30.0, 10.0, 10.0]},
                           {"plate": 2, "name": "Head", "objects": 1, "size_mm": [40.0, 40.0, 40.0]}]
    # The whole file is still the whole file (an older phone that ignores `plates` sees what it always saw).
    assert r["bounds"]["min"][0] == 0 and r["bounds"]["max"][0] == 340


def test_one_plate_draws_only_that_plates_parts(tmp_path):
    """MUTATION: ignore ``plate`` in ``_preview_of_scene`` -> 36 triangles and a 340 mm extent."""
    p = two_plate_file(tmp_path / "two.3mf")
    r = build_preview_for(p, None, 2)
    assert r["plate"] == 2 and r["triangle_count"] == 12
    assert r["bounds"] == {"min": [300.0, 0.0, 0.0], "max": [340.0, 40.0, 40.0]}
    r1 = build_preview_for(p, None, 1)
    assert r1["triangle_count"] == 24 and r1["bounds"]["max"][0] == 30.0
    # The plate is part of the cache key: asking for plate 1 after plate 2 must not be served plate 2.
    assert build_preview_for(p, None, 2)["triangle_count"] == 12


def test_the_relay_chunks_carry_the_plate_too(tmp_path):
    """MUTATION: drop ``plate`` from ``_blob_for``'s key or build -> the whole file's blob, the same fingerprint."""
    p = two_plate_file(tmp_path / "two.3mf")
    whole = build_preview_chunk(p, None, 0)
    one = build_preview_chunk(p, None, 0, 2)
    assert whole["fingerprint"] != one["fingerprint"]


def test_a_one_colour_plate_of_a_coloured_file_keeps_its_colour(tmp_path):
    """Plate 5 of the nutcracker is all gold. MUTATION: drop ``coloured_file`` -> the plate comes back plain (colour null)."""
    res = (mesh_xml(1, scale=10, attrs='pid="9" pindex="0"') + mesh_xml(2, scale=10, attrs='pid="9" pindex="1"')
           + mesh_xml(3, scale=40, attrs='pid="9" pindex="1"'))
    res = '<basematerials id="9"><base name="r" displaycolor="#FF0000"/><base name="g" displaycolor="#C8A000"/></basematerials>' + res
    build = ('<item objectid="1" transform="1 0 0 0 1 0 0 0 1 0 0 0"/><item objectid="2" transform="1 0 0 0 1 0 0 0 1 20 0 0"/>'
             '<item objectid="3" transform="1 0 0 0 1 0 0 0 1 300 0 0"/>')
    p = make_3mf(tmp_path / "c.3mf", res, build,
                 extra={"Metadata/model_settings.config": settings([(1, "", ["1", "2"]), (2, "", ["3"])])})
    r = build_preview_for(p, None, 2)
    assert r["coloured"] is True and [x["colour"] for x in r["parts"]] == ["#C8A000"]


def test_a_plate_the_file_does_not_have_is_refused_in_words(tmp_path):
    with pytest.raises(PreviewError, match="no plate 7"):
        build_preview_for(two_plate_file(tmp_path / "two.3mf"), None, 7)
    with pytest.raises(PreviewError, match="plate number"):
        build_preview_for(two_plate_file(tmp_path / "t2.3mf"), None, 0)


def test_a_one_plate_file_says_nothing_about_plates(tmp_path):
    """One plate is just "the model", as it always was. MUTATION: drop the ``len(out) >= 2`` -> a one-entry list."""
    p = two_plate_file(tmp_path / "one.3mf", plates=[(1, "", ["1", "2", "3"])])
    r = build_preview(p)
    assert "plates" not in r and "plate" not in r


def test_plates_are_read_from_the_slicers_own_config(tmp_path):
    p = two_plate_file(tmp_path / "two.3mf", plates=[(2, "B", ["3"]), (1, "A", ["1", "2"])])
    with zipfile.ZipFile(p) as z:
        assert read_plates(z) == [(1, "A", frozenset({"1", "2"})), (2, "B", frozenset({"3"}))]
    plain = make_3mf(tmp_path / "plain.3mf", mesh_xml(1), '<item objectid="1"/>')
    with zipfile.ZipFile(plain) as z:
        assert read_plates(z) == []


async def test_the_route_takes_a_plate(hub, tmp_path):  # noqa: F811
    p = two_plate_file(tmp_path / "two.3mf")
    r = await hub.post("/v1/preview/model", json={"path": str(p), "plate": 2}, headers=hub.h)
    body = await r.json()
    assert r.status == 200 and body["plate"] == 2 and body["triangle_count"] == 12 and len(body["plates"]) == 2
    r = await hub.post("/v1/preview/model", json={"path": str(p), "plate": "two"}, headers=hub.h)
    assert r.status == 422


# ---- the picture -------------------------------------------------------------------------------------------------
def test_a_multi_plate_projects_picture_is_the_whole_project_not_plate_1(tmp_path):
    """Plate 1 of the nutcracker is eight dowel pegs. MUTATION: drop the ``plate_count(...) >= 2`` branch -> plate 1."""
    p = two_plate_file(tmp_path / "two.3mf", pictures={
        "Metadata/plate_1.png": PNG + b"pegs", "Metadata/plate_2.png": PNG + b"head",
        "Auxiliaries/.thumbnails/thumbnail_3mf.png": PNG + b"whole-large",
        "Auxiliaries/.thumbnails/thumbnail_small.png": PNG + b"whole-small"})
    assert th.extract(p, th.PREFER_LARGE) == PNG + b"whole-large"
    assert th.extract(p, th.PREFER_SMALL) == PNG + b"whole-small"


def test_a_one_plate_file_keeps_its_plate_picture(tmp_path):
    """A one-plate file's plate 1 IS the model; the cover stays second. MUTATION: put the project first always."""
    p = two_plate_file(tmp_path / "one.3mf", plates=[(1, "", ["1", "2", "3"])], pictures={
        "Metadata/plate_1.png": PNG + b"the-model", "Auxiliaries/.thumbnails/thumbnail_3mf.png": PNG + b"cover"})
    assert th.extract(p, th.PREFER_LARGE) == PNG + b"the-model"


def test_one_plates_own_picture_can_be_asked_for(tmp_path):
    p = two_plate_file(tmp_path / "two.3mf", pictures={
        "Metadata/plate_1.png": PNG + b"pegs", "Metadata/plate_2.png": PNG + b"head",
        "Auxiliaries/.thumbnails/thumbnail_3mf.png": PNG + b"whole"})
    assert th.extract(p, th.PREFER_LARGE, 2) == PNG + b"head"
    assert th.extract(p, th.PREFER_LARGE, 9) is None          # no such plate: no picture, never another plate's
