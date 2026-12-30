"""Parity read paths of the drivers, from fixtures captured READ-ONLY from the real U1 and SV08 Max
(tests/fixtures/moonraker_*_extras.json, addresses scrubbed) plus a fake Moonraker HTTP server."""
from datetime import datetime, timezone

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from printerpilot_hub.drivers import bambu, moonraker
from printerpilot_hub.drivers.base import BadArgs, DriverError, Unsupported
from printerpilot_hub.drivers.moonraker import MoonrakerDriver

NOW = datetime(2025, 6, 27, 12, 0, 0, tzinfo=timezone.utc)


def objects_from(fx):
    o = dict(fx["sensors"])
    o.update({k: v for k, v in fx["exclude_query"].items() if k != "exclude_object"})
    return o


# ---------------- extra Printer fields ----------------
def test_sv08_extras_from_the_real_printer(fixture):
    ex = moonraker.parse_extras(objects_from(fixture("moonraker_sv08_extras.json")))
    assert ex["speed_factor"] == 1.0
    assert isinstance(ex["live_velocity"], float) and ex["live_velocity"] > 0
    assert isinstance(ex["mcu_temp"], float) and isinstance(ex["host_temp"], float)   # Host_temp matched case-blind
    by = {f["name"]: f for f in ex["fans"]}
    # Named by what each does, not "Fan0" (real-maker check). MUTATION: drop SV08_FAN_NAMES -> red.
    assert by["fan0"]["controllable"] is True and by["fan0"]["label"] == "Front cooling"
    assert [by[f"fan{i}"]["label"] for i in range(4)] == ["Front cooling", "Back cooling", "Auxiliary", "Exhaust"]
    # A printer with other generic fans keeps Klipper's own names.
    other = moonraker.parse_extras({"fan_generic fan2": {"speed": 0.5}, "heater_fan hotend_fan": {"speed": 1.0}})
    assert [f["label"] for f in other["fans"] if f["name"] == "fan2"] == ["Fan2"]
    assert by["hotend_fan"]["controllable"] is False
    assert "fan" not in by                                          # the SV08 has no [fan] object
    assert all(0 <= f["pct"] <= 100 for f in ex["fans"])


def test_u1_extras_have_no_mcu_temp_but_have_fans(fixture):
    ex = moonraker.parse_extras(objects_from(fixture("moonraker_u1_extras.json")))
    assert "mcu_temp" not in ex and "host_temp" not in ex           # absent, never guessed
    assert {"cavity_fan", "e1_fan"} <= {f["name"] for f in ex["fans"] if f["controllable"]}
    part = next(f for f in ex["fans"] if f["name"] == "fan")
    assert part["controllable"] is False and part["label"] == "Part fan"   # [fan] cannot take SET_FAN_SPEED


def test_extras_absent_when_the_printer_reports_nothing():
    assert moonraker.parse_extras({}) == {}


def test_parse_status_carries_extras_and_eta_fields(fixture):
    """This fixture is 4% into its print, so the estimate is a BLEND of the slicer's figure and the pace rather
    than the pace alone (it was `pace` until then; see `eta_blend`). 4% is inside the hand-over window, so the
    pace carries 9% of the answer and the slicer 91% -- which is the point of the change, because the pace-only
    number at 4% was 90,181 s against the slicer's 71,740 s for the same print."""
    fx = fixture("moonraker_sv08.json")
    parsed = moonraker.parse_status(fx["status"], printer_id="sv08-max", now=NOW, meta=fx["metadata"])
    j = parsed["job"]
    assert j["eta_method"] == "blend" and j["remaining_s"] > 0 and j["elapsed_s"] > 0 and j["eta_str"]
    assert j["eta_sources"] == ["slicer", "pace"] and j["eta_basis"]
    assert 0.0 < j["remaining_s"] < 90_181            # the pace-only estimate this replaced
    assert parsed["speed_factor"] == 1.0


def test_bambu_extras(fixture):
    st = fixture("bambu_a1.json")["print"]
    ex = bambu.parse_extras(st)
    assert ex["speed_level"] == "Standard" and ex["speed_factor"] == 1.0
    by = {f["name"]: f for f in ex["fans"]}
    assert by["part"]["pct"] == 60 and by["part"]["controllable"] is True    # gear 9 of 15
    assert by["heatbreak"]["controllable"] is False
    p = bambu.parse_status(st, printer_id="a1", now=NOW, job_started_at=datetime(2025, 6, 27, 10, 0, tzinfo=timezone.utc))
    if p["job"] and p["job"]["eta_at"]:
        assert p["job"]["eta_method"] == "gcode" and p["job"]["elapsed_s"] == 7200 and p["job"]["remaining_s"] > 0   # now - started_at (workstream A)
    assert p["speed_level"] == "Standard"


