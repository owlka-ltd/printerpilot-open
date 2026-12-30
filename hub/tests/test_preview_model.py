"""`POST /v1/preview/model`: a model already on the hub, by path. STL read here, 3MF through the existing reader."""
import base64
import struct
from pathlib import Path

import pytest

from printerpilot_hub.preview3mf import PreviewError, build_preview_for, read_stl_triangles

from test_server import hub  # noqa: F401

CUBE = [((0, 0, 0), (20, 0, 0), (20, 10, 0)), ((0, 0, 0), (20, 10, 0), (0, 10, 0)),
        ((0, 0, 5), (20, 0, 5), (20, 10, 5))]
MAKERWORLD = Path(__file__).parent / "fixtures" / "makerworld_h2c_reduced.3mf"


def binary_stl(path, tris):
    b = bytearray(b"x" * 80 + struct.pack("<I", len(tris)))
    for t in tris:
        b += struct.pack("<12fH", 0, 0, 1, *[c for v in t for c in v], 0)
    path.write_bytes(bytes(b))
    return path


def ascii_stl(path, tris):
    out = ["solid t"]
    for t in tris:
        out += ["facet normal 0 0 1", "outer loop"] + [f"vertex {v[0]} {v[1]} {v[2]}" for v in t] + ["endloop", "endfacet"]
    path.write_text("\n".join(out + ["endsolid t"]))
    return path


@pytest.mark.parametrize("writer", [binary_stl, ascii_stl])
def test_stl_comes_back_as_one_plain_part_with_its_real_extent(tmp_path, writer):
    r = build_preview_for(writer(tmp_path / "a.stl", CUBE))
    assert r["coloured"] is False and r["triangle_count"] == 3 and len(r["parts"]) == 1
    assert r["parts"][0]["colour"] is None
    assert r["bounds"] == {"min": [0.0, 0.0, 0.0], "max": [20.0, 10.0, 5.0]}
    assert len(base64.b64decode(r["parts"][0]["indices"])) == 3 * 12


def test_a_text_file_that_is_not_an_stl_is_refused_in_words(tmp_path):
    p = tmp_path / "x.stl"
    p.write_text("hello")
    with pytest.raises(PreviewError, match="not an STL"):
        read_stl_triangles(p)


def test_a_truncated_binary_stl_is_refused_not_misread(tmp_path):
    p = binary_stl(tmp_path / "t.stl", CUBE)
    p.write_bytes(p.read_bytes()[:-10])
    with pytest.raises(PreviewError):
        read_stl_triangles(p)


def test_gcode_says_there_is_no_model_in_it(tmp_path):
    p = tmp_path / "a.gcode"
    p.write_text("G1 X1")
    with pytest.raises(PreviewError, match="no model"):
        build_preview_for(p)


def test_3mf_by_path_keeps_its_colours():
    r = build_preview_for(MAKERWORLD)
    assert r["coloured"] is True and len(r["colours"]) >= 2


async def test_route_by_path(hub, tmp_path):  # noqa: F811
    p = binary_stl(tmp_path / "a.stl", CUBE)
    r = await hub.post("/v1/preview/model", json={"path": str(p)}, headers=hub.h)
    assert r.status == 200 and (await r.json())["triangle_count"] == 3
    r = await hub.post("/v1/preview/model", json={"path": str(tmp_path / "missing.stl")}, headers=hub.h)
    assert r.status == 422
    r = await hub.post("/v1/preview/model", json={"path": str(tmp_path / "a.stl")})
    assert r.status == 401
    g = tmp_path / "a.gcode"
    g.write_text("G1")
    r = await hub.post("/v1/preview/model", json={"path": str(g)}, headers=hub.h)
    assert r.status == 422 and "no model" in (await r.json())["reason"]


async def test_a_prepared_file_shows_the_model_it_was_made_from_and_says_when_that_is_gone(hub, tmp_path):  # noqa: F811
    from types import SimpleNamespace
    model = binary_stl(tmp_path / "adapted.stl", CUBE)
    hub.ctx.adapt = SimpleNamespace(jobs={
        "j1": SimpleNamespace(result=SimpleNamespace(adapted_path=str(model))),
        "j2": SimpleNamespace(result=SimpleNamespace(adapted_path=str(tmp_path / "deleted.3mf"))),
        "j3": SimpleNamespace(result=None)})
    r = await hub.post("/v1/preview/model", json={"adapt_job": "j1"}, headers=hub.h)
    assert r.status == 200 and (await r.json())["triangle_count"] == 3
    for gone in ("j2", "j3", "nope"):
        r = await hub.post("/v1/preview/model", json={"adapt_job": gone}, headers=hub.h)
        assert r.status == 404 and "no longer keeps" in (await r.json())["reason"], gone


# ---- decimation: a phone cannot be handed a million triangles -----------------------------------------------------
def _grid(n, colour_split=True):
    """An n x n x 1 slab of unit cells, two triangles per square on top and bottom, left half '#111111', right half
    '#EEEEEE'. 4 * n * n triangles (two faces, two triangles each), a known shape whose true extent is (n, n, 1)."""
    out = []
    for i in range(n):
        for j in range(n):
            col = ("#111111" if i < n // 2 else "#EEEEEE") if colour_split else None
            for z in (0.0, 1.0):
                a, b, c, d = (i, j, z), (i + 1, j, z), (i + 1, j + 1, z), (i, j + 1, z)
                out += [(a, b, c, col), (a, c, d, col)]
    return out


def test_a_model_over_the_target_is_simplified_and_keeps_both_colours():
    from printerpilot_hub import preview3mf as p
    tris = _grid(150)                       # 90,000 triangles
    assert p._preview_from(list(tris))["triangle_count"] == 90000       # under the real target: untouched
    lo, hi = p._bounds(tris)
    out = p._decimate(tris, lo, hi, target=6000)
    assert 3000 <= len(out) <= 9000, len(out)           # near the target, not near the original
    assert {t[3] for t in out} == {"#111111", "#EEEEEE"}


def test_the_reply_keeps_the_true_size_of_a_simplified_model_and_reports_the_original_count(monkeypatch):
    from printerpilot_hub import preview3mf as p
    monkeypatch.setattr(p, "PREVIEW_TARGET_TRIANGLES", 6000)
    r = p._preview_from(_grid(150))
    assert r["decimated_from"] == 90000 and r["triangle_count"] < 90000
    assert r["bounds"] == {"min": [0.0, 0.0, 0.0], "max": [150.0, 150.0, 1.0]}   # the WHOLE model, not what survived
    assert r["coloured"] is True and r["colours"] == ["#111111", "#EEEEEE"]
    for part in r["parts"]:
        assert len(base64.b64decode(part["indices"])) == part["triangle_count"] * 12
