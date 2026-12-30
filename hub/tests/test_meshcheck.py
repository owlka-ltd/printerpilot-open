"""Will a downloaded (Meshy) mesh print? `meshcheck.py`: measures the triangles, speaks in the CAD engine's shape.

THE RULES THESE TESTS PIN (each docstring names the MUTATION that must turn it red):
  * a clean part on a known bed passes, and the summary STILL says wall thickness was not measured;
  * a hole, a torn surface, a missing flat base, a loose piece, a tiny scale and a too-big part are each said in words;
  * a mesh wound inside-out reads the same as one wound outside-in;
  * a file that cannot be read, or is too big to check, is an error with a sentence, never a pass.
"""
import math
import struct
import zipfile

import pytest

from printerpilot_hub import meshcheck
from printerpilot_hub.cad.checks import Bed

BED = Bed(220.0, 220.0, 250.0, "Test printer")


def cube(x0=0.0, y0=0.0, z0=0.0, s=20.0, flip=False):
    v = [(x0 + (i & 1) * s, y0 + ((i >> 1) & 1) * s, z0 + ((i >> 2) & 1) * s) for i in range(8)]
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    tris = []
    for a, b, c, d in quads:
        tris += [(v[a], v[b], v[c]), (v[a], v[c], v[d])]
    # the faces above wind outward for -z, +z, -y, +y, -x, +x as listed; orient each by its own outward direction
    cx, cy, cz = x0 + s / 2, y0 + s / 2, z0 + s / 2
    out = []
    for p, q, r in tris:
        n = [(q[1] - p[1]) * (r[2] - p[2]) - (q[2] - p[2]) * (r[1] - p[1]),
             (q[2] - p[2]) * (r[0] - p[0]) - (q[0] - p[0]) * (r[2] - p[2]),
             (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])]
        mid = [(p[i] + q[i] + r[i]) / 3 - (cx, cy, cz)[i] for i in range(3)]
        outward = sum(n[i] * mid[i] for i in range(3)) > 0
        out.append((p, q, r) if outward != flip else (p, r, q))
    return out


def sphere(r=20.0, rings=16, segs=24, lift=0.0):
    pts = [(0.0, 0.0, -r + lift)]
    for i in range(1, rings):
        phi = math.pi * i / rings
        for j in range(segs):
            th = 2 * math.pi * j / segs
            pts.append((r * math.sin(phi) * math.cos(th), r * math.sin(phi) * math.sin(th), -r * math.cos(phi) + lift))
    pts.append((0.0, 0.0, r + lift))
    top = len(pts) - 1
    ring = lambda i, j: 1 + (i - 1) * segs + (j % segs)       # noqa: E731
    f = []
    for j in range(segs):
        f.append((0, ring(1, j + 1), ring(1, j)))
        f.append((top, ring(rings - 1, j), ring(rings - 1, j + 1)))
    for i in range(1, rings - 1):
        for j in range(segs):
            a, b, c, d = ring(i, j), ring(i, j + 1), ring(i + 1, j + 1), ring(i + 1, j)
            f += [(a, b, c), (a, c, d)]
    return [(pts[a], pts[b], pts[c]) for a, b, c in f]


def stl_bytes(tris):
    out = bytearray(b"\0" * 80 + struct.pack("<I", len(tris)))
    for p, q, r in tris:
        out += struct.pack("<12fH", 0, 0, 0, *p, *q, *r, 0)
    return bytes(out)


def write(tmp_path, tris, name="m.stl"):
    p = tmp_path / name
    p.write_bytes(stl_bytes(tris))
    return p


def by_check(res):
    return {c["check"]: c for c in res["checks"]}


