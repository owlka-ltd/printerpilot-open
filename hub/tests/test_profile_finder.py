"""Filament profile finder (slicer/profile_finder.py): `GET /v1/slicer/filament-profiles/search` and
`POST /v1/slicer/my-presets/from-profile`.

The Orca profiles here are a small synthetic tree of three vendors, so nothing needs OrcaSlicer; the real-Orca checks
(real names, a real slice) are in test_profile_finder_real.py.

PINNED, each with the MUTATION that makes its test fail:
  * every query word must match, in any order and case, and the filament whose own name the query covers best ranks
    first (MUTATION: drop the `missed == 0` filter in `search`; or the `covered` term in `score`);
  * the brand is searched though it is not in the profile's name ("polymaker polyterra") (MUTATION: leave `e.brand` out
    of the words `Catalogue` builds `hay` from);
  * a one-letter typo still finds it (MUTATION: delete the difflib branch of `_token_score`);
  * "compatible" is true only for a profile made for this printer or for every printer (MUTATION: make `_fits` return
    True);
  * an import onto another printer's profile keeps the filament's temperatures, flow and cooling, re-parents onto the
    printer's own profile of the same material, keeps the printer's pressure advance and caps a higher max volumetric
    speed (MUTATION: remove the `mine > theirs` cap; or copy PA_KEYS);
  * NO PLATE IS EVER UNDER 50 C: a 35 C Cool Plate becomes 50, and so does a parent's own sub-50 plate the filament does
    not name (MUTATION: write `want` instead of `FLOOR_C` in the plate loop);
  * the same profile imported twice is ONE preset (MUTATION: make `upsert_from_source` always create);
  * both routes exist (MUTATION: remove either add_* line in server.py).
"""
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app
from printerpilot_hub.slicer import profile_finder as pf
from printerpilot_hub.slicer.profiles import ProfileStore
from printerpilot_hub.slicer.service import SlicerService

from slicer_helpers import write_json

A1 = {"id": "a1", "name": "A1", "colour": "#fff", "family": "moonraker", "host": "fake.invalid", "brand": "Acme",
      "model": "A1", "shape": "corexy_enclosed"}
X1C = "Bambu Lab X1 Carbon 0.4 nozzle"
PLA_BASE = {"filament_type": ["PLA"], "filament_vendor": ["Generic"], "nozzle_temperature": ["210"],
            "nozzle_temperature_initial_layer": ["210"], "nozzle_temperature_range_low": ["190"],
            "nozzle_temperature_range_high": ["230"], "filament_flow_ratio": ["1"],
            "filament_max_volumetric_speed": ["15"], "fan_min_speed": ["100"], "pressure_advance": ["0.04"],
            "filament_density": ["1.24"], "filament_cost": ["20"], "filament_start_gcode": ["; acme start"],
            "hot_plate_temp": ["60"], "hot_plate_temp_initial_layer": ["60"], "textured_plate_temp": ["60"],
            "textured_plate_temp_initial_layer": ["60"], "cool_plate_temp": ["45"],
            "cool_plate_temp_initial_layer": ["45"], "eng_plate_temp": ["40"], "eng_plate_temp_initial_layer": ["40"]}
BAMBU_PLA = {"filament_type": ["PLA"], "filament_vendor": ["Bambu Lab"], "nozzle_temperature": ["225", "225"],
             "nozzle_temperature_initial_layer": ["225", "225"], "nozzle_temperature_range_low": ["190"],
             "nozzle_temperature_range_high": ["240"], "filament_flow_ratio": ["0.98", "0.98"],
             "filament_max_volumetric_speed": ["21", "21"], "fan_min_speed": ["60"], "pressure_advance": ["0.02"],
             "filament_density": ["1.26"], "filament_cost": ["24.99"], "filament_start_gcode": ["; bambu start"],
             "hot_plate_temp": ["55"], "hot_plate_temp_initial_layer": ["55"], "textured_plate_temp": ["55"],
             "textured_plate_temp_initial_layer": ["55"], "cool_plate_temp": ["35"],
             "cool_plate_temp_initial_layer": ["35"], "eng_plate_temp": ["0"], "eng_plate_temp_initial_layer": ["0"]}


