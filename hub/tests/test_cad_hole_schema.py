"""The ``hole`` step's vocabulary and validation, without the kernel: a phone that has never heard of a hole can still draw
and edit it (every field is a kind the app already decodes), and a bad choice is refused in words before anything is built."""
import re
from pathlib import Path

import pytest

from cad_helpers import part
from printerpilot_hub.cad import holes, schema

APP = Path(__file__).resolve().parents[2]
SWIFT_OPS = APP / "PrinterPilot" / "Hub" / "HubModelsCadOps.swift"
BOX = {"id": "b", "op": "box", "size": [40, 20, 10]}


def hole(**kw):
    return {"id": "h", "op": "hole", "size": "M3", "face": "top", **kw}


def refused(*ops) -> str:
    with pytest.raises(schema.PartError) as e:
        schema.parse(part(*ops))
    return e.value.reason


def test_every_field_of_a_hole_is_a_kind_the_app_already_decodes():
    """The app maps each field kind in ``CadFieldSpec.Kind.init``; anything else falls to ``.other`` and is shown as
    'needs a newer app'. MUTATION: give a hole field a new kind ("screw") -> this fails."""
    src = SWIFT_OPS.read_text(encoding="utf-8")
    known = set(re.findall(r'case "([a-z0-9]+)": self = \.', src))
    assert {"num", "choice", "vec2"} <= known, known                 # the parse found the decoder, not nothing
    step = schema.vocabulary()["steps"]["hole"]
    kinds = {f["name"]: f["kind"] for f in step["fields"]}
    assert set(kinds) == {"size", "fit", "head", "depth", "face", "offset"}
    assert all(k in known for k in kinds.values()), kinds
    by = {f["name"]: f for f in step["fields"]}
    assert by["size"]["choices"] == ["M2", "M2.5", "M3", "M4", "M5", "M6", "M8"]
    assert by["fit"]["choices"] == ["screw passes through", "screw cuts its own thread", "heat-set insert", "nut trap",
                                    "printed thread"]
    assert by["head"]["choices"] == ["none", "socket-cap counterbore", "countersunk (90°)"]
    assert by["depth"]["min"] == 0 and by["depth"]["default"] == 0.0


def test_a_good_hole_parses_with_its_defaults_and_its_choices_are_editable():
    p = schema.parse(part(BOX, hole()))
    h = p.step("h")
    assert (h["fit"], h["head"], h["depth"], h["offset"]) == ("screw passes through", "none", 0.0, [0.0, 0.0])
    ed = schema.editable_values(p)
    assert ed["h.size"] == "M3" and ed["h.fit"] == "screw passes through" and ed["h.depth"] == 0.0
    doc = p.to_dict()                                                    # the canonical document, defaults filled
    schema.set_in(doc, "h.fit", "heat-set insert")
    assert schema.parse(doc).step("h")["fit"] == "heat-set insert"


@pytest.mark.parametrize("bad,words", [
    ({"size": "M7"}, "screw size must be one of M2"),
    ({"fit": "glue"}, "how the screw holds must be one of"),
    ({"head": "domed"}, "recess for the screw head must be one of"),
    ({"depth": -1}, "must be between 0 and 600"),
    ({"face": "bottom"}, "side must be one of"),
    ({"kind": "M3"}, "I do not know what 'kind' means here"),
])
def test_bad_choices_are_refused_in_words(bad, words):
    assert words in refused(BOX, hole(**bad))


def test_combinations_that_make_no_sense_are_refused():
    assert "only goes with a hole the screw passes through" in refused(BOX, hole(fit="heat-set insert", head="socket-cap counterbore"))
    assert "only goes with a hole the screw passes through" in refused(BOX, hole(fit="nut trap", head="countersunk (90°)"))
    assert "needs a hole at least 6 mm deep" in refused(BOX, hole(fit="heat-set insert", depth=3))
    assert "the nut pocket alone is 2.6 mm deep" in refused(BOX, hole(fit="nut trap", depth=2))
    assert "the recess for the head alone is 3.2 mm deep" in refused(BOX, hole(head="socket-cap counterbore", depth=3))
    assert "has to make something solid" in refused(hole())