def test_a_clean_part_passes_but_wall_thickness_is_still_said_to_be_unmeasured(tmp_path):
    """MUTATION: have the walls check return PASS (or drop it): the summary would then claim more than was measured."""
    res = meshcheck.check_file(write(tmp_path, cube(50, 50, 0, 40)), BED)
    c = by_check(res)
    assert [c[k]["status"] for k in ("watertight", "one_piece", "bed", "base", "overhang")] == ["pass"] * 5
    assert c["walls"]["status"] == "unknown"
    assert res["ready"] is True
    assert "could not measure everything" in res["summary"] and "cannot measure how thick" in res["summary"]
    assert "should print well" not in res["summary"]
    assert res["measured"]["size_mm"] == [40.0, 40.0, 40.0] and res["measured"]["triangles"] == 12
    assert c["base"]["measurement"]["base_area_mm2"] == 1600.0


def test_one_missing_triangle_is_a_warned_hole_not_a_pass(tmp_path):
    """MUTATION: ignore open_edges in `evaluate`: the hole would read as a sealed surface."""
    res = meshcheck.check_file(write(tmp_path, sphere(20)[:-1]), BED)
    w = by_check(res)["watertight"]
    assert w["status"] == "warn" and w["measurement"]["open_edges"] == 3
    assert "open" in w["sentence"] and "doubled" in w["sentence"]
    assert "sealed" not in w["sentence"]


def test_a_badly_torn_surface_is_a_fail_with_the_it_will_not_print_summary(tmp_path):
    """MUTATION: remove the TORN_SHARE branch: a surface shredded to pieces would only be a warning."""
    tris = [t for i, t in enumerate(sphere(20)) if i % 2]       # half the triangles gone
    res = meshcheck.check_file(write(tmp_path, tris), BED)
    w = by_check(res)["watertight"]
    assert w["status"] == "fail" and "badly torn" in w["sentence"]
    assert res["ready"] is False and res["summary"].startswith("It will not print as it is:")


def test_a_ball_has_no_flat_base_and_the_sentence_says_what_to_do(tmp_path):
    """MUTATION: drop the base check (or its threshold to 0): a ball balanced on a point would pass."""
    res = meshcheck.check_file(write(tmp_path, sphere(20)), BED)
    c = by_check(res)
    assert c["base"]["status"] == "fail" and "flat cut or a base" in c["base"]["sentence"]
    assert c["overhang"]["status"] == "warn" and "support material" in c["overhang"]["sentence"]
    assert res["ready"] is False and res["summary"].startswith("It will not print as it is:")
    assert c["watertight"]["status"] == "pass" and c["one_piece"]["status"] == "pass"


def test_wound_inside_out_reads_the_same_as_outside_in(tmp_path):
    """MUTATION: drop the signed-volume flip in `measure`: an inside-out cube would lose its base and read as overhanging."""
    a = meshcheck.check_file(write(tmp_path, cube(s=40)), BED)
    b = meshcheck.check_file(write(tmp_path, cube(s=40, flip=True), "b.stl"), BED)
    assert by_check(b)["base"]["status"] == "pass" == by_check(a)["base"]["status"]
    assert by_check(b)["base"]["measurement"] == by_check(a)["base"]["measurement"]
    assert by_check(b)["overhang"]["status"] == "pass"
    assert by_check(b)["watertight"]["status"] == "pass"


def test_one_flipped_face_is_named(tmp_path):
    """MUTATION: delete the `facing` check: a face pointing the wrong way would go unmentioned."""
    tris = cube(s=40)
    p, q, r = tris[0]
    tris[0] = (p, r, q)
    res = meshcheck.check_file(write(tmp_path, tris), BED)
    f = by_check(res)["facing"]
    assert f["status"] == "warn" and f["measurement"]["flipped_edges"] == 3
    assert by_check(res)["watertight"]["status"] == "pass"


def test_two_loose_pieces_are_named_with_the_count(tmp_path):
    """MUTATION: make `pieces` always 1: a floating bit would be reported as one piece."""
    res = meshcheck.check_file(write(tmp_path, cube(0, 0, 0, 30) + cube(100, 0, 0, 30)), BED)
    o = by_check(res)["one_piece"]
    assert o["status"] == "warn" and o["measurement"]["pieces"] == 2 and "2 separate pieces" in o["sentence"]


