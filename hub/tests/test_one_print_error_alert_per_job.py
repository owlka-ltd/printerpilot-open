"""ONE `print_error` alert per job, and a recovery OUTCOME is a different message.

the user restarted the U1 while CORE_knobbly_ball_30m.gcode sat paused on a filament runout. The hub sent its urgent "shut down" push
at 22:17:35, then its own reheat gave up and it sent a follow-up `print_error` at 22:18:36: two identical "error" pushes on his
phone for one event. These tests drive the real PrintNotices with a fake sender.

MUTATION for every test: make `_claim_error` always return a claim (never None) and the "once" tests go red;
make it always return None and the new-job test goes red; route `announce_note` through `_claim_error` or send it as
`print_error` again and the recovery tests go red.
"""
from __future__ import annotations

from printerpilot_hub.print_notices import PrintNotices
from printerpilot_hub.state import HubState

from test_push import FakeTransport, sender

JOB = {"file": "CORE_knobbly_ball_30m.gcode", "started_at": "2025-02-15T21:31:00Z"}
INC = {"printer": "snapmaker-u1", "title": "Snapmaker U1 shut down mid-print, the bed is cooling", "body": "b"}


def _rig(tmp_path):
    state = HubState(path=tmp_path / "hub_state.json")
    state.register_device("a" * 64, "com.owlkaltd.printerpilot")
    s, t = sender(state, transport=FakeTransport())
    return PrintNotices(state, s), t


def _p(job=JOB, state="error"):
    return {"id": "snapmaker-u1", "name": "Snapmaker U1", "state": state, "job": job}


def _bodies(t):
    return [(c["payload"]["aps"]["alert"]["title"], c["payload"]["aps"]["alert"]["body"]) for c in t.calls]


async def test_two_identical_rereports_of_the_shutdown_are_one_push(tmp_path):
    n, t = _rig(tmp_path)
    assert await n.announce_shutdown(_p(), INC) is True
    assert await n.announce_shutdown(_p(), INC) is True        # the same job reported again after a reconnect
    assert len(t.calls) == 1


async def test_shutdown_then_failed_recovery_is_two_pushes_with_different_words(tmp_path):
    n, t = _rig(tmp_path)
    await n.announce_shutdown(_p(), INC)
    fail = ("Snapmaker U1 could not be restarted automatically",
            "PrinterPilot tried to restart it and could not. The bed is cooling, so check it.")
    assert await n.announce_note(_p(), *fail) is True
    got = _bodies(t)
    assert len(got) == 2 and got[0] != got[1]
    assert "bed is cooling, so check it" in got[1][1]
    assert t.calls[0]["payload"]["event"] == "print_error" and t.calls[1]["payload"]["event"] == "printer_recovery"


async def test_a_recovery_note_is_sent_even_when_no_shutdown_push_came_first_and_even_twice_for_different_outcomes(tmp_path):
    n, t = _rig(tmp_path)
    await n.announce_note(_p(), "U1 restarted itself, the bed is back at 55 C", "Nothing has moved.")
    await n.announce_note(_p(), "U1 could not be restarted automatically", "The bed is cooling, so check it.")
    assert len(t.calls) == 2


async def test_the_print_errors_switch_still_mutes_a_recovery_note(tmp_path):
    n, t = _rig(tmp_path)
    n.state.set_prefs({"events": {"print_error": False}})
    assert not n.state.push_allowed("printer_recovery")
    await n.announce_note(_p(), "t", "b")
    assert t.calls == []


async def test_the_start_time_wobbling_by_a_second_is_still_the_same_job(tmp_path):
    n, t = _rig(tmp_path)
    await n.announce_shutdown(_p(), INC)
    await n.announce_shutdown(_p({**JOB, "started_at": "2025-02-15T21:31:02Z"}), INC)
    assert len(t.calls) == 1


async def test_a_printer_that_has_dropped_its_job_is_matched_to_the_job_it_was_running(tmp_path):
    n, t = _rig(tmp_path)
    await n.announce_conditions(_p(state="paused"))              # a tick while the job is live
    await n.announce_shutdown(_p(job=None), INC)
    await n.announce_shutdown(_p(job=None), INC)
    assert len(t.calls) == 1


async def test_a_driver_error_alert_after_the_shutdown_push_is_not_a_second_error(tmp_path):
    n, t = _rig(tmp_path)
    await n.announce_shutdown(_p(), INC)
    assert await n.notify_alert(_p(), {"id": "print-message", "level": "error", "text": "boom"}) is True
    assert len(t.calls) == 1


async def test_a_new_job_still_gets_its_error(tmp_path):
    n, t = _rig(tmp_path)
    await n.announce_shutdown(_p(), INC)
    other = {"file": "other.gcode", "started_at": "2025-02-16T08:33:00Z"}
    await n.announce_shutdown(_p(other), INC)
    await n.announce_shutdown(_p({**JOB, "started_at": "2025-02-16T08:33:00Z"}), INC)   # same file, a later run
    assert len(t.calls) == 3


async def test_a_failed_send_does_not_use_up_the_jobs_one_alert(tmp_path):
    from printerpilot_hub.push import PushError
    n, t = _rig(tmp_path)
    real = n.sender.send
    calls = {"n": 0}

    async def flaky(**kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise PushError("no_key")
        return await real(**kw)
    n.sender.send = flaky
    assert await n.announce_shutdown(_p(), INC) is False
    assert await n.announce_shutdown(_p(), INC) is True
    assert len(t.calls) == 1


async def test_the_memory_survives_a_new_notices_object_on_the_same_state(tmp_path):
    n, t = _rig(tmp_path)
    await n.announce_shutdown(_p(), INC)
    n2 = PrintNotices(n.state, n.sender)
    await n2.announce_shutdown(_p(), INC)
    assert len(t.calls) == 1
