"""Plan card: setting diffs with reasons, deltas, locks and risk flags measured from gcode."""
import struct
from pathlib import Path

import pytest

from printerpilot_hub.slicer import intent as I
from printerpilot_hub.slicer import plan as P
from printerpilot_hub.slicer.runner import SliceResult

from slicer_helpers import pillar_gcode


def result(gcode, settings, *, time=3600, grams=10.0, layers=100, ok=True):
    return SliceResult(ok=ok, gcode_path=str(gcode), resolved_settings=settings, predicted_time_s=time,
                       filament_g=grams, layer_count=layers)


@pytest.fixture
def arms(tmp_path):
    return pillar_gcode(tmp_path / "arms.gcode")


@pytest.fixture
def wide(tmp_path):
    return pillar_gcode(tmp_path / "wide.gcode", wide=True)


BASE = {"wall_loops": "2", "sparse_infill_density": "15%", "filament_cost": ["30"], "name": "x", "from": "system"}


# ----------------------------------------------------------------------------- risk flags
def flags_of(path, **cfg):
    out = P.analyze_gcode(path, P.RiskConfig(**cfg) if cfg else None)
    assert out["complete"]
    return {f["kind"]: f for f in out["flags"]}


def test_thin_tall_wall_names_the_object_the_layer_and_the_measurement(arms):
    f = flags_of(arms)["thin_tall_wall"]
    assert f["object"] == "arms.stl" and f["layer"] == 1 and f["layer_end"] == 130
    assert f["measurement"]["height_mm"] == 26.0 and 8.0 <= f["measurement"]["thickness_mm"] <= 8.5
    assert "26 mm tall and only 8 mm thick" in f["message"] and "arms.stl" in f["message"]


def test_small_bed_contact_reports_area_and_height(arms):
    f = flags_of(arms)["small_bed_contact"]
    assert f["layer"] == 1 and f["measurement"]["contact_area_mm2"] == 64.0 and f["measurement"]["height_mm"] == 26.0
    assert "64 mm" in f["message"] and "26 mm tall" in f["message"]


def test_a_stout_object_raises_no_flags(wide):
    assert P.analyze_gcode(wide)["flags"] == []


def test_a_short_thin_object_is_not_a_tall_wall(tmp_path):
    short = pillar_gcode(tmp_path / "s.gcode", height_mm=6.0)
    assert "thin_tall_wall" not in flags_of(short) and "small_bed_contact" not in flags_of(short)


def test_steep_overhang_is_measured_from_the_geometry_not_from_a_label(tmp_path):
    g = pillar_gcode(tmp_path / "led.gcode", with_ledge=True, wide=True)
    f = flags_of(g)["steep_overhang"]
    assert f["object"] == "ledge.stl" and f["layer"] == 11 and f["layer_end"] == 20
    assert 70 <= f["measurement"]["angle_deg"] <= 75 and f["measurement"]["length_mm"] > 100
    assert "from vertical" in f["message"] and "ledge.stl" in f["message"]
    # the same geometry under a laxer threshold is not flagged: the number, not a keyword, decides
    assert "steep_overhang" not in flags_of(g, overhang_deg=80.0)


def test_gentle_slope_is_not_a_steep_overhang(tmp_path):
    from slicer_helpers import Gcode
    g = Gcode()
    for i in range(1, 31):
        g.start_layer(i * 0.2, 0.2)
        g.obj("cone.stl")
        grow = 0.05 * i                       # ~14 degrees from vertical
        g.square("Outer wall", 100 - grow, 100 - grow, 140 + grow, 140 + grow)
        g.stop()
    p = tmp_path / "cone.gcode"
    p.write_text(g.text())
    assert P.analyze_gcode(p)["flags"] == []


def test_long_bridge_flag_and_threshold(tmp_path):
    g = pillar_gcode(tmp_path / "br.gcode", with_bridge=True, wide=True)
    f = flags_of(g)["long_bridge"]
    assert f["object"] == "span.stl" and f["layer"] == 3 and f["measurement"]["span_mm"] == 39.0
    assert "long_bridge" not in flags_of(g, long_bridge_mm=45.0)


