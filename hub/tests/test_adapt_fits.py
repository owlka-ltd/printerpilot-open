"""How many fit on EACH printer (adapt/fits.py, POST /v1/adapt/fits): the read-only answer behind "Fits 9 on the U1 · 30 on
the SV08 Max · 9 on the A1".

Pins: the count equals what "Prepare N copies" (copies.make_copies) places for the same file and bed, so the number shown is
the plate written; the route writes, slices and sends nothing; an estimate appears ONLY from a kept print of this model at
this size (a print of something else, or of this model at another scale, is refused as evidence); a long plate offers the
most copies that stay under 24 hours and one reel."""
from pathlib import Path

import pytest

from printerpilot_hub.adapt import copies as C
from printerpilot_hub.adapt import fits as F
from printerpilot_hub.adapt import packing as P
from test_adapt_copies import U1_BED, macaroon

SV08_BED = C.bed_from_size(500, 500, "the SV08 Max")
A1_BED = C.bed_from_size(256, 256, "the A1")


def targets():
    return [F.Target("max", "SV08 Max", SV08_BED), F.Target("u1", "Snapmaker U1", U1_BED),
            F.Target("a1", "Bambu A1", A1_BED)]


def square_gcode(path: Path, n: int, side: float, grams: float, time: str) -> Path:
    """A sliced plate of ``n`` labelled objects, each a ``side`` mm square, with Orca's totals at the bottom."""
    lines = []
    for i in range(n):
        x, y = 10 + i * (side + 5), 10
        poly = f"[[{x},{y}],[{x + side},{y}],[{x + side},{y + side}],[{x},{y + side}]]"
        lines.append(f"EXCLUDE_OBJECT_DEFINE NAME=Macaroon.stl_id_{i}_copy_0 CENTER={x + side / 2},{y + side / 2} "
                     f"POLYGON={poly}")
    body = "\n".join(lines) + "\nG28\n" + "G1 X1 Y1\n" * 50
    body += f"\n; total filament used [g] = {grams}\n; estimated printing time (normal mode) = {time}\n"
    path.write_text(body)
    return path


