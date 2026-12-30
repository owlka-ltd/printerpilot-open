"""Variables and links through the service against the REAL kernel: one number changes the built part (M4-1)."""
import copy

import pytest

from printerpilot_hub.cad.service import CadError, CadService

import cad_helpers as H
from cad_helpers import A1_BED

H.require_kernel(module_level=True)

ENTRY = {"id": "a1", "name": "A1", "family": "bambu", "brand": "bambu", "model": "a1", "shape": "bedslinger"}

# A tray whose size follows width/depth, a base plate drawn as a sketch whose width is half of it, and an M3 hole placed
# a fixed distance in from the right wall by a formula.
BOX = {
    "schema": 1, "name": "Parametric box",
    "variables": [{"name": "wall", "value": 2}, {"name": "width", "value": 60}, {"name": "depth", "value": 40}],
    "links": {"box.wall": "wall", "box.size.0": "width", "box.size.1": "depth",
              "plate.sketch.d1": "width/2", "plate.at.2": "-3",
              "m3.offset.0": "width/2 - wall - 6"},
    "ops": [{"id": "box", "op": "tray", "size": [1, 1, 20], "wall": 9, "floor": 2},
            {"id": "plate", "op": "extrude", "height": 3},
            {"id": "m3", "op": "hole", "size": "M3", "face": "front", "offset": [0, 2]}],
}


@pytest.fixture
async def svc(tmp_path):
    s = CadService(tmp_path / "cad", H.kernel(), bed_lookup=lambda e: (A1_BED, None))
    yield s
    await s.close()


async def test_changing_width_changes_the_built_tray_the_sketch_and_the_volume(svc):
    """MUTATION: skip _apply_links in schema.parse and the tray is refused as 1 x 1 mm, so nothing builds."""
    first = await svc.create_design({"part": BOX}, ENTRY)
    assert first["dimensions_mm"][0] == 60.0 and first["dimensions_mm"][1] == 40.0
    assert {v["name"]: v["value"] for v in first["variables"]} == {"wall": 2, "width": 60, "depth": 40}
    assert all(v["problem"] is None and v["formula"] is None for v in first["variables"])
    wider = await svc.revise(first["design"], {"change": {"type": "set", "values": {"var.width": 90}}}, ENTRY)
    assert wider["dimensions_mm"][0] == 90.0
    assert wider["volume_cm3"] > first["volume_cm3"]
    part = wider["part"]
    assert part["ops"][0]["size"][0] == 90.0 and part["links"] == BOX["links"]
    assert next(c for c in part["ops"][1]["sketch"]["constraints"] if c["id"] == "d1")["value"] == 45.0
    assert part["ops"][2]["offset"][0] == 37.0


async def test_an_old_app_edit_of_a_linked_number_survives_and_the_history_says_the_link_was_dropped(svc):
    first = await svc.create_design({"part": BOX}, ENTRY)
    out = await svc.revise(first["design"], {"change": {"type": "set", "values": {"box.wall": 3}}}, ENTRY)
    assert out["part"]["ops"][0]["wall"] == 3.0 and "box.wall" not in out["part"]["links"]
    assert "The wall thickness of 'box' no longer follows 'wall'." in out["intent"]
    out = await svc.revise(first["design"], {"change": {"type": "set", "values": {"box.size.0": 70}},
                                             "intent": "Made it wider."}, ENTRY)
    assert out["intent"].startswith("Made it wider.") and "no longer follows 'width'" in out["intent"]


async def test_a_refusal_carries_the_variable_at_fault(svc):
    bad = copy.deepcopy(BOX)
    bad["variables"][0]["value"] = 0.2
    with pytest.raises(CadError) as e:
        await svc.create_design({"part": bad}, ENTRY)
    assert "(from 'wall' = 0.2)" in e.value.reason
    view = {v["name"]: v for v in e.value.extra["variables"]}
    assert view["wall"]["problem"] and view["width"]["problem"] is None


async def test_the_live_preview_reports_the_variables(svc):
    _, info = await svc.preview_part(BOX)
    assert {v["name"] for v in info["variables"]} == {"wall", "width", "depth"}
    assert info["size_mm"][0] == pytest.approx(60.0, abs=0.01)
