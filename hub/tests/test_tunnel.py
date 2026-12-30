"""The relay door: the hub's real v1 API reached through call_route / Tunnel, with no second router."""
import asyncio

import pytest
from aiohttp import web

from printerpilot_hub import tunnel as tunnel_mod
from printerpilot_hub.server import CTX
from printerpilot_hub.tunnel import Tunnel, call_route

from relay_helpers import close_hub, make_hub

PEER = "phone-routing-key"


@pytest.fixture
async def hub():
    h = await make_hub()
    yield h
    await close_hub(h)


async def http_json(hub, method, path, **kw):
    r = await hub.request(method, path, headers=hub.h, **kw)
    return r.status, await r.json()


async def test_same_json_and_status_as_http(hub):
    for path in ("/v1/printers", "/v1/printers/sv08-max", "/v1/printers/nope", "/v1/health"):
        want = await http_json(hub, "GET", path)
        got = await call_route(hub.app, PEER, "GET", path, None, None)
        if path == "/v1/health":                       # uptime ticks; compare the shape
            assert got[0] == want[0] and got[1].keys() == want[1].keys()
        else:
            assert got == want, path
    assert (await call_route(hub.app, PEER, "GET", "/v1/printers/nope", None, None))[0] == 404


async def test_a_plus_in_a_path_reaches_the_handler_as_a_plus_over_the_relay(hub, monkeypatch):
    """The phone sends the query as a JSON dict, raw. The tunnel must re-encode it so "C++ Models" is not read as
    "C   Models" (the bug the app's HTTP client had): checked here, where it is decided."""
    seen = []
    ctx = hub.app[CTX]
    monkeypatch.setattr(ctx.files, "list_dir", lambda p: seen.append(p) or {"path": p, "entries": []})
    await call_route(hub.app, PEER, "GET", "/v1/files/list", {"path": "/Users/alex/C++ Models & more"}, None)
    assert seen == ["/Users/alex/C++ Models & more"]


async def test_a_body_bigger_than_the_stream_buffer_arrives_whole():
    """aiohttp 3.14 pauses a connection once an unread body passes twice the reader's limit, and a relayed request has no
    connection to pause: at the old fixed limit (64 KB) every body over 128 KB raised AssertionError out of call_route.
    MUTATION: give StreamReader the fixed 2 ** 16 again -> red."""
    async def echo(request):
        text = (await request.json())["blob"]
        return web.json_response({"length": len(text), "ends": text[-3:]})

    app = web.Application()
    app.router.add_post("/echo", echo)
    blob = "x" * (512 * 1024) + "end"                 # past 128 KB, under aiohttp's 1 MB request cap
    assert await call_route(app, PEER, "POST", "/echo", None, {"blob": blob}) == (200, {"length": len(blob), "ends": "end"})


async def test_no_bearer_over_the_tunnel_but_http_still_demands_one(hub):
    assert (await hub.get("/v1/printers")).status == 401               # HTTP is unchanged
    status, body = await call_route(hub.app, PEER, "GET", "/v1/printers", None, None)
    assert status == 200 and body[0]["id"] == "sv08-max"


async def test_a_request_cannot_claim_to_be_from_the_relay_over_http(hub):
    r = await hub.get("/v1/printers", headers={"relay_peer": "x", "X-Relay-Peer": "x"})
    assert r.status == 401


async def test_commands_go_through_the_real_executor_with_its_real_errors(hub):
    ok = await call_route(hub.app, PEER, "POST", "/v1/printers/sv08-max/commands", None,
                          {"action": "pause", "args": {}, "expect_state": "printing"})
    assert ok[0] == 200 and hub.drv.sent == [("pause", {})]
    mismatch = {"action": "pause", "args": {}, "expect_state": "idle"}
    via_http = await http_json(hub, "POST", "/v1/printers/sv08-max/commands", json=mismatch)
    via_tunnel = await call_route(hub.app, PEER, "POST", "/v1/printers/sv08-max/commands", None, mismatch)
    assert via_tunnel == via_http and via_tunnel[0] == 409
    assert hub.drv.sent == [("pause", {})]                              # the safety rule still refused it


