"""Hub rules added with the redesign, and the user's three button decisions of the same day.

  1a. Load filament passes unasked ONLY while paused for a run-out (executor.runout_load).
  3b. The queue never skips past a stuck job (print_queue.stuck_reasons / ready_prompts / blocked_reasons).
  Model-page state is kept on the hub per model (model_pages.py).
  Chat job cards report the five stages truthfully (claude_tab.owlka_tasks.job_cards) and Send again re-asks the SAME request.
  One card's Dismiss clears that alert only (state.clear_alerts only_id).

Each test names the MUTATION that makes it fail. Nothing here talks to a printer: drivers are fakes.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from printerpilot_hub.audit import AuditLog
from printerpilot_hub.executor import Executor, runout_load
from printerpilot_hub.model_pages import KEEP_S, ModelPageError, ModelPages
from printerpilot_hub.print_queue import blocked_reasons, ready_prompts, stuck_reasons

from fakes import FakeDriver

LOAD = "LOAD_FILAMENT TOOL=1"


# ---------------------------------------------------------------------------------------------------- 1a
@pytest.fixture
def ex_env():
    drivers = {"sv08-max": FakeDriver("sv08-max", "paused")}
    kinds = {"sv08-max": "runout"}
    ex = Executor(lambda pid: drivers.get(pid), AuditLog(), pause_kind=lambda pid: kinds.get(pid))
    return ex, drivers, kinds


async def _gcode(ex, line, expect="paused"):
    return await ex.execute("sv08-max", {"action": "gcode", "args": {"line": line}, "expect_state": expect})


async def test_load_passes_unasked_while_paused_for_a_runout(ex_env):
    """MUTATION: drop the `runout_load` branch in `Executor.execute` -> 428 card."""
    ex, drivers, _ = ex_env
    r = await _gcode(ex, LOAD)
    assert r.status == 200, r.body
    assert drivers["sv08-max"].sent == [("gcode", {"line": LOAD})]


@pytest.mark.parametrize("line", ["LOAD_FILAMENT", "LOAD_FILAMENT TOOL=2", "load_filament tool=0"])
async def test_the_generic_load_macro_passes_too(ex_env, line):
    ex, _drivers, _ = ex_env
    assert (await _gcode(ex, line)).status == 200


async def test_load_still_cards_for_any_other_pause(ex_env):
    """MUTATION: ignore `pause_kind` in `runout_load`."""
    ex, drivers, kinds = ex_env
    kinds["sv08-max"] = "app"
    r = await _gcode(ex, LOAD)
    assert r.status == 428 and drivers["sv08-max"].sent == []
    kinds["sv08-max"] = None
    assert (await _gcode(ex, LOAD)).status == 428


async def test_load_still_cards_while_printing(ex_env):
    """MUTATION: drop the `state != "paused"` test in `runout_load`."""
    ex, drivers, _ = ex_env
    drivers["sv08-max"].state = "printing"
    r = await _gcode(ex, LOAD, expect="printing")
    assert r.status == 428 and drivers["sv08-max"].sent == []


@pytest.mark.parametrize("line", [
    "UNLOAD_FILAMENT TOOL=1",                               # a retract is NOT covered by 1a
    "LOAD_FILAMENT TOOL=1 EXTRA=1",                         # an extra parameter
    "LOAD_FILAMENT TOOL=1\nG28",                            # a second line
    "FORCE_MOVE STEPPER='extruder_stepper ex1' DISTANCE=-700 VELOCITY=40 ACCEL=500",
    "FIRMWARE_RESTART",
])
async def test_nothing_but_a_load_is_lifted(ex_env, line):
    """MUTATION: match with `re.match` instead of `fullmatch`, or widen the forms."""
    ex, drivers, _ = ex_env
    r = await _gcode(ex, line)
    assert r.status in (422, 428), (line, r.status, r.body)
    assert drivers["sv08-max"].sent == []


def test_runout_load_is_pure_and_narrow():
    assert runout_load([LOAD], "paused", "runout")
    assert runout_load([LOAD, "LOAD_FILAMENT TOOL=3"], "paused", "filament_change")
    assert not runout_load([], "paused", "runout")
    assert not runout_load([LOAD], "paused", "clog")
    assert not runout_load([LOAD], "idle", "runout")


async def test_the_bed_floor_still_runs_first_in_a_runout_pause(ex_env):
    """The 50 C floor is untouched: a cold bed line is refused whatever the pause."""
    ex, drivers, _ = ex_env
    r = await _gcode(ex, "M140 S35")
    assert r.status == 422 and r.body["error"] == "bed_floor" and drivers["sv08-max"].sent == []


# ---------------------------------------------------------------------------------------------------- 3b
SV = {"id": "sv", "name": "SV08 Max", "brand": "Sovol", "model": "SV08 Max", "online": True, "state": "idle",
      "capabilities": ["status", "start"]}
Q = [{"id": "svq", "name": "SV08 Max", "printers": ["sv"]}]


def job(eid, **kw):
    return {"id": eid, "name": eid.title(), "kind": "file", "queue_id": "svq",
            "prepared_for": {"printer_id": "sv", "brand": "Sovol", "model": "SV08 Max"}, **kw}


def test_a_refused_job_holds_its_queue_and_nothing_behind_it_is_offered():
    """The user 3b. MUTATION: drop the `first_stuck` slice in `ready_prompts` -> "Second" is offered."""
    entries = [job("first", problem={"reason": "This file's bed is only 35°.", "fix": "Prepare it again"}),
               job("second")]
    stuck = stuck_reasons(entries, [SV], Q)
    assert set(stuck) == {"first"}
    assert ready_prompts(entries, [SV], queues=Q, stuck=stuck) == []
    why = blocked_reasons(entries, [SV], [], queues=Q, stuck=stuck)
    assert why["first"] == "This file's bed is only 35°."
    assert why["second"].startswith("Waiting: First is ahead of it and can't start.")


def test_a_cold_bed_file_is_stuck_with_prepare_again_before_anyone_presses_start():
    entries = [job("cold"), job("next")]
    stuck = stuck_reasons(entries, [SV], Q, cold={"cold": ("Can't start: this file's bed is only 35°.",
                                                              "Prepare it again at 50° or more.")})
    assert stuck["cold"]["fix_action"] == "prepare_again"
    assert ready_prompts(entries, [SV], queues=Q, stuck=stuck) == []


def test_once_the_stuck_job_is_removed_the_queue_moves_on():
    entries = [job("second")]
    stuck = stuck_reasons(entries, [SV], Q)
    assert [r["entry_id"] for r in ready_prompts(entries, [SV], queues=Q, stuck=stuck)] == ["second"]


def test_jobs_ahead_of_a_stuck_job_are_still_offered():
    entries = [job("ok"), job("bad", problem={"reason": "No room on the printer.", "fix": ""}), job("after")]
    stuck = stuck_reasons(entries, [SV], Q)
    assert [r["entry_id"] for r in ready_prompts(entries, [SV], queues=Q, stuck=stuck)] == ["ok"]


def test_a_job_no_printer_can_take_is_stuck_with_prepare_again():
    entries = [job("u1file", prepared_for={"printer_id": "u1", "brand": "Snapmaker", "model": "U1"}), job("b")]
    stuck = stuck_reasons(entries, [SV], Q)
    assert stuck["u1file"]["fix_action"] == "prepare_again"
    assert ready_prompts(entries, [SV], queues=Q, stuck=stuck) == []


# ---------------------------------------------------------------------------------------------------- model pages
def test_model_page_round_trip_and_seven_day_forgetting(tmp_path):
    """MUTATION: drop the KEEP_S check in `ModelPages.get`."""
    t = [1000.0]
    mp = ModelPages(tmp_path, clock=lambda: t[0])
    assert mp.get("lib:dragon") is None
    st = {"step": "settings", "printer_id": "sv", "confirmed": {"printer_id": "sv", "colours": ["#fff", "#800080"]}}
    mp.put("lib:dragon", st)
    assert mp.get("lib:dragon")["state"] == st
    t[0] += KEEP_S + 1
    assert mp.get("lib:dragon") is None


def test_model_page_refuses_nonsense(tmp_path):
    mp = ModelPages(tmp_path)
    with pytest.raises(ModelPageError):
        mp.put("k", {"step": "slice-it-now"})
    with pytest.raises(ModelPageError):
        mp.put("k", ["not", "an", "object"])
    with pytest.raises(ModelPageError):
        mp.put("k", {"blob": "x" * 70_000})
    with pytest.raises(ModelPageError):
        mp.put("", {})


# ---------------------------------------------------------------------------------------------------- one card's dismiss
def test_clearing_one_alert_leaves_the_others(tmp_path):
    """MUTATION: ignore `only_id` in `HubState.clear_alerts` -> both alerts go."""
    from printerpilot_hub.state import HubState
    st = HubState(tmp_path / "s.json")
    live = [{"id": "plate-empty", "at": "2026-11-15T21:00:00Z", "level": "error", "text": "Plate empty"},
            {"id": "hms-1", "at": "2026-11-15T21:00:00Z", "level": "warn", "text": "Jam"}]
    job = {"file": "a.gcode", "started_at": "2026-11-15T20:00:00Z"}
    st.merge_alerts("p", live, printer_state="printing", job=job)
    n = st.clear_alerts("p", live, job=job, scope="live", only_id="plate-empty")
    assert n == 1
    left = st.merge_alerts("p", live, printer_state="printing", job=job)
    assert [a["id"] for a in left] == ["hms-1"]


# ---------------------------------------------------------------------------------------------------- job cards
def test_job_cards_follow_the_five_stages_truthfully(tmp_path):
    from claude_tab import owlka_tasks as T
    d = tmp_path
    body = T.task_body("Make the camera bigger", [], app="printerpilot", thread_id="t1", asker="Alex", cwd=None)
    T.record_task(d, "task-abc", body)
    now = time.time()
    c = T.job_cards(d, now=now)[0]
    assert c["stage"] == "sent" and not c["stalled"] and c["title"] == "Make the camera bigger"
    rec_path = Path(d) / T.TASKS / "task-abc.json"
    import json
    rec = json.loads(rec_path.read_text())
    T._note_stage(rec, "picked_up", now)
    T._note_stage(rec, "working", now)
    rec_path.write_text(json.dumps(rec))
    assert T.job_cards(d, now=now)[0]["stage"] == "working"
    assert T.job_cards(d, cards_waiting=True, now=now)[0]["stage"] == "waiting_for_you"
    T._note_stage(rec, "done", now)
    rec_path.write_text(json.dumps(rec))
    assert T.job_cards(d, cards_waiting=True, now=now)[0]["stage"] == "done"


def test_a_job_stuck_at_sent_for_30_minutes_offers_send_again(tmp_path):
    """MUTATION: drop STALL_S from `job_cards`."""
    from claude_tab import owlka_tasks as T
    T.record_task(tmp_path, "task-x", T.task_body("x", [], app="printerpilot", thread_id="t", asker="Alex", cwd=None))
    c = T.job_cards(tmp_path, now=time.time() + T.STALL_S + 5)[0]
    assert c["stalled"] and c["resend"] and "Send it again" in c["line"]


def test_send_again_re_posts_the_same_request(tmp_path):
    """Section 7: "Send again asks about the same request; it does not create a second one"."""
    from claude_tab import owlka_tasks as T
    body = T.task_body("x", [], app="printerpilot", thread_id="t", asker="Alex", cwd=None, request_id="h-1-aa")
    T.record_task(tmp_path, "task-x", body)
    posted = []

    class Fake:
        def _call(self, method, path, b=None):
            posted.append(b)
            return 200, {"ok": True, "task_id": "task-x", "created": False}

    assert T.resend(tmp_path, "task-x", Fake()) == "sent"
    assert posted[0]["origin"]["request_id"] == "h-1-aa"
    assert T.resend(tmp_path, "task-nope", Fake()) == "unknown"


# ---------------------------------------------------------------------------------------------------- push buttons
def test_push_categories_carry_the_cards_buttons():
    """Section 3: the notification carries the card's buttons. MUTATION: return PP_PRINTER for everything."""
    from printerpilot_hub.print_notices import PUSH_CATEGORIES, category_for
    assert category_for({"state": "paused", "pause_reason": {"kind": "runout"}}, "print_paused") == "PP_RUNOUT"
    assert category_for({"state": "paused", "pause_reason": {"kind": "app"}}, "print_paused") == "PP_PAUSED"
    assert category_for({"state": "printing"}, "print_error", "plate-empty") == "PP_PLATE_EMPTY"
    assert category_for({"state": "complete"}, "print_complete") == "PP_PRINTER"
    assert set(PUSH_CATEGORIES) == {"PP_RUNOUT", "PP_PAUSED", "PP_PLATE_EMPTY", "PP_PRINTER"}


