"""The multicolour logo step: a picture made into one aligned part per colour, each on the head with the nearest reel.

Two halves. The first needs no kernel (``cad/logo.py``: colours, pixels, outlines, heads, the file). The second builds real
logos through the real worker and measures the parts: how many, where, how big, that no two share any volume, that specks
are dropped, and which extruder each part carries in the 3MF a slicer is given.
"""
import io
import json
import zipfile

import pytest

import cad_helpers as H
from printerpilot_hub.cad import logo as lg
from printerpilot_hub.cad import schema

SHA = "a" * 64


def png(draw, size=(120, 60), mode="RGB", bg="white"):
    from PIL import Image, ImageDraw
    im = Image.new(mode, size, bg)
    draw(ImageDraw.Draw(im))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------ which colours
def test_near_shades_are_one_colour_and_the_heaviest_shade_represents_it():
    """MUTATION: drop the merge test (every shade its own colour) -> 3 colours, not 2."""
    cl = lg.cluster([("#FF0000", 10), ("#FE0101", 3), ("#0000FF", 5)], merge=10, max_colours=4)
    assert cl.colours == ["#FF0000", "#0000FF"]
    assert cl.index_of["#FE0101"] == 0 and cl.weights == [13.0, 5.0]


def test_more_colours_than_asked_for_go_to_the_nearest_kept_one_and_it_is_said():
    cl = lg.cluster([("#FFFFFF", 50), ("#FF0000", 20), ("#0000FF", 10), ("#DD0000", 1)], merge=1, max_colours=3)
    assert cl.colours == ["#FFFFFF", "#FF0000", "#0000FF"]
    assert cl.index_of["#DD0000"] == 1                       # a dark red is printed red, not white or blue
    assert "4 colours" in cl.notes[0] and "nearest" in cl.notes[0]


def test_a_png_edge_blend_takes_its_neighbours_colour_instead_of_making_a_ring():
    """Anti-aliased edges sit BETWEEN two colours. Nearest-colour alone turns the blue/white edge into a ring of the light
    blue (it is nearest to that), which would print as a 1-pixel hairline. MUTATION: give edge pixels their nearest colour
    instead of a neighbour vote -> light-blue pixels appear around the dark-blue disc."""
    from PIL import Image, ImageDraw
    big = Image.new("RGB", (480, 240), "white")
    d = ImageDraw.Draw(big)
    d.ellipse([40, 40, 200, 200], fill=(45, 152, 255))
    d.rectangle([280, 80, 440, 160], fill=(184, 222, 255))
    im = big.resize((120, 60), Image.LANCZOS)          # LANCZOS makes real blends on every edge
    buf = io.BytesIO()
    im.save(buf, "PNG")
    lab = lg.label_png(buf.getvalue(), merge=10, max_colours=4)
    assert len(lab.clustering.colours) == 3
    light = lab.clustering.colours.index("#B8DEFF")
    stray = [(x, y) for y in range(60) for x in range(60) if lab.labels[y][x] == light]   # the disc's half of the picture
    assert stray == []


def test_transparent_pixels_are_nothing_not_white():
    data = png(lambda d: d.rectangle([10, 10, 50, 50], fill=(255, 0, 0, 255)), mode="RGBA", bg=(0, 0, 0, 0))
    lab = lg.label_png(data, 10, 4)
    assert lab.clustering.colours == ["#FF0000"]
    assert lab.labels[0][0] == -1 and lab.labels[20][20] == 0


# ------------------------------------------------------------------------------------------------ outlines
def test_tracing_keeps_holes_and_separates_patches_that_touch_only_at_a_corner():
    ring = [[1, 1, 1, 1], [1, 0, 0, 1], [1, 0, 0, 1], [1, 1, 1, 1]]
    (r,) = lg.trace(ring, 1)
    assert abs(lg._area(r.outer)) == 16 and len(r.holes) == 1 and r.pixels == 12
    diag = [[1, 0], [0, 1]]
    regions = lg.trace(diag, 1)
    assert len(regions) == 2 and all(abs(lg._area(x.outer)) == 1 for x in regions)


def test_straightening_a_staircase_keeps_it_within_the_tolerance():
    """A traced 45-degree edge is a pixel staircase; straightened, it is a line, and no corner moves more than the tolerance.
    MUTATION: SIMPLIFY_PX at 0.6 (under the 0.71 px a staircase corner stands off its line) -> nothing is straightened."""
    loop = []
    for i in range(10):
        loop += [(float(i), float(i)), (float(i + 1), float(i))]
    loop += [(10.0, 10.0), (10.0, -5.0), (0.0, -5.0)]
    s = lg.simplify(loop)
    assert len(s) <= 6
    for p in loop[:20]:                                   # every staircase corner is near the straightened diagonal
        assert abs(p[0] - p[1]) / 2 ** 0.5 <= lg.SIMPLIFY_PX