def _vendor(root, vendor, display, filaments, machines=None, models=None):
    write_json(root / f"{vendor}.json", {
        "name": display, "version": "1", "machine_model_list": models or [], "machine_list": [
            {"name": n, "sub_path": f"machine/{n}.json"} for n in (machines or {})],
        "process_list": [], "filament_list": [{"name": n, "sub_path": f"filament/{n}.json"} for n in filaments]})
    for n, d in (machines or {}).items():
        write_json(root / vendor / "machine" / f"{n}.json", {"type": "machine", "name": n, **d})
    for n, d in filaments.items():
        write_json(root / vendor / "filament" / f"{n}.json",
                   {"type": "filament", "name": n, "from": "system", "instantiation": "true", **d})


def make_tree(root):
    _vendor(root, "Acme", "Acme", {
        "fdm_pla": {"instantiation": "false", **PLA_BASE},
        "Generic PLA @A1": {"inherits": "fdm_pla", "compatible_printers": ["Acme A1 (0.4 nozzle)"]},
        "Generic PETG @A1": {"inherits": "fdm_pla", "filament_type": ["PETG"], "nozzle_temperature": ["240"],
                             "compatible_printers": ["Acme A1 (0.4 nozzle)"]},
    }, machines={"Acme A1 (0.4 nozzle)": {"instantiation": "true", "printer_model": "Acme A1",
                                          "nozzle_diameter": ["0.4"]}},
        models=[{"name": "Acme A1", "sub_path": "machine/Acme A1.json"}])
    _vendor(root, "BBL", "Bambu Lab", {
        "Bambu PLA Basic @base": {"instantiation": "false", **BAMBU_PLA},
        "Bambu PLA Basic @BBL X1C": {"inherits": "Bambu PLA Basic @base", "compatible_printers": [X1C]},
        "Bambu PLA Basic @BBL X1C 0.2 nozzle": {"inherits": "Bambu PLA Basic @base",
                                               "compatible_printers": ["Bambu Lab X1 Carbon 0.2 nozzle"]},
        "Bambu PLA Matte @BBL X1C": {"inherits": "Bambu PLA Basic @base", "compatible_printers": [X1C]},
        "Bambu ASA @BBL X1C": {"inherits": "Bambu PLA Basic @base", "filament_type": ["ASA"],
                               "compatible_printers": [X1C]},
    })
    _vendor(root, "OrcaFilamentLibrary", "Orca Filament Library", {
        "eSUN PETG @System": {**PLA_BASE, "filament_type": ["PETG"], "filament_vendor": ["eSUN"],
                              "nozzle_temperature": ["240"], "hot_plate_temp": ["70"], "cool_plate_temp": ["0"],
                              "cool_plate_temp_initial_layer": ["0"], "eng_plate_temp": ["70"],
                              "eng_plate_temp_initial_layer": ["70"], "compatible_printers": []},
        "eSUN PETG+HS @System": {**PLA_BASE, "filament_type": ["PETG"], "filament_vendor": ["eSUN"],
                                 "compatible_printers": []},
        "PolyTerra PLA @System": {**PLA_BASE, "filament_vendor": ["Polymaker"], "compatible_printers": []},
        "SUNLU Silk PLA+ @System": {**PLA_BASE, "filament_vendor": ["SUNLU"], "compatible_printers": []},
        "SUNLU PLA+ @System": {**PLA_BASE, "filament_vendor": ["SUNLU"], "compatible_printers": []},
        "PolyLite PLA Pro @System": {**PLA_BASE, "filament_vendor": ["Polymaker"], "compatible_printers": []},
        "Polymaker PLA Pro @System": {**PLA_BASE, "filament_vendor": ["Polymaker"], "compatible_printers": []},
    })
    return root


@pytest.fixture
def store(tmp_path):
    return ProfileStore(make_tree(tmp_path / "profiles"))


def names(out):
    return [h["name"] for h in out["results"]]


def known(_k):
    return True


