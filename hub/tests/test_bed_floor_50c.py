"""NOTHING PRINTS WITH THE BED UNDER 50 C (bed_floor.py).

THE INCIDENT. A script sliced a paddle for the SV08 Max by calling ``runner.slice`` directly with a bare ``ProfileStore()``.
No plate was named, Orca used the Cool Plate (35 C under PLA), and the print failed on a cold bed. The tests below are
built from that exact shape, so reverting any of the three changes fails one of them:

* the runner choosing the printer's plate itself (``runner._default_plate`` and the ``curr_bed_type`` scope fallback);
* the runner refusing, and deleting, a finished file whose bed is under 50 C;
* the queue and the Moonraker driver refusing to take or start such a file.
"""
from __future__ import annotations

import asyncio
import os
import zipfile
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub import bed_floor
from printerpilot_hub.drivers.base import BadArgs
from printerpilot_hub.drivers.moonraker import MoonrakerDriver
from printerpilot_hub.print_queue import QueueError, QueueStore
from printerpilot_hub.slicer import runner
from printerpilot_hub.slicer.profiles import ProfileStore, default_root, has_vendor

from slicer_helpers import make_cube, make_fake_orca, make_profiles, pillar_gcode

START_65 = "; HEADER_BLOCK_START\n; HEADER_BLOCK_END\nM140 S65 ;set bed temp\nM190 S65 ;wait for bed temp\nG28\n"
START_35 = "; HEADER_BLOCK_START\n; HEADER_BLOCK_END\nM140 S35 ;set bed temp\nM190 S35 ;wait for bed temp\nG28\n"
BODY = "G1 X10 Y10 E1\n" * 50
END = "M140 S0 ; turn off bed\nM104 S0\n; filament used [g] = 1.0\n"


def write(p: Path, text: str) -> Path:
    p.write_text(text)
    return p


# ------------------------------------------------------------------------------------------ pure: what a file says
def test_the_print_bed_is_the_first_heating_and_switching_off_at_the_end_is_fine():
    r = bed_floor.read_text(START_65 + BODY + END)
    assert r.print_bed_c == 65 and r.lowered_to_c is None and bed_floor.refusal(r) is None


def test_a_35_degree_bed_is_refused_in_words_naming_the_temperature():
    why = bed_floor.refusal(bed_floor.read_text(START_35 + BODY + END), "Saxon_Paddle.gcode")
    assert why is not None
    reason, fix = why
    assert "Saxon_Paddle.gcode" in reason and "35°C" in reason and "under 50°C" in reason
    assert "High Temp Plate" in fix and "65°C" in fix, "a refusal says what to do instead"


def test_49_is_refused_and_50_is_allowed():
    assert bed_floor.refusal(bed_floor.read_text("M190 S49\n")) is not None
    assert bed_floor.refusal(bed_floor.read_text("M190 S50\n")) is None


def test_a_file_that_never_heats_the_bed_is_refused():
    """The U1's bundled PLA on its Textured PEI plate, measured: `M140 S0` and nothing else."""
    reason, _ = bed_floor.refusal(bed_floor.read_text("M140 S0\nM190 S0\n" + BODY))
    assert "never heats the bed" in reason


def test_lowering_the_bed_under_50_mid_print_is_refused():
    reason, _ = bed_floor.refusal(bed_floor.read_text(START_65 + BODY + "M140 S40\n" + BODY + END))
    assert "lowers the bed to 40°C" in reason


def test_comments_and_thumbnails_are_never_read_as_commands():
    text = "; M140 S20\n;M190 S20\n; thumbnail begin\n; TTE0MCBTMjA=\n" + START_65 + "G1 X1 ; M140 S10\n" + END
    assert bed_floor.refusal(bed_floor.read_text(text)) is None


def test_a_klipper_start_macro_parameter_counts_as_the_bed():
    assert bed_floor.refusal(bed_floor.read_text("PRINT_START BED=60 EXTRUDER=220\n")) is None
    assert bed_floor.refusal(bed_floor.read_text("START_PRINT BED_TEMP=40 EXTRUDER_TEMP=220\n")) is not None


def test_the_slicer_config_comment_stands_in_when_no_command_sets_the_bed():
    assert bed_floor.refusal(bed_floor.read_text(BODY + "; first_layer_bed_temperature = 35\n")) is not None
    assert bed_floor.refusal(bed_floor.read_text(BODY + "; first_layer_bed_temperature = 65\n")) is None


def test_a_file_that_says_nothing_about_the_bed_is_not_refused():
    """The hub cannot tell, and a printer whose start macro heats the bed from its own config must still print."""
    r = bed_floor.read_text(BODY)
    assert r.print_bed_c is None and bed_floor.refusal(r) is None


