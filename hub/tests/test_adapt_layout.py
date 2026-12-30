"""Does the slicer get to rearrange a plate?

Measured on OrcaSlicer 2.4.2: four cubes placed at the four corners of a U1 bed came out as a cluster in the middle
under `--arrange 1`. The engine used to send `arrange: True` on every slice. These pin the rule in `adapt/layout.py`:
arrange only when there is no position to respect, and say so when the customer's own positions were overruled.
"""
import json
import zipfile

import pytest

from printerpilot_hub.adapt import engine as E
from printerpilot_hub.adapt import layout
from adapt_helpers import U1, loaded_u1, make_3mf, make_service, cube_model_xml

BED = [(0.0, 0.0), (270.0, 0.0), (270.0, 270.0), (0.0, 270.0)]


def cubes(path, spots, size=20.0, plates=1):
    """A 3MF with one cube per (x, y) item translation (the cube's corner; its mesh runs 0..size)."""
    make_3mf(path)
    xml = cube_model_xml(size, size, size)
    one = xml[xml.index('  <object id="1"'):xml.index(' </resources>')]
    objs = "".join(one.replace('id="1"', f'id="{i + 1}"') for i in range(len(spots)))
    items = "".join(f'  <item objectid="{i + 1}" transform="1 0 0 0 1 0 0 0 1 {x} {y} 0"/>\n'
                    for i, (x, y) in enumerate(spots))
    head = xml[:xml.index('  <object id="1"')]
    model = head + objs + ' </resources>\n <build>\n' + items + ' </build>\n</model>\n'
    ms = "<config>" + "".join("<plate><metadata key=\"plater_id\" value=\"%d\"/></plate>" % (k + 1)
                              for k in range(plates)) + "</config>"
    with zipfile.ZipFile(path) as zi:
        keep = {n: zi.read(n) for n in zi.namelist()}
    keep["3D/3dmodel.model"] = model.encode()
    keep["Metadata/model_settings.config"] = ms.encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zo:
        for n, b in keep.items():
            zo.writestr(n, b)
    return path


CORNERS = [(30, 30), (220, 30), (30, 220), (220, 220)]


# ------------------------------------------------------------------------------------------ the rule itself
def test_a_hand_made_layout_inside_the_bed_is_kept(tmp_path):
    v = layout.judge(cubes(tmp_path / "c.3mf", CORNERS), BED)
    assert (v.arrange, v.action, v.reason) == (False, "kept", "kept_placed")
    assert not v.announce and "kept your layout" in v.why


def test_an_object_off_the_bed_is_arranged_and_announced(tmp_path):
    v = layout.judge(cubes(tmp_path / "c.3mf", [(30, 30), (260, 30)]), BED)      # second cube runs to x=280
    assert (v.arrange, v.reason, v.announce) == (True, "off_bed", True)
    assert v.detail["objects_off_bed"] == [1]


def test_overlapping_objects_are_arranged_and_announced(tmp_path):
    v = layout.judge(cubes(tmp_path / "c.3mf", [(30, 30), (40, 40)]), BED)
    assert (v.arrange, v.reason, v.announce) == (True, "overlap", True)


def test_objects_that_merely_touch_are_not_overlapping(tmp_path):
    assert layout.judge(cubes(tmp_path / "c.3mf", [(30, 30), (50, 30)]), BED).arrange is False


def test_an_stl_has_no_layout_so_it_is_arranged(tmp_path):
    stl = tmp_path / "m.stl"
    stl.write_text("solid c\nendsolid c\n")
    v = layout.judge(stl, BED)
    assert (v.arrange, v.reason) == (True, "no_layout")
    assert not v.announce, "an STL never had a layout, so nothing of the customer's was overruled"


def test_an_unreadable_3mf_falls_back_to_arranging(tmp_path):
    bad = tmp_path / "bad.3mf"
    bad.write_bytes(b"not a zip")
    assert layout.judge(bad, BED).arrange is True


def test_a_multi_plate_file_is_never_arranged(tmp_path):
    """Measured: --arrange 1 folds two plates into one plate_1.gcode, which made the multi-plate refusal unreachable."""
    v = layout.judge(cubes(tmp_path / "c.3mf", CORNERS, plates=2), BED)
    assert (v.arrange, v.reason) == (False, "multi_plate")


def test_the_translation_of_the_build_item_counts(tmp_path):
    """The old extents code threw translation away; a layout check that does the same would see every object at 0,0."""
    far = layout.judge(cubes(tmp_path / "a.3mf", [(500, 500)]), BED)
    assert far.reason == "off_bed"


# ------------------------------------------------------------------------------------------ through the engine
@pytest.fixture
def eng(tmp_path, monkeypatch):
    svc = make_service(tmp_path, monkeypatch)[0]
    rec = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_ORCA_RECORD", str(rec))
    return E.AdaptEngine(svc, poll_s=0.01), rec


def arranges(rec):
    """The --arrange value of each slice ATTEMPT. The service runs Orca more than once per attempt (a baseline run
    and the real one), all with the same flag, so consecutive repeats are one attempt."""
    seq = [a[a.index("--arrange") + 1] for a in (json.loads(l) for l in rec.read_text().splitlines())
           if "--arrange" in a]
    return [v for i, v in enumerate(seq) if i == 0 or v != seq[i - 1]]