def test_a_model_in_the_wrong_units_is_called_out(tmp_path):
    """MUTATION: remove the scale check: a 2 mm statue would be called fine."""
    res = meshcheck.check_file(write(tmp_path, cube(s=2.0)), BED)
    s = by_check(res)["scale"]
    assert s["status"] == "warn" and "2 x 2 x 2 mm" in s["sentence"]
    assert "scale" not in by_check(meshcheck.check_file(write(tmp_path, cube(s=40), "ok.stl"), BED))


def test_too_big_for_the_bed_is_a_fail_naming_both_sizes(tmp_path):
    """MUTATION: pass bed=None to `fits_bed`: a 300 mm part would be checked against nothing."""
    wide = [((x * 15, y * 15, z * 0.1), (x2 * 15, y2 * 15, z2 * 0.1), (x3 * 15, y3 * 15, z3 * 0.1))
            for (x, y, z), (x2, y2, z2), (x3, y3, z3) in cube(s=20)]       # 300 x 300 x 2 mm
    res = meshcheck.check_file(write(tmp_path, wide), BED)
    b = by_check(res)["bed"]
    assert b["status"] == "fail" and "300 x 300" in b["sentence"] and "220 x 220" in b["sentence"]
    assert res["ready"] is False


def test_no_known_bed_means_not_ready_never_a_guess(tmp_path):
    """MUTATION: default the bed to a size when it is None: `ready` would become true on a guess."""
    res = meshcheck.check_file(write(tmp_path, cube(s=40)), None)
    assert by_check(res)["bed"]["status"] == "unknown"
    assert res["ready"] is False and res["bed"] is None
    assert "do not know this printer's bed" in res["summary"]


def test_ascii_stl_and_3mf_read_to_the_same_answer(tmp_path):
    """MUTATION: break the ASCII or 3MF reader's vertex order: the measurements would differ from the binary file's."""
    tris = cube(s=40)
    want = meshcheck.check_file(write(tmp_path, tris), BED)["measured"]
    txt = "solid x\n" + "".join("facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {a} {b} {c}\n" for a, b, c in t)
                                + "endloop\nendfacet\n" for t in tris) + "endsolid x\n"
    (tmp_path / "a.stl").write_text(txt)
    assert meshcheck.check_file(tmp_path / "a.stl", BED)["measured"] == want
    pts = sorted({v for t in tris for v in t})
    ix = {v: i for i, v in enumerate(pts)}
    xml = ('<?xml version="1.0"?><model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
           '<object id="1" type="model"><mesh><vertices>' + "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in pts)
           + "</vertices><triangles>" + "".join(f'<triangle v1="{ix[a]}" v2="{ix[b]}" v3="{ix[c]}"/>' for a, b, c in tris)
           + "</triangles></mesh></object></resources><build><item objectid=\"1\"/></build></model>")
    with zipfile.ZipFile(tmp_path / "m.3mf", "w") as z:
        z.writestr("3D/3dmodel.model", xml)
    assert meshcheck.check_file(tmp_path / "m.3mf", BED)["measured"] == want


def test_a_staged_download_is_read_by_what_it_is_not_by_its_name(tmp_path):
    """MUTATION: ignore `suffix` in `read_mesh`: a `.part` file would be refused as an unknown kind."""
    p = tmp_path / "1.part"
    p.write_bytes(stl_bytes(cube(s=40)))
    assert meshcheck.check_file(p, BED, ".stl")["measured"]["triangles"] == 12
    with pytest.raises(meshcheck.MeshError):
        meshcheck.check_file(p, BED)


