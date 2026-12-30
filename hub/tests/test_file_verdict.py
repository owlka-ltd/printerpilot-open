"""Which file is the good one: the plain-English note on every row of the PrinterPilot folder.

after printing the wrong paddle off a list of near-identical names and typing `USE_THIS` into a file name by hand. The hub
knows which printer a file was sliced for, when, and how its prints went; these tests pin that it SAYS so, and pin harder
the three ways it must never go wrong:

  * NEVER GUESS      -- an `offline` print is not a failure, a name that disagrees with the disk gets no claim,
                        a tie is not a newest, a 27-minute test is not an older slice of a 10-hour plate;
  * NEVER HIDE       -- every file in comes out with a key, and nothing is dropped, however bad its note;
  * NEVER A DEAD END -- every BAD note carries a `fix`.

Each docstring names the MUTATION that must turn its test red. Clear `__pycache__` and run one mutation at a time: a
same-second .pyc makes a revert-check lie, and a build-starved run also exits non-zero, so look for the failure LINE.
"""
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import file_facts, file_verdict, last_printed
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.file_facts import FileFacts
from printerpilot_hub.filebrowse import FileBrowser
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.library import LibraryStore
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

NOW = datetime(2025, 6, 30, 12, 0, tzinfo=timezone.utc)
U1 = {"id": "u1", "name": "Snapmaker U1", "brand": "Snapmaker", "model": "U1", "family": "moonraker"}
SV08 = {"id": "sv08", "name": "Sovol SV08 Max", "brand": "Sovol", "model": "SV08 Max", "family": "moonraker"}
A1 = {"id": "a1", "name": "Bambu A1", "brand": "Bambu Lab", "model": "A1", "family": "bambu"}


def item(name, modified="2025-06-28T10:00:00Z"):
    ext = name.rsplit(".", 1)[-1].lower()
    return {"name": name, "path": f"/f/{name}", "kind": ext, "modified": modified}


def gfacts(printer="Snapmaker U1", sliced=None, grams=64.0, height=17.0, time_s=20000):
    return FileFacts(is_gcode=True, printer_name=printer, sliced_at=sliced, grams=grams, time_s=time_s,
                     height_mm=height, filament_mm=(1000.0,))


def rec(file, when="2025-06-29T19:32:00Z", end="complete", outcome=None, layer=None, pid="u1", model="U1"):
    return {"file": file, "when": when, "printer_id": pid, "model": model, "end_state": end, "outcome": outcome,
            "last_layer": layer, "failed_at_layer": None}


def build(items, facts=None, prints=None, printers=(U1, SV08, A1), fits=None):
    return file_verdict.build_verdicts(items, facts or {}, prints or {}, list(printers), fits,
                                       now=NOW, tz=timezone.utc)


def kinds(v):
    return [f["kind"] for f in (v or {}).get("facts", [])]


# ---- how a print went -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("row,kind,layer", [
    ({"end_state": "complete", "outcome": "success", "last_layer": 25}, "success", None),
    ({"end_state": "complete", "outcome": None, "last_layer": 25}, "success", None),
    ({"end_state": "error", "outcome": "failed", "last_layer": 57}, "failed", 57),
    ({"end_state": "error", "outcome": None, "last_layer": 57}, "failed", 57),
    ({"end_state": "cancelled", "outcome": "unknown", "last_layer": 12}, "cancelled", 12),
    ({"end_state": "cancelled", "outcome": "cancelled_by_user", "last_layer": 0}, "cancelled", None),
    ({"end_state": "offline", "outcome": "unknown", "last_layer": 24}, "unknown", None),
    ({"end_state": None, "outcome": None, "last_layer": None}, "unknown", None),
    ({"end_state": "printing", "outcome": "unknown", "last_layer": 3}, "unknown", None),
    # the customer's own answer corrects the printer's raw end state
    ({"end_state": "cancelled", "outcome": "success", "last_layer": 20}, "success", None),
])
def test_how_a_print_ended_comes_from_what_was_recorded_and_nothing_else(row, kind, layer):
    """Measured on the real ledger: `complete` is `success` 27/27, `error` is `failed` 4/4, and `offline` (41
    attempts) is nobody-knows. `offline` must NEVER read as a pass or a fail.

    MUTATION: make `classify_print` return "failed" for any end_state other than `complete` -- the offline and
    printing rows go red. Or drop the `end == "error"` branch -- the error rows go red.
    """
    got = file_verdict.classify_print(row)
    assert got == {"kind": kind, "layer": layer}