# ---------------- pure mappers ----------------
def test_objects_u1_bed_and_selection(fixture):
    fx = fixture("moonraker_u1_extras.json")
    o = moonraker.map_objects(fx["exclude_query"])
    assert o["bed"] == {"width": 271.0, "height": 335.0}               # the spec's U1 size
    assert o["current_object"] == "OWL_SWITCH_V3_ID_0_COPY_0" and o["excluded"] == []
    first = o["objects"][0]
    assert first["name"] == "OWL_SWITCH_V3_ID_0_COPY_0" and len(first["center"]) == 2
    assert all(len(pt) == 2 for pt in first["polygon"])


def test_objects_empty_when_exclude_object_is_off():
    o = moonraker.map_objects({"toolhead": {"axis_minimum": [0, 0, 0, 0], "axis_maximum": [500, 500, 500, 0]},
                               "exclude_object": {"objects": [], "excluded_objects": [], "current_object": None}})
    assert o == {"bed": {"width": 500.0, "height": 500.0}, "current_object": None, "excluded": [], "objects": []}


def test_files_newest_first_with_iso_times(fixture):
    rows = moonraker.map_files(fixture("moonraker_sv08_extras.json")["files_list"])
    assert [r["modified"] for r in rows] == sorted((r["modified"] for r in rows), reverse=True)
    assert set(rows[0]) == {"path", "name", "size", "modified"} and rows[0]["modified"].endswith("Z")
    assert moonraker.map_files([{"path": "sub/dir/a.gcode", "size": 5, "modified": 1.0}])[0]["name"] == "a.gcode"


def test_metadata_maps_the_documented_fields(fixture):
    meta = fixture("moonraker_u1_extras.json")["metadata"]
    m = moonraker.map_metadata(meta, "u1", "a.gcode")
    assert m == {"estimated_time_s": 35017, "filament_total_mm": 80507.04, "filament_weight_g": 240.12,
                 "layer_height": 0.2, "object_height": 9.45, "slicer": "OrcaSlicer", "thumbnail_url": None}
    with_thumb = moonraker.map_metadata({**meta, "thumbnails": [{"relative_path": ".thumbs/x.png"}]}, "u1", "my dir/a.gcode")
    assert with_thumb["thumbnail_url"] == "/v1/printers/u1/files/thumbnail?path=my%20dir%2Fa.gcode"


def test_history_statuses_and_in_flight_jobs_dropped(fixture):
    rows = fixture("moonraker_sv08_extras.json")["history"]["jobs"]
    assert rows[0]["status"] == "in_progress"
    jobs = moonraker.map_history(rows)
    assert [j["status"] for j in jobs] == ["cancelled", "cancelled", "completed"]
    assert set(jobs[0]) == {"job_id", "file", "status", "started_at", "ended_at", "duration_s"}
    odd = moonraker.map_history([{"job_id": "1", "filename": "x", "status": "klippy_shutdown", "start_time": 1,
                                  "end_time": 5, "total_duration": 4}])
    assert odd[0]["status"] == "error" and odd[0]["duration_s"] == 4


def test_console_reply_only_takes_new_responses():
    store = [{"message": "old", "time": 1, "type": "response"}, {"message": "G28", "time": 5, "type": "command"},
             {"message": "// ok", "time": 6, "type": "response"}, {"message": "!! Error", "time": 7, "type": "response"}]
    assert moonraker.console_reply(store, 2) == "// ok\n!! Error"
    assert moonraker.console_reply(store, 99) == ""


FTP = ["drwxr-xr-x    2 0        0            4096 Jun 26 12:00 cache",
       "-rw-r--r--    1 0        0         3345678 Jun 27 03:48 Benchy.gcode.3mf",
       "-rw-r--r--    1 0        0            1234 Jun 27 03:48 notes.txt",
       "-rw-r--r--    1 0        0         9000000 Dec 8  2023 old model.3mf"]


def test_bambu_ftp_listing_parser():
    rows = bambu.parse_ftp_list(FTP, "/", NOW)
    assert [r["name"] for r in rows] == ["Benchy.gcode.3mf", "old model.3mf"]          # dirs and non-jobs skipped
    assert rows[0] == {"path": "/Benchy.gcode.3mf", "name": "Benchy.gcode.3mf", "size": 3345678,
                       "modified": "2025-06-27T03:48:00Z"}
    assert rows[1]["modified"] == "2023-12-08T00:00:00Z"
    assert bambu.parse_ftp_list(FTP[1:2], "/cache", NOW)[0]["path"] == "/cache/Benchy.gcode.3mf"
    assert bambu.parse_ftp_list(["garbage", ""], "/", NOW) == []


