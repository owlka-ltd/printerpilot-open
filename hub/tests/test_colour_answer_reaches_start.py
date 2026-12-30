"""THE USER'S COLOUR ANSWER REACHES THE PRINTER. End to end: answer in Make -> convert -> slice -> queue -> the U1's own start line,
MAP_TABLE and all.

THE DEFECT. The user answers in Make, and the converter honours it: the adapted project's tool N IS physical head N. Then nothing
remembered it:

  * the queue started the file with no mapping, and the driver (rightly) refused a mapless multi-colour start;
  * the start sheet re-guessed by colour, and on untagged spools (every head reads opaque white) the guess tied and
    handed out heads 0, 1 in order -- so a file whose colours he put in heads 2 and 4 was offered heads 1 and 2.

Hub routes and the adapt engine are real; Orca is the fake; the printer is the real `MoonrakerDriver` talking to a
fake Moonraker shaped like the measured U1. Nothing reaches a real printer.
"""
from __future__ import annotations

import asyncio
import re
import zipfile
import json

import pytest
from aiohttp import web

from printerpilot_hub import prepared_maps
from printerpilot_hub.adapt.rewrite import SIDECAR
from printerpilot_hub.prepared_maps import PreparedMaps

from adapt_helpers import a1_settings, make_3mf
from test_adapt_server import hub, post, settle   # noqa: F401  (the fixture is the point)
from test_tool_map import FakeU1, driver_for

# Red goes in head 4 (index 3), blue in head 2 (index 1): deliberately NOT heads 0 and 1, which is what a tie hands out.
ANSWER = {"1": 3, "2": 1}
WANT_MAP_TABLE = "[[1, 1], [3, 3]]"


def two_colour_cfg() -> dict:
    return a1_settings(filament_type=["PLA"] * 2, filament_colour=["#FF0000", "#0000FF"],
                       filament_settings_id=["Bambu PLA 0", "Bambu PLA 1"],
                       flush_volumes_matrix=["0", "100", "100", "0"])


class UntaggedU1(FakeU1):
    """The measured U1 with four UNTAGGED reels (opaque white, no SKU, not official), which also takes uploads and
    describes an uploaded file the way Moonraker would describe the adapted one: four declared tools, plastic through
    tools 1 and 3 only."""

    def __init__(self, measured):
        super().__init__(measured)
        self.ptc.update(filament_color_rgba=["FFFFFFFF"] * 4, filament_color=[4294967295] * 4,
                        filament_sku=[0] * 4, filament_official=[False] * 4,
                        filament_vendor=["Generic"] * 4, filament_sub_type=[""] * 4, filament_color_multi=[])
        self.files: dict[str, int] = {}
        self.meta.update({"filament_colour": "#FFFFFF;#0000FF;#FFFFFF;#FF0000", "filament_type": "PLA;PLA;PLA;PLA",
                          "filament_used_mm": [0.0, 812.5, 0.0, 1203.0], "filament_weight": [0.0, 2.4, 0.0, 3.6],
                          "nozzle_temp": [220.0] * 4, "filament_diameter": [1.75] * 4,
                          "filament_flow_ratio": [0.98] * 4, "filament_max_volumetric_speed": [21.0] * 4})

    def app(self) -> web.Application:
        a = super().app()
        a.router.add_post("/server/files/upload", self.upload)
        a.router.add_get("/server/files/list", self.listing)
        a.router.add_get("/server/files/directory", self.directory)
        return a

    async def upload(self, req):
        reader = await req.multipart()
        name, size = None, 0
        async for part in reader:
            if part.name == "file":
                name = part.filename
                while chunk := await part.read_chunk():
                    size += len(chunk)
        self.files[name] = size
        return web.json_response({"item": {"path": name, "root": "gcodes", "size": size}, "action": "create_file"},
                                 status=201)

    async def listing(self, req):
        return web.json_response({"result": [{"path": n, "size": s, "modified": 1.0} for n, s in self.files.items()]})

    async def directory(self, req):
        return web.json_response({"result": {"dirs": [], "files": [], "disk_usage": {"free": 10 ** 10}}})