# WHAT WAS SKIPPED IS SAID. A clock that moves only when a test says so, so each scan stops exactly where it is told to.
class Clock:
    def __init__(self, looks):
        self.looks, self.n = looks, 0            # time runs out after this many looks at the clock

    def monotonic(self):
        self.n += 1
        return 0.0 if self.n <= self.looks else 1e9


def looks_when_finished(monkeypatch, path):
    c = Clock(10**9)
    monkeypatch.setattr(P, "time", c)
    out = P.analyze_gcode(path)
    assert out["complete"] is True and out["not_checked"] == []
    return c.n


def test_an_overhang_scan_cut_short_in_its_last_or_only_object_says_so_and_how_far(arms, monkeypatch):
    """The fault an independent review found: layers 2 to 19 of 200 looked at, the rest skipped, and "complete"."""
    n = looks_when_finished(monkeypatch, arms)
    monkeypatch.setattr(P, "time", Clock(n - 100))
    out = P.analyze_gcode(arms)
    assert out["complete"] is False
    assert out["not_checked"] == ["overhangs on arms.stl were looked for only below layer 31 of 130"]
    monkeypatch.setattr(P, "time", Clock(n - 1))                 # even the very last layer
    assert P.analyze_gcode(arms)["not_checked"] == ["overhangs on arms.stl were looked for only below layer 130 of 130"]


def test_an_object_whose_overhangs_were_never_looked_at_is_named(tmp_path, monkeypatch):
    two = pillar_gcode(tmp_path / "two.gcode", with_ledge=True)
    n = looks_when_finished(monkeypatch, two)
    monkeypatch.setattr(P, "time", Clock(3))
    out = P.analyze_gcode(two)
    assert n > 3 and len(out["objects"]) == 2 and out["complete"] is False
    assert [o for o in out["objects"] if any(o in m for m in out["not_checked"])] == out["objects"]


def test_a_layer_that_does_not_say_how_tall_it_is_is_not_counted_as_checked(arms):
    lines = arms.read_text().splitlines()
    at = [i for i, x in enumerate(lines) if x.startswith(";HEIGHT:")][50]
    arms.write_text("\n".join(lines[:at] + lines[at + 1:]))
    out = P.analyze_gcode(arms)
    assert out["complete"] is False and "1 layers of arms.stl" in out["not_checked"][0]


def test_the_footprint_thin_wall_and_bridge_scans_see_every_layer_however_late_it_is(tmp_path, monkeypatch):
    """MUTATION: give any of the three a time limit and this fails."""
    f = pillar_gcode(tmp_path / "f.gcode", with_bridge=True)
    want = [x for x in P.analyze_gcode(f)["flags"] if x["kind"] != "steep_overhang"]
    assert {x["kind"] for x in want} >= {"thin_tall_wall", "small_bed_contact", "long_bridge"}
    monkeypatch.setattr(P, "time", Clock(3))                     # read in full, then no time at all
    assert P.analyze_gcode(f)["complete"] is False
    monkeypatch.setattr(P, "time", Clock(3))
    assert [x for x in P.analyze_gcode(f)["flags"] if x["kind"] != "steep_overhang"] == want


@pytest.mark.parametrize("scan", ["thin_tall_wall", "long_bridge"])
def test_a_file_only_part_read_never_passes_the_thin_wall_or_bridge_scan(scan, tmp_path, monkeypatch):
    """Those scans see only what was read, so a wall or bridge past that point is missed: the answer must say so."""
    f = tmp_path / "f.gcode"
    pillar_gcode(f, wide=True)
    late = pillar_gcode(tmp_path / "late.gcode", with_bridge=True).read_text()
    f.write_text(f.read_text() + "\n; padding" * 10_000 + "\n" + late)
    assert scan in {x["kind"] for x in P.analyze_gcode(f)["flags"]}
    monkeypatch.setattr(P, "time", Clock(2))
    out = P.analyze_gcode(f)
    assert scan not in {x["kind"] for x in out["flags"]}
    assert out["complete"] is False and "layers of the file were read" in out["not_checked"][0]


