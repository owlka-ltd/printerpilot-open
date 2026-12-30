"""Will it print: every verdict is a sentence naming the measurement and the limit. Pure Python, no kernel."""
import pytest

from printerpilot_hub.cad import checks
from printerpilot_hub.cad.checks import FAIL, PASS, UNKNOWN, WARN, Bed, evaluate, fits_bed, time_answer

A1 = Bed(256, 256, 256, "A1")


def metrics(**over):
    m = {"valid": True, "volume_mm3": 50000.0, "size_mm": [100.0, 80.0, 60.0], "min_mm": [-50, -40, 0.0],
         "solids": 1, "mesh": {"triangles": 1000, "open_edges": 0, "overshared_edges": 0, "degenerate_triangles": 0},
         "thin": {"checked": True, "min_mm": 2.4, "at": [0, 0, 10], "thin_area_mm2": 0.0},
         "base_area_mm2": 5000.0, "overhang_area_mm2": 0.0, "overhangs": []}
    m.update(over)
    return m


def by(ev, key):
    return next(c for c in ev["checks"] if c["check"] == key)


def test_a_sound_part_on_a_known_bed_is_ready():
    ev = evaluate(metrics(), A1)
    assert ev["ready"] and ev["summary"] == "It should print well."
    assert {c["status"] for c in ev["checks"]} == {PASS}


def test_bed_fit_names_both_sizes_and_turns_the_part_when_that_helps():
    ok = fits_bed([200, 90, 60], A1)
    assert ok["status"] == PASS and "200 x 90 x 60 mm and fits the A1's 256 x 256 mm bed" in ok["sentence"]
    over = fits_bed([280, 120, 60], A1)
    assert over["status"] == FAIL and over["sentence"] == "It is 280 x 120 mm across and the A1's bed is 256 x 256 mm."
    tall = fits_bed([100, 100, 300], A1)
    assert tall["status"] == FAIL and "300 mm tall" in tall["sentence"] and "up to 256 mm" in tall["sentence"]
    narrow = fits_bed([240, 100, 10], Bed(120, 260, 200, "P"))          # only fits turned a quarter turn
    assert narrow["status"] == PASS and "quarter turn" in narrow["sentence"]


def test_exactly_the_bed_size_fits_and_a_hair_over_does_not():
    assert fits_bed([256, 256, 256], A1)["status"] == PASS
    assert fits_bed([256.01, 256, 10], A1)["status"] == FAIL


def test_the_boundary_is_exact_on_a_bed_that_is_not_square():
    """A square bed hides the boundary (a part that is exactly the bed fits either way round)."""
    long_bed = Bed(300, 200, 100, "P")
    assert fits_bed([300, 200, 10], long_bed)["status"] == PASS
    assert fits_bed([300.01, 200, 10], long_bed)["status"] == FAIL
    turned = fits_bed([200, 300, 10], long_bed)                                # 300 deep does not fit 200 deep, but turned it does
    assert turned["status"] == PASS and "quarter turn" in turned["sentence"]
    assert fits_bed([201, 301, 10], long_bed)["status"] == FAIL


def test_an_unknown_bed_is_unknown_not_a_pass_and_the_part_is_not_ready():
    ev = evaluate(metrics(), None)
    assert by(ev, "bed")["status"] == UNKNOWN and not ev["ready"]
    assert "do not know this printer's bed size" in ev["summary"]


@pytest.mark.parametrize("thin,status", [
    ({"checked": True, "min_mm": 0.3, "at": [0, 0, 12.0], "thin_area_mm2": 9.0}, FAIL),
    ({"checked": True, "min_mm": 0.5, "at": [0, 0, 12.0], "thin_area_mm2": 9.0}, WARN),        # one line: prints, fragile
    ({"checked": True, "min_mm": 1.0, "at": [0, 0, 12.0], "thin_area_mm2": 9.0}, WARN),
    ({"checked": True, "min_mm": 0.3, "at": [0, 0, 12.0], "thin_area_mm2": 0.5}, PASS),       # a sharp edge, not a wall
    ({"checked": True, "min_mm": 1.5, "at": [0, 0, 12.0], "thin_area_mm2": 40.0}, PASS),
    ({"checked": False, "error": "RuntimeError: x"}, UNKNOWN),
])
def test_wall_thickness_verdicts(thin, status):
    ev = evaluate(metrics(thin=thin), A1)
    c = by(ev, "walls")
    assert c["status"] == status, c
    if status == FAIL:
        assert "0.3 mm" in c["sentence"] and "thinner than the 0.4 mm line" in c["sentence"]
        assert "12 mm up from the bed" in c["sentence"]
        assert not ev["ready"]
    if status == WARN:
        assert ev["ready"], "a fragile wall prints; it is a warning, not a refusal"
        assert "fragile" in c["sentence"]
    if status == UNKNOWN:
        assert not ev["ready"] and "could not measure" in c["sentence"]


