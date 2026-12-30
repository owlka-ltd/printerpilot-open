"""A filament preset from a Spoolman spool (slicer/spool_preset.py, `POST /v1/slicer/my-presets/from-spool`).

The spool document is tests/fixtures/spoolman_spools_documented.json: Spoolman's DOCUMENTED shape, not a capture (printers do not
run Spoolman). The Orca profiles are a small synthetic tree, so nothing here needs OrcaSlicer.

PINNED, each with the MUTATION that makes its test fail:
  * a Spoolman bed under 50 C becomes 50 C on every plate the parent prints on, and says so
    (MUTATION: write `bed` instead of `max(bed, FLOOR_C)` in `build`);
  * a parent profile's own plate temperature under 50 C is raised to 50 C when Spoolman has no bed figure
    (MUTATION: delete the `elif cur < FLOOR_C` branch);
  * a plate the parent does not print on (0) stays 0 (MUTATION: drop the `cur <= 0` skip);
  * the parent is the spool's brand+material first, then generic, then any of that material, never another material
    (MUTATION: drop the `filament_type` comparison, or swap the tier order);
  * the same spool twice is ONE preset, refreshed, keeping a setting he added and a name he chose
    (MUTATION: make `upsert_from_source` always create);
  * cost per kg is the spool's price over its net weight (MUTATION: store the price as given);
  * nothing is written to Spoolman or the printer: the fake Moonraker sees only the status GET and a proxied GET
    (MUTATION: any write in the route shows up in `calls`);
  * the spool list says which spools can be made into a preset and which already are (MUTATION: remove the
    `make_preset` annotation in `filament_spoolman`);
  * the route exists (MUTATION: remove its add_post line in server.py).
"""
import json
import time
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.moonraker import MoonrakerDriver, map_spoolman_spools
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app
from printerpilot_hub.slicer import spool_preset as sp
from printerpilot_hub.slicer.my_presets import MAX_NAME
from printerpilot_hub.slicer.profiles import ProfileStore
from printerpilot_hub.slicer.service import SlicerService

from slicer_helpers import write_json

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "spoolman_spools_documented.json").read_text())["result"]
PLATES = {"cool_plate_temp": ["35"], "cool_plate_temp_initial_layer": ["35"], "hot_plate_temp": ["60"],
          "hot_plate_temp_initial_layer": ["65"], "textured_plate_temp": ["55"],
          "textured_plate_temp_initial_layer": ["55"], "eng_plate_temp": ["0"], "eng_plate_temp_initial_layer": ["0"]}


def make_tree(root: Path) -> Path:
    fils = {
        "fdm_filament_pla": {"instantiation": "false", "filament_type": ["PLA"], "filament_vendor": ["Generic"],
                             "nozzle_temperature": ["220"], "nozzle_temperature_initial_layer": ["220"],
                             "nozzle_temperature_range_low": ["190"], "nozzle_temperature_range_high": ["240"],
                             "filament_cost": ["20"], "filament_density": ["1.24"], "filament_diameter": ["1.75"],
                             "filament_colour": ["#FFFFFF"], **PLATES},
        "fdm_filament_petg": {"instantiation": "false", "filament_type": ["PETG"], "filament_vendor": ["Generic"],
                              "nozzle_temperature": ["245"], "hot_plate_temp": ["70"]},
        "Generic PLA @A1": {"inherits": "fdm_filament_pla", "compatible_printers": ["Acme A1 (0.4 nozzle)"]},
        "Polymaker PLA Silk @A1": {"inherits": "fdm_filament_pla", "filament_vendor": ["Polymaker"],
                                   "compatible_printers": ["Acme A1 (0.4 nozzle)"]},
        "Polymaker PLA @A1": {"inherits": "fdm_filament_pla", "filament_vendor": ["Polymaker"],
                              "compatible_printers": ["Acme A1 (0.4 nozzle)"]},
        "Zeta PLA Matte @A1": {"inherits": "fdm_filament_pla", "filament_vendor": ["Zeta"],
                               "compatible_printers": ["Acme A1 (0.4 nozzle)"]},
        "Polymaker PETG @A1": {"inherits": "fdm_filament_petg", "filament_vendor": ["Polymaker"],
                               "compatible_printers": ["Acme A1 (0.4 nozzle)"]},
        "Generic PLA @Other": {"inherits": "fdm_filament_pla", "compatible_printers": ["Other X"]},
    }
    write_json(root / "Acme.json", {
        "name": "Acme", "version": "1",
        "machine_model_list": [{"name": "Acme A1", "sub_path": "machine/Acme A1.json"}],
        "machine_list": [{"name": "Acme A1 (0.4 nozzle)", "sub_path": "machine/a1.json"}],
        "process_list": [],
        "filament_list": [{"name": n, "sub_path": f"filament/{n}.json"} for n in fils]})
    write_json(root / "Acme" / "machine" / "a1.json", {
        "type": "machine", "name": "Acme A1 (0.4 nozzle)", "instantiation": "true", "printer_model": "Acme A1",
        "gcode_flavor": "klipper", "nozzle_diameter": ["0.4"]})
    for n, d in fils.items():
        write_json(root / "Acme" / "filament" / f"{n}.json",
                   {"type": "filament", "name": n, "from": "system", "instantiation": "true", **d})
    return root