def test_no_file_ever_carries_an_outcome_line():
    """Whatever the ledger holds for a file (a success, a failure at layer 57, a cancel, an offline run the app never saw end),
    the file's note says NOTHING about how an earlier print went. MUTATION: restore the old per-file `printed` loop in
    `build_verdicts` -- red."""
    for end, layer in (("complete", None), ("error", 57), ("cancelled", 12), ("offline", 24), (None, 3)):
        name = "Paddle_v3.gcode"
        v = build([item(name)], {name: gfacts()}, {name: [rec(name, end=end, layer=layer)]})[name]
        assert not [f for f in v["facts"] if f["kind"] == "printed"], end
        text = " ".join(f["text"] for f in v["facts"]) + " " + str(v["headline"])
        for word in ("Printed", "Failed", "Cancelled", "partly worked", "did not see how it ended"):
            assert word not in text, (end, word)


# ---- which printer, and is it his -----------------------------------------------------------------------------
def test_a_file_sliced_for_a_printer_he_does_not_own_says_so_and_names_the_way_forward():
    """The Bambu X1C file in a folder whose owner has a U1, an SV08 and an A1.

    MUTATION: have `owners_of` return every printer -- the wrong-printer note disappears and this goes red."""
    v = build([item("benchy.gcode")], {"benchy.gcode": gfacts(printer="Bambu Lab X1 Carbon")})["benchy.gcode"]
    f = v["facts"][0]
    assert f["kind"] == "wrong_printer" and f["tone"] == "bad"
    assert "Bambu Lab X1 Carbon" in f["text"] and "none of them can print this" in f["text"]
    assert "3MF or STL" in f["fix"]
    assert v["headline"] == f["text"] and v["best"] is False


def test_a_file_sliced_for_his_printer_names_it_by_the_name_he_gave_it():
    v = build([item("benchy.gcode")], {"benchy.gcode": gfacts(printer="Snapmaker U1")})["benchy.gcode"]
    assert "Sliced for your Snapmaker U1." in [f["text"] for f in v["facts"]]


def test_a_near_miss_model_is_not_his_printer():
    """`Bambu Lab A1 mini` is not `Bambu Lab A1`. MUTATION: compare with `in` on the raw strings -- red."""
    v = build([item("p.gcode")], {"p.gcode": gfacts(printer="Bambu Lab A1 mini")})["p.gcode"]
    assert kinds(v)[0] == "wrong_printer"


def test_with_no_printers_paired_nothing_is_claimed_about_ownership():
    """We cannot say a printer is not his when we do not know what he has. MUTATION: drop the `if printers:`
    guard -- every file would be told it is for a printer he does not own."""
    v = build([item("p.gcode")], {"p.gcode": gfacts(printer="Snapmaker U1")}, printers=())["p.gcode"]
    assert "wrong_printer" not in kinds(v) and "sliced_for" not in kinds(v)


def test_a_project_set_up_for_another_printer_is_information_not_a_warning():
    f = FileFacts(is_gcode=False, printer_name="Bambu Lab H2D")
    v = build([item("model.3mf")], {"model.3mf": f})["model.3mf"]
    assert v["facts"][0]["kind"] == "set_up_for" and v["facts"][0]["tone"] == "info"
    assert v["best"] is False


# ---- versions: newest, older, and when to say nothing ---------------------------------------------------------
@pytest.mark.parametrize("name,expected", [
    ("25x_Paddle_FUSED_v3_4mm_hole.3mf", ("paddle fused", (3,))),
    ("Robin_SUPPORTS_v2.3mf", ("robin supports", (2,))),
    ("Borealis_v1.0_PLA_18h21m.gcode", ("borealis", (1, 0))),
    ("Paddle v10.stl", ("paddle", (10,))),
    ("Blocky_Paddle_ONE_PIECE.gcode", None),          # no version number: no family
    ("V5_macaroon.gcode", None),                       # a LEADING version has no base to share
    ("Turnip.3mf", None),
    ("move_2.3mf", None),                              # `2` is not a version; only `vN` is
])
def test_a_version_is_read_only_from_an_explicit_vN_token(name, expected):
    """MUTATION: accept a bare trailing number as a version -- `move_2.3mf` goes red."""
    assert file_verdict.split_version(name) == expected


def test_the_higher_version_is_newest_and_the_other_is_older_and_still_listed():
    items = [item("Robin_v2.3mf", "2025-06-19T10:00:00Z"), item("Robin_v3.3mf", "2025-06-23T10:00:00Z")]
    got = build(items)
    assert set(got) == {"Robin_v2.3mf", "Robin_v3.3mf"}       # NEVER HIDE: both are in the answer
    assert got["Robin_v3.3mf"]["best"] is True
    assert "Newest version (v3)" in got["Robin_v3.3mf"]["headline"]
    old = got["Robin_v2.3mf"]
    assert old["best"] is False and old["tone"] == "warn"
    assert "Robin_v3.3mf" in old["headline"] and old["facts"][0]["fix"]


