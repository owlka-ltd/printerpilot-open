"""The Print Ledger: store, invariants, executor + recorder wiring, HTTP routes. Fakes only: no printer is touched."""
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import paths
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.ledger import Ledger, LedgerError, new_ulid
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import Recorder
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import FakeDriver, ManagedFake

T0 = datetime(2026, 10, 2, 12, 0, 0, tzinfo=timezone.utc)
SETTINGS = {"layer_height": "0.2", "outer_wall_speed": "120", **{f"k{i}": str(i) for i in range(620)}}


@pytest.fixture
def lg():
    ledger = Ledger()
    yield ledger
    ledger.close()


def finished(lg, outcome="success", usable=None, attempted=None, printer="sv08-max", **kw):
    a = lg.start_attempt(printer, **kw)
    assert a
    assert lg.finish_attempt(a, outcome, ended_at=T0 + timedelta(hours=1))
    if usable is not None:
        lg.set_usable_objects(a, usable, attempted)
    return a


# ---------------- the store ----------------
def test_ulid_is_26_chars_unique_and_sorts_by_time():
    a, b = new_ulid(1_000_000), new_ulid(2_000_000)
    assert len(a) == 26 and a < b and new_ulid(5) != new_ulid(5)


def test_full_lifecycle(lg):
    aid = lg.start_attempt(
        "sv08-max", started_at=T0, project_revision="rev1", source="project", gcode_sha256="g" * 64,
        settings=SETTINGS, blessed_tuple={"orca_version": "2.3.1", "schema_version": "4"},
        cad_engine="occt-7.8", family="moonraker", brand="Sovol", model="SV08 Max", variant="v2",
        firmware_version="1.2", nozzle_diameter=0.4, nozzle_type="brass", chamber_temp_at_start=31.5,
        materials=[{"slot": 0, "type": "PLA", "brand": "X", "colour": "#888", "spool_id": "spool-7"}])
    assert aid == lg.live_attempt("sv08-max")
    a = lg.attempt(aid)
    assert a["started_at"] == "2026-10-02T12:00:00Z" and a["project_revision"] == "rev1"
    assert a["blessed_tuple"] == {"orca_version": "2.3.1", "profiles_version": None, "schema_version": "4",
                                  "intent_map_version": None}
    assert a["materials"][0]["spool_id"] == "spool-7" and a["nozzle_diameter"] == 0.4
    assert a["outcome"] is None and a["usable_objects"] is None and a["ended_at"] is None
    assert lg.record_command(aid, "speed", {"pct": 90}, "card1", "printing", "sent (200)")
    assert lg.record_eta(aid, T0 + timedelta(hours=2), "hub")
    assert lg.note_intervention(aid, "approval") and lg.note_intervention(aid, "physical")
    assert lg.finish_attempt(aid, "partial", ended_at=T0 + timedelta(hours=1), failure_class="warp",
                             failure_detail="corner lifted", failed_at_layer=40, recording_id="job1")
    assert lg.live_attempt("sv08-max") is None
    assert lg.set_usable_objects(aid, 71, 75) == aid
    a = lg.attempt(aid)
    assert (a["outcome"], a["usable_objects"], a["attempted_objects"], a["interventions"]) == ("partial", 71, 75, 2)
    assert a["failure_class"] == "warp" and a["failed_at_layer"] == 40 and a["recording_id"] == "job1"
    assert a["commands"] == [{"at": a["commands"][0]["at"], "action": "speed", "args": {"pct": 90},
                              "approval_card_id": "card1", "state_before": "printing", "result": "sent (200)"}]
    assert a["eta_predictions"][0]["method"] == "hub"
    assert [x["attempt_id"] for x in lg.attempts("sv08-max")] == [aid]
    assert lg.attempts("nope") == []


def test_finish_twice_does_not_overwrite_and_vocabulary_is_checked(lg):
    a = lg.start_attempt("p")
    assert lg.finish_attempt(a, "success")
    assert lg.finish_attempt(a, "failed") is False
    assert lg.attempt(a)["outcome"] == "success"
    with pytest.raises(ValueError):
        lg.finish_attempt(lg.start_attempt("p"), "great")
    with pytest.raises(ValueError):
        lg.finish_attempt(lg.start_attempt("p"), "failed", failure_class="gremlins")
    with pytest.raises(ValueError):
        lg.set_usable_objects(a, 9, 3)
    with pytest.raises(ValueError):
        lg.set_usable_objects(a, 1, 0)