async def prepare_answer_and_slice(hub):
    """Make: answer the colour question by hand, convert without slicing, then slice when asked."""
    f = make_3mf(hub.tmp / "two.3mf", two_colour_cfg())
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "slice": False,
                                            "colour_map": ANSWER, "colour_map_told": True})
    prepared = await settle(hub, (await r.json())["job_id"])
    assert prepared["result"]["status"] == "prepared", prepared
    r = await post(hub, f"/v1/adapt/jobs/{prepared['job_id']}/slice", {})
    sliced = await settle(hub, (await r.json())["job_id"])
    assert sliced["result"]["status"] == "ready", sliced
    return prepared["result"], sliced


@pytest.fixture
async def u1(hub, fixture):
    """Swap the hub's fake U1 for the real Moonraker driver in front of an untagged, idle fake U1."""
    fp = UntaggedU1(fixture("u1_tool_map_measured.json"))
    drv, srv = await driver_for(fp)
    hub.ctx.manager.drivers["u1"] = drv
    hub.ctx.manager.connected.add("u1")
    yield fp, drv
    await drv.close()
    await srv.close()


async def test_the_answer_given_in_make_is_the_map_table_the_printer_is_started_with(hub, u1):
    fp, drv = u1
    prepared, sliced = await prepare_answer_and_slice(hub)

    # 1. Convert: the answer is written down beside the adapted project.
    with zipfile.ZipFile(prepared["adapted_path"]) as z:
        side = json.loads(z.read(SIDECAR))
    assert side["tool_heads"] == {"3": 3, "1": 1} and side["printer_id"] == "u1"

    # 2. Slice: the finished file carries it, by content.
    assert PreparedMaps().for_file(sliced["result"]["gcode_path"], "u1") == {1: 1, 3: 3}

    # 3. Queue -> start: the start line is the touchscreen's, with HIS heads.
    q = await post(hub, "/v1/queue", {"adapt_job": sliced["job_id"]})
    assert q.status == 201, await q.text()
    r = await post(hub, f"/v1/queue/{(await q.json())['id']}/start", {"printer": "u1"})
    assert r.status == 202, await r.text()
    await hub.ctx.queue_service.wait_idle()
    t = await (await hub.get(f"/v1/queue/{(await q.json())['id']}/transfer", headers=hub.h)).json()
    assert t["state"] == "started", t
    assert fp.started == [], "never the mapless HTTP start"
    assert len(fp.scripts) == 1 and fp.scripts[0].startswith("SDCARD_PRINT_FILE_WITH_PARAMETERS ")
    assert re.search(r'MAP_TABLE="([^"]*)"', fp.scripts[0]).group(1) == WANT_MAP_TABLE

    # 4. And a later start from the printer's own file list is offered the same heads, not the tie.
    stored = next(iter(fp.files))
    guess = await drv.file_tools(stored)
    assert [row["suggested_head"] for row in guess["tools"]] == [0, 1], \
        "the defect, still present underneath: on untagged reels the colour guess ties and hands out 0, 1"
    shown = await (await hub.get(f"/v1/printers/u1/files/tools?path={stored}", headers=hub.h)).json()
    assert [row["suggested_head"] for row in shown["tools"]] == [1, 3]
    assert shown["suggestion_basis"] == "your_answer"
    assert all(row["suggestion_note"] == prepared_maps.YOUR_ANSWER for row in shown["tools"])


