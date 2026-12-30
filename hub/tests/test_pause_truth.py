"""A pause record the user can believe: WHY it paused is recorded only when known, and a pause that spans a time the hub could
not see the printer says so. Also: the history LIST takes its pause count from the same place the detail does.

The reason was stored nowhere before this. Measured on the live ledger: 3 of 67 pauses had a printer message near their
start (all Bambu AMS faults), 0 of 67 had a hub pause command, so for most records the truthful answer is "not recorded",
and that case is tested as hard as the other two.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from printerpilot_hub import ledger as ledger_mod
from printerpilot_hub import pause_join
from printerpilot_hub.recorder import Recorder, new_printer_words

from test_ledger import Sim, lg, T0  # noqa: F401  (fixtures)

E0 = T0.timestamp()
MSG = "extruder[1]: state: preload_fail, error: residual_filament!"


def pause(lg, a, at, ended=None, *, said=None, layer=10):
    lg.sync_pause(a, True, at_epoch=E0 + at, layer=layer, printer_said=said)
    if ended is not None:
        lg.sync_pause(a, False, at_epoch=E0 + ended, layer=layer)


def log_of(lg, a):
    return lg.attempt(a)["pause_log"]


# ---------------- WHY: the printer's own words ----------------
def test_the_printers_words_are_recorded_verbatim_with_their_source(lg):
    """MUTATION: drop the `printer_said` branch in `_why_paused` and this goes red."""
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100, 400, said=MSG)
    [p] = log_of(lg, a)
    assert (p["why"], p["said"]) == ("printer", MSG)


def test_a_pause_with_no_words_and_no_command_records_no_reason(lg):
    """The common case. MUTATION: make `_why_paused` fall back to a default and this goes red."""
    a = lg.start_attempt("a1", started_at=T0)
    pause(lg, a, 100, 400)
    [p] = log_of(lg, a)
    assert (p["why"], p["said"]) == (None, None)


def test_words_arriving_long_after_the_pause_began_are_not_its_reason(lg):
    """MUTATION: remove the `WHY_WINDOW_S` test and the late message is attached."""
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100)
    lg.sync_pause(a, True, at_epoch=E0 + 100 + ledger_mod.WHY_WINDOW_S + 1, layer=10, printer_said=MSG)
    lg.sync_pause(a, False, at_epoch=E0 + 500, layer=10)
    assert log_of(lg, a)[0]["why"] is None


def test_words_arriving_a_moment_after_the_pause_began_still_count(lg):
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100)
    lg.sync_pause(a, True, at_epoch=E0 + 105, layer=10, printer_said=MSG)
    lg.sync_pause(a, False, at_epoch=E0 + 500, layer=10)
    assert log_of(lg, a)[0]["said"] == MSG


def test_a_reason_once_recorded_is_not_overwritten_by_a_later_message(lg):
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100, said=MSG)
    lg.sync_pause(a, True, at_epoch=E0 + 110, layer=10, printer_said="something else")
    lg.sync_pause(a, False, at_epoch=E0 + 500, layer=10)
    assert log_of(lg, a)[0]["said"] == MSG


# ---------------- WHY: the hub's own pause command ----------------
def _cmd(lg, a, action, result, at):
    saved = ledger_mod.now_iso
    ledger_mod.now_iso = lambda: ledger_mod._epoch_iso(E0 + at)
    try:
        lg.record_command(a, action, {}, None, "printing", result)
    finally:
        ledger_mod.now_iso = saved


def test_a_pause_this_hub_sent_is_recorded_as_from_the_hub(lg):
    """MUTATION: drop the commands lookup in `_why_paused` and this goes red."""
    a = lg.start_attempt("u1", started_at=T0)
    _cmd(lg, a, "pause", "sent (200)", 99)
    pause(lg, a, 100, 400)
    [p] = log_of(lg, a)
    assert (p["why"], p["said"]) == ("hub", None)


def test_a_command_written_just_after_the_tick_that_saw_the_pause_still_counts(lg):
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100)
    _cmd(lg, a, "pause", "sent (200)", 103)
    lg.sync_pause(a, True, at_epoch=E0 + 104, layer=10)
    lg.sync_pause(a, False, at_epoch=E0 + 400, layer=10)
    assert log_of(lg, a)[0]["why"] == "hub"


@pytest.mark.parametrize("action,result,at", [
    ("resume", "sent (200)", 99),              # a different command
    ("pause", "failed_offline (502)", 99),     # it never reached the printer
    ("pause", "blocked_state_mismatch (409)", 99),
    ("pause", "sent (200)", 99 - 400),         # an hour-ish earlier: a different pause
])
def test_a_command_that_is_not_this_pause_explains_nothing(lg, action, result, at):
    """MUTATION: drop the `action='pause'` or the `sent%` filter, or widen the window, and a row here goes red."""
    a = lg.start_attempt("u1", started_at=T0)
    _cmd(lg, a, action, result, at)
    pause(lg, a, 100, 400)
    assert log_of(lg, a)[0]["why"] is None


# ---------------- the freshness rule in the recorder ----------------
def test_only_words_new_since_the_last_tick_are_the_printers_comment_on_this_pause():
    """MUTATION: drop the `not in before` test and a message that was already on screen is blamed."""
    alerts = [{"id": "print-message", "text": MSG}]
    assert new_printer_words(alerts, []) == (MSG, ["print-message"])
    assert new_printer_words(alerts, ["print-message"]) == (None, ["print-message"])


def test_only_the_printers_own_alert_families_count():
    """The hub's own alerts (a stalled camera, a filament estimate) are not the printer's reason."""
    alerts = [{"id": "camera-stalled", "text": "no picture"}, {"id": "low-filament", "text": "spool low"},
              {"id": "hms-0300_0001", "text": "Serious problem: AMS lite slot 3 filament may be tangled or stuck."}]
    words, ids = new_printer_words(alerts, [])
    assert words == "Serious problem: AMS lite slot 3 filament may be tangled or stuck." and ids == ["hms-0300_0001"]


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


async def _print_then_pause(sim, rec, *, before, at_pause):
    sim.p.update(state="printing", job={"file": "a.gcode", "layer": 5}, alerts=before)
    await rec.tick()
    sim.t += 10
    await rec.tick()
    sim.t += 10
    sim.p.update(state="paused", alerts=at_pause)
    await rec.tick()
    sim.t += 30
    sim.p.update(state="printing", alerts=at_pause)
    await rec.tick()


async def test_end_to_end_a_message_that_arrives_with_the_pause_is_recorded(sim_rec, lg):
    """MUTATION: pass `printer_said=None` at the recorder's `sync_pause` call and this goes red."""
    sim, rec = sim_rec
    await _print_then_pause(sim, rec, before=[], at_pause=[{"id": "print-message", "level": "info", "text": MSG}])
    [a] = lg.attempts()
    assert a["pauses"] == 1 and a["pause_log"][0]["said"] == MSG