async def test_query_and_unknown_route_and_bad_path(hub):
    s, b = await call_route(hub.app, PEER, "GET", "/v1/ledger/attempts", {"limit": 5}, None)
    assert s == 200 and isinstance(b, list)
    s, b = await call_route(hub.app, PEER, "GET", "/v1/nonsense", None, None)
    assert s == 404 and set(b) == {"reason", "fix"}
    for bad in ("v1/printers", "//evil/v1/printers", "/v1/printers?x=1"):
        assert (await call_route(hub.app, PEER, "GET", bad, None, None))[0] == 400


async def test_binary_responses_are_wrapped_and_streams_refused(hub):
    s, b = await call_route(hub.app, PEER, "GET", "/v1/cameras/sv08-max-cam/snapshot", None, None)
    assert s == 200 and b["content_type"] == "image/jpeg" and b["data_b64"]
    s, b = await call_route(hub.app, PEER, "GET", "/v1/printers/sv08-max/stream", None, None)
    assert s == 501 and "relay" in b["reason"]
    s, _ = await call_route(hub.app, PEER, "GET", "/v1/cameras/sv08-max-cam/live", None, None)
    assert s == 501


async def test_the_seam_still_reaches_the_real_route_table(hub):
    """A route added to the app AFTER the tunnel exists is reachable through it with no tunnel change:
    there is no second routing table to keep in step."""
    async def late(request):
        return web.json_response({"late": request.query.get("a")})
    hub.app.router._frozen = False
    hub.app.router.add_get("/v1/late", late)
    assert await call_route(hub.app, PEER, "GET", "/v1/late", {"a": "1"}, None) == (200, {"late": "1"})
    assert hub.app[CTX] is hub.ctx


def cmd(rid="R1", expect="printing", method="POST"):
    return {"k": "req", "id": rid, "method": method, "path": "/v1/printers/sv08-max/commands", "query": None,
            "body": {"action": "pause", "args": {}, "expect_state": expect}}


async def test_repeated_id_runs_a_command_once_and_answers_identically(hub):
    t = Tunnel(hub.app)
    first = await t.handle(PEER, cmd())
    again = await t.handle(PEER, cmd())
    assert first == again and first["k"] == "res" and first["id"] == "R1" and first["status"] == 200
    assert hub.drv.sent == [("pause", {})]                              # sent ONCE
    await t.handle(PEER, cmd("R2"))
    assert len(hub.drv.sent) == 2                                       # a new id is a new call


async def test_in_flight_duplicate_shares_one_execution(hub):
    gate = asyncio.Event()
    real = hub.drv.send

    async def slow(action, args):
        await gate.wait()
        return await real(action, args)
    hub.drv.send = slow
    t = Tunnel(hub.app)
    a = asyncio.create_task(t.handle(PEER, cmd()))
    await asyncio.sleep(0.05)
    b = asyncio.create_task(t.handle(PEER, cmd()))
    await asyncio.sleep(0.05)
    gate.set()
    ra, rb = await asyncio.gather(a, b)
    assert ra == rb and hub.drv.sent == [("pause", {})]


async def test_dedup_is_per_phone_and_expires(hub):
    now = [1000.0]
    t = Tunnel(hub.app, clock=lambda: now[0])
    await t.handle("phone-A", cmd())
    await t.handle("phone-B", cmd())                                    # same id, other phone: its own call
    assert len(hub.drv.sent) == 2
    now[0] += tunnel_mod.DEDUP_WINDOW_S + 1
    await t.handle("phone-A", cmd())                                    # window over: runs again
    assert len(hub.drv.sent) == 3


async def test_same_id_for_a_different_request_is_refused_not_merged(hub):
    t = Tunnel(hub.app)
    await t.handle(PEER, cmd())
    r = await t.handle(PEER, cmd(expect="idle"))
    assert r["status"] == 409 and "already used" in r["body"]["reason"] and len(hub.drv.sent) == 1


