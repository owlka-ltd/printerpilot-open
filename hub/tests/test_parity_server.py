"""HTTP tests for the parity endpoints (docs/HUB-API-EXTENSIONS.md), analytics adapter and persisted state."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import alert_state, analytics, catalogue, paths
from printerpilot_hub.analytics import DaemonSource
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.drivers.base import DriverError, Unsupported
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app
from printerpilot_hub.state import HubState, PrefsError, validate_prefs

from fakes import FakeDriver, ManagedFake
from platform_marks import assert_private

JOB = "27x_Owl_Buckle_v3_tower_8h35m.gcode"
DAEMON = {
    "snapmaker_u1": {
        "online": True, "state": "Printing", "filename": JOB[:30], "eta_str": "Tue 16 Apr 14:14",
        "eta_method": "pace", "eta_confidence": "medium",
        "eta_history": [
            {"elapsed_h": 0.40, "finish_str": "Wed 17 Apr 07:35", "finish_ts": 1713335718, "progress": 1.0, "remaining_h": 28.75},
            {"elapsed_h": 5.25, "finish_str": "Tue 16 Apr 14:12", "finish_ts": 1713273157, "progress": 45.0, "remaining_h": 6.40}],
        "speed_graph": [{"layer": 1, "alpha": 0.3, "optimal_pct": 80, "status": "past"},
                        {"layer": 23, "alpha": 0.55, "optimal_pct": 100, "status": "current"},
                        {"layer": 40, "alpha": None, "optimal_pct": 120, "status": "bogus"}],
    },
    "sv08": {"error": "unreachable"},
}


class ReadFake(FakeDriver):
    """FakeDriver plus canned read-only answers."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.history_unsupported = False

    async def status(self):
        p = await super().status()
        p["alerts"] = list(getattr(self, "live_alerts", []))
        return p

    async def list_files(self):
        return [{"path": "a.gcode", "name": "a.gcode", "size": 10, "modified": "2025-08-08T00:00:00Z"}]

    async def file_metadata(self, path):
        if path == "boom":
            raise DriverError("printer said no", "try later")
        return {"estimated_time_s": 60, "filament_total_mm": 1.0, "filament_weight_g": 2.0, "layer_height": 0.2,
                "object_height": 5.0, "slicer": "Orca", "thumbnail_url": f"/v1/printers/{self.identity['id']}/files/thumbnail?path={path}"}

    async def file_thumbnail(self, path):
        return b"\x89PNGdata" if path == "a.gcode" else None

    async def job_history(self, limit=20):
        if self.history_unsupported:
            raise Unsupported("history")
        return [{"job_id": "1", "file": "a.gcode", "status": "completed", "started_at": "2025-08-08T00:00:00Z",
                 "ended_at": "2025-08-08T01:00:00Z", "duration_s": 3600}]

    async def speed_graph(self):
        return [{"layer": 5, "alpha": 0.9, "optimal_pct": 110, "status": "current"}]

    async def print_objects(self):
        return {"bed": {"width": 271.0, "height": 335.0}, "current_object": "A", "excluded": [], "objects": []}


class NoReads(FakeDriver):
    pass


async def _fetch_daemon():
    return DAEMON


@pytest.fixture
async def hub(isolated_dirs):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    drv = ReadFake("u1", "printing")
    drv.identity.update({"brand": "Snapmaker", "model": "U1"})
    mgr.entries["u1"] = {"id": "u1", "name": "U1", "colour": "#fff", "family": "moonraker", "host": "u1.local",
                         "brand": "Snapmaker", "model": "U1", "shape": "toolchanger"}
    mgr.drivers["u1"] = drv
    mgr.connected.add("u1")
    bare = NoReads("a1", "idle")
    mgr.entries["a1"] = {"id": "a1", "name": "A1", "colour": "#fff", "family": "bambu", "host": "a1.local",
                         "brand": "Bambu Lab", "model": "A1", "shape": "bedslinger"}
    mgr.drivers["a1"] = bare
    mgr.connected.add("a1")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), analytics=DaemonSource(fetch=_fetch_daemon))
    mgr.analytics = ctx.analytics
    token = ctx.tokens.create("test")
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {token}"}
    client.ctx, client.drv, client.bare = ctx, drv, bare
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()


# ---------------- auth ----------------
async def test_every_new_route_needs_the_token(hub):
    for method, path in [("get", "/v1/printers/u1/analytics"), ("get", "/v1/printers/u1/objects"),
                         ("get", "/v1/printers/u1/files"), ("get", "/v1/printers/u1/files/metadata?path=a"),
                         ("get", "/v1/printers/u1/files/thumbnail?path=a"), ("get", "/v1/printers/u1/jobs"),
                         ("delete", "/v1/printers/u1/alerts"), ("put", "/v1/notification-prefs"),
                         ("post", "/register-device")]:
        assert (await getattr(hub, method)(path)).status == 401, path


