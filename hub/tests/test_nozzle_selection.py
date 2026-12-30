"""The nozzle is a property of the PRINTER, not of the file.

Before this, `choose_machine` took the nozzle the FILE was authored for, so a 0.6 file was sliced with the 0.6 profile for a
printer fitted with 0.4: 0.6 line widths and layer limits through a 0.4 nozzle, over-extruding every line, and nothing said
why. The profile is now chosen from what the printer reports per extruder, a mismatch is a warning (never a refusal), and an
unreadable printer is a visible fallback."""
import asyncio

import pytest

from printerpilot_hub import nozzle_text
from printerpilot_hub.adapt import engine as E
from printerpilot_hub.adapt import plan
from printerpilot_hub.drivers import moonraker
from printerpilot_hub.drivers.base import Unsupported
from adapt_helpers import U1, a1_settings, loaded_u1, make_3mf, make_service


def M(name, nozzles):
    return {"name": name, "vendor": "Snapmaker", "printer_variant": "x", "nozzle_diameter": [str(n) for n in nozzles]}


U1_PRESETS = {"machine": [M("U1 0.2", [0.2] * 4), M("U1 0.4", [0.4] * 4), M("U1 0.6", [0.6] * 4), M("U1 0.8", [0.8] * 4),
                          M("U1 0.4+0.6", [0.4, 0.4, 0.6, 0.6])]}


# ------------------------------------------------------------------------------------------ what the printer reports
def test_the_printer_reports_every_extruders_nozzle_and_the_single_number_is_derived_from_the_list():
    cfg = {"extruder": {"nozzle_diameter": 0.4}, "extruder1": {"nozzle_diameter": 0.4},
           "extruder2": {"nozzle_diameter": 0.6}, "extruder3": {"nozzle_diameter": 0.6}}
    assert moonraker.nozzles_from_config(cfg) == [0.4, 0.4, 0.6, 0.6]
    assert moonraker.nozzle_from_config(cfg)["diameter_mm"] is None            # no single nozzle: the list is the answer
    same = {k: {"nozzle_diameter": 0.4} for k in ("extruder", "extruder1")}
    assert moonraker.nozzles_from_config(same) == [0.4, 0.4] and moonraker.nozzle_from_config(same)["diameter_mm"] == 0.4


def test_a_printer_that_states_no_nozzle_is_unsupported_not_zero():
    with pytest.raises(Unsupported):
        moonraker.nozzles_from_config({"extruder": {}})


# ------------------------------------------------------------------------------------------ choosing the profile
def test_a_06_file_on_a_04_printer_gets_the_04_profile_and_a_sentence_saying_so():
    """THE BAD-PRINT GENERATOR. MUTATION: swap choose_machine back to selecting by the file's nozzle; this fails."""
    v, name, note = plan.choose_machine(U1_PRESETS, 0.6, [0.4] * 4, "Snapmaker U1")
    assert name == "U1 0.4"
    assert "0.6mm" in note and "0.4mm" in note and "profile for the nozzles your printer has" in note


def test_a_file_that_matches_the_fitted_nozzle_says_nothing():
    assert plan.choose_machine(U1_PRESETS, 0.4, [0.4] * 4, "Snapmaker U1")[1:] == ("U1 0.4", "")


def test_mixed_nozzles_on_a_toolchanger_pick_the_mixed_profile():
    assert plan.choose_machine(U1_PRESETS, None, [0.4, 0.4, 0.6, 0.6], "Snapmaker U1")[1] == "U1 0.4+0.6"
    note = plan.choose_machine(U1_PRESETS, 0.4, [0.4, 0.4, 0.6, 0.6], "Snapmaker U1")[2]
    assert "different nozzles" in note and "tool 3 0.6mm" in note


def test_a_nozzle_combination_with_no_profile_proceeds_with_the_closest_and_says_so():
    v, name, note = plan.choose_machine(U1_PRESETS, None, [0.4, 0.8, 0.8, 0.8], "Snapmaker U1")
    assert name in ("U1 0.8", "U1 0.4+0.6") and "no profile for exactly that" in note and "closest" in note


def test_an_unreadable_printer_falls_back_to_the_files_nozzle_and_says_it_did():
    v, name, note = plan.choose_machine(U1_PRESETS, 0.6, None, "Snapmaker U1")
    assert name == "U1 0.6" and "could not read which nozzle" in note and "0.6mm nozzle this file was made for" in note


def test_an_unreadable_printer_and_a_silent_file_assume_04_aloud():
    v, name, note = plan.choose_machine(U1_PRESETS, None, None, "Snapmaker U1")
    assert name == "U1 0.4" and "so I assumed 0.4mm" in note and "does not say which it was made for" in note


