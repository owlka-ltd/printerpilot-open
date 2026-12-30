"""WHICH BUILD PLATE (AND SO WHICH BED TEMPERATURE) A SLICE GETS, PER PRINTER.

THE INCIDENT. Orca's CLI sliced an SV08 for the Cool Plate at 35 C and the print did not stick. Measured again on Orca 2.4.2 by
slicing a 20 mm cube through the runner with no override at all:

    SV08 Max   Cool Plate, bed 35 C        U1   Cool Plate, bed 0 C (M140 S0)        A1   Cool Plate, bed 35 C

``slicer/plates.py`` now chooses the plate from ``printer_limits.json`` (what the user's own files for each printer used). The first
block here is pure and always runs. The second slices a cube on the REAL OrcaSlicer, through the real SlicerService and the real
Sovol / Snapmaker / BBL profiles, and reads the bed temperature out of the G-code the printer would be sent. It skips where there is
no Orca (CI), exactly as ``test_orca_real.py`` does.
"""
import asyncio
import os
import re
import struct
from pathlib import Path

import pytest

from printerpilot_hub import limits
from printerpilot_hub.slicer import plates, runner
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor
from printerpilot_hub.slicer.service import SlicerService

SV08 = {"id": "sv08-max", "name": "SV08 Max", "family": "moonraker", "brand": "Sovol", "model": "SV08 Max",
        "shape": "corexy_enclosed"}
U1 = {"id": "u1", "name": "Snapmaker U1", "family": "moonraker", "brand": "Snapmaker", "model": "U1",
      "shape": "toolchanger"}
A1 = {"id": "a1", "name": "Bambu A1", "family": "bambu", "brand": "Bambu Lab", "model": "A1", "shape": "open_frame"}


# ------------------------------------------------------------------------------------------ pure: the decision
def test_each_printer_in_the_table_names_its_plate_and_says_where_that_came_from():
    for printer, plate in ((SV08, "High Temp Plate"), (U1, "Textured PEI Plate"), (A1, "Textured PEI Plate")):
        c = plates.choose(printer, {}, {}, {})
        assert c.set_to == {"curr_bed_type": plate} and c.plate == plate, printer["id"]
        assert any(plate in n and "Cool Plate" in n for n in c.notes), "the customer is told what was chosen and why"
    entry = limits.model_for(SV08)["default_bed_plate"]
    assert entry["basis"] == "owner" and "22 of 22" in entry["source"], "a table value without its evidence is a guess"


def test_the_customers_own_plate_is_never_overridden_by_the_default():
    assert plates.choose(SV08, {}, {}, {"curr_bed_type": "Cool Plate"}).set_to == {}
    assert plates.choose(SV08, {}, {"curr_bed_type": "Textured PEI Plate"}, {}).set_to == {}, "a preset that states one wins"
    assert plates.choose(SV08, {}, {}, {"curr_bed_type": "Cool Plate"}).plate == "Cool Plate"


def test_a_printer_not_in_the_table_uses_its_own_profiles_default_and_otherwise_is_left_alone():
    other = {"id": "x", "family": "moonraker", "brand": "Acme", "model": "Z9"}
    assert plates.choose(other, {"default_bed_type": ["Engineering Plate"]}, {}, {}).set_to == \
        {"curr_bed_type": "Engineering Plate"}
    c = plates.choose(other, {}, {}, {})
    assert c.set_to == {} and c.plate is None and c.notes == [], "no data, no invention"


def test_when_the_runner_cannot_place_the_key_the_slice_still_runs_and_the_customer_is_told():
    """The runner REFUSES a key no preset holds and the catalogue does not list. Setting it blindly would turn a wrong
    default into a failed slice."""
    c = plates.choose(SV08, {}, {}, {}, can_set=False)
    assert c.set_to == {} and any("Cool Plate" in n and "bed temperature" in n for n in c.notes)


def test_a_plate_the_filament_has_no_temperature_for_is_called_out_as_a_cold_bed():
    cold = {"textured_plate_temp_initial_layer": ["0"], "textured_plate_temp": ["0"]}
    c = plates.choose(U1, {}, cold, {})
    assert any("bed will stay cold" in n for n in c.notes)
    warm = {"textured_plate_temp_initial_layer": ["65"], "textured_plate_temp": ["65"]}
    assert not any("cold" in n for n in plates.choose(U1, {}, warm, {}).notes)
    other = {"id": "x", "family": "moonraker", "brand": "Acme", "model": "Z9"}
    assert not any("cold" in n for n in plates.choose(other, {"default_bed_type": "Cool Plate"}, cold, {}).notes), \
        "an unknown printer may have no heated bed, so it is not told"


