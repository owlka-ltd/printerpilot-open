"""Filament reels: how much is left on a reel, and will this print finish on it.

THE RULES THESE TESTS PIN (each test names the MUTATION that must make it fail):
  * a reel is drawn down by what the printer says each print used, converted with THAT REEL's density;
  * every figure says what it is (label / weighed / counted / printer-reported / unknown / empty);
  * a reel change we were not told about is ASKED about, never silently reset, and prints in the meantime are held;
  * a runout is recorded as a fact and the reel is empty, not left showing grams forever;
  * "will it fit" warns, with the density used, and never claims a precision the reel does not have.
All expected numbers were computed by hand from the cross-section of 1.75 mm filament (pi * 0.0875 cm squared) and the
density, NOT by calling the code under test.
"""
import json

import pytest

from printerpilot_hub.filament import (FilamentError, FilamentService, FilamentStore, grams_per_mm,
                                       normalise_material, reel_numbers)

from filament_helpers import BEFORE, T0, USED_MM, Rig, iso_at, job, spool
from platform_marks import assert_private


async def fresh(rig: Rig, material="PETG", **kw):
    """A new 1 kg reel in slot 0, in one step. The printer is made to report that material in slot 0 unless it is
    already reporting it (a test that set up a spool tag keeps it)."""
    if not any(m["slot"] == 0 and m["type"] == material for m in rig.materials):
        rig.materials = [rig.mat(0, material)] + [m for m in rig.materials if m["slot"] != 0]
    return rig.svc.create_reel({"material": material, "colour": "Yellow", "printer_id": rig.pid, "slot": 0, **kw},
                               rig.materials[0])


# ---------------------------------------------------------------------------------------------------- the headline
async def test_fresh_reel_three_prints_remaining_is_right_in_grams_and_metres(tmp_path):
    """THE test the user's brief asked for first. A fresh 1 kg PETG reel, the three real U1 prints (78.22, 80.53, 78.22
    m). By hand: PETG is 3.0547 g/m, so 236.96 m is 723.86 g, leaving 276.14 g = 90.4 m.

    MUTATION: in `_settle_one` replace `r["density_g_cm3"]` with 1.24 (the old global PLA constant): grams come out
    as 706.8 used / 293.2 left and this fails."""
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0, "PETG")]
    r = await fresh(rig, "PETG")
    assert r["remaining"]["grams"] == 1000.0 and r["confidence"] == "label"
    for i, mm in enumerate(USED_MM):
        await rig.print_job(job(f"F{i}", T0 + i * 40000, mm))
    v = rig.svc.reel_view(r["id"])
    assert v["remaining"]["grams"] == pytest.approx(276.14, abs=0.05)
    assert v["remaining"]["metres"] == pytest.approx(90.4, abs=0.05)
    assert v["prints_counted"] == 3 and v["confidence"] == "counted"
    assert v["density_g_cm3"] == 1.27 and "typical for PETG" in v["density_source"]
    assert v["grams_per_metre"] == pytest.approx(3.0547, abs=0.001)


async def test_density_is_the_reels_not_a_global_pla_constant(tmp_path):
    """Same three prints on PLA and ABS reels. By hand: PLA 1.24 -> 293.24 g / 98.32 m left; ABS 1.04 -> 407.23 g /
    162.8 m left. MUTATION: hard-code 1.24 in `FilamentService._build_reel`: the ABS figure is wrong."""
    for material, grams, metres in (("PLA", 293.24, 98.32), ("ABS", 407.23, 162.8)):
        rig = Rig(tmp_path / material.lower())
        rig.materials = [rig.mat(0, material)]
        r = await fresh(rig, material)
        for i, mm in enumerate(USED_MM):
            await rig.print_job(job(f"F{i}", T0 + i * 40000, mm))
        v = rig.svc.reel_view(r["id"])
        assert v["remaining"]["grams"] == pytest.approx(grams, abs=0.05), material
        assert v["remaining"]["metres"] == pytest.approx(metres, abs=0.05), material


def test_grams_per_mm_matches_the_hand_calculation():
    assert grams_per_mm(1.75, 1.27) * 1000 == pytest.approx(3.0547, abs=0.0001)
    assert grams_per_mm(2.85, 1.24) > 2.5 * grams_per_mm(1.75, 1.24), "a thicker filament weighs more per mm"


def test_material_names_are_recognised_loosely_but_unknown_ones_are_refused(tmp_path):
    assert normalise_material("pla") == "PLA" and normalise_material("PETG-CF") == "PETG"
    assert normalise_material("Snapmaker PLA") is None, "the first word decides; a brand first is not a material"
    svc = FilamentService(FilamentStore(tmp_path / "f.json"), lambda p: None)
    with pytest.raises(FilamentError) as e:
        svc.create_reel({"material": "Wood-fill"})
    assert e.value.status == 422 and "density" in e.value.fix
    ok = svc.create_reel({"material": "Wood-fill", "density_g_cm3": 1.15})
    assert ok["density_g_cm3"] == 1.15 and ok["density_source"] == "given by you"


# ---------------------------------------------------------------------------------------------------- counting rules
async def test_a_job_is_settled_once_however_often_we_look(tmp_path):
    """MUTATION: drop the `key in doc["settled"]` check in `_settle_in`: the second settle doubles the draw."""
    rig = Rig(tmp_path)
    r = await fresh(rig)
    await rig.print_job(job("F0", T0, USED_MM[0]))
    for _ in range(3):
        await rig.svc.settle(rig.pid)
    assert rig.svc.reel_view(r["id"])["prints_counted"] == 1


async def test_a_print_that_began_before_the_reel_was_in_the_printer_is_not_counted(tmp_path):
    """The reel exists from last week (set up unassigned) but goes into the printer AFTER the print started.
    MUTATION: drop the `started >= assignment time` filter in `_settle_in`: a print from before the reel was in is
    charged to it."""
    rig = Rig(tmp_path)
    r = rig.svc.create_reel({"material": "PLA"})                # exists, in a drawer
    rig.now = iso_at(T0 + 1000)                                  # loaded into the printer after the print began
    await rig.svc.assign(rig.pid, 0, r["id"])
    await rig.print_job(job("F0", T0, USED_MM[0]))
    v = rig.svc.reel_view(r["id"])
    assert v["prints_counted"] == 0 and v["remaining"]["grams"] == 1000.0


