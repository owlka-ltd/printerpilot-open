"""No prime tower too tall for how thin it is.

``ball_u1_tower.gcode.gz`` is cut from the real file whose tower came loose: every tower line of two layers in fifteen."""
import gzip
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from printerpilot_hub import bed_verdicts, preflight
from printerpilot_hub.adapt import engine
from printerpilot_hub.slicer import prime_tower, tower_shape
from printerpilot_hub.slicer.runner import SliceError, SliceResult

BALL = Path(__file__).parent / "fixtures" / "tower" / "ball_u1_tower.gcode.gz"


def tower(w: float, d: float, h: float, *, kind: str = "PLA", layer: float = 1.0, top: float = 1.0) -> bytes:
    """A plain tower ``w`` x ``d`` x ``h``, narrowing evenly to ``top`` of its size."""
    out = ["G90", "M83"]
    for i in range(1, int(h / layer) + 1):
        k = 1 - (1 - top) * i * layer / h
        a, b = w * k / 2, d * k / 2
        out += [f";Z:{i * layer:g}", ";TYPE:Outer wall", "G1 X0 Y0", "G1 X200 Y0 E9", ";TYPE:Prime tower",
                f"G1 X{100 - a:.3f} Y{100 - b:.3f} F9000"]
        out += [f"G1 X{100 + x:.3f} Y{100 + y:.3f} E1" for x, y in ((a, -b), (a, b), (-a, b), (-a, -b))]
    return ("\n".join(out) + f"\n; filament_type = {kind};{kind}\n").encode()


def put(p: Path, data: bytes) -> Path:
    p.write_bytes(data)
    return p


@pytest.fixture
def ball(tmp_path):
    return put(tmp_path / "ball.gcode", gzip.decompress(BALL.read_bytes()))


# ---------------------------------------------------------------------------------------------- measuring
def test_the_tower_that_came_loose_is_too_thin(ball):
    s = tower_shape.measure(ball)
    assert s.height == pytest.approx(216.4, abs=2) and s.width == pytest.approx(36, abs=1) and s.depth == pytest.approx(11.5, abs=.3)
    assert s.slenderness > 18 and s.flexible and s.limit == 5.0 and s.too_thin
    assert tower_shape.sentence(s) == "The prime tower is 216 mm tall but only 12 mm thick, so it could come loose or fall over"


@pytest.mark.parametrize("w,d,h,kind,bad", [
    (30, 30, 150, "PLA", False), (30, 20, 150, "PLA", True), (20, 30, 150, "PLA", True),
    (30, 30, 170, "PLA", False), (30, 30, 170, "TPU", True), (30, 30, 170, "PEBA", True), (60, 2, 14, "PLA", False)])
def test_height_over_the_thinnest_side_decides(tmp_path, w, d, h, kind, bad):
    s = tower_shape.measure(put(tmp_path / "t.gcode", tower(w, d, h, kind=kind)))
    assert (s.width, s.depth) == pytest.approx((max(w, d), min(w, d)), abs=.1) and s.height == h
    assert s.too_thin is bad


def test_a_tower_that_narrows_as_it_rises_is_judged_at_every_height(tmp_path):
    """Ribs taper to a point: height over the foot alone would pass a spike, and height over the top would fail them all."""
    ribs = tower_shape.measure(put(tmp_path / "a.gcode", tower(40, 40, 200, top=0.3)))
    assert 5 <= ribs.slenderness < 6 and not ribs.too_thin
    data = tower(40, 40, 60, top=0.2) + tower(8, 8, 200).replace(b"G90\nM83\n", b"").split(b";Z:61\n", 1)[1]
    assert tower_shape.measure(put(tmp_path / "b.gcode", data)).too_thin


def test_the_brim_and_the_first_layer_do_not_count_as_thickness(tmp_path):
    brim = b";Z:1\n;TYPE:Prime tower\nG1 X50 Y50\nG1 X150 Y50 E1\nG1 X150 Y150 E1\n"
    assert tower_shape.measure(put(tmp_path / "t.gcode", brim + tower(20, 20, 150))).too_thin