@pytest.fixture
def tree(tmp_path):
    store = ProfileStore(make_tree(tmp_path / "profiles"))
    return store, store.presets_for({"id": "a1", "brand": "Acme", "model": "A1"})["filament"]


def spool(**kw):
    base = {"id": 7, "material": "PLA", "name": "PolyLite PLA Blue", "brand": "Polymaker", "colour_hex": "#1F4FD8",
            "nominal_weight_g": 1000.0, "density_g_cm3": 1.24, "diameter_mm": 1.75, "archived": False,
            "extruder_temp_c": 210.0, "bed_temp_c": None, "price": 24.99}
    return {**base, **kw}


# ---- choosing the parent ---------------------------------------------------------------------------------------------
def test_parent_is_brand_then_generic_then_any_of_the_same_material(tree):
    store, listed = tree
    p = sp.choose_parent(store, listed, "pla", "Polymaker", "PolyLite PLA Blue")
    assert (p.name, p.how) == ("Polymaker PLA @A1", "brand_and_material")
    silk = sp.choose_parent(store, listed, "PLA", "Polymaker", "PLA Silk Gold")
    assert silk.name == "Polymaker PLA Silk @A1", "the word Silk in Spoolman's name picks the silk profile"
    g = sp.choose_parent(store, listed, "PLA", "Sunlu", "Jet Black")
    assert (g.name, g.how) == ("Generic PLA @A1", "generic") and "no Sunlu PLA profile" in g.sentence("Sunlu", "PLA")
    petg = sp.choose_parent(store, listed, "PETG", "Sunlu", None)
    assert (petg.name, petg.how) == ("Polymaker PETG @A1", "material_only"), "never a PLA profile for PETG"
    assert "Other" not in {sp.choose_parent(store, listed, "PLA", None, None).name}
    with pytest.raises(sp.SpoolPresetError) as e:
        sp.choose_parent(store, listed, "ASA", "Polymaker", None)
    assert e.value.status == 422 and "no ASA filament profile" in e.value.reason


# ---- what the preset sets -------------------------------------------------------------------------------------------
def test_a_spoolman_bed_under_50_is_set_as_50_on_every_plate_the_parent_uses(tree):
    store, listed = tree
    b = sp.build(spool(bed_temp_c=35.0), sp.choose_parent(store, listed, "PLA", "Polymaker", None))
    for k in ("cool_plate_temp", "cool_plate_temp_initial_layer", "hot_plate_temp", "hot_plate_temp_initial_layer",
              "textured_plate_temp", "textured_plate_temp_initial_layer"):
        assert b.overrides[k] == ["50"], k
    assert "eng_plate_temp" not in b.overrides and "eng_plate_temp_initial_layer" not in b.overrides
    assert any("Spoolman says the bed should be 35°C" in n and "uses 50°C" in n for n in b.notes)


def test_a_spoolman_bed_of_50_or_more_is_used_as_given(tree):
    store, listed = tree
    b = sp.build(spool(bed_temp_c=62.0), sp.choose_parent(store, listed, "PLA", "Polymaker", None))
    assert b.overrides["cool_plate_temp"] == ["62"] and b.overrides["hot_plate_temp_initial_layer"] == ["62"]


