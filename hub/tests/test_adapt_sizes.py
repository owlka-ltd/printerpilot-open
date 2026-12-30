"""Size vs how many fit (adapt/sizes.py, POST /v1/adapt/size-table and /v1/adapt/size-estimate).

Pins: the count at each size is exactly what the packer says for that size (so a row and "Prepare N at X%" agree), rotation and
keep-outs are inherited, the cache stops a second look repacking, the time/weight curve is the slicer's own power law
through two measured sizes (NOT the size^3 of a volume formula), a kept print's real numbers correct the curve only when they
are believable, a missing slice is a blank or a labelled rough figure and never an invented one, and the footprint hull
uses every vertex (two wyverns were packed 15.5 mm apart under an 18 mm gap because every 40th vertex was sampled)."""
import asyncio
import math
import zipfile
from pathlib import Path

import pytest

from adapt_helpers import CONTENT_TYPES, ROOT_RELS
from printerpilot_hub.adapt import copies as C
from printerpilot_hub.adapt import fits as F
from printerpilot_hub.adapt import layout
from printerpilot_hub.adapt import packing as P
from printerpilot_hub.adapt import sizes as S
from test_adapt_copies import U1_BED, macaroon

SV08_BED = C.bed_from_size(500, 500, "the SV08 Max")


@pytest.fixture(autouse=True)
def _fresh_caches():
    """The count cache is keyed by file CONTENT, and every test builds the same fixture file: without this a count cached by one
    test answers another's, and the "packs once" pin depends on test order."""
    S._counts.clear()
    yield
    S._counts.clear()


def target(bed=SV08_BED):
    return F.Target("max", "SV08 Max", bed)


# ---------------------------------------------------------------------------------------------- scales
def test_default_scales_are_50_to_130_in_fives_and_include_the_current_size():
    s = S.default_scales(1.0)
    assert s[0] == 0.5 and s[-1] == 1.3 and len(s) == 17 and s == sorted(set(s))
    assert 0.93 in S.default_scales(0.93) and len(S.default_scales(0.93)) == 18


@pytest.mark.parametrize("bad", [[], "x", [True], [0], [99], [1] * 61 and list(range(1, 62)), ["1"]])
def test_bad_scales_are_refused(bad):
    with pytest.raises(ValueError):
        S.validate_scales(bad)