# ---- search ------------------------------------------------------------------------------------------------------
def test_real_shaped_names_rank_first_whatever_the_order_and_case(store):
    assert names(pf.search(store, "esun petg"))[:2] == ["eSUN PETG", "eSUN PETG+HS"]
    assert names(pf.search(store, "PETG ESUN"))[0] == "eSUN PETG"
    b = pf.search(store, "bambu pla basic")["results"]
    assert b[0]["name"] == "Bambu PLA Basic" and b[0]["variants"] == 2, "a filament's nozzle variants are one hit"
    assert names(pf.search(store, "pla basic bambu"))[0] == "Bambu PLA Basic"
    assert names(pf.search(store, "sunlu silk")) == ["SUNLU Silk PLA+"], "every word must match"
    assert names(pf.search(store, "sunlu pla+"))[0] == "SUNLU PLA+"
    # both are Polymaker PLA Pro by brand; the one whose OWN name is all three words wins over the shorter name
    assert names(pf.search(store, "polymaker pla pro"))[:2] == ["Polymaker PLA Pro", "PolyLite PLA Pro"]


def test_the_brand_is_searched_though_it_is_not_in_the_name(store):
    assert names(pf.search(store, "polymaker polyterra")) == ["PolyTerra PLA"]
    assert "PolyLite PLA Pro" in names(pf.search(store, "polymaker pla"))


def test_a_typo_still_finds_it(store):
    assert names(pf.search(store, "polymker polyterra")) == ["PolyTerra PLA"]


def test_nothing_matching_is_an_empty_answer_and_no_words_is_refused(store):
    assert pf.search(store, "zzzz qqqq")["results"] == []
    with pytest.raises(pf.FinderError) as e:
        pf.search(store, "  ")
    assert e.value.status == 422


def test_compatible_means_made_for_this_printer_or_for_every_printer(store):
    by = {h["name"]: h for h in pf.search(store, "pla", A1, limit=50)["results"]}
    assert by["Generic PLA"]["compatible"] is True
    assert by["PolyTerra PLA"]["compatible"] is True, "Orca's shared library is for every printer"
    bambu = by["Bambu PLA Basic"]
    assert bambu["compatible"] is False and bambu["importable"] is True
    assert any("Made for Bambu Lab printers (Bambu Lab X1 Carbon)" in n and "adapt it to your A1" in n
               for n in bambu["notes"]), bambu["notes"]
    assert any("Cool Plate 35°C" in n and "uses 50°C" in n for n in bambu["notes"])
    asa = pf.search(store, "bambu asa", A1)["results"][0]
    assert asa["compatible"] is False and asa["importable"] is False and "no ASA" in asa["notes"][0]
    assert bambu["bed_c"]["Cool Plate"] == {"first_layer": 35.0, "other_layers": 35.0}
    assert bambu["nozzle_c"]["other_layers"] == 225.0 and bambu["density_g_cm3"] == 1.26


# ---- import ------------------------------------------------------------------------------------------------------
def imp(store, profile, vendor=""):
    return pf.build_import(store, pf.printer_view(store, A1), vendor, profile, known)


def test_an_import_onto_another_printer_keeps_the_filament_and_takes_the_printer(store):
    i = imp(store, "Bambu PLA Basic @BBL X1C", "BBL")
    assert (i.parent.name, i.parent.how) == ("Generic PLA @A1", "generic"), "re-parented onto a profile Orca accepts"
    ov = i.overrides
    assert ov["nozzle_temperature"] == ["225"] and ov["nozzle_temperature_initial_layer"] == ["225"]
    assert ov["filament_flow_ratio"] == ["0.98"] and ov["fan_min_speed"] == ["60"]
    assert ov["filament_density"] == ["1.26"] and ov["filament_cost"] == ["24.99"]
    assert "filament_max_volumetric_speed" not in ov, "21 mm³/s on an X1C is capped at the A1 profile's 15"
    assert "pressure_advance" not in ov and "filament_start_gcode" not in ov
    kept = {k["key"] for k in i.kept}
    assert {"filament_max_volumetric_speed", "pressure_advance"} <= kept
    assert i.name == "Bambu PLA Basic"


def test_no_plate_is_ever_under_50(store):
    i = imp(store, "Bambu PLA Basic @BBL X1C", "BBL")
    ov = i.overrides
    assert ov["cool_plate_temp"] == ["50"] and ov["cool_plate_temp_initial_layer"] == ["50"], "35 C Cool Plate raised"
    assert ov["eng_plate_temp"] == ["50"], "the filament skips this plate and the parent's 40 C is raised too"
    assert ov["hot_plate_temp"] == ["55"]
    assert any("Cool Plate 35°C" in n and "uses 50°C" in n for n in i.notes)
    merged = {**pf.ProfileStore.resolve(store, "Acme", "filament", "Generic PLA @A1").settings, **ov}
    from printerpilot_hub.slicer.spool_preset import PLATE_KEYS
    for k, _ in PLATE_KEYS:
        if k in merged:
            assert float(merged[k][0]) == 0 or float(merged[k][0]) >= 50, (k, merged[k])