# ------------------------------------------------------------------------------------------------ which head prints which colour
U1 = [{"slot": 0, "tool": 0, "colour_hex": "#000000", "type": "PLA", "name": "Black PLA"},
      {"slot": 1, "tool": 1, "colour_hex": "#FFFFFF", "type": "PLA", "name": "White PLA"},
      {"slot": 2, "tool": 2, "colour_hex": "#1E88E5", "type": "PLA", "name": "Blue PLA"},
      {"slot": 3, "tool": 3, "colour_hex": "#F4C032", "type": "PLA", "name": "Yellow PLA"}]


def test_each_colour_goes_to_the_head_with_the_nearest_reel_one_to_one():
    """MUTATION: number the colours 1, 2, 3 instead of matching -> white would print from the black head."""
    rows = lg.plan_heads(["#FAFAF7", "#2D98FF", "#FFC000"], lg.heads_from_materials(U1), None)
    assert [r["extruder"] for r in rows] == [2, 3, 4]
    assert rows[0]["reel"]["name"] == "White PLA" and rows[0]["how"] == "nearest loaded"
    assert "prints on head 2: White PLA (#FFFFFF)" in rows[0]["words"]


def test_the_backing_gets_the_better_match_because_it_covers_the_most():
    """The PrinterPilot icon against a Snapmaker U1 reels. Unweighted, the least total distance puts the cream backing on the
    YELLOW reel (and light blue on white). MUTATION: drop the area weight -> backing on head 4."""
    rows = lg.plan_heads(["#FAFAF7", "#2D98FF", "#B8DEFF"], lg.heads_from_materials(U1), None, areas=[3599, 712, 183])
    assert rows[0]["extruder"] == 2 and rows[0]["reel"]["name"] == "White PLA"
    assert rows[1]["extruder"] == 3


def test_a_far_reel_is_called_a_different_colour_not_a_shade():
    """Pink on the nearest of black, white, blue and yellow is CIEDE2000 47 from blue, a band colour_match calls "the same
    colour but a clearly different shade". MUTATION: use that phrase here -> a pink logo is promised in blue as a shade."""
    rows = lg.plan_heads(["#FAFAF7", "#FF2D7A"], lg.heads_from_materials(U1), None, areas=[100, 50])
    assert rows[1]["far"] is True and "is a different colour" in rows[1]["words"] and "shade" not in rows[1]["words"]
    assert rows[0]["far"] is False


def test_an_empty_slot_is_never_proposed():
    mats = [dict(U1[0]), {"slot": 1, "tool": 1, "colour_hex": None, "type": None}, dict(U1[2])]
    rows = lg.plan_heads(["#FFFFFF"], lg.heads_from_materials(mats), None)
    assert rows[0]["extruder"] in (1, 3)


def test_the_customers_own_heads_win_and_are_checked():
    rows = lg.plan_heads(["#FAFAF7", "#2D98FF"], lg.heads_from_materials(U1), lg.parse_heads_text("1, 4", 2))
    assert [r["extruder"] for r in rows] == [1, 4] and rows[0]["how"] == "chosen"
    assert rows[0]["match"]["band"] != "identical"           # white on the black head is shown as far off, not hidden
    with pytest.raises(ValueError, match="needs 2 head numbers"):
        lg.parse_heads_text("1", 2)
    assert lg.parse_heads_text("auto", 3) is None


def test_with_no_printer_colours_are_numbered_and_that_is_said():
    rows = lg.plan_heads(["#FF0000", "#00FF00"], None, None)
    assert [r["extruder"] for r in rows] == [1, 2] and "not matched to a reel" in rows[0]["words"]


# ------------------------------------------------------------------------------------------------ the step itself
def test_the_logo_step_uses_only_field_kinds_the_apps_already_draw():
    kinds = {f["kind"] for f in schema.vocabulary()["steps"]["logo"]["fields"]}
    assert kinds <= {"asset", "num", "int", "choice", "text"}
    v = schema.vocabulary()["steps"]["logo"]
    assert v["first_only"] and v["only_step"]