def test_the_newest_version_no_longer_mentions_how_the_one_before_it_went():
    """Outcome lines are gone. MUTATION: restore the `prev` note in `_versions` -- red."""
    items = [item("Paddle_v3.gcode", "2025-06-27T10:00:00Z"), item("Paddle_v4.gcode", "2025-06-29T10:00:00Z")]
    prints = {"Paddle_v3.gcode": [rec("Paddle_v3.gcode", end="error", layer=57)]}
    v = build(items, {"Paddle_v3.gcode": gfacts(), "Paddle_v4.gcode": gfacts()}, prints)["Paddle_v4.gcode"]
    assert v["headline"] == "Newest version (v4) of this model."
    assert v["best"] is True


def test_a_name_that_disagrees_with_the_disk_gets_no_version_claim():
    """v4 OLDER on disk than v3: we do not know which is newer, so neither is called anything.

    MUTATION: delete the `top_mod < low_mod` guard -- v4 is called newest and this goes red."""
    items = [item("Box_v3.3mf", "2025-06-29T10:00:00Z"), item("Box_v4.3mf", "2025-06-19T10:00:00Z")]
    got = build(items)
    assert got["Box_v3.3mf"] is None and got["Box_v4.3mf"] is None


def test_two_files_at_the_same_top_version_are_a_tie_not_a_newest():
    """MUTATION: pick `top_names[0]` without the tie guard -- one of them is crowned and this goes red."""
    items = [item("Box_v2.3mf", "2025-06-19T10:00:00Z"), item("Box_v3_hole.3mf", "2025-06-23T10:00:00Z"),
             item("Box_v3_closed.3mf", "2025-06-24T10:00:00Z")]
    got = build(items)
    assert not got["Box_v3_hole.3mf"] and not got["Box_v3_closed.3mf"]
    assert got["Box_v2.3mf"]["tone"] == "warn" and "Box_v3" not in got["Box_v2.3mf"]["headline"]
    assert "A newer one (v3) is in your folder" in got["Box_v2.3mf"]["headline"]


def test_a_single_version_is_not_a_family():
    assert build([item("Box_v1.3mf")])["Box_v1.3mf"] is None


def test_sliced_and_project_files_are_not_compared_with_each_other():
    """A v3 G-code is not older because a v4 3MF exists. MUTATION: drop the file class from the group key."""
    got = build([item("Box_v3.gcode", "2025-06-19T10:00:00Z"), item("Box_v4.3mf", "2025-06-23T10:00:00Z")])
    assert got["Box_v3.gcode"] is None and got["Box_v4.3mf"] is None


def test_an_old_version_that_failed_does_not_make_the_new_one_look_bad():
    items = [item("S_v1.gcode", "2025-06-19T10:00:00Z"), item("S_v2.gcode", "2025-06-23T10:00:00Z")]
    prints = {"S_v1.gcode": [rec("S_v1.gcode", end="error", layer=9)]}
    v = build(items, {"S_v1.gcode": gfacts(), "S_v2.gcode": gfacts()}, prints)["S_v2.gcode"]
    assert v["tone"] == "good" and v["best"] is True


# ---- slices of one print --------------------------------------------------------------------------------------
T0 = 1_760_000_000.0


def test_a_later_slice_of_the_same_print_is_newest_and_the_earlier_is_older():
    items = [item("Dragon_PLA_5h.gcode"), item("Dragon_PLA_5h10m.gcode")]
    facts = {"Dragon_PLA_5h.gcode": gfacts(sliced=T0), "Dragon_PLA_5h10m.gcode": gfacts(sliced=T0 + 86400, grams=66)}
    got = build(items, facts)
    assert got["Dragon_PLA_5h10m.gcode"]["best"] is True
    assert "Newest slice" in got["Dragon_PLA_5h10m.gcode"]["facts"][0]["text"]
    old = got["Dragon_PLA_5h.gcode"]
    assert "older slice" in old["headline"].lower() and "Dragon_PLA_5h10m.gcode" in old["headline"]


def test_a_short_test_is_not_an_older_slice_of_the_full_plate():
    """The real case: a 27-minute test and a 10-hour plate of one model share a stem AND a height and weigh 11 g
    against 288 g. MUTATION: delete `_same_weight` (use the whole group) -- the test is called older, red."""
    items = [item("Sovol_macaroon_PLA_26m.gcode"), item("Sovol_macaroon_PLA_10h17m.gcode")]
    facts = {"Sovol_macaroon_PLA_26m.gcode": gfacts(printer="Sovol SV08 Max", sliced=T0, grams=11.0, height=30.0),
             "Sovol_macaroon_PLA_10h17m.gcode": gfacts(printer="Sovol SV08 Max", sliced=T0 + 9999, grams=288.0,
                                                       height=30.0)}
    got = build(items, facts)
    for n in items:
        assert not any(f["kind"] in ("older", "newest") for f in got[n["name"]]["facts"])


def test_different_heights_are_different_prints():
    """MUTATION: drop the height from the group key -- red."""
    items = [item("Dragon_PLA_5h.gcode"), item("Dragon_PLA_6h.gcode")]
    facts = {"Dragon_PLA_5h.gcode": gfacts(sliced=T0, height=10.0), "Dragon_PLA_6h.gcode": gfacts(sliced=T0 + 99999,
                                                                                                  height=40.0)}
    got = build(items, facts)
    assert not any(f["kind"] in ("older", "newest") for v in got.values() for f in v["facts"])


