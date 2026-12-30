""""How full is this reel?"

A reel set ON THE PRINTER (untagged Bambu tray, U1 head, Klipper printer) gets no forecast until the user taps how full it is;
nothing is guessed. The tap adopts the slot with fraction x the reel size, and the counted-reel forecast takes over. A different
reel later reported in that slot takes the tapped reel out silently and the slot asks again. No test here talks to a real
printer. Each test names the MUTATION that must make it fail.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from printerpilot_hub import reel_forecast as rf
from printerpilot_hub.drivers import bambu
from printerpilot_hub.filament import FilamentError

from filament_helpers import Rig
from test_filament_server import hub  # noqa: F401 - the real app, wired to a fake printer
from test_reel_forecast import NOW, live

CHOICES = [{"fraction": 1.0, "label": "Full"}, {"fraction": 0.75, "label": "¾"},
           {"fraction": 0.5, "label": "½"}, {"fraction": 0.25, "label": "¼"}]
FIX = Path(__file__).parent / "fixtures"


def untagged_bambu(slot=512, **kw):
    """The live shape of an untagged AMS tray today: material and colour, no level."""
    return {"slot": slot, "label": "AMS 1, slot 1", "tool": 0, "ams_unit": 0, "ams_tray": 0, "type": "PLA",
            "name": "PLA", "colour_hex": "#F7D959", "brand": None, "spool_id": None, "remaining_pct": None,
            "remaining_known": False, "active": False, "tray_weight_g": None, **kw}


def u1_head(slot=1, **kw):
    return {"slot": slot, "tool": slot, "label": f"Head {slot + 1}", "type": "PETG", "name": "Snapmaker PETG",
            "colour_hex": "#FF0000", "brand": "Snapmaker", "spool_id": None, "remaining_pct": None, "active": False,
            "colour_settable": True, "colour_not_settable_why": None, **kw}


async def row_of(rig, slot, p=None):
    view = await rig.svc.printer_view(rig.pid, p or {"id": rig.pid, "materials": rig.materials})
    return next(r for r in view["slots"] if r["slot"] == slot)


# ------------------------------------------------------------------------------------------------ fullness_ask
@pytest.mark.parametrize("mat", [
    untagged_bambu(),
    # An untagged tray reports a made-up percentage the printer did not read: still not a level.
    untagged_bambu(remaining_pct=100, remaining_known=False),
    u1_head(512),
], ids=["untagged-bambu", "untagged-bambu-made-up-pct", "u1-head"])
async def test_a_reel_the_printer_reports_but_does_not_measure_asks_how_full(tmp_path, mat):
    """MUTATION: drop `fullness_ask` from the row, or treat `remaining_known: false` as a level."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [mat]
    r = await row_of(rig, 512)
    assert r["fullness_ask"] is True and r["fullness_choices"] == CHOICES
    assert r["forecast"] is None and r["reel"] is None


async def test_a_tagged_bambu_reel_with_a_percentage_is_never_asked(tmp_path):
    """MUTATION: ask whenever there is no hub reel, ignoring the printer's own level."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [untagged_bambu(remaining_pct=62, remaining_known=True, spool_id="UUID-1")]
    r = await row_of(rig, 512)
    assert r["fullness_ask"] is False and r["fullness_choices"] is None


async def test_a_printer_that_reports_nothing_is_never_asked(tmp_path):
    """An SV08 Max names no slots: the one synthetic row has nothing to ask about. Nor does a failed read."""
    rig = Rig(tmp_path, pid="sv08")
    rig.materials = []
    view = await rig.svc.printer_view("sv08", {"id": "sv08", "materials": []})
    assert [(s["fullness_ask"], s["fullness_choices"]) for s in view["slots"]] == [(False, None)]
    view = await rig.svc.printer_view("sv08", None)
    assert all(s["fullness_ask"] is False for s in view["slots"])


async def test_a_slot_that_already_has_a_reel_is_not_asked(tmp_path):
    """MUTATION: ignore the assignment in `fullness_ask`."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [untagged_bambu()]
    rig.svc.create_reel({"material": "PLA", "printer_id": "a1", "slot": 512}, rig.materials[0])
    r = await row_of(rig, 512)
    assert r["reel"] is not None and r["fullness_ask"] is False and r["fullness_choices"] is None


