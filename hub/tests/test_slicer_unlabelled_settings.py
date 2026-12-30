"""A setting whose ONLY doubt is "no label" is the customer's to edit by hand, and the assistant's too.

Run against the BUNDLED facts file (the one every customer gets), not a generated one."""
from __future__ import annotations

from collections import Counter

import pytest

from printerpilot_hub.ask.reach import Reach
from printerpilot_hub.slicer import schema as schema_mod, text as text_mod
from printerpilot_hub.slicer.service import bundled_schema_path


@pytest.fixture(scope="module")
def sc():
    return schema_mod.load_schema(bundled_schema_path())


def _unlabelled(sc):
    return {k: d for k, d in sc.keys.items() if d.reasons == ["no label"]}


def test_every_setting_whose_only_reason_is_no_label_is_now_editable_but_not_confident(sc):
    u = _unlabelled(sc)
    assert len(u) == 127                    # 105 on the OrcaSlicer 2.4.2 list; 127 on 2.5.1 (served)
    assert all(d.editable and not d.confident and d.confidence == "low" for d in u.values())


def test_their_derived_name_is_shown(sc):
    text_mod.apply_labels(sc)
    for k, d in _unlabelled(sc).items():
        assert d.label and d.label == text_mod.label_for(k)
    assert sc.keys["absolute_correction"].label == "Absolute correction"


def test_only_the_one_upstream_calls_read_only_stays_locked(sc):
    """Sixteen of the seventeen were locked for reasons about US, not about Orca, and both are now fixed.

    Twelve were points, which the app renders as X and Y. Five were enums whose choices Orca writes in a form
    the schema parser could not read -- a brace initialiser, an L()-wrapped push_back, or an alias to another
    setting's list -- so they shipped with no choices and could not be offered as a picker. (Twelve plus five
    is seventeen because `start_end_points` was both a point AND read-only.)

    What is left is the one Orca itself marks read-only, and that one stays: it is upstream's statement about
    the setting rather than a limit of this app, so no editor would make it legal."""
    locked = {k: d for k, d in sc.keys.items() if not d.editable}
    assert list(locked) == ["start_end_points"]
    assert locked["start_end_points"].reasons == ["upstream marks it read-only"]
    assert sum(d.editable for d in sc.keys.values()) == 999          # 857 of 858 on 2.4.2; 999 of 1000 on 2.5.1


def test_a_no_label_setting_that_is_also_exotic_stays_locked():
    d = schema_mod.SettingDef(key="x", type="coPoints", reasons=["no label", "type coPoints is not rendered generically"])
    assert not d.editable and not d.confident


def test_the_assistant_reaches_what_the_screen_reaches_including_the_unlabelled_ones(sc):
    """If the screen can reach it, the assistant can. Previously, `confident` kept these 25 (the settable ones among the unlabelled)
    from it, which is a limit about the app's naming and not about the setting. A setting that is not a print setting, or is a set
    of positions, stays out for its own reason."""
    r = Reach(sc)
    reached = {k for k, d in _unlabelled(sc).items() if d.settable and d.type not in ("coPoint", "coPoints", "coPointsGroups")}
    assert len(reached) >= 20
    for k in reached:
        assert r.why_not(k) is None, k
    for k, d in _unlabelled(sc).items():
        if not d.settable:
            assert r.why_not(k) is not None, k


def test_confident_is_published_next_to_editable(sc):
    out = sc.keys["absolute_correction"].to_dict()
    assert out["editable"] is True and out["confident"] is False
    assert sc.keys["layer_height"].to_dict()["confident"] is True


def test_the_shipped_file_records_the_same_answer_the_code_gives(sc):
    import json
    raw = json.loads(bundled_schema_path().read_text())["keys"]
    assert all(raw[k]["editable"] == d.editable and raw[k]["confident"] == d.confident for k, d in sc.keys.items())
