"""The job file read layer by layer (layer_profile.py): the complexity / speed charts for every printer, and the slicer's
per-layer clock. The whole-file case is a synthetic Bambu-style plate (`fixtures/h3c_synthetic_pace/plate_excerpt.gcode`:
a header and the openings of layers 1-3)."""
import asyncio
import json
import math
import time
import zipfile
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import layer_profile as lpf
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake

EXCERPT = Path(__file__).parent / "fixtures" / "h3c_synthetic_pace" / "plate_excerpt.gcode"


def scan(text: str, chunk: int = 7) -> dict:
    sc = lpf.LayerScanner()
    data = text.encode()
    for i in range(0, len(data), chunk):           # odd chunk sizes: a line split across chunks must still parse
        sc.feed_bytes(data[i:i + chunk])
    return sc.finish()


# ---------------- the synthetic H3C plate ----------------
def test_the_h3c_plate_is_numbered_by_its_own_m73_layers_and_clock():
    prof = lpf.scan_file(EXCERPT)
    rows = {r["layer"]: r for r in prof["layers"]}
    assert prof["layer_numbers"] == "m73" and prof["total_r_min"] == 4980.0
    assert sorted(rows) == [1, 2, 3]
    assert rows[1]["r_min"] == 4974.0                       # the R standing when `M73 L1` arrives
    assert prof["has_alpha"] and all(0 < r["alpha"] <= 20 for r in rows.values())
    assert rows[1]["optimal_speed_pct"] == lpf.optimal_speed_pct(rows[1]["alpha"])


def test_a_bambu_3mf_is_read_through_the_archive(tmp_path):
    arc = tmp_path / "job.gcode.3mf"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("Metadata/plate_1.gcode", EXCERPT.read_bytes())
        z.writestr("Metadata/plate_1.png", b"png")
    assert lpf.scan_file(arc) == lpf.scan_file(EXCERPT)


# ---------------- what alpha means (the daemon's formula) ----------------
SQUARE = """M83
M204 S2000
;LAYER_CHANGE
;Z:0.2
G1 X0 Y0 F6000
{moves}
"""


def square(side: float, laps: int) -> str:
    pts = [(side, 0), (side, side), (0, side), (0, 0)] * laps
    return SQUARE.format(moves="\n".join(f"G1 X{x} Y{y} E0.1" for x, y in pts))


def test_alpha_is_v2_minus_jv2_over_accel_times_segment():
    prof = scan(square(10, 20))
    (row,) = prof["layers"]
    v, scv, a, d = 100.0, 5.0, 2000.0, 10.0
    # every turn is 90 degrees (cos 0): the junction is the corner speed, give or take half a histogram bin
    jv = scv + (v - scv) * (-1 + 32.5 * 2 / 64)
    assert row["alpha"] == pytest.approx((v * v - jv * jv) / (a * d), rel=1e-3)


def test_short_twisty_moves_are_more_complex_than_long_straight_ones():
    long = scan(square(100, 5))["layers"][0]["alpha"]
    short = scan(square(2, 200))["layers"][0]["alpha"]
    assert short > 10 * long and lpf.optimal_speed_pct(short) < lpf.optimal_speed_pct(long)


def test_the_corner_speed_comes_from_the_file():
    plain = scan(square(10, 20))["layers"][0]["alpha"]
    klipper = scan("SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=20\n" + square(10, 20))["layers"][0]["alpha"]
    marlin = scan("M205 X20 Y20\n" + square(10, 20))["layers"][0]["alpha"]
    assert klipper == marlin < plain


def test_a_file_that_never_sets_an_acceleration_gets_no_chart():
    prof = scan(square(10, 20).replace("M204 S2000\n", ""))
    assert not prof["has_alpha"] and "alpha" not in prof["layers"][0]
    assert lpf.speed_graph(prof, 1) == []


def test_retracting_wipes_and_travel_are_not_extrusion():
    base = scan(square(10, 20))["layers"][0]["alpha"]
    noisy = scan(square(10, 20) + "\nG1 X5 Y5 E-0.8\nG0 X50 Y50\nG1 X0 Y0 F12000")["layers"][0]["alpha"]
    assert noisy == base


def test_absolute_extrusion_counts_only_forward_filament():
    rel = scan(square(10, 20))
    pts = [(10, 0), (10, 10), (0, 10), (0, 0)] * 20
    absolute = "M82\nM204 S2000\n;LAYER_CHANGE\nG1 X0 Y0 F6000\n" + \
        "\n".join(f"G1 X{x} Y{y} E{0.1 * (i + 1):.1f}" for i, (x, y) in enumerate(pts))
    assert scan(absolute)["layers"][0]["alpha"] == rel["layers"][0]["alpha"]


def test_an_arc_is_measured_along_the_arc():
    assert lpf._arc_length(10, 0, 0, 10, -10, 0, clockwise=False) == pytest.approx(math.pi * 10 / 2)
    assert lpf._arc_length(10, 0, 10, 0, -10, 0, clockwise=True) == pytest.approx(2 * math.pi * 10)


def test_orca_layers_count_from_one_and_the_purge_line_is_not_a_layer():
    text = "M83\nM204 S3000\nM73 P0 R30\nG1 X0 Y0 F6000\nG1 X100 Y0 E5\n" \
           ";LAYER_CHANGE\nM73 P10 R27\nG1 X100 Y10 E1\nG1 X0 Y10 E1\n" \
           ";LAYER_CHANGE\nM73 P20 R24\nG1 X0 Y20 E1\nG1 X100 Y20 E1\n"
    prof = scan(text)
    assert prof["layer_numbers"] == "comments" and [r["layer"] for r in prof["layers"]] == [1, 2]
    # the R STANDING when each layer begins (the slicer writes the next R a few lines into the layer)
    assert [r["r_min"] for r in prof["layers"]] == [30.0, 27.0] and prof["total_r_min"] == 30.0