async def test_a_cancelled_print_still_used_filament(tmp_path):
    """Klipper's count is what was actually pushed, so a failed print draws down too.
    MUTATION: skip draws whose status is not `completed`."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    await rig.print_job(job("F0", T0, 20000.0, status="cancelled"), end="cancelled")
    v = rig.svc.reel_view(r["id"])
    assert v["prints_counted"] == 1 and v["used_since_set_g"] == pytest.approx(59.65, abs=0.06)


async def test_a_printer_that_gave_no_figure_does_not_draw_down_by_zero(tmp_path):
    """"Not known" is not zero. MUTATION: `or 0` the filament figure: the reel counts a print as free."""
    rig = Rig(tmp_path)
    r = await fresh(rig)
    await rig.print_job(job("F0", T0, None))
    assert rig.svc.reel_view(r["id"])["prints_counted"] == 0


async def test_a_printer_with_no_filament_history_is_skipped_not_an_error(tmp_path):
    rig = Rig(tmp_path, history=False)
    r = await fresh(rig)
    await rig.print_job(job("F0", T0, USED_MM[0]))
    assert rig.svc.reel_view(r["id"])["prints_counted"] == 0
    assert rig.svc.reel_view(r["id"])["remaining"]["grams"] == 1000.0


# ---------------------------------------------------------------------------------------------------- honesty
async def test_each_figure_says_what_it_is(tmp_path):
    """label -> counted after a print -> weighed after a weigh-in. MUTATION: return "weighed" for every reel."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    assert r["confidence"] == "label" and r["remaining"]["margin_g"] == pytest.approx(30.0)
    assert "not a measurement" in r["confidence_text"]
    await rig.print_job(job("F0", T0, USED_MM[0]))
    c = rig.svc.reel_view(r["id"])
    assert c["confidence"] == "counted" and c["remaining"]["margin_g"] > 30.0, "error accumulates with each print"
    rig.now = iso_at(T0 + 10 ** 6)                   # he weighs it later, off the printer
    w = rig.svc.weigh(r["id"], {"remaining_g": 600})
    assert w["confidence"] == "weighed" and w["remaining"]["grams"] == 600 and w["remaining"]["margin_g"] == 5.0
    assert w["prints_counted"] == 0, "prints before a weigh-in are already inside the weight"


async def test_margin_grows_with_every_counted_print(tmp_path):
    rig = Rig(tmp_path)
    r = await fresh(rig)
    margins = []
    for i, mm in enumerate(USED_MM):
        await rig.print_job(job(f"F{i}", T0 + i * 40000, mm))
        margins.append(rig.svc.reel_view(r["id"])["remaining"]["margin_g"])
    assert margins == sorted(margins) and len(set(margins)) == 3
    assert "Assumed margins, not measured" in rig.svc.reel_view(r["id"])["margin_basis"]


async def test_weighing_the_whole_reel_needs_the_spool_weight(tmp_path):
    rig = Rig(tmp_path)
    with pytest.raises(FilamentError) as e:
        rig.svc.create_reel({"material": "PLA", "gross_weight_g": 640})
    assert "spool" in e.value.reason
    ok = rig.svc.create_reel({"material": "PLA", "gross_weight_g": 640, "spool_weight_g": 240})
    assert ok["remaining"]["grams"] == 400 and ok["confidence"] == "weighed"


def test_impossible_weights_are_refused(tmp_path):
    svc = FilamentService(FilamentStore(tmp_path / "f.json"), lambda p: None)
    for bad in ({"start_weight_g": "heavy"}, {"start_weight_g": -5}, {"start_weight_g": float("nan")},
                {"remaining_g": 2500}, {"gross_weight_g": 100, "spool_weight_g": 200}):
        with pytest.raises(FilamentError):
            svc.create_reel({"material": "PLA", **bad})


async def test_a_count_that_goes_negative_shows_unknown_not_zero_and_not_a_guess(tmp_path):
    """MUTATION: clamp `raw` to 0 without raising the question: the reel claims "0 g, counted"."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA", start_weight_g=100)
    await rig.print_job(job("F0", T0, USED_MM[0]))           # 233 g off a 100 g reel
    v = rig.svc.reel_view(r["id"])
    assert v["remaining"] is None and v["confidence"] == "unknown"
    assert v["question"]["kind"] == "count_negative" and v["last_estimate_g"] == 0.0
    rig.now = iso_at(T0 + 10 ** 6)
    assert rig.svc.weigh(r["id"], {"remaining_g": 80})["confidence"] == "weighed"


# ---------------------------------------------------------------------------------------------------- reel changes
async def test_a_different_material_in_the_slot_is_asked_about_not_silently_reset(tmp_path):
    """MUTATION: remove the material comparison in `_check_slots`: no question appears."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    await rig.svc.observe(rig.status("idle"))
    assert rig.svc.reel_view(r["id"])["question"] is None, "nothing changed, nothing to ask"
    rig.materials = [rig.mat(0, "PETG")]
    await rig.svc.observe(rig.status("idle"))
    v = rig.svc.reel_view(r["id"])
    assert v["confidence"] == "unknown" and v["remaining"] is None
    assert v["question"]["kind"] == "reel_changed" and "PETG" in v["question"]["text"]
    assert v["last_estimate_g"] == 1000.0, "the last figure is shown as an estimate, not erased"
    assert [q["kind"] for q in rig.svc.questions()] == ["reel_changed"]


async def test_prints_while_a_question_is_open_are_held_then_counted_if_it_was_the_same_reel(tmp_path):
    """MUTATION: set `"state": "applied"` unconditionally in `_settle_one`: the held print is counted at once and
    the first assertion fails (a swapped reel would be charged for prints it never ran)."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    rig.materials = [rig.mat(0, "PETG")]
    await rig.svc.observe(rig.status("idle"))
    await rig.print_job(job("F0", T0 + 5000, USED_MM[0]))
    v = rig.svc.reel_view(r["id"])
    assert v["prints_held"] == 1 and v["prints_counted"] == 0
    a = await rig.svc.answer(r["id"], {"answer": "same_reel"})
    assert a["question"] is None and a["prints_counted"] == 1 and a["prints_held"] == 0
    assert a["remaining"]["grams"] == pytest.approx(1000 - 233.2, abs=0.5)


async def test_answering_replaced_retires_the_old_reel_and_starts_the_new_one_fresh(tmp_path):
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    rig.materials = [rig.mat(0, "PETG")]
    await rig.svc.observe(rig.status("idle"))
    await rig.print_job(job("F0", T0 + 5000, USED_MM[0]))
    a = await rig.svc.answer(r["id"], {"answer": "replaced", "new_reel": {"material": "PETG", "colour": "Blue"}})
    assert a["state"] == "retired"
    new = [x for x in rig.svc.overview()["reels"]][0]
    assert new["material"] == "PETG" and new["assigned"]["slot"] == 0
    assert new["prints_counted"] == 0 and new["remaining"]["grams"] == 1000.0, \
        "prints held while we did not know are NOT charged to the new reel"


async def test_a_slot_emptied_and_refilled_asks_whether_it_is_the_same_reel(tmp_path):
    """The printer saying the slot is empty and then full again is the only signal a hand-swap leaves when the new
    reel looks identical. MUTATION: drop the `removed_at` handling in `_check_slots`."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PETG")
    await rig.svc.observe(rig.status("idle"))
    await rig.svc.observe(rig.status("idle", mats=[]))
    assert rig.svc.reel_view(r["id"])["question"] is None, "an empty slot alone is not a question yet"
    await rig.svc.observe(rig.status("idle"))
    assert "emptied and then loaded again" in rig.svc.reel_view(r["id"])["question"]["text"]