def test_a_20_plate_and_a_100_plate_are_different_prints():
    """The customer's own `20x` / `100x` stay in the stem. MUTATION: drop quantity tokens in `slice_stem`."""
    items = [item("20x_Thimblet_PLA_2h.gcode"), item("100x_Thimblet_PLA_10h.gcode")]
    facts = {"20x_Thimblet_PLA_2h.gcode": gfacts(sliced=T0, grams=64), "100x_Thimblet_PLA_10h.gcode":
             gfacts(sliced=T0 + 99999, grams=64)}
    got = build(items, facts)
    assert not any(f["kind"] in ("older", "newest") for v in got.values() for f in v["facts"])


def test_two_slices_made_at_one_sitting_have_no_newest():
    """MUTATION: remove the SLICE_GAP_S guard -- red."""
    items = [item("Dragon_PLA_5h.gcode"), item("Dragon_PLA_5h1m.gcode")]
    facts = {"Dragon_PLA_5h.gcode": gfacts(sliced=T0), "Dragon_PLA_5h1m.gcode": gfacts(sliced=T0 + 5)}
    got = build(items, facts)
    assert not any(f["kind"] in ("older", "newest") for v in got.values() for f in v["facts"])


def test_slices_for_different_printers_are_alternatives_not_versions():
    items = [item("Dragon_U1_5h.gcode"), item("Dragon_SV08_5h.gcode")]
    facts = {"Dragon_U1_5h.gcode": gfacts(printer="Snapmaker U1", sliced=T0),
             "Dragon_SV08_5h.gcode": gfacts(printer="Sovol SV08 Max", sliced=T0 + 99999)}
    got = build(items, facts)
    assert not any(f["kind"] in ("older", "newest") for v in got.values() for f in v["facts"])


def test_a_slice_that_states_no_weight_is_left_out_not_guessed_at():
    items = [item("Dragon_PLA_5h.gcode"), item("Dragon_PLA_6h.gcode")]
    facts = {"Dragon_PLA_5h.gcode": gfacts(sliced=T0, grams=None), "Dragon_PLA_6h.gcode": gfacts(sliced=T0 + 99999,
                                                                                               grams=None)}
    got = build(items, facts)
    assert not any(f["kind"] in ("older", "newest") for v in got.values() for f in v["facts"])


# ---- filament, numbers, silence -------------------------------------------------------------------------------
def test_filament_is_mentioned_only_when_it_is_a_problem():
    items = [item("A_b_c.gcode"), item("D_e_f.gcode"), item("G_h_i.gcode")]
    fits = {"A_b_c.gcode": {"verdict": "wont_fit", "headline": "Not enough on PLA White: about 20 g short."},
            "D_e_f.gcode": {"verdict": "fits", "headline": "There is enough."},
            "G_h_i.gcode": {"verdict": "unknown", "headline": "Cannot tell."}}
    got = build(items, fits=fits)
    assert "filament" in kinds(got["A_b_c.gcode"]) and got["A_b_c.gcode"]["facts"][0]["fix"]
    assert got["D_e_f.gcode"] is None and got["G_h_i.gcode"] is None


def test_a_file_nothing_is_known_about_gets_no_verdict_at_all():
    """Silence is the honest answer. MUTATION: return a default verdict dict -- red."""
    assert build([item("mystery.stl")])["mystery.stl"] is None


def test_numbers_are_the_slicers_own_and_a_missing_one_is_left_out():
    f = FileFacts(is_gcode=True, printer_name="Snapmaker U1", grams=None, time_s=3 * 3600 + 5 * 60)
    v = build([item("n_o_t.gcode")], {"n_o_t.gcode": f})["n_o_t.gcode"]
    nums = [x["text"] for x in v["facts"] if x["kind"] == "numbers"][0]
    assert nums == "Takes about 3 h 5 min." and " g " not in nums


def test_every_file_comes_out_whatever_it_is_told():
    """NEVER HIDE. 6 files in, 6 keys out, including the one that cannot be printed anywhere.

    MUTATION: skip items whose verdict is bad when assembling `out` -- red."""
    items = [item("a1_b.gcode"), item("b2_c.gcode"), item("c3_d.stl"), item("Box_v1.3mf"), item("Box_v2.3mf"),
             item("w_x_y.gcode")]
    facts = {"a1_b.gcode": gfacts(printer="Prusa MK4"), "w_x_y.gcode": gfacts()}
    got = build(items, facts)
    assert set(got) == {i["name"] for i in items}