def test_with_no_spoolman_bed_the_parents_cool_plate_is_raised_and_the_rest_inherited(tree):
    store, listed = tree
    b = sp.build(spool(bed_temp_c=None), sp.choose_parent(store, listed, "PLA", "Polymaker", None))
    assert b.overrides["cool_plate_temp"] == ["50"] and b.overrides["cool_plate_temp_initial_layer"] == ["50"]
    assert "hot_plate_temp" not in b.overrides and "eng_plate_temp" not in b.overrides
    inherited = {i["key"]: i["value"] for i in b.inherited}
    assert inherited["hot_plate_temp"] == "60" and inherited["eng_plate_temp"] == "0"
    assert any("Cool Plate 35°C" in n and "raises them to 50°C" in n for n in b.notes)
    # whatever the spool says, no plate the parent prints on is left under the floor
    for bed in (None, 1.0, 35.0, 49.0, 50.0, 90.0):
        b = sp.build(spool(bed_temp_c=bed), sp.choose_parent(store, listed, "PLA", "Polymaker", None))
        merged = {**{k: v[0] for k, v in PLATES.items()}, **{k: v[0] for k, v in b.overrides.items()}}
        assert all(float(merged[k]) == 0 or float(merged[k]) >= 50 for k in PLATES), (bed, merged)


def test_colour_temps_cost_and_name_come_from_the_spool(tree):
    store, listed = tree
    b = sp.build(spool(), sp.choose_parent(store, listed, "PLA", "Polymaker", None))
    assert b.overrides["filament_colour"] == ["#1F4FD8"]
    assert b.overrides["nozzle_temperature"] == b.overrides["nozzle_temperature_initial_layer"] == ["210"]
    assert b.overrides["filament_cost"] == ["24.99"] and b.overrides["filament_density"] == ["1.24"]
    assert b.name == "Polymaker PLA PolyLite Blue (spool #7)"
    half = sp.build(spool(price=15.0, nominal_weight_g=750.0), sp.choose_parent(store, listed, "PLA", "Polymaker", None))
    assert half.overrides["filament_cost"] == ["20"], "15 for a 750 g spool is 20 per kg"
    hot = sp.build(spool(extruder_temp_c=250.0), sp.choose_parent(store, listed, "PLA", "Polymaker", None))
    assert hot.overrides["nozzle_temperature_range_high"] == ["250"], "the range is widened to hold Spoolman's figure"
    odd = sp.build(spool(extruder_temp_c=21.0, diameter_mm=175.0), sp.choose_parent(store, listed, "PLA", "Polymaker", None))
    assert "nozzle_temperature" not in odd.overrides and "filament_diameter" not in odd.overrides
    assert any("21°C" in n for n in odd.notes) and any("175 mm" in n for n in odd.notes)


def test_a_long_name_is_cut_but_keeps_the_spool_number():
    n = sp.preset_name(spool(brand="Extraordinarily Long Brand Name Filaments Ltd", name="Ultra Shiny Galaxy Sparkle",
                             id=123456))
    assert len(n) <= MAX_NAME and n.endswith(" (spool #123456)")


def test_the_mapper_reads_spoolmans_temperatures_and_price():
    out = map_spoolman_spools(FIXTURE)
    assert (out[0]["extruder_temp_c"], out[0]["bed_temp_c"], out[0]["price"]) == (210.0, 35.0, 24.99)
    assert out[1]["extruder_temp_c"] is None and out[1]["price"] is None
    zero = map_spoolman_spools([{"id": 1, "filament": {"material": "PLA", "settings_bed_temp": 0, "price": 18}}])
    assert zero[0]["bed_temp_c"] is None and zero[0]["price"] == 18.0, "0 is not filled in; the filament's price stands in"


