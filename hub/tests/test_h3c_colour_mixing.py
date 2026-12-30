"""COLOUR MIXING ON THE BAMBU LAB H3C (Bambu Studio's CMYKW mixing), and the heavy-slice guard that runs it.

What is pinned:
* the guard (slicer/heavy_guard.py): one at a time, waits for 30% free memory, refuses when memory cannot be read, stops
  the slice (its whole process, nothing kept) under 15% or after five unreadable readings, bounded waits, the off switch;
* bambu_cli.slice with the guard and a stand-in Bambu Studio: a refused start never runs the program; a stop kills it;
* the service (slicer/service.py): a mix on a printer Bambu Studio slices is ACCEPTED; the mixed slot gets its first
  component's tool and its predicted colour; a loose model is pointed at the slot; the unmixed comparison loads only the
  physical filaments; every slice of the job holds the guard; the H3C's measured seconds per change are used; a 3MF
  project gets the mixed object assignment; a per-object mix on a loose model and a missing Bambu Studio are refused;
* can_mix PER PRINTER (``GET /v1/slicer/version?printer=``) and the CMYKW suggest from a recipe table written for these
  tests (Bambu's own table is AGPL and is never copied here);
* REAL (skipped unless Bambu Studio 02.09 is installed): a 20 mm cube in a mixed slot alternates tools layer by layer and
  the project lists only the physical filaments.
"""
import asyncio
import json
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

import pytest

from printerpilot_hub.server import CTX
from printerpilot_hub.slicer import bambu_cli, bambu_projects, bambu_recipes, heavy_guard, mixing, runner
from printerpilot_hub.slicer.profiles import ResolvedPreset

from test_colour_mixing import project
from test_slicer_server import hub, wait_job  # noqa: F401  (the hub fixture)

H3C = {"id": "h3c", "name": "H3C", "family": "bambu", "model": "H3C", "brand": "Bambu Lab", "host": "h3c.local",
       "shape": "toolchanger", "colour": "#fff"}
CMYKW = ["#0090DA", "#E24585", "#FCE300", "#000000", "#FFFFFF"]

try:
    INSTALL = bambu_cli.find_install()
except bambu_cli.BambuStudioMissing:
    INSTALL = None
real_cli = pytest.mark.skipif(INSTALL is None, reason="Bambu Studio 2.09 is not installed on this machine")


# ------------------------------------------------------------------------------------------------ the guard
class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    async def sleep(self, s):
        self.t += s
        await asyncio.sleep(0)


def guard(readings, tmp_path, **kw):
    it = iter(readings)
    clock = Clock()
    g = heavy_guard.HeavyGuard(reader=lambda: next(it, readings[-1]), lock_path=tmp_path / "heavy.lock",
                               sleep=clock.sleep, clock=clock, poll_s=2.0, **kw)
    return g, clock


async def test_the_guard_waits_for_30_percent_free_then_starts_and_says_it_waited(tmp_path):
    g, clock = guard([20, 25, 31], tmp_path)
    said = []

    async def on_wait(m):
        said.append(m)
    async with g.hold(on_wait):
        started_at = clock.t
    assert started_at == 4.0 and said == ["waiting for memory: 20% free, 30% needed to start"]


async def test_the_guard_never_starts_blind_or_forever(tmp_path):
    g, _ = guard([None, None, None], tmp_path)
    with pytest.raises(heavy_guard.GuardRefused) as e:
        async with g.hold():
            pytest.fail("started without knowing the free memory")
    assert e.value.kind == "memory_unreadable"
    g, _ = guard([10], tmp_path, wait_s=60)
    with pytest.raises(heavy_guard.GuardRefused) as e:
        async with g.hold():
            pytest.fail("started with 10% free")
    assert e.value.kind == "memory_low" and "10%" in e.value.reason and "30%" in e.value.reason