def test_a_u1_pla_with_no_textured_temperature_gets_the_owners_65_and_nothing_else_does():
    cold_pla = {"textured_plate_temp_initial_layer": ["0"], "textured_plate_temp": ["0"], "filament_type": ["PLA"]}
    c = plates.choose(U1, {}, cold_pla, {})
    assert c.set_to == {"curr_bed_type": "Textured PEI Plate", "textured_plate_temp": "65",
                        "textured_plate_temp_initial_layer": "65"}
    assert any("so I used 65°C" in n for n in c.notes) and not any("stay cold" in n for n in c.notes)
    petg = {**cold_pla, "filament_type": ["PETG"]}
    assert "textured_plate_temp" not in plates.choose(U1, {}, petg, {}).set_to, "the 65 C evidence is PLA only"
    theirs = plates.choose(U1, {}, cold_pla, {"textured_plate_temp_initial_layer": "0"})
    assert "textured_plate_temp_initial_layer" not in theirs.set_to, "a temperature the customer states is theirs"
    assert "textured_plate_temp" not in plates.choose(SV08, {}, {**cold_pla}, {}).set_to, \
        "only a printer whose table carries the owner's figure is filled"


# ------------------------------------------------------------------------------------------ real Orca
ORCA = runner.orca_binary()
needs_orca = pytest.mark.skipif(
    not (os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Sovol")),
    reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")

CASES = {
    "sv08": (SV08, "Sovol", "Sovol SV08 MAX 0.4 nozzle", "0.20mm Standard @Sovol SV08 MAX 0.4 nozzle",
             "Generic PLA @Sovol SV08 MAX", "High Temp Plate", 65),
    "u1": (U1, "Snapmaker", "Snapmaker U1 (0.4 nozzle)", "0.20 Standard @Snapmaker U1 (0.4 nozzle)",
           "Snapmaker PLA @U1", "Textured PEI Plate", 65),
    "a1": (A1, "BBL", "Bambu Lab A1 0.4 nozzle", "0.20mm Standard @BBL A1", "Bambu PLA Basic @BBL A1",
           "Textured PEI Plate", 65),
}


def cube_stl(path: Path, side=20.0) -> Path:
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
    tris = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7),
            (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    with path.open("wb") as f:
        f.write(b"\0" * 80 + struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0, 0, 0))
            for i in t:
                f.write(struct.pack("<3f", *[c * side for c in v[i]]))
            f.write(b"\0\0")
    return path


async def slice_job(tmp_path, key, overrides=None):
    printer, vendor, machine, process, filament, *_ = CASES[key]
    # orca_path asked at call time: `PRINTERPILOT_TEST_ORCA=2.4.2` sets the way-back flag per test, after import.
    svc = SlicerService(profiles=ProfileStore(), orca_path=runner.orca_binary(), timeout_s=180)
    job = await svc.submit({"model_path": str(cube_stl(tmp_path / "cube.stl")), "vendor": vendor, "machine": machine,
                            "process": process, "filament": filament, "overrides": overrides or {}}, printer=printer)
    for _ in range(1800):
        if job.state in ("done", "failed", "done_with_violations"):
            break
        await asyncio.sleep(0.1)
    return job


async def slice_for(tmp_path, key, overrides=None):
    job = await slice_job(tmp_path, key, overrides)
    assert job.state == "done", (job.state, job.message)
    g = Path(job.result.gcode_path).read_text(errors="replace")
    return job, g


def header(g, key):
    m = re.search(rf"^; {key} = (.*)$", g, re.M)
    return m.group(1) if m else None


@needs_orca
@pytest.mark.parametrize("key", list(CASES))
async def test_a_plain_slice_for_each_printer_uses_that_printers_plate_and_bed(tmp_path, key):
    *_, plate, bed = CASES[key]
    job, g = await slice_for(tmp_path, key)
    assert header(g, "curr_bed_type") == plate
    assert header(g, "first_layer_bed_temperature") == str(bed)
    heats = re.findall(r"^M1[49]0 S(\d+)", g, re.M)
    assert heats and all(int(h) == bed for h in heats[:2]), heats[:4]           # what the printer is actually told
    assert any(plate in w for w in job.warnings), "the customer is told which plate was used"


@needs_orca
async def test_the_u1s_bundled_pla_gets_owners_own_65_degree_bed_instead_of_a_cold_one(tmp_path):
    """The bundled Snapmaker PLA @U1 has NO Textured PEI temperature, so the U1's plate alone gives M140 S0. Previously, that sliced
    with a "bed will stay cold" warning. Under the 50 C rule (bed_floor.py) it would be refused, so the table's owner figure
    (printer_limits.json `pla_bed_temp_c`, 65 C from a Snapmaker U1 files) fills it, and says so."""
    job, g = await slice_for(tmp_path, "u1")
    assert header(g, "curr_bed_type") == "Textured PEI Plate"
    heats = re.findall(r"^M1[49]0 S(\d+)", g, re.M)
    assert heats and int(heats[0]) == 65, heats[:4]
    assert any("so I used 65°C" in w for w in job.warnings), job.warnings


@needs_orca
async def test_a_u1_temperature_the_customer_states_is_theirs_and_a_cold_one_is_refused(tmp_path):
    job = await slice_job(tmp_path, "u1", {"textured_plate_temp": "40", "textured_plate_temp_initial_layer": "40"})
    assert job.state == "failed" and "40°C" in job.message and "under 50°C" in job.message, job.message


@needs_orca
async def test_the_sv08_is_not_left_on_orcas_35_degree_cool_plate(tmp_path):
    """The print, named. If this fails the SV08 is back on a 35 C bed under PLA."""
    _, g = await slice_for(tmp_path, "sv08")
    assert header(g, "curr_bed_type") != "Cool Plate" and "M190 S35" not in g and "M140 S35" not in g
    assert "M190 S65" in g


@needs_orca
async def test_an_explicit_plate_from_the_customer_is_still_honoured(tmp_path):
    _, g = await slice_for(tmp_path, "sv08", {"curr_bed_type": "Textured PEI Plate"})
    assert header(g, "curr_bed_type") == "Textured PEI Plate" and header(g, "first_layer_bed_temperature") == "55"


@needs_orca
async def test_an_explicit_cool_plate_is_honoured_and_then_refused_because_its_bed_is_35(tmp_path):
    """No exception for a plate the customer chose. Orca slices the Cool Plate as asked, the finished file heats the bed to 35
    C, and the slice fails in words naming that temperature."""
    job = await slice_job(tmp_path, "sv08", {"curr_bed_type": "Cool Plate"})
    assert job.state == "failed" and "35°C" in job.message and "under 50°C" in job.message, job.message


# ------------------------------------------------------------------------------------------------ no brim unless asked
def test_no_brim_unless_he_asked_and_a_brim_he_asked_for_says_why():
    """The stock SV08 MAX profile's auto_brim put a brim on his 255% dragon. MUTANT: return ``Choice(plate=None)``
    from ``plates.brim``."""
    c = plates.brim({"brim_type": "auto_brim"}, {})
    assert c.set_to == {"brim_type": "no_brim"}
    assert c.notes and "No brim" in c.notes[0] and "automatic" in c.notes[0] and "Turn Brim on" in c.notes[0]
    quiet = plates.brim({"brim_type": "no_brim"}, {})
    assert quiet.set_to == {"brim_type": "no_brim"} and quiet.notes == []
    asked = plates.brim({"brim_type": "auto_brim"}, {"brim_type": "outer_only"})
    assert asked.set_to == {} and asked.notes == ["Brim: outside-only, because you asked for one."]
    assert plates.brim({}, {"brim_type": "no_brim"}).set_to == {}
    # A preset with no brim setting gets Orca's default automatic brim, so turning it off is said too (the U1's profile).
    silent = plates.brim({}, {})
    assert silent.set_to == {"brim_type": "no_brim"} and silent.notes and "automatic" in silent.notes[0]


@needs_orca
async def test_a_plain_sv08_slice_has_no_brim_and_a_brim_he_asks_for_is_kept(tmp_path):
    """The real Orca on the SV08 Max's stock profile. MUTANT: drop ``brim_choice.set_to`` in ``SlicerService.submit``."""
    (tmp_path / "plain").mkdir()
    (tmp_path / "asked").mkdir()
    _, g = await slice_for(tmp_path / "plain", "sv08")
    assert header(g, "brim_type") == "no_brim"
    job, g2 = await slice_for(tmp_path / "asked", "sv08", {"brim_type": "outer_only"})
    assert header(g2, "brim_type") == "outer_only"
    assert any("because you asked for one" in w for w in job.warnings), job.warnings