# ---------------- a real MoonrakerDriver against a fake printer (no real printer touched) -------------
class FakePrinter:
    def __init__(self, fixture):
        self.u1 = fixture("moonraker_u1.json")
        self.ex = fixture("moonraker_u1_extras.json")
        self.posted: list[str] = []
        self.store = [{"message": "before", "time": 100.0, "type": "response"}]
        self.profile = None
        self.profile_gets = 0

    def app(self) -> web.Application:
        a = web.Application()
        r = a.router
        r.add_get("/printer/info", self.info)
        r.add_get("/printer/objects/list", self.objlist)
        r.add_get("/printer/objects/query", self.query)
        r.add_get("/server/webcams/list", self.webcams)
        r.add_get("/server/files/list", self.files)
        r.add_get("/server/files/metadata", self.meta)
        r.add_get("/server/files/gcodes/{p:.*}", self.gfile)
        r.add_get("/server/history/list", self.history)
        r.add_get("/server/gcode_store", self.gstore)
        r.add_post("/printer/gcode/script", self.script)
        r.add_get("/server/files/config/gcode_profile.json", self.gprofile)
        return a

    async def gprofile(self, req):
        self.profile_gets += 1
        return web.json_response(self.profile) if self.profile else web.Response(status=404)

    async def info(self, req):
        return web.json_response({"result": {"state": "ready"}})

    async def objlist(self, req):
        return web.json_response({"result": {"objects": self.ex["objects_list"]}})

    async def query(self, req):
        status = {**self.u1["status"], **{k: v for k, v in self.ex["exclude_query"].items()}}
        return web.json_response({"result": {"status": status}})

    async def webcams(self, req):
        return web.json_response({"result": {"webcams": []}})

    async def files(self, req):
        assert req.query["root"] == "gcodes"
        return web.json_response({"result": self.ex["files_list"]})

    async def meta(self, req):
        if req.query["filename"] == "with_thumb.gcode":
            return web.json_response({"result": {**self.ex["metadata"], "thumbnails": [
                {"width": 32, "relative_path": ".thumbs/s.png"}, {"width": 300, "relative_path": ".thumbs/big.png"}]}})
        return web.json_response({"result": self.ex["metadata"]})

    async def gfile(self, req):
        return web.Response(body=b"\x89PNG-" + req.match_info["p"].encode(), content_type="image/png")

    async def history(self, req):
        assert req.query["order"] == "desc"
        return web.json_response({"result": self.ex["history"]})

    async def gstore(self, req):
        n = int(req.query["count"])
        return web.json_response({"result": {"gcode_store": self.store[-n:]}})

    async def script(self, req):
        body = await req.json()
        self.posted.append(body["script"])
        if body["script"].startswith("BAD"):
            return web.json_response({"error": {"message": "Unknown command"}}, status=400)
        self.store.append({"message": f"echo: {body['script']}", "time": 200.0, "type": "response"})
        return web.json_response({"result": "ok"})


@pytest.fixture
async def fake(fixture):
    fp = FakePrinter(fixture)
    srv = TestServer(fp.app())
    await srv.start_server()
    drv = MoonrakerDriver({"id": "u1", "family": "moonraker", "brand": "Snapmaker", "model": "U1"},
                          f"127.0.0.1:{srv.port}")
    await drv.connect(None)
    yield drv, fp
    await drv.close()
    await srv.close()


async def test_driver_read_endpoints(fake):
    drv, _ = fake
    assert "jog" in drv.capabilities and "extrude" in drv.capabilities
    files = await drv.list_files()
    assert files and set(files[0]) == {"path", "name", "size", "modified"}
    assert (await drv.file_metadata("a.gcode"))["estimated_time_s"] == 35017
    assert [j["status"] for j in await drv.job_history()] == ["completed", "completed", "completed"]
    objs = await drv.print_objects()
    assert objs["bed"]["width"] == 271.0 and objs["objects"]


async def test_driver_thumbnail_prefers_the_biggest_and_resolves_the_folder(fake):
    drv, _ = fake
    assert await drv.file_thumbnail("a.gcode") is None                                  # no thumbnails
    assert await drv.file_thumbnail("sub/with_thumb.gcode") is None                      # fake only knows the bare name
    data = await drv.file_thumbnail("with_thumb.gcode")
    assert data == b"\x89PNG-.thumbs/big.png"


@pytest.mark.parametrize("bad", ["../etc/passwd", "a/../../b", "", "x\x00y"])
async def test_driver_refuses_bad_paths(fake, bad):
    drv, _ = fake
    with pytest.raises(BadArgs):
        await drv.file_metadata(bad)