def test_a_logo_is_the_only_step_and_its_heads_are_checked():
    with pytest.raises(schema.PartError, match="only step"):
        schema.parse(H.part({"id": "logo", "op": "logo", "asset": SHA, "width": 50}, {"id": "b", "op": "box", "size": [1, 1, 1]}))
    with pytest.raises(schema.PartError, match="head numbers"):
        schema.parse(H.part({"id": "logo", "op": "logo", "asset": SHA, "width": 50, "heads": "red"}))
    p = schema.parse(H.part({"id": "logo", "op": "logo", "asset": SHA, "width": 50}))
    assert p.ops[0]["mode"] == "inlay" and p.ops[0]["heads"] == "auto" and p.ops[0]["max_colours"] == 4


def test_the_file_holds_one_object_whose_parts_each_carry_an_extruder(tmp_path):
    """MUTATION: write the object-level extruder on every part -> both read back as head 1."""
    tri = [[0, 1, 2]]
    parts = [lg.MeshPart("Backing 1 (#FFFFFF)", 2, [[0, 0, 0], [1, 0, 0], [0, 1, 0]], tri),
             lg.MeshPart("Colour 2 (#FF0000)", 4, [[0, 0, 1], [1, 0, 1], [0, 1, 1]], tri)]
    p = tmp_path / "l.3mf"
    lg.write_parts_3mf(parts, p, colours=["#FFFFFF", "#FF0000"])
    assert lg.read_part_extruders(p) == {"Backing 1 (#FFFFFF)": 2, "Colour 2 (#FF0000)": 4}
    first = p.read_bytes()
    lg.write_parts_3mf(parts, p, colours=["#FFFFFF", "#FF0000"])
    assert p.read_bytes() == first                            # the same parts give the same bytes
    with zipfile.ZipFile(p) as z:
        proj = json.loads(z.read("Metadata/project_settings.config"))
    assert proj["filament_colour"][1] == "#FFFFFF" and proj["filament_colour"][3] == "#FF0000"


# ------------------------------------------------------------------------------------------------ real logos, real kernel
SVG3 = (b'<svg xmlns="http://www.w3.org/2000/svg" width="60" height="30" viewBox="0 0 60 30">'
        b'<rect x="0" y="0" width="60" height="30" fill="#ffffff"/>'
        b'<rect x="5" y="5" width="20" height="20" fill="#ff0000"/>'
        b'<circle cx="45" cy="15" r="10" fill="#0000ff"/>'
        b'<rect x="10" y="10" width="5" height="5" fill="#0000ff"/>'
        b'<circle cx="55" cy="3" r="0.2" fill="#ff0000"/></svg>')


def _build(tmp_path, step, data=SVG3, heads=None):
    import asyncio
    import hashlib
    k = H.kernel()
    assets = tmp_path / "assets"
    assets.mkdir(exist_ok=True)
    sha = hashlib.sha256(data).hexdigest()
    (assets / sha).write_bytes(data)
    out = {"3mf": str(tmp_path / "g.3mf"), "stl": str(tmp_path / "g.stl")}
    req = {"cmd": "build", "part": H.part({"id": "logo", "op": "logo", "asset": sha, **step}), "assets_dir": str(assets),
           "min_wall": 1.2, "out": out}
    if heads is not None:
        req["heads"] = heads
    res = asyncio.run(k.run(req))
    assert res["ok"], res
    return res, tmp_path / "g.3mf"


def _mesh_volumes(path):
    """Volume of each part in the written 3MF, from its triangles (what the slicer is given, not what the kernel says)."""
    import re
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.startswith("3D/") and n.endswith(".model")]
        text = "".join(z.read(n).decode() for n in names)
    out = {}
    for name, body in re.findall(r'<object id="\d+"[^>]*name="([^"]*)"[^>]*>\s*<mesh>(.*?)</mesh>', text, re.S):
        v = [tuple(map(float, m)) for m in re.findall(r'x="([^"]+)" y="([^"]+)" z="([^"]+)"', body)]
        vol = 0.0
        lo = [min(p[i] for p in v) for i in range(3)]
        hi = [max(p[i] for p in v) for i in range(3)]
        for a, b, c in re.findall(r'v1="(\d+)" v2="(\d+)" v3="(\d+)"', body):
            p, q, r = v[int(a)], v[int(b)], v[int(c)]
            vol += (p[0] * (q[1] * r[2] - q[2] * r[1]) - p[1] * (q[0] * r[2] - q[2] * r[0]) + p[2] * (q[0] * r[1] - q[1] * r[0])) / 6
        out[name] = (round(vol, 1), [round(x, 2) for x in lo], [round(x, 2) for x in hi])
    return out