def test_a_bambu_project_is_read_inside_the_zip(tmp_path):
    p = tmp_path / "plate.gcode.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Metadata/plate_1.gcode", START_35 + BODY)
        z.writestr("3D/3dmodel.model", "<model/>")
    assert bed_floor.check_file(p) is not None


def test_a_line_split_across_read_chunks_is_still_read(tmp_path, monkeypatch):
    monkeypatch.setattr(bed_floor, "CHUNK", 7)
    assert bed_floor.check_file(write(tmp_path / "x.gcode", BODY[:20] + START_35 + BODY)) is not None


# ------------------------------------------------------------------------------------------ the runner, fake Orca
@pytest.fixture
def fake(tmp_path, monkeypatch):
    root = make_profiles(tmp_path / "profiles")
    store = ProfileStore(root)
    orca = make_fake_orca(tmp_path / "fake-orca")
    monkeypatch.delenv("FAKE_ORCA_MODE", raising=False)
    monkeypatch.delenv("FAKE_ORCA_RECORD", raising=False)

    async def run(gcode_text: str, overrides=None, **kw):
        gc = write(tmp_path / "out-template.gcode", gcode_text)
        monkeypatch.setenv("FAKE_ORCA_GCODE", str(gc))
        return await runner.slice(make_cube(tmp_path / "cube.stl"),
                                  store.resolve("Acme", "machine", "Acme A1 (0.4 nozzle)"),
                                  store.resolve("Acme", "process", "0.20 Standard @A1"),
                                  store.resolve("Acme", "filament", "Acme PLA"), overrides or {}, {},
                                  store=store, orca_path=str(orca), timeout_s=20, **{"workdir": tmp_path / "job", **kw})
    return run


async def test_a_finished_slice_with_a_35_degree_bed_is_refused_and_its_file_deleted(fake, tmp_path):
    text = pillar_gcode(tmp_path / "p.gcode").read_text()
    r = await fake(START_35 + text)
    assert not r.ok and r.error.kind == "bed_too_cold"
    assert "35°C" in r.error.message and "Nothing was kept" in r.error.message
    assert r.gcode_path is None and not list((tmp_path / "job" / "out").glob("*.gcode")), \
        "a refused cold-bed file must not be left where it can be copied to a printer"


async def test_a_finished_slice_with_a_65_degree_bed_goes_through(fake, tmp_path):
    text = pillar_gcode(tmp_path / "p.gcode").read_text()
    r = await fake(START_65 + text)
    assert r.ok, r.error and r.error.message
    assert Path(r.gcode_path).is_file()


async def test_a_settings_probe_keeps_no_gcode_whatever_its_bed(fake, tmp_path):
    """`service._defaults_run` slices a cube only to read Orca's settings. It is never printable: its G-code is always
    deleted, which is the only reason the floor does not refuse it (the U1's bundled PLA probes at a 0 C bed)."""
    text = pillar_gcode(tmp_path / "p.gcode").read_text()
    for i, start in enumerate((START_35, START_65)):
        r = await fake(start + text, settings_probe=True, workdir=tmp_path / f"probe{i}")
        assert r.ok and r.gcode_path is None and r.resolved_settings, r.error
        assert not list((tmp_path / f"probe{i}" / "out").glob("*.gcode"))


# ------------------------------------------------------------------------------------------ the runner, real Orca
ORCA = runner.orca_binary()
needs_orca = pytest.mark.skipif(
    not (os.path.isfile(ORCA) and os.access(ORCA, os.X_OK) and has_vendor(default_root(), "Sovol")),
    reason="needs the real OrcaSlicer app and its bundled profiles (measured on 2.4.2, re-run on 2.5.1)")


def cube(path: Path) -> Path:
    from test_slice_bed_plate import cube_stl
    return cube_stl(path)


async def script_slice(tmp_path: Path, overrides: dict):
    """EXACTLY the incident's shape: a bare ProfileStore (empty scope map) and runner.slice called directly."""
    s = ProfileStore()
    assert not s.scopes, "the incident's store had no scope map; this test is about that store"
    return await runner.slice(cube(tmp_path / "cube.stl"),
                              s.resolve("Sovol", "machine", "Sovol SV08 MAX 0.4 nozzle"),
                              s.resolve("Sovol", "process", "0.20mm Standard @Sovol SV08 MAX 0.4 nozzle"),
                              s.resolve("Sovol", "filament", "Generic PLA @Sovol SV08 MAX"), overrides, {"arrange": False},
                              store=s, orca_path=runner.orca_binary(), workdir=tmp_path / "job", timeout_s=300)