async def test_a_different_spool_tag_is_a_change(tmp_path):
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0, "PLA", spool_id="AAAA")]
    r = await fresh(rig, "PLA")
    assert rig.store.reel(r["id"])["spool_id"] == "AAAA", "the printer's own tag is recorded when it is known"
    rig.materials = [rig.mat(0, "PLA", spool_id="BBBB")]
    await rig.svc.observe(rig.status("idle"))
    assert "different one" in rig.svc.reel_view(r["id"])["question"]["text"]


async def test_weighing_clears_a_question_because_it_is_a_measurement(tmp_path):
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    rig.materials = [rig.mat(0, "PETG")]
    await rig.svc.observe(rig.status("idle"))
    w = rig.svc.weigh(r["id"], {"remaining_g": 420})
    assert w["question"] is None and w["remaining"]["grams"] == 420 and w["confidence"] == "weighed"


# ---------------------------------------------------------------------------------------------------- runout
async def test_runout_marks_the_reel_empty_and_says_how_wrong_the_count_was(tmp_path):
    """THE 40 g FOREVER BUG. Klipper pauses with a runout message; the print is then cancelled. The reel was
    counted at ~763 g (wrong: it was empty), so the record must say empty, 0 g, and what we had thought.
    MUTATION: delete the runout branch of `_settle_one`: the reel keeps showing ~763 g."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    await rig.print_job(job("F0", T0, USED_MM[0]))                                  # 233 g gone, ~767 left
    alert = {"id": "print-message", "at": iso_at(T0 + 90000), "level": "info", "text": "Filament runout detected"}
    j = job("F1", T0 + 90000, 3000.0, status="cancelled")
    await rig.svc.observe(rig.status("printing", "owl.gcode", T0 + 90000, alerts=[alert],
                                     mats=[rig.mat(0, "PLA", active=True)]))
    rig.drv.jobs.append(j)
    await rig.svc.observe(rig.status("cancelled", "owl.gcode", T0 + 90000))
    await rig.drain()
    v = rig.svc.reel_view(r["id"])
    assert v["state"] == "empty" and v["remaining"]["grams"] == 0.0 and v["confidence"] == "empty"
    assert v["runout"]["kind"] == "printer_runout" and v["runout"]["we_thought_g"] == pytest.approx(766.8, abs=0.5)
    assert v["assigned"] is None, "an empty reel is out of the slot"
    q = rig.svc.questions()
    assert [x["kind"] for x in q] == ["runout_needs_reel"] and q[0]["slot"] == 0


async def test_an_unrelated_message_is_not_a_runout(tmp_path):
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    alert = {"id": "print-message", "at": iso_at(T0), "level": "info", "text": "Layer 12 of 172"}
    await rig.print_job(job("F0", T0, USED_MM[0]), alerts=[alert])
    assert rig.svc.reel_view(r["id"])["state"] == "active"


async def test_a_runout_then_a_new_reel_in_the_same_slot_starts_clean(tmp_path):
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    alert = {"id": "print-message", "at": iso_at(T0), "level": "error", "text": "Filament has run out"}
    await rig.print_job(job("F0", T0, 5000.0, status="error"), end="error", alerts=[alert])
    assert rig.svc.reel_view(r["id"])["state"] == "empty"
    new = rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 0}, rig.materials[0])
    assert new["remaining"]["grams"] == 1000.0 and rig.svc.questions() == []


# ---------------------------------------------------------------------------------------------------- attribution
async def test_a_print_we_did_not_watch_is_asked_about_never_guessed(tmp_path):
    """The hub was down for the whole print, so which slots it used is unknown. MUTATION: default `tools` to the
    only assigned slot: the print is silently charged to a reel that may not have been used."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    rig.drv.jobs.append(job("F0", T0 + 5000, USED_MM[0]))
    await rig.svc.settle(rig.pid)
    assert rig.svc.reel_view(r["id"])["prints_counted"] == 0
    q = rig.svc.questions()
    assert [x["kind"] for x in q] == ["unattributed_print"] and "did not see which slots" in q[0]["text"]
    rig.svc.resolve_unattributed(q[0]["key"], r["id"])
    v = rig.svc.reel_view(r["id"])
    assert v["prints_counted"] == 1 and rig.svc.questions() == []
    await rig.svc.settle(rig.pid)
    assert rig.svc.reel_view(r["id"])["prints_counted"] == 1, "answering does not let the next settle count it twice"


async def test_a_multi_filament_print_is_split_by_the_slicers_plan_and_labelled_assumed(tmp_path):
    """The real 00019A plan: two filaments, 74218.5 and 3890.88 mm, on tools 1 and 3. The printer used 78216.06 mm
    in all, so the split is 74218.5/78109.38 of it. By hand: 74319.87 mm -> 221.66 g and 3896.19 mm -> 11.62 g of PLA at
    1.24 g/cm3. The tool order is an ASSUMPTION and the margin says so. MUTATION: charge the whole total to tool 1."""
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(1, "PLA"), rig.mat(3, "PLA", "#012BF2")]
    a = rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 1}, rig.materials[0])
    b = rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 3}, rig.materials[1])
    await rig.print_job(job("FA", T0, 78216.06410012218, plan=[74218.5, 3890.88]), tools=(1, 3))
    va, vb = rig.svc.reel_view(a["id"]), rig.svc.reel_view(b["id"])
    assert va["used_since_set_g"] == pytest.approx(221.66, abs=0.05)
    assert vb["used_since_set_g"] == pytest.approx(11.62, abs=0.05)
    assert va["used_since_set_g"] + vb["used_since_set_g"] == pytest.approx(78216.06 * 2.9825e-3, abs=0.1)
    draw = rig.store.reel(a["id"])["draws"][0]
    assert draw["basis"] == "slicer_split_assumed_order"
    assert va["remaining"]["margin_g"] == pytest.approx(30 + 0.10 * draw["grams"], abs=0.05)