def test_the_table_is_the_standards():
    """MUTATION: change any of these in holes.py -> fails. Values from the sources named in holes.py."""
    assert holes.FDM_HOLE_COMP == 0.2
    assert holes.CLEARANCE == {"M2": 2.4, "M2.5": 2.9, "M3": 3.4, "M4": 4.5, "M5": 5.5, "M6": 6.6, "M8": 9.0}   # ISO 273 normal
    assert holes.hole_diameter("M3", holes.PASS) == pytest.approx(3.6)
    assert holes.hole_diameter("M3", holes.INSERT) == 4.0 and holes.INSERT_HOLE["M3"] == (4.0, 6.0, 1.6)
    assert holes.hole_diameter("M3", holes.TAP) == 2.7
    assert holes.NUT["M3"] == (5.5, 2.4) and holes.NUT["M8"] == (13.0, 6.8)                                # ISO 4032
    assert holes.nut_pocket("M3") == pytest.approx((5.7, 2.6))
    assert holes.head_recess("M3", holes.COUNTERBORE) == pytest.approx((6.7, 3.2))
    d, depth = holes.head_recess("M3", holes.COUNTERSINK)
    assert d == pytest.approx(6.92) and depth == pytest.approx((6.92 - 3.6) / 2)


# ------------------------------------------------------------------------------------------------ printed thread (no kernel)
def test_a_printed_thread_below_m5_is_refused_naming_the_fits_that_work():
    """A 0.4 mm nozzle cannot form an M4 (0.7 mm) or finer pitch. MUTATION: add M4 to THREAD_PITCH, or drop the size check
    from thread_refusal -> M4 is accepted."""
    for size in ("M2", "M2.5", "M3", "M4"):
        why = refused(BOX, hole(size=size, fit="printed thread", depth=8))
        assert "only offered from M5 up" in why and "screw cuts its own thread" in why and "heat-set insert" in why, why
    for size in ("M2", "M4"):                      # right through too: the size is refused before the part is measured
        assert "only offered from M5 up" in refused(BOX, hole(size=size, fit="printed thread"))
    for size in ("M5", "M6", "M8"):
        schema.parse(part(BOX, hole(size=size, fit="printed thread", depth=8)))
        schema.parse(part(BOX, hole(size=size, fit="printed thread")))


def test_a_printed_thread_longer_than_the_kernel_builds_is_refused_with_the_longest_that_is_not():
    """MUTATION: drop the turn limit from thread_refusal -> the 50 mm M8 thread is accepted."""
    why = refused({"id": "b", "op": "box", "size": [40, 40, 80]}, hole(size="M8", fit="printed thread", depth=50))
    assert "more than I can build" in why and f"{holes.max_thread_depth('M8'):g} mm deep or less" in why, why
    schema.parse(part({"id": "b", "op": "box", "size": [40, 40, 80]},
                      hole(size="M8", fit="printed thread", depth=holes.max_thread_depth("M8"))))
    assert holes.thread_refusal("M5", holes.max_thread_depth("M5") + 0.2)


def test_a_printed_thread_too_shallow_to_hold_and_one_with_a_head_recess_are_refused():
    why = refused(BOX, hole(size="M8", fit="printed thread", depth=3))
    assert "at least 5.3 mm deep" in why, why
    assert "set the head to none" in refused(BOX, hole(size="M8", fit="printed thread", head="socket-cap counterbore"))


def test_the_printed_thread_table_is_iso_coarse_pitch():
    assert holes.THREAD_PITCH == {"M5": 0.8, "M6": 1.0, "M8": 1.25}
    assert holes.hole_diameter("M8", holes.PRINTED) == pytest.approx(8.4)
    # the groove lies between the self-tap pilot and the clearance hole, so its volume must too (checked built, elsewhere)
    assert holes.thread_minor("M8") < holes.PILOT["M8"] < holes.hole_diameter("M8", holes.PRINTED) < holes.CLEARANCE["M8"]