def test_every_bad_note_has_a_way_forward():
    """Standing rule: never 'computer says no'. Drives every bad-tone source and asserts each has a `fix`."""
    items = [item("w_x_y.gcode"), item("f_a_i.gcode")]
    facts = {"w_x_y.gcode": gfacts(printer="Prusa MK4"), "f_a_i.gcode": gfacts()}
    got = build(items, facts)
    bad = [f for v in got.values() for f in v["facts"] if f["tone"] == "bad"]
    assert len(bad) == 1
    assert all(f.get("fix") for f in bad)


def test_best_is_withheld_from_a_file_with_a_bad_note():
    """A newest version that cannot be printed on his printers is not the obvious pick.

    MUTATION: drop the `not any(... BAD ...)` clause from `is_best` -- red."""
    items = [item("Box_v1.gcode", "2025-06-19T10:00:00Z"), item("Box_v2.gcode", "2025-06-23T10:00:00Z")]
    facts = {"Box_v1.gcode": gfacts(), "Box_v2.gcode": gfacts(printer="Prusa MK4")}
    got = build(items, facts)
    assert got["Box_v2.gcode"]["best"] is False and got["Box_v2.gcode"]["tone"] == "bad"


# ---- the ledger rows and the name match -----------------------------------------------------------------------
@pytest.fixture
def ledger(tmp_path):
    L = Ledger(tmp_path / "ledger.sqlite")
    yield L
    L.close()


def record_print(L, file, *, started, end_state=None, outcome=None, layer=None, printer="u1"):
    aid = L.start_attempt(printer, started_at=started, model="U1")
    L.note_print(aid, printer_job_id=f"job-{file}-{started}", printer_file=file)
    if layer is not None:
        L.touch(aid, file=file, layer=layer, at_epoch=1.0)
    if end_state:
        L.note_end_state(aid, end_state)
    if outcome:
        L.finish_attempt(aid, outcome, ended_at=started)
    return aid


def test_print_records_carry_the_end_state_the_outcome_and_the_layer(ledger):
    """MUTATION: drop `p.last_layer` from the SELECT -- the layer assertion goes red."""
    record_print(ledger, "Paddle_v3.gcode", started="2025-06-27T10:00:00Z", end_state="error", outcome="failed",
                 layer=57)
    record_print(ledger, "Paddle_v2.gcode", started="2025-06-26T10:00:00Z", end_state="offline", outcome="unknown")
    rows = ledger.print_records()
    by = {r["file"]: r for r in rows}
    assert by["Paddle_v3.gcode"]["end_state"] == "error" and by["Paddle_v3.gcode"]["outcome"] == "failed"
    assert by["Paddle_v3.gcode"]["last_layer"] == 57
    assert by["Paddle_v2.gcode"]["end_state"] == "offline"
    assert [r["file"] for r in rows] == ["Paddle_v3.gcode", "Paddle_v2.gcode"]           # newest first


def test_attribute_all_uses_the_same_match_as_last_printed(ledger):
    names = ["Owl_Beacon.3mf", "Owl_Pip.3mf", "0.15mm layer, 1 walls, 19% infill.3mf"]
    rows = [rec("10x_Owl_Beacon_U1_5h48m.gcode", when="2025-06-23T13:00:00Z"),
            rec("0.15mm layer, 1 walls, 19% infill.3mf", when="2025-06-23T14:00:00Z"),
            rec("Owl_Beacon_again.gcode", when="2025-06-24T13:00:00Z")]
    got = last_printed.attribute_all(names, rows)
    assert [r["when"] for r in got["Owl_Beacon.3mf"]] == ["2025-06-24T13:00:00Z", "2025-06-23T13:00:00Z"]
    assert "Owl_Pip.3mf" not in got
    legacy = last_printed.attribute(names, [(r["file"], r["when"]) for r in rows])
    assert set(legacy) == set(got) and legacy["Owl_Beacon.3mf"] == got["Owl_Beacon.3mf"][0]["when"]


def test_a_ledger_that_cannot_be_read_costs_the_notes_not_the_list():
    class Broken:
        def print_records(self, limit=500):
            raise RuntimeError("locked")
    assert last_printed.records_from_ledger(Broken()) == []


# ---- reading a file --------------------------------------------------------------------------------------------
GCODE = """; HEADER_BLOCK_START
; generated by OrcaSlicer 2.4.2 on 2025-06-12 at 13:34:43
; total layer number: 109
; max_z_height: 21.80
; HEADER_BLOCK_END
G1 X1 Y1
; filament used [mm] = 5000.00
; filament used [g] = 15.00
; total filament used [g] = 15.00
; estimated printing time (normal mode) = 1h 5m 10s
; printer_model = Snapmaker U1
; printer_settings_id = Snapmaker U1 (0.4 nozzle)
"""