def test_no_tower_and_every_plate_of_a_project(tmp_path):
    assert tower_shape.measure(put(tmp_path / "n.gcode", b"G90\n;TYPE:Outer wall\nG1 X1 Y1\nG1 X9 Y1 E1\n")) is None
    with zipfile.ZipFile(tmp_path / "p.gcode.3mf", "w") as z:
        z.writestr("Metadata/plate_1.gcode", tower(40, 40, 60))
        z.writestr("Metadata/plate_2.gcode", tower(10, 40, 100).replace(b";TYPE:", b"; FEATURE: ").replace(b";Z:", b"; Z_HEIGHT: "))
    assert tower_shape.worst_in(tmp_path / "p.gcode.3mf").depth == pytest.approx(10, abs=.1)
    assert "10 mm thick" in tower_shape.too_thin_in(tmp_path / "p.gcode.3mf")
    assert tower_shape.too_thin_in(put(tmp_path / "junk.gcode.3mf", b"not a zip")) is None


# ---------------------------------------------------------------------------------------------- slicing again
def rounds(*shapes, refusal=None):
    """A slicer that makes these towers, one a round; ``refusal`` ends the list."""
    seen = []

    async def once(sturdier, n):
        seen.append(sturdier)
        if n >= len(shapes):
            return SliceResult(ok=False, error=SliceError(refusal or "nonzero_exit", "no"))
        s = shapes[n]
        r = SliceResult(ok=not (s and s.too_thin), tower=s, gcode_path="x")
        if not r.ok:
            r.error = SliceError(tower_shape.TOO_THIN, "thin")
        return r
    return once, seen


def shape(h, d, *, slim=None, flexible=False):
    return tower_shape.Shape(h, d + 4, d, slim or h / d, (0, 0, d, d), flexible)


async def test_a_good_tower_is_sliced_once():
    once, seen = rounds(shape(100, 30))
    r = await tower_shape.until_sturdy(once)
    assert r.ok and seen == [None] and r.warnings == []


async def test_a_thin_tower_is_sliced_again_thick_enough_and_says_so():
    once, seen = rounds(shape(218, 12, flexible=True), shape(218, 47, flexible=True))
    r = await tower_shape.until_sturdy(once)
    assert r.ok and len(seen) == 2
    assert seen[1].height == 218 and 218 / seen[1].side < 5.0 and seen[1].grow == pytest.approx(seen[1].side - 12)
    assert r.warnings == ["The prime tower would have been 218 mm tall and only 12 mm thick, which can come loose or fall over, "
                          "so PrinterPilot made it sturdier: 47 mm thick."]


async def test_a_second_thin_tower_asks_for_more_and_the_rounds_are_limited():
    once, seen = rounds(*[shape(200, 20 + i) for i in range(9)])
    r = await tower_shape.until_sturdy(once)
    assert not r.ok and r.error.kind == tower_shape.TOO_THIN and len(seen) == 1 + tower_shape.TRIES
    sides, grows = [s.side for s in seen[1:]], [s.grow for s in seen[1:]]
    assert sides == sorted(set(sides)) and grows == sorted(set(grows))
    assert "could not be made thick enough" in r.error.message and "switch Prime tower off" in r.error.message


async def test_no_room_for_a_thick_one_is_said_in_words_and_other_failures_are_left_alone():
    r = await tower_shape.until_sturdy(rounds(shape(200, 20), refusal=prime_tower.NO_ROOM)[0])
    assert r.error.kind == prime_tower.NO_ROOM
    assert r.error.message.startswith("The prime tower is 200 mm tall but only 20 mm thick") and "no room on the bed" in r.error.message
    r = await tower_shape.until_sturdy(rounds(shape(200, 20))[0])
    assert r.error.message.startswith("The prime tower is 200 mm tall") and r.error.message.endswith("a thicker one failed. no")


async def test_a_thicker_tower_that_reaches_a_part_is_not_a_good_slice():
    once, _ = rounds(shape(200, 20), shape(200, 45))

    async def touching(sturdier, n):
        r = await once(sturdier, n)
        if n:
            r.warnings = ["Orca printed a slicing-conflict message although it exited 0; check the plate."]
        return r
    r = await tower_shape.until_sturdy(touching)
    assert not r.ok and r.gcode_path is None and r.error.kind == "conflict" and "run into a part" in r.error.message