async def test_a_multi_tool_print_with_no_split_is_asked_about(tmp_path):
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(1, "PLA"), rig.mat(3, "PLA")]
    a = rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 1}, rig.materials[0])
    rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 3}, rig.materials[1])
    await rig.print_job(job("FA", T0, 78216.0, plan=None), tools=(1, 3))
    assert rig.svc.reel_view(a["id"])["prints_counted"] == 0
    assert rig.svc.questions()[0]["kind"] == "unattributed_print"


# ---------------------------------------------------------------------------------------------------- will it fit
async def test_fit_says_wont_fit_with_the_density_used_and_never_blocks(tmp_path):
    """A PLA reel weighed at 100 g (33.5 m) against the real 78.11 m / 236.7 g print. By hand 78109 mm of PLA is
    233.0 g at 1.24 g/cm3 (the slicer says 236.7 g: it assumes a denser PLA, so BOTH are reported).
    MUTATION: flip the `> hi` comparison in `_judge`."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA", remaining_g=100)
    rig.drv.estimates["owl.gcode"] = {"total_mm": 78109.38, "weight_g": 236.72, "per_filament_mm": [74218.5, 3890.88]}
    out = await rig.svc.fit(rig.pid, path="owl.gcode")
    assert out["verdict"] == "wont_fit" and "short" in out["headline"]
    rv = out["reels"][0]
    assert rv["need_g"] == pytest.approx(233.0, abs=0.1) and rv["density_g_cm3"] == 1.24
    assert "1.24 g/cm3" in rv["text"] and "typical for PLA" in rv["text"]
    assert out["never_blocks"] and out["needed"]["source"] == "the slicer's estimate for the file"


async def test_fit_fits_tight_and_wont_fit_follow_the_margins(tmp_path):
    """A weighed reel has +-5 g. Needs 100 m of PLA = 298.25 g, and the slicer's own figure is trusted to 1%.
    330 g -> fits. 305 g -> tight (it fits on the nominal figure but not at the low end of the margin).
    292 g -> tight (it does not fit on the nominal figure but might at the high end). 250 g -> wont_fit.
    MUTATION: ignore the reel's margin (compare `rem_g` alone): 305 reads as fits and 292 as wont_fit."""
    out = {}
    for left in (330, 305, 292, 250):
        rig = Rig(tmp_path / str(left))
        await fresh(rig, "PLA", remaining_g=left)
        out[left] = (await rig.svc.fit(rig.pid, need_mm=100000.0))["verdict"]
    assert out == {330: "fits", 305: "tight", 292: "tight", 250: "wont_fit"}


async def test_fit_will_not_pretend_when_the_reel_is_unknown(tmp_path):
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    rig.materials = [rig.mat(0, "PETG")]
    await rig.svc.observe(rig.status("idle"))
    out = await rig.svc.fit(rig.pid, need_mm=1000.0)
    assert out["verdict"] == "unknown" and "do not know" in out["headline"]


async def test_fit_asks_which_slots_when_there_are_several_reels(tmp_path):
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0), rig.mat(1)]
    rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 0}, rig.materials[0])
    rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 1}, rig.materials[1])
    assert (await rig.svc.fit(rig.pid, need_mm=1000.0))["verdict"] == "unknown"
    ok = await rig.svc.fit(rig.pid, need_mm=1000.0, tools=[1])
    assert ok["verdict"] == "fits" and ok["reels"][0]["slot"] == 1


async def test_a_reel_the_customer_calls_empty_leaves_the_slot_and_fit_says_so(tmp_path):
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    e = await rig.svc.answer(r["id"], {"answer": "empty"})
    assert e["state"] == "empty" and e["remaining"]["grams"] == 0.0 and e["assigned"] is None
    out = await rig.svc.fit(rig.pid, need_mm=10.0, tools=[0])
    assert out["verdict"] == "unknown" and "No reel is assigned to slot 0" in out["reels"][0]["text"]


async def test_fit_with_no_estimate_for_the_file_is_unknown_not_fits(tmp_path):
    rig = Rig(tmp_path)
    await fresh(rig, "PLA")
    assert (await rig.svc.fit(rig.pid, path="nothing.gcode"))["verdict"] == "unknown"
    rig.drv.estimates["x.gcode"] = {"total_mm": None, "weight_g": None, "per_filament_mm": None}
    assert (await rig.svc.fit(rig.pid, path="x.gcode"))["verdict"] == "unknown"


# ---------------------------------------------------------------------------------------------------- the printer knows
async def test_adopting_a_slot_uses_what_the_printer_already_reports(tmp_path):
    """A Bambu AMS tray: type, colour, RFID id, and the printer's own percentage. The customer retypes nothing.
    MUTATION: ignore `live` in `_build_reel`."""
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [rig.mat(2, "PETG", "#8D5AFF", spool_id="UUID-1", remaining_pct=62)]
    v = await rig.svc.adopt("a1", 2)
    assert v["material"] == "PETG" and v["colour_hex"] == "#8D5AFF" and v["assigned"]["slot"] == 2
    assert v["source"] == "printer" and v["confidence"] == "printer_reported"
    assert v["remaining"]["grams"] == pytest.approx(620.0) and "whole percent" in v["confidence_text"]
    assert rig.store.reel(v["id"])["spool_id"] == "UUID-1"


async def test_a_printer_reported_level_follows_the_printer(tmp_path):
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [rig.mat(2, "PETG", remaining_pct=62)]
    v = await rig.svc.adopt("a1", 2)
    rig.materials = [rig.mat(2, "PETG", remaining_pct=55)]
    await rig.svc.observe(rig.status("idle"))
    assert rig.svc.reel_view(v["id"])["remaining"]["grams"] == pytest.approx(550.0)


async def test_adopting_an_empty_slot_is_refused_in_words(tmp_path):
    rig = Rig(tmp_path)
    rig.materials = []
    with pytest.raises(FilamentError) as e:
        await rig.svc.adopt(rig.pid, 0)
    assert e.value.status == 409 and e.value.fix


async def test_a_weigh_in_outranks_the_printers_percentage(tmp_path):
    rig = Rig(tmp_path, pid="a1")
    rig.materials = [rig.mat(2, "PETG", remaining_pct=62)]
    v = await rig.svc.adopt("a1", 2)
    w = rig.svc.weigh(v["id"], {"remaining_g": 500})
    assert w["source"] == "hub_count" and w["remaining"]["grams"] == 500 and w["confidence"] == "weighed"