def test_the_boundaries_are_exact():
    """0.4 is one nozzle line and prints; 0.8 is two lines and no longer a one-line warning; 1.2 is the sturdy mark."""
    def verdict(mm):
        return by(evaluate(metrics(thin={"checked": True, "min_mm": mm, "at": [0, 0, 5], "thin_area_mm2": 9.0}), A1), "walls")
    tol = checks.THICKNESS_TOL_MM            # measured on a faceted mesh, so each limit is applied 0.01 mm loosely
    assert verdict(0.4 - tol - 0.001)["status"] == FAIL and verdict(0.4 - tol)["status"] == WARN
    assert verdict(0.4 - tol / 2)["status"] == WARN                          # a 0.4 mm wall measured as 0.395 prints
    assert "about one line" in verdict(0.8 - tol - 0.001)["sentence"] and "about one line" not in verdict(0.8 - tol)["sentence"]
    assert verdict(1.2 - tol - 0.001)["status"] == WARN and verdict(1.2 - tol)["status"] == PASS
    assert verdict(1.196)["status"] == PASS                                   # a true 1.2 mm wall, as measured


def test_each_failure_is_named_and_blocks_ready():
    cases = {
        "solid": metrics(valid=False), "one_piece": metrics(solids=3),
        "watertight": metrics(mesh={"triangles": 10, "open_edges": 4, "overshared_edges": 0}),
        "base": metrics(base_area_mm2=3.0)}
    for key, m in cases.items():
        ev = evaluate(m, A1)
        assert by(ev, key)["status"] == FAIL and not ev["ready"], key
        assert ev["summary"].startswith("It will not print as it is: ")
    assert "3 separate pieces" in by(evaluate(metrics(solids=3), A1), "one_piece")["sentence"]
    assert "Only 3 mm² of it touches the bed" in by(evaluate(cases["base"], A1), "base")["sentence"]


def test_overhangs_warn_but_do_not_block():
    ev = evaluate(metrics(overhang_area_mm2=120.0, overhangs=[{"height_mm": 22.0, "area_mm2": 90.0}]), A1)
    c = by(ev, "overhang")
    assert c["status"] == WARN and "22 mm up" in c["sentence"] and "support material" in c["sentence"]
    assert ev["ready"] and ev["summary"].startswith("It should print, but note: ")


def test_a_missing_mesh_is_unknown_never_assumed_sealed():
    m = metrics()
    del m["mesh"]
    ev = evaluate(m, A1)
    assert by(ev, "watertight")["status"] == UNKNOWN and not ev["ready"]


def test_bed_from_a_slicer_profile():
    b = checks.bed_from_settings({"printable_area": ["0x0", "256x0", "256x256", "0x256"], "printable_height": "256"}, "A1")
    assert (b.width_mm, b.depth_mm, b.height_mm, b.printer) == (256, 256, 256, "A1")
    assert checks.bed_from_settings({"printable_area": "garbage"}) is None
    assert checks.bed_from_settings({}) is None
    assert checks.bed_from_settings({"printable_area": ["0x0", "100x0", "100x50", "0x50"]}).height_mm is None


def test_print_time_is_the_slicers_or_it_is_unknown_and_never_a_guess():
    none = time_answer(None, 24)
    assert none["status"] == UNKNOWN and none["hours"] is None and none["within_limit"] is None
    assert none["sentence"] == "I cannot tell you the print time without the slicer."
    assert "no profile" in time_answer(None, 24, "no profile for the A1")["sentence"]
    inside = time_answer(23 * 3600 + 59 * 60, 24)
    assert inside["within_limit"] is True and "23 h 59 min" in inside["sentence"] and "inside your 24 hour limit" in inside["sentence"]
    over = time_answer(24 * 3600 + 1, 24)
    assert over["within_limit"] is False and over["status"] == FAIL and "over your 24 hour limit" in over["sentence"]
    assert time_answer(24 * 3600, 24)["within_limit"] is True            # exactly the limit is inside it
    assert time_answer(3600, None)["within_limit"] is None


def test_a_sharp_edge_is_a_warning_and_a_wall_is_still_a_failure():
    edge = {"checked": True, "min_mm": 0.02, "at": [0, 0, 5], "thin_area_mm2": 0.0, "wall_min_mm": 5.0, "edge_area_mm2": 40.0,
            "edge_min_mm": 0.02}
    walls = by(evaluate(metrics(thin=edge), A1), "walls")
    assert walls["status"] == WARN and "sharp edge or a fine ridge" in walls["sentence"]
    assert evaluate(metrics(thin=edge), A1)["ready"]
    wall = {"checked": True, "min_mm": 0.2, "at": [0, 0, 5], "thin_area_mm2": 40.0, "wall_min_mm": 0.2, "edge_area_mm2": 0.0,
            "edge_min_mm": 5.0}
    assert by(evaluate(metrics(thin=wall), A1), "walls")["status"] == FAIL
