"""The hub's own ETA history (printerpilot_hub/eta_history.py) and how /analytics chooses between it and the daemon."""
import sqlite3
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import eta_history as eh
from printerpilot_hub.analytics import DaemonSource
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.eta_history import EtaHistory
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.models import iso
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app
from datetime import datetime, timezone

from fakes import ManagedFake

T0 = 1_790_000_000.0


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


def printer(pid="sv08-max", file="a.gcode", progress=0.10, remaining_s=3600, elapsed_s=600, state="printing",
            eta_method="pace", clock_t=T0, online=True, with_eta=True):
    eta_at = iso(datetime.fromtimestamp(clock_t + remaining_s, timezone.utc)) if with_eta else None
    return {"id": pid, "state": state, "online": online,
            "job": {"file": file, "progress": progress, "elapsed_s": elapsed_s, "remaining_s": remaining_s if with_eta else None,
                    "eta_at": eta_at, "eta_method": eta_method if with_eta else None}}


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def h(clock, tmp_path):
    store = EtaHistory(tmp_path / "eta.sqlite", clock=clock)
    yield store
    store.close()


def feed(h, clock, **kw):
    return h.observe(printer(clock_t=clock.t, **kw))


# ---------------- what a point looks like ----------------
def test_first_point_is_written_in_the_contract_shape_and_units(h, clock):
    assert feed(h, clock, progress=0.45, remaining_s=6.40 * 3600, elapsed_s=5.25 * 3600)
    (pt,) = h.series("sv08-max")
    assert set(pt) == {"elapsed_h", "finish_str", "finish_ts", "progress", "remaining_h"}
    assert pt["progress"] == 45.0                       # PERCENT, as the daemon sends it, not 0.45
    assert pt["elapsed_h"] == pytest.approx(5.25, abs=0.001) and pt["remaining_h"] == pytest.approx(6.40, abs=0.001)
    assert pt["finish_ts"] == int(T0 + 6.40 * 3600) and isinstance(pt["finish_str"], str) and pt["finish_str"]


def test_the_method_that_made_the_prediction_is_stored(h, clock):
    feed(h, clock, eta_method="daemon")
    assert h._db.execute("SELECT method FROM eta_samples").fetchone()[0] == "daemon"


def test_elapsed_falls_back_to_time_since_the_job_was_first_seen(h, clock):
    feed(h, clock, progress=0.10, elapsed_s=None, remaining_s=7200)
    clock.t += 1200
    feed(h, clock, progress=0.30, elapsed_s=None, remaining_s=5000)
    a, b = h.series("sv08-max")
    assert a["elapsed_h"] == 0.0 and b["elapsed_h"] == pytest.approx(1200 / 3600, abs=0.001)


# ---------------- when a point is NOT written ----------------
def test_nothing_changed_writes_nothing(h, clock):
    assert feed(h, clock)
    clock.t += 120
    assert not feed(h, clock, remaining_s=3600 - 120)      # same finish, same progress
    assert len(h.series("sv08-max")) == 1


def test_progress_step_writes_but_not_faster_than_the_minimum_interval(h, clock):
    feed(h, clock, progress=0.10)
    clock.t += 10
    assert not feed(h, clock, progress=0.20)                # moved, but only 10 s later
    clock.t += eh.MIN_INTERVAL_S
    assert feed(h, clock, progress=0.20)


def test_a_finish_that_shifts_is_a_point_even_if_progress_has_not_moved(h, clock):
    feed(h, clock, progress=0.10, remaining_s=3600)
    clock.t += 120
    assert feed(h, clock, progress=0.10, remaining_s=3600 + 900)


def test_a_sub_threshold_wobble_is_not_a_point(h, clock):
    feed(h, clock, progress=0.100, remaining_s=3600)
    clock.t += 120
    assert not feed(h, clock, progress=0.105, remaining_s=3600 - 120 + 60)


def test_no_prediction_means_no_point(h, clock):
    assert not feed(h, clock, with_eta=False)
    assert h.series("sv08-max") == []


@pytest.mark.parametrize("state,online", [("idle", True), ("complete", True), ("offline", False), ("printing", False)])
def test_inactive_printers_are_not_sampled(h, clock, state, online):
    assert not h.observe(printer(state=state, online=online, clock_t=clock.t))


def test_paused_is_still_sampled(h, clock):
    assert feed(h, clock, state="paused")


def test_a_progress_outside_zero_to_one_is_not_a_point(h, clock):
    assert not feed(h, clock, progress=45.0)


# ---------------- what a job is ----------------
def test_a_new_file_starts_a_new_job_and_the_series_is_only_the_newest(h, clock):
    feed(h, clock, file="a.gcode", progress=0.5)
    clock.t += 600
    feed(h, clock, file="b.gcode", progress=0.6)         # progress went UP, so only the file name says "new job"
    assert [p["progress"] for p in h.series("sv08-max")] == [60.0]


def test_a_reprint_of_the_same_file_is_a_new_job(h, clock):
    feed(h, clock, progress=0.9)
    clock.t += 600
    feed(h, clock, progress=0.02)
    assert [p["progress"] for p in h.series("sv08-max")] == [2.0]