def test_arcs_are_linearised(tmp_path):
    g = tmp_path / "arc.gcode"
    g.write_text("M83\n;LAYER_CHANGE\n;Z:0.2\n;HEIGHT:0.2\n; printing object a.stl id:0 copy 0\n;TYPE:Outer wall\n"
                 "G0 X10 Y0\nG3 X-10 Y0 I-10 J0 E1\nG3 X10 Y0 I10 J0 E1\n")
    layers, ok = P.read_toolpaths(g)
    segs = layers[0].segs["a.stl"]
    assert ok and len(segs) > 30 and abs(sum(s.length for s in segs) - 2 * 3.14159 * 10) < 1.0


def test_stl_bounds_binary_and_ascii(tmp_path):
    b = tmp_path / "b.stl"
    tri = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 10, 0, 0, 0, 20, 30, 0)
    b.write_bytes(b"\0" * 80 + struct.pack("<I", 1) + tri)
    assert P.stl_bounds(b) == {"x_mm": 10.0, "y_mm": 20.0, "z_mm": 30.0}
    a = tmp_path / "a.stl"
    a.write_text("solid x\nvertex 0 0 0\nvertex 5 0 0\nvertex 0 6 7\nendsolid\n")
    assert P.stl_bounds(a) == {"x_mm": 5.0, "y_mm": 6.0, "z_mm": 7.0}
    assert P.stl_bounds(tmp_path / "x.3mf") is None


# ----------------------------------------------------------------------------- the card
def test_card_lists_every_changed_setting_with_its_reason(wide, arms):
    base = result(wide, BASE, time=3600, grams=10.0, layers=100)
    cand = result(arms, {**BASE, "wall_loops": "3", "sparse_infill_density": "20%", "name": "different"},
                  time=4500, grams=12.5, layers=130)
    props = [P.Proposal("wall_loops", 3, "the arms are 26 mm tall and only 8 mm thick")]
    card = P.build_plan_card(base, cand, props, labels={"wall_loops": "Wall loops"})
    ch = {c["key"]: c for c in card["changes"]}
    assert set(ch) == {"wall_loops", "sparse_infill_density"}                   # `name` is metadata, not a change
    assert ch["wall_loops"] == {"key": "wall_loops", "label": "Wall loops", "old": "2", "new": "3",
                                "why": "the arms are 26 mm tall and only 8 mm thick", "unexplained": False}
    assert ch["sparse_infill_density"]["unexplained"] is True and ch["sparse_infill_density"]["why"] is None
    assert ch["sparse_infill_density"]["label"] == "sparse_infill_density"     # no label known: the key, not a blank
    d = card["deltas"]
    assert d["time_s"] == {"before": 3600, "after": 4500, "delta": 900, "percent": 25.0}
    assert d["grams"]["delta"] == 2.5 and d["layers"]["delta"] == 30
    assert card["ok"] is True and "2 setting(s) changed" in card["summary"]


def test_cost_is_only_reported_when_a_price_is_known(wide):
    base = result(wide, BASE, grams=100.0)
    cand = result(wide, {**BASE, "wall_loops": "3"}, grams=150.0)
    card = P.build_plan_card(base, cand, [P.Proposal("wall_loops", 3, "w")])
    assert card["deltas"]["cost"] == {"before": 3.0, "after": 4.5, "delta": 1.5, "percent": 50.0, "known": True}
    noprice = {k: v for k, v in BASE.items() if k != "filament_cost"}
    card = P.build_plan_card(result(wide, noprice, grams=100.0), result(wide, {**noprice, "wall_loops": "3"}, grams=150.0),
                             [])
    assert card["deltas"]["cost"]["known"] is False and card["deltas"]["cost"]["after"] is None
    zero = {**BASE, "filament_cost": ["0"]}                         # Orca's default price is 0: that means unknown
    assert P.build_plan_card(result(wide, zero), result(wide, zero), [])["deltas"]["cost"]["known"] is False
    card = P.build_plan_card(result(wide, zero, grams=100.0), result(wide, zero, grams=200.0), [], price_per_kg=20.0)
    assert card["deltas"]["cost"]["after"] == 4.0


def test_a_proposal_that_changed_nothing_is_reported_as_not_applied(wide):
    base = result(wide, BASE)
    card = P.build_plan_card(base, result(wide, BASE), [P.Proposal("wall_loops", 6, "stronger")])
    assert card["changes"] == [] and card["not_applied"][0]["key"] == "wall_loops"
    assert "no effect" in card["not_applied"][0]["reason"]