async def test_get_is_rerun_not_replayed(hub):
    t = Tunnel(hub.app)
    req = {"k": "req", "id": "G1", "method": "GET", "path": "/v1/printers/sv08-max", "query": None, "body": None}
    assert (await t.handle(PEER, req))["body"]["state"] == "printing"
    hub.drv.state = "paused"
    assert (await t.handle(PEER, req))["body"]["state"] == "paused"


async def test_malformed_requests(hub):
    t = Tunnel(hub.app)
    assert await t.handle(PEER, {"k": "req", "method": "GET", "path": "/v1/printers"}) is None   # no id: no answer
    r = await t.handle(PEER, {"k": "req", "id": "X", "method": "TRACE", "path": "/v1/printers"})
    assert r["id"] == "X" and r["status"] == 400
    r = await t.handle(PEER, {"k": "req", "id": "Y", "method": "GET", "path": 5})
    assert r["status"] == 400


async def test_a_5xx_is_not_cached_under_its_id_so_a_retry_gets_a_fresh_attempt(hub):
    t = Tunnel(hub.app)
    hub.drv.fail_send = RuntimeError("boom")
    first = await t.handle(PEER, cmd())
    assert first["status"] >= 500 and hub.drv.sent == []
    hub.drv.fail_send = None                                            # the printer recovered
    again = await t.handle(PEER, cmd())
    assert again["status"] == 200 and hub.drv.sent == [("pause", {})]   # same id, ran for real this time
    assert (await t.handle(PEER, cmd())) == again and len(hub.drv.sent) == 1   # a success IS still suppressed


async def test_a_timeout_is_not_cached_either(hub, monkeypatch):
    monkeypatch.setattr(tunnel_mod, "CALL_TIMEOUT_S", 0.05)
    gate = asyncio.Event()
    real = hub.drv.send

    async def slow(action, args):
        await gate.wait()
        return await real(action, args)
    hub.drv.send = slow
    t = Tunnel(hub.app)
    assert (await t.handle(PEER, cmd()))["status"] == 504
    gate.set()
    again = await t.handle(PEER, cmd())
    assert again["status"] == 200


# ---------------------------------------------------------------------------------------------------------
# THE HUB'S OWN CLOCK MUST NOT OVERRULE THE PHONE'S
# ---------------------------------------------------------------------------------------------------------


def test_the_tunnels_backstop_is_not_shorter_than_the_longest_wait_the_phone_will_sit_through():
    """`CALL_TIMEOUT_S` was 55 s and it cuts off every relayed call, so the phone's own ceiling never reached
    the decision. `POST /v1/ask/design` is not `not_tunnelled`, and generation was measured at 19.3, 21.0,
    48.3 and 68.9 seconds -- so the slowest ordinary brief already came back 504 over the relay, which is
    the customer's route whenever they are not on their own network.

    It was missed because everyone looked OUTWARD, at the relay service and its NGINX (3,600 s, measured).
    Both were fine. The cap was in the hub's own front door.

    MUTANT: put `CALL_TIMEOUT_S` back to 55, or to anything below `APP_LONGEST_WAIT_S`.
    """
    assert tunnel_mod.CALL_TIMEOUT_S >= tunnel_mod.APP_LONGEST_WAIT_S, (
        "the hub's backstop must be at least the longest wait the phone is willing to sit through "
        f"({tunnel_mod.APP_LONGEST_WAIT_S} s, AskTimeouts.design), or the hub decides instead of the app"
    )
    # 55 s is named so that a future edit cannot restore it believing it was never a problem.
    assert tunnel_mod.CALL_TIMEOUT_S > 55.0, "55 s was the bug, not a baseline to return to"