# ---------------------------------------------------------------------------------------------- counts
def test_each_row_is_exactly_the_count_the_fits_packer_gives_for_that_size(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    scales = [0.5, 0.75, 1.0, 1.3]
    res = S.counts(src, target(), scales)
    for row in res["rows"]:
        assert row["fits"] == F.for_printer(F.read_source(src), None, target(), gap_mm=None, scale=row["scale"],
                                            per=None)["fits"], row
    fits = [r["fits"] for r in res["rows"]]
    assert fits == sorted(fits, reverse=True) and fits[0] > fits[-1], "smaller sizes fit at least as many"


def test_the_keep_out_zones_of_the_printer_cost_the_count(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    keep = P.rect_poly((0, 0, 500, 250))        # the whole front half is kept clear
    bed = C.UsableBed(SV08_BED.poly, [C.KeepOut(keep, "the front half")], "the SV08 Max", [])
    free = S.counts(src, target(), [1.0])["rows"][0]["fits"]
    blocked = S.counts(src, target(bed), [1.0])["rows"][0]["fits"]
    assert 0 < blocked < free


def test_a_second_look_does_not_pack_again(tmp_path, monkeypatch):
    src = macaroon(tmp_path / "d.3mf")
    calls = []
    real = P.pack
    monkeypatch.setattr(P, "pack", lambda *a, **k: calls.append(1) or real(*a, **k))
    S.counts(src, target(), [0.8, 1.0])
    first = len(calls)
    S.counts(src, target(), [0.8, 1.0])
    assert first == 2 and len(calls) == first
    S.counts(src, target(), [0.8, 1.0, 1.1])
    assert len(calls) == first + 1, "only the new size is packed"


def test_a_different_plate_or_gap_is_not_answered_from_the_cache(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    a = S.counts(src, target(), [1.0])["rows"][0]["fits"]
    assert S.counts(src, target(U1_BED), [1.0])["rows"][0]["fits"] < a
    assert S.counts(src, target(), [1.0], gap_mm=60)["rows"][0]["fits"] <= a


def test_an_unknown_bed_says_so_and_counts_nothing(tmp_path):
    res = S.counts(macaroon(tmp_path / "d.3mf"), F.Target("x", "Mystery", None), [1.0])
    assert res["rows"] == [] and "do not know how big the Mystery" in res["reason"]


def test_the_rows_carry_the_largest_dimension_in_millimetres(tmp_path):
    res = S.counts(macaroon(tmp_path / "d.3mf"), target(), [0.5, 1.0])
    half, full = res["rows"]
    assert full["largest_mm"] == pytest.approx(2 * half["largest_mm"], rel=0.01) and full["largest_mm"] > 50


# ---------------------------------------------------------------------------------------------- the hull uses every vertex
def _spiky_3mf(path: Path) -> Path:
    """One object of 20,000 vertices on a circle of radius 50, with ONE vertex pushed out to radius 80 at an index a stride
    sampler skips. The footprint must reach that spike."""
    n = 20000
    verts = []
    for i in range(n):
        a = 2 * math.pi * i / n
        r = 80.0 if i == 7 else 50.0
        verts.append((r * math.cos(a), r * math.sin(a)))
    xml = ('<?xml version="1.0"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
           '<resources><object id="1" type="model"><mesh><vertices>'
           + "".join(f'<vertex x="{x}" y="{y}" z="0"/>' for x, y in verts)
           + '<vertex x="0" y="0" z="5"/></vertices><triangles>'
           + "".join(f'<triangle v1="{i}" v2="{(i + 1) % n}" v3="{n}"/>' for i in range(n))
           + '</triangles></mesh></object></resources><build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 100 100 0"/>'
             '</build></model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", ROOT_RELS)
        z.writestr("3D/3dmodel.model", xml)
    return path


def test_the_footprint_hull_reaches_a_vertex_a_sampler_would_skip(tmp_path):
    hulls, _plates = layout.object_footprints(_spiky_3mf(tmp_path / "spike.3mf"))
    far = max(math.hypot(x - 100, y - 100) for x, y in hulls[0])
    assert far == pytest.approx(80.0, abs=0.1), "the spike is inside the footprint, so the gap around it is real"


# ---------------------------------------------------------------------------------------------- the curve
def A(scale, g, t, kind="slicer", label="the slicer"):
    return S.Anchor(scale, g, t, kind, label)


def test_two_slices_give_this_models_own_exponents_not_size_cubed():
    # Measured on the Borealis dragon: 0.6 -> 22.82 g / 6872 s and 1.0 -> 82.53 g / 17767 s.
    rows = S.estimate_rows([0.6, 0.8, 1.0], [A(1.0, 82.53, 17767), A(0.7, 82.53 * 0.7 ** 2.52, 17767 * 0.7 ** 1.86)], [])
    assert rows["exponents_measured"] and rows["exp_grams"] == pytest.approx(2.52, abs=0.02)
    assert rows["exp_time"] == pytest.approx(1.86, abs=0.02)
    at06 = rows["rows"]["0.6"]
    assert at06["grams"] == pytest.approx(22.8, rel=0.03)          # size^3 would say 17.8
    assert at06["seconds"] == pytest.approx(6872, rel=0.03)        # size^3 would say 3837
    assert at06["basis"] == "slicer" and at06["calibrated"] is False


def test_one_slice_uses_the_generic_exponents_and_says_they_were_not_measured():
    rows = S.estimate_rows([0.5, 1.0], [A(1.0, 100, 10000)], [])
    assert not rows["exponents_measured"]
    assert rows["rows"]["0.5"]["grams"] == pytest.approx(100 * 0.5 ** S.DEFAULT_EXP_GRAMS, rel=0.01)


def test_a_wild_exponent_is_clamped_not_believed():
    rows = S.estimate_rows([1.0], [A(1.0, 100, 100), A(0.7, 1, 100)], [])
    assert rows["exp_grams"] == S.EXP_HI and rows["exp_time"] == S.EXP_LO


def test_a_kept_print_near_a_size_calibrates_that_row_and_the_slicers_error_is_reported():
    slices = [A(1.0, 80.0, 10000), A(0.7, 80 * 0.7 ** 2.5, 10000 * 0.7 ** 1.9)]
    real = A(0.6, 80 * 0.6 ** 2.5 * 1.25, 10000 * 0.6 ** 1.9 * 1.2, "history", "your 16-copy print at 60% on the SV08 Max")
    out = S.estimate_rows([0.6, 0.65, 1.0], slices, [real])
    near, nearby, far = out["rows"]["0.6"], out["rows"]["0.65"], out["rows"]["1.0"]
    assert near["basis"] == "history" and near["grams"] == pytest.approx(real.grams, abs=0.1)
    assert nearby["basis"] == "calibrated" and nearby["calibrated"] and "16-copy print at 60%" in nearby["from"]
    assert far["calibrated"] is False and far["basis"] == "slicer", "too far from the kept print to claim calibration"
    assert far["grams"] == pytest.approx(80 * 1.25, rel=0.02), "but its correction still carries the customer's settings"
    assert "off your own past prints by up to 25%" in S.accuracy_sentence(out, True)


def test_the_correction_is_blended_between_kept_prints_so_the_table_never_steps_backwards():
    """Real dragon: prints at 60% (slicer 28% low) and at 255-275% (8% low) switched the correction at their log-midpoint, so the
    weight read 172 g at 120% and 151 g at 125%. A bigger piece never weighs less."""
    slices = [A(1.0, 82.53, 17767), A(0.7, 82.53 * 0.7 ** 2.5, 17767 * 0.7 ** 1.9)]
    hist = [A(0.6, 29.4, 8258, "history", "your 16-copy print at 60%"), A(2.55, 929.0, 112000, "history", "your print at 255%"),
            A(2.75, 918.0, 103000, "history", "your print at 275%")]
    out = S.estimate_rows([round(0.5 + 0.05 * i, 2) for i in range(17)], slices, hist)["rows"]
    g = [out[str(round(0.5 + 0.05 * i, 2))]["grams"] for i in range(17)]
    t = [out[str(round(0.5 + 0.05 * i, 2))]["seconds"] for i in range(17)]
    assert g == sorted(g) and t == sorted(t), (g, t)
    assert S._blend([(0.6, 1.3), (2.6, 1.1)], 0.6) == 1.3 and S._blend([(0.6, 1.3), (2.6, 1.1)], 5) == 1.1 and S._blend([], 1) == 1.0
    assert 1.1 < S._blend([(0.6, 1.3), (2.6, 1.1)], 1.2) < 1.3


def test_a_kept_print_made_with_very_different_settings_is_not_used_to_correct():
    slices = [A(1.0, 80.0, 10000), A(0.7, 80 * 0.7 ** 2.5, 10000 * 0.7 ** 1.9)]
    odd = A(1.0, 80 * 3.5, 10000 * 3.5, "history", "your print")        # 3.5x: a different material or a different job
    out = S.estimate_rows([1.2], slices, [odd])
    assert out["rows"]["1.2"]["basis"] == "slicer" and out["checks"] == []


def test_with_no_slice_a_kept_print_scales_roughly_and_says_so():
    out = S.estimate_rows([0.5, 1.0], [], [A(0.6, 30, 8000, "history", "your print at 60% on the SV08 Max")])
    r = out["rows"]["1.0"]
    assert r["basis"] == "rough" and r["grams"] > 30 and "typical growth" in r["from"]
    assert "40%" in S.accuracy_sentence(out, False)


def test_with_nothing_at_all_there_is_no_number():
    out = S.estimate_rows([1.0], [], [])
    assert out["rows"]["1.0"]["grams"] is None and out["rows"]["1.0"]["seconds"] is None and out["rows"]["1.0"]["basis"] is None


# ---------------------------------------------------------------------------------------------- history
def _gcode(path: Path, n: int, grams: str, secs: str, cm3: float | None = None, density: str = "1.24") -> Path:
    lines = []
    for i in range(n):
        x = 10 + i * 40
        lines.append(f"EXCLUDE_OBJECT_DEFINE NAME=Dragon_id_{i} CENTER={x + 15},25 POLYGON=[[{x},10],[{x + 30},10],"
                     f"[{x + 30},40],[{x},40]]")
    foot = ""
    if cm3 is not None:
        foot += f"; filament used [cm3] = {cm3}\n"
    foot += f"; total filament used [g] = {grams}\n; estimated printing time (normal mode) = {secs}\n; filament_density = {density}\n"
    path.write_text("\n".join(lines) + "\nG28\n" + "G1 X1 Y1\n" * 20 + "\n" + foot)
    return path


def test_a_zero_gram_footer_falls_back_to_the_filament_volume_the_slicer_also_wrote(tmp_path):
    """The 16-dragon print on the SV08 said `total filament used [g] = 0.00` beside `filament used [cm3] = 379.12`."""
    g = _gcode(tmp_path / "16.gcode", 16, "0.00", "1d 12h 42m 2s", cm3=379.12, density="0")
    out = S.anchors_from_history([{"printer_id": "max", "path": str(g), "scale": 0.6}], "max", {"max": "SV08 Max"}, per_set=1)
    assert len(out) == 1
    a = out[0]
    assert a.scale == 0.6 and a.grams == pytest.approx(379.12 * 1.24 / 16, rel=0.001)
    assert a.seconds == pytest.approx((86400 + 12 * 3600 + 42 * 60 + 2) / 16)
    assert "16-copy print at 60% on the SV08 Max" in a.label


def test_time_comes_only_from_this_printer_and_a_print_with_no_recorded_size_is_not_used(tmp_path):
    g = _gcode(tmp_path / "a.gcode", 1, "50.0", "5h")
    other = S.anchors_from_history([{"printer_id": "u1", "path": str(g), "scale": 1.0}], "max", {"u1": "U1"})
    assert other[0].grams == 50.0 and other[0].seconds is None
    assert S.anchors_from_history([{"printer_id": "max", "path": str(g), "scale": None}], "max", {}) == []


# ---------------------------------------------------------------------------------------------- insight
def R(*pairs):
    return [{"scale": s, "fits": n} for s, n in pairs]


def test_insight_names_the_first_jump_when_shrinking_and_how_far_growing_stays_free():
    rows = R((0.8, 9), (0.9, 8), (1.0, 5), (1.1, 5), (1.2, 4))
    assert S.insight(rows, 1.0) == "Shrinking to 90% fits 8 instead of 5. Growing to 110% still fits 5."


def test_insight_when_nothing_smaller_helps_and_when_it_is_too_big():
    assert "no smaller size" in S.insight(R((0.9, 5), (1.0, 5), (1.1, 4)), 1.0)
    assert S.insight(R((0.8, 3), (0.9, 1), (1.0, 0)), 1.0).startswith("Too big at 100%: 90% is the largest")
    assert S.insight(R((1.0, 0), (1.1, 0)), 1.0) == "It does not fit at any size in this table."


# ---------------------------------------------------------------------------------------------- the background slice
async def test_the_estimator_slices_two_sizes_once_then_answers_from_its_cache(tmp_path, monkeypatch, isolated_dirs):
    src = macaroon(tmp_path / "d.3mf")
    est = S.Estimator(S.SliceCache(tmp_path / "cache.json"))
    seen = []

    async def fake_slice(stl, scale):
        seen.append(round(scale, 4))
        assert stl.suffix == ".stl" and stl.stat().st_size > 84
        return S.SliceTotals(round(80 * scale ** 2.5, 2), round(10000 * scale ** 1.9), "p")
    job = est.start(src, "max", "p", 1.0, fake_slice)
    await job.task
    assert job.state == "done" and seen == [1.0, 0.7] and [a.scale for a in job.anchors] == [1.0, 0.7]
    assert all(p.name.endswith("-0x0.stl") for p in [S._stl_dir() / f for f in [x.name for x in S._stl_dir().glob("*.stl")]])
    again = est.start(src, "max", "p", 1.0, fake_slice)
    assert again is job and seen == [1.0, 0.7]
    # a NEW estimator over the same cache file (a hub restart) must not slice again either
    est2 = S.Estimator(S.SliceCache(tmp_path / "cache.json"))
    job2 = est2.start(src, "max", "p", 1.0, fake_slice)
    await job2.task
    assert seen == [1.0, 0.7] and job2.state == "done" and len(job2.anchors) == 2


async def test_a_refused_slice_is_a_failed_job_with_words_never_a_job_stuck_running(tmp_path, isolated_dirs):
    est = S.Estimator(S.SliceCache(tmp_path / "cache.json"))

    async def refuse(stl, scale):
        return None
    job = est.start(macaroon(tmp_path / "d.3mf"), "max", "p", 1.0, refuse)
    await job.task
    assert job.state == "failed" and "could not slice" in job.message and job.anchors == []
    calls = []

    async def counting(stl, scale):
        calls.append(scale)
        return None
    est3 = S.Estimator(S.SliceCache(tmp_path / "c3.json"))
    f1 = est3.start(macaroon(tmp_path / "f.3mf", body=65), "max", "p", 1.0, counting)
    await f1.task
    for _ in range(5):                         # the phone asks every 3 s: none of those may start another slice
        again = est3.start(macaroon(tmp_path / "f.3mf", body=65), "max", "p", 1.0, counting)
        assert again is f1 and again.state == "failed" and "could not slice" in again.message
    assert calls == [1.0], "one refused slice, not one per poll"
    f1.finished -= S.FAILED_RETRY_S + 1         # after the cool-down a retry is allowed
    assert est3.start(macaroon(tmp_path / "f.3mf", body=65), "max", "p", 1.0, counting) is not f1

    async def boom(stl, scale):
        raise RuntimeError("orca fell over")
    est2 = S.Estimator(S.SliceCache(tmp_path / "c2.json"))
    job2 = est2.start(macaroon(tmp_path / "e.3mf", body=70), "max", "p", 1.0, boom)
    await job2.task
    assert job2.state == "failed" and job2.message


async def test_a_refused_second_size_is_retried_at_the_next_ratio_not_left_to_generic_exponents(tmp_path, isolated_dirs):
    est = S.Estimator(S.SliceCache(tmp_path / "cache.json"))
    seen = []

    async def picky(stl, scale):
        seen.append(round(scale, 4))
        if abs(scale - 0.7) < 1e-6:
            return None                       # Orca refused exactly this size (it did, on the real dragon)
        return S.SliceTotals(round(80 * scale ** 2.5, 2), round(10000 * scale ** 1.9), "p")
    job = est.start(macaroon(tmp_path / "d.3mf"), "max", "p", 1.0, picky)
    await job.task
    assert seen == [1.0, 0.7, 0.8] and [a.scale for a in job.anchors] == [1.0, 0.8] and job.state == "done"
    assert S.Curve.from_slices(job.anchors).measured, "two sizes, so the growth rates are this model's own"
    assert [a.scale for a in est.cached(tmp_path / "d.3mf", "max", "p", 1.0)] == [1.0, 0.8]


async def test_the_stl_is_centred_on_the_bed_it_is_sliced_for(tmp_path, isolated_dirs):
    """Orca scales about the origin: a model left at the author's coordinates lands off a small bed (exit 206 on the U1 at
    130%), so the mesh sits at the printer's bed centre."""
    src = macaroon(tmp_path / "d.3mf")
    S.write_stl(src, tmp_path / "a.stl", (135.0, 135.0))
    import struct
    data = (tmp_path / "a.stl").read_bytes()
    n = struct.unpack("<I", data[80:84])[0]
    xs, ys, zs = [], [], []
    for i in range(n):
        v = struct.unpack_from("<12fH", data, 84 + 50 * i)
        for k in (3, 6, 9):
            xs.append(v[k]); ys.append(v[k + 1]); zs.append(v[k + 2])
    assert (min(xs) + max(xs)) / 2 == pytest.approx(135, abs=0.01) and (min(ys) + max(ys)) / 2 == pytest.approx(135, abs=0.01)
    assert min(zs) == pytest.approx(0, abs=1e-4), "the lowest point is on the bed"


def test_the_stl_handed_to_the_slicer_holds_every_triangle(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    dst = tmp_path / "out.stl"
    n = S.write_stl(src, dst)
    assert n > 0 and dst.stat().st_size == 84 + 50 * n


# ---------------------------------------------------------------------------------------------- the routes
from test_adapt_server import hub, post   # noqa: E402,F401


async def test_the_table_route_counts_each_size_and_writes_nothing(hub):
    src = macaroon(hub.tmp / "d.3mf")
    before = src.read_bytes()
    r = await post(hub, "/v1/adapt/size-table", {"path": str(src), "printer": "max", "scale": 1.0})
    assert r.status == 200, await r.text()
    j = await r.json()
    assert len(j["rows"]) == 17 and j["insight"] and j["rows"][0]["scale"] == 0.5
    by = {row["scale"]: row["fits"] for row in j["rows"]}
    assert by[0.5] > by[1.0] >= by[1.3]
    assert src.read_bytes() == before and hub.ctx.slicer.jobs == {}, "read-only, and nothing was sliced"


@pytest.mark.parametrize("body,status", [({"printer": "nope"}, 404), ({}, 422), ({"printer": "max", "scales": []}, 422),
                                         ({"printer": "max", "scale": 0}, 422), ({"printer": "max", "gap_mm": -1}, 422)])
async def test_the_table_route_refuses_bad_requests_plainly(hub, body, status):
    r = await post(hub, "/v1/adapt/size-table", {"path": str(macaroon(hub.tmp / "d.3mf")), **body})
    assert r.status == status, await r.text()
    assert (await r.json())["reason"]


async def test_both_routes_need_the_token(hub):
    for route in ("/v1/adapt/size-table", "/v1/adapt/size-estimate"):
        assert (await post(hub, route, {"path": "x"}, auth=False)).status == 401


async def test_the_estimate_route_runs_the_slice_in_the_background_and_answers_when_asked_again(hub):
    src = macaroon(hub.tmp / "d.3mf")
    body = {"path": str(src), "printer": "max", "scale": 1.0, "scales": [0.7, 1.0]}
    first = await (await post(hub, "/v1/adapt/size-estimate", body)).json()
    assert first["ok"] and first["state"] in ("running", "done", "failed")
    for _ in range(200):
        j = await (await post(hub, "/v1/adapt/size-estimate", body)).json()
        if j["state"] != "running":
            break
        await asyncio.sleep(0.05)
    assert j["state"] == "done", j
    one = j["rows"]["1.0"]
    assert one["grams"] and one["seconds"] and one["basis"] == "slicer" and "about" not in one["from"]
    assert j["accuracy"] and j["slice_count"] == 2 and j["profile"] != "none"
    assert list((hub.tmp / "slicer" / "jobs").glob("size-*")) == [], "the one-piece slices leave nothing behind"


# ---------------------------------------------------------------------------------------------- "Prepare N at X%"
def _extents(path: Path):
    from printerpilot_hub import preview3mf
    xyz = preview3mf.read_triangles(path).xyz
    return [(min(xyz[a::3]), max(xyz[a::3])) for a in range(3)]


def test_copies_at_a_size_are_written_at_that_size_sitting_on_the_bed_and_agree_with_the_table(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    one = C.make_copies(src, tmp_path / "one.3mf", SV08_BED, 1)
    half = C.make_copies(src, tmp_path / "half.3mf", SV08_BED, 1, scale=0.5)
    (x0, x1), (y0, y1), (z0, z1) = _extents(tmp_path / "one.3mf")
    (hx0, hx1), (hy0, hy1), (hz0, hz1) = _extents(tmp_path / "half.3mf")
    assert (hx1 - hx0) == pytest.approx((x1 - x0) / 2, rel=0.01) and (hy1 - hy0) == pytest.approx((y1 - y0) / 2, rel=0.01)
    assert (hz1 - hz0) == pytest.approx((z1 - z0) / 2, rel=0.01)
    # scaled about the plate origin: a part on the bed (z0 = 0) stays on it; this fixture is authored floating at 27.89
    assert hz0 == pytest.approx(z0 * 0.5, abs=0.01), "height scales with the part, so it is not left floating or sunk"
    assert half["scale"] == 0.5 and "50% size" in half["headline"] and one["scale"] == 1.0
    n_table = S.counts(src, target(), [0.5])["rows"][0]["fits"]
    filled = C.make_copies(src, tmp_path / "fill.3mf", SV08_BED, None, scale=0.5)
    assert filled["placed"] == filled["max_fit"] == n_table, "the row and the plate Prepare writes are the same answer"


@pytest.mark.parametrize("bad", [0, 0.01, 25, True, "1"])
def test_a_silly_size_is_refused_and_nothing_is_written(tmp_path, bad):
    with pytest.raises(C.CopiesError):
        C.make_copies(macaroon(tmp_path / "d.3mf"), tmp_path / "x.3mf", SV08_BED, 1, scale=bad)
    assert not (tmp_path / "x.3mf").exists()


async def test_the_copies_route_takes_a_size(hub):
    src = macaroon(hub.tmp / "d.3mf")
    r = await post(hub, "/v1/adapt/copies", {"path": str(src), "printer": "max", "count": 2, "scale": 0.5})
    assert r.status == 200, await r.text()
    assert (await r.json())["scale"] == 0.5
    bad = await post(hub, "/v1/adapt/copies", {"path": str(src), "printer": "max", "count": 2, "scale": 0})
    assert bad.status == 422
