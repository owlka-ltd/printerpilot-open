"""Crash reports from the phone: stored here, readable here, and idempotent so the phone can retry.

The point of this file is the THREE properties the feature is for, not the happy path:

  * a report the hub already holds is accepted again as a SUCCESS, which is the only thing that lets the phone
    retry safely and still stop (`test_the_same_report_twice_...`);
  * a report that cannot be stored is refused with 422 (never acceptable) or 503 (ask later), and those two
    are different because the phone decides whether to keep holding it based on which arrives;
  * a field this hub has never heard of survives, because the hub is the customer's and updates on their
    schedule, so a newer app WILL post fields an older hub does not know.
"""
import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from printerpilot_hub import crashes as crashes_mod
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.crashes import CrashError, CrashStore, summarise, validate
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.manager import Manager
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import Context, build_app

from fakes import ManagedFake


def a_crash(**over):
    """A report shaped like the one `CrashReporter` on the phone actually sends."""
    body = {"id": "sha256:aaaa", "kind": "crash", "occurred_at": "2026-10-05T09:00:00Z",
            "app_version": "1.0", "build": "12", "os_version": "26.1", "device": "iPhone17,1",
            "exception_type": 1, "exception_code": 0, "signal": 11,
            "termination_reason": "Namespace SIGNAL, Code 11",
            "exception_name": "NSInvalidArgumentException",
            "call_stack": {"callStacks": [{"callStackRootFrames": []}]}}
    body.update(over)
    return body


@pytest.fixture
async def client(isolated_dirs):
    creds = MemoryStore()
    rec = RecordingStore(min_free_bytes=1)
    mgr = Manager(creds, store=rec, driver_factory=lambda fam: ManagedFake)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()),
                  cameras=CameraHub(mgr.driver_for_camera), store=rec,
                  tokens=TokenStore(), started=time.time())
    token = ctx.tokens.create("test")
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    c.h = {"Authorization": f"Bearer {token}"}
    c.ctx = ctx
    yield c
    await ctx.cameras.close()
    await c.close()
    ctx.crashes.close()
    rec.close()


# ---------------------------------------------------------------- the report arrives and can be read
async def test_a_posted_report_is_listed_and_readable_in_full(client):
    """MUTATION: make `crash_report` discard the body instead of storing it.

    This is the whole feature: a crash happened, and it can be read off the hub without the customer doing
    anything at all.
    """
    r = await client.post("/v1/crashes", json=a_crash(), headers=client.h)
    assert r.status == 201, await r.text()
    assert (await r.json())["stored"] is True

    listed = (await (await client.get("/v1/crashes", headers=client.h)).json())["crashes"]
    assert [c["id"] for c in listed] == ["sha256:aaaa"]
    assert listed[0]["build"] == "12" and listed[0]["kind"] == "crash"
    assert "body" not in listed[0], "the list is for scanning; the body belongs to the detail route"

    full = await (await client.get("/v1/crashes/sha256:aaaa", headers=client.h)).json()
    assert full["report"]["signal"] == 11
    assert full["report"]["call_stack"]["callStacks"] == [{"callStackRootFrames": []}]


async def test_the_list_says_which_build_and_what_killed_it(client):
    """A list that needs a second call per row to be useful would not have answered today's question
    ("which build, and what?"), so the summary is built on the hub and asserted here."""
    await client.post("/v1/crashes", json=a_crash(), headers=client.h)
    listed = (await (await client.get("/v1/crashes", headers=client.h)).json())["crashes"]
    assert "NSInvalidArgumentException" in listed[0]["summary"]
    assert "build 12" in listed[0]["summary"]


async def test_a_missing_report_is_a_404_not_an_empty_one(client):
    assert (await client.get("/v1/crashes/nope", headers=client.h)).status == 404


# ---------------------------------------------------------------- idempotency: what makes retrying safe
async def test_the_same_report_twice_is_a_success_and_is_stored_once(client):
    """MUTATION: change `INSERT OR IGNORE` to `INSERT`, or answer 409 for a duplicate.

    THIS IS THE LOAD-BEARING TEST FOR "never lose a report". The phone keeps a report until the hub says 2xx.
    If a 2xx response is lost in transit the phone retries, so the hub MUST accept a report it already holds
    and MUST answer 2xx -- otherwise the phone either holds that report for ever (409) or the hub stores the
    same crash once per retry (plain INSERT).
    """
    first = await client.post("/v1/crashes", json=a_crash(), headers=client.h)
    second = await client.post("/v1/crashes", json=a_crash(), headers=client.h)

    assert first.status == 201 and (await first.json())["stored"] is True
    assert second.status == 200, "a duplicate must be a success, or the phone retries it for ever"
    assert (await second.json())["stored"] is False

    listed = (await (await client.get("/v1/crashes", headers=client.h)).json())["crashes"]
    assert len(listed) == 1, "one crash, one row, however many times it was delivered"