# ------------------------------------------------------------------------------------------------ the PUT
@pytest.mark.parametrize("fraction,grams", [(1.0, 1000.0), (0.75, 750.0), (0.5, 500.0), (0.25, 250.0), (1, 1000.0)])
async def test_each_fraction_starts_counting_that_much_of_a_kilo(hub, fraction, grams):  # noqa: F811
    """The fake U1 head reports PETG, no level and no reel size: 1000 g, said to be assumed. MUTATION: drop the
    `* fraction`, or let the route answer the reel instead of the slot row."""
    r = await hub.put("/v1/printers/u1/filament/0/fullness", json={"fraction": fraction}, headers=hub.h)
    assert r.status == 200, await r.text()
    row = await r.json()
    assert row["slot"] == 0 and row["fullness_ask"] is False and row["fullness_choices"] is None
    assert row["loaded"]["type"] == "PETG" and row["reel"]["material"] == "PETG"
    assert row["reel"]["colour_hex"] == "#FCEF01" and row["reel"]["brand"] == "Generic"
    assert row["reel"]["remaining"]["grams"] == grams and row["reel"]["start_weight_g"] == 1000.0
    assert row["reel"]["start_weight_source"].startswith("assumed")
    assert row["reel"]["confidence"] == "label" and "your estimate" in row["reel"]["confidence_text"]
    # the GET now says the same
    pv = await (await hub.get("/v1/printers/u1/filament", headers=hub.h)).json()
    assert pv["slots"][0] == row


async def test_the_reel_size_the_printer_reports_is_the_full_weight(tmp_path):
    """A Bambu tray with `tray_weight` 500, at half: 250 g. MUTATION: always use 1000 g."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [untagged_bambu(tray_weight_g=500.0, remaining_pct=0, remaining_known=False)]
    row = await rig.svc.set_fullness("a1", 512, 0.5)
    assert row["reel"]["remaining"]["grams"] == 250.0 and row["reel"]["start_weight_g"] == 500.0
    assert row["reel"]["source"] == "hub_count", "a made-up tray percentage must not make it a printer-level reel"
    assert rig.store.reel(row["reel"]["id"])["source"] == "printer_fullness"


def test_the_bambu_driver_reports_tray_weight_and_treats_zero_as_unsaid():
    """The user's captured A1: trays with tray_weight "0" and one with "1000". MUTATION: drop `tray_weight_g` from materials, or
    pass "0" through as a reel of nothing."""
    st = copy.deepcopy(json.loads((FIX / "bambu_a1.json").read_text())["print"])
    trays = [t for u in st["ams"]["ams"] for t in u["tray"] if t.get("tray_type")]
    mats = bambu.parse_status(st, printer_id="a1", model="A1")["materials"]
    by_slot = {m["slot"]: m for m in mats}
    seen = {by_slot[int(t["id"])]["tray_weight_g"] for t in trays}
    assert seen == {None, 1000.0}


@pytest.mark.parametrize("body", [{"fraction": 0.6}, {"fraction": "0.5"}, {"fraction": True}, {"fraction": None},
                                  {}, {"fraction": 0}])
async def test_a_fraction_that_is_not_a_choice_is_refused_in_words(hub, body):  # noqa: F811
    r = await hub.put("/v1/printers/u1/filament/0/fullness", json=body, headers=hub.h)
    j = await r.json()
    assert r.status == 422 and j["reason"] and j["fix"]
    assert hub.ctx.filament.store.read()["reels"] == []


async def test_refusals_nothing_loaded_already_a_reel_unreadable_and_no_such_printer(hub):  # noqa: F811
    """MUTATION: remove any one refusal in `set_fullness` and its case answers 200 (or 500)."""
    # nothing loaded in slot 3
    r = await hub.put("/v1/printers/u1/filament/3/fullness", json={"fraction": 1.0}, headers=hub.h)
    j = await r.json()
    assert r.status == 409 and "does not report a reel" in j["reason"] and j["fix"]
    # a reel is already counted in slot 0
    assert (await hub.put("/v1/printers/u1/filament/0/fullness", json={"fraction": 1.0}, headers=hub.h)).status == 200
    r = await hub.put("/v1/printers/u1/filament/0/fullness", json={"fraction": 0.5}, headers=hub.h)
    j = await r.json()
    assert r.status == 409 and "already keeping count" in j["reason"] and j["fix"]
    assert len(hub.ctx.filament.store.read()["reels"]) == 1
    # the printer cannot be read
    hub.drv.state = "offline"
    r = await hub.put("/v1/printers/u1/filament/1/fullness", json={"fraction": 1.0}, headers=hub.h)
    j = await r.json()
    assert r.status == 409 and "cannot read this printer" in j["reason"] and j["fix"]
    # no such printer
    r = await hub.put("/v1/printers/nope/filament/0/fullness", json={"fraction": 1.0}, headers=hub.h)
    assert r.status == 404


async def test_a_printer_that_already_reports_the_level_is_refused(tmp_path):
    """MUTATION: drop the `_reports_remaining` refusal and a tagged reel is counted down from a tap."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [untagged_bambu(remaining_pct=62, remaining_known=True)]
    with pytest.raises(FilamentError) as e:
        await rig.svc.set_fullness("a1", 512, 1.0)
    assert e.value.status == 409 and e.value.fix