async def test_one_heavy_slice_at_a_time_in_this_hub_and_across_processes(tmp_path):
    g, _ = guard([50], tmp_path)
    order = []

    async def one(name):
        async with g.hold():
            order.append(f"{name} start")
            await asyncio.sleep(0.02)
            order.append(f"{name} end")
    await asyncio.gather(one("a"), one("b"))
    assert order in (["a start", "a end", "b start", "b end"], ["b start", "b end", "a start", "a end"])
    # another process holding the lock file: this one waits, and gives up in words after the bounded wait
    import fcntl
    with open(tmp_path / "heavy.lock", "a+") as other:
        fcntl.flock(other.fileno(), fcntl.LOCK_EX)
        g2, clock = guard([50], tmp_path, wait_s=10)
        with pytest.raises(heavy_guard.GuardRefused) as e:
            async with g2.hold():
                pytest.fail("ran beside another heavy slice")
        assert e.value.kind == "busy" and clock.t >= 10
    async with g2.hold():                                  # released with the other file: the turn is free again
        pass


async def test_the_watch_stops_under_15_percent_or_after_five_unreadable_readings(tmp_path):
    g, _ = guard([40, 30, 14], tmp_path)
    stop = await g.watch()
    assert stop.kind == "memory_low" and "14%" in stop.reason and "Nothing was kept" in stop.reason
    g, _ = guard([40, None, None, None, None, None], tmp_path)
    assert (await g.watch()).kind == "memory_unreadable"
    g, _ = guard([40, None, None, 40, None, None, None, None, 14], tmp_path)   # unreadable is counted IN A ROW
    assert (await g.watch()).kind == "memory_low"


