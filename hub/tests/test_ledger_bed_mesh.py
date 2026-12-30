"""Bed mesh per print: content-addressed store, four-plus-one states, capture at start that cannot hurt a print."""
import asyncio
import sqlite3

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub.drivers.base import PrinterOffline, Unsupported
from printerpilot_hub.ledger import Ledger
from printerpilot_hub.recorder import Recorder

from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)

MESH = {"profile": "default", "mesh": [[0.01, 0.02], [0.0, -0.03]], "probed": [[0.0, 0.0], [0.0, 0.0]],
        "min": [10, 10], "max": [300, 300]}


def test_mesh_is_stored_once_and_shared_by_two_prints(lg):
    a = lg.start_attempt("sv08-max", bed_mesh=MESH)
    b = lg.start_attempt("sv08-max", bed_mesh=dict(MESH))
    other = lg.start_attempt("sv08-max", bed_mesh={**MESH, "mesh": [[0.5, 0.5], [0.5, 0.5]]})
    n = lg._conn().execute("SELECT COUNT(*) FROM bed_mesh_blobs").fetchone()[0]
    assert n == 2
    assert lg.attempt(a)["bed_mesh_sha256"] == lg.attempt(b)["bed_mesh_sha256"] != lg.attempt(other)["bed_mesh_sha256"]
    got = lg.bed_mesh_for(b)
    assert got["status"] == "captured" and got["mesh"] == MESH


def test_a_print_recorded_before_the_change_is_not_recorded_not_flat(tmp_path):
    db = tmp_path / "old.sqlite"
    c = sqlite3.connect(db)      # a ledger as the previous build left it: no mesh columns, no mesh table
    c.executescript("""CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, supersedes TEXT, created_at TEXT NOT NULL,
      started_at TEXT NOT NULL, project_revision TEXT, source TEXT, model_ref TEXT, gcode_sha256 TEXT,
      settings_sha256 TEXT, orca_version TEXT, profiles_version TEXT, schema_version TEXT, intent_map_version TEXT,
      cad_engine TEXT, printer_id TEXT NOT NULL, family TEXT, brand TEXT, model TEXT, variant TEXT,
      firmware_version TEXT, nozzle_diameter REAL, nozzle_type TEXT, chamber_temp_at_start REAL, ambient_if_known REAL);
      INSERT INTO attempts(attempt_id,created_at,started_at,printer_id) VALUES('OLD','t','2026-01-01T00:00:00Z','p');""")
    c.commit(); c.close()
    led = Ledger(db)
    try:
        assert led.attempt("OLD")["bed_mesh_status"] == "not_recorded"
        assert led.bed_mesh_for("OLD") == {"attempt_id": "OLD", "status": "not_recorded", "mesh": None}
        assert led.start_attempt("p", bed_mesh=MESH)         # and the migrated ledger still takes new prints
    finally:
        led.close()


def test_unsupported_and_unreachable_are_recorded_differently(lg):
    a = lg.start_attempt("p", bed_mesh_status="unsupported")
    b = lg.start_attempt("p", bed_mesh_status="unreachable")
    assert lg.bed_mesh_for(a)["status"] == "unsupported"
    assert lg.bed_mesh_for(b)["status"] == "unreachable"
    assert lg.bed_mesh_for(a)["mesh"] is None


def test_an_empty_grid_is_never_stored_as_a_mesh(lg):
    a = lg.start_attempt("p", bed_mesh={"profile": "x", "mesh": [], "probed": [], "min": [0, 0], "max": [0, 0]})
    assert lg.bed_mesh_for(a) == {"attempt_id": a, "status": "failed", "mesh": None}


def _rec(sim, lg, isolated_dirs, fn):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)

    async def snap(cid):
        return b""
    return Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg, bed_mesh=fn), store


@pytest.mark.parametrize("exc,status", [(Unsupported("bed mesh", "no"), "unsupported"),
                                        (PrinterOffline("down"), "unreachable"),
                                        (RuntimeError("boom"), "failed")])
async def test_capture_failure_never_stops_the_print_and_records_why(lg, isolated_dirs, exc, status):
    sim = Sim()

    async def fn(pid):
        raise exc
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
        await rec.tick()
        a = lg.attempts()
        assert len(a) == 1 and a[0]["bed_mesh_status"] == status
    finally:
        store.close()