async def test_end_to_end_a_message_already_showing_before_the_pause_is_not_blamed(sim_rec, lg):
    """MUTATION: pass the previous tick's ids as empty and this goes red."""
    sim, rec = sim_rec
    old = [{"id": "print-message", "level": "info", "text": "Filament loaded"}]
    await _print_then_pause(sim, rec, before=old, at_pause=old)
    [a] = lg.attempts()
    assert a["pauses"] == 1 and a["pause_log"][0]["why"] is None


async def test_end_to_end_a_pause_with_no_message_says_nothing(sim_rec, lg):
    sim, rec = sim_rec
    await _print_then_pause(sim, rec, before=[], at_pause=[])
    [a] = lg.attempts()
    assert a["pause_log"][0]["why"] is None and a["pause_log"][0]["said"] is None


# ---------------- the blind spot ----------------
def test_a_pause_that_ran_through_a_hub_outage_is_marked_and_says_how_much(lg):
    """MUTATION: drop the `BLIND_KINDS` overlap and `paused_unwatched_s` stays 0."""
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 1000, 11000)                               # 10,000 s paused
    lg.note_unreachable(a, E0 + 3000, E0 + 6000)            # 3,000 s of that unseen
    r = lg.attempt(a)
    assert r["paused_s"] == 10000 and r["paused_unwatched_s"] == 3000 and r["paused_has_blind_spot"] is True
    assert r["pause_log"][0]["unwatched_s"] == 3000