def test_identical_settings_blob_is_stored_once(lg):
    a = lg.start_attempt("p", settings=SETTINGS)
    b = lg.start_attempt("p", settings=dict(reversed(list(SETTINGS.items()))))   # same content, other order
    c = lg.start_attempt("p", settings={**SETTINGS, "layer_height": "0.12"})
    sa, sb, sc = (lg.attempt(x)["settings_sha256"] for x in (a, b, c))
    assert sa == sb != sc
    n = sqlite3.connect(lg.db_path).execute("SELECT COUNT(*) FROM settings_blobs").fetchone()[0]
    assert n == 2
    assert lg.settings_blob(sa) == SETTINGS


def test_unknown_stays_null_not_zero(lg):
    a = lg.start_attempt("p")
    lg.finish_attempt(a, "unknown")
    r = lg.attempt(a)
    assert r["usable_objects"] is None and r["attempted_objects"] is None and r["nozzle_diameter"] is None


# ---------------- append-only ----------------
def test_supersede_adds_a_row_and_leaves_the_original_intact(lg):
    a = finished(lg, "success", 60, 75, source="project", materials=[{"type": "PLA"}])
    lg.record_command(a, "pause", {}, None, "printing", "sent (200)")
    before = lg.attempt(a)
    raw = sqlite3.connect(lg.db_path)
    rows_before = raw.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
    b = lg.supersede(a, usable_objects=71, failure_class="warp")
    assert b != a and raw.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == rows_before + 1
    old, new = lg.attempt(a), lg.attempt(b)
    assert {k: v for k, v in old.items() if k != "superseded_by"} == {k: v for k, v in before.items() if k != "superseded_by"}
    assert old["usable_objects"] == 60 and old["superseded_by"] == b
    assert new["supersedes"] == a and new["usable_objects"] == 71 and new["failure_class"] == "warp"
    assert new["attempted_objects"] == 75 and new["commands"][0]["action"] == "pause"   # the audit trail travels
    assert new["materials"][0]["type"] == "PLA" and new["source"] == "project"
    assert [x["attempt_id"] for x in lg.attempts()] == [b]                     # current view shows only the correction
    assert {x["attempt_id"] for x in lg.attempts(include_superseded=True)} == {a, b}
    with pytest.raises(ValueError):
        lg.supersede(a, usable_objects=1)                                       # already corrected: correct the head
    with pytest.raises(KeyError):
        lg.supersede("nope", usable_objects=1)


def test_a_changed_usable_answer_is_a_correction_not_an_edit(lg):
    a = finished(lg, "success", 10, 20)
    b = lg.set_usable_objects(a, 12, 20)
    assert b != a and lg.attempt(a)["usable_objects"] == 10 and lg.attempt(b)["usable_objects"] == 12


