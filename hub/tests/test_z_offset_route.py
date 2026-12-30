"""The Z-offset nudge on the live print screen, end to end on the hub side.

NOT A STUB THAT ACCEPTS ANYTHING. A real hub (`build_app`, the real `Executor` and safety profiles) sits in front of a
REAL `MoonrakerDriver` that talks HTTP to a small fake Klipper which actually applies `SET_GCODE_OFFSET` to its own
`gcode_move.homing_origin` (`z_offset_rig.py`). So the test fails if the request shape is wrong, if the hub's mid-print
policy would put a card in front of it, if the driver does not declare the capability, or if the new offset does not come
back out.

The request bodies are read from `PrinterPilotTests/Fixtures/z-offset-wire.json`, the same file the phone's tests
compare their buttons against.
"""
import json
from pathlib import Path

import pytest

import z_offset_rig as R
from z_offset_rig import START_Z

ROOT = Path(__file__).resolve().parents[2]
WIRE = json.loads((ROOT / "PrinterPilotTests" / "Fixtures" / "z-offset-wire.json").read_text())["requests"]


@pytest.fixture
async def rig(isolated_dirs):
    r = await R.build_rig()
    hub = R.hub_client(r)
    await hub.start_server()
    hub.h = {"Authorization": f"Bearer {r.token}"}
    yield hub, r.fk
    await hub.close()
    await r.close()


async def printer(hub):
    r = await hub.get("/v1/printers/u1", headers=hub.h)
    assert r.status == 200
    return await r.json()


async def test_the_printer_offers_the_nudge_and_reports_its_offset(rig):
    hub, fk = rig
    p = await printer(hub)
    assert "z_offset" in p["capabilities"], "a Klipper printer with gcode_move must declare the capability"
    assert p["z_offset"] == pytest.approx(START_Z, abs=1e-4)


@pytest.mark.parametrize("req", WIRE, ids=lambda r: r["label"])
async def test_each_button_request_reaches_the_printer_with_the_right_value_and_no_card(rig, req):
    hub, fk = rig
    r = await hub.post("/v1/printers/u1/commands", headers=hub.h, json={**req["body"], "expect_state": "printing"})
    assert r.status == 200, await r.text()                      # 200, not the 428 a card would be
    assert fk.posted == [req["body"]["args"]["line"]]           # exactly the line, once
    assert fk.z == pytest.approx(START_Z + req["adjust"], abs=1e-6)
    assert (await printer(hub))["z_offset"] == pytest.approx(START_Z + req["adjust"], abs=1e-4)


async def test_it_works_while_paused_too(rig):
    hub, fk = rig
    fk.state = "paused"
    r = await hub.post("/v1/printers/u1/commands", headers=hub.h,
                       json={**WIRE[1]["body"], "expect_state": "paused"})
    assert r.status == 200 and fk.posted == [WIRE[1]["body"]["args"]["line"]]


async def test_a_nudge_past_the_hubs_limit_is_a_card_and_sends_nothing(rig):
    hub, fk = rig
    body = {"action": "gcode", "args": {"line": "SET_GCODE_OFFSET Z_ADJUST=1.50 MOVE=1"}, "expect_state": "printing"}
    r = await hub.post("/v1/printers/u1/commands", headers=hub.h, json=body)
    assert r.status == 428 and (await r.json())["confirm_token"]
    assert fk.posted == [] and fk.z == START_Z
