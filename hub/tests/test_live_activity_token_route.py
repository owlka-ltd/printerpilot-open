"""`POST /v1/live-activity-token` accepts the FLEET activity, and still refuses a made-up printer.

WHY THIS ROUTE NEEDED A TEST OF ITS OWN. The app has run ONE Live Activity carrying every running print,
because iOS draws the Dynamic Island's compact presentation only when a single activity is active -- with one
activity per print the user's three prints could never produce it, which is exactly what he reported. That one
activity is about every printer and therefore about no single one, but this route is keyed on a printer and
used to answer 404 for anything it did not recognise.

A 404 HERE IS THE QUIETEST POSSIBLE FAILURE. The handover is fire-and-forget; the app treats a
refusal as "this hub is too old for the route" and carries on. Everything keeps working while the
app is in the foreground. The tile only stops updating once the app is closed -- which is the state
that matters for a print finishing overnight, and the one nobody is watching.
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
from printerpilot_hub.state import HubState

from fakes import ManagedFake

TOKEN = "a1b2c3d4e5f6a7b8"


@pytest.fixture
async def hub(isolated_dirs):
    tmp = isolated_dirs
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=rec, driver_factory=lambda fam: ManagedFake)
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08 Max", "colour": "#6BB5FF",
                               "family": "moonraker", "host": "fake.local", "brand": "Sovol",
                               "model": "SV08 Max", "shape": "corexy_enclosed"}
    state = HubState(path=tmp / "hub_state.json")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec, tokens=TokenStore(),
                  started=time.time(), state=state)
    auth = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.session.headers["Authorization"] = f"Bearer {auth}"
    yield client, ctx
    await client.close()


async def test_the_fleet_activity_id_is_accepted(hub):
    """MUTATION: drop the `printer_id != FLEET_ACTIVITY_ID` branch in `register_live_activity`."""
    client, ctx = hub
    r = await client.post("/v1/live-activity-token",
                          json={"token": TOKEN, "printer_id": HubState.FLEET_ACTIVITY_ID})
    assert r.status == 200, await r.text()
    assert ctx.state.activity_tokens(HubState.FLEET_ACTIVITY_ID) == [TOKEN]


async def test_a_real_printer_is_still_accepted(hub):
    client, ctx = hub
    r = await client.post("/v1/live-activity-token",
                          json={"token": TOKEN, "printer_id": "sv08-max"})
    assert r.status == 200
    assert ctx.state.activity_tokens("sv08-max") == [TOKEN]


async def test_an_unknown_printer_is_still_refused(hub):
    """The reserved id is ONE id, not an open door: a typo or a stale printer must still 404, or a
    token accumulates against a printer that does not exist and every push to it is wasted.

    MUTATION: accept any printer_id."""
    client, _ = hub
    r = await client.post("/v1/live-activity-token",
                          json={"token": TOKEN, "printer_id": "no-such-printer"})
    assert r.status == 404


async def test_the_token_shape_is_still_checked(hub):
    client, _ = hub
    r = await client.post("/v1/live-activity-token",
                          json={"token": "not a token!", "printer_id": HubState.FLEET_ACTIVITY_ID})
    assert r.status == 422


async def test_the_activity_id_is_kept_so_a_reissued_token_keeps_the_cards_age(hub):
    """the app sends ActivityKit's id for the card. MUTATION: ignore `activity_id` in the route."""
    client, ctx = hub
    r = await client.post("/v1/live-activity-token",
                          json={"token": TOKEN, "printer_id": HubState.FLEET_ACTIVITY_ID, "activity_id": "ACT-1"})
    assert r.status == 200
    assert ctx.state.activities()[0]["activity_id"] == "ACT-1"


async def test_the_push_to_start_token_is_stored(hub):
    """`POST /v1/live-activity-start-token`: the token that lets the hub start a card with the app closed."""
    client, ctx = hub
    r = await client.post("/v1/live-activity-start-token",
                          json={"token": TOKEN, "device": "phone-1", "apns_environment": "sandbox"})
    assert r.status == 200, await r.text()
    assert [(t["token"], t.get("device"), t.get("apns_environment")) for t in ctx.state.start_tokens()] == \
        [(TOKEN, "phone-1", "sandbox")]
    r = await client.post("/v1/live-activity-start-token", json={"token": "not a token!"})
    assert r.status == 422