async def test_two_different_reports_both_land(client):
    await client.post("/v1/crashes", json=a_crash(id="sha256:aaaa"), headers=client.h)
    await client.post("/v1/crashes", json=a_crash(id="sha256:bbbb"), headers=client.h)
    listed = (await (await client.get("/v1/crashes", headers=client.h)).json())["crashes"]
    assert {c["id"] for c in listed} == {"sha256:aaaa", "sha256:bbbb"}


# ---------------------------------------------------------------- refusals, and the two kinds of them
async def test_a_report_with_no_id_is_refused_as_unacceptable(client):
    """422, not 503: no id means no way to be idempotent, and asking again will not fix it."""
    r = await client.post("/v1/crashes", json=a_crash(id=""), headers=client.h)
    assert r.status == 422
    assert "id" in (await r.json())["reason"]


async def test_an_unknown_kind_is_refused(client):
    r = await client.post("/v1/crashes", json=a_crash(kind="something-new"), headers=client.h)
    assert r.status == 422


async def test_a_report_over_the_size_limit_is_refused_with_the_limit_named(client):
    """MUTATION: drop the `MAX_BODY_BYTES` check.

    Without it the refusal comes from aiohttp's own 1 MiB request cap instead, which gives an empty reason
    and no clue which side is at fault.
    """
    huge = a_crash(call_stack={"blob": "x" * (crashes_mod.MAX_BODY_BYTES + 1000)})
    r = await client.post("/v1/crashes", json=huge, headers=client.h)
    assert r.status == 422
    assert "KB" in (await r.json())["reason"]


async def test_not_json_is_a_400(client):
    r = await client.post("/v1/crashes", data=b"{{{", headers={**client.h, "Content-Type": "application/json"})
    assert r.status == 400


async def test_crash_routes_need_the_token(client):
    """A crash stack names file paths inside the app. It is not public, on localhost or anywhere else."""
    assert (await client.post("/v1/crashes", json=a_crash())).status == 401
    assert (await client.get("/v1/crashes")).status == 401
    assert (await client.get("/v1/crashes/sha256:aaaa")).status == 401


# ---------------------------------------------------------------- the customer's hub is older than the app
async def test_a_field_this_hub_has_never_heard_of_survives(client):
    """MUTATION: have `validate` return only its known keys as the stored body.

    The hub runs on the CUSTOMER's Mac and updates when they update it, so a newer app will post fields this
    hub does not know. Dropping them would silently destroy the only copy of exactly the detail a future
    diagnosis needs.
    """
    await client.post("/v1/crashes", json=a_crash(some_future_field={"nested": [1, 2]}), headers=client.h)
    full = await (await client.get("/v1/crashes/sha256:aaaa", headers=client.h)).json()
    assert full["report"]["some_future_field"] == {"nested": [1, 2]}


# ---------------------------------------------------------------- filtering and health
async def test_the_list_can_be_filtered_to_real_crashes(client):
    await client.post("/v1/crashes", json=a_crash(id="c1", kind="crash"), headers=client.h)
    await client.post("/v1/crashes", json=a_crash(id="h1", kind="hang", hang_duration_ms=4200), headers=client.h)
    only = (await (await client.get("/v1/crashes?kind=crash", headers=client.h)).json())["crashes"]
    assert [c["id"] for c in only] == ["c1"]
    bad = await client.get("/v1/crashes?kind=nonsense", headers=client.h)
    assert bad.status == 400