def test_a_gcode_file_is_read_for_printer_time_and_weight(tmp_path):
    """MUTATION: change `_BANNER` so it never matches -- `sliced_at` is None and this goes red."""
    p = tmp_path / "x.gcode"
    p.write_text(GCODE)
    f = file_facts.read_facts(p)
    assert f.is_gcode and f.printer_name == "Snapmaker U1"
    assert f.grams == 15.0 and f.time_s == 3910 and f.layers == 109 and f.height_mm == 21.8
    assert f.filament_mm == (5000.0,)
    local = time.mktime(datetime(2025, 6, 12, 13, 34, 43).timetuple())
    assert f.sliced_at == local


def test_an_unreadable_file_has_no_facts_and_does_not_raise(tmp_path):
    assert file_facts.read_facts(tmp_path / "missing.gcode") == FileFacts()
    junk = tmp_path / "junk.gcode"
    junk.write_bytes(b"\xff\xfe\x00 not gcode")
    f = file_facts.read_facts(junk)
    assert f.printer_name is None and f.sliced_at is None and f.grams is None


def test_the_read_is_cached_until_the_file_changes(tmp_path, monkeypatch):
    p = tmp_path / "c.gcode"
    p.write_text(GCODE)
    file_facts._cache.clear()
    calls = []
    real = file_facts._read
    monkeypatch.setattr(file_facts, "_read", lambda path: calls.append(path) or real(path))
    file_facts.read_facts(p)
    file_facts.read_facts(p)
    assert len(calls) == 1
    p.write_text(GCODE + "; more\n")
    file_facts.read_facts(p)
    assert len(calls) == 2


# ---- over HTTP --------------------------------------------------------------------------------------------------
@pytest.fixture
async def hub(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    home = root / "home"
    folder = home / "Documents" / "PrinterPilot"
    folder.mkdir(parents=True)
    monkeypatch.setenv("PRINTERPILOT_FOLDER_DIR", str(folder))
    files = FileBrowser(home=home, volumes=root / "Volumes", extra=[])
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    mgr.entries["u1"] = {**U1, "host": "x"}
    led = Ledger(root / "ledger.sqlite")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), library=LibraryStore(), files=files,
                  ledger=led)
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.folder, c.ledger, c.ctx = folder, led, ctx
    yield c
    await ctx.cameras.close()
    await c.close()
    store.close()
    led.close()


async def test_the_files_route_carries_a_verdict_on_every_row(hub):
    """End to end through the real route, real files and a real ledger: a failed older version, a newer one, a file
    for a printer he does not have, and a file nothing is known about. All four are listed.

    MUTATION: delete `it["verdict"] = ...` in `_folder_verdicts` -- the key is missing and this goes red."""
    (hub.folder / "Paddle_v3.gcode").write_text(GCODE)
    (hub.folder / "Paddle_v4.gcode").write_text(GCODE.replace("Snapmaker U1", "Snapmaker U1"))
    (hub.folder / "Foreign.gcode").write_text(GCODE.replace("Snapmaker U1", "Prusa MK4"))
    (hub.folder / "Mystery.stl").write_bytes(b"solid x\nendsolid x\n")
    old = time.time() - 86400
    import os
    os.utime(hub.folder / "Paddle_v3.gcode", (old, old))
    record_print(hub.ledger, "Paddle_v3.gcode", started="2025-06-27T10:00:00Z", end_state="error", layer=57)

    r = await hub.get("/v1/folder/files", headers=hub.h)
    assert r.status == 200
    by = {i["name"]: i for i in (await r.json())["items"]}
    assert set(by) == {"Paddle_v3.gcode", "Paddle_v4.gcode", "Foreign.gcode", "Mystery.stl"}
    assert all("verdict" in i for i in by.values())
    assert by["Paddle_v4.gcode"]["verdict"]["best"] is True
    assert "failed" not in by["Paddle_v4.gcode"]["verdict"]["headline"]
    assert by["Foreign.gcode"]["verdict"]["tone"] == "bad"
    assert by["Mystery.stl"]["verdict"] is None


async def test_a_failure_while_working_out_the_notes_never_loses_the_list(hub, monkeypatch):
    """MUTATION: remove the try/except in `_folder_verdicts` -- the route 500s and this goes red."""
    (hub.folder / "a_b_c.gcode").write_text(GCODE)

    def boom(*a, **k):
        raise RuntimeError("bug")
    monkeypatch.setattr(file_verdict, "build_verdicts", boom)
    r = await hub.get("/v1/folder/files", headers=hub.h)
    assert r.status == 200
    [i] = (await r.json())["items"]
    assert i["name"] == "a_b_c.gcode" and i["verdict"] is None


class FakeFilament:
    """Stands in for FilamentService.fit; records what it was asked so a test can see WHO was asked."""

    def __init__(self, verdict="wont_fit", boom=False):
        self.verdict, self.boom, self.asked = verdict, boom, []

    async def fit(self, pid, **kw):
        self.asked.append((pid, kw))
        if self.boom:
            raise RuntimeError("reel records are locked")
        return {"verdict": self.verdict, "headline": "Not enough on PLA White: it is about 20 g short."}