async def test_console_reply_comes_back_from_klipper(fake):
    drv, fp = fake
    res = await drv.send("gcode", {"line": "STATUS"})
    assert res["ok"] is True and res["response"] == "echo: STATUS"
    assert fp.posted == ["STATUS"]                                  # exactly one script, the one asked for


async def test_console_error_text_reaches_the_caller(fake):
    drv, _ = fake
    with pytest.raises(DriverError) as e:
        await drv.send("gcode", {"line": "BADCMD"})
    # A plain sentence: the printer's own words (and any HTTP number) go to the log, not the screen.
    assert e.value.reason == "The printer does not know that command."


async def test_multi_line_actions_are_one_script(fake):
    drv, fp = fake
    await drv.send("jog", {"axis": "X", "distance": 10})
    await drv.send("home", {"axes": "XY"})
    await drv.send("exclude_object", {"names": ["A_0", "B_1"]})
    assert fp.posted == ["G91\nG1 X10 F6000\nG90", "G28 X Y", "EXCLUDE_OBJECT NAME=A_0\nEXCLUDE_OBJECT NAME=B_1"]


async def test_cold_nozzle_extrude_is_refused_before_anything_is_sent(fake):
    drv, fp = fake
    drv._state["extruder"] = {"can_extrude": False}
    drv._state["toolhead"] = {"extruder": "extruder"}
    with pytest.raises(BadArgs):
        await drv.send("extrude", {"length": 10, "speed": 5})
    assert fp.posted == []


async def test_driver_without_exclude_object_says_unsupported(fake):
    drv, _ = fake
    drv._objects_list.discard("exclude_object")
    with pytest.raises(Unsupported):
        await drv.print_objects()
    with pytest.raises(Unsupported):
        drv.commands_for("exclude_object", {"names": ["A"]})


async def test_camera_port_option_moves_the_webcam_base():
    d = MoonrakerDriver({"id": "x", "family": "moonraker"}, "printer.local", {"camera_port": 8080})
    assert d.web_base == "http://printer.local:8080" and d.base == "http://printer.local:7125"
    assert MoonrakerDriver({"id": "x", "family": "moonraker"}, "printer.local").web_base == "http://printer.local"


# ---------------- speed profile from Moonraker's gcode_profile.json ----------------
PROFILE = {"filename": "job.gcode", "layers": [
    {"layer": 1, "alpha": 0.5, "optimal_speed_pct": 120},
    {"layer": 2, "alpha": 4.0},                      # optimal filled: 100/sqrt(4) = 50 -> clamped to 80
    {"layer": 3, "calibrated_alpha": 0.01},          # 100/0.1 = 1000 -> clamped to 500
    {"layer": 4},                                    # no alpha: 1.0 -> 100
    {"layer": "x", "alpha": 1}, {"alpha": 1}, {"layer": True, "alpha": 1}]}


def test_speed_profile_mapping_matches_the_old_app():
    g = moonraker.map_speed_profile(PROFILE, "job.gcode", 3)
    assert g == [{"layer": 1, "alpha": 0.5, "optimal_pct": 120, "status": "past"},
                 {"layer": 2, "alpha": 4.0, "optimal_pct": 80, "status": "past"},
                 {"layer": 3, "alpha": 0.01, "optimal_pct": 500, "status": "current"},
                 {"layer": 4, "alpha": 1.0, "optimal_pct": 100, "status": "future"}]


def test_speed_profile_for_another_file_or_junk_is_ignored():
    assert moonraker.map_speed_profile(PROFILE, "other.gcode", 3) == []
    assert moonraker.map_speed_profile({"layers": "no"}, "job.gcode", 1) == []
    assert moonraker.map_speed_profile(None, "job.gcode", 1) == []
    assert len(moonraker.map_speed_profile({"layers": [{"layer": 1}]}, "job.gcode", 1)) == 1   # no filename in file: accepted


async def test_driver_reads_the_profile_and_sets_alpha(fake):
    drv, fp = fake
    name = fp.u1["status"]["print_stats"]["filename"]
    fp.profile = {"filename": name, "layers": [{"layer": 6, "alpha": 0.7}, {"layer": 99, "alpha": 2.0}]}
    drv._state["print_stats"] = {"filename": name, "state": "printing", "info": {"current_layer": 6}}
    g = await drv.speed_graph()
    assert [x["status"] for x in g] == ["current", "future"]
    assert (await drv.status())["alpha"] == 0.7
    fp.profile = None                                    # printer has no profile file: empty, no error
    drv._profile = None
    assert await drv.speed_graph() == []
    drv._state["print_stats"]["state"] = "standby"       # idle: not fetched at all
    fp.profile = PROFILE
    drv._profile = None
    assert await drv.speed_graph() == [] and fp.profile_gets == 2