def test_no_api_path_mutates_an_attempt_and_the_database_refuses_it_too(lg):
    a = finished(lg, "success", 5, 5, settings={"a": "1"})
    snap = sqlite3.connect(lg.db_path).execute("SELECT * FROM attempts").fetchall()
    lg.record_command(a, "pause", {}, None, "printing", "sent (200)")
    lg.note_intervention(a, "x")
    lg.finish_attempt(a, "failed")
    lg.set_usable_objects(a, 1, 5)
    assert sqlite3.connect(lg.db_path).execute("SELECT * FROM attempts WHERE attempt_id=?", (a,)).fetchall()[0] in snap
    raw = sqlite3.connect(lg.db_path, isolation_level=None)
    for sql in ("UPDATE attempts SET printer_id='x'", "DELETE FROM attempts", "UPDATE attempt_facts SET value='1'",
                "DELETE FROM attempt_facts", "DELETE FROM commands", "UPDATE settings_blobs SET blob='x'",
                "DELETE FROM interventions"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            raw.execute(sql)


def test_only_customer_deletion_deletes_and_it_takes_the_whole_chain(lg):
    a = finished(lg, "success", 5, 5, settings=SETTINGS)
    b = lg.supersede(a, usable_objects=4)
    keep = finished(lg, "success", 1, 1)
    assert lg.delete_attempt(b) == 2
    assert lg.attempt(a) is None and lg.attempt(b) is None and lg.attempt(keep)
    raw = sqlite3.connect(lg.db_path, isolation_level=None)
    assert raw.execute("SELECT COUNT(*) FROM settings_blobs").fetchone()[0] == 0
    assert raw.execute("SELECT COUNT(*) FROM attempt_facts WHERE attempt_id IN (?,?)", (a, b)).fetchone()[0] == 0
    with pytest.raises(sqlite3.DatabaseError):          # and the guard is back on afterwards
        raw.execute("DELETE FROM attempts")
    assert lg.delete_all() == 1 and lg.attempts() == []


# ---------------- a failed write is loud, and never stops a print ----------------
def test_start_attempt_returns_none_and_does_not_raise_when_unwritable(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    lg = Ledger(blocker / "ledger.sqlite")              # its parent is a file: the db can never be opened
    assert lg.start_attempt("sv08-max", settings=SETTINGS) is None
    assert lg.record_command(None, "pause", {}, None, "printing", "x") is False
    h = lg.health()
    assert h["writable"] is False and h["attempts"] is None and h["failed_writes"] >= 1 and h["last_error"]
    assert lg.live_attempt("sv08-max") is None


def test_start_attempt_survives_a_database_that_stops_being_writable(lg):
    assert lg.start_attempt("p")
    lg._db.close()                                      # the connection dies under us
    assert lg.start_attempt("p") is None
    assert lg.health()["failed_writes"] >= 1 and lg.health()["writable"] is False


def test_start_attempt_survives_a_malformed_call(lg):
    assert lg.start_attempt("p", source="made-up") is None
    assert lg.start_attempt("p", bogus=1) is None
    assert lg.health()["failed_writes"] == 2


def test_health_reports_writable_and_count(lg):
    assert lg.health()["writable"] is True and lg.health()["attempts"] == 0
    lg.start_attempt("p")
    assert lg.health()["attempts"] == 1


def test_orphans_from_a_crashed_hub_become_unknown(tmp_path):
    first = Ledger()
    a = first.start_attempt("p")
    first.close()
    second = Ledger()                                   # a restarted hub knows nothing is live
    assert second.close_orphans() == 1
    r = second.attempt(a)
    assert r["outcome"] == "unknown" and r["ended_at"] is None
    assert second.close_orphans() == 0
    second.close()


# ---------------- metrics ----------------
def test_metrics_exclude_unknowns_and_say_so(lg):
    finished(lg, "success", 70, 75)
    finished(lg, "partial", 5, 10)
    finished(lg, "unknown")                              # never observed, never answered
    finished(lg, "unknown")
    finished(lg, "success")                              # finished fine, nobody tapped the card
    lg.start_attempt("sv08-max")                         # still printing
    m = lg.metrics()
    assert m["counted"] == 2 and m["excluded_unknown"] == 2 and m["excluded_unanswered"] == 1
    assert m["attempts_finished"] == 5 and m["in_progress"] == 1
    assert m["usable_objects"] == 75 and m["attempted_objects"] == 85
    assert m["usable_per_attempted_object"] == round(75 / 85, 4) and m["usable_per_attempt"] == 37.5


def test_metrics_do_not_count_unanswered_as_success_or_zero(lg):
    finished(lg, "success")
    m = lg.metrics()
    assert m["counted"] == 0 and m["usable_per_attempted_object"] is None and m["usable_per_attempt"] is None


def test_metrics_use_the_correction_not_the_superseded_row(lg):
    a = finished(lg, "success", 10, 10)
    lg.supersede(a, usable_objects=2)
    m = lg.metrics()
    assert m["counted"] == 1 and m["usable_objects"] == 2


def test_interventions_per_successful_object_and_eta_error(lg):
    a = lg.start_attempt("p", started_at=T0)
    lg.note_intervention(a, "approval")
    lg.note_intervention(a, "approval")
    lg.record_eta(a, T0 + timedelta(minutes=50), "hub")     # 10 min early
    lg.record_eta(a, T0 + timedelta(minutes=70), "hub")     # 10 min late
    lg.finish_attempt(a, "success", ended_at=T0 + timedelta(minutes=60))
    lg.set_usable_objects(a, 4, 4)
    m = lg.metrics()
    assert m["interventions_per_successful_object"] == 0.5
    assert m["eta_error"] == {"counted": 1, "mean_abs_error_s": 600.0}


def test_metrics_per_printer(lg):
    finished(lg, "success", 1, 1, printer="a")
    finished(lg, "success", 3, 4, printer="b")
    assert lg.metrics("b")["usable_objects"] == 3 and lg.metrics()["usable_objects"] == 4


def test_memory_for_returns_finished_rows_for_the_model_and_printer(lg):
    finished(lg, "success", 9, 10, model_ref="makerworld:1", model="SV08 Max", settings=SETTINGS, gcode_sha256="a" * 64,
             materials=[{"type": "PLA", "spool_id": "s1"}])
    finished(lg, "unknown", model_ref="makerworld:1", model="SV08 Max")
    finished(lg, "success", 1, 1, model_ref="makerworld:1", model="U1")
    finished(lg, "success", 1, 1, model_ref="makerworld:2", model="SV08 Max")
    lg.start_attempt("sv08-max", model_ref="makerworld:1", model="SV08 Max")      # unfinished: not memory
    rows = lg.memory_for(model_ref="makerworld:1", printer_model="SV08 Max")
    assert len(rows) == 2 and {r["outcome"] for r in rows} == {"success", "unknown"}
    ok = [r for r in rows if r["outcome"] == "success"][0]
    assert ok["materials"][0]["spool_id"] == "s1" and ok["settings_sha256"] and (ok["usable_objects"], ok["attempted_objects"]) == (9, 10)
    assert len(lg.memory_for(model_ref="makerworld:1")) == 3
    assert len(lg.memory_for(gcode_sha256="a" * 64)) == 1
    with pytest.raises(ValueError):
        lg.memory_for()


# ---------------- executor wiring ----------------
async def run(ex, pid="sv08-max", action="pause", args=None, expect="printing", token=None):
    body = {"action": action, "args": args or {}, "expect_state": expect}
    if token:
        body["confirm_token"] = token
    return await ex.execute(pid, body)


async def test_executor_records_commands_only_while_an_attempt_is_live(lg):
    drv = FakeDriver("sv08-max", "printing")
    ex = Executor(lambda pid: drv, AuditLog(), ledger=lg)
    await run(ex, action="pause")                        # no attempt yet: nothing recorded, nothing breaks
    aid = lg.start_attempt("sv08-max")
    r = await run(ex, action="speed", args={"pct": 90})
    assert r.status == 200
    r = await run(ex, action="temp", args={"heater": "extruder", "target": 320})
    assert r.status == 428                               # a card is raised: recorded, not sent
    assert drv.sent and all(s[0] != "temp" for s in drv.sent)
    cmds = lg.attempt(aid)["commands"]
    assert [(c["action"], c["result"]) for c in cmds] == [("speed", "sent (200)"), ("temp", "confirm_required (428)")]
    assert cmds[0]["state_before"] == "printing" and cmds[0]["args"] == {"pct": 90}
    assert cmds[1]["approval_card_id"] and len(cmds[1]["approval_card_id"]) == 16
    assert lg.attempt(aid)["interventions"] == 0


async def test_an_approved_card_is_one_intervention_and_links_to_its_card(lg):
    drv = FakeDriver("sv08-max", "printing")
    ex = Executor(lambda pid: drv, AuditLog(), ledger=lg)
    aid = lg.start_attempt("sv08-max")
    args = {"heater": "extruder", "target": 320}
    tok = (await run(ex, action="temp", args=args)).body["confirm_token"]
    r = await run(ex, action="temp", args=args, token=tok)
    assert r.status == 200
    a = lg.attempt(aid)
    assert a["interventions"] == 1
    assert a["commands"][0]["approval_card_id"] == a["commands"][1]["approval_card_id"]
    assert tok not in str(a)                              # the token itself is never stored


async def test_a_ledger_failure_cannot_change_a_command_result(tmp_path):
    blocker = tmp_path / "f"
    blocker.write_text("x")
    broken = Ledger(blocker / "l.sqlite")
    broken._live["sv08-max"] = "ghost"
    drv = FakeDriver("sv08-max", "printing")
    ex = Executor(lambda pid: drv, AuditLog(), ledger=broken)
    assert (await run(ex, action="pause")).status == 200 and drv.sent


# ---------------- recorder wiring (the state-transition point) ----------------
class Sim:
    def __init__(self):
        self.t = T0.timestamp()
        self.p = {"id": "sv08-max", "state": "idle", "online": True, "alerts": [], "cameras": [],
                  "family": "moonraker", "brand": "Sovol", "model": "SV08 Max", "job": None,
                  "materials": [{"slot": 0, "tool": 0, "colour_hex": "#ff0000", "type": "PETG", "name": "x",
                                 "remaining_pct": 50, "active": True}],
                  "temps": {"nozzles": [], "bed": {"current": 0, "target": 0}, "chamber": {"current": 33.0}}}

    async def sources(self):
        return [self.p]


@pytest.fixture
def sim_rec(isolated_dirs, lg):
    from test_recorder import make_store
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    sim = Sim()

    async def snap(cid):
        return b""
    rec = Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=lg)
    yield sim, rec
    store.close()


async def test_recorder_opens_an_attempt_on_print_start_and_finishes_it_on_complete(sim_rec, lg):
    sim, rec = sim_rec
    await rec.tick()
    assert lg.attempts() == []                                    # idle: nothing
    sim.p.update(state="printing", job={"file": "a.gcode", "layer": 1, "eta_at": "2026-10-02T14:00:00Z"})
    await rec.tick()
    await rec.tick()                                              # a second tick must not open a second attempt
    [a] = lg.attempts()
    assert a["outcome"] is None and a["printer_id"] == "sv08-max" and a["model"] == "SV08 Max"
    assert a["materials"][0]["type"] == "PETG" and a["chamber_temp_at_start"] == 33.0
    assert [e["predicted_finish"] for e in a["eta_predictions"]] == ["2026-10-02T14:00:00Z"]
    sim.t += 3600
    sim.p.update(state="complete")
    await rec.tick()
    [a] = lg.attempts()
    assert a["outcome"] == "success" and a["ended_at"] == "2026-10-02T13:00:00Z" and a["usable_objects"] is None
    assert lg.live_attempt("sv08-max") is None
    sim.p.update(state="idle")
    await rec.tick()
    assert len(lg.attempts()) == 1


@pytest.mark.parametrize("end_state,outcome", [("error", "failed"), ("idle", "unknown"), ("offline", "unknown"),
                                               ("cancelled", "unknown")])
async def test_recorder_maps_end_states_honestly(sim_rec, lg, end_state, outcome):
    sim, rec = sim_rec
    sim.p.update(state="printing", job={"file": "a"})
    await rec.tick()
    sim.p.update(state=end_state)
    await rec.tick()
    assert lg.attempts()[0]["outcome"] == outcome


async def test_cancel_is_by_user_only_when_our_stop_command_was_sent(sim_rec, lg):
    sim, rec = sim_rec
    sim.p.update(state="printing", job={"file": "a"})
    await rec.tick()
    drv = FakeDriver("sv08-max", "printing")
    ex = Executor(lambda pid: drv, AuditLog(), ledger=lg)
    await run(ex, action="stop")
    sim.p.update(state="cancelled")
    await rec.tick()
    assert lg.attempts()[0]["outcome"] == "cancelled_by_user"


async def test_a_new_file_starts_a_new_attempt(sim_rec, lg):
    sim, rec = sim_rec
    sim.p.update(state="printing", job={"file": "a"})
    await rec.tick()
    sim.p.update(job={"file": "b"})
    await rec.tick()
    assert sorted(a["outcome"] or "-" for a in lg.attempts()) == ["-", "unknown"]


async def test_a_dead_ledger_does_not_break_the_recorder(isolated_dirs, tmp_path):
    from test_recorder import make_store
    blocker = tmp_path / "f"
    blocker.write_text("x")
    store, _ = make_store(isolated_dirs, 1, 10 ** 12)
    sim = Sim()
    sim.p.update(state="printing", job={"file": "a"})

    async def snap(cid):
        return b""
    rec = Recorder(store, sim.sources, snap, clock=lambda: sim.t, ledger=Ledger(blocker / "l.sqlite"))
    await rec.tick()                                              # must not raise
    store.close()


# ---------------- HTTP routes ----------------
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


async def test_ledger_routes_need_the_bearer_token(hub):
    a = finished(hub.ledger)
    for method, path in (("get", "/v1/ledger/attempts"), ("get", f"/v1/ledger/attempts/{a}"),
                         ("post", f"/v1/ledger/attempts/{a}/usable"), ("get", "/v1/ledger/metrics")):
        r = await getattr(hub, method)(path)
        assert r.status == 401, path
        r = await getattr(hub, method)(path, headers={"Authorization": "Bearer wrong"})
        assert r.status == 401, path
    assert hub.ledger.attempt(a)["usable_objects"] is None


async def test_list_and_get_attempts(hub):
    a = finished(hub.ledger, printer="a")
    b = finished(hub.ledger, printer="b")
    r = await hub.get("/v1/ledger/attempts", headers=hub.h)
    assert r.status == 200 and {x["attempt_id"] for x in await r.json()} == {a, b}
    r = await hub.get("/v1/ledger/attempts?printer_id=a&limit=5", headers=hub.h)
    assert [x["attempt_id"] for x in await r.json()] == [a]
    assert (await hub.get("/v1/ledger/attempts?limit=x", headers=hub.h)).status == 400
    r = await hub.get(f"/v1/ledger/attempts/{a}", headers=hub.h)
    assert r.status == 200 and (await r.json())["attempt_id"] == a
    assert (await hub.get("/v1/ledger/attempts/nope", headers=hub.h)).status == 404


async def test_usable_route_records_the_answer_and_validates(hub):
    a = finished(hub.ledger)
    r = await hub.post(f"/v1/ledger/attempts/{a}/usable", json={"usable": 71, "attempted": 75}, headers=hub.h)
    assert r.status == 200
    body = await r.json()
    assert (body["usable_objects"], body["attempted_objects"]) == (71, 75) and body["attempt_id"] == a
    for bad in ({"usable": 9, "attempted": 3}, {"usable": "some", "attempted": 3}, {"usable": 1}, {}, []):
        assert (await hub.post(f"/v1/ledger/attempts/{a}/usable", json=bad, headers=hub.h)).status in (400, 422), bad
    assert (await hub.post("/v1/ledger/attempts/nope/usable", json={"usable": 1, "attempted": 1},
                           headers=hub.h)).status == 404
    r = await hub.post(f"/v1/ledger/attempts/{a}/usable", data="{", headers=hub.h)
    assert r.status == 400
    # a changed answer is a correction: the id changes, the old answer is still there
    r = await hub.post(f"/v1/ledger/attempts/{a}/usable", json={"usable": 70, "attempted": 75}, headers=hub.h)
    new = (await r.json())["attempt_id"]
    assert new != a and hub.ledger.attempt(a)["usable_objects"] == 71


async def test_metrics_route_shows_its_exclusions(hub):
    finished(hub.ledger, "success", 3, 4)
    finished(hub.ledger, "unknown")
    r = await hub.get("/v1/ledger/metrics", headers=hub.h)
    m = await r.json()
    assert r.status == 200 and m["counted"] == 1 and m["excluded_unknown"] == 1


async def test_health_carries_the_ledger(hub):
    finished(hub.ledger)
    h = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert h["ledger"]["writable"] is True and h["ledger"]["attempts"] == 1


async def test_routes_answer_503_not_500_when_the_ledger_is_down(hub, tmp_path):
    blocker = tmp_path / "f"
    blocker.write_text("x")
    hub.ledger.close()
    hub.ledger.db_path = blocker / "l.sqlite"
    assert (await hub.get("/v1/ledger/attempts", headers=hub.h)).status == 503
    assert (await hub.get("/v1/ledger/metrics", headers=hub.h)).status == 503
    h = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert h["ledger"]["writable"] is False and h["ledger"]["attempts"] is None


def test_the_interventions_come_back_as_a_log_not_only_a_count(lg):
    """A screen telling the story of one print needs WHEN and WHAT, not just "2". The count is unchanged."""
    aid = lg.start_attempt("sv08-max", started_at=T0)
    assert lg.attempt(aid)["intervention_log"] == []        # none is an empty list, not a missing key
    lg.note_intervention(aid, "approval")
    lg.note_intervention(aid, None)                          # a kind nobody gave stays None: nothing is invented
    a = lg.attempt(aid)
    assert a["interventions"] == 2
    assert [i["kind"] for i in a["intervention_log"]] == ["approval", None]
    assert all(i["at"] for i in a["intervention_log"])
    # and the list route carries it too, since the app reads one list rather than one call per print
    assert lg.attempts("sv08-max")[0]["intervention_log"] == a["intervention_log"]