async def test_a_queued_multi_colour_file_with_no_recorded_answer_is_still_refused_never_guessed(hub, u1, tmp_path):
    """No record, no mapping: the driver's refusal stands. The fix carries an answer; it never makes one up."""
    fp, _ = u1
    g = tmp_path / "loose.gcode"
    g.write_text("; printer_model = Snapmaker U1\nG1 X1\n" * 50)
    q = await post(hub, "/v1/queue", {"path": str(g), "prepared_for": "u1"})
    assert q.status == 201, await q.text()
    eid = (await q.json())["id"]
    await post(hub, f"/v1/queue/{eid}/start", {"printer": "u1"})
    await hub.ctx.queue_service.wait_idle()
    t = await (await hub.get(f"/v1/queue/{eid}/transfer", headers=hub.h)).json()
    assert t["state"] == "failed" and fp.scripts == [] and fp.started == []
    assert "did not say which head holds which" in t["reason"]


async def test_a_file_replaced_under_the_same_name_on_the_printer_is_guessed_afresh_not_given_his_old_answer(hub, u1):
    fp, _ = u1
    _, sliced = await prepare_answer_and_slice(hub)
    q = await post(hub, "/v1/queue", {"adapt_job": sliced["job_id"]})
    await post(hub, f"/v1/queue/{(await q.json())['id']}/start", {"printer": "u1"})
    await hub.ctx.queue_service.wait_idle()
    stored = next(iter(fp.files))
    fp.files[stored] += 1                     # someone uploaded a different file under the same name
    shown = await (await hub.get(f"/v1/printers/u1/files/tools?path={stored}", headers=hub.h)).json()
    assert shown.get("suggestion_basis") != "your_answer"


async def test_the_phones_model_page_path_carries_the_confirmed_heads_to_the_start(hub, u1):
    """THE iPHONE MODEL PAGE (redesign). The phone prepares exactly as Make and the Mac do (`/v1/adapt/apply`, `slice: false`,
    the colour map he confirmed), then slices the PREPARED project through `/v1/slicer/slice` so every setting he changed goes
    with it, then adds the G-code by path. The record is the same one: the adapted project's sidecar is written down against
    the finished file when it is sliced, and the queue start hands it to the printer.
    MUTATION: drop the `heads_from_sidecar` record from the slicer service, or have the phone slice the ORIGINAL model
    (no sidecar) -> the start carries no MAP_TABLE -> red."""
    fp, drv = u1
    f = make_3mf(hub.tmp / "two-phone.3mf", two_colour_cfg())
    r = await post(hub, "/v1/adapt/apply", {"path": str(f), "printer": "u1", "slice": False,
                                            "colour_map": ANSWER, "colour_map_told": True})
    prepared = await settle(hub, (await r.json())["job_id"])
    assert prepared["result"]["status"] == "prepared", prepared
    presets = await (await hub.get("/v1/slicer/presets?printer=u1", headers=hub.h)).json()
    pick = {k: presets[k][0]["name"] for k in ("machine", "process", "filament")}
    r = await post(hub, "/v1/slicer/slice", {"model_path": prepared["result"]["adapted_path"], "printer": "u1", **pick,
                                             "overrides": {"wall_loops": "4"}})
    assert r.status in (200, 202), await r.text()
    job = (await r.json())["job_id"]
    for _ in range(500):
        j = await (await hub.get(f"/v1/slicer/jobs/{job}", headers=hub.h)).json()
        if j["state"] not in ("queued", "running"):
            break
        await asyncio.sleep(0.02)
    assert j["state"] in ("done", "done_with_violations"), j
    gcode = j["result"]["gcode_path"]
    assert PreparedMaps().for_file(gcode, "u1") == {1: 1, 3: 3}, "his answer is written down against the sliced file"
    q = await post(hub, "/v1/queue", {"path": gcode, "printer": "u1", "prepared_for": "u1", "name": "Two colours"})
    assert q.status == 201, await q.text()
    r = await post(hub, f"/v1/queue/{(await q.json())['id']}/start", {"printer": "u1"})
    assert r.status == 202, await r.text()
    await hub.ctx.queue_service.wait_idle()
    assert fp.started == [], "never the mapless start"
    assert len(fp.scripts) == 1 and re.search(r'MAP_TABLE="([^"]*)"', fp.scripts[0]).group(1) == WANT_MAP_TABLE