def test_the_preflight_check_and_the_adapt_note_use_the_same_words():
    """One sentence, in nozzle_text. MUTATION: give preflight its own copy of the text; this fails."""
    from printerpilot_hub import preflight
    said = nozzle_text.mismatch_sentence(0.6, [0.4], "Snapmaker U1")
    f = preflight.check_nozzle(type("F", (), {"nozzle_mm": 0.4, "name": "Snapmaker U1", "missing": {}})(),
                               type("O", (), {"nozzle_mm": 0.6})())
    assert f.sentence == said
    assert said in plan.choose_machine(U1_PRESETS, 0.6, [0.4] * 4, "Snapmaker U1")[2]


# ------------------------------------------------------------------------------------------ through the adapt answer
@pytest.fixture
def eng(tmp_path, monkeypatch):
    return E.AdaptEngine(make_service(tmp_path, monkeypatch)[0], poll_s=0.01)


def target(nozzles):
    return E.PrinterTarget("u1", "U1", U1, [loaded_u1()[0]], nozzles)


async def test_the_adapt_answer_warns_when_the_file_was_made_for_another_nozzle(eng, tmp_path):
    src = make_3mf(tmp_path / "a.3mf", a1_settings(nozzle_diameter=["0.6"]))
    r = await eng.adapt(src, target([0.4] * 4), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert any("0.6mm nozzle" in w and "0.4mm" in w for w in r.to_dict()["warnings"]), r.warnings


async def test_the_adapt_answer_says_when_it_could_not_read_the_printers_nozzle(eng, tmp_path):
    src = make_3mf(tmp_path / "a.3mf", a1_settings(nozzle_diameter=["0.4"]))
    r = await eng.adapt(src, target(None), workdir=tmp_path / "w")
    assert r.status == "ready", r.reason
    assert any("could not read which nozzle" in w for w in r.to_dict()["warnings"]), r.warnings


async def test_a_matching_nozzle_adds_no_warning(eng, tmp_path):
    src = make_3mf(tmp_path / "a.3mf", a1_settings(nozzle_diameter=["0.4"]))
    r = await eng.adapt(src, target([0.4] * 4), workdir=tmp_path / "w")
    assert not any("nozzle" in w for w in r.warnings), r.warnings


# ------------------------------------------------------------------------------------------ the server's read
async def test_the_server_reads_nozzles_and_turns_every_failure_into_unknown():
    from printerpilot_hub import server
    class Drv:
        def __init__(self, v): self.v = v
        async def nozzles(self):
            if isinstance(self.v, Exception): raise self.v
            return self.v
    class Mgr:
        def __init__(self, d): self.d = d
        def get_driver(self, pid): return self.d
    class Ctx:
        def __init__(self, d): self.manager = Mgr(d)
    assert await server._fitted_nozzles(Ctx(Drv([0.4, 0.6])), "p") == [0.4, 0.6]
    assert await server._fitted_nozzles(Ctx(Drv(Unsupported("nozzle", "no"))), "p") is None
    assert await server._fitted_nozzles(Ctx(Drv(RuntimeError("boom"))), "p") is None
    assert await server._fitted_nozzles(Ctx(None), "p") is None


# ------------------------------------------------------------------------------------------ mixed nozzles must slice
from printerpilot_hub.slicer.runner import mixed_nozzle_bridge_width


def test_mixed_nozzles_pin_the_bridge_width_to_the_smallest():
    mixed = {"nozzle_diameter": ["0.4", "0.4", "0.6", "0.6"]}
    assert mixed_nozzle_bridge_width(mixed, {}) == "0.4"
    assert mixed_nozzle_bridge_width(mixed, {"bridge_line_width": "100%"}) == "0.4"      # a percent is what failed
    assert mixed_nozzle_bridge_width(mixed, {"bridge_line_width": "0.8"}) == "0.4"       # too wide for the small nozzle


def test_an_explicit_absolute_width_within_the_smallest_nozzle_is_left_alone():
    mixed = {"nozzle_diameter": ["0.4", "0.6"]}
    assert mixed_nozzle_bridge_width(mixed, {"bridge_line_width": "0.35"}) is None
    assert mixed_nozzle_bridge_width(mixed, {"bridge_line_width": ["0.4"]}) is None


def test_matching_nozzles_and_unreadable_values_are_not_touched():
    assert mixed_nozzle_bridge_width({"nozzle_diameter": ["0.4"] * 4}, {}) is None
    assert mixed_nozzle_bridge_width({"nozzle_diameter": ["x", "0.6"]}, {}) is None
    assert mixed_nozzle_bridge_width({}, {}) is None