# ---------------------------------------------------------------------------------------------------- storage
def test_a_damaged_file_is_an_error_not_an_empty_list(tmp_path):
    """MUTATION: return an empty document on a JSON error. The next create would overwrite every reel."""
    s = FilamentStore(tmp_path / "f.json")
    svc = FilamentService(s, lambda p: None)
    svc.create_reel({"material": "PLA"})
    (tmp_path / "f.json").write_text("{ not json")
    fresh_store = FilamentStore(tmp_path / "f.json")
    with pytest.raises(FilamentError) as e:
        fresh_store.read()
    assert e.value.status == 503 and e.value.fix
    with pytest.raises(FilamentError):
        FilamentService(fresh_store, lambda p: None).create_reel({"material": "PETG"})
    assert (tmp_path / "f.json").read_text() == "{ not json"


def test_reels_survive_a_restart_and_the_file_is_private(tmp_path):
    svc = FilamentService(FilamentStore(tmp_path / "f.json"), lambda p: None)
    r = svc.create_reel({"material": "PLA", "colour": "Red"})
    again = FilamentService(FilamentStore(tmp_path / "f.json"), lambda p: None)
    assert again.reel_view(r["id"])["colour"] == "Red"
    assert_private(tmp_path / "f.json")


async def test_a_failed_write_changes_nothing(tmp_path, monkeypatch):
    rig = Rig(tmp_path)
    r = await fresh(rig)
    before = json.dumps(rig.store.read(), sort_keys=True)

    def boom(doc):
        raise FilamentError(503, "disk full")
    monkeypatch.setattr(rig.store, "_save", boom)
    with pytest.raises(FilamentError):
        rig.svc.weigh(r["id"], {"remaining_g": 10})
    assert json.dumps(rig.store.read(), sort_keys=True) == before, "the in-memory copy must not run ahead of the file"


async def test_one_reel_one_place_and_a_slot_holds_one_reel(tmp_path):
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0), rig.mat(1)]
    a = await fresh(rig)
    moved = await rig.svc.assign(rig.pid, 1, a["id"])
    assert moved["assigned"]["slot"] == 1 and rig.store.read()["assignments"][rig.pid].get("0") is None
    b = rig.svc.create_reel({"material": "PLA"})
    with pytest.raises(FilamentError) as e:
        await rig.svc.assign(rig.pid, 1, b["id"])
    assert e.value.status == 409
    assert rig.svc.unassign(rig.pid, 1) is True and rig.svc.unassign(rig.pid, 1) is False


def test_numbers_are_a_pure_function_of_the_reel():
    reel = {"state": "active", "diameter_mm": 1.75, "density_g_cm3": 1.24, "start_g": 1000.0, "source": "hub",
            "printer_reported": None, "question": None,
            "anchor": {"kind": "label", "remaining_g": 1000.0, "at": BEFORE},
            "draws": [{"state": "applied", "started_at": iso_at(T0), "grams": 100.0, "basis": "printer_total"}]}
    assert reel_numbers(reel) == reel_numbers(reel)
    assert reel_numbers(reel)["grams"] == 900.0 and reel_numbers(reel)["metres"] == pytest.approx(301.8, abs=0.1)


# ---------------------------------------------------------------------------------------------------- the recorder
async def test_the_recorder_feeds_every_printer_status_to_the_reel_keeper_and_survives_it_failing(isolated_dirs):
    """MUTATION: delete the `await self._filament(p)` call in `Recorder.tick`: nothing is observed. And a keeper that
    raises must not stop a recording (MUTATION: remove the try/except around it)."""
    from printerpilot_hub.recorder import Recorder
    from test_recorder import jpeg, make_store

    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    seen = []

    async def sources():
        return [{"id": "a1", "state": "idle", "online": True, "alerts": [], "cameras": [], "job": None}]

    async def snap(cid):
        return jpeg()

    async def keeper(p):
        seen.append(p["id"])

    rec = Recorder(store, sources, snap, clock=lambda: 5_000_000.0, filament=keeper)
    await rec.tick()
    assert seen == ["a1"]

    async def broken(p):
        raise RuntimeError("keeper bug")
    rec2 = Recorder(store, sources, snap, clock=lambda: 5_000_000.0, filament=broken)
    await rec2.tick()                                   # must not raise
    assert "keeper bug" in (rec2.last_error or "")


# ---- the spool's own tag: the printer knows what the reel started with ---------------------------------------------
async def test_adopting_a_tagged_slot_starts_at_the_tags_weight_not_an_assumed_kilo(tmp_path):
    """A Snapmaker U1 reports an official Snapmaker spool as 500 g (measured). MUTATION: in `_build_reel` drop the
    `live.get("nominal_weight_g")` step so `start` falls straight to DEFAULT_START_G: the reel claims 1000 g, twice what
    the spool ever held, and calls it a label figure."""
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0, "PLA", nominal_weight_g=500.0, diameter_mm=1.75, spool_id="00B95002")]
    r = await rig.svc.adopt(rig.pid, 0)
    assert r["start_weight_g"] == 500.0 and r["start_weight_source"] == "the spool's own tag"
    assert r["remaining"]["grams"] == 500.0
    assert "the spool's own tag says it started with" in r["confidence_text"]
    assert r["remaining"]["margin_g"] == pytest.approx(15.0), "3% of 500 g, not of 1000 g"


async def test_what_the_customer_says_beats_what_the_tag_says(tmp_path):
    """A 500 g tag on a reel the customer says is 1 kg: his word wins and is labelled as his.
    MUTATION: prefer `live` over `body` in `_build_reel` and this comes back 500 g."""
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0, "PLA", nominal_weight_g=500.0)]
    r = await rig.svc.adopt(rig.pid, 0, {"start_weight_g": 1000.0})
    assert r["start_weight_g"] == 1000.0 and r["start_weight_source"] == "given by you"