@needs_orca
async def test_a_script_calling_the_runner_directly_gets_the_sv08s_high_temp_plate(tmp_path):
    """The paddle's slice, re-run. Without the runner's own plate default this is Cool Plate at 35 C."""
    r = await script_slice(tmp_path, {"sparse_infill_density": "10%"})
    assert r.ok, r.error and r.error.message
    g = Path(r.gcode_path).read_text(errors="replace")
    assert "; curr_bed_type = High Temp Plate" in g
    assert "M140 S65" in g and "M190 S65" in g and "M190 S35" not in g
    assert any("High Temp Plate" in w for w in r.warnings), "the customer is told which plate was used"


@needs_orca
async def test_a_script_that_asks_for_the_cool_plate_is_refused_and_keeps_no_file(tmp_path):
    r = await script_slice(tmp_path, {"curr_bed_type": "Cool Plate"})
    assert not r.ok and r.error.kind == "bed_too_cold" and "35°C" in r.error.message, r.error
    assert not list((tmp_path / "job" / "out").glob("*.gcode"))


async def test_a_slice_whose_start_block_switches_off_before_its_macro_heats_goes_through(fake, tmp_path):
    text = pillar_gcode(tmp_path / "p.gcode").read_text()
    r = await fake("M140 S0\nM104 S0\nSTART_PRINT EXTRUDER_TEMP=220 BED_TEMP=60\n" + text)
    assert r.ok, r.error and r.error.message


# ------------------------------------------------------------------------------------------ the queue
def test_the_queue_will_not_take_a_35_degree_file(tmp_path):
    s = QueueStore(tmp_path / "q.json", tmp_path / "files")
    with pytest.raises(QueueError) as e:
        s.add(write(tmp_path / "Paddle.gcode", START_35 + BODY + END), name=None, prepared_for=None)
    assert e.value.status == 422 and "35°C" in e.value.reason and "under 50°C" in e.value.reason
    assert s.entries() == [] and not any((tmp_path / "files").rglob("*.gcode")), "nothing was taken in"
    ok = s.add(write(tmp_path / "Paddle65.gcode", START_65 + BODY + END), name=None, prepared_for=None)
    assert ok["file_name"] == "Paddle65.gcode"


# The start-time refusal on the hub's own copy is `test_queue.py::test_start_refuses_a_cold_bed_copy_even_with_send_anyway`,
# which needs that suite's hub fixture.


# ------------------------------------------------------------------------------------------ the Moonraker driver
class FakeSV08:
    """One head, Moonraker's metadata, and the file itself served with HTTP Range. It records starts, never prints."""

    def __init__(self, files: dict[str, str], meta_bed: dict[str, float] | None = None):
        self.files = {k: v.encode() for k, v in files.items()}
        self.meta_bed = meta_bed or {}
        self.started: list[str] = []
        self.scripts: list[str] = []
        self.objects: dict = {"print_stats": {"state": "standby", "filename": "", "info": {}},
                              "toolhead": {"extruder": "extruder"}}

    def app(self) -> web.Application:
        def j(payload):
            async def h(_req):
                return web.json_response(payload)
            return h
        a = web.Application()
        r = a.router
        r.add_get("/printer/info", j({"result": {"state": "ready"}}))
        r.add_get("/printer/objects/list", j(
            {"result": {"objects": ["print_stats", "virtual_sdcard", "toolhead", "heater_bed", "webhooks", "extruder"]}}))
        async def query(_req):
            return web.json_response({"result": {"status": self.objects}})
        r.add_get("/printer/objects/query", query)
        r.add_get("/server/webcams/list", j({"result": {"webcams": []}}))
        r.add_get("/server/gcode_store", j({"result": {"gcode_store": []}}))
        r.add_get("/server/files/metadata", self.metadata)
        r.add_get("/server/files/gcodes/{name:.+}", self.file)
        r.add_post("/printer/print/start", self.start)
        r.add_post("/printer/gcode/script", self.script)
        return a

    async def metadata(self, req):
        name = req.query["filename"]
        if name not in self.files:
            return web.json_response({"error": {"message": "no such file"}}, status=404)
        m = {"filename": name, "size": len(self.files[name]), "gcode_start_byte": 0, "slicer": "OrcaSlicer"}
        if name in self.meta_bed:
            m["first_layer_bed_temp"] = self.meta_bed[name]
        return web.json_response({"result": m})

    async def file(self, req):
        name = req.match_info["name"]
        if name not in self.files:
            return web.Response(status=404)
        return web.Response(body=self.files[name], status=200)

    async def start(self, req):
        self.started.append((await req.json())["filename"])
        return web.json_response({"result": "ok"})

    async def script(self, req):
        self.scripts.append((await req.json())["script"])
        return web.json_response({"result": "ok"})