# ---------------- analytics ----------------
async def test_analytics_endpoint_shape(hub):
    r = await hub.get("/v1/printers/u1/analytics", headers=hub.h)
    j = await r.json()
    assert r.status == 200 and set(j) == {"speed_graph", "eta_history"}
    assert j["eta_history"][-1] == {"elapsed_h": 5.25, "finish_str": "Tue 16 Apr 14:12", "finish_ts": 1713273157,
                                    "progress": 45.0, "remaining_h": 6.40}
    assert [g["status"] for g in j["speed_graph"]] == ["past", "current", "future"]     # unknown status -> future
    assert set(j["speed_graph"][0]) == {"layer", "alpha", "optimal_pct", "status"}


async def test_analytics_is_empty_for_a_printer_the_daemon_does_not_know(hub):
    j = await (await hub.get("/v1/printers/a1/analytics", headers=hub.h)).json()
    assert j == {"speed_graph": [], "eta_history": []}
    assert (await hub.get("/v1/printers/nope/analytics", headers=hub.h)).status == 404


async def test_daemon_eta_is_overlaid_on_the_printer_job(hub, monkeypatch):
    from types import SimpleNamespace
    # pin "now" to 6.40 h before the daemon's newest finish_ts so remaining_s is checkable
    monkeypatch.setattr(analytics, "time", SimpleNamespace(time=lambda: 1713273157 - 6.40 * 3600,
                                                          monotonic=time.monotonic))
    hub.drv.state = "printing"
    # give the fake printer a job the daemon is talking about
    orig = hub.drv.status

    async def with_job():
        p = await orig()
        p["job"] = {"file": JOB, "started_at": None, "progress": 0.45, "layer": 23, "total_layers": 47,
                    "eta_at": None, "eta_confidence": 0.3, "thumbnail_url": None, "plastic_g": None,
                    "tools_used": [0], "eta_method": "pace"}
        return p
    hub.drv.status = with_job
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    j = p["job"]
    assert j["eta_method"] == "daemon" and j["eta_confidence"] == "medium"
    assert j["remaining_s"] == round(6.40 * 3600) and j["elapsed_s"] == round(5.25 * 3600)
    assert j["eta_at"] == "2024-04-16T13:12:37Z"      # finish_ts 1713273157 UTC; the daemon shows it as 14:12 BST
    assert j["eta_str"]
    assert p["alpha"] == 0.55                                   # from the current speed-graph entry


async def test_daemon_for_a_different_file_is_ignored(hub):
    orig = hub.drv.status

    async def other_job():
        p = await orig()
        p["job"] = {"file": "totally_other_print.gcode", "started_at": None, "progress": 0.1, "layer": 1,
                    "total_layers": 5, "eta_at": None, "eta_confidence": 0.3, "thumbnail_url": None,
                    "plastic_g": None, "tools_used": [0], "eta_method": "pace"}
        return p
    hub.drv.status = other_job
    j = (await (await hub.get("/v1/printers/u1", headers=hub.h)).json())["job"]
    assert j["eta_method"] == "pace" and j["eta_confidence"] == 0.3


def test_daemon_string_helpers():
    assert analytics.parse_duration("15h 59m") == 57540 and analytics.parse_duration("41m") == 2460
    assert analytics.parse_duration("2d 3h") == 183600 and analytics.parse_duration("soon") is None
    assert analytics.short_eta("Tue 16 Apr 14:14") == "Tue 14:14" and analytics.short_eta("whenever") == "whenever"
    assert analytics.short_eta("") is None and analytics.short_eta(None) is None


def _job_printer(file, **extra):
    return {"state": "printing", "job": {"file": file, "eta_at": "2025-08-08T04:00:00Z", "eta_confidence": 0.7,
                                         "eta_method": "gcode", "elapsed_s": None, "remaining_s": 100,
                                         "eta_str": "Fri 04:00"}, **extra}


def test_a_daemon_that_only_relays_the_printers_estimate_does_not_claim_the_eta():
    p = _job_printer("0.2mm layer, 2 walls, 10% infill.3mf")
    analytics.overlay(p, {"online": True, "filename": "0.2mm layer, 2 walls, 10%", "eta_str": "Tue 16 Apr 08:17",
                          "duration_str": "15h 59m"})
    assert p["job"]["eta_method"] == "gcode" and p["job"]["eta_str"] == "Fri 04:00"      # untouched
    assert p["job"]["elapsed_s"] == 57540                                                # but elapsed is filled in


def test_daemon_eta_string_alone_is_not_taken_half_way():
    """An `eta_str` with nothing to turn into a time is NOT folded in: that was the partial overlay that put
    two finish times in one payload. The job keeps the hub's own estimate, method and confidence."""
    p = _job_printer("some_print_file.gcode")
    before = dict(p["job"])
    analytics.overlay(p, {"filename": "some_print_file.gcode", "eta_str": "Tue 16 Apr 14:14", "eta_method": "pace",
                          "eta_confidence": "low"})
    assert p["job"] == before