def test_a_three_colour_svg_is_three_disjoint_aligned_parts_with_the_right_areas(tmp_path):
    """MUTATION: skip subtracting the inlays from the backing -> the backing keeps 2,811.5 + 428.5 mm3 and overlaps them
    (refused); skip the paint-order subtraction -> red keeps the blue square's 25 mm2."""
    H.require_kernel()
    res, path = _build(tmp_path, {"width": 60, "base": 1.2, "height": 0.6, "mode": "inlay"})
    info = res["metrics"]["logo"]
    assert [c["hex"] for c in info["colours"]] == ["#FFFFFF", "#FF0000", "#0000FF"]
    areas = {c["hex"]: c["area_mm2"] for c in info["colours"]}
    assert areas["#FF0000"] == pytest.approx(375.0, abs=0.5)                  # 400 less the blue square painted over it
    assert areas["#0000FF"] == pytest.approx(314.2 + 25, abs=1.0)
    vols = _mesh_volumes(path)
    assert len(vols) == 3
    red = vols["Colour 2 (#FF0000)"]
    blue = vols["Colour 3 (#0000FF)"]
    backing = vols["Backing 1 (#FFFFFF)"]
    assert red[0] == pytest.approx(375 * 0.6, abs=0.5)
    assert blue[0] == pytest.approx(339.2 * 0.6, abs=1.0)
    # disjoint: the three volumes add up to the whole slab, so nothing is counted twice
    assert backing[0] + red[0] + blue[0] == pytest.approx(60 * 30 * 1.8, abs=1.0)
    # aligned: one frame, the logo's middle at the origin, y up as the picture is seen
    assert red[1][:2] == [-25.0, -10.0] and red[2] == [-5.0, 10.0, 1.8] and red[1][2] == 1.2
    assert backing[1] == [-30.0, -15.0, 0.0] and backing[2] == [30.0, 15.0, 1.8]


def test_raised_colours_stand_on_the_backing_and_specks_are_dropped(tmp_path):
    """MUTATION: drop the printable-size filter -> a fourth patch (the 0.4 mm red dot) is printed."""
    H.require_kernel()
    res, path = _build(tmp_path, {"width": 60, "base": 1.2, "height": 0.6, "mode": "raised"})
    info = res["metrics"]["logo"]
    assert info["dropped"]["count"] == 1 and info["dropped"]["area_mm2"] < 0.2
    assert any("0.8 mm" in n for n in info["notes"])
    vols = _mesh_volumes(path)
    assert vols["Backing 1 (#FFFFFF)"][0] == pytest.approx(60 * 30 * 1.2, abs=1.0)
    assert vols["Colour 2 (#FF0000)"][1][2] == 1.2 and vols["Colour 2 (#FF0000)"][2][2] == 1.8
    assert res["metrics"]["solids"] == 1                                     # the colours stand on it: one print


def test_the_3mf_puts_each_colour_on_the_head_with_the_nearest_reel(tmp_path):
    """MUTATION: ignore the printer's reels in the build -> extruders 1, 2, 3 instead of 2, 4, 3."""
    H.require_kernel()
    heads = [{"slot": 0, "tool": 0, "colour_hex": "#000000", "type": "PLA"},
             {"slot": 1, "tool": 1, "colour_hex": "#FFFFFF", "type": "PLA"},
             {"slot": 2, "tool": 2, "colour_hex": "#1E40E5", "type": "PLA"},
             {"slot": 3, "tool": 3, "colour_hex": "#E01010", "type": "PLA"}]
    res, path = _build(tmp_path, {"width": 60}, heads=heads)
    assert lg.read_part_extruders(path) == {"Backing 1 (#FFFFFF)": 2, "Colour 2 (#FF0000)": 4, "Colour 3 (#0000FF)": 3}
    assert [c["extruder"] for c in res["metrics"]["logo"]["colours"]] == [2, 4, 3]
    res, path = _build(tmp_path, {"width": 60, "heads": "1,2,3"}, heads=heads)
    assert lg.read_part_extruders(path) == {"Backing 1 (#FFFFFF)": 1, "Colour 2 (#FF0000)": 2, "Colour 3 (#0000FF)": 3}


def test_a_png_logo_builds_one_part_per_flat_colour(tmp_path):
    H.require_kernel()
    data = png(lambda d: (d.rectangle([0, 0, 119, 59], fill=(250, 250, 247)),
                          d.ellipse([10, 10, 50, 50], fill=(45, 152, 255)),
                          d.rectangle([70, 20, 110, 40], fill=(184, 222, 255))))
    res, path = _build(tmp_path, {"width": 60, "base": 0}, data=data)
    vols = _mesh_volumes(path)
    assert len(vols) == 3 and res["metrics"]["logo"]["mode"] == "side by side"
    assert sum(v[0] for v in vols.values()) == pytest.approx(60 * 30 * 0.6, rel=0.01)   # side by side, no gaps, no overlap