async def test_a_file_that_will_not_fit_the_loaded_reel_says_so_and_only_the_right_printer_was_asked(hub):
    """Sliced for the U1 (which he owns), so the U1's reel is asked; a file for a printer he does not own is never
    sent to the filament service. MUTATION: delete the `_fits_for_folder` call in `folder_files` -- red."""
    (hub.folder / "Fits_v1.gcode").write_text(GCODE)
    (hub.folder / "Foreign.gcode").write_text(GCODE.replace("Snapmaker U1", "Prusa MK4"))
    fake = hub.ctx.filament = FakeFilament()
    r = await hub.get("/v1/folder/files", headers=hub.h)
    by = {i["name"]: i for i in (await r.json())["items"]}
    texts = [f["text"] for f in by["Fits_v1.gcode"]["verdict"]["facts"]]
    assert "Not enough on PLA White: it is about 20 g short." in texts
    assert [a[0] for a in fake.asked] == ["u1"] and fake.asked[0][1] == {"need_mm": 5000.0}
    assert "filament" not in [f["kind"] for f in by["Foreign.gcode"]["verdict"]["facts"]]


async def test_a_filament_service_that_breaks_costs_the_sentence_not_the_list(hub):
    """MUTATION: remove the try/except inside `one()` in `_fits_for_folder` -- the route 500s and this goes red."""
    (hub.folder / "Fits_v1.gcode").write_text(GCODE)
    hub.ctx.filament = FakeFilament(boom=True)
    r = await hub.get("/v1/folder/files", headers=hub.h)
    assert r.status == 200
    [i] = (await r.json())["items"]
    assert i["name"] == "Fits_v1.gcode" and "filament" not in [f["kind"] for f in i["verdict"]["facts"]]


# ---- the PRINTER's own file list: where the wrong paddle was picked ---------------------------------------------
from fakes import FakeDriver  # noqa: E402


class ListingDriver(FakeDriver):
    def __init__(self, rows, pid="u1"):
        super().__init__(pid, "idle")
        self.rows = rows

    async def list_files(self):
        return self.rows


def on_printer(name, size=100, modified="2025-06-28T10:00:00Z"):
    return {"path": name, "name": name, "size": size, "modified": modified}


async def test_the_printers_own_list_says_which_paddle_is_the_good_one(hub):
    """The shape of the real mistake: near-identical names on the printer, one is the current good one.

    v3 failed at layer 57, v4 is newest, `ONE_PIECE` has no version so nothing is claimed about it. Every file is
    still in the answer. MUTATION: delete the `_annotate_printer_files` call in `get_files` -- no `verdict` key, red."""
    hub.ctx.manager.entries["u1"]["id"] = "u1"
    hub.ctx.manager.drivers["u1"] = ListingDriver([
        on_printer("Paddle_FUSED_v3.gcode", modified="2025-06-27T10:00:00Z"),
        on_printer("Paddle_FUSED_v4.gcode", modified="2025-06-29T10:00:00Z"),
        on_printer("Paddle_ONE_PIECE.gcode", modified="2025-06-29T12:00:00Z")])
    hub.ctx.manager.connected.add("u1")
    record_print(hub.ledger, "Paddle_FUSED_v3.gcode", started="2025-06-27T10:00:00Z", end_state="error", layer=57)
    r = await hub.get("/v1/printers/u1/files", headers=hub.h)
    assert r.status == 200
    by = {i["name"]: i for i in await r.json()}
    assert set(by) == {"Paddle_FUSED_v3.gcode", "Paddle_FUSED_v4.gcode", "Paddle_ONE_PIECE.gcode"}
    assert by["Paddle_FUSED_v4.gcode"]["verdict"]["best"] is True
    assert by["Paddle_FUSED_v4.gcode"]["verdict"]["headline"] == (
        "Newest version (v4) of this model.")
    v3 = by["Paddle_FUSED_v3.gcode"]["verdict"]
    assert not v3["headline"].startswith("Failed") and v3["best"] is False
    assert "older" in [f["kind"] for f in v3["facts"]]
    assert by["Paddle_ONE_PIECE.gcode"]["verdict"] is None          # nothing recorded, nothing said


async def test_a_print_on_another_printer_is_not_attributed_to_this_ones_file(hub):
    """The ledger match is by exact name AND this printer. MUTATION: drop the `rec.get("printer_id") == pid` test --
    the U1's file would be told it failed on the SV08, and this goes red."""
    hub.ctx.manager.drivers["u1"] = ListingDriver([on_printer("Box.gcode")])
    hub.ctx.manager.connected.add("u1")
    record_print(hub.ledger, "Box.gcode", started="2025-06-27T10:00:00Z", end_state="error", layer=5, printer="sv08")
    [row] = await (await hub.get("/v1/printers/u1/files", headers=hub.h)).json()
    assert row["verdict"] is None