# ---- through the real app, with the real Moonraker driver against a fake Moonraker --------------------------------
@pytest.fixture
async def hub(isolated_dirs, tmp_path):
    calls: list[str] = []
    fake = web.Application()

    async def status(r):
        calls.append(f"{r.method} {r.path}")
        return web.json_response({"result": {"spoolman_connected": True}})

    async def proxy(r):
        body = await r.json()
        calls.append(f"{r.method} {r.path} {body['request_method']} {body['path']}")
        return web.json_response({"result": FIXTURE})
    fake.router.add_get("/server/spoolman/status", status)
    fake.router.add_post("/server/spoolman/proxy", proxy)
    fs = TestServer(fake)
    await fs.start_server()

    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store)
    entry = {"id": "a1", "name": "A1", "colour": "#fff", "family": "moonraker", "host": "fake.local", "brand": "Acme",
             "model": "A1", "shape": "corexy_enclosed"}
    drv = MoonrakerDriver(entry, "x")
    drv.base = f"http://{fs.host}:{fs.port}"
    drv._session = aiohttp.ClientSession()
    mgr.entries["a1"], mgr.drivers["a1"] = entry, drv
    mgr.connected.add("a1")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time())
    ctx.slicer = SlicerService(profiles=ProfileStore(make_tree(tmp_path / "profiles")))
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h, c.ctx, c.calls = {"Authorization": f"Bearer {token}"}, ctx, calls
    yield c
    await ctx.cameras.close()
    await c.close()
    await drv._session.close()
    await fs.close()
    store.close()


async def make(hub, spool_id, printer="a1"):
    r = await hub.post("/v1/slicer/my-presets/from-spool", json={"printer": printer, "spool_id": spool_id},
                       headers=hub.h)
    return r.status, await r.json()


async def test_the_route_makes_a_preset_and_only_reads_spoolman(hub):
    status, out = await make(hub, 7)
    assert status == 201 and out["created"] is True, out
    p = out["preset"]
    assert p["name"] == "Polymaker PLA PolyLite Blue (spool #7)" and p["filament"] == "Polymaker PLA @A1"
    assert p["vendor"] == "Acme" and p["printer"] == "a1" and p["source"]["kind"] == "spoolman"
    assert p["overrides"]["hot_plate_temp"] == ["50"] and p["overrides"]["filament_colour"] == ["#1F4FD8"]
    assert out["parent"] == {"name": "Polymaker PLA @A1", "vendor": "Acme", "matched": "brand_and_material"}
    assert {s["key"] for s in out["set"]} == set(p["overrides"])
    assert any("uses 50°C" in n for n in out["notes"])
    assert all(c in ("GET /server/spoolman/status", "POST /server/spoolman/proxy GET /v1/spool") for c in hub.calls), \
        hub.calls
    listed = await (await hub.get("/v1/slicer/my-presets?printer=a1", headers=hub.h)).json()
    assert [x["id"] for x in listed["presets"]] == [p["id"]]


async def test_the_same_spool_twice_is_one_preset_refreshed(hub):
    _, first = await make(hub, 7)
    pid = first["preset"]["id"]
    # he renames it and adds a setting of his own
    r = await hub.put(f"/v1/slicer/my-presets/{pid}", headers=hub.h, json={
        "name": "Blue for the dragon", "overrides": {**first["preset"]["overrides"], "filament_flow_ratio": ["0.95"]}})
    assert r.status == 200, await r.json()
    status, again = await make(hub, 7)
    assert status == 200 and again["created"] is False and again["preset"]["id"] == pid
    assert again["preset"]["name"] == "Blue for the dragon", "a name he chose is kept"
    assert again["preset"]["overrides"]["filament_flow_ratio"] == ["0.95"], "a setting he added is kept"
    listed = await (await hub.get("/v1/slicer/my-presets?printer=a1", headers=hub.h)).json()
    assert len(listed["presets"]) == 1


async def test_refusals_are_plain(hub):
    assert (await make(hub, 15))[0] == 409                       # archived in Spoolman
    s, out = await make(hub, 20)                                  # no material
    assert s == 422 and "material" in out["reason"]
    assert (await make(hub, 999))[0] == 404
    assert (await make(hub, 7, printer="nope"))[0] == 404
    r = await hub.post("/v1/slicer/my-presets/from-spool", json={"printer": "a1"}, headers=hub.h)
    assert r.status == 422


async def test_the_spool_list_says_which_can_be_made_into_a_preset(hub):
    _, made = await make(hub, 7)
    out = await (await hub.get("/v1/printers/a1/filament/spoolman", headers=hub.h)).json()
    by = {s["id"]: s["make_preset"] for s in out["spools"]}
    assert by[7] == {"eligible": True, "preset_id": made["preset"]["id"], "preset_name": made["preset"]["name"]}
    assert by[12] == {"eligible": True, "preset_id": None, "preset_name": None}
    assert by[15]["eligible"] is False and "archived" in by[15]["why_not"]
    assert by[20]["eligible"] is False and "material" in by[20]["why_not"]