async def test_an_unreadable_printer_is_refused_in_words(tmp_path):
    rig = Rig(tmp_path)

    async def boom(pid):
        raise OSError("down")
    rig.svc._live = boom
    with pytest.raises(FilamentError) as e:
        await rig.svc.set_fullness("u1", 0, 1.0)
    assert e.value.status == 409 and "cannot read" in e.value.reason


# ------------------------------------------------------------------------------------------------ forecast
async def test_a_forecast_appears_after_the_tap_on_the_counted_basis(tmp_path):
    """A U1 head printing a file that needs 100 m of PETG (305.47 g). Before the tap: no forecast. Tap ¼ (250 g): at
    20% the print has used 61.09 g, 188.9 g left for 244.4 g more, so it will run out, from the counted weight.
    MUTATION: make the tapped reel a printer-level reel, or skip the adopt."""
    rig = Rig(tmp_path)
    rig.svc._now = lambda: NOW
    rig.materials = [u1_head(1)]
    rig.drv.estimates["two.gcode"] = {"total_mm": 100000.0, "weight_g": None, "per_filament_mm": [100000.0]}
    p = live(rig.materials, tools=(1,))
    before = await row_of(rig, 1, p)
    assert before["forecast"] is None and before["fullness_ask"] is True
    row = await rig.svc.set_fullness("u1", 1, 0.25)
    assert row["reel"]["remaining"]["grams"] == 250.0
    after = await row_of(rig, 1, live(rig.materials, tools=(1,)))
    tp = after["forecast"]["this_print"]
    assert tp["basis"] == rf.BASIS_COUNTED and tp["verdict"] == "will_run_out"
    assert after["fullness_ask"] is False


# ------------------------------------------------------------------------------------------------ reel changes
async def test_a_new_reel_set_on_the_printer_clears_a_tapped_reel_back_to_asking(tmp_path):
    """The user changes the colour on the printer's screen: the tapped reel is taken out with NO question and the slot asks how
    full the new one is. MUTATION: drop the FULLNESS_SOURCE branch in `_check_slots` and a question appears."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [untagged_bambu()]
    row = await rig.svc.set_fullness("a1", 512, 0.75)
    rid = row["reel"]["id"]
    rig.materials = [untagged_bambu(colour_hex="#000000")]
    await rig.svc.observe({**rig.status("idle"), "id": "a1"})
    assert rig.svc.questions() == []
    r = rig.store.reel(rid)
    assert r["state"] == "retired" and r["question"] is None
    assert rig.store.read()["assignments"].get("a1", {}) == {}
    again = await row_of(rig, 512)
    assert again["fullness_ask"] is True and again["reel"] is None


async def test_a_different_material_also_clears_it_and_the_same_reel_back_carries_on(tmp_path):
    """Emptied then the same reel loaded again: still counting, no question. Then PETG where it was PLA: cleared."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [untagged_bambu()]
    rid = (await rig.svc.set_fullness("a1", 512, 1.0))["reel"]["id"]
    rig.materials = []
    await rig.svc.observe({**rig.status("idle"), "id": "a1"})
    rig.materials = [untagged_bambu()]
    await rig.svc.observe({**rig.status("idle"), "id": "a1"})
    assert rig.svc.questions() == [] and rig.store.reel(rid)["state"] == "active"
    assert rig.store.reel(rid)["removed_at"] is None
    assert (await row_of(rig, 512))["reel"]["id"] == rid
    rig.materials = [untagged_bambu(type="PETG", name="PETG")]
    await rig.svc.observe({**rig.status("idle"), "id": "a1"})
    assert rig.svc.questions() == [] and rig.store.reel(rid)["state"] == "retired"
    assert (await row_of(rig, 512))["fullness_ask"] is True


async def test_a_reel_added_by_hand_still_gets_its_question(tmp_path):
    """The same colour change on a hand-added reel keeps today's flow. MUTATION: apply the silent clear to every reel."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [untagged_bambu()]
    v = await rig.svc.adopt("a1", 512)
    rig.materials = [untagged_bambu(colour_hex="#000000")]
    await rig.svc.observe({**rig.status("idle"), "id": "a1"})
    qs = rig.svc.questions()
    assert [q["kind"] for q in qs] == ["reel_changed"] and qs[0]["reel_id"] == v["id"]
    assert rig.store.reel(v["id"])["state"] == "active"
    row = await row_of(rig, 512)
    assert row["reel"]["id"] == v["id"] and row["fullness_ask"] is False


async def test_nothing_is_sent_to_the_printer(hub):  # noqa: F811
    """Hub bookkeeping only. MUTATION: route the tap through the executor or a driver write."""
    before = list(hub.drv.sent)
    assert (await hub.put("/v1/printers/u1/filament/0/fullness", json={"fraction": 0.5}, headers=hub.h)).status == 200
    assert hub.drv.sent == before
