"""The ledger's list must cross the relay: ETA history thinned unless asked for, and paging.

Measured on the live hub that day: one SV08 Max print held 105,492 ETA predictions (10 MB of JSON), that printer's list
was 52 MB and the Bambu A1's 66 MB. The phone took over three minutes to read it, and the relay refuses a frame over
1 MiB. Every client reader of the list uses only the first and last estimate (`EstimateStory` in the phone and the Mac),
so the hub now sends just the predictions that decide those, unless `?full=1`.
"""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake

T0 = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)
RELAY_FRAME = 1_048_576


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def put_etas(lg: Ledger, aid: str, rows: list[tuple[datetime, datetime]]) -> None:
    """Many predictions at once. `record_eta` stamps `at` with the real clock, so it cannot build a history."""
    with lg._conn() as db:
        db.executemany("INSERT INTO eta_predictions(attempt_id,at,predicted_finish,method) VALUES(?,?,?,?)",
                       [(aid, iso(at), iso(pf), "blend") for at, pf in rows])


def estimate_story(started: str, preds: list[dict]):
    """What both clients' `EstimateStory.make` reads: the earliest and latest prediction finishing after the start."""
    usable = sorted((p for p in preds if p["predicted_finish"] > started), key=lambda p: p["at"])
    return (usable[0]["predicted_finish"], usable[-1]["predicted_finish"]) if usable else None