# ------------------------------------------------------------------------------------------------ through the service
async def test_the_service_matches_the_named_printers_reels_and_says_when_they_have_changed(tmp_path):
    """MUTATION: stop passing the printer's reels to the build -> the backing is on head 1, not the white reel's head 2."""
    H.require_kernel()
    from printerpilot_hub.cad.service import CadService
    reels = {"now": [dict(m) for m in U1]}

    async def loaded(entry):
        return reels["now"]

    svc = CadService(tmp_path / "cad", H.kernel(), bed_lookup=lambda e: (H.A1_BED, None), loaded=loaded)
    entry = {"id": "u1", "name": "Snapmaker U1"}
    try:
        d = await svc.create_design({"part": H.part({"id": "plate", "op": "box", "size": [60, 8, 40]})}, entry)
        a = await svc.add_asset(d["design"], SVG3)
        rev = await svc.revise(d["design"], {"change": {"type": "replace", "ops": [
            {"id": "logo", "op": "logo", "asset": a["asset"], "width": 60}]}}, entry)
        assert [c["extruder"] for c in rev["logo"]["colours"]] == [2, 4, 3]       # white, red on yellow, blue on blue
        assert svc.store.revision(d["design"], rev["revision"])["record"]["heads_seen"][1]["colour_hex"] == "#FFFFFF"
        path, _ = svc.export_file(d["design"], rev["revision"], "3mf")
        assert lg.read_part_extruders(path)["Backing 1 (#FFFFFF)"] == 2
        same = await svc.logo_colours(d["design"], rev["revision"], entry)
        assert same["differs"] is False and same["now"][0]["extruder"] == 2
        reels["now"] = [dict(U1[1], tool=0, slot=0), dict(U1[0], tool=1, slot=1)] + [dict(m) for m in U1[2:]]
        moved = await svc.logo_colours(d["design"], rev["revision"], entry)
        assert moved["differs"] is True and moved["now"][0]["extruder"] == 1    # white is on head 1 now
    finally:
        await svc.close()


def test_the_file_declares_one_filament_per_head_and_fills_unused_heads_with_their_reel(tmp_path):
    """Orca refuses a project whose filament colours do not match the filaments it loads, so a logo for a four-head printer
    declares four. A head the logo does not use carries the colour of the reel ON it (else the logo's last colour), never a
    made-up white the print-start check would warn about. MUTATION: pad with #FFFFFF -> head 1 reads white, not black."""
    tri = [[0, 1, 2]]
    parts = [lg.MeshPart("Backing 1 (#FAFAF7)", 2, [[0, 0, 0], [1, 0, 0], [0, 1, 0]], tri),
             lg.MeshPart("Colour 2 (#2D98FF)", 3, [[0, 0, 1], [1, 0, 1], [0, 1, 1]], tri)]
    p = tmp_path / "l.3mf"
    lg.write_parts_3mf(parts, p, colours=["#FAFAF7", "#2D98FF"], filaments=4, loaded={1: "#000000", 2: "#FFFFFF"})
    with zipfile.ZipFile(p) as z:
        proj = json.loads(z.read("Metadata/project_settings.config"))
    assert proj["filament_colour"] == ["#000000", "#FAFAF7", "#2D98FF", "#2D98FF"]
    assert len(proj["filament_settings_id"]) == len(proj["nozzle_diameter"]) == 4
    lg.write_parts_3mf(parts, p, colours=["#FAFAF7", "#2D98FF"])          # no printer: as many as the logo uses
    with zipfile.ZipFile(p) as z:
        assert json.loads(z.read("Metadata/project_settings.config"))["filament_colour"] == ["#2D98FF", "#FAFAF7", "#2D98FF"]


def test_a_huge_canvas_is_refused_before_it_is_decoded():
    """A small PNG file can declare an enormous canvas. MUTATION: drop the header-size check -> it is decoded in full."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("1", (8000, 6000), 1).save(buf, "PNG")          # 48 MP, a few kB on disk
    with pytest.raises(ValueError, match="more than a logo needs"):
        lg.label_png(buf.getvalue(), 10, 4)


def test_a_big_picture_is_shrunk_to_the_working_size():
    data = png(lambda d: d.rectangle([200, 100, 1000, 500], fill=(255, 0, 0)), size=(1600, 800))
    lab = lg.label_png(data, 10, 4)
    assert max(lab.width, lab.height) <= lg.MAX_PNG_PX and len(lab.clustering.colours) == 2