async def test_a_starting_weight_nobody_stated_is_called_an_assumption_not_a_label(tmp_path):
    """Requirement 4: never present an estimate as a measurement. An untagged slot with no weight given gets the
    1 kg default, and saying "the weight on its label" would put words on a label nobody read.
    MUTATION: give every non-weighed reel the old single "A new reel at the weight on its label" sentence."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    assert r["start_weight_g"] == 1000.0 and r["start_weight_source"].startswith("assumed")
    assert "that is an assumption, not a measurement and not even a label" in r["confidence_text"]
    assert "weight on its label" not in r["confidence_text"]


# ---- Spoolman: import, and NEVER write back ------------------------------------------------------------------------
async def test_a_printer_without_spoolman_asks_nobody_to_install_anything(tmp_path):
    """All three printers tried answer 404 to /server/spoolman/status. MUTATION: raise instead of returning
    available=False and a customer who has never heard of Spoolman gets an error on his reels screen."""
    rig = Rig(tmp_path)
    out = await rig.svc.spoolman_list(rig.pid)
    assert out["available"] is False and out["spools"] == []
    assert "does not have Spoolman set up" in out["note"]
    with pytest.raises(FilamentError) as e:
        await rig.svc.import_spoolman(rig.pid, 3)
    assert e.value.status == 409 and "nothing to import" in e.value.reason


async def test_importing_a_spoolman_spool_retypes_nothing(tmp_path):
    """The user's brief: a customer who already runs Spoolman must not re-enter their spools. MUTATION: stop merging
    `from_spoolman` into the reel and the import refuses for a missing material instead of filling itself in."""
    rig = Rig(tmp_path)
    rig.drv.spoolman = [spool(3)]
    r = await rig.svc.import_spoolman(rig.pid, 3)
    assert r["material"] == "PLA" and r["brand"] == "Prusament" and r["colour_hex"] == "#1A1A1A"
    assert r["name"] == "Prusament Galaxy Black" and r["spoolman_id"] == "3"
    assert r["start_weight_g"] == 1000.0 and r["spool_weight_g"] == 190.0
    assert r["density_g_cm3"] == 1.24 and "given by you" in r["density_source"], "Spoolman's real density, not ours"
    assert r["remaining"]["grams"] == 412.5 and r["confidence"] == "spoolman"
    assert "Spoolman's count, not a measurement" in r["confidence_text"]
    assert "does not write anything back to Spoolman" in r["confidence_text"]


async def test_an_imported_reel_counts_down_from_spoolmans_figure(tmp_path):
    """By hand: PLA at 1.24 g/cm3 is 2.98255 g/m, so the first real U1 print (78.216 m) is 233.28 g. From
    Spoolman's 412.5 g that leaves 179.22 g = 60.09 m. MUTATION: ignore the spoolman anchor in `import_spoolman`
    and the reel counts down from 1000 g instead, showing 766.7 g left."""
    rig = Rig(tmp_path)
    rig.drv.spoolman = [spool(3)]
    rig.materials = [rig.mat(0, "PLA")]
    r = await rig.svc.import_spoolman(rig.pid, 3, {"slot": 0})
    await rig.print_job(job("F0", T0, USED_MM[0]))
    v = rig.svc.reel_view(r["id"])
    assert v["remaining"]["grams"] == pytest.approx(179.22, abs=0.05)
    assert v["remaining"]["metres"] == pytest.approx(60.09, abs=0.05)
    assert v["confidence"] == "counted" and "imported Spoolman figure" in v["confidence_text"]
    assert v["remaining"]["margin_g"] == pytest.approx(32.33, abs=0.05), "3% of 1 kg plus 1% of the print"


async def test_printerpilot_never_writes_to_spoolman_so_no_print_is_deducted_twice(tmp_path):
    """THE reason the traffic is one-way: Moonraker's own spoolman component already PUTs `use_length` to
    /v1/spool/{id}/use for the active spool, so a second writer would take every print off the customer's real
    inventory twice, and a wrong weight in their database is not ours to undo.

    MUTATION: add any call that edits Spoolman (the driver exposes no such method, which is the point) -- or let
    `import_spoolman` mutate the dicts `spoolman_spools` handed back, and Spoolman's own figure moves."""
    rig = Rig(tmp_path)
    rig.drv.spoolman = [spool(3)]
    rig.materials = [rig.mat(0, "PLA")]
    r = await rig.svc.import_spoolman(rig.pid, 3, {"slot": 0})
    await rig.print_job(job("F0", T0, USED_MM[0]))
    assert rig.drv.spoolman[0]["remaining_g"] == 412.5, "Spoolman's own record is untouched"
    assert rig.svc.reel_view(r["id"])["remaining"]["grams"] < 412.5, "ours moved, so the books really are separate"
    assert not any(hasattr(rig.drv, n) for n in ("spoolman_use", "spoolman_update", "spoolman_write"))


async def test_a_weight_from_the_scales_outranks_spoolmans_count_on_import(tmp_path):
    """MUTATION: let the spoolman anchor overwrite a weighed one and a measurement is thrown away for a count."""
    rig = Rig(tmp_path)
    rig.drv.spoolman = [spool(3)]
    r = await rig.svc.import_spoolman(rig.pid, 3, {"remaining_g": 300.0})
    assert r["remaining"]["grams"] == 300.0 and r["confidence"] == "weighed"
    assert r["remaining"]["margin_g"] == pytest.approx(5.0), "a scale's margin, not 3% of the reel"


async def test_the_same_spool_is_not_imported_twice(tmp_path):
    """Two reels claiming one physical spool would both count down and neither would be right.
    MUTATION: drop the already-imported check and the second import succeeds."""
    rig = Rig(tmp_path)
    rig.drv.spoolman = [spool(3)]
    await rig.svc.import_spoolman(rig.pid, 3)
    with pytest.raises(FilamentError) as e:
        await rig.svc.import_spoolman(rig.pid, 3)
    assert e.value.status == 409 and "already been imported" in e.value.reason
    assert len(await_list(rig)) == 1


async def test_an_archived_or_unknown_spoolman_spool_is_refused_in_words(tmp_path):
    """MUTATION: drop the archived check and a spool the customer has retired comes back as a live reel."""
    rig = Rig(tmp_path)
    rig.drv.spoolman = [spool(3, archived=True), spool(5, material=None)]
    with pytest.raises(FilamentError) as e:
        await rig.svc.import_spoolman(rig.pid, 3)
    assert e.value.status == 409 and "archived" in e.value.reason
    with pytest.raises(FilamentError) as e2:
        await rig.svc.import_spoolman(rig.pid, 99)
    assert e2.value.status == 404 and "no spool numbered 99" in e2.value.reason
    with pytest.raises(FilamentError) as e3:
        await rig.svc.import_spoolman(rig.pid, 5)
    assert e3.value.status == 422 and "does not say what material" in e3.value.reason


async def test_the_spoolman_list_says_which_spools_are_already_imported(tmp_path):
    """So the customer is not offered the same spool again. MUTATION: drop the `imported` flag."""
    rig = Rig(tmp_path)
    rig.drv.spoolman = [spool(3), spool(7, name="Jet Black")]
    await rig.svc.import_spoolman(rig.pid, 7)
    out = await rig.svc.spoolman_list(rig.pid)
    assert out["available"] is True
    assert {s["id"]: s["imported"] for s in out["spools"]} == {3: False, 7: True}
    assert "never writes back to Spoolman" in out["note"]


def await_list(rig):
    return [r for r in rig.store.read()["reels"] if r["state"] != "retired"]