async def test_health_says_whether_the_app_has_been_crashing(client):
    """MUTATION: remove the `crashes` key from the `/v1/health` literal.

    "Has the app been crashing?" should be answerable in one call. `test_health_contract.py` pins that the key
    exists; this pins that it counts.
    """
    before = (await (await client.get("/v1/health", headers=client.h)).json())["crashes"]
    assert before["total"] == 0 and before["last_received"] is None

    await client.post("/v1/crashes", json=a_crash(id="c1"), headers=client.h)
    await client.post("/v1/crashes", json=a_crash(id="h1", kind="hang"), headers=client.h)

    after = (await (await client.get("/v1/health", headers=client.h)).json())["crashes"]
    assert after["total"] == 2
    assert after["crashes"] == 1, "`crashes` counts real crashes; a hang is not one"
    assert after["last_received"]


# ---------------------------------------------------------------- the store on its own
def test_the_store_drops_the_oldest_past_its_cap(isolated_dirs):
    """MUTATION: delete the eviction DELETE in `store`.

    A phone stuck in a crash loop must not be able to fill the customer's disk. This is the ONE place a report
    is ever discarded, it is the oldest, and it is bounded -- stated plainly because everything else in this
    feature is built not to drop anything.
    """
    store = CrashStore(max_rows=3)
    try:
        for i in range(5):
            store.store(a_crash(id=f"c{i}"))
        held = {c["id"] for c in store.recent(limit=50)}
        assert len(held) == 3
        assert "c4" in held and "c0" not in held, "the newest are kept, the oldest go"
    finally:
        store.close()


def test_a_retried_report_does_not_jump_the_eviction_queue(isolated_dirs):
    """MUTATION: `INSERT OR IGNORE` -> `INSERT OR REPLACE`.

    THIS TEST REPLACES ONE THAT PINNED NOTHING. The first version asserted that gating eviction on "the row
    was new" stops a retry evicting other reports -- and no mutation could make it fail, because eviction
    deletes only rows PAST the cap, so running it on a duplicate deletes nothing at all. The claim was false
    and the test was decoration.

    The REAL hazard is `OR REPLACE`. The phone retries until it gets a 2xx, so an old report can be
    re-delivered at any time. Under `OR REPLACE` the row is deleted and re-inserted, so it takes a NEW `seq`
    and poses as the most recent arrival -- and the next genuinely new crash then evicts something newer than
    it. That loses a crash the hub had already accepted, which is the never-lost rule broken on this side of
    the wire.

    Writing this is also what exposed the ordering defect it now guards: eviction used to order by
    `received_at`, whose resolution is one second, with `id` as the tiebreak -- so which of two
    same-second reports was "oldest" was decided by a content hash. `seq` is the real arrival order.
    """
    store = CrashStore(max_rows=2)
    try:
        store.store(a_crash(id="oldest"))
        store.store(a_crash(id="middle"))
        # Newest first, so the last entry is the oldest arrival.
        assert [c["id"] for c in store.recent(limit=10)] == ["middle", "oldest"]

        # The phone re-delivers the oldest report: its first 2xx was lost in transit.
        _, is_new = store.store(a_crash(id="oldest"))
        assert is_new is False
        assert [c["id"] for c in store.recent(limit=10)] == ["middle", "oldest"], \
            "a retry must not move a report in the arrival order"

        # A genuinely new crash arrives and takes it to three, so exactly one is evicted.
        store.store(a_crash(id="newest"))
        held = [c["id"] for c in store.recent(limit=10)]
        assert held == ["newest", "middle"], \
            f"the re-delivered OLD report should have been the one evicted, got {held}"
    finally:
        store.close()


def test_validate_refuses_a_non_object():
    with pytest.raises(CrashError):
        validate(["not", "an", "object"])


def test_the_watchdog_summary_names_the_watchdog():
    """Watchdog terminations and out-of-memory kills reach us only as COUNTS on MXAppExitMetric -- there is no
    watchdog diagnostic and no call stack for one. They must still read as something, or the one route to
    "iOS killed us for being unresponsive" is a row that says nothing."""
    line = summarise({"kind": "exit_counts", "build": "12",
                      "exit_counts": {"watchdog": 2, "memory_resource_limit": 1}})
    assert "watchdog timeout x2" in line
    assert "out of memory x1" in line
    assert "build 12" in line


def test_an_exit_summary_carries_the_phones_memory_figures():
    """14 `memory pressure` exits arrived with nothing to say how big the app had been. The phone now sends the OS's
    own peak and suspended figures (MiB) and the list line must show them, or the one number that explains the
    kills sits unread in the body. MUTATION: delete the `peak_memory_mb` loop in `summarise`."""
    line = summarise({"kind": "exit_counts", "build": "20", "exit_counts": {"memory_pressure": 14},
                      "peak_memory_mb": 312.0, "suspended_memory_mb": 143})
    assert "memory pressure x14" in line
    assert "peak 312 MB" in line
    assert "suspended 143 MB" in line