def test_the_swift_ceiling_this_mirrors_is_still_what_it_says_it_is():
    """`APP_LONGEST_WAIT_S` is a number copied across a language boundary, and nothing compiles the two
    together. So the copy is checked against the source: if `AskTimeouts.design` moves and this does not,
    the hub quietly becomes the shorter clock again, which is the whole defect.

    Reading the Swift is crude and is the only thing available from here. It is skipped rather than failed
    when the file is absent, because the hub is deployed on its own and a missing app checkout is not a
    hub fault.

    MUTANT: change `AskTimeouts.design` in HubClient.swift without changing `APP_LONGEST_WAIT_S`.
    """
    import pathlib
    import re
    swift = pathlib.Path(__file__).resolve().parents[2] / "PrinterPilot" / "Hub" / "HubClient.swift"
    if not swift.exists():
        pytest.skip("no app checkout beside this hub, so there is nothing to compare against")
    m = re.search(r"static let design:\s*TimeInterval\s*=\s*([0-9.]+)", swift.read_text())
    assert m, "AskTimeouts.design was renamed or removed; APP_LONGEST_WAIT_S now mirrors nothing"
    assert float(m.group(1)) == tunnel_mod.APP_LONGEST_WAIT_S, (
        f"AskTimeouts.design is {m.group(1)} s but APP_LONGEST_WAIT_S is {tunnel_mod.APP_LONGEST_WAIT_S} s. "
        "Move both, or the hub's backstop becomes the shorter clock again."
    )


def test_the_swift_hub_budget_is_what_the_pythons_own_constants_add_up_to():
    """`AskTimeouts.hubBudgetSingle` in the Swift is 1,680 s, and that number is the whole justification for
    the app's ceiling. It is HAND-COPIED from the constants below, and nothing compiles the two together, so
    the reviewer's point stands on its own: the Swift cannot notice the Python changing.

    This is that gap closed from the side that CAN see both. It adds the real constants up rather than
    restating the total, so moving any one of them moves this test's expectation with it.

    It lives in the tunnel's test file because it is the other half of the same two-clocks problem, and both
    halves should turn red together rather than in two places nobody connects.

    MUTANT: change GEN_ATTEMPTS, claude_cli.TIMEOUT_S, DEFAULT_WALL_S or DEFAULT_TIMEOUT_S without moving
    AskTimeouts.hubBudgetSingle.
    """
    import pathlib
    import re
    from printerpilot_hub.ask import make as ask_make
    from printerpilot_hub.cad import sandbox as cad_sandbox
    from printerpilot_hub.cad import worker as cad_worker
    from printerpilot_hub.llm.providers import claude_cli

    model = claude_cli.TIMEOUT_S
    per_attempt = model + cad_sandbox.DEFAULT_WALL_S + cad_worker.DEFAULT_TIMEOUT_S
    # The catalogue fallback is TWO model calls: ask/design.py propose_design does choose_shape, then propose.
    budget = ask_make.GEN_ATTEMPTS * per_attempt + 2 * model

    swift = pathlib.Path(__file__).resolve().parents[2] / "PrinterPilot" / "Hub" / "HubClient.swift"
    if not swift.exists():
        pytest.skip("no app checkout beside this hub, so there is nothing to compare against")
    m = re.search(r"static let hubBudgetSingle:\s*TimeInterval\s*=\s*([0-9.]+)", swift.read_text())
    assert m, "AskTimeouts.hubBudgetSingle was renamed or removed; the app's ceiling now rests on nothing"
    assert float(m.group(1)) == budget, (
        f"the hub's own constants add up to {budget:g} s but AskTimeouts.hubBudgetSingle says {m.group(1)}. "
        "The app's ceiling has to outlast the hub's budget, so move both."
    )


def test_the_catalogue_fallback_really_is_two_model_calls():
    """The arithmetic above counts the fallback as two model calls, and I counted it as one the first time.
    A wrong term makes the whole argument an opinion with a table, so the count is checked rather than
    remembered: `propose_design` calls `choose_shape` and then `propose`, and both reach the provider.

    MUTANT: drop either call from propose_design (the budget above would then be 300 s too high).
    """
    import inspect
    from printerpilot_hub.ask import design as ask_design
    src = inspect.getsource(ask_design.propose_design)
    assert "choose_shape(provider" in src, "the shape-choosing model call is gone"
    assert "propose(ctx" in src and "provider=provider" in src, "the sizing model call is gone"