def test_unreadable_files_are_errors_with_a_sentence(tmp_path, monkeypatch):
    """MUTATION: return an empty-mesh result instead of raising: a damaged download would read as a model with no problems."""
    (tmp_path / "junk.stl").write_bytes(b"this is not a model")
    with pytest.raises(meshcheck.MeshError, match="not an STL"):
        meshcheck.check_file(tmp_path / "junk.stl", BED)
    bad = stl_bytes([((float("nan"), 0, 0), (1, 0, 0), (0, 1, 0))])
    (tmp_path / "nan.stl").write_bytes(bad)
    with pytest.raises(meshcheck.MeshError, match="not numbers"):
        meshcheck.check_file(tmp_path / "nan.stl", BED)
    (tmp_path / "z.3mf").write_bytes(b"PK nope")
    with pytest.raises(meshcheck.MeshError, match="damaged"):
        meshcheck.check_file(tmp_path / "z.3mf", BED)
    monkeypatch.setattr(meshcheck, "MAX_TRIANGLES", 5)
    with pytest.raises(meshcheck.MeshError, match="have not checked it"):
        meshcheck.check_file(write(tmp_path, cube(s=40)), BED)
    with pytest.raises(meshcheck.MeshError, match="STL and 3MF"):
        meshcheck.check_file(tmp_path / "x.obj", BED)


# ------------------------------------------------------------------------------------------------ slicer projects (Bambu, Orca)
P_NS = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"


def _object_part(tris, oid="1"):
    pts = sorted({v for t in tris for v in t})
    ix = {v: i for i, v in enumerate(pts)}
    return ('<?xml version="1.0"?><model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
            f'<object id="{oid}" type="model"><mesh><vertices>' + "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in pts)
            + "</vertices><triangles>" + "".join(f'<triangle v1="{ix[a]}" v2="{ix[b]}" v3="{ix[c]}"/>' for a, b, c in tris)
            + "</triangles></mesh></object></resources><build/></model>")


def project_3mf(tmp_path, tris, placements):
    """What a slicer saves: the main model holds NO mesh, only an assembly of instances of an object kept in a separate part
    of the zip, placed by transforms (12 numbers, row-vector form)."""
    comps = "".join(f'<component p:path="/3D/Objects/part.model" objectid="1" transform="{t}"/>' for t in placements)
    main = (f'<?xml version="1.0"?><model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            f'xmlns:p="{P_NS}"><resources><object id="2" type="model"><components>{comps}</components></object></resources>'
            '<build><item objectid="2" transform="1 0 0 0 1 0 0 0 1 5 0 0"/></build></model>')
    with zipfile.ZipFile(tmp_path / "project.3mf", "w") as z:
        z.writestr("3D/3dmodel.model", main)
        z.writestr("3D/Objects/part.model", _object_part(tris))
    return tmp_path / "project.3mf"


def test_a_slicer_project_is_read_not_called_empty(tmp_path):
    """The defect this pins: a project 3MF keeps its geometry in a separate part and the old reader looked only at the first
    file, so every Bambu/Orca download came back 'The model has no surface in it.' (8 of 8 of the customer's own,
    measured). MUTATION: read only the first .model again; this raises MeshError."""
    one = meshcheck.check_file(project_3mf(tmp_path, cube(s=20), ["1 0 0 0 1 0 0 0 1 0 0 0"]), BED)["measured"]
    assert one["triangles"] == 12 and one["size_mm"] == [20.0, 20.0, 20.0] and one["volume_cm3"] == 8.0
    two = meshcheck.check_file(project_3mf(tmp_path, cube(s=20), ["1 0 0 0 1 0 0 0 1 0 0 0", "1 0 0 0 1 0 0 0 1 50 0 0"]),
                               BED)["measured"]
    assert two["triangles"] == 24 and two["size_mm"] == [70.0, 20.0, 20.0] and two["volume_cm3"] == 16.0   # placed, not stacked


def test_a_mirrored_instance_is_turned_the_right_way_out(tmp_path):
    """A negative scale mirrors a part and turns its faces inside out; measured as is it would cancel volume. MUTATION: drop
    the determinant test."""
    both = meshcheck.check_file(project_3mf(tmp_path, cube(s=20), ["1 0 0 0 1 0 0 0 1 0 0 0", "-1 0 0 0 1 0 0 0 1 50 0 0"]),
                                BED)
    assert both["measured"]["volume_cm3"] == 16.0 and both["measured"]["size_mm"] == [50.0, 20.0, 20.0]