async def test_a_hung_mesh_read_times_out_and_the_attempt_still_opens(lg, isolated_dirs, monkeypatch):
    import printerpilot_hub.recorder as R
    monkeypatch.setattr(R, "MESH_CAPTURE_TIMEOUT_S", 0.05)
    sim = Sim()

    async def fn(pid):
        await asyncio.sleep(30)
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
        await rec.tick()
        assert lg.attempts()[0]["bed_mesh_status"] == "unreachable"
    finally:
        store.close()


async def test_mesh_is_read_at_start_only_not_on_later_polls(lg, isolated_dirs):
    sim, calls = Sim(), []

    async def fn(pid):
        calls.append(pid)
        return MESH
    rec, store = _rec(sim, lg, isolated_dirs, fn)
    try:
        sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1})
        for _ in range(4):
            await rec.tick()
        assert calls == ["sv08-max"]
        assert lg.attempts()[0]["bed_mesh_status"] == "captured"
    finally:
        store.close()


def test_supersede_keeps_the_mesh_and_triggers_still_block_update(lg):
    a = lg.start_attempt("p", bed_mesh=MESH)
    lg.finish_attempt(a, "success", ended_at=T0)
    new = lg.set_usable_objects(a, 1, 1)
    assert lg.bed_mesh_for(new)["mesh"] == MESH
    db = lg._conn()
    for sql in ("UPDATE bed_mesh_blobs SET blob='x'", "DELETE FROM bed_mesh_blobs",
                "UPDATE attempts SET bed_mesh_status='failed'"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
    # customer deletion still cleans the now-orphaned blob
    lg.delete_all()
    assert db.execute("SELECT COUNT(*) FROM bed_mesh_blobs").fetchone()[0] == 0


async def test_route_serves_each_state(lg, isolated_dirs):
    a = lg.start_attempt("p", bed_mesh=MESH)
    b = lg.start_attempt("p")
    from printerpilot_hub.server import CTX
    from aiohttp import web
    from printerpilot_hub import server
    app = web.Application()
    app[CTX] = type("C", (), {"ledger": lg})()
    app.router.add_get("/v1/ledger/attempts/{id}/bed-mesh", server.ledger_bed_mesh)
    async with TestClient(TestServer(app)) as c:
        r = await c.get(f"/v1/ledger/attempts/{a}/bed-mesh")
        assert r.status == 200 and (await r.json())["mesh"] == MESH
        j = await (await c.get(f"/v1/ledger/attempts/{b}/bed-mesh")).json()
        assert j["status"] == "not_recorded" and j["mesh"] is None
        assert (await c.get("/v1/ledger/attempts/NOPE/bed-mesh")).status == 404


@pytest.mark.parametrize("bad", [{"mesh": "abc"}, {"mesh": 5}, {"mesh": [1, 2]}, {"mesh": [[]]}, {"nomesh": 1}, [1], "x"])
def test_a_malformed_mesh_records_failed_and_the_attempt_still_opens(lg, bad):
    a = lg.start_attempt("p", bed_mesh=bad)
    assert a is not None
    assert lg.bed_mesh_for(a) == {"attempt_id": a, "status": "failed", "mesh": None}


def test_deleting_one_of_two_prints_sharing_a_mesh_keeps_the_blob_for_the_survivor(lg):
    a = lg.start_attempt("p", bed_mesh=MESH)
    b = lg.start_attempt("p", bed_mesh=MESH)
    lg.start_attempt("p")                       # a NULL-mesh row must not make the cleanup drop live blobs
    assert lg.delete_attempt(a) == 1
    got = lg.bed_mesh_for(b)
    assert got["status"] == "captured" and got["mesh"] == MESH


def test_an_orphaned_mesh_is_cleaned_even_when_a_mesh_less_print_exists(lg):
    # `x NOT IN (subquery containing NULL)` is never true, so without the IS NOT NULL filter the cleanup silently
    # deletes nothing and leaks every orphaned blob. This pins the other direction of the same filter.
    a = lg.start_attempt("p", bed_mesh=MESH)
    lg.start_attempt("p")
    lg.delete_attempt(a)
    assert lg._conn().execute("SELECT COUNT(*) FROM bed_mesh_blobs").fetchone()[0] == 0