async def test_a_counted_reel_names_the_figure_the_prints_came_off(tmp_path):
    """A reel whose starting weight came from the spool's own tag has no label anybody read, and one nobody stated
    has neither. MUTATION: collapse the branch back to the single word "label" and a tagged reel claims a label."""
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0, "PLA", nominal_weight_g=500.0)]
    tagged = await rig.svc.adopt(rig.pid, 0)
    await rig.print_job(job("F0", T0, USED_MM[0]))
    assert "off the figure on the spool's own tag" in rig.svc.reel_view(tagged["id"])["confidence_text"]

    rig2 = Rig(tmp_path / "b")
    assumed = await fresh(rig2, "PLA")
    await rig2.print_job(job("G0", T0, USED_MM[0]))
    assert "off the assumed starting figure" in rig2.svc.reel_view(assumed["id"])["confidence_text"]


# ---- review fixes (independent review of 89be7bb) ------------------------------------------------------------------
async def test_a_reel_the_customer_called_empty_does_not_blame_the_printer(tmp_path):
    """The sentence must match who said it. MUTATION: use the one "The printer ran out of filament on this reel"
    sentence for every empty reel and this fails, because the printer never said anything about this one."""
    rig = Rig(tmp_path)
    r = await fresh(rig, "PLA")
    v = await rig.svc.answer(r["id"], {"answer": "empty"})
    assert v["state"] == "empty" and v["confidence"] == "empty"
    assert v["confidence_text"].startswith("You said this reel is empty")
    assert "The printer ran out" not in v["confidence_text"]


async def test_a_printer_percentage_on_an_assumed_reel_size_says_the_grams_are_a_guess(tmp_path):
    """A Bambu AMS tray reports a PERCENTAGE. The grams are that percentage of a reel size we may have guessed, so
    the figure must not read as the printer's own measurement. MUTATION: drop the `assumed` branch and a reel nobody
    sized shows "The printer reports 60% left" beside 600 g with nothing saying the 1 kg was invented."""
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0, "PLA", remaining_pct=60)]
    guessed = await rig.svc.adopt(rig.pid, 0)
    assert guessed["confidence"] == "printer_reported" and guessed["remaining"]["grams"] == 600.0
    assert guessed["start_weight_source"].startswith("assumed")
    assert "ASSUMED to hold 1000 g" in guessed["confidence_text"]
    assert "treat the percentage as the real answer" in guessed["confidence_text"]

    rig2 = Rig(tmp_path / "b")
    rig2.materials = [rig2.mat(0, "PLA", remaining_pct=60)]
    known = await rig2.svc.adopt(rig2.pid, 0, {"start_weight_g": 500.0})
    assert known["remaining"]["grams"] == 300.0
    assert "The grams are 60% of the 500 g this reel started with." in known["confidence_text"]
    assert "ASSUMED" not in known["confidence_text"]


async def test_a_spoolman_spool_with_no_density_falls_back_rather_than_being_refused(tmp_path):
    """Spoolman sends 0 for a density it does not have, and a 0 reaching `_build_reel` is a 422 the customer can do
    nothing about. MUTATION: drop either `or None` -- in `map_spoolman_spools` (the wire) or in `import_spoolman`
    (the merge) -- and the import dies on "the density (0) is outside the believable range"."""
    from printerpilot_hub.drivers.moonraker import map_spoolman_spools
    assert map_spoolman_spools([{"id": 3, "filament": {"material": "PLA", "density": 0, "diameter": 0}}])[0] == {
        "id": 3, "material": "PLA", "name": None, "brand": None, "colour_hex": None, "remaining_g": None,
        "remaining_mm": None, "nominal_weight_g": None, "spool_weight_g": None, "density_g_cm3": None,
        "diameter_mm": None, "archived": False, "extruder_temp_c": None, "bed_temp_c": None,
        "price": None}, "the wire turns 0 into 'not said'"
    rig = Rig(tmp_path)
    rig.drv.spoolman = [spool(3, density=0.0, diameter=0.0)]
    r = await rig.svc.import_spoolman(rig.pid, 3)
    assert r["density_g_cm3"] == 1.24 and "typical for PLA" in r["density_source"]
    assert r["diameter_mm"] == 1.75


def test_a_filament_file_that_is_not_even_utf8_is_left_alone(tmp_path):
    """MUTATION: drop the UnicodeDecodeError branch in `_load` and this raises UnicodeDecodeError instead of the
    503 that tells the customer their reels are still on disk."""
    p = tmp_path / "filament.json"
    p.write_bytes(b'{"reels": [\xff\xfe broken')
    with pytest.raises(FilamentError) as e:
        FilamentStore(p).read()
    assert e.value.status == 503 and "left it alone" in e.value.reason
    assert p.read_bytes().startswith(b'{"reels": [\xff'), "the customer's file is untouched"


@pytest.mark.asyncio
async def test_a_printer_that_names_no_slots_still_gets_a_row_to_add_a_reel_to(tmp_path):
    """THE SOVOL SV08 MAX CASE, and it was unreachable before this.

    MUTATION: delete the `if not slots:` fallback in `printer_view` and this fails on an empty slot list --
    which is exactly what the phone used to receive, so there was no row, and since the only way to create the
    first reel is from a row, filament tracking could never be reached on this printer at all.

    Measured on an SV08 Max: `print_task_config` and `filament_detect` both answer `{}`, so the driver
    reports NO materials. The same printer's per-job usage agrees with plan to 0.0008%, the best of any machine here --
    so this is the printer our own bookkeeping is worth most on."""
    rig = Rig(tmp_path, pid="sv08")
    rig.materials = []                                      # the real SV08 Max: no slot report of any kind
    v = await rig.svc.printer_view(rig.pid, await rig._live(rig.pid))

    assert v["reports_slots"] is False, "the printer GENUINELY names none, which is not the same as unreadable"
    assert len(v["slots"]) == 1, "one reel can still be added: a single extruder has one reel"
    row = v["slots"][0]
    assert row["reel"] is None and row["loaded"] is None
    assert row["slot_unreported"] is True, "the phone must not render 'Slot 0' -- the printer never said it"
    assert row["can_adopt"] is False, "there is nothing to adopt FROM; the customer states the reel"

    # And the row is not decoration: the reel it offers can actually be created and then comes back on it.
    reel = rig.svc.create_reel({"printer_id": rig.pid, "slot": 0, "material": "PLA", "nominal_weight_g": 1000.0})
    v2 = await rig.svc.printer_view(rig.pid, await rig._live(rig.pid))
    assert len(v2["slots"]) == 1 and v2["slots"][0]["reel"]["id"] == reel["id"]
    assert v2["reports_slots"] is False, "creating a reel does not make the printer start reporting slots"