def test_a_plate_of_repeated_copies_is_refused_before_it_is_built(tmp_path, monkeypatch):
    """MUTATION: count after expanding instead of before; the copies would be built first (this plate is 5,000 copies of 12
    triangles against a ceiling of 1,000, and on a real plate that is millions)."""
    monkeypatch.setattr(meshcheck, "MAX_TRIANGLES", 1000)
    p = project_3mf(tmp_path, cube(s=20), [f"1 0 0 0 1 0 0 0 1 {i} 0 0" for i in range(5000)])
    with pytest.raises(meshcheck.MeshError) as e:
        meshcheck.check_file(p, BED)
    assert "60,000 triangles" in e.value.reason


def test_a_project_pointing_at_a_part_that_is_not_there_is_damaged_in_words(tmp_path):
    p = project_3mf(tmp_path, cube(s=20), ["1 0 0 0 1 0 0 0 1 0 0 0"])
    with zipfile.ZipFile(p) as z:
        main = z.read("3D/3dmodel.model")
    with zipfile.ZipFile(tmp_path / "broken.3mf", "w") as z:
        z.writestr("3D/3dmodel.model", main)
    with pytest.raises(meshcheck.MeshError) as e:
        meshcheck.check_file(tmp_path / "broken.3mf", BED)
    assert "damaged" in e.value.reason


@pytest.mark.parametrize("name, tris, pieces", [("postandpeg.3mf", 5294, 2), ("Blocky_Paddle_Small_Keychain.3mf", None, None)])
def test_the_customers_own_slicer_projects_are_no_longer_called_empty(name, tris, pieces):
    """Real files. Skips if the file is not on this machine (fails with REQUIRE_REAL_MESHES=1)."""
    import os
    from pathlib import Path
    f = Path.home() / "Documents" / "PrinterPilot" / name
    if not f.is_file():
        if os.environ.get("REQUIRE_REAL_MESHES") == "1":
            pytest.fail(f"{f} is not there", pytrace=False)
        pytest.skip(f"{f} is not on this machine")
    r = meshcheck.check_file(f, BED)
    assert r["measured"]["triangles"] > 0 and (tris is None or r["measured"]["triangles"] == tris)


def test_a_part_is_scaled_by_its_own_placement_first_and_moved_by_the_plate_after(tmp_path):
    """The ORDER of the placements: here the part is doubled in x by its own component transform, then the plate shifts the
    whole assembly by +5. Doubled-then-shifted spans 5..45; shifted-then-doubled would span 10..50. Size alone cannot tell
    these apart, so the position is read back. MUTATION: swap the arguments of _compose."""
    p = project_3mf(tmp_path, cube(s=20), ["2 0 0 0 1 0 0 0 1 0 0 0"])
    pts, tris = meshcheck.read_mesh(p)
    m = meshcheck.measure(pts, tris)
    assert m["min_mm"][0] == 5.0 and m["max_mm"][0] == 45.0


def test_a_negative_triangle_index_is_damage_not_a_silent_wrong_answer(tmp_path):
    """MUTATION: remove the min(a, b, c) < 0 check; Python's negative indexing then reads the wrong corner without a word."""
    p = project_3mf(tmp_path, cube(s=20), ["1 0 0 0 1 0 0 0 1 0 0 0"])
    with zipfile.ZipFile(p) as z:
        files = {n: z.read(n) for n in z.namelist()}
    import re
    files["3D/Objects/part.model"] = re.sub(rb'v1="\d+"', b'v1="-1"', files["3D/Objects/part.model"], count=1)
    with zipfile.ZipFile(tmp_path / "neg.3mf", "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    with pytest.raises(meshcheck.MeshError) as e:
        meshcheck.check_file(tmp_path / "neg.3mf", BED)
    assert "damaged" in e.value.reason