def test_overlay_never_touches_an_idle_printer():
    p = {"state": "idle", "job": None}
    analytics.overlay(p, {"alpha": 0.4, "eta_method": "pace"})
    assert p == {"state": "idle", "job": None, "alpha": 0.4}                            # alpha only


def test_daemon_key_mapping():
    k = analytics.daemon_keys_for
    assert k({"id": "u1", "brand": "Snapmaker", "model": "U1"})[0] == "snapmaker_u1"
    assert k({"id": "a1", "brand": "Bambu Lab", "model": "A1"})[0] == "a1"
    assert k({"id": "sv08-max", "brand": "Sovol", "model": "SV08 Max"})[0] == "sv08"
    assert k({"id": "mystery", "brand": "Voron", "model": "2.4"}) == ()
    assert k({"id": "x", "daemon_key": "custom"}) == ("custom",)


async def test_daemon_source_degrades_and_caches():
    calls = []
    now = [0.0]

    async def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("daemon down")
        return DAEMON
    src = DaemonSource(fetch=flaky, clock=lambda: now[0])
    ident = {"id": "u1", "brand": "Snapmaker", "model": "U1"}
    assert await src.analytics(ident) == {"speed_graph": [], "eta_history": []}      # failure never raises
    assert await src.for_printer(ident) is None and len(calls) == 1                  # failure is cached briefly
    now[0] = 30
    assert (await src.for_printer(ident))["eta_method"] == "pace" and len(calls) == 2
    await src.for_printer(ident)
    assert len(calls) == 2                                                           # cached inside the TTL


async def test_daemon_file_fallback(tmp_path, monkeypatch):
    f = tmp_path / "status.json"
    f.write_text(json.dumps({"printers": {"bambu": {"online": True, "state": "printing", "filename": "x"},
                                          "sovol": {"online": False, "error": "unreachable"}}}))
    monkeypatch.setenv("PRINTERPILOT_DAEMON_URL", "http://127.0.0.1:1/none")      # nothing listens: falls through
    monkeypatch.setenv("PRINTERPILOT_DAEMON_FILE", str(f))
    src = DaemonSource()
    assert (await src.for_printer({"id": "a1", "brand": "Bambu Lab", "model": "A1"}))["filename"] == "x"
    assert await src.for_printer({"id": "sv08-max", "brand": "Sovol", "model": "SV08 Max"}) is None   # offline block