def test_push_payload_names_the_category():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "appserver"))
    import apns
    p = apns.alert_payload("t", "b", category="PP_RUNOUT", data={"printerId": "x"})
    assert p["aps"]["category"] == "PP_RUNOUT" and p["printerId"] == "x"


def test_undo_its_fine_shows_the_alert_again_while_the_printer_still_reports_it(tmp_path):
    """Section 3: "It's fine" keeps Undo. MUTATION: make `restore_alert` return without touching `suppressed`."""
    from printerpilot_hub.state import HubState
    st = HubState(tmp_path / "s.json")
    live = [{"id": "plate-empty", "at": "2026-11-15T21:00:00Z", "level": "error", "text": "Plate empty"}]
    job = {"file": "a.gcode", "started_at": "2026-11-15T20:00:00Z"}
    st.merge_alerts("p", live, printer_state="printing", job=job)
    st.clear_alerts("p", live, job=job, scope="live", only_id="plate-empty")
    assert st.merge_alerts("p", live, printer_state="printing", job=job) == []
    assert st.restore_alert("p", "plate-empty") is True
    assert [a["id"] for a in st.merge_alerts("p", live, printer_state="printing", job=job)] == ["plate-empty"]
    assert st.restore_alert("p", "plate-empty") is False


def test_a_refused_job_offers_try_again_so_a_transient_failure_never_freezes_the_queue():
    """Independent review: a dropped connection used to leave only Remove. MUTATION: fix_action "remove"."""
    entries = [job("first", problem={"reason": "The upload to SV08 Max was interrupted.", "fix": "Try again."}), job("b")]
    stuck = stuck_reasons(entries, [SV], Q)
    assert stuck["first"]["fix_action"] == "retry"