async def driver_for(fp):
    srv = TestServer(fp.app())
    await srv.start_server()
    drv = MoonrakerDriver({"id": "sv08-max", "family": "moonraker", "brand": "Sovol", "model": "SV08 Max"},
                          f"127.0.0.1:{srv.port}")
    await drv.connect(None)
    drv._caps.add("start")
    return drv, srv


async def test_the_printer_will_not_be_told_to_start_a_35_degree_file_from_its_own_storage():
    """A file the hub never sliced: read from the printer itself at start time."""
    fp = FakeSV08({"Saxon_Paddle.gcode": START_35 + BODY + END, "Saxon_Paddle_65C_BED.gcode": START_65 + BODY + END})
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs) as e:
            await drv.send("start", {"file": "Saxon_Paddle.gcode"})
        assert "35°C" in e.value.reason and "Nothing was started" in e.value.reason
        assert fp.started == []
        await drv.send("start", {"file": "Saxon_Paddle_65C_BED.gcode"})
        assert fp.started == ["Saxon_Paddle_65C_BED.gcode"]
    finally:
        await drv.close()
        await srv.close()


async def test_the_console_door_is_held_to_the_same_floor():
    fp = FakeSV08({"Saxon_Paddle.gcode": START_35 + BODY + END})
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs):
            await drv.send("gcode", {"line": "SDCARD_PRINT_FILE FILENAME=Saxon_Paddle.gcode"})
        assert not any("SDCARD_PRINT_FILE" in s for s in fp.scripts)
    finally:
        await drv.close()
        await srv.close()


async def test_moonrakers_header_bed_stands_in_when_the_head_has_no_heating_line():
    fp = FakeSV08({"a.gcode": BODY, "b.gcode": BODY}, meta_bed={"a.gcode": 35.0, "b.gcode": 65.0})
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs):
            await drv.send("start", {"file": "a.gcode"})
        await drv.send("start", {"file": "b.gcode"})
        assert fp.started == ["b.gcode"]
    finally:
        await drv.close()
        await srv.close()


# ------------------------------------------------------------------------------------------ a file that cannot be read
class Unreadable(FakeSV08):
    """The file's bytes cannot be had (the first `fails` requests answer 500)."""

    def __init__(self, *a, fails=99, **k):
        super().__init__(*a, **k)
        self.fails, self.asked = fails, 0

    async def file(self, req):
        self.asked += 1
        if self.asked <= self.fails:
            return web.Response(status=500)
        return await super().file(req)


async def test_an_unreadable_file_with_no_figure_anywhere_is_not_started():
    fp = Unreadable({"a.gcode": START_65 + BODY + END})
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs) as e:
            await drv.send("start", {"file": "a.gcode"})
        assert "could not read a.gcode" in e.value.reason and "Nothing was started" in e.value.reason
        assert fp.started == [] and fp.asked == 3          # the whole file, then the head twice
    finally:
        await drv.close()
        await srv.close()


@pytest.mark.parametrize("fails,meta", [(1, {}), (99, {"a.gcode": 65})])
async def test_one_failed_read_is_tried_again_and_a_metadata_figure_is_used_as_before(fails, meta):
    fp = Unreadable({"a.gcode": START_65 + BODY + END}, meta_bed=meta, fails=fails)
    drv, srv = await driver_for(fp)
    try:
        await drv.send("start", {"file": "a.gcode"})
        assert fp.started == ["a.gcode"]
    finally:
        await drv.close()
        await srv.close()


async def test_a_readable_file_that_says_nothing_about_the_bed_still_starts():
    """The printer's own start macro may set it (bed_floor.py)."""
    fp = FakeSV08({"a.gcode": "START_PRINT\n" + BODY})
    drv, srv = await driver_for(fp)
    try:
        await drv.send("start", {"file": "a.gcode"})
        assert fp.started == ["a.gcode"]
    finally:
        await drv.close()
        await srv.close()


@pytest.mark.parametrize("call", ["START_PRINT BED=40 EXTRUDER=220", "PRINT_START BED_TEMP=45"])
async def test_a_start_macro_told_a_cold_bed_is_not_started(call):
    fp = FakeSV08({"a.gcode": call + "\n" + BODY})
    drv, srv = await driver_for(fp)
    try:
        with pytest.raises(BadArgs):
            await drv.send("start", {"file": "a.gcode"})
        assert fp.started == []
    finally:
        await drv.close()
        await srv.close()