async def test_no_daemon_at_all_is_fine(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTERPILOT_DAEMON_URL", "http://127.0.0.1:1/none")
    monkeypatch.setenv("PRINTERPILOT_DAEMON_FILE", str(tmp_path / "missing.json"))
    assert await DaemonSource().analytics({"id": "u1", "brand": "Snapmaker", "model": "U1"}) == {
        "speed_graph": [], "eta_history": []}


# ---------------- objects / files / metadata / thumbnail ----------------
async def test_objects_files_metadata_thumbnail(hub):
    assert (await (await hub.get("/v1/printers/u1/objects", headers=hub.h)).json())["bed"] == {"width": 271.0, "height": 335.0}
    files = await (await hub.get("/v1/printers/u1/files", headers=hub.h)).json()
    assert files[0]["name"] == "a.gcode"
    m = await (await hub.get("/v1/printers/u1/files/metadata?path=a.gcode", headers=hub.h)).json()
    assert m["estimated_time_s"] == 60 and m["thumbnail_url"]
    r = await hub.get("/v1/printers/u1/files/thumbnail?path=a.gcode", headers=hub.h)
    assert r.status == 200 and r.content_type == "image/png" and (await r.read()).startswith(b"\x89PNG")
    assert (await hub.get("/v1/printers/u1/files/thumbnail?path=zzz", headers=hub.h)).status == 404


async def test_read_errors_are_plain_english(hub):
    assert (await hub.get("/v1/printers/u1/files/metadata", headers=hub.h)).status == 422       # path required
    r = await hub.get("/v1/printers/u1/files/metadata?path=boom", headers=hub.h)
    assert r.status == 502 and (await r.json()) == {"reason": "printer said no", "fix": "try later"}
    assert (await hub.get("/v1/printers/nope/files", headers=hub.h)).status == 404


async def test_unsupported_reads_are_404_not_a_crash(hub):
    for path in ("objects", "files", "files/metadata?path=a"):
        r = await hub.get(f"/v1/printers/a1/{path}", headers=hub.h)
        assert r.status == 404, path
        j = await r.json()
        assert j["reason"] and "fix" in j


async def test_a_disconnected_printer_is_502_for_reads(hub):
    hub.ctx.manager.connected.discard("u1")
    assert (await hub.get("/v1/printers/u1/files", headers=hub.h)).status == 502


# ---------------- jobs ----------------
async def test_jobs_from_the_driver(hub):
    j = await (await hub.get("/v1/printers/u1/jobs", headers=hub.h)).json()
    assert j == [{"job_id": "1", "file": "a.gcode", "status": "completed", "started_at": "2025-08-08T00:00:00Z",
                  "ended_at": "2025-08-08T01:00:00Z", "duration_s": 3600}]


async def test_jobs_fall_back_to_the_hubs_own_recordings(hub):
    store = hub.ctx.store
    t0 = datetime(2025, 8, 8, 8, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2025, 8, 8, 9, 30, 0, tzinfo=timezone.utc)
    done = store.start_job("a1", None, "Benchy.3mf", t0)
    store.end_job(done, "complete", t1)
    gone = store.start_job("a1", None, "Dud.3mf", datetime(2025, 8, 8, 10, 0, 0, tzinfo=timezone.utc))
    store.end_job(gone, "unknown", t1)                                       # hub restarted: not a real outcome
    store.start_job("a1", None, "Running.3mf", datetime(2025, 8, 8, 11, 0, 0, tzinfo=timezone.utc))
    j = await (await hub.get("/v1/printers/a1/jobs", headers=hub.h)).json()
    assert j == [{"job_id": done, "file": "Benchy.3mf", "status": "completed", "started_at": "2025-08-08T08:00:00Z",
                  "ended_at": "2025-08-08T09:30:00Z", "duration_s": 5400}]


# ---------------- prints (grouped recordings) ----------------
def _seg(store, printer, file, start, end, outcome):
    j = store.start_job(printer, None, file, start)
    if end is not None:
        store.end_job(j, outcome, end)
    return j


async def test_the_prints_route_serves_the_grouping(hub):
    s = hub.ctx.store
    t = datetime.now(timezone.utc) - timedelta(hours=2)
    _seg(s, "a1", "Benchy.3mf", t, t + timedelta(hours=1), "unknown")
    _seg(s, "a1", "Benchy.3mf", t + timedelta(hours=1, seconds=14), None, None)
    r = await hub.get("/v1/printers/a1/prints", headers=hub.h)
    body = await r.json()
    assert r.status == 200 and len(body) == 1 and len(body[0]["segments"]) == 2 and body[0]["state"] == "in_progress"
    assert (await hub.get("/v1/printers/nope/prints", headers=hub.h)).status == 404


# ---------------- alerts ----------------
ALERT = {"id": "print-error", "at": "2025-08-08T03:00:00Z", "level": "error", "text": "Heater fault"}


async def test_alerts_persist_and_clear(hub):
    hub.drv.live_alerts = [ALERT, {"id": "offline", "at": "2025-08-08T03:01:00Z", "level": "warn", "text": "x"}]
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    assert {a["id"] for a in p["alerts"]} == {"print-error", "offline"}
    hub.drv.live_alerts = []                                                    # the printer stops reporting
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    # The condition alert goes at once. The event alert is kept FOR NOW -- not for ever, which is what
    # this line used to mean and what woke the user at midnight. It is inside
    # `alert_state.RESOLVED_NOTE_KEEP_S` of having been served, so he still has a chance to see it; a
    # week later it is history. `test_alert_staleness.py` pins the whole lifecycle.
    assert [a["id"] for a in p["alerts"]] == ["print-error"]
    # it survives a hub restart: a brand new HubState reads the same file
    assert [a["id"] for a in HubState().merge_alerts("u1", [])] == ["print-error"]
    r = await hub.delete("/v1/printers/u1/alerts", headers=hub.h)
    assert r.status == 200 and (await r.json()) == {"cleared": 1}
    assert (await (await hub.get("/v1/printers/u1", headers=hub.h)).json())["alerts"] == []
    assert (await hub.delete("/v1/printers/nope/alerts", headers=hub.h)).status == 404


async def test_a_cleared_alert_that_is_still_true_does_not_bounce_back_but_a_recurrence_does(hub):
    hub.drv.live_alerts = [ALERT]
    await hub.get("/v1/printers/u1", headers=hub.h)
    await hub.delete("/v1/printers/u1/alerts", headers=hub.h)
    assert (await (await hub.get("/v1/printers/u1", headers=hub.h)).json())["alerts"] == []     # still reported
    hub.drv.live_alerts = []
    await hub.get("/v1/printers/u1", headers=hub.h)                                             # condition ended
    hub.drv.live_alerts = [ALERT]
    assert [a["id"] for a in (await (await hub.get("/v1/printers/u1", headers=hub.h)).json())["alerts"]] == ["print-error"]


async def test_only_a_read_that_answers_the_app_counts_as_having_shown_him_an_alert(hub):
    """AUTO-RETIRING HANGS OFF THIS AND NOTHING ELSE. `Recorder.tick` reads every printer several times a
    second for its own bookkeeping and tells nobody anything; if those reads counted as delivery, every
    alert would be "delivered" the instant it was raised and a fault that cleared between two of the
    user's glances would retire unseen.

    So: `manager.printer()` is the recorder's route and must record nothing, and `GET /v1/printers`
    is the app's route and must record. Asserted on `delivered_at` in the state file, because that
    is the field the lifecycle actually reads.
    """
    hub.drv.live_alerts = [ALERT]
    for _ in range(5):
        await hub.ctx.manager.printer("u1")                      # the recorder's read, five times
    rows = ((HubState()._load().get("alerts") or {}).get("u1") or {}).get("items") or []
    assert [r["id"] for r in rows] == ["print-error"]
    assert all("delivered_at" not in r for r in rows), "a recorder tick must not count as delivery"

    await hub.get("/v1/printers/u1", headers=hub.h)              # the app's read
    rows = ((HubState()._load().get("alerts") or {}).get("u1") or {}).get("items") or []
    assert isinstance(rows[0].get("delivered_at"), float)
    first = rows[0]["delivered_at"]
    await hub.get("/v1/printers", headers=hub.h)                 # the list route delivers too...
    rows = ((HubState()._load().get("alerts") or {}).get("u1") or {}).get("items") or []
    assert rows[0]["delivered_at"] == first, "the dwell measures from the FIRST delivery"


async def test_retired_alerts_are_served_as_history_not_as_the_printers_condition(hub):
    """`alerts` is live-only, which is what makes the unread badge, the "Needs you" strip and the
    lock-screen card stop counting things that are over. The record is not destroyed: it moves to
    `alert_history`, with when it started, when it ended and which print it belonged to."""
    hub.drv.live_alerts = [ALERT]
    await hub.get("/v1/printers/u1", headers=hub.h)
    hub.drv.live_alerts = []
    await hub.get("/v1/printers/u1", headers=hub.h)
    # Jump past the dwell by ageing the recorded delivery, rather than sleeping ten minutes.
    st = HubState()
    doc = st._load()
    doc["alerts"]["u1"]["items"][0]["delivered_at"] -= alert_state.RESOLVED_NOTE_KEEP_S + 1
    st._save(doc)
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    assert p["alerts"] == []
    assert [a["id"] for a in p["alert_history"]] == ["print-error"]
    h = p["alert_history"][0]
    assert h["at"] == ALERT["at"] and h["resolved_at"] and h["resolution"] == "no_longer_reported"


def test_alert_list_is_capped(isolated_dirs):
    st = HubState()
    for i in range(70):
        st.merge_alerts("p", [{"id": f"hms-{i}", "at": f"2025-08-08T03:{i % 60:02d}:00Z", "level": "info", "text": "t"}])
    assert len(st.merge_alerts("p", [])) == 50


# ---------------- notification prefs ----------------
PREFS = {"events": {"print_started": True, "print_complete": True, "print_paused": False, "print_error": True,
                    "print_cancelled": True, "custom_watches": True, "ai_failure": False,
                    "eta_method_change": False, "connection": True,
                    # wave 3 switches (state.PREF_EVENTS): one set off, one left on, so both directions round-trip
                    "first_layer_done": False, "ams_humidity": True},
         "ai_check_interval_s": {"u1": 600}}


async def test_prefs_are_stored_and_applied(hub):
    r = await hub.put("/v1/notification-prefs", headers=hub.h, json=PREFS)
    assert r.status == 200 and (await r.json()) == PREFS
    st = HubState()                                                              # re-read from disk
    assert st.prefs() == PREFS
    assert st.push_allowed("print_complete") is True
    assert st.push_allowed("print_paused") is False and st.push_allowed("print_resumed") is False
    assert st.push_allowed("ai_failure") is False and st.push_allowed("eta_method_change") is False
    assert st.push_allowed("watch_triggered") is True and st.push_allowed("connection_lost") is True
    assert st.push_allowed("some_future_event") is True                          # unknown: tell him


async def test_prefs_defaults_are_everything_on(isolated_dirs):
    st = HubState()
    assert all(st.prefs()["events"].values()) and st.prefs()["ai_check_interval_s"] == {}
    assert st.push_allowed("print_error")


async def test_prefs_accept_off_as_zero(hub):
    # The app's frequency picker sends 0 for "Off"; that must save, not 422 the whole PUT.
    r = await hub.put("/v1/notification-prefs", headers=hub.h,
                      json={"events": {"print_started": False}, "ai_check_interval_s": {"u1": 0, "sv08-max": 300}})
    assert r.status == 200
    assert validate_prefs({"ai_check_interval_s": {"u1": 0}})["ai_check_interval_s"] == {"u1": 0}


@pytest.mark.parametrize("body", [[], {"events": []}, {"events": {"print_started": "yes"}},
                                  {"events": {"made_up": True}}, {"ai_check_interval_s": {"u1": 1}},
                                  {"ai_check_interval_s": {"u1": "fast"}}, {"ai_check_interval_s": []}])
async def test_bad_prefs_are_422(hub, body):
    r = await hub.put("/v1/notification-prefs", headers=hub.h, json=body)
    assert r.status == 422 and (await r.json())["reason"]
    with pytest.raises(PrefsError):
        validate_prefs(body)


async def test_a_partial_update_keeps_the_other_switches(hub):
    await hub.put("/v1/notification-prefs", headers=hub.h, json=PREFS)
    await hub.put("/v1/notification-prefs", headers=hub.h, json={"events": {"ai_failure": True}})
    ev = HubState().prefs()["events"]
    assert ev["ai_failure"] is True and ev["print_paused"] is False


# ---------------- register-device ----------------
async def test_register_device_stores_the_token_once(hub):
    body = {"device_token": "ab" * 32, "bundle_id": "com.example.printerpilot"}
    r = await hub.post("/register-device", headers=hub.h, json=body)
    assert r.status == 200 and (await r.json()) == {"ok": True, "devices": 1}
    await hub.post("/register-device", headers=hub.h, json=body)
    r = await hub.post("/register-device", headers=hub.h, json={**body, "device_token": "cd" * 32})
    assert (await r.json())["devices"] == 2
    devs = HubState().devices()
    assert sorted(d["device_token"] for d in devs) == ["ab" * 32, "cd" * 32] and devs[0]["bundle_id"] == body["bundle_id"]
    assert_private(paths.data_dir() / "hub_state.json")           # tokens are private


@pytest.mark.parametrize("body", [{}, {"device_token": "short", "bundle_id": "b"}, {"device_token": "ab" * 32},
                                  {"device_token": "zz zz zz zz", "bundle_id": "b"}, {"device_token": 5, "bundle_id": "b"}])
async def test_register_device_validates(hub, body):
    assert (await hub.post("/register-device", headers=hub.h, json=body)).status == 422
    assert HubState().devices() == []


# ---------------- Printer fields, PATCH ----------------
async def test_printer_gets_host_and_connection(hub):
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    assert p["host"] == "u1.local" and p["connection"] == "hub"
    assert {"jog", "extrude"} <= set(p["capabilities"])


async def test_patch_host_camera_port_credentials_reconnects(hub):
    mgr = hub.ctx.manager
    r = await hub.patch("/v1/printers/u1", headers=hub.h,
                        json={"host": "new.local", "camera_port": 8080, "credentials": {"serial": "S1", "access_code": "C1"}})
    assert r.status == 200 and (await r.json())["host"] == "new.local"
    assert mgr.entries["u1"]["options"]["camera_port"] == 8080
    assert mgr.creds.get("u1") == {"serial": "S1", "access_code": "C1"}
    assert isinstance(mgr.drivers["u1"], ManagedFake) and mgr.drivers["u1"] is not hub.drv    # a fresh driver
    assert "u1" in mgr.connected
    assert json.loads(paths.printers_config_path().read_text())["printers"][0]["host"] == "new.local"
    assert "S1" not in paths.printers_config_path().read_text()                              # no secrets on disk


@pytest.mark.parametrize("body", [{"host": "bad host!"}, {"host": "a1.local"}, {"camera_port": 0},
                                  {"camera_port": "80"}, {"credentials": {"serial": 5}}, {"credentials": ["x"]}])
async def test_patch_rejects_bad_connection_settings(hub, body):
    r = await hub.patch("/v1/printers/u1", headers=hub.h, json=body)
    assert r.status == 422 and (await r.json())["reason"]
    assert hub.ctx.manager.entries["u1"]["host"] == "u1.local"


async def test_patch_still_renames(hub):
    r = await hub.patch("/v1/printers/u1", headers=hub.h, json={"name": "Renamed"})
    assert (await r.json())["name"] == "Renamed"


# ---------------- catalogue ----------------
async def test_catalogue_is_exactly_the_shape_the_app_decodes(hub):
    j = await (await hub.get("/v1/catalogue", headers=hub.h)).json()
    assert set(j) == {"brands"} and j["brands"]
    for b in j["brands"]:
        assert set(b) == {"id", "name", "models"}
        for m in b["models"]:
            assert set(m) == {"id", "name", "family", "shape", "fields", "pairing_steps"}
            assert m["fields"] and all(isinstance(f, str) for f in m["fields"])
            assert m["pairing_steps"] and all(set(s) == {"text", "image_key"} and s["text"] for s in m["pairing_steps"])
    assert j == catalogue.wire_shape()
    ids = {(b["id"], m["id"]) for b in j["brands"] for m in b["models"]}
    assert ("snapmaker", "u1") in ids


async def test_printer_speed_graph_is_used_when_the_daemon_has_none_and_daemon_wins_when_it_has_one(hub):
    # a1's daemon block has no speed_graph and its fake driver has none: empty
    assert (await (await hub.get("/v1/printers/a1/analytics", headers=hub.h)).json())["speed_graph"] == []
    # u1's daemon block carries a graph: it overrides the printer's own
    g = (await (await hub.get("/v1/printers/u1/analytics", headers=hub.h)).json())["speed_graph"]
    assert [x["layer"] for x in g] == [1, 23, 40]
    # drop the daemon graph: the printer's own (from gcode_profile.json on a real Klipper) is served
    DAEMON["snapmaker_u1"]["speed_graph"], saved = [], DAEMON["snapmaker_u1"]["speed_graph"]
    try:
        hub.ctx.analytics._at = -1e9                                          # expire the cache
        g = (await (await hub.get("/v1/printers/u1/analytics", headers=hub.h)).json())["speed_graph"]
        assert g == [{"layer": 5, "alpha": 0.9, "optimal_pct": 110, "status": "current"}]
    finally:
        DAEMON["snapmaker_u1"]["speed_graph"] = saved


# ---------------- push: the phone says which Apple server its token is for; a failure is shown to him ----------
async def test_register_device_keeps_the_apns_environment_the_phone_states(hub):
    """MUTATION: drop `apns_environment` in the handler. The hub then cannot tell a Debug install's sandbox token
    from a TestFlight one and sends both to production: BadDeviceToken for ever, which is what happened."""
    body = {"device_token": "ab" * 32, "bundle_id": "com.example.printerpilot", "apns_environment": "sandbox"}
    assert (await hub.post("/register-device", headers=hub.h, json=body)).status == 200
    assert HubState().devices()[0]["apns_environment"] == "sandbox"
    bad = await hub.post("/register-device", headers=hub.h, json={**body, "apns_environment": "staging"})
    assert bad.status == 422, "an environment the hub cannot send to is refused, not stored"


async def test_failed_notifications_show_on_the_printer_and_clear_when_one_gets_through(hub):
    """MUTATION: delete the `push_trouble` block in `Manager.printer`. A hub whose pushes all fail is then silent
    everywhere he looks, which is the failure this exists to end."""
    async def alerts():
        return (await (await hub.get("/v1/printers/u1", headers=hub.h)).json())["alerts"]
    assert [a for a in await alerts() if a["id"] == "push-trouble"] == []
    HubState().record_push_outcome(False, "BadDeviceToken", "print_complete")
    shown = [a for a in await alerts() if a["id"] == "push-trouble"]
    assert len(shown) == 1 and "not reaching your phone" in shown[0]["text"] and "BadDeviceToken" in shown[0]["text"]
    HubState().record_push_outcome(True)
    assert [a for a in await alerts() if a["id"] == "push-trouble"] == []


async def test_clear_on_another_printer_leaves_the_notification_notice(hub, monkeypatch):
    monkeypatch.setattr(Manager, "notice_carrier", lambda self: "another-printer")
    HubState().record_push_outcome(False, "could not reach Apple: ConnectTimeout", "print_complete")
    assert (await hub.delete("/v1/printers/u1/alerts", headers=hub.h)).status == 200
    assert HubState().push_trouble() is not None


async def test_the_notification_notice_can_be_dismissed_from_the_card_and_from_the_bell(hub):
    async def shown():
        p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
        return [a for a in p["alerts"] if a["id"] == "push-trouble"]
    for query, event in (("?scope=live&id=push-trouble", "print_complete"), ("", "print_paused")):
        HubState().record_push_outcome(False, "could not reach Apple: ConnectTimeout", event)
        assert len(await shown()) == 1
        assert (await hub.delete(f"/v1/printers/u1/alerts{query}", headers=hub.h)).status == 200
        assert await shown() == []


async def _a_resolved_note_beside_a_standing_fault(hub):
    """The shape on the user's phone: one fault has cleared and been served as cleared, another still stands."""
    standing = {"id": "print-message", "at": "2025-08-08T03:05:00Z", "level": "warn", "text": "Filament has run out."}
    hub.drv.live_alerts = [ALERT, standing]
    await hub.get("/v1/printers/u1", headers=hub.h)
    hub.drv.live_alerts = [standing]
    await hub.get("/v1/printers/u1", headers=hub.h)               # ALERT resolves
    await hub.get("/v1/printers/u1", headers=hub.h)               # ...and this read is served the resolved form
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    assert sorted(a["id"] for a in p["alerts"]) == ["print-error", "print-message"]
    return standing


async def test_the_needs_you_clear_does_not_take_resolved_notes_with_it(hub):
    await _a_resolved_note_beside_a_standing_fault(hub)
    r = await hub.delete("/v1/printers/u1/alerts?scope=live", headers=hub.h)
    assert r.status == 200 and (await r.json())["cleared"] == 1
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    assert [a["id"] for a in p["alerts"]] == ["print-error"], "the resolved note is still there"


async def test_the_bell_clear_and_an_old_apps_clear_still_take_everything(hub):
    await _a_resolved_note_beside_a_standing_fault(hub)
    r = await hub.delete("/v1/printers/u1/alerts", headers=hub.h)            # no scope: an older build
    assert (await r.json())["cleared"] == 2
    assert (await (await hub.get("/v1/printers/u1", headers=hub.h)).json())["alerts"] == []


async def test_a_scope_the_hub_does_not_know_is_a_400_and_clears_nothing(hub):
    await _a_resolved_note_beside_a_standing_fault(hub)
    r = await hub.delete("/v1/printers/u1/alerts?scope=everthing", headers=hub.h)
    assert r.status == 400
    p = await (await hub.get("/v1/printers/u1", headers=hub.h)).json()
    assert len(p["alerts"]) == 2


# ---------------- AI failure check: GET, per-printer PUT, merge ----------------
async def test_get_prefs_round_trips_what_was_put_and_derives_ai_check_on(hub):
    r = await hub.get("/v1/notification-prefs", headers=hub.h)
    assert r.status == 200
    body = await r.json()
    assert body["ai_check_interval_s"] == {} and body["ai_check_on"] == {} and body["events"]["print_started"] is True
    await hub.put("/v1/notification-prefs", headers=hub.h, json=PREFS)
    body = await (await hub.get("/v1/notification-prefs", headers=hub.h)).json()
    assert body["events"] == PREFS["events"] and body["ai_check_interval_s"] == PREFS["ai_check_interval_s"]
    assert body["ai_check_on"] == {"u1": True}


async def test_get_prefs_needs_the_token(hub):
    assert (await hub.get("/v1/notification-prefs")).status == 401
    assert (await hub.put("/v1/notification-prefs/ai-check/u1", json={"seconds": 0})).status == 401


async def test_a_whole_copy_put_merges_intervals_per_printer(hub):
    """MUTATION: set_prefs replaces ai_check_interval_s wholesale -> u1 is lost and this fails."""
    await hub.put("/v1/notification-prefs", headers=hub.h, json={"ai_check_interval_s": {"u1": 0, "a1": 900}})
    await hub.put("/v1/notification-prefs", headers=hub.h, json={"ai_check_interval_s": {"a1": 60}})
    assert HubState().prefs()["ai_check_interval_s"] == {"u1": 0, "a1": 60}
    await hub.put("/v1/notification-prefs", headers=hub.h, json={"events": {"print_error": False}})
    assert HubState().prefs()["ai_check_interval_s"] == {"u1": 0, "a1": 60}


async def test_per_printer_route_sets_one_printer_and_touches_nothing_else(hub):
    await hub.put("/v1/notification-prefs", headers=hub.h, json=PREFS)
    r = await hub.put("/v1/notification-prefs/ai-check/a1", headers=hub.h, json={"seconds": 0})
    assert r.status == 200
    body = await r.json()
    assert body["ai_check_interval_s"] == {"u1": 600, "a1": 0} and body["ai_check_on"] == {"u1": True, "a1": False}
    after = HubState().prefs()
    assert after["events"] == PREFS["events"] and after["ai_check_interval_s"] == {"u1": 600, "a1": 0}


async def test_per_printer_route_accepts_on_as_300_or_0(hub):
    r = await hub.put("/v1/notification-prefs/ai-check/u1", headers=hub.h, json={"on": False})
    assert r.status == 200 and HubState().prefs()["ai_check_interval_s"] == {"u1": 0}
    r = await hub.put("/v1/notification-prefs/ai-check/u1", headers=hub.h, json={"on": True})
    assert (await r.json())["ai_check_on"] == {"u1": True}
    assert HubState().prefs()["ai_check_interval_s"] == {"u1": 300}


@pytest.mark.parametrize("body", [{"seconds": 5}, {"seconds": -1}, {"seconds": 86401}, {"seconds": "x"},
                                  {"seconds": True}, {"on": "yes"}, {}, []])
async def test_per_printer_route_bad_input_is_422_with_a_sentence(hub, body):
    r = await hub.put("/v1/notification-prefs/ai-check/u1", headers=hub.h, json=body)
    assert r.status == 422 and (await r.json())["reason"].endswith(".")
    assert HubState().prefs()["ai_check_interval_s"] == {}


async def test_per_printer_route_unknown_printer_is_404_with_a_sentence(hub):
    r = await hub.put("/v1/notification-prefs/ai-check/nope", headers=hub.h, json={"seconds": 0})
    assert r.status == 404 and (await r.json())["reason"] == "No such printer."
    assert HubState().prefs()["ai_check_interval_s"] == {}