def test_a_stale_pause_reason_never_lifts_a_card(monkeypatch):
    """MUTATION: drop the age check in `Manager.pause_kind`."""
    from printerpilot_hub import manager as M
    m = M.Manager.__new__(M.Manager)
    m._pause_kinds = {"p": ("runout", 100.0)}
    monkeypatch.setattr(M.time, "monotonic", lambda: 110.0)
    assert m.pause_kind("p") == "runout"
    monkeypatch.setattr(M.time, "monotonic", lambda: 100.0 + M.Manager.PAUSE_KIND_MAX_AGE_S + 1)
    assert m.pause_kind("p") is None


# ---------------------------------------- the stuck hand-off card (an answered hand-off sat at "Sent")
def _task_file(d, tid, **extra):
    import json
    from claude_tab import owlka_tasks as T
    body = T.task_body("Fix speed on the A1", [], app="printerpilot", thread_id="t", asker="Alex", cwd=None)
    T.record_task(d, tid, body)
    p = Path(d) / T.TASKS / f"{tid}.json"
    rec = json.loads(p.read_text())
    rec.update(extra)
    p.write_text(json.dumps(rec))
    return p


def test_an_answered_hand_off_with_no_stage_times_shows_done_not_sent(tmp_path):
    """The real record: done, two reports said, NO stage_at (written before stages were tracked). It showed 'Sent 210 h so far'.
    MUTATION: drop the `rec.get("done")` branch in `job_cards` -> stage is 'sent' and stalled; red."""
    from claude_tab import owlka_tasks as T
    _task_file(tmp_path, "task-old", done=True, said=["001", "002"])
    c = T.job_cards(tmp_path, now=time.time() + 3600)[0]
    assert c["stage"] == "done" and not c["stalled"] and not c["resend"]