def test_the_speed_graph_has_the_shape_the_charts_draw():
    prof = scan(square(10, 4) + "\n;LAYER_CHANGE\n" + square(5, 4).split(";Z:0.2\n", 1)[1]
                + "\n;LAYER_CHANGE\n" + square(2, 4).split(";Z:0.2\n", 1)[1])
    g = lpf.speed_graph(prof, 2)
    assert [e["status"] for e in g] == ["past", "current", "future"]
    assert set(g[0]) == {"layer", "alpha", "optimal_pct", "status"}
    # the daemon's own figure, passed through exactly as the Moonraker driver passes the daemon's file
    assert [e["optimal_pct"] for e in g] == [lpf.optimal_speed_pct(r["alpha"]) for r in prof["layers"]]


# ---------------- the cache and the worker ----------------
async def _in_process(path, out):
    assert lpf.main([str(path), str(out)]) == 0


async def test_a_profile_is_worked_out_once_then_served_from_disk(tmp_path):
    runs = []

    async def runner(path, out):
        runs.append(path)
        await _in_process(path, out)
    lp = lpf.LayerProfiles(tmp_path / "cache", runner=runner)
    assert lp.get(EXCERPT) is None                              # never blocks on a scan
    await lp._task
    assert lp.get(EXCERPT)["total_r_min"] == 4980.0
    again = lpf.LayerProfiles(tmp_path / "cache", runner=runner)
    assert again.get(EXCERPT)["total_r_min"] == 4980.0 and len(runs) == 1


async def test_a_failed_scan_is_not_retried_at_once(tmp_path):
    now = {"t": 0.0}
    calls = []

    async def broken(path, out):
        calls.append(path)
        raise RuntimeError("bad zip")
    lp = lpf.LayerProfiles(tmp_path / "cache", runner=broken, clock=lambda: now["t"])
    assert lp.get(EXCERPT) is None
    await lp._task
    assert lp.get(EXCERPT) is None and lp._task.done() and len(calls) == 1
    now["t"] = lp.RETRY_S + 1
    lp.get(EXCERPT)
    await lp._task
    assert len(calls) == 2


async def test_the_real_child_process_writes_the_profile(tmp_path):
    out = tmp_path / "p.json"
    await lpf._run_child(EXCERPT, out)
    assert json.loads(out.read_text())["total_r_min"] == 4980.0


def test_a_missing_file_is_none_not_an_error(tmp_path):
    assert lpf.LayerProfiles(tmp_path).get(tmp_path / "gone.gcode") is None
    assert lpf.LayerProfiles(tmp_path).get(None) is None


# ---------------- /analytics serves it when nothing else has a graph ----------------
class KeptFiles:
    def __init__(self, path):
        self.path, self.asked = path, []

    def kept_path(self, pid, file, started_at=None):
        self.asked.append((pid, file, started_at))
        return self.path


@pytest.fixture
async def hub(isolated_dirs, tmp_path):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    drv = ManagedFake({"id": "h3c", "family": "bambu"}, "x")
    drv.state = "printing"
    orig = drv.status

    async def with_job():
        st = await orig()
        st["job"] = {"file": "PLATE_two_trays", "started_at": "2026-12-18T09:05:00Z", "layer": 2, "total_layers": 3,
                     "progress": 0.1, "eta_method": "gcode"}
        return st
    drv.status = with_job
    mgr.entries["h3c"] = {"id": "h3c", "name": "H3C", "colour": "#fff", "family": "bambu", "host": "h"}
    mgr.drivers["h3c"] = drv
    mgr.connected.add("h3c")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(),
                  layer_profiles=lpf.LayerProfiles(tmp_path / "lp", runner=_in_process))
    ctx.print_files = KeptFiles(EXCERPT)
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    client.ctx = ctx
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()


async def test_a_bambu_printer_gets_the_complexity_chart_from_its_kept_file(hub):
    first = await (await hub.get("/v1/printers/h3c/analytics", headers=hub.h)).json()
    assert first["speed_graph"] == []                           # still being read: nothing yet, never a made-up graph
    await hub.ctx.layer_profiles._task
    j = await (await hub.get("/v1/printers/h3c/analytics", headers=hub.h)).json()
    assert [e["layer"] for e in j["speed_graph"]] == [1, 2, 3]
    assert [e["status"] for e in j["speed_graph"]] == ["past", "current", "future"]
    assert hub.ctx.print_files.asked[-1] == ("h3c", "PLATE_two_trays", "2026-12-18T09:05:00Z")


async def test_the_drivers_own_graph_still_wins(hub):
    drv = hub.ctx.manager.drivers["h3c"]

    async def own():
        return [{"layer": 5, "alpha": 0.9, "optimal_pct": 110, "status": "current"}]
    drv.speed_graph = own
    j = await (await hub.get("/v1/printers/h3c/analytics", headers=hub.h)).json()
    assert j["speed_graph"] == [{"layer": 5, "alpha": 0.9, "optimal_pct": 110, "status": "current"}]
    assert hub.ctx.print_files.asked == []


async def test_an_idle_printer_has_no_layer_chart(hub):
    hub.ctx.manager.drivers["h3c"].status = ManagedFake({"id": "h3c", "family": "bambu"}, "x").status
    j = await (await hub.get("/v1/printers/h3c/analytics", headers=hub.h)).json()
    assert j["speed_graph"] == []