@pytest.mark.asyncio
async def test_a_printer_that_does_name_its_slots_is_untouched_by_that_fallback(tmp_path):
    """The other half, so the fix cannot pass by always adding a row. MUTATION: make `slot_unreported` always
    True and this fails -- a U1 that names four slots must label them, because it really did say so."""
    rig = Rig(tmp_path, pid="u1")
    rig.materials = [Rig.mat(0), Rig.mat(1, type_="PLA")]
    v = await rig.svc.printer_view(rig.pid, await rig._live(rig.pid))

    assert v["reports_slots"] is True
    assert [s["slot"] for s in v["slots"]] == [0, 1], "no invented extra row"
    assert all(s["slot_unreported"] is False for s in v["slots"]), "these slots WERE reported"


async def test_a_printer_we_could_not_read_is_not_called_a_printer_that_names_no_slots(tmp_path):
    """A REVIEW FINDING ON MY OWN CHANGE, and the more alarming of the two cases.

    MUTATION: collapse the two (`reports_slots: bool(mats)`, `slot_unreported: not mats`) and a U1 whose live read
    simply FAILED reports its four assigned reels as "unreported" -- which reads as "this printer has nothing to
    say about its slots" when the truth is "we could not reach it". Those are different facts and the first
    consumer of this flag would have been told the wrong one.

    `live=None` is what a failed read looks like here, as opposed to a dict with no materials in it."""
    rig = Rig(tmp_path)
    rig.materials = [Rig.mat(0, "PLA")]
    rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 0}, rig.materials[0])

    unread = await rig.svc.printer_view(rig.pid, None)            # could not reach the printer
    assert unread["reports_slots"] is None, "unknown is its own answer, not False"
    assert all(s["slot_unreported"] is False for s in unread["slots"]), \
        "a reel we hold is not 'the printer named no slot for this'"

    says_none = await rig.svc.printer_view(rig.pid, {"id": rig.pid, "materials": []})   # read fine, names none
    assert says_none["reports_slots"] is False
    assert says_none["slots"][0]["slot_unreported"] is True


async def test_fit_takes_one_length_per_filament_from_a_caller_that_parsed_the_file(tmp_path):
    """FOR THE PRE-FLIGHT CHECK, which parses the G-code itself and has no file on the printer to name.

    MUTATION: delete the `need_mm_per_tool` branch in `fit` and this fails -- the caller's only way in was a single
    total, which charges the WHOLE print to one reel. The two numbers are the real ones from a Snapmaker U1 job:
    74218.50 mm on one filament and 3890.88 mm on the other.

    By hand, at PLA's 1.24 g/cm3 (3.0 mm2 cross-section -> 2.98375 g/m): 74.2185 m is 221.4 g and 3.89088 m is
    11.6 g. So slot 0 is the one under pressure and slot 1 is nowhere near its limit -- which a single total of
    78.1 m against either reel could not have told anyone."""
    rig = Rig(tmp_path)
    rig.materials = [rig.mat(0, "PLA"), rig.mat(1, "PLA")]
    rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 0}, rig.materials[0])
    rig.svc.create_reel({"material": "PLA", "printer_id": rig.pid, "slot": 1}, rig.materials[1])

    out = await rig.svc.fit(rig.pid, need_mm_per_tool=[74218.50, 3890.88], tools=[0, 1])
    assert out["needed"]["source"] == "the lengths given, one per filament"
    # The hub reports mm to one decimal place, so 78109.38 comes back as 78109.4. The point of the assertion is
    # that the total is the SUM of the two parts and not one of them, which 0.1 mm of tolerance still pins.
    assert out["needed"]["mm"] == pytest.approx(78109.38, abs=0.1), "the total is the sum of the parts"
    by_slot = {r["slot"]: r for r in out["reels"]}
    assert by_slot[0]["need_g"] == pytest.approx(221.4, abs=0.5)
    assert by_slot[1]["need_g"] == pytest.approx(11.6, abs=0.5)
    assert out["never_blocks"]


async def test_fit_refuses_a_total_that_disagrees_with_the_parts_instead_of_picking_one(tmp_path):
    """MUTATION: drop the `math.isclose` check and the mismatch is swallowed, with the list silently winning --
    so a caller with a bug in either number is told a confident answer built on the other."""
    rig = Rig(tmp_path)
    await fresh(rig, "PLA")
    with pytest.raises(FilamentError) as e:
        await rig.svc.fit(rig.pid, need_mm=50000.0, need_mm_per_tool=[74218.50, 3890.88])
    assert e.value.status == 422 and "disagree" in e.value.reason

    # A total that DOES match the parts is fine, so the check is about disagreement and not about sending both.
    ok = await rig.svc.fit(rig.pid, need_mm=74218.50, need_mm_per_tool=[74218.50], tools=[0])
    assert ok["needed"]["mm"] == pytest.approx(74218.50, abs=0.1)


async def test_fit_refuses_two_filaments_against_one_slot_rather_than_charging_it_all_to_that_reel(tmp_path):
    """THE ONE SILENTLY WRONG ANSWER A REVIEW FOUND IN MY OWN CHANGE.

    MUTATION: drop the `len(per_filament) > 1` guard and this stops raising -- the whole 78.1 m is charged to the
    single reel that was named, which is a confident figure and a false one. Before `need_mm_per_tool` existed the
    caller had no way to say the print used two filaments, so there was nothing to notice; stating the breakdown
    and then being told about one slot is new, and it has exactly one honest answer, which is to ask."""
    rig = Rig(tmp_path)
    await fresh(rig, "PLA")
    with pytest.raises(FilamentError) as e:
        await rig.svc.fit(rig.pid, need_mm_per_tool=[74218.50, 3890.88], tools=[0])
    assert e.value.status == 422
    assert "2 filaments" in e.value.reason and "slot 0" in e.value.reason
    assert "one slot per filament" in e.value.fix

    # And the ordinary case is untouched: one total against one slot still answers.
    ok = await rig.svc.fit(rig.pid, need_mm=1000.0, tools=[0])
    assert ok["verdict"] == "fits"


async def test_fit_refuses_a_nonsense_length_rather_than_treating_it_as_zero(tmp_path):
    """MUTATION: drop the per-item validation and a negative entry quietly reduces the total, so a print that
    cannot finish reads as one that fits."""
    rig = Rig(tmp_path)
    await fresh(rig, "PLA")
    for bad in ([], [1000.0, -5.0], [1000.0, float("inf")], [True, 1000.0]):
        with pytest.raises(FilamentError) as e:
            await rig.svc.fit(rig.pid, need_mm_per_tool=bad, tools=[0])
        assert e.value.status == 422, f"{bad!r} should be refused"