# ---------------------------------------------------------------------------------------------- the count
def test_fits_is_exactly_what_prepare_n_copies_places(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    ans = F.answer(src, targets())
    by = {r["printer_id"]: r for r in ans["printers"]}
    for pid, b in (("max", SV08_BED), ("u1", U1_BED), ("a1", A1_BED)):
        made = C.make_copies(src, tmp_path / f"{pid}.3mf", b, None)
        assert by[pid]["fits"] == made["placed"] == made["max_fit"], pid
        assert [(p["x"], p["y"]) for p in by[pid]["layout"]] == [(p["x"], p["y"]) for p in made["layout"]]
    # The fixture is a four-colour project, so its prime tower is kept clear too: that costs the A1's tight third row.
    assert ans["headline"] == "Fits 30 on the SV08 Max · 9 on the Snapmaker U1 · 6 on the Bambu A1"


def test_a_printer_with_no_known_bed_is_named_and_left_out_of_the_headline(tmp_path):
    ans = F.answer(macaroon(tmp_path / "d.3mf"), [F.Target("u1", "Snapmaker U1", U1_BED), F.Target("x", "Mystery", None)])
    row = ans["printers"][1]
    assert row["bed"] is None and row["fits"] == 0 and "do not know how big the Mystery's bed is" in row["reason"]
    assert ans["headline"] == "Fits 9 on the Snapmaker U1"


def test_too_big_for_a_printer_says_so_in_words(tmp_path):
    small = C.bed_from_size(60, 60, "the Mini")
    row = F.answer(macaroon(tmp_path / "d.3mf"), [F.Target("m", "Mini", small)])["printers"][0]
    assert row["fits"] == 0 and row["reason"].startswith("Not even one fits")


def test_a_preview_scale_changes_the_count_and_not_the_file(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    before = src.read_bytes()
    half = F.answer(src, [F.Target("u1", "Snapmaker U1", U1_BED)], scale=0.5)["printers"][0]
    assert half["fits"] > 9 and src.read_bytes() == before


def test_the_answer_lays_out_the_bed_and_what_was_kept_clear(tmp_path):
    b = P.usable_bed({"printable_area": ["0x0", "270x0", "270x270", "0x270"],
                      "machine_start_gcode": "G90\nG1 X10 Y3\nM83\nG1 X110 E15\n"}, name="the U1")
    row = F.answer(macaroon(tmp_path / "d.3mf"), [F.Target("u1", "Snapmaker U1", b)])["printers"][0]
    assert row["bed"]["size_mm"] == [270.0, 270.0]
    assert row["bed"]["kept_clear"][0]["what"] == "the priming line the printer draws before every print"
    assert row["kept_clear"] == ["the priming line the printer draws before every print"]


# ---------------------------------------------------------------------------------------------- the estimate
def test_no_evidence_means_no_estimate_and_a_plain_note(tmp_path):
    ans = F.answer(macaroon(tmp_path / "d.3mf"), targets())
    assert all(r["estimate"] is None and not r["long"] for r in ans["printers"])
    assert ans["estimates_from"] == "prepare" and "come with Prepare" in ans["estimate_note"]


def side_of(src: Path) -> float:
    """The side of a square with the same area as this file's footprint (what a kept print's polygons would be)."""
    s = F.read_source(src)
    return F._area(s.footprints[0]) ** 0.5


def test_a_kept_9_up_of_this_model_on_this_printer_gives_time_and_weight_and_a_long_warning(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    g = square_gcode(tmp_path / "9up.gcode", 9, side_of(src), 730.25, "2d 4h 0m 0s")      # 52 h for 9 = 5.78 h each
    kept = [{"printer_id": "u1", "path": str(g)}]
    ans = F.answer(src, targets(), kept=lambda: kept)
    u1 = next(r for r in ans["printers"] if r["printer_id"] == "u1")
    assert u1["estimate"]["grams"] == pytest.approx(730.2, abs=0.1) and u1["estimate"]["seconds"] == 52 * 3600
    assert u1["estimate"]["basis"] == "From your 9-copy print of this model on the Snapmaker U1."
    assert u1["long"] and "about 2 days 4 hours" in u1["why_long"] and u1["suggest"] == 4, "4 x 5.78 h = 23.1 h"
    sv = next(r for r in ans["printers"] if r["printer_id"] == "max")
    assert sv["estimate"]["seconds"] is None and sv["estimate"]["grams"] == pytest.approx(81.14 * 30, abs=0.5), \
        "on another printer only the weight carries over"
    assert sv["long"] and "more than one 1 kg reel" in sv["why_long"] and sv["suggest"] == 11, "11 x 81.1 g = 892 g"
    assert ans["estimates_from"] == "evidence"


def test_a_kept_print_of_this_model_at_another_scale_is_not_evidence(tmp_path):
    src = macaroon(tmp_path / "d.3mf")
    g = square_gcode(tmp_path / "big.gcode", 1, side_of(src) * 2.6, 955.0, "1d 8h")     # the 260% dragon trap
    ans = F.answer(src, targets(), kept=lambda: [{"printer_id": "u1", "path": str(g)}])
    assert all(r["estimate"] is None for r in ans["printers"])


def test_a_kept_print_whose_object_count_is_not_whole_sets_is_not_evidence(tmp_path):
    s = F.read_source(macaroon(tmp_path / "d.3mf"))
    side = F._area(s.footprints[0]) ** 0.5
    g = square_gcode(tmp_path / "x.gcode", 3, side, 200.0, "6h")
    assert F.evidence([{"printer_id": "u1", "path": str(g)}], [F._area(s.footprints[0])] * 2, "u1", {}) is None


def test_the_suggestion_respects_both_limits_and_never_goes_below_one():
    per = F.PerCopy(grams=500.0, seconds=30 * 3600, basis="x")
    long, why, n = F.suggest(per, 4)
    assert long and n == 1 and "about 5 days" in why and "more than one 1 kg reel" in why
    assert F.suggest(F.PerCopy(10.0, 3600.0, "x"), 9) == (False, "", None)
    assert F.suggest(None, 9) == (False, "", None)


def test_gcode_durations_are_read_in_every_unit():
    assert F._duration("1d 4h 35m 25s") == 86400 + 4 * 3600 + 35 * 60 + 25
    assert F._duration("13m 47s") == 13 * 60 + 47
    assert F._duration("nonsense") is None


# ---------------------------------------------------------------------------------------------- the route
from test_adapt_server import hub, post   # noqa: E402,F401  (the fixture is the point)


async def test_the_route_answers_for_every_printer_and_writes_nothing(hub):
    src = macaroon(hub.tmp / "d.3mf")
    before = src.read_bytes()
    copies_dir = hub.tmp
    files_before = {p for p in copies_dir.rglob("*")}
    r = await post(hub, "/v1/adapt/fits", {"path": str(src)})
    assert r.status == 200, await r.text()
    j = await r.json()
    assert {p["printer_id"] for p in j["printers"]} == {"u1", "max"}
    assert j["headline"].startswith("Fits ") and "on the U1" in j["headline"] and "on the SV08 Max" in j["headline"]
    u1 = next(p for p in j["printers"] if p["printer_id"] == "u1")
    assert u1["fits"] == 9 and len(u1["layout"]) == 9 and u1["bed"]["size_mm"] == [270.0, 270.0]
    # The ONLY thing written is the hub's own cache of measurements and answers (measured.py, fits_cache.py), in its
    # data folder: the customer's file and folder are untouched.
    from printerpilot_hub.paths import data_dir
    cache = data_dir() / "measured"
    after = {p for p in copies_dir.rglob("*") if p != cache and cache not in p.parents}
    assert src.read_bytes() == before and after == files_before, "read-only"
    assert hub.ctx.slicer.jobs == {}, "nothing was sliced"


async def test_the_route_answers_a_repeat_question_without_packing_again(hub):
    """The user's 41 MB Gecko took 3.3 s for EVERY open of its file sheet, because the packing re-ran each time.
    REVERT (the route calling fits.answer directly): the count is 2."""
    from printerpilot_hub import fits_cache
    src = macaroon(hub.tmp / "d.3mf")
    n = fits_cache.computed["n"]
    first = await (await post(hub, "/v1/adapt/fits", {"path": str(src)})).json()
    second = await (await post(hub, "/v1/adapt/fits", {"path": str(src)})).json()
    assert first == second and fits_cache.computed["n"] == n + 1


async def test_the_route_can_be_asked_about_some_printers(hub):
    j = await (await post(hub, "/v1/adapt/fits", {"path": str(macaroon(hub.tmp / "d.3mf")), "printers": ["max"]})).json()
    assert [p["printer_id"] for p in j["printers"]] == ["max"]


@pytest.mark.parametrize("body,status", [({"gap_mm": -1}, 422), ({"gap_mm": "wide"}, 422), ({"scale": 0}, 422),
                                         ({"scale": True}, 422), ({"printers": "u1"}, 422),
                                         ({"path": "/nope/x.3mf"}, 422), ({"adapt_job": "gone"}, 404)])
async def test_bad_requests_are_refused_plainly(hub, body, status):
    src = macaroon(hub.tmp / "d.3mf")
    r = await post(hub, "/v1/adapt/fits", {"path": str(src), **body})
    assert r.status == status, await r.text()
    assert (await r.json())["reason"]


async def test_a_file_with_several_plates_is_refused_in_words(hub):
    r = await post(hub, "/v1/adapt/fits", {"path": str(macaroon(hub.tmp / "two.3mf", plates=2))})
    assert r.status == 422 and "build plates" in (await r.json())["reason"]


async def test_the_route_needs_the_token(hub):
    assert (await post(hub, "/v1/adapt/fits", {"path": "x"}, auth=False)).status == 401


def test_a_kept_print_is_read_once_however_many_printers_ask(tmp_path, monkeypatch):
    src = macaroon(tmp_path / "d.3mf")
    g = square_gcode(tmp_path / "9up.gcode", 9, side_of(src), 730.25, "2d 4h")
    calls = []
    real = F._gcode_facts
    monkeypatch.setattr(F, "_gcode_facts", lambda p: calls.append(p) or real(p))
    F.answer(src, targets(), kept=lambda: [{"printer_id": "u1", "path": str(g)}])
    assert len(calls) == 1


def test_one_copy_alone_gives_the_weight_but_not_a_per_copy_time(tmp_path):
    """Pocket Cat, measured: one copy x 21 said 41 h, the real 21-copy slice said 24 h 14 min."""
    src = macaroon(tmp_path / "d.3mf")
    g = square_gcode(tmp_path / "1up.gcode", 1, side_of(src), 29.81, "1h 57m 15s")
    ans = F.answer(src, targets(), kept=lambda: [{"printer_id": "u1", "path": str(g)}])
    u1 = next(r for r in ans["printers"] if r["printer_id"] == "u1")
    assert u1["estimate"]["seconds"] is None and u1["estimate"]["grams"] == pytest.approx(29.81 * 9, abs=0.1)
    assert "the time comes with Prepare" in u1["estimate"]["basis"]