def test_a_profile_made_for_every_printer_is_used_as_it_is(store):
    i = imp(store, "PolyTerra PLA @System")
    assert i.parent.name == "PolyTerra PLA @System" and i.parent.how == "as_is"
    assert set(i.overrides) == {"cool_plate_temp", "cool_plate_temp_initial_layer", "eng_plate_temp",
                                "eng_plate_temp_initial_layer"}, "only the floor changes it"
    assert i.name == "Polymaker PolyTerra PLA"


def test_a_material_the_printer_has_no_profile_of_is_refused_in_words(store):
    with pytest.raises(pf.FinderError) as e:
        imp(store, "Bambu ASA @BBL X1C", "BBL")
    assert e.value.status == 422 and "no ASA profile" in e.value.reason
    with pytest.raises(pf.FinderError) as e:
        imp(store, "Nope @Nowhere")
    assert e.value.status == 404


# ---- through the app -------------------------------------------------------------------------------------------
@pytest.fixture
async def hub(isolated_dirs, tmp_path):
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec)
    mgr.entries["a1"] = A1
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=rec, tokens=TokenStore(), started=time.time())
    ctx.slicer = SlicerService(profiles=ProfileStore(make_tree(tmp_path / "profiles")))
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    yield c
    await ctx.cameras.close()
    await c.close()
    rec.close()


async def test_the_search_route(hub):
    r = await hub.get("/v1/slicer/filament-profiles/search", params={"q": "bambu pla basic", "printer": "a1"},
                      headers=hub.h)
    out = await r.json()
    assert r.status == 200 and out["results"][0]["name"] == "Bambu PLA Basic" and out["printer"] == "a1"
    assert out["results"][0]["compatible"] is False and out["results"][0]["profile"] == "Bambu PLA Basic @BBL X1C"
    assert (await hub.get("/v1/slicer/filament-profiles/search", params={"q": "pla", "printer": "zz"},
                          headers=hub.h)).status == 404
    assert (await hub.get("/v1/slicer/filament-profiles/search", params={"q": ""}, headers=hub.h)).status == 422


async def test_the_import_route_is_idempotent_and_says_what_it_did(hub):
    body = {"printer": "a1", "profile": "Bambu PLA Basic @BBL X1C", "vendor": "BBL"}
    r = await hub.post("/v1/slicer/my-presets/from-profile", json=body, headers=hub.h)
    out = await r.json()
    assert r.status == 201 and out["created"] is True, out
    p = out["preset"]
    assert p["filament"] == "Generic PLA @A1" and p["vendor"] == "Acme" and p["printer"] == "a1"
    assert p["source"]["kind"] == "orca_profile" and p["source"]["id"] == "BBL/Bambu PLA Basic @BBL X1C"
    assert p["overrides"]["cool_plate_temp"] == ["50"]
    assert {"nozzle_temperature", "filament_flow_ratio"} <= {c["key"] for c in out["copied"]}
    assert any(a["key"] == "cool_plate_temp" and "35" in a["why"] for a in out["adapted"])
    assert out["parent"] == {"name": "Generic PLA @A1", "vendor": "Acme", "matched": "generic"}
    r2 = await hub.post("/v1/slicer/my-presets/from-profile", json=body, headers=hub.h)
    again = await r2.json()
    assert r2.status == 200 and again["created"] is False and again["preset"]["id"] == p["id"]
    listed = await (await hub.get("/v1/slicer/my-presets?printer=a1", headers=hub.h)).json()
    assert len(listed["presets"]) == 1
    bad = await hub.post("/v1/slicer/my-presets/from-profile", json={"printer": "a1", "profile": "Nope"}, headers=hub.h)
    assert bad.status == 404
    assert (await hub.post("/v1/slicer/my-presets/from-profile", json={"printer": "a1"}, headers=hub.h)).status == 422