def long_print(lg: Ledger, n: int, printer="sv08-max", start=T0) -> str:
    aid = lg.start_attempt(printer, started_at=start)
    # Two bad records first (a finish BEFORE the start), then a prediction a second for n seconds, drifting later.
    rows = [(start + timedelta(seconds=1), start - timedelta(minutes=5)),
            (start + timedelta(seconds=2), start - timedelta(minutes=1))]
    rows += [(start + timedelta(seconds=3 + i), start + timedelta(hours=10, seconds=i // 10)) for i in range(n)]
    rows += [(start + timedelta(seconds=4 + n), start - timedelta(hours=1))]      # and a bad one last
    put_etas(lg, aid, rows)
    assert lg.finish_attempt(aid, "success", ended_at=start + timedelta(hours=11))
    return aid


@pytest.fixture
def lg():
    ledger = Ledger()
    yield ledger
    ledger.close()


def test_ends_keeps_exactly_what_the_first_and_last_estimate_read(lg):
    aid = long_print(lg, 500)
    full = lg.attempt(aid)
    ends = lg.attempt(aid, eta="ends")
    assert len(full["eta_predictions"]) == 503
    assert len(ends["eta_predictions"]) == 4
    # Same shape, time order, and the estimate story a client draws is IDENTICAL to the one from the full history.
    assert set(ends["eta_predictions"][0]) == {"at", "predicted_finish", "method"}
    assert [p["at"] for p in ends["eta_predictions"]] == sorted(p["at"] for p in ends["eta_predictions"])
    assert estimate_story(full["started_at"], ends["eta_predictions"]) == \
        estimate_story(full["started_at"], full["eta_predictions"])
    assert estimate_story(full["started_at"], full["eta_predictions"]) is not None
    # Only the ETA history differs.
    assert {k: v for k, v in ends.items() if k != "eta_predictions"} == \
        {k: v for k, v in full.items() if k != "eta_predictions"}


def test_ends_of_a_short_history_is_the_history(lg):
    aid = lg.start_attempt("sv08-max", started_at=T0)
    assert lg.attempt(aid, eta="ends")["eta_predictions"] == []
    put_etas(lg, aid, [(T0 + timedelta(minutes=1), T0 + timedelta(hours=2))])
    assert lg.attempt(aid, eta="ends")["eta_predictions"] == lg.attempt(aid)["eta_predictions"]
    assert "eta_predictions" not in lg.attempt(aid, eta="none")
    with pytest.raises(ValueError):
        lg.attempt(aid, eta="some")


def test_paging_with_before_walks_every_attempt_once(lg):
    ids = [lg.start_attempt("sv08-max", started_at=T0 + timedelta(hours=i)) for i in range(7)]
    for a in ids:
        lg.finish_attempt(a, "success", ended_at=T0 + timedelta(hours=8))
    lg.start_attempt("other", started_at=T0 + timedelta(hours=3))           # another printer is never listed
    seen, before = [], None
    for _ in range(5):
        page = lg.attempts("sv08-max", 3, eta="ends", before=before)
        if not page:
            break
        seen += [a["attempt_id"] for a in page]
        before = page[-1]["attempt_id"]
    assert seen == list(reversed(ids))
    assert lg.attempts("sv08-max", 3) == lg.attempts("sv08-max", 3, before=None)
    with pytest.raises(KeyError):
        lg.attempts("sv08-max", 3, before="nope")


# ---------------- over HTTP ----------------
@pytest.fixture
async def hub(isolated_dirs):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    ledger = Ledger()
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog(), ledger=ledger),
                  cameras=CameraHub(mgr.driver_for_camera), store=store, tokens=TokenStore(), started=time.time(),
                  ledger=ledger)
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    client.ledger = ledger
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()
    ledger.close()


async def test_a_list_of_long_prints_fits_one_relay_frame_unless_full_is_asked_for(hub):
    """The live shape: prints of ~100,000 predictions each. The default list crosses the relay; ?full=1 does not."""
    for i in range(3):
        long_print(hub.ledger, 100_000, start=T0 + timedelta(days=i))
    t = time.monotonic()
    r = await hub.get("/v1/ledger/attempts?printer_id=sv08-max&limit=200", headers=hub.h)
    light_s = time.monotonic() - t
    light = await r.read()
    assert r.status == 200 and len(light) < RELAY_FRAME, len(light)
    t = time.monotonic()
    r = await hub.get("/v1/ledger/attempts?printer_id=sv08-max&limit=200&full=1", headers=hub.h)
    full_s = time.monotonic() - t
    full = await r.read()
    assert r.status == 200 and len(full) > 10 * RELAY_FRAME, len(full)
    print(f"3 prints x 100,000 predictions: default {len(light):,} B in {light_s:.2f}s; full {len(full):,} B in {full_s:.2f}s")
    lj, fj = json.loads(light), json.loads(full)
    assert [a["attempt_id"] for a in lj] == [a["attempt_id"] for a in fj]       # still a bare list, same prints
    for a, b in zip(lj, fj):
        assert len(a["eta_predictions"]) == 4 and len(b["eta_predictions"]) == 100_003
        assert estimate_story(a["started_at"], a["eta_predictions"]) == estimate_story(b["started_at"], b["eta_predictions"])
    # One attempt, and the usable-parts reply the phone decodes over the relay, are thinned the same way.
    aid = lj[0]["attempt_id"]
    one = await hub.get(f"/v1/ledger/attempts/{aid}", headers=hub.h)
    assert one.status == 200 and len(await one.read()) < RELAY_FRAME
    assert len((await (await hub.get(f"/v1/ledger/attempts/{aid}?full=1", headers=hub.h)).json())["eta_predictions"]) == 100_003
    u = await hub.post(f"/v1/ledger/attempts/{aid}/usable", json={"usable": 1, "attempted": 1}, headers=hub.h)
    assert u.status == 200 and len(await u.read()) < RELAY_FRAME


async def test_before_pages_over_http_and_an_unknown_cursor_is_said_in_words(hub):
    ids = [hub.ledger.start_attempt("sv08-max", started_at=T0 + timedelta(hours=i)) for i in range(5)]
    r1 = await (await hub.get("/v1/ledger/attempts?printer_id=sv08-max&limit=2", headers=hub.h)).json()
    r2 = await (await hub.get(f"/v1/ledger/attempts?printer_id=sv08-max&limit=2&before={r1[-1]['attempt_id']}",
                              headers=hub.h)).json()
    r3 = await (await hub.get(f"/v1/ledger/attempts?printer_id=sv08-max&limit=2&before={r2[-1]['attempt_id']}",
                              headers=hub.h)).json()
    assert [a["attempt_id"] for a in r1 + r2 + r3] == list(reversed(ids))
    bad = await hub.get("/v1/ledger/attempts?printer_id=sv08-max&before=nope", headers=hub.h)
    body = await bad.json()
    assert bad.status == 400 and body["reason"] and body["fix"]