def test_a_few_seconds_of_wifi_in_a_day_long_pause_do_not_cast_doubt_on_it(lg):
    """The real 31.9 h SV08 pause had ~4 minutes of unreachable spells in it. MUTATION: set BLIND_MIN_SHARE to 0
    and this goes red; set BLIND_MIN_S to 0 and the next test goes red."""
    a = lg.start_attempt("sv08", started_at=T0)
    pause(lg, a, 0, 114_800)
    for k in range(8):
        lg.note_unreachable(a, E0 + 1000 + k * 10000, E0 + 1000 + k * 10000 + 30)
    r = lg.attempt(a)
    assert r["paused_unwatched_s"] == 240 and r["paused_has_blind_spot"] is False


def test_a_big_share_of_a_short_pause_unseen_is_flagged_even_if_the_minutes_are_few(lg):
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100, 400)
    lg.note_unreachable(a, E0 + 150, E0 + 300)
    assert lg.attempt(a)["paused_has_blind_spot"] is True


def test_twenty_seconds_unseen_is_not_worth_a_caveat_however_short_the_pause(lg):
    """MUTATION: set BLIND_MIN_S to 0 and a 20% share of a 100 s pause (20 s) is flagged."""
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100, 200)
    lg.note_unreachable(a, E0 + 120, E0 + 140)
    r = lg.attempt(a)
    assert r["paused_unwatched_s"] == 20 and r["paused_has_blind_spot"] is False


def test_overlapping_gaps_are_counted_once(lg):
    """MUTATION: replace the union with a plain sum and this reads 400."""
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100, 1000)
    lg.note_unreachable(a, E0 + 200, E0 + 400)
    lg.note_unreachable(a, E0 + 300, E0 + 500)
    assert lg.attempt(a)["paused_unwatched_s"] == 300


def test_a_gap_outside_the_pause_is_not_counted(lg):
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100, 400)
    lg.note_unreachable(a, E0 + 500, E0 + 900)
    lg.note_unreachable(a, E0 + 10, E0 + 60)
    r = lg.attempt(a)
    assert r["paused_unwatched_s"] == 0 and r["paused_has_blind_spot"] is False


def test_the_total_is_still_the_hubs_own_sum_and_the_count_is_unchanged(lg):
    """Nothing about the existing numbers moved: only the new fields were added."""
    a = lg.start_attempt("u1", started_at=T0)
    pause(lg, a, 100, 400)
    pause(lg, a, 700, 1000)
    r = lg.attempt(a)
    assert (r["pauses"], r["paused_s"], len(r["pause_log"])) == (2, 600, 2)


# ---------------- the list takes the hub's count ----------------
def _print(pid="rec-1", started="2026-10-02T12:00:00Z", ended="2026-10-02T14:00:00Z"):
    return {"print_id": pid, "started_at": started, "ended_at": ended, "segments": [{"job_id": pid}]}


def test_the_list_carries_the_ledgers_count_not_the_recordings(lg):
    """MUTATION: skip `attach_pauses` in server.list_prints and the print has no `pauses` key."""
    a = lg.start_attempt("u1", started_at=T0 + timedelta(seconds=1))
    pause(lg, a, 100, 400)
    pause(lg, a, 700, 1000)
    got = pause_join.attach_pauses([_print()], lg.attempts("u1", 50), E0 + 9999)
    assert (got[0]["pauses"], got[0]["paused_s"]) == (2, 600)


def test_a_print_the_ledger_has_no_certain_match_for_gets_no_pause_fields(lg):
    a = lg.start_attempt("u1", started_at=T0 + timedelta(hours=5))      # after this print ended
    pause(lg, a, 100, 400)
    got = pause_join.attach_pauses([_print()], lg.attempts("u1", 50), E0 + 99999)
    assert "pauses" not in got[0]


