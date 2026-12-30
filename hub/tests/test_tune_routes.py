"""`GET /v1/printers/{id}/why-slow` end to end through the real app.

The route is READ-ONLY by contract. The strongest test here is the dullest one: after a full diagnosis the
driver's `sent` list is still empty. A tuning advisor that can also act is one bad inference away from a lost
plate, and this is the assertion that keeps it advisory.
"""
from __future__ import annotations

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
from printerpilot_hub.tune_history import TuneHistory

from fakes import ManagedFake
from tune_helpers import TuningFake, series


@pytest.fixture
async def hub(isolated_dirs):
    tmp = isolated_dirs
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08 Max", "colour": "#fff", "family": "moonraker",
                               "host": "fake.local", "brand": "Sovol", "model": "SV08 Max",
                               "shape": "corexy_enclosed"}
    drv = TuningFake("sv08-max")
    mgr.drivers["sv08-max"] = drv
    mgr.connected.add("sv08-max")
    hist = TuneHistory(tmp / "tune.sqlite")
    mgr.tune_history = hist
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec, tokens=TokenStore(),
                  started=time.time(), tune_history=hist)
    token = ctx.tokens.create("test")
    app = build_app(ctx)
    client = TestClient(TestServer(app))
    await client.start_server()
    client.session.headers["Authorization"] = f"Bearer {token}"
    yield client, ctx, drv
    await client.close()
    hist.close()


async def _seed(ctx, drv, samples=None):
    """Put a usable series in the store, as the 1 Hz status path would have done over the last few hours.

    Anchored to the REAL clock, not to a round number. The route also records a fresh sample of its own on the
    way through (`manager.printer` -> `tune_history.observe`), and a series seeded at epoch 1970 would leave a
    56-year gap between the history and that row -- one window spanning half a century, which is a measurement
    of nothing."""
    if samples is None:
        samples = series(factors=[(3.0, 9), (4.0, 9)], start=time.time() - 6 * 3600)
    for s in samples:
        ctx.tune_history._db.execute(
            "INSERT INTO tune_samples (printer_id, job_key, at_ms, layer, total_layers, progress, "
            "print_duration_s, speed_factor, nozzle_c, nozzle_target_c, live_velocity) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("sv08-max", "75x_parts.gcode@2025-05-26T04:37:57Z", int(s.at * 1000), s.layer, s.total_layers,
             s.progress, s.print_duration_s, s.speed_factor, s.nozzle_c, s.nozzle_target_c, s.live_velocity))
    ctx.tune_history._db.commit()
    # The printer's CURRENT layer must be the one its own history ends on. Otherwise the fresh sample the route
    # records on the way through jumps dozens of layers in a few seconds, inventing a rate no machine achieved
    # and making the speed-factor comparison meaningless.
    last = samples[-1]
    drv._layer = last.layer
    drv._fp = int((last.progress or 0.5) * drv._fs)


async def test_unknown_printer_is_a_404(hub):
    client, _, _ = hub
    assert (await client.get("/v1/printers/nope/why-slow")).status == 404


async def test_the_route_requires_the_app_token(hub):
    client, _, _ = hub
    del client.session.headers["Authorization"]
    assert (await client.get("/v1/printers/sv08-max/why-slow")).status == 401


async def test_the_advisor_never_sends_anything(hub):
    """The whole contract of this route in one assertion."""
    client, ctx, drv = hub
    await _seed(ctx, drv)
    r = await client.get("/v1/printers/sv08-max/why-slow")
    assert r.status == 200
    assert drv.sent == [], f"the advisor sent commands to the printer: {drv.sent}"


async def test_it_reads_the_file_from_the_head_not_from_the_start(hub):
    """Only the file AHEAD of the print head can overwrite a setting changed now."""
    client, ctx, drv = hub
    await _seed(ctx, drv)
    await client.get("/v1/printers/sv08-max/why-slow")
    assert drv.ranges_asked, "the route did not read the running file at all"
    start, length = drv.ranges_asked[0]
    assert start == drv._fp, "it must read from the byte the print has reached"
    assert length > 0


async def test_the_answer_carries_the_diagnosis_and_the_eliminations(hub):
    client, ctx, drv = hub
    await _seed(ctx, drv)
    body = await (await client.get("/v1/printers/sv08-max/why-slow")).json()
    assert body["confirmed"] == ["junction_limited"]
    assert set(body["ruled_out"]) >= {"thermally_limited", "dwell_limited", "feedrate_not_scaled"}
    assert body["exhausted"] == ["speed_factor_exhausted"]
    assert "WHAT I RULED OUT, AND HOW" in body["plain"]
    assert body["printer"]["id"] == "sv08-max"
    # Every finding states what it measured, so the number behind a claim is always reachable.
    assert all("measured" in f for f in body["findings"])


async def test_each_suggested_command_says_what_the_safety_check_will_do(hub):
    """The route consults the mid-print safety profiles and reports their answer. It does not decide them, and
    it does not route around them: `SET_VELOCITY_LIMIT` is not on the mid-print allowlist, so the honest thing
    to tell the app is that acting on this will need a confirmation."""
    client, ctx, drv = hub
    await _seed(ctx, drv)
    body = await (await client.get("/v1/printers/sv08-max/why-slow")).json()
    offered = [lv for lv in body["levers"] if lv["command"]]
    assert offered, "the reference case has at least one offerable lever"
    for lv in offered:
        assert lv["needs_confirmation"] is True, lv
    # A lever with no command is not pretending the question was asked.
    for lv in [lv for lv in body["levers"] if not lv["command"]]:
        assert lv["needs_confirmation"] is None


async def test_a_command_that_always_cards_is_reported_as_needing_confirmation(hub):
    """A form can be ALLOWED mid-print and still card in every state -- `Decision.card_always`, which the U1's
    own stop macro sets. Reading `allowed` alone reported "no confirmation needed" for a command the executor
    will card regardless: the gate's answer misquoted in the permissive direction."""
    client, ctx, drv = hub
    await _seed(ctx, drv)
    import printerpilot_hub.server as srv
    from printerpilot_hub.safety import Decision

    class AlwaysCards:
        def check(self, action, forms):
            return Decision(True, "ok", card_always=True)     # allowed, but always carded

    class Profiles:
        def for_printer(self, identity):
            return AlwaysCards()

    real = srv.safety.Profiles
    srv.safety.Profiles = Profiles
    try:
        body = await (await client.get("/v1/printers/sv08-max/why-slow")).json()
    finally:
        srv.safety.Profiles = real
    offered = [lv for lv in body["levers"] if lv["command"]]
    assert offered
    for lv in offered:
        assert lv["needs_confirmation"] is True, lv


async def test_a_printer_that_cannot_report_its_settings_says_so(hub):
    """Degrades to an admission, not a guess."""
    client, ctx, _ = hub
    drv = TuningFake("sv08-max", support_motion=False, support_range=False)
    ctx.manager.drivers["sv08-max"] = drv
    await _seed(ctx, drv)
    body = await (await client.get("/v1/printers/sv08-max/why-slow")).json()
    assert body["confirmed"] == [], "nothing may be confirmed with neither the settings nor the file"
    assert len(body.get("could_not_read") or []) == 2
    assert "cannot tell" in body["headline"] or "could not read" in body["plain"]


async def test_an_idle_printer_gets_a_plain_answer_not_an_error(hub):
    client, ctx, _ = hub
    ctx.manager.drivers["sv08-max"].state = "idle"
    r = await client.get("/v1/printers/sv08-max/why-slow")
    assert r.status == 200
    assert "not printing" in (await r.json())["headline"]
