"""AI search history: every run is written down when it ends, however it ends, and can be listed, reopened and deleted.

Each test names the MUTATION that must turn it red.
"""
import asyncio
import json

from ask_helpers import SeqProvider, install
from printerpilot_hub.ask import history as hist
from printerpilot_hub.server import CTX
from test_agentic_search import Router, route_sites, sse, types
from test_slicer_server import hub                           # noqa: F401  (hub is a fixture)

H = "/v1/ask/ai-search/history"


async def _settled(ctx, recorded=True):
    """The stream's body ends BEFORE its finally runs (that is where the run is written down), so wait for the lock to clear and
    then for the row to land."""
    for _ in range(300):
        if not ctx.live_search_running and (not recorded or (ctx.ai_search_history and ctx.ai_search_history.list())):
            return
        await asyncio.sleep(0.01)
    if recorded:
        raise AssertionError("the search was never recorded")


def _wire(hub, router=None):
    ctx = hub.server.app[CTX]
    install(ctx, SeqProvider({}))
    ctx.llm.default_provider = lambda: router or Router()
    factory, sites = route_sites()
    ctx.live_sites_factory = factory
    return ctx


async def test_a_finished_stream_is_recorded_with_its_exact_events(hub):
    """MUTATION: drop the `_record_ai_search` call from the stream's finally, or store anything but the emitted dicts."""
    ctx = _wire(hub)
    r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "a bendy dragon"})
    streamed = sse(await r.text())
    await _settled(ctx)
    rows = (await (await hub.get(H, headers=hub.h)).json())["searches"]
    assert len(rows) == 1 and rows[0]["description"] == "a bendy dragon" and rows[0]["finished"] is True
    assert rows[0]["find_count"] == sum(1 for e in streamed if e["type"] == "find") > 0
    assert "events" not in rows[0]
    full = await (await hub.get(f"{H}/{rows[0]['id']}", headers=hub.h)).json()
    assert full["events"] == streamed


async def test_the_one_answer_route_records_too(hub):
    """MUTATION: remove the record call from `ask_ai_search_run`."""
    _wire(hub)
    r = await hub.post("/v1/ask/ai-search/run", headers=hub.h, json={"description": "a bendy dragon"})
    events = (await r.json())["events"]
    rows = (await (await hub.get(H, headers=hub.h)).json())["searches"]
    assert len(rows) == 1 and rows[0]["finished"] is True
    assert (await (await hub.get(f"{H}/{rows[0]['id']}", headers=hub.h)).json())["events"] == events


async def test_a_dropped_phone_still_saves_the_finds_so_far(hub, monkeypatch):
    """The phone goes away after the first find. MUTATION: record only on a normal finish (inside the try, not the finally),
    or build the event list after the loop instead of as it goes."""
    from aiohttp import web
    ctx = _wire(hub)
    real_write = web.StreamResponse.write
    state = {"finds": 0}

    async def write(self, data):
        if data.startswith(b"data: ") and b'"type": "find"' in data:
            state["finds"] += 1
            if state["finds"] == 2:
                raise ConnectionResetError("the phone went away")
        return await real_write(self, data)
    monkeypatch.setattr(web.StreamResponse, "write", write)
    try:
        r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})
        await r.read()
    except Exception:
        pass
    await _settled(ctx)
    monkeypatch.setattr(web.StreamResponse, "write", real_write)
    assert ctx.live_search_running is False
    rows = (await (await hub.get(H, headers=hub.h)).json())["searches"]
    assert len(rows) == 1 and rows[0]["finished"] is False and rows[0]["find_count"] >= 2
    full = await (await hub.get(f"{H}/{rows[0]['id']}", headers=hub.h)).json()
    assert types(full["events"])[0] == "started" and "done" not in types(full["events"])


async def test_a_history_write_failure_does_not_break_the_search_or_leave_the_lock(hub, monkeypatch):
    """MUTATION: let the exception out of `_record_ai_search`: the response dies and the lock stays held."""
    ctx = _wire(hub)

    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(hist.AISearchHistory, "record", boom)
    r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})
    assert r.status == 200 and "summary" in types(sse(await r.text()))
    await _settled(ctx, recorded=False)
    assert ctx.live_search_running is False


async def test_a_search_that_said_nothing_is_not_recorded(hub):
    """A refused search (no AI) has no events. MUTATION: drop the empty-events guard in `record`."""
    r = await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})
    assert r.status == 422
    assert (await (await hub.get(H, headers=hub.h)).json())["searches"] == []


def test_only_the_newest_200_are_kept(tmp_path):
    """MUTATION: remove the DELETE in `record`, or keep the OLDEST rows."""
    h = hist.AISearchHistory(tmp_path / "h.sqlite")
    ev = [{"type": "started"}, {"type": "find"}, {"type": "done"}]
    for n in range(hist.MAX_SEARCHES + 5):
        h.record(f"id{n}", "2026-11-09T10:00:00Z", f"d{n}", ev, True)
    rows = h.list()
    assert len(rows) == 200 and rows[0]["id"] == "id204" and rows[-1]["id"] == "id5"
    assert h.get("id0") is None and h.get("id204") is not None


def test_a_rerecorded_id_replaces_rather_than_duplicates(tmp_path):
    h = hist.AISearchHistory(tmp_path / "h.sqlite")
    h.record("a", "t", "d", [{"type": "started"}], False)
    h.record("a", "t", "d", [{"type": "started"}, {"type": "find"}], False)
    assert len(h.list()) == 1 and h.list()[0]["find_count"] == 1


async def test_delete_removes_it_and_a_second_delete_is_404(hub):
    """MUTATION: make delete a no-op."""
    ctx = _wire(hub)
    await (await hub.post("/v1/ask/ai-search/stream", headers=hub.h, json={"description": "dragon"})).text()
    await _settled(ctx)
    sid = (await (await hub.get(H, headers=hub.h)).json())["searches"][0]["id"]
    assert (await hub.delete(f"{H}/{sid}", headers=hub.h)).status == 200
    assert (await (await hub.get(H, headers=hub.h)).json())["searches"] == []
    assert (await hub.get(f"{H}/{sid}", headers=hub.h)).status == 404
    assert (await hub.delete(f"{H}/{sid}", headers=hub.h)).status == 404


async def test_history_routes_need_the_token(hub):
    """MUTATION: register the routes outside the auth middleware."""
    assert (await hub.get(H)).status in (401, 403)
    assert (await hub.get(f"{H}/x")).status in (401, 403)
    assert (await hub.delete(f"{H}/x")).status in (401, 403)