def test_an_attempt_with_no_pause_events_says_zero_not_nothing(lg):
    lg.start_attempt("u1", started_at=T0 + timedelta(seconds=1))
    got = pause_join.attach_pauses([_print()], lg.attempts("u1", 50), E0 + 9999)
    assert got[0]["pauses"] == 0


def test_the_next_prints_attempt_is_not_claimed(lg):
    a = lg.start_attempt("u1", started_at=T0 + timedelta(hours=2))      # starts the moment this print ends
    pause(lg, a, 100, 400)
    got = pause_join.attach_pauses([_print()], lg.attempts("u1", 50), E0 + 99999)
    assert "pauses" not in got[0]


def test_an_attempt_that_names_its_recording_belongs_to_that_print_only(lg):
    a = lg.start_attempt("u1", started_at=T0 + timedelta(seconds=1))
    pause(lg, a, 100, 400)
    lg.finish_attempt(a, "success", ended_at=T0 + timedelta(hours=1), recording_id="other-rec")
    got = pause_join.attach_pauses([_print()], lg.attempts("u1", 50), E0 + 9999)
    assert "pauses" not in got[0]


# ---------------- over HTTP: the route the clients actually call ----------------
@pytest.fixture
async def http(isolated_dirs, lg):
    import time
    from aiohttp.test_utils import TestClient, TestServer
    from printerpilot_hub.audit import AuditLog
    from printerpilot_hub.auth import TokenStore
    from printerpilot_hub.camera import CameraHub
    from printerpilot_hub.credentials import MemoryStore
    from printerpilot_hub.executor import Executor
    from printerpilot_hub.manager import Manager
    from printerpilot_hub.recorder import RecordingStore
    from printerpilot_hub.server import Context, build_app
    from fakes import FakeDriver, ManagedFake
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    mgr.entries["u1"] = {"id": "u1", "name": "U1", "colour": "#fff", "family": "moonraker", "host": "fake.local",
                         "brand": "", "model": "", "shape": "corexy_enclosed"}
    mgr.drivers["u1"] = FakeDriver("u1", "printing")
    mgr.connected.add("u1")
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog(), ledger=lg),
                  cameras=CameraHub(mgr.driver_for_camera), store=store, tokens=TokenStore(), started=time.time(),
                  ledger=lg)
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.h = {"Authorization": f"Bearer {ctx.tokens.create('t')}"}
    client.store = store
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()


async def test_the_prints_route_and_the_ledger_route_give_one_count(http, lg):
    """The list and the detail must not be able to disagree. MUTATION: delete the `attach_pauses` call in
    `server.list_prints` and `pauses` is missing from the print."""
    job = http.store.start_job("u1", None, "x.gcode", T0)
    http.store.end_job(job, "complete", T0 + timedelta(hours=1))
    a = lg.start_attempt("u1", started_at=T0 + timedelta(seconds=1))
    pause(lg, a, 100, 400)
    pause(lg, a, 700, 1000)
    pause(lg, a, 1300, 1400)
    prints = await (await http.get("/v1/printers/u1/prints", headers=http.h)).json()
    attempts = await (await http.get("/v1/ledger/attempts?printer_id=u1", headers=http.h)).json()
    assert len(prints) == 1 and len(attempts) == 1
    assert (prints[0]["pauses"], prints[0]["paused_s"]) == (attempts[0]["pauses"], attempts[0]["paused_s"]) == (3, 700)


async def test_a_ledger_that_is_down_leaves_the_list_working_without_pause_fields(http, lg, monkeypatch):
    job = http.store.start_job("u1", None, "x.gcode", T0)
    http.store.end_job(job, "complete", T0 + timedelta(hours=1))

    def boom(*a, **k):
        raise ledger_mod.LedgerError("down")
    monkeypatch.setattr(lg, "attempts", boom)
    r = await http.get("/v1/printers/u1/prints", headers=http.h)
    rows = await r.json()
    assert r.status == 200 and len(rows) == 1 and "pauses" not in rows[0]
