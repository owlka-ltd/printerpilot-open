"""Filament profile finder against the REAL OrcaSlicer profiles and binary (measured on 2.4.2). Skipped without them.

PINNED, each with the MUTATION that makes its test fail:
  * real names are found first: "esun petg", "bambu pla basic", "polymaker polyterra pla", "sunlu silk" (MUTATION: drop
    the `covered` term from `score`, or the `missed == 0` filter);
  * a Bambu printer's variant is NOT compatible with the U1 as it is, Orca's shared-library one is (MUTATION: make
    `_fits` return True);
  * an imported Bambu-made profile becomes a preset the real Orca slices for the U1, with the filament's nozzle
    temperature and a bed of at least 50 C, and the G-code says so (MUTATION: write `want` instead of `FLOOR_C` in the
    plate loop of `build_import`, then slice on the Cool Plate: the runner refuses the 35 C file).
"""
import os
import re
from pathlib import Path

import pytest

from printerpilot_hub.slicer import profile_finder as pf
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import default_root, has_vendor
from printerpilot_hub.slicer.service import SlicerService

ORCA = runner.orca_binary()
pytestmark = pytest.mark.skipif(
    not (os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Snapmaker")
         and has_vendor(default_root(), "BBL")),
    reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")

U1 = {"id": "u1", "name": "Snapmaker U1", "family": "moonraker", "brand": "Snapmaker", "model": "U1",
      "shape": "toolchanger"}
MAX = {"id": "max", "name": "SV08 Max", "family": "moonraker", "brand": "Sovol", "model": "SV08 MAX"}


@pytest.fixture(scope="module")
def svc():
    return SlicerService()


def first(svc, q, printer=None):
    return pf.search(svc.profiles(), q, printer, limit=5)["results"]


def test_real_filaments_are_found_first(svc):
    assert first(svc, "esun petg")[0]["name"] == "eSUN PETG"
    assert first(svc, "Bambu PLA Basic")[0]["name"] == "Bambu PLA Basic"
    assert first(svc, "pla basic bambu")[0]["name"] == "Bambu PLA Basic"
    top = first(svc, "Polymaker PolyTerra PLA")[0]
    assert (top["name"], top["brand"]) == ("PolyTerra PLA", "Polymaker")
    silk = first(svc, "sunlu silk")
    assert silk[0]["name"] == "SUNLU Silk PLA+"
    assert all("silk" in h["name"].lower() and h["brand"] == "SUNLU" for h in silk), "every word must match"
    assert first(svc, "polymaker pla pro")[0]["name"] == "Polymaker PLA Pro"


def test_compatibility_with_the_u1_is_what_orca_would_accept(svc):
    st = svc.profiles()
    pv = pf.printer_view(st, U1)
    bambu = next(e for e in pf.catalogue(st).entries if e.display == "Bambu PLA Basic")
    x1c = next(v for v in bambu.variants if v.name == "Bambu PLA Basic @BBL X1C")
    shared = next(v for v in bambu.variants if v.vendor == "OrcaFilamentLibrary")
    assert not pf._fits(x1c, pv.machines) and pf._fits(shared, pv.machines)
    k2 = first(svc, "esun petg-basic", MAX)[0]
    assert k2["name"] == "eSUN PETG-Basic" and k2["compatible"] is False and k2["importable"] is True


async def test_an_imported_bambu_profile_slices_on_the_real_orca_for_the_u1_with_a_warm_bed(svc, tmp_path):
    from test_orca_real import cube_stl
    st = svc.profiles()
    schema = svc.schema()
    known = (lambda k: k in schema.keys and bool(schema.keys[k].settable)) if schema else (lambda k: True)
    imp = pf.build_import(st, pf.printer_view(st, U1), "BBL", "Bambu PLA Basic @BBL X1C", known)
    assert imp.overrides["cool_plate_temp"] == ["50"], "Bambu's 35 C Cool Plate is raised"
    m = st.resolve("Snapmaker", "machine", "Snapmaker U1 (0.4 nozzle)")
    p = st.resolve("Snapmaker", "process", "0.20 Standard @Snapmaker U1 (0.4 nozzle)")
    f = st.resolve("Snapmaker", "filament", imp.parent.name)
    # the Cool Plate on purpose: it is the plate whose Orca default (35 C) failed a print
    ov = {**imp.overrides, "curr_bed_type": "Cool Plate"}
    r = await runner.slice(cube_stl(tmp_path / "cube.stl"), m, p, [f], ov, {}, store=st, workdir=tmp_path / "job",
                           datadir=tmp_path / "orca-data", timeout_s=180)
    assert r.ok, r.error and (r.error.message, r.error.stderr)
    g = Path(r.gcode_path).read_text(errors="replace")
    beds = [int(x) for x in re.findall(r"^M1[49]0 S(\d+)", g, re.M)]
    assert beds and min(b for b in beds if b) >= 50, beds
    assert re.search(r"^; curr_bed_type = Cool Plate", g, re.M) and re.search(r"^; cool_plate_temp = 50", g, re.M)
    assert re.search(r"^; nozzle_temperature = 220", g, re.M), "Bambu PLA Basic's own 220 C"