async def test_file_facts_are_used_only_when_the_folder_has_the_same_file(hub):
    """A folder file with the same name AND size is the file the hub uploaded, so its facts apply; the same name at
    another size is a different file and is never read as this one.

    MUTATION: drop the `twin.get("size") == r.get("size")` test -- the second row gets the first's facts, red."""
    (hub.folder / "Fused_PLA_5h.gcode").write_text(GCODE.replace("Snapmaker U1", "Prusa MK4"))
    size = (hub.folder / "Fused_PLA_5h.gcode").stat().st_size
    (hub.folder / "Other_PLA_5h.gcode").write_text(GCODE)
    hub.ctx.manager.drivers["u1"] = ListingDriver([on_printer("Fused_PLA_5h.gcode", size=size),
                                                   on_printer("Other_PLA_5h.gcode", size=size + 1)])
    hub.ctx.manager.connected.add("u1")
    by = {i["name"]: i for i in await (await hub.get("/v1/printers/u1/files", headers=hub.h)).json()}
    wrong = by["Fused_PLA_5h.gcode"]["verdict"]["facts"][0]
    assert wrong["kind"] == "wrong_printer" and "this is your Snapmaker U1" in wrong["text"] and wrong["fix"]
    assert by["Other_PLA_5h.gcode"]["verdict"] is None


async def test_a_file_for_this_printer_is_not_told_so(hub):
    """Being on the printer already says it. MUTATION: emit `sliced_for` in the `this_printer` branch -- red."""
    (hub.folder / "Mine_PLA_5h.gcode").write_text(GCODE)
    size = (hub.folder / "Mine_PLA_5h.gcode").stat().st_size
    hub.ctx.manager.drivers["u1"] = ListingDriver([on_printer("Mine_PLA_5h.gcode", size=size)])
    hub.ctx.manager.connected.add("u1")
    [row] = await (await hub.get("/v1/printers/u1/files", headers=hub.h)).json()
    assert "sliced_for" not in [f["kind"] for f in row["verdict"]["facts"]]
    assert "wrong_printer" not in [f["kind"] for f in row["verdict"]["facts"]]


async def test_a_failure_in_the_notes_never_loses_the_printers_list(hub, monkeypatch):
    """MUTATION: remove the try/except in `get_files` -- 500, red."""
    hub.ctx.manager.drivers["u1"] = ListingDriver([on_printer("a_b.gcode")])
    hub.ctx.manager.connected.add("u1")

    def boom(*a, **k):
        raise RuntimeError("bug")
    monkeypatch.setattr(file_verdict, "build_verdicts", boom)
    r = await hub.get("/v1/printers/u1/files", headers=hub.h)
    assert r.status == 200 and [i["name"] for i in await r.json()] == ["a_b.gcode"]


def test_an_older_slice_from_another_year_says_the_year():
    """MUTATION: drop the year from `when` in `_slices` -- red."""
    items = [item("Dragon_PLA_5h.gcode"), item("Dragon_PLA_5h10m.gcode")]
    t_new = time.mktime(datetime(2023, 11, 21, 12, 0).timetuple())
    facts = {"Dragon_PLA_5h.gcode": gfacts(sliced=t_new - 86400), "Dragon_PLA_5h10m.gcode": gfacts(sliced=t_new, grams=66)}
    got = build(items, facts)
    assert "21 Nov 2023" in got["Dragon_PLA_5h.gcode"]["headline"]


def test_the_file_printing_right_now_says_printing_now_not_did_not_see_how_it_ended():
    """The Macaroon file on a Snapmaker U1: its newest ledger row is the run IN PROGRESS (no end yet), and the note read "Printed ...
    but the app did not see how it ended" while it was printing. MUTATION: drop `printing_now` from `build_verdicts` -- red."""
    name = "Macaroon fidget-U1-9up.gcode"
    prints = {name: [rec(name, when="2025-07-08T08:00:00Z", end=None, layer=168),
                     rec(name, when="2025-06-30T08:00:00Z", end="complete")]}
    v = file_verdict.build_verdicts([item(name)], {name: gfacts()}, prints, [U1], None, this_printer=U1,
                                    printing_now=name)[name]
    assert v["headline"] == "Printing now on this printer."
    texts = " ".join(f["text"] for f in v["facts"])
    assert "did not see how it ended" not in texts
    assert "Printed successfully" not in texts, "no outcome lines on files any more"
    # A Bambu job is named without its .3mf, and the file may sit in a folder.
    w = file_verdict.build_verdicts([item("/cache/Dragon.gcode.3mf")], {}, {}, [U1], None, printing_now="Dragon")
    assert w["/cache/Dragon.gcode.3mf"]["headline"] == "Printing now on this printer."
    # Once it is not printing, nothing is said about an unknown end either.
    x = file_verdict.build_verdicts([item(name)], {name: gfacts()}, {name: prints[name][:1]}, [U1], None, this_printer=U1)[name]
    assert "did not see how it ended" not in " ".join(f["text"] for f in x["facts"])