def test_a_finished_hand_off_leaves_the_chat_after_a_day_but_an_unfinished_one_never_does(tmp_path):
    """MUTATION: remove the DONE_CARD_S `continue` -> the finished card stays; or apply it to every card -> the stuck one goes."""
    from claude_tab import owlka_tasks as T
    t0 = time.time()
    _task_file(tmp_path, "task-fin", done=True, done_at=t0)
    _task_file(tmp_path, "task-stuck")
    later = t0 + T.DONE_CARD_S + 60
    assert [c["id"] for c in T.job_cards(tmp_path, now=t0 + 60)] == ["task-fin", "task-stuck"]
    assert [c["id"] for c in T.job_cards(tmp_path, now=later)] == ["task-stuck"]


def test_an_old_unanswered_hand_off_says_plainly_what_happened(tmp_path):
    from claude_tab import owlka_tasks as T
    _task_file(tmp_path, "task-stuck")
    c = T.job_cards(tmp_path, now=time.time() + 9 * 86400)[0]
    assert c["stalled"] and c["resend"] and "never picked it up" in c["line"] and "days" in c["line"]


def test_a_task_owlka_forgot_is_said_as_gone_not_left_at_sent(tmp_path):
    """MUTATION: drop `gone` from `job_cards` -> the line reads 'Nothing has picked this up' and the task looks live."""
    from claude_tab import owlka_tasks as T
    _task_file(tmp_path, "task-gone", done=True, gone=True, done_at=time.time())
    c = T.job_cards(tmp_path, now=time.time() + 60)[0]
    assert c["stage"] == "sent" and c["stalled"] and "no longer has this task" in c["line"]


def test_the_watch_records_when_it_finished_and_that_a_task_is_gone(tmp_path):
    """The round writes `done_at` on a final report and `gone` when Owlka has no such task."""
    import json
    from claude_tab import owlka_cards as O, owlka_tasks as T

    class Gone:
        def _call(self, method, path, body=None):
            return 404, {}

    said = []
    act = O.Actions(say=lambda text, p: said.append(text), resume=lambda t: True, resume_running=lambda: False)
    _task_file(tmp_path, "task-g")
    T.round_for(tmp_path, Gone(), act)
    rec = json.loads((Path(tmp_path) / T.TASKS / "task-g.json").read_text())
    assert rec["done"] and rec["gone"] and rec["done_at"] and "no longer has this task" in said[0]