def test_a_hub_restart_mid_print_continues_the_same_job(clock, tmp_path):
    db = tmp_path / "eta.sqlite"
    a = EtaHistory(db, clock=clock)
    feed(a, clock, progress=0.10)
    a.close()
    clock.t += 300
    b = EtaHistory(db, clock=clock)
    assert feed(b, clock, progress=0.20)
    assert [p["progress"] for p in b.series("sv08-max")] == [10.0, 20.0]
    b.close()


def test_a_long_gap_is_a_new_job(h, clock):
    feed(h, clock, progress=0.10)
    clock.t += eh.JOB_GAP_S + 1
    feed(h, clock, progress=0.15)
    assert len(h.series("sv08-max")) == 1


def test_a_long_quiet_stretch_with_ticks_still_arriving_stays_one_job(h, clock):
    """A filament change / a 50 h print: ETA frozen, progress flat, so no points for 45 min, but the printer is
    being seen every 30 s throughout. That is one job, not two."""
    feed(h, clock, progress=0.10, remaining_s=7200)
    for _ in range(90):                                  # 45 minutes of ticks, none of which writes a point
        clock.t += 30
        assert not feed(h, clock, progress=0.10, remaining_s=7200 - int(clock.t - T0))
    clock.t += 30
    assert feed(h, clock, progress=0.20, remaining_s=5000)
    assert [p["progress"] for p in h.series("sv08-max")] == [10.0, 20.0]


def test_printers_do_not_share_history(h, clock):
    feed(h, clock, pid="a")
    feed(h, clock, pid="b", progress=0.5)
    assert [p["progress"] for p in h.series("a")] == [10.0] and [p["progress"] for p in h.series("b")] == [50.0]
    assert h.series("nobody") == []


# ---------------- bounded growth ----------------
def test_only_the_newest_jobs_are_kept_per_printer(h, clock):
    for i in range(eh.RETAIN_JOBS + 3):
        feed(h, clock, file=f"f{i}.gcode")
        clock.t += 3600
    n = h._db.execute("SELECT COUNT(DISTINCT job_key) FROM eta_samples WHERE printer_id='sv08-max'").fetchone()[0]
    assert n <= eh.RETAIN_JOBS + 1       # pruning runs as a job opens, so the job being opened is the +1
    assert h.series("sv08-max") != []
    files = {r[0] for r in h._db.execute("SELECT file FROM eta_samples")}
    assert "f0.gcode" not in files


def test_jobs_older_than_the_retention_window_are_dropped(h, clock):
    feed(h, clock, pid="old")
    clock.t += (eh.RETAIN_DAYS + 1) * 86400
    feed(h, clock, pid="new")
    assert h.series("old") == [] and len(h.series("new")) == 1


def test_a_job_stops_at_the_point_cap_and_says_so(h, clock, monkeypatch):
    monkeypatch.setattr(eh, "MAX_POINTS_PER_JOB", 3)
    for i in range(6):
        feed(h, clock, progress=0.05 + i * 0.1)
        clock.t += 120
    assert len(h.series("sv08-max")) == 3 and h.capped == 3 and h.health()["capped"] == 3


# ---------------- failure is visible ----------------
def test_a_failed_write_is_counted_and_reported_not_swallowed(clock, tmp_path):
    s = EtaHistory(tmp_path / "eta.sqlite", clock=clock)
    s._db.close()                                       # the store dies under the sampler
    assert s.observe(printer(clock_t=clock.t)) is False
    h = s.health()
    assert s.failed_writes == 1 and "ProgrammingError" in s.last_error and h["readable"] is False
    assert h["failed_writes"] == 1


def test_reading_a_dead_store_raises_rather_than_returning_empty(clock, tmp_path):
    s = EtaHistory(tmp_path / "eta.sqlite", clock=clock)
    feed(s, clock)
    s._db.close()
    with pytest.raises(sqlite3.Error):
        s.series("sv08-max")


def test_delete_printer_removes_its_history(h, clock):
    feed(h, clock)
    assert h.delete_printer("sv08-max") == 1 and h.series("sv08-max") == []


# ---------------- the Manager samples on status refresh ----------------
async def test_manager_printer_refresh_records_a_point(clock, tmp_path):
    hist = EtaHistory(tmp_path / "eta.sqlite", clock=clock)
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake, eta_history=hist)
    drv = ManagedFake({"id": "sv08-max", "family": "moonraker"}, "x")
    drv.state = "printing"
    orig = drv.status

    async def with_job():
        p = await orig()
        p["job"] = printer(clock_t=clock.t)["job"]
        return p
    drv.status = with_job
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker", "host": "h"}
    mgr.drivers["sv08-max"] = drv
    mgr.connected.add("sv08-max")
    await mgr.printer("sv08-max")
    await mgr.printer("sv08-max")                       # a second refresh with nothing new adds nothing
    assert len(hist.series("sv08-max")) == 1
    hist.close()