def test_card_carries_the_risk_flags_it_was_given_for_the_new_slice(arms, wide):
    ask = [P.Proposal("wall_loops", 5, "x")]
    card = P.build_plan_card(result(wide, BASE), result(arms, {**BASE, "wall_loops": "5"}), ask, risks=P.analyze_gcode(arms))
    assert {f["kind"] for f in card["risks"]["candidate"]["flags"]} == {"thin_tall_wall", "small_bed_contact"}
    assert "2 risk flag(s)" in card["summary"] and card["risks"]["baseline"] is None
    card = P.build_plan_card(result(arms, BASE), result(wide, {**BASE, "wall_loops": "5"}), ask, risks=P.analyze_gcode(wide))
    assert card["risks"]["candidate"]["flags"] == [] and "0 risk flag(s)" in card["summary"]


def test_card_refuses_to_compare_against_a_failed_slice(wide):
    bad = SliceResult(ok=False)
    with pytest.raises(ValueError, match="candidate slice did not succeed"):
        P.build_plan_card(result(wide, BASE), bad)
    with pytest.raises(ValueError, match="baseline slice did not succeed"):
        P.build_plan_card(bad, result(wide, BASE))


def test_model_bounds_are_included_when_a_model_is_given(wide, tmp_path):
    stl = tmp_path / "m.stl"
    stl.write_text("solid x\nvertex 0 0 0\nvertex 5 0 0\nvertex 0 6 7\nendsolid\n")
    card = P.build_plan_card(result(wide, BASE), result(wide, BASE), model_path=stl)
    assert card["model"] == {"x_mm": 5.0, "y_mm": 6.0, "z_mm": 7.0}


# ----------------------------------------------------------------------------- locks
def test_a_locked_setting_rejects_a_proposal_with_a_clear_reason():
    acc, rej = P.check_proposals([P.Proposal("wall_loops", 3, "stronger"), P.Proposal("brim_width", 5, "stick")],
                                 locks={"wall_loops"}, labels={"wall_loops": "Wall loops"})
    assert [p.key for p in acc] == ["brim_width"]
    assert len(rej) == 1 and rej[0].kind == "locked" and rej[0].key == "wall_loops"
    assert "Wall loops is locked" in rej[0].reason and "cannot be changed" in rej[0].reason


def test_lock_is_checked_before_everything_else():
    imap = I.load()
    acc, rej = P.check_proposals([P.Proposal("wall_loops", 999, "")], locks={"wall_loops"}, intent=imap)
    assert not acc and rej[0].kind == "locked"                       # not out_of_range, not no_reason


def test_a_locked_key_that_changed_anyway_is_a_violation_on_the_card(wide):
    base = result(wide, BASE)
    cand = result(wide, {**BASE, "wall_loops": "9"})
    card = P.build_plan_card(base, cand, [], locks={"wall_loops"}, labels={"wall_loops": "Wall loops"})
    assert card["ok"] is False and card["lock_violations"][0]["key"] == "wall_loops"
    assert "locked but the candidate changed it" in card["lock_violations"][0]["reason"]
    assert card["locked"] == ["wall_loops"]
    ok = P.build_plan_card(base, result(wide, {**BASE, "sparse_infill_density": "30%"}), [], locks={"wall_loops"})
    assert ok["ok"] is True and ok["lock_violations"] == []


def test_proposals_are_held_to_the_intent_map_and_the_requirement_for_a_reason():
    imap = I.load()
    acc, rej = P.check_proposals(
        [P.Proposal("machine_start_gcode", "M104 S400", "hotter"), P.Proposal("nozzle_temperature", 400, "melt"),
         P.Proposal("wall_loops", 3, ""), P.Proposal("wall_loops", 4, "stronger")],
        intent=imap, filament_class="PLA")
    assert [(p.key, p.value) for p in acc] == [("wall_loops", "4")]
    assert {r.key: r.kind for r in rej if r.key != "wall_loops"} == {"machine_start_gcode": "not_allowed",
                                                                      "nozzle_temperature": "out_of_range"}
    assert [r.kind for r in rej if r.key == "wall_loops"] == ["no_reason"]
    acc, rej = P.check_proposals([P.Proposal("nozzle_temperature", 400, "hot")], intent=imap, filament_class="PLA", clamp=True)
    assert acc[0].value == "230" and not rej