def test_a_kept_layout_with_a_tower_too_thin_is_rearranged():
    res = SliceResult(ok=False, error=SliceError(tower_shape.TOO_THIN, ""))
    assert engine.AdaptEngine._layout_unusable(SimpleNamespace(state="failed"), res)


@pytest.mark.parametrize("studio,wall,rib,on", [(False, "wipe_tower_wall_type", "wipe_tower_extra_rib_length", "rib"),
                                                (True, "prime_tower_rib_wall", "prime_tower_extra_rib_length", "1")])
@pytest.mark.parametrize("was", ["ribbed", "plain"])
def test_the_ribs_are_lengthened_in_the_slicers_own_settings(studio, wall, rib, on, was):
    cfg = {wall: on if was == "ribbed" else ("0" if studio else "rectangle"), rib: "2", "prime_tower_width": "35",
           "printer_model": "Bambu Lab H3C" if studio else "Snapmaker U1"}
    p = {}
    prime_tower._thicken(p, cfg, 2, prime_tower.Sturdier(200, 48, 10), studio=studio)
    assert p[wall] == on
    if was == "ribbed":
        assert float(p[rib]) == pytest.approx(2 + 10 * 2 ** .5, abs=.06)     # what was measured, not an estimate
    else:
        from printerpilot_hub.adapt import tower as T
        assert T.footprint(cfg, 2, 200)[0] == pytest.approx(48, abs=1)
    assert cfg[rib] == p[rib]                                                # the place kept clear is the thicker one's


# ---------------------------------------------------------------------------------------------- ready-made files
def test_the_check_before_a_send_stops_a_ready_made_file_with_a_thin_tower(ball, tmp_path):
    f = preflight.check_tower(ball)
    assert f.severity == preflight.STOP and "216 mm tall but only 12 mm thick" in f.sentence and "send it anyway" in f.fix
    assert preflight.check_tower(put(tmp_path / "ok.gcode", tower(40, 40, 100))).severity == preflight.FINE
    assert preflight.check_tower(put(tmp_path / "none.gcode", b"G90\n")).severity == preflight.FINE
    assert preflight.check_tower(tmp_path / "gone.gcode").severity == preflight.SKIPPED


async def test_every_send_runs_it(ball, monkeypatch):
    async def facts(*_a, **_k):
        return preflight.PrinterFacts(name="U1", brand="", model="")
    monkeypatch.setattr(preflight, "gather_printer_facts", facts)
    rep = await preflight.run(ball, None, {"id": "u1", "name": "U1"}, want_geometry=False)
    assert "prime_tower" in [f.check for f in rep.stops]


def test_a_file_already_on_the_printer_is_refused_once_then_goes(monkeypatch):
    monkeypatch.setattr(bed_verdicts, "_told", {})
    bed_verdicts.put("p", "a.gcode", 5, 1, None, "The prime tower is thin")
    assert bed_verdicts.get("p", "a.gcode", 5, 1) == (True, None) and bed_verdicts.tower("p", "a.gcode") == "The prime tower is thin"
    why = bed_verdicts.tell_once("p", "a.gcode", "The prime tower is thin")
    assert why[0] == "The prime tower is thin." and "start it again within 15 minutes" in why[1]
    assert bed_verdicts.tell_once("p", "a.gcode", "The prime tower is thin") is None
    assert bed_verdicts.tell_once("other", "a.gcode", "x") and bed_verdicts.tell_once("p", "b.gcode", None) is None
    now = bed_verdicts.time.monotonic() + bed_verdicts.TOLD_S + 1
    monkeypatch.setattr(bed_verdicts.time, "monotonic", lambda: now)
    assert bed_verdicts.tell_once("p", "a.gcode", "x") is not None


def test_a_slice_reports_its_tower():
    d = SliceResult(ok=True, tower=shape(100, 30), tower_skippable=True).to_dict()
    assert d["tower"]["height_mm"] == 100 and d["tower"]["skippable"] is True and json.dumps(d)
    assert SliceResult(ok=True).to_dict()["tower"] is None