async def test_the_off_switch_turns_the_guard_off(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_HEAVY_SLICE_GUARD", "off")
    g, _ = guard([None], tmp_path)
    async with g.hold():
        pass


def test_free_memory_is_read_on_this_machine():
    v = heavy_guard.free_percent()
    assert v is None or 0 <= v <= 100
    if sys.platform == "darwin":
        assert v is not None


# ------------------------------------------------------------------------------------------------ the guard in the slice
def fake_install(tmp_path, script: str):
    app = tmp_path / "Fake.app"
    (app / "Contents" / "MacOS").mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Resources" / "profiles").mkdir(parents=True, exist_ok=True)
    b = app / "Contents" / "MacOS" / "BambuStudio"
    b.write_text("#!/bin/sh\n" + script)
    b.chmod(0o755)
    return bambu_cli.Install(app, b, app / "Contents" / "Resources" / "profiles", "02.09.01.70")


def cube(path):
    shutil.copy(runner.probe_cube(), path)
    return path


async def test_a_refused_start_never_runs_bambu_studio_and_a_low_memory_stop_kills_it(tmp_path):
    ran = tmp_path / "ran"
    inst = fake_install(tmp_path, f'echo "$@" > "{ran}"\nsleep 30\n')
    g, _ = guard([None, None, None], tmp_path)
    r = await bambu_cli.slice(cube(tmp_path / "c.stl"), {}, {}, [{}], {}, install=inst, store=object(),
                              workdir=tmp_path / "w1", guard=g)
    assert not r.ok and r.error.kind == "memory_unreadable" and not ran.exists()
    g = heavy_guard.HeavyGuard(reader=iter([60, 60, 10]).__next__, lock_path=tmp_path / "heavy.lock", poll_s=0.2)
    t0 = time.monotonic()
    r = await bambu_cli.slice(cube(tmp_path / "c.stl"), {}, {}, [{}, {}], {}, install=inst, store=object(),
                              workdir=tmp_path / "w2", guard=g, filament_ids=2)
    assert not r.ok and r.error.kind == "memory_low" and time.monotonic() - t0 < 20
    assert "--load-filament-ids 2" in ran.read_text()


# ------------------------------------------------------------------------------------------------ the service
def preset(name, kind, **s):
    return ResolvedPreset(name=name, kind=kind, vendor="BBL", settings=dict(s), chain=[name])


def gcode_with_tools(path: Path) -> Path:
    lines = ["; HEADER_BLOCK_START", "; EXECUTABLE_BLOCK_START", "M190 S55"]
    for i in range(10):
        lines += [";LAYER_CHANGE", f";Z:{0.2 * (i + 1):.1f}", f"T{1 if i % 2 else 2}", "G1 X1 Y1 E1"]
    path.write_text("\n".join(lines) + "\n")
    return path


def bambu_service(hub, monkeypatch, tmp_path, calls):
    svc = hub.svc
    hub.server.app[CTX].manager.entries["h3c"] = dict(H3C)
    svc._bambu_install = fake_install(tmp_path, "exit 1\n")
    monkeypatch.setattr(bambu_cli, "store_for", lambda inst: object())
    fil = preset("Bambu PLA Palette @BBL H3C", "filament", filament_type=["PLA"], filament_colour=["#FFFFFF"])
    monkeypatch.setattr(svc, "_resolve", lambda body, printer, store=None: (
        preset("Bambu Lab H3C 0.4 nozzle", "machine", printer_model=["Bambu Lab H3C"]),
        preset("0.20mm Standard @BBL H3C", "process", layer_height="0.2"), [fil] * len(body["filament"])))

    def trays(body, printer, store, eng, materials):
        body["filament"] = ["Bambu PLA Palette @BBL H3C"] * len(body["trays"])
        return {"engine": eng, "store": store, "install": svc._bambu_install, "printer_id": "h3c", "notes": [],
                "trays": {i + 1: s for i, s in enumerate(body["trays"])}, "tools": [s - 1 for s in body["trays"]],
                "colours": [CMYKW[s - 1] for s in body["trays"]]}
    monkeypatch.setattr(svc, "_bambu_trays", trays)

    async def fake_slice(model, machine, process, fils, overrides, plate, **kw):
        calls.append({"model": Path(model), "fils": fils, "overrides": dict(overrides), **kw})
        work = Path(kw["workdir"])
        work.mkdir(parents=True, exist_ok=True)
        g = gcode_with_tools(work / "plate_1.gcode")
        proj = work / "p.gcode.3mf"
        with zipfile.ZipFile(proj, "w") as z:
            z.writestr("Metadata/plate_1.gcode.md5", f"{len(calls):032X}")
        return runner.SliceResult(ok=True, gcode_path=str(g), project_path=str(proj), engine=bambu_cli.ENGINE,
                                  filaments=[{"id": 2, "tool": 1}, {"id": 3, "tool": 2}])
    svc._bambu_slice = fake_slice
    return svc


MIX = [{"components": [2, 3], "ratio": [50, 50]}]


async def test_a_mix_on_the_h3c_is_sliced_by_bambu_studio_with_the_slot_its_tool_and_the_guard(hub, monkeypatch, tmp_path):
    calls = []
    svc = bambu_service(hub, monkeypatch, tmp_path, calls)
    body = {"model_path": str(cube(tmp_path / "bust.stl")), "trays": [1, 2, 3, 4, 5], "mix": MIX, "mix_compare": True,
            "orca": "preview"}                                  # an older app still sends this
    job = await svc.submit(body, dict(H3C), materials=[{"slot": s} for s in range(1, 6)])
    j = await wait_job(hub, job.id)
    assert j["state"] == "done", (j.get("message"), j.get("warnings"))
    unmixed, mixed = calls
    # the mixed slice: six filaments (slot 6 mixed, a copy of filament 2), slot 6 on filament 2's tool, its colour predicted
    assert len(mixed["fils"]) == 6 and mixed["fils"][5].settings["filament_mixed_components"] == ["2,3"]
    assert mixed["tools"] == [0, 1, 2, 3, 4, 1] and mixed["filament_ids"] == 6
    assert mixed["colours"][:5] == CMYKW and mixed["colours"][5] == mixing.predict(CMYKW[1:3], [50, 50])
    assert mixed["overrides"][mixing.SUBLAYER_KEY] == "0" and mixed["guard"] is svc.heavy_guard
    # the comparison without the mix: the five physical filaments only, the loose model in filament 1, the guard held
    assert len(unmixed["fils"]) == 5 and unmixed["tools"] == [0, 1, 2, 3, 4] and len(unmixed["colours"]) == 5
    assert "filament_ids" not in unmixed and unmixed["guard"] is svc.heavy_guard
    assert job.mix["estimate"]["seconds_per_change"] == mixing.H3C_SECONDS
    assert job.mix["slots"][0]["slot"] == 6 and job.mix["actual"]["tool_changes"] == 9
    # what the send reads back: the physical tools and trays only
    rec = bambu_projects.find_for(job.result.project_path)
    assert rec[1]["tools"] == [0, 1, 2, 3, 4] and rec[1]["trays"] == {str(i): i for i in range(1, 6)}


async def test_an_ordinary_h3c_slice_does_not_hold_the_guard(hub, monkeypatch, tmp_path):
    calls = []
    svc = bambu_service(hub, monkeypatch, tmp_path, calls)
    job = await svc.submit({"model_path": str(cube(tmp_path / "c.stl")), "trays": [1, 2]}, dict(H3C),
                           materials=[{"slot": 1}, {"slot": 2}])
    assert (await wait_job(hub, job.id))["state"] == "done"
    assert "guard" not in calls[0] and "filament_ids" not in calls[0] and calls[0]["tools"] == [0, 1]


async def test_a_bambu_project_gets_the_mixed_object_and_a_loose_model_cannot_be_split(hub, monkeypatch, tmp_path):
    calls = []
    svc = bambu_service(hub, monkeypatch, tmp_path, calls)
    proj = project(tmp_path / "two.3mf", n=2)
    job = await svc.submit({"model_path": str(proj), "trays": [1, 2],
                            "mix": [{"components": [1, 2], "ratio": [60, 40], "apply_to": [{"object": 4}]}]},
                           dict(H3C), materials=[{"slot": 1}, {"slot": 2}])
    assert (await wait_job(hub, job.id))["state"] == "done"
    sliced = calls[-1]["model"]
    assert sliced != proj and "filament_ids" not in calls[-1]
    with zipfile.ZipFile(sliced) as z:
        xml = z.read(mixing.SETTINGS).decode()
        assert len(json.loads(z.read(mixing.PROJECT))["filament_colour"]) == 3
    base = xml[xml.index('<object id="4"'):]
    assert '<metadata key="extruder" value="3"/>' in base[:base.index("</object>")]
    with pytest.raises(Exception) as e:
        await svc.submit({"model_path": str(cube(tmp_path / "c.stl")), "trays": [1, 2],
                          "mix": [{"components": [1, 2], "apply_to": [{"object": 1}]}]}, dict(H3C),
                         materials=[{"slot": 1}, {"slot": 2}])
    assert e.value.status == 422 and "single model" in e.value.reason


async def test_mixing_rules_are_said_in_bambu_studios_name(hub, monkeypatch, tmp_path):
    calls = []
    svc = bambu_service(hub, monkeypatch, tmp_path, calls)
    fil_a = preset("A", "filament", filament_type=["PLA"])
    fil_b = preset("B", "filament", filament_type=["PETG"])
    monkeypatch.setattr(svc, "_resolve", lambda body, printer, store=None: (
        preset("Bambu Lab H3C 0.4 nozzle", "machine"), preset("p", "process"), [fil_a, fil_b]))
    with pytest.raises(Exception) as e:
        await svc.submit({"model_path": str(cube(tmp_path / "c.stl")), "trays": [1, 2],
                          "mix": [{"components": [1, 2]}]}, dict(H3C), materials=[{"slot": 1}, {"slot": 2}])
    assert "Bambu Studio only mixes" in e.value.reason and "OrcaSlicer" not in e.value.reason


async def test_a_missing_bambu_studio_is_a_plain_refusal_and_the_version_route_answers_per_printer(hub, monkeypatch,
                                                                                                  tmp_path):
    hub.server.app[CTX].manager.entries["h3c"] = dict(H3C)

    def missing():
        raise bambu_cli.BambuStudioMissing("Bambu Studio is not installed at /nowhere.", "Install Bambu Studio 2.09.")
    monkeypatch.setattr(hub.svc, "bambu_install", missing)
    v = await (await hub.get("/v1/slicer/version?printer=h3c", headers=hub.h)).json()
    assert v["can_mix"] is False and v["mix_engine"] == "bambu_studio" and v["mix_printer"] == "h3c"
    assert "needs Bambu Studio" in v["can_mix_reason"] and v["can_mix_fix"] == "Install Bambu Studio 2.09."
    with pytest.raises(Exception) as e:
        await hub.svc.submit({"model_path": str(cube(tmp_path / "c.stl")), "mix": MIX}, dict(H3C))
    assert e.value.status == 409 and "Nothing was sliced" in e.value.reason
    monkeypatch.setattr(hub.svc, "bambu_install", lambda: fake_install(tmp_path, "exit 1\n"))
    v = await (await hub.get("/v1/slicer/version?printer=h3c", headers=hub.h)).json()
    assert v["can_mix"] is True and v["can_mix_reason"] is None
    v = await (await hub.get("/v1/slicer/version?printer=sv08-max", headers=hub.h)).json()
    assert v["can_mix"] is True and v["mix_engine"] == "orcaslicer"
    assert (await hub.get("/v1/slicer/version?printer=nope", headers=hub.h)).status == 404
    est = await (await hub.post("/v1/slicer/mix/estimate", headers=hub.h, json={
        "printer": "h3c", "mix": MIX, "filaments": 5, "height_mm": 20, "layer_height": 0.2})).json()
    assert est["seconds_per_change"] == mixing.H3C_SECONDS and est["slicing_available"] is True
    assert est["per_mix"][0]["whole_layers"]["tool_changes"] == 99           # measured on the real cube: 99


# ------------------------------------------------------------------------------------------------ suggest from recipes
def recipe_app(tmp_path) -> Path:
    """A recipe table in Bambu Studio's layout, with made-up entries (Bambu's own is AGPL and is not copied)."""
    app = tmp_path / "Recipes.app"
    p = bambu_recipes.table_path(app)
    p.parent.mkdir(parents=True)
    c, m, y, k, w = ({"key": n, "rgb": h} for n, h in zip(("Cyan", "Magenta", "Yellow", "Black", "White"), CMYKW))
    red, white_b = {"key": "Red", "rgb": "#C12E1F"}, {"key": "White", "rgb": "#FFFFFF"}
    p.write_text(json.dumps({"_comment": "test", "entries": [
        {"mode": "CMYKW", "material": "PLA Palette", "components": [m, y, w], "ratios": [20, 20, 60],
         "measured_rgb": "#D99E72", "measured_lab": [0, 0, 0], "source": "measured"},
        {"mode": "CMYKW", "material": "PLA Palette", "components": [c, y], "ratios": [40, 60],
         "measured_rgb": "#4E9A5A", "measured_lab": [0, 0, 0], "source": "measured"},
        {"mode": "CMYKW", "material": "PLA Palette", "components": [c, m, k], "ratios": [30, 30, 40],
         "measured_rgb": "#2C2440", "measured_lab": [0, 0, 0], "source": "measured"},
        {"mode": "RYBW", "material": "PLA Basic", "components": [red, white_b], "ratios": [20, 80],
         "measured_rgb": "#E8B0A8", "measured_lab": [0, 0, 0], "source": "measured"},
        {"mode": "CMYKW", "material": "PLA Palette", "components": [c], "ratios": [100],     # malformed: skipped
         "measured_rgb": "#0090DA", "source": "measured"}]}))
    return app


def test_suggest_uses_bambus_measured_colour_and_says_how_far_the_reels_are(tmp_path):
    recipes = bambu_recipes.load(recipe_app(tmp_path))
    assert len(recipes) == 4
    reels = [{"slot": i + 1, "colour": c, "type": "PLA"} for i, c in enumerate(["#00A0E0", "#E0408A", "#F8E000",
                                                                                "#101010", "#FFFFFF"])]
    out = bambu_recipes.suggest("#E0AC90", reels, recipes)
    best = out["suggestions"][0]
    assert out["source"] == "bambu_recipes" and best["components"] == [2, 3, 5] and best["ratio"] == [20, 20, 60]
    assert best["predicted"] == "#D99E72" and best["recipe"]["mode"] == "CMYKW" and "Bambu's own test" in best["sentence"]
    assert "note" in bambu_recipes.suggest("#E0AC90", reels, recipes, fine_layers=False)


def test_a_pale_cyan_is_never_a_recipes_white_and_no_match_falls_back_to_the_prediction(tmp_path):
    recipes = bambu_recipes.load(recipe_app(tmp_path))
    # A cyan reel is 34.2 from white (inside the 50 band) but 5.8 from cyan: it must not stand in for the red + white
    # recipe's white. Without that rule this offered "red and cyan at 20:80 prints pink".
    reels = [{"slot": 1, "colour": "#00A0E0"}, {"slot": 2, "colour": "#C12E1F"}]
    out = bambu_recipes.suggest("#E8B0A8", reels, recipes)
    assert out["source"] == "prediction"
    out = bambu_recipes.suggest("#808080", [{"slot": 1, "colour": "#00FF00"}, {"slot": 2, "colour": "#FF8000"}], recipes)
    assert out["source"] == "prediction" and "PrinterPilot's own prediction" in out["basis"]
    out = bambu_recipes.suggest("#808080", [{"slot": 1, "colour": "#0090DA", "type": "PETG"},
                                            {"slot": 2, "colour": "#FCE300", "type": "PETG"}], recipes)
    assert out["source"] == "prediction"                            # PLA recipes are not offered for PETG reels
    assert bambu_recipes.load(tmp_path / "NoTable.app") == [] and bambu_recipes.load(None) == []


async def test_the_suggest_route_uses_the_recipes_for_the_h3c_only(hub, monkeypatch, tmp_path):
    hub.server.app[CTX].manager.entries["h3c"] = dict(H3C)
    app = recipe_app(tmp_path)
    monkeypatch.setattr(hub.svc, "bambu_install", lambda: bambu_cli.Install(app, app, app, "02.09.01.70"))
    fils = [{"slot": i + 1, "colour": c} for i, c in enumerate(CMYKW)]
    j = await (await hub.post("/v1/slicer/mix/suggest", headers=hub.h, json={
        "printer": "h3c", "target": "#4E9A5A", "filaments": fils})).json()
    assert j["source"] == "bambu_recipes" and j["suggestions"][0]["components"] == [1, 3]
    j = await (await hub.post("/v1/slicer/mix/suggest", headers=hub.h, json={
        "printer": "sv08-max", "target": "#4E9A5A", "filaments": fils})).json()
    assert "source" not in j and j["suggestions"][0]["predicted"]
    assert (await hub.post("/v1/slicer/mix/suggest", headers=hub.h, json={
        "printer": "nope", "target": "#4E9A5A", "filaments": fils})).status == 404


# ------------------------------------------------------------------------------------------------ REAL
@real_cli
def test_real_a_cube_in_a_mixed_slot_alternates_tools_and_lists_only_the_physical_filaments(tmp_path):
    """The measurement in bambu_cli.py's module note, as a test: five PLA Palette filaments, slot 6 = 2,3 at 50:50."""
    st = bambu_cli.store_for(INSTALL)
    m = st.resolve("BBL", "machine", "Bambu Lab H3C 0.4 nozzle")
    p = st.resolve("BBL", "process", "0.20mm Standard @BBL H3C")
    f = st.resolve("BBL", "filament", "Bambu PLA Palette @BBL H3C")
    mixes, _ = mixing.check_request(MIX, 5)
    fils = mixing.with_slots([f] * 5, mixes, CMYKW)
    g = heavy_guard.HeavyGuard(lock_path=tmp_path / "heavy.lock")
    r = asyncio.run(bambu_cli.slice(cube(tmp_path / "cube.stl"), m, p, fils, {mixing.SUBLAYER_KEY: "0"},
                                    workdir=tmp_path / "w", engine=bambu_cli.engine_for(H3C), tools=[0, 1, 2, 3, 4, 1],
                                    colours=CMYKW + [mixing.predict(CMYKW[1:3], [50, 50])], install=INSTALL,
                                    filament_ids=6, guard=g))
    assert r.ok, r.error
    layers = mixing.layer_tools(r.gcode_path)
    assert {t for layer in layers[2:] for t in layer} == {1, 2}
    assert all(len(layer) == 1 for layer in layers[2:]) and layers[2] != layers[3]       # whole layers alternate
    assert [(x["id"], x["tool"]) for x in r.filaments] == [(2, 1), (3, 2)]
    info = bambu_cli.read_slice_info(Path(r.project_path))
    assert info["meta"]["printer_model_id"] == "N10"
    from printerpilot_hub import bed_floor
    assert bed_floor.read_file(r.project_path).print_bed_c >= 50
