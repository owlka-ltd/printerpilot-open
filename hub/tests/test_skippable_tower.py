"""The prime tower as an object of its own on the Snapmaker U1.

``two_squares_u1_swaps.gcode.gz``: real head swaps and tower lines from OrcaSlicer, in both directions, with the two printed parts
replaced by plain squares. The whole rewritten file these came from was also run through the U1's published firmware code (skip handling and
filament bookkeeping) at 24 different moments; that code is GPL and is not kept here, so what it needs of the file
is pinned instead."""
import gzip
import re
from pathlib import Path

import pytest

from printerpilot_hub import object_names, plate_layout, print_files, tune_scan
from printerpilot_hub.drivers.moonraker import map_objects, summarise_exclusion
from printerpilot_hub.slicer import skippable_tower as S

SWAPS = gzip.decompress((Path(__file__).parent / "fixtures" / "tower" / "two_squares_u1_swaps.gcode.gz").read_bytes()).splitlines(True)
BOX = (4.5, 3.3, 50.5, 25.0)


@pytest.fixture(scope="module")
def out():
    return list(S.rewrite(SWAPS, BOX))


def regions(lines):
    """[(object or None, line)] for every line that is not a marker; checks the markers pair up."""
    now, got = None, []
    for x in lines:
        if m := re.match(rb"EXCLUDE_OBJECT_(START|END) NAME=(\S+)", x):
            if m[1] == b"START":
                assert now is None, x
                now = m[2]
            else:
                assert now == m[2], x
                now = None
        else:
            got.append((now, x))
    return got


def test_nothing_but_markers_is_changed(out):
    keep = [x for x in SWAPS if not re.match(rb"EXCLUDE_OBJECT_(START|END)|EXCLUDE_OBJECT_DEFINE NAME=PRIME", x)]
    assert [x for x in out if not re.match(rb"EXCLUDE_OBJECT_(START|END)|EXCLUDE_OBJECT_DEFINE NAME=PRIME", x)] == keep


def test_all_of_the_drawing_and_only_the_drawing_can_be_skipped(out):
    tower = drawn = refills = 0
    kind = b""
    for obj, x in regions(out):
        if x.startswith(b";TYPE:"):
            kind = x
        code = x.split(b";")[0]
        e = re.search(rb"E(-?[\d.]+)", code) if re.match(rb"G[123] ", code) else None
        mm = float(e[1]) if e else 0.0
        across = bool(re.search(rb"[XY]", code))
        if b"rime tower" in kind and mm > 0 and across:
            drawn += 1
            assert obj == S._N, x
        if obj == S._N:
            tower += 1
            assert mm >= 0 and (across or mm == 0), ("a pull-back or a refill would be lost", x)
            assert not re.match(rb"T\d|M10[49]|M400|SM_|G9[01]", code) and b"Z" not in code, x
        elif b"rime tower" in kind and mm >= 5 and not across:
            refills += 1
            assert obj is None, x
    assert drawn > 200 and refills >= 4 and tower > drawn


def test_every_object_line_stays_in_the_object_it_was_in(out):
    """Plastic of the model keeps its owner; none of the tower's is left inside a part."""
    def owned(lines):
        kind, got = b"", []
        for obj, x in regions(lines):
            if x.startswith(b";TYPE:"):
                kind = x
            if b"rime tower" not in kind and re.match(rb"G[123] .*E\.?\d", x):
                got.append((obj, x))
        return got
    assert owned(out) == owned(SWAPS)


def test_the_object_before_a_swap_closes_after_its_pull_back_and_before_that_head_crosses_the_bed(out):
    """The U1 settles what it owes a skipped part on the first sideways move after it ends: that must still be the same head."""
    swaps = 0
    for i, x in enumerate(out):
        if not re.match(rb"T\d", x) or i < 50:
            continue
        back = next(j for j in range(i, 0, -1) if out[j].startswith(b"EXCLUDE_OBJECT_END"))
        if any(b"rime tower" in y for y in out[back:i]) or out[back].split(b"=")[1].strip() == S._N:
            continue
        swaps += 1
        between = out[back:i]
        assert not any(re.match(rb"G1 .*E-", y) for y in between), "a pull-back after the object closed"
        assert any(re.match(rb"G[0-3] .*[XYIJ]", y) for y in between), "nothing settles it before the swap"
    assert swaps >= 4


def test_files_it_does_not_understand_are_left_alone(tmp_path):
    whole = b"".join(SWAPS)
    for name, data in (("absolute", whole.replace(b"M83", b"M82")), ("unlabelled", re.sub(rb"EXCLUDE_OBJECT[^\n]*\n", b"", whole)),
                       ("done already", b"".join(S.rewrite(SWAPS, BOX)))):
        p = tmp_path / "f.gcode"
        p.write_bytes(data)
        assert S.make_skippable(p) is False, name
        assert p.read_bytes() == data and not list(tmp_path.glob("*.tower"))


def test_only_on_the_u1():
    assert S.offered_on({"printer_model": "Snapmaker U1"}) and S.offered_on({"printer_model": ["Snapmaker U1"]})
    for other in ("Bambu Lab A1", "Bambu Lab H3C", "Sovol SV08 MAX", "", None):
        assert not S.offered_on({"printer_model": other})


def test_the_tower_is_offered_but_never_counted(tmp_path, out):
    eo = {"objects": [{"name": "BALL_ID_0_COPY_0"}, {"name": "PRIME_TOWER", "center": [1, 2]}], "excluded_objects": ["PRIME_TOWER"],
          "current_object": None}
    assert [o["label"] for o in map_objects({"exclude_object": eo})["objects"]] == ["Ball", "Prime Tower"]
    assert summarise_exclusion({"exclude_object": eo}) == {"total": 1, "skipped": 0, "skipped_names": [], "current": None}
    p = tmp_path / "f.gcode"
    p.write_bytes(b"".join(out))
    names = [o["name"] for o in plate_layout.parse_header(p)[0]]
    assert len(names) == 2 and not any(object_names.is_tower(n) for n in names)
    assert len(print_files.gcode_objects(p)) == 2
    assert tune_scan.scan_settings(b"".join(out).decode()).plate.objects_seen == 2