def test_a_memory_only_report_with_no_exits_still_reads_as_something():
    """The phone files a report on a heavy day even with no exit counted. It must not read as just `exit_counts`."""
    line = summarise({"kind": "exit_counts", "build": "20", "peak_memory_mb": 450})
    assert "peak 450 MB" in line


def test_a_nonsense_memory_figure_is_left_out_not_printed():
    line = summarise({"kind": "exit_counts", "exit_counts": {"watchdog": 1}, "peak_memory_mb": "lots",
                      "suspended_memory_mb": True})
    assert "MB" not in line


def test_a_hang_summary_reads_in_seconds():
    assert "4.2s" in summarise({"kind": "hang", "hang_duration_ms": 4200})


# ---------------------------------------------------------------- the app's own report of a tap that did nothing
async def test_an_ignored_tap_is_accepted_and_reads_plainly_with_its_steps_kept(client):
    """The camera's X swelled under his finger for seconds and did not close. The app now files an `ignored_tap` report with
    its recent steps. MUTATION: drop "ignored_tap" from KINDS and the post is refused (422)."""
    crumbs = [{"event": "camera.close.tap", "ms": 1000}, {"event": "camera.close.dismiss", "ms": 1001},
              {"event": "camera.close.tap", "ms": 2400}]
    r = await client.post("/v1/crashes", json=a_crash(id="sha256:tap1", kind="ignored_tap", ignored_control="camera.close",
                                                      ignored_for_ms=1400, breadcrumbs=crumbs), headers=client.h)
    assert r.status == 201, await r.text()
    rows = (await (await client.get("/v1/crashes", headers=client.h)).json())["crashes"]
    assert any(row["kind"] == "ignored_tap" and "camera.close ignored for 1.4s" in row["summary"] for row in rows), rows
    full = await (await client.get("/v1/crashes/sha256:tap1", headers=client.h)).json()
    assert full["report"]["breadcrumbs"] == crumbs


def test_an_ignored_tap_with_no_timing_still_says_what_was_ignored():
    assert summarise({"kind": "ignored_tap", "ignored_control": "camera.close", "ignored_for_ms": True}).startswith(
        "camera.close ignored")


# ---------------------------------------------------------------- reading one WITHOUT the hub running
def test_the_cli_lists_reports_without_a_token_or_a_running_hub(isolated_dirs, capsys):
    """MUTATION: delete the `crashes` branch from `__main__.main`.

    THIS IS THE ANSWER TO "where can I read one". The HTTP routes need the phone's bearer token and a hub
    that is up -- and "the hub was down" is a normal thing to be explaining. This reads the SQLite file
    directly, so a crash is readable over SSH when nothing else works.
    """
    from printerpilot_hub.__main__ import main
    store = CrashStore()
    try:
        store.store(a_crash(id="abc123", exception_name="NSInvalidArgumentException"))
    finally:
        store.close()

    assert main(["crashes"]) == 0
    out = capsys.readouterr().out
    assert "NSInvalidArgumentException" in out
    assert "abc123" in out
    assert "iPhone17,1" in out


def test_the_cli_shows_one_report_in_full_including_its_stack(isolated_dirs, capsys):
    from printerpilot_hub.__main__ import main
    store = CrashStore()
    try:
        store.store(a_crash(id="abc123"))
    finally:
        store.close()

    assert main(["crashes", "--id", "abc123"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["report"]["signal"] == 11
    assert body["report"]["call_stack"] == {"callStacks": [{"callStackRootFrames": []}]}


def test_the_cli_says_plainly_when_there_is_nothing_rather_than_printing_an_empty_list(isolated_dirs, capsys):
    """A bare `[]` reads as "the feature is broken". An empty hub is the normal, happy case."""
    from printerpilot_hub.__main__ import main
    assert main(["crashes"]) == 0
    assert "No crash reports" in capsys.readouterr().out


def test_the_cli_fails_on_an_id_it_does_not_have(isolated_dirs, capsys):
    from printerpilot_hub.__main__ import main
    assert main(["crashes", "--id", "nope"]) == 1