# ---------------- /analytics: precedence ----------------
DAEMON_HIST = [{"elapsed_h": 5.25, "finish_str": "Tue 10 Jun 14:12", "finish_ts": 1749561157, "progress": 45.0,
                "remaining_h": 6.40}]


@pytest.fixture
async def hub(isolated_dirs, clock):
    store = RecordingStore(min_free_bytes=1)
    hist = EtaHistory(clock=clock)
    state = {"snapmaker_u1": {"online": True, "eta_history": DAEMON_HIST},
             "sv08": {"error": "unreachable on both ethernet and wifi"}}

    async def fetch():
        return state
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake, eta_history=hist)
    for pid, brand, model in (("u1", "Snapmaker", "U1"), ("sv08-max", "Sovol", "SV08 Max")):
        mgr.entries[pid] = {"id": pid, "name": pid, "colour": "#fff", "family": "moonraker", "host": pid + ".local",
                            "brand": brand, "model": model, "shape": "corexy_enclosed"}
        mgr.drivers[pid] = ManagedFake({"id": pid, "family": "moonraker"}, "x")
        mgr.connected.add(pid)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), analytics=DaemonSource(fetch=fetch),
                  eta_history=hist)
    mgr.analytics = ctx.analytics
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {ctx.tokens.create('t')}"}
    client.hist, client.clock = hist, clock
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()
    hist.close()


async def test_blind_daemon_falls_through_to_the_hubs_own_history(hub):
    """The SV08 case: the daemon has an error block for it, the hub has been watching it."""
    feed(hub.hist, hub.clock, pid="sv08-max", progress=0.45, remaining_s=20000, elapsed_s=16000)
    j = await (await hub.get("/v1/printers/sv08-max/analytics", headers=hub.h)).json()
    assert [p["progress"] for p in j["eta_history"]] == [45.0]
    assert set(j["eta_history"][0]) == {"elapsed_h", "finish_str", "finish_ts", "progress", "remaining_h"}


async def test_daemon_history_wins_and_is_never_merged_with_the_hubs(hub):
    feed(hub.hist, hub.clock, pid="u1", progress=0.90, remaining_s=100, elapsed_s=9000)
    j = await (await hub.get("/v1/printers/u1/analytics", headers=hub.h)).json()
    assert j["eta_history"] == DAEMON_HIST              # exactly the daemon's series: no hub point mixed in


async def test_no_daemon_history_and_no_samples_is_an_empty_list(hub):
    j = await (await hub.get("/v1/printers/sv08-max/analytics", headers=hub.h)).json()
    assert j["eta_history"] == []


async def test_unreadable_own_history_is_an_error_not_an_empty_chart(hub):
    feed(hub.hist, hub.clock, pid="sv08-max")
    hub.hist._db.close()
    r = await hub.get("/v1/printers/sv08-max/analytics", headers=hub.h)
    assert r.status == 503


async def test_health_reports_the_eta_history(hub):
    feed(hub.hist, hub.clock, pid="sv08-max")
    j = await (await hub.get("/v1/health", headers=hub.h)).json()
    assert j["eta_history"]["samples"] == 1 and j["eta_history"]["failed_writes"] == 0


# ---------------- a bad sample can never break a status read ----------------
@pytest.mark.parametrize("bad", [float("inf"), float("nan")])
def test_a_non_finite_remaining_is_counted_not_raised(h, clock, bad):
    p = printer(clock_t=clock.t)
    p["job"]["eta_at"], p["job"]["remaining_s"] = None, bad
    assert h.observe(p) is False                        # must not raise
    assert h.failed_writes == 1 and h.last_error and h.health()["last_error"] == h.last_error


async def test_a_bad_sample_does_not_break_the_status_read(clock, tmp_path):
    hist = EtaHistory(tmp_path / "eta.sqlite", clock=clock)
    mgr = Manager(MemoryStore(), driver_factory=lambda fam: ManagedFake, eta_history=hist)
    drv = ManagedFake({"id": "sv08-max", "family": "moonraker"}, "x")
    drv.state = "printing"
    orig = drv.status

    async def with_job():
        p = await orig()
        p["job"] = printer(clock_t=clock.t)["job"]
        p["job"]["eta_at"], p["job"]["remaining_s"] = None, float("inf")
        return p
    drv.status = with_job
    mgr.entries["sv08-max"] = {"id": "sv08-max", "name": "SV08", "colour": "#fff", "family": "moonraker", "host": "h"}
    mgr.drivers["sv08-max"] = drv
    mgr.connected.add("sv08-max")
    p = await mgr.printer("sv08-max")
    assert p["state"] == "printing" and hist.failed_writes == 1
    hist.close()


def test_a_persistently_failing_store_logs_once_but_counts_every_tick(clock, tmp_path, caplog):
    s = EtaHistory(tmp_path / "eta.sqlite", clock=clock)
    s._db.close()
    with caplog.at_level("WARNING", logger="printerpilot.eta_history"):
        for _ in range(5):
            clock.t += 1
            s.observe(printer(clock_t=clock.t))
    assert s.failed_writes == 5 and len(caplog.records) == 1