def u1():
    return E.PrinterTarget("u1", "U1", U1, [loaded_u1()[0]])


async def test_the_engine_sends_arrange_0_for_a_layout_that_is_already_placed(eng, tmp_path):
    """MUTATION: put `"plate": {"arrange": True}` back in AdaptEngine._adapt. This fails on `['1'] == ['0']`."""
    e, rec = eng
    r = await e.adapt(cubes(tmp_path / "c.3mf", CORNERS), u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert arranges(rec) == ["0"]
    assert r.layout["action"] == "kept" and "kept your layout" in r.layout["why"]
    assert not any("rearranged" in w for w in r.warnings)


async def test_the_engine_still_arranges_an_stl(eng, tmp_path):
    e, rec = eng
    stl = tmp_path / "m.stl"
    stl.write_text("solid c\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 10 0 0\nvertex 0 20 30\n"
                   "endloop\nendfacet\nendsolid c\n")
    r = await e.adapt(stl, u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert arranges(rec) == ["1"] and r.layout["reason"] == "no_layout"


async def test_overruling_the_customers_positions_is_said_out_loud(eng, tmp_path):
    e, rec = eng
    r = await e.adapt(cubes(tmp_path / "c.3mf", [(30, 30), (40, 40)]), u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert arranges(rec) == ["1"]
    assert any("rearranged the plate" in w for w in r.warnings), r.warnings
    assert r.layout["reason"] == "overlap"


async def test_a_kept_layout_that_will_not_slice_falls_back_to_arranging_and_says_so(eng, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "conflict_when_kept")
    e, rec = eng
    r = await e.adapt(cubes(tmp_path / "c.3mf", CORNERS), u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert arranges(rec) == ["0", "1"]
    assert r.layout["reason"] == "kept_failed" and r.layout["action"] == "arranged"
    assert any("could not be sliced as placed" in w for w in r.warnings)


async def test_a_failure_that_is_not_about_layout_is_not_retried(eng, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_ORCA_MODE", "invalid_setting")
    e, rec = eng
    r = await e.adapt(cubes(tmp_path / "c.3mf", CORNERS), u1(), workdir=tmp_path / "w")
    assert r.status == "failed" and arranges(rec) == ["0"]


async def test_a_multi_plate_file_that_fails_is_not_retried_with_arrange(eng, tmp_path, monkeypatch):
    """Arrange folds plates into one (measured), which would skip the multi-plate refusal and report `ready` for a
    file whose plates were merged. A multi-plate failure is reported as a failure.
    MUTATION: drop the `verdict.reason != "multi_plate"` test in AdaptEngine._adapt; this then retries and passes."""
    monkeypatch.setenv("FAKE_ORCA_MODE", "conflict_when_kept")
    e, rec = eng
    r = await e.adapt(cubes(tmp_path / "c.3mf", CORNERS, plates=2), u1(), workdir=tmp_path / "w")
    assert r.status == "failed", (r.status, r.reason)
    assert arranges(rec) == ["0"], "a multi-plate file must never be sliced with arrange on"


async def test_a_u1_profile_with_no_purifier_anchor_says_so_in_the_adapt_answer_the_app_reads(tmp_path, monkeypatch):
    """The fake U1 now carries Snapmaker's anchors, so the adapt tests no longer see this warning. It is still correct
    behaviour and it must reach the customer: the app shows `warnings` on the adapt answer. This pins it on the old,
    anchorless fake, in the serialised answer rather than in the function.
    MUTATION: drop `notes.append(vendor_tuning.UNPLACED_WARNING)` from `build_preset_files`."""
    from printerpilot_hub.slicer import vendor_tuning
    svc = make_service(tmp_path, monkeypatch)[0]
    mfile = tmp_path / "profiles" / "Snapmaker" / "machine" / "Snapmaker U1 (0.4 nozzle).json"
    j = json.loads(mfile.read_text())
    j["machine_start_gcode"] = "U1_START_GCODE\nPRINT_START"
    mfile.write_text(json.dumps(j))
    r = await E.AdaptEngine(svc, poll_s=0.01).adapt(cubes(tmp_path / "c.3mf", CORNERS), u1(), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    answer = r.to_dict()
    assert vendor_tuning.UNPLACED_WARNING in answer["warnings"], answer["warnings"]
    assert "fans will be off" in " ".join(answer["warnings"])


async def test_a_refused_setting_is_named_in_the_sentence_the_customer_sees(eng, tmp_path, monkeypatch):
    """The generic invalid_setting message says Orca's own words 'are attached'; the adapt answer did not carry them, so a
    customer could not tell WHICH setting. The fake Orca refuses `layer_height`, as the real one does for a value out of range.
    MUTATION: remove the `invalid_setting` branch in AdaptEngine._adapt; this then lacks the setting's name."""
    monkeypatch.setenv("FAKE_ORCA_MODE", "invalid_setting")
    e, rec = eng
    r = await e.adapt(cubes(tmp_path / "c.3mf", CORNERS), u1(), workdir=tmp_path / "w")
    assert r.status == "failed"
    assert "layer_height: invalid value -1.000000" in r.headline, r.headline
    assert "Param values in 3mf/config error" not in r.headline, "the machine prefix should not reach the customer"
    assert "attached" not in r.headline, r.headline
